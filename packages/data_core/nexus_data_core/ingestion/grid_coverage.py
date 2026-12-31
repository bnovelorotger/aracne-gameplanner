import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

import httpx
from pydantic import ValidationError

from nexus_data_core.config import Settings
from nexus_data_core.ingestion.grid_client import GridClient
from nexus_data_core.ingestion.grid_discovery import (
    WORLD_LABEL,
    DiscoveryReport,
    Payload,
    _central_query,
    _configuration_status,
    _external_id,
    _final_state,
    _object,
    _observe,
    _probe_game_fields,
    _rows,
)
from nexus_data_core.ingestion.grid_filter_audit import MatchFilterCoverage
from nexus_data_core.providers.grid_pilot import GridPilotMappingError, map_grid_pilot

PAGE_SIZE = 10
PAGES_PER_WINDOW = 2
STATES_PER_WINDOW = 2
MAX_SERIES_STATES = 8
ATTEMPT_LIMIT = 24
REQUIRED_GAME_FIELDS = ("id", "startedAt", "finished")
GAME_FIELDS = ("startedAt", "endedAt", "duration", "patch", "gameVersion")
GAME_TEAM_FIELDS = ("won", "kills", "deaths")
SERIES_TEAM_FIELDS = ("won", "score")


@dataclass(frozen=True)
class Window:
    label: str
    start: str
    end: str
    competition: re.Pattern[str]


WINDOWS = (
    Window("worlds_final", "2026-11-14", "2026-11-15", WORLD_LABEL),
    Window("worlds_semifinals", "2026-11-07", "2026-11-08", WORLD_LABEL),
    Window("lcp_promotion", "2026-11-10", "2026-11-13", re.compile(r"\bLCP\b|Championship Pacific", re.I)),
    Window("lec_summer_finals", "2026-09-18", "2026-09-20", re.compile(r"\bLEC\b|EMEA Championship", re.I)),
    Window("lck_summer_finals", "2026-09-12", "2026-09-13", re.compile(r"\bLCK\b|Champions Korea", re.I)),
    Window("msi_finals", "2026-07-11", "2026-07-12", re.compile(r"\bMSI\b|Mid[- ]Season Invitational", re.I)),
)


@dataclass
class FieldCoverage:
    rows: int = 0
    returned: int = 0
    non_null: int = 0


@dataclass
class WindowCoverage:
    window: str
    from_utc: str
    through_utc: str
    central_status: str = "not_attempted"
    pages_read: int = 0
    lol_series_seen: int = 0
    competition_series_seen: int = 0
    unlabelled_series_seen: int = 0
    states_requested: int = 0
    final_states_verified: int = 0
    game_rows: int = 0
    state_outcomes: dict[str, int] = field(default_factory=dict)
    fields: dict[str, FieldCoverage] = field(default_factory=dict)
    match_filters: MatchFilterCoverage | None = None


@dataclass
class CoverageReport:
    configuration: str = "ok"
    attempts: int = 0
    game_fields_selected: tuple[str, ...] = ()
    schema_status: dict[str, str] = field(default_factory=dict)
    windows: list[WindowCoverage] = field(default_factory=list)


def _read_scheduled_date(node: Payload) -> date | None:
    value = node.get("startTimeScheduled")
    if not isinstance(value, str):
        return None
    try:
        scheduled = datetime.fromisoformat(value)
        return scheduled.astimezone(UTC).date() if scheduled.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


