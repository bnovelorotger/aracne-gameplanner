from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import httpx
from pydantic import ValidationError
from sqlalchemy.engine import make_url

from nexus_data_core.config import Settings
from nexus_data_core.ingestion.grid_client import GridClient
from nexus_data_core.ingestion.grid_coverage import WINDOWS, WindowCoverage, _scan_window
from nexus_data_core.ingestion.grid_discovery import (
    DiscoveryReport,
    GridPilotFetchError,
    _configuration_status,
    _final_state,
    _select_final,
)
from nexus_data_core.ingestion.grid_pilot import (
    DATABASE_NAME,
    EXPIRY_NAME,
    PilotLoad,
    PilotStorageError,
    _approved_expiry,
    _ingest_pilot,
    _pilot_directory,
    _review_expiry,
)
from nexus_data_core.providers.base import DataProvider
from nexus_data_core.providers.grid_match_explorer import map_grid_match_explorer
from nexus_data_core.providers.grid_pilot import GridPilotMappingError
from nexus_data_core.validation.schemas import FixtureDataset

MATCH_PILOT_DIRECTORY = Path("data/grid-match-pilot")
MATCH_PILOT_ENVIRONMENT = "grid-match-pilot"
LEC_WINDOW = next(window for window in WINDOWS if window.label == "lec_summer_finals")


class _ProviderIdentity(Protocol):
    @property
    def external_id(self) -> str: ...


def _unique_by_id[T: _ProviderIdentity](entries: Iterable[T], field: str) -> list[T]:
    result: dict[str, T] = {}
    for entry in entries:
        identity = entry.external_id
        if result.setdefault(identity, entry) != entry:
            raise GridPilotFetchError(f"conflicting_{field}_identity")
    return list(result.values())


class _GridMatchPilotProvider(DataProvider):
    name = "grid-open-access-match-pilot"
    data_origin = "real"

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None) -> None:
        self.settings = settings
        self.transport = transport

    async def fetch_dataset(self) -> FixtureDataset:
        issue = _configuration_status(self.settings)
        if issue is not None:
            raise GridPilotFetchError(issue)
        limited = self.settings.model_copy(
            update={"http_max_retries": min(self.settings.http_max_retries, 1)}
        )
        extracted_at = datetime.now(UTC)
        diagnostics = DiscoveryReport()
        lec_report = WindowCoverage(LEC_WINDOW.label, LEC_WINDOW.start, LEC_WINDOW.end)
        async with GridClient(limited, self.transport, attempt_limit=10, retry_wait_limit=20) as client:
            worlds = await _select_final(client, diagnostics)
            if worlds is None:
                raise GridPilotFetchError(f"worlds_{diagnostics.status['central_sample']}")
            lec = await _scan_window(client, LEC_WINDOW, lec_report)
            if not lec or lec_report.central_status != "complete":
                raise GridPilotFetchError("lec_sample_unverified")
            datasets = []
            for candidate in (worlds, lec[0]):
                state = await _final_state(
                    client,
                    diagnostics,
                    candidate,
                    ("id", "startedAt", "finished", "duration"),
                    match_filters=True,
                )
                if state is None:
                    raise GridPilotFetchError(f"match_pilot_{diagnostics.status['final_state']}")
                try:
                    datasets.append(map_grid_match_explorer(candidate, state, extracted_at=extracted_at))
                except GridPilotMappingError as error:
                    raise GridPilotFetchError(str(error)) from None
                except ValidationError:
                    raise GridPilotFetchError("invalid_canonical_dataset") from None
        series = _unique_by_id((row for dataset in datasets for row in dataset.series), "series")
        games = [game for row in series for game in row.games]
        if len(series) != 2 or len({game.external_id for game in games}) != len(games):
            raise GridPilotFetchError("duplicate_pilot_identity")
        return FixtureDataset(
            query_version=datasets[0].query_version,
            generated_at=extracted_at,
            tournaments=_unique_by_id(
                (row for dataset in datasets for row in dataset.tournaments), "tournament"
            ),
            teams=_unique_by_id((row for dataset in datasets for row in dataset.teams), "team"),
            players=_unique_by_id((row for dataset in datasets for row in dataset.players), "player"),
            champions=_unique_by_id((row for dataset in datasets for row in dataset.champions), "champion"),
            series=series,
        )


async def ingest_grid_match_pilot(
    settings: Settings, root: Path, transport: httpx.AsyncBaseTransport | None = None
) -> PilotLoad:
    return await _ingest_pilot(
        settings,
        root,
        MATCH_PILOT_DIRECTORY,
        _GridMatchPilotProvider(settings, transport),
        settings.grid_match_pilot_approval_ref,
        settings.grid_match_pilot_expires_at,
    )


def verify_match_pilot_read_scope(settings: Settings, root: Path) -> None:
    expires = _approved_expiry(settings.grid_match_pilot_approval_ref, settings.grid_match_pilot_expires_at)
    directory = _pilot_directory(root, MATCH_PILOT_DIRECTORY)
    url = make_url(settings.database_url)
    if (
        url.get_backend_name() != "sqlite"
        or not url.database
        or Path(url.database).resolve() != directory / DATABASE_NAME
        or not (directory / DATABASE_NAME).is_file()
        or not (directory / EXPIRY_NAME).is_file()
    ):
        raise PilotStorageError("match_pilot_database_unavailable")
    _review_expiry(directory, expires)
