"""Explicit database targets for migration and private maintenance entry points."""

import logging
import os
from pathlib import Path
from tempfile import gettempdir
from typing import Literal

from sqlalchemy import inspect, text
from sqlalchemy.engine import URL, Connection

Purpose = Literal["development", "disposable", "catalog-build", "pilot-build", "canonical-staging"]
PRIVATE = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local/share")) / "NexusIntelligence"
LOGGER = logging.getLogger(__name__)


class TargetError(RuntimeError):
    """The operation could not verify the declared target."""


def private_sqlite_target(path: Path, expected: Path, *, new: bool = False) -> Path:
    """Verify an exact private path before opening it for a licensed operation."""
    absolute = path.absolute()
    if path.resolve() != absolute or absolute != expected.absolute():
        raise TargetError("Database path does not match the declared target")
    if absolute.exists() and (new or not absolute.is_file() or absolute.stat().st_nlink != 1):
        raise TargetError("Database target already exists or is not a regular unlinked file")
    return absolute


def validate_migration_url(
    url: URL, purpose: str, expected: Path | None = None, *, actual: Path | None = None
) -> None:
    if purpose not in {"development", "disposable", "catalog-build", "pilot-build", "canonical-staging"}:
        raise TargetError("A valid Alembic target purpose is required")
    if url.get_backend_name() == "postgresql":
        name = url.database or ""
        dev = (
            purpose == "development"
            and url.host in {"localhost", "127.0.0.1", "::1", "postgres"}
            and (name == "nexus")
        )
        test = (
            purpose == "disposable"
            and url.host in {"localhost", "127.0.0.1", "::1"}
            and name.startswith(("nexus_test", "nexus_enrichment_", "nexus_scale", "nexus_phase02"))
        )
        if not (dev or test) or url.query:
            raise TargetError("PostgreSQL target must be an explicit, approved local database")
        return
    if url.get_backend_name() != "sqlite" or url.query:
        raise TargetError("Only ordinary SQLite and local PostgreSQL targets are supported")
    sqlite_name = url.database
    if not sqlite_name or sqlite_name == ":memory:":
        if purpose == "disposable" and actual is None:
            return
        raise TargetError("The declared SQLite target does not resolve to the opened database")
    original = Path(sqlite_name)
    path = private_sqlite_target(original, original)
    if actual is not None and actual != path:
        raise TargetError("SQLite opened a different database")
    private = PRIVATE.resolve()
    if purpose in {"development", "disposable"} and path.is_relative_to(private):
        raise TargetError("Private data directory is protected from development and test writes")
    if purpose == "development":
        if path != (Path.cwd() / "data/nexus_demo.db").resolve():
            raise TargetError("Development migration must target the local demo database")
    elif purpose == "disposable":
        if not path.is_relative_to(Path(gettempdir()).resolve()):
            raise TargetError("SQLite disposable databases must live in the system temporary directory")
    else:
        if expected is None or path != expected.absolute():
            raise TargetError("Private migration requires the exact target from its workflow")
        if purpose == "catalog-build":
            if path.name != "catalog.sqlite" or (
                path.is_relative_to(private) and path.exists() and path.stat().st_size
            ):
                raise TargetError("An existing private catalog cannot be migrated in place")
        elif purpose == "pilot-build":
            if path.is_file() and path.stat().st_size:
                raise TargetError("An existing pilot cannot be migrated in place")
        elif (
            path.name != "restored.sqlite"
            or not path.parent.name.startswith("verified-")
            or path.parent.parent != private / "historical-enrichment/canonical"
        ):
            raise TargetError("Canonical migrations require an isolated restore")


def validate_migration_connection(connection: Connection, purpose: str, expected: Path | None = None) -> None:
    if connection.in_transaction():
        raise TargetError("Alembic requires a connection without an open transaction")
    url = connection.engine.url
    actual = None
    if url.get_backend_name() == "sqlite":
        dbs = connection.exec_driver_sql("PRAGMA database_list").all()
        main = next(row[2] for row in dbs if row[1] == "main")
        if main:
            actual = Path(main).resolve()
        if any(row[1] not in {"main", "temp"} for row in dbs):
            raise TargetError("SQLite migration cannot run with attached databases")
        if actual and not url.database and expected:
            url = URL.create("sqlite", database=str(expected))
    validate_migration_url(url, purpose, expected, actual=actual)
    if (
        url.get_backend_name() == "postgresql"
        and connection.scalar(text("SELECT current_database()")) != url.database
    ):
        raise TargetError("PostgreSQL opened a different database")
    if purpose in {"development", "disposable"}:
        schema = inspect(connection)
        if "series" in schema.get_table_names():
            columns = {col["name"] for col in schema.get_columns("series")}
            if "data_origin" in columns:
                has_real = connection.scalar(
                    text("SELECT 1 FROM series WHERE data_origin = :origin LIMIT 1"), {"origin": "real"}
                )
            else:
                # Legacy rows can be admitted only when their provider marks the synthetic fixture.
                has_real = connection.scalar(
                    text("SELECT 1 FROM series WHERE provider <> 'synthetic' LIMIT 1")
                )
            if has_real:
                raise TargetError("Real data cannot be migrated as a development or disposable database")
    # This validator opens a read transaction. Alembic owns the later migration transaction.
    connection.rollback()
    LOGGER.warning("Verified Alembic target %s (%s)", purpose, actual or url.database or "in-memory SQLite")