async def _scan_window(
    client: GridClient,
    window: Window,
    report: WindowCoverage,
    *,
    page_size: int = PAGE_SIZE,
    pages: int = PAGES_PER_WINDOW,
    candidate_limit: int | None = STATES_PER_WINDOW,
) -> list[Payload]:
    cursor: str | None = None
    ids: set[str] = set()
    cursors: set[str] = set()
    sample: list[Payload] = []
    start, end = date.fromisoformat(window.start), date.fromisoformat(window.end)
    diagnostics = DiscoveryReport()
    for _ in range(pages):
        query = _central_query(
            cursor,
            start=f"{window.start}T00:00:00Z",
            end=f"{window.end}T23:59:59.999999Z",
            page_size=page_size,
            operation="NexusCoverageWindow",
        )
        response = await _observe(client.central, query, diagnostics, "coverage_window")
        if response is None:
            report.central_status = diagnostics.status["coverage_window"]
            return []
        connection = _object(response.get("allSeries"))
        edges = connection.get("edges")
        page = _object(connection.get("pageInfo"))
        has_next = page.get("hasNextPage")
        if not isinstance(edges, list) or len(edges) > page_size or type(has_next) is not bool:
            report.central_status = "invalid_page"
            return []
        for edge in edges:
            node = _object(_object(edge).get("node"))
            series_id = _external_id(node.get("id"))
            scheduled = _read_scheduled_date(node)
            if series_id is None or scheduled is None or not start <= scheduled <= end or series_id in ids:
                report.central_status = "invalid_series_row"
                return []
            ids.add(series_id)
            report.lol_series_seen += 1
            name = _object(node.get("tournament")).get("name")
            if not isinstance(name, str) or not name.strip():
                report.unlabelled_series_seen += 1
            elif window.competition.search(name):
                report.competition_series_seen += 1
                if candidate_limit is None or len(sample) < candidate_limit:
                    sample.append(node)
        report.pages_read += 1
        if not has_next:
            report.central_status = "complete"
            return sample
        next_cursor = page.get("endCursor")
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor in cursors:
            report.central_status = "invalid_cursor"
            return []
        cursors.add(next_cursor)
        cursor = next_cursor
    report.central_status = "page_limit"
    return sample


def _count_fields(
    report: WindowCoverage, scope: str, rows: Iterable[Payload], fields: tuple[str, ...]
) -> None:
    for row in rows:
        for name in fields:
            coverage = report.fields.setdefault(f"{scope}.{name}", FieldCoverage())
            coverage.rows += 1
            if name in row:
                coverage.returned += 1
                coverage.non_null += row[name] is not None


async def _scan_state(
    client: GridClient, candidate: Payload, report: WindowCoverage, game_fields: tuple[str, ...]
) -> None:
    diagnostics = DiscoveryReport()
    report.states_requested += 1
    state = await _final_state(
        client, diagnostics, candidate, game_fields, match_filters=report.match_filters is not None
    )
    status = diagnostics.status["final_state"]
    if state is not None:
        try:
            map_grid_pilot(candidate, state, extracted_at=datetime.now(UTC))
        except GridPilotMappingError as error:
            status = str(error)
        except ValidationError:
            status = "invalid_canonical_dataset"
        else:
            status = "verified"
            report.final_states_verified += 1
            games = _rows(state.get("games"))
            report.game_rows += len(games)
            if report.match_filters is not None:
                for game in games:
                    report.match_filters.observe_game(game)
            _count_fields(report, "series_team", _rows(state.get("teams")), SERIES_TEAM_FIELDS)
            _count_fields(report, "game", games, GAME_FIELDS)
            _count_fields(
                report,
                "game_team",
                (team for game in games for team in _rows(game.get("teams"))),
                GAME_TEAM_FIELDS,
            )
    report.state_outcomes[status] = report.state_outcomes.get(status, 0) + 1


async def audit_grid_coverage(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None, *, verify_filters: bool = False
) -> CoverageReport:
    """Return bounded counts and field availability without retaining responses."""
    report = CoverageReport()
    issue = _configuration_status(settings)
    if issue is not None:
        report.configuration = issue
        return report
    limited = settings.model_copy(update={"http_max_retries": min(settings.http_max_retries, 1)})
    async with GridClient(limited, transport, attempt_limit=ATTEMPT_LIMIT, retry_wait_limit=20) as client:
        schema = DiscoveryReport()
        inspected_fields = await _probe_game_fields(client, schema)
        report.game_fields_selected = tuple(dict.fromkeys((*REQUIRED_GAME_FIELDS, *inspected_fields)))
        report.schema_status = schema.status
        samples: list[list[Payload]] = []
        for window in WINDOWS:
            window_report = WindowCoverage(window.label, window.start, window.end)
            if verify_filters:
                window_report.match_filters = MatchFilterCoverage()
            samples.append(await _scan_window(client, window, window_report))
            report.windows.append(window_report)
        remaining_states = MAX_SERIES_STATES
        for index in range(STATES_PER_WINDOW):
            for sample, window_report in zip(samples, report.windows, strict=True):
                if index < len(sample) and remaining_states:
                    await _scan_state(client, sample[index], window_report, report.game_fields_selected)
                    remaining_states -= 1
        report.attempts = client.attempts
    return report
