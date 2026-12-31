from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from nexus_data_core.config import Settings
from nexus_data_core.ingestion.grid_discovery import fetch_grid_pilot
from nexus_data_core.ingestion.service import IngestionService
from nexus_data_core.models import Game, Series
from nexus_data_core.providers.base import DataProvider
from nexus_data_core.storage.database import SessionLocal
from nexus_data_core.storage.targets import private_sqlite_target
from nexus_data_core.validation.schemas import FixtureDataset

PILOT_DIRECTORY = Path("data/grid-pilot")
DATABASE_NAME = "series.sqlite"
EXPIRY_NAME = "expires-at"
PILOT_FILES = (DATABASE_NAME, DATABASE_NAME + "-journal", DATABASE_NAME + "-wal", DATABASE_NAME + "-shm")


class PilotStorageError(RuntimeError):
    """Fixed diagnostics for the isolated store and its retention gate."""


@dataclass(frozen=True)
class PilotLoad:
    series_count: int
    game_count: int
    records_created: int


class _GridPilotProvider(DataProvider):
    name = "grid-open-access-pilot"
    data_origin = "real"

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None) -> None:
        self.settings = settings
        self.transport = transport

    async def fetch_dataset(self) -> FixtureDataset:
        return await fetch_grid_pilot(self.settings, self.transport)


def _approved_expiry(reference: str, expires: datetime | None) -> datetime:
    if not reference.strip():
        raise PilotStorageError("storage_approval_missing")
    if expires is None or expires.utcoffset() is None:
        raise PilotStorageError("retention_deadline_missing_or_naive")
    now = datetime.now(UTC)
    if expires <= now or expires > now + timedelta(days=7):
        raise PilotStorageError("retention_deadline_outside_pilot")
    return expires.astimezone(UTC)


def _pilot_directory(root: Path, relative_directory: Path) -> Path:
    directory = root.resolve() / relative_directory
    if directory.resolve() != directory:
        raise PilotStorageError("pilot_directory_redirected")
    for name in (*PILOT_FILES, EXPIRY_NAME):
        target = directory / name
        if target.is_symlink() or (target.exists() and (not target.is_file() or target.stat().st_nlink != 1)):
            raise PilotStorageError("unsafe_pilot_file")
    return directory


@contextmanager
def _exclusive_pilot(directory: Path) -> Iterator[None]:
    lock = directory / "pilot.lock"
    try:
        with lock.open("x", encoding="utf-8"):
            pass
    except FileExistsError:
        raise PilotStorageError("pilot_store_busy") from None
    try:
        yield
    finally:
        lock.unlink()


def _review_expiry(directory: Path, expires: datetime) -> None:
    record = directory / EXPIRY_NAME
    if record.exists():
        if record.read_text(encoding="utf-8") != expires.isoformat():
            raise PilotStorageError("pilot_deadline_changed")
    elif any((directory / name).exists() for name in PILOT_FILES):
        raise PilotStorageError("pilot_deadline_record_missing")


async def ingest_grid_pilot(
    settings: Settings, root: Path, transport: httpx.AsyncBaseTransport | None = None
) -> PilotLoad:
    """Use only the dedicated local store and only within the recorded approval period."""
    return await _ingest_pilot(
        settings,
        root,
        PILOT_DIRECTORY,
        _GridPilotProvider(settings, transport),
        settings.grid_pilot_approval_ref,
        settings.grid_pilot_expires_at,
    )


async def _ingest_pilot(
    settings: Settings,
    root: Path,
    relative_directory: Path,
    provider: DataProvider,
    reference: str,
    deadline: datetime | None,
) -> PilotLoad:
    expires = _approved_expiry(reference, deadline)
    directory = _pilot_directory(root, relative_directory)
    database = private_sqlite_target(directory / DATABASE_NAME, directory / DATABASE_NAME)
    app_url = make_url(settings.database_url)
    if (
        app_url.get_backend_name() == "sqlite"
        and app_url.database
        and Path(app_url.database).resolve() == database
    ):
        raise PilotStorageError("pilot_is_application_database")
    migrations = root / "database/migrations"
    if not (migrations / "env.py").is_file():
        raise PilotStorageError("run_from_repository_root")

    directory.mkdir(parents=True, exist_ok=True)
    with _exclusive_pilot(directory):
        _review_expiry(directory, expires)
        dataset = await provider.fetch_dataset()
        _approved_expiry(reference, deadline)
        expected_series = {
            (provider.name, provider.data_origin, series.external_id) for series in dataset.series
        }
        expected_games = {
            (provider.name, provider.data_origin, game.external_id)
            for series in dataset.series
            for game in series.games
        }
        record = directory / EXPIRY_NAME
        if not record.exists():
            record.write_text(expires.isoformat(), encoding="utf-8")

        config = Config()
        config.set_main_option("script_location", str(migrations.resolve()).replace("%", "%%"))
        engine = create_engine(URL.create("sqlite", database=str(database)), hide_parameters=True)
        try:
            with engine.connect() as connection:
                config.attributes["connection"] = connection
                config.attributes["target_purpose"] = "pilot-build"
                config.attributes["target_path"] = database
                if not database.stat().st_size:
                    command.upgrade(config, "head")
                elif MigrationContext.configure(connection).get_current_revision() != (
                    ScriptDirectory.from_config(config).get_current_head()
                ):
                    raise PilotStorageError("pilot_schema_requires_isolated_migration")
                connection.exec_driver_sql("PRAGMA foreign_keys=ON")
                connection.commit()
                with SessionLocal(bind=connection) as session:
                    series_query = select(Series.provider, Series.data_origin, Series.external_id)
                    games_query = select(Game.provider, Game.data_origin, Game.external_id)
                    stored_series = {
                        (name, origin, external_id)
                        for name, origin, external_id in session.execute(series_query)
                    }
                    stored_games = {
                        (name, origin, external_id)
                        for name, origin, external_id in session.execute(games_query)
                    }
                    if (stored_series or stored_games) and (
                        stored_series != expected_series or stored_games != expected_games
                    ):
                        raise PilotStorageError("pilot_identity_changed")
                    _approved_expiry(reference, deadline)
                    run = IngestionService(session, settings)._persist_dataset(
                        provider, dataset, store_bronze=False
                    )
                    return PilotLoad(len(expected_series), len(expected_games), run.records_created)
        except SQLAlchemyError:
            raise PilotStorageError("pilot_database_error") from None
        finally:
            engine.dispose()


def purge_grid_pilot(root: Path, relative_directory: Path = PILOT_DIRECTORY) -> int:
    """Remove only the dedicated SQLite database, its sidecars, and the deadline record."""
    directory = _pilot_directory(root, relative_directory)
    if not directory.exists():
        return 0
    removed = 0
    with _exclusive_pilot(directory):
        if not (directory / EXPIRY_NAME).exists() and any(
            (directory / name).exists() for name in PILOT_FILES
        ):
            raise PilotStorageError("pilot_deadline_record_missing")
        for name in (*PILOT_FILES, EXPIRY_NAME):
            target = directory / name
            if target.exists():
                target.unlink()
                removed += 1
    return removed
