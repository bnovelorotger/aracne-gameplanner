import asyncio
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime

import httpx

from nexus_data_core.catalog_scopes import CatalogScope
from nexus_data_core.config import Settings
from nexus_data_core.ingestion.final_statistics import StatPatch, fetch_final_statistics
from nexus_data_core.ingestion.grid_client import GridClient
from nexus_data_core.ingestion.grid_coverage import Window, WindowCoverage, _scan_window
from nexus_data_core.ingestion.grid_discovery import (
    _configuration_status,
    _external_id,
    _object,
)
from nexus_data_core.ingestion.historical_state import (
    fetch_historical_state,
    game_filter_evidence,
    transient_status,
)
from nexus_data_core.validation.schemas import FixtureDataset

PROVIDER = "grid-open-access"
TOURNAMENT_LABELS = {
    "worlds": {
        "Worlds - 2026 (Play-Ins: Play-Ins)",
        "Worlds - 2026 (Swiss: Swiss)",
        "Worlds - 2026 (Knockouts: Knockouts)",
    },
    "lec": {"LEC - Summer 2026 (Playoffs: Playoffs)"},
}
WINDOWS = (
    (
        Window("worlds", "2026-10-15", "2026-11-15", re.compile(r"\bWorlds?\b|\bWorld Championship\b", re.I)),
        17,
    ),
    (Window("lec", "2026-09-18", "2026-09-20", re.compile(r"\bLEC\b|EMEA Championship", re.I)), 3),
)
HISTORICAL_WINDOWS = (
    (Window("worlds", "2024-09-25", "2024-11-03", WINDOWS[0][0].competition), 50),
    (Window("lec", "2024-08-31", "2024-09-01", WINDOWS[1][0].competition), 2),
)
HISTORICAL_LABELS = {
    "worlds": {
        "Worlds - Worlds 2024 (Play In Knockouts: Play In Knockouts)",
        "Worlds - Worlds 2024 (Swiss: Swiss)",
        "Worlds - Worlds 2024 (Knockouts: Knockouts)",
    },
    "lec": {"LEC - Season Finals 2024 (Regional Finals: Regional Finals)"},
}


def catalog_windows(scope: CatalogScope) -> tuple[tuple[Window, int], ...]:
    if scope == CatalogScope.HISTORICAL:
        return HISTORICAL_WINDOWS
    if scope == CatalogScope.EXPANDED:
        return ((WINDOWS[0][0], 46), (WINDOWS[1][0], 3))
    return WINDOWS


@dataclass
class CatalogWindow:
    competition: str
    status: str
    pages: int
    candidates: int
    accepted: int = 0
    rejected: dict[str, int] = field(default_factory=dict)

    def reject(self, reason: str) -> None:
        self.rejected[reason] = self.rejected.get(reason, 0) + 1


@dataclass
class CatalogSelection:
    windows: list[CatalogWindow] = field(default_factory=list)
    attempts: int = 0
    issue: str | None = None
    datasets: list[tuple[str, FixtureDataset]] = field(default_factory=list, repr=False)
    statistics: dict[str, StatPatch] = field(default_factory=dict, repr=False)
    statistics_status: Counter[str] = field(default_factory=Counter)

    def report(self) -> dict[str, object]:
        fields: dict[str, Counter[str]] = {}
        for competition, dataset in self.datasets:
            coverage = fields.setdefault(competition, Counter())
            for game in dataset.series[0].games:
                coverage.update(game_filter_evidence(game))
        return {
            "attempts": self.attempts,
            "issue": self.issue,
            "windows": [asdict(window) for window in self.windows],
            "series_selected": len(self.datasets),
            "games_selected": sum(len(dataset.series[0].games) for _, dataset in self.datasets),
            "filter_coverage": {competition: dict(coverage) for competition, coverage in fields.items()},
            "statistics_status": dict(self.statistics_status),
        }


async def select_catalog(
    settings: Settings,
    indexed: Mapping[str, str],
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    scope: CatalogScope = CatalogScope.INITIAL,
) -> CatalogSelection:
    selection = CatalogSelection(issue=_configuration_status(settings))
    if selection.issue:
        return selection
    limited = settings.model_copy(update={"http_max_retries": min(settings.http_max_retries, 1)})
    historical = scope == CatalogScope.HISTORICAL
    window_labels = HISTORICAL_LABELS if historical else TOURNAMENT_LABELS
    async with GridClient(
        limited, transport, attempt_limit=360 if historical else 110, retry_wait_limit=25
    ) as client:
        for window, quota in catalog_windows(scope):
            diagnostics = WindowCoverage(window.label, window.start, window.end)
            rows = await _scan_window(
                client, window, diagnostics, page_size=20, pages=20, candidate_limit=None
            )
            window_report = CatalogWindow(
                window.label,
                diagnostics.central_status,
                diagnostics.pages_read,
                diagnostics.competition_series_seen,
            )
            selection.windows.append(window_report)
            if window_report.status != "complete":
                selection.issue = "catalog_scan_incomplete"
                break
            labels = window_labels[window.label]
            verified_tournaments: dict[str, set[str | None]] = {label: set() for label in labels}
            for row in rows:
                tournament = _object(row.get("tournament"))
                label = tournament.get("name")
                if label in verified_tournaments:
                    verified_tournaments[label].add(_external_id(tournament.get("id")))
            if any(len(ids) != 1 or None in ids for ids in verified_tournaments.values()) or len(
                {identity for ids in verified_tournaments.values() for identity in ids}
            ) != len(labels):
                selection.issue = "catalog_tournament_unverified"
                break
            rows = [row for row in rows if _object(row.get("tournament")).get("name") in labels]
            already_indexed = {identity for identity, label in indexed.items() if label == window.label}
            present = {_external_id(row.get("id")) for row in rows}
            for _ in already_indexed - present:
                window_report.reject("indexed_series_missing_from_schedule")
            rows.sort(key=lambda row: str(row["id"]))
            rows.sort(key=lambda row: datetime.fromisoformat(row["startTimeScheduled"]), reverse=True)
            rows.sort(key=lambda row: _external_id(row["id"]) not in already_indexed)
            free_slots = quota - len(already_indexed)
            for row in rows:
                identity = _external_id(row["id"])
                if identity in indexed and identity not in already_indexed:
                    window_report.reject("catalog_competition_identity_changed")
                    continue
                if identity not in already_indexed and free_slots <= 0:
                    continue
                state = await fetch_historical_state(client, row, allow_partial=historical)
                if state.dataset is None:
                    window_report.reject(state.status)
                    continue
                if any(transient_status(reason) for reason in state.incomplete_groups.values()):
                    window_report.reject("optional_field_retry_required")
                    continue
                games = state.dataset.series[0].games
                if scope == CatalogScope.EXPANDED and any(
                    not game_filter_evidence(game)["all_filters"] for game in games
                ):
                    window_report.reject("required_filter_unverified")
                    continue
                selection.datasets.append((window.label, state.dataset))
                window_report.accepted += 1
                if identity not in already_indexed:
                    free_slots -= 1
        if scope != CatalogScope.INITIAL and selection.issue is None:
            try:
                # Optional evidence never takes priority over the catalog's validated base state.
                async with asyncio.timeout(60):
                    for _, dataset in selection.datasets:
                        stats = await fetch_final_statistics(client, dataset)
                        selection.statistics_status[stats.status] += 1
                        if stats.status == "budget_exhausted":
                            break
                        if stats.values:
                            selection.statistics[dataset.series[0].external_id] = stats.values
            except TimeoutError:
                selection.statistics_status["time_budget_exhausted"] += 1
        selection.attempts = client.attempts
    return selection
