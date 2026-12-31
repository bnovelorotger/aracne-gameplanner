import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

import httpx

from nexus_data_core.config import Settings
from nexus_data_core.ingestion.grid_client import GridClient
from nexus_data_core.ingestion.grid_coverage import _read_scheduled_date
from nexus_data_core.ingestion.grid_discovery import (
    DiscoveryReport,
    Payload,
    Request,
    _configuration_status,
    _external_id,
    _object,
    _observe,
)
from nexus_data_core.ingestion.historical_state import (
    fetch_historical_state,
    game_filter_evidence,
    transient_status,
)

Competition = Literal["worlds", "lec", "msi"]
PAGE_SIZE = 50
MAX_PAGES = 30


@dataclass
class HistoryReport:
    season: int
    competition: Competition
    through_utc: str
    inventory_status: str = "not_attempted"
    tournament_count: int = 0
    attempts: int = 0
    listed_series: int = 0
    inspected_series: int = 0
    states: Counter[str] = field(default_factory=Counter)
    games: Counter[str] = field(default_factory=Counter)
    unavailable_groups: Counter[str] = field(default_factory=Counter)
    transient_failures: int = 0

    @property
    def finished(self) -> bool:
        return (
            self.inventory_status == "complete"
            and self.inspected_series == self.listed_series
            and not self.transient_failures
        )

    def report(self) -> dict[str, object]:
        return {
            **vars(self),
            "states": dict(self.states),
            "games": dict(self.games),
            "unavailable_groups": dict(self.unavailable_groups),
            "complete": self.finished,
        }


async def _paginate(
    request: Request,
    field_name: str,
    build_query: Callable[[str | None], str],
    *,
    prefer_total: bool = False,
    max_pages: int = MAX_PAGES,
    page_size: int = PAGE_SIZE,
) -> tuple[list[Payload], str]:
    result: dict[str, Payload] = {}
    seen_cursors: set[str] = set()
    cursor: str | None = None
    diagnostics = DiscoveryReport()
    expected_total: int | None = None
    for _ in range(max_pages):
        inbound = await _observe(request, build_query(cursor), diagnostics, field_name)
        if inbound is None:
            return [], diagnostics.status[field_name]
        connection = _object(inbound.get(field_name))
        page = _object(connection.get("pageInfo"))
        edges = connection.get("edges")
        if not isinstance(edges, list) or len(edges) > page_size or type(page.get("hasNextPage")) is not bool:
            return [], "invalid_page"
        if prefer_total:
            count = connection.get("totalCount")
            if (
                type(count) is not int
                or count < 0
                or (expected_total is not None and count != expected_total)
            ):
                return [], "inconsistent_total"
            expected_total = count
        for edge in edges:
            node = _object(_object(edge).get("node"))
            identity = _external_id(node.get("id"))
            if identity is None or identity in result:
                return [], "invalid_or_duplicate_id"
            result[identity] = node
        if not page["hasNextPage"]:
            if expected_total is not None and len(result) != expected_total:
                return [], "inconsistent_total"
            return list(result.values()), "complete"
        next_cursor = page.get("endCursor")
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors or not edges:
            return [], "invalid_cursor"
        seen_cursors.add(next_cursor)
        cursor = next_cursor
    return [], "page_limit"


async def _tournaments(client: GridClient, competition: Competition, season: int) -> tuple[list[str], str]:
    token = {"worlds": "Worlds", "lec": "LEC", "msi": "MSI"}[competition]
    selector = re.compile(rf"^{token} - .*\b{season}\b", re.I)

    def query(cursor: str | None) -> str:
        return f"""query NexusHistoricalTournamentInventory {{
            tournaments(first: {PAGE_SIZE}, after: {json.dumps(cursor)}, filter: {{
                titleId: "3", name: {{ contains: {json.dumps(token)} }}
            }}) {{ edges {{ node {{ id name }} }} pageInfo {{ endCursor hasNextPage }} }}
        }}"""

    nodes, status = await _paginate(client.central, "tournaments", query)
    if status != "complete":
        return [], status
    ids = [
        str(row["id"]) for row in nodes if isinstance(row.get("name"), str) and selector.search(row["name"])
    ]
    return ids, "complete" if ids else "tournaments_unverified"


def _series_query(ids: list[str], start: str, through: str, cursor: str | None) -> str:
    return f"""query NexusHistoricalSeriesInventory {{
        allSeries(first: {PAGE_SIZE}, after: {json.dumps(cursor)}, orderBy: StartTimeScheduled, filter: {{
            titleId: "3", tournamentIds: {{ in: {json.dumps(ids)} }},
            startTimeScheduled: {{ gte: {json.dumps(start)}, lte: {json.dumps(through)} }}
        }}) {{
            totalCount edges {{ node {{ id startTimeScheduled tournament {{id name}}
              teams {{ baseInfo {{id name}} }} }} }} pageInfo {{endCursor hasNextPage}}
        }}
    }}"""


async def audit_history(
    settings: Settings,
    season: int,
    competition: Competition,
    transport: httpx.AsyncBaseTransport | None = None,
) -> HistoryReport:
    end = datetime(season, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)
    through = min(end, datetime.now(UTC)).isoformat()
    start = f"{season}-01-01T00:00:00Z"
    report = HistoryReport(season, competition, through)
    issue = _configuration_status(settings)
    if issue is not None:
        report.inventory_status = issue
        return report
    limited = settings.model_copy(update={"http_max_retries": min(settings.http_max_retries, 1)})
    async with GridClient(limited, transport, attempt_limit=2400, retry_wait_limit=25) as client:
        ids, status = await _tournaments(client, competition, season)
        report.tournament_count = len(ids)
        report.inventory_status = status
        if status != "complete":
            report.attempts = client.attempts
            return report
        rows, status = await _paginate(
            client.central,
            "allSeries",
            lambda cursor: _series_query(ids, start, through, cursor),
            prefer_total=True,
        )
        report.inventory_status = status
        if any(
            _external_id(_object(row.get("tournament")).get("id")) not in ids
            or (day := _read_scheduled_date(row)) is None
            or day.year != season
            for row in rows
        ):
            report.inventory_status = "out_of_scope_series"
        if report.inventory_status != "complete":
            report.attempts = client.attempts
            return report
        report.listed_series = len(rows)
        for row in rows:
            evidence = await fetch_historical_state(client, row, allow_partial=True)
            if evidence.status == "budget_exhausted":
                break
            report.inspected_series += 1
            if evidence.dataset is None:
                report.states[evidence.status] += 1
                report.transient_failures += transient_status(evidence.status)
                continue
            games = evidence.dataset.series[0].games
            all_complete = True
            for game in games:
                values = game_filter_evidence(game)
                all_complete &= bool(values["all_filters"])
                report.games.update(values)
            report.states["verified_full" if all_complete else "verified_partial"] += 1
            report.unavailable_groups.update(evidence.incomplete_groups.keys())
            report.transient_failures += any(
                transient_status(reason) for reason in evidence.incomplete_groups.values()
            )
        report.attempts = client.attempts
    return report
