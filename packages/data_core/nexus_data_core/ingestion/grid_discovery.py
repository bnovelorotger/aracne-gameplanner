import json
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
from pydantic import ValidationError

from nexus_data_core.config import Settings
from nexus_data_core.ingestion.grid_client import (
    GridAttemptLimit,
    GridClient,
    GridClientError,
    GridGraphQLError,
)
from nexus_data_core.providers.grid_pilot import GridPilotMappingError, map_grid_pilot
from nexus_data_core.validation.schemas import FixtureDataset

CENTRAL_URL = "https://api-op.grid.gg/central-data/graphql"
SERIES_URL = "https://api-op.grid.gg/live-data-feed/series-state/graphql"
WORLDS_FROM = "2026-11-14T00:00:00Z"
WORLDS_TO = "2026-11-15T23:59:59Z"
LOL_TITLE_ID = "3"
LOOPFEED_ID = "3"
ATTEMPT_LIMIT = 10
PAGE_LIMIT = 2
PAGE_SIZE = 5

TYPE_REF = "kind name ofType { kind name ofType { kind name ofType { kind name } } }"
ROOT_QUERY = f"""
query NexusRootFields {{
  __schema {{ queryType {{ fields {{
    name type {{ {TYPE_REF} }} args {{ name type {{ {TYPE_REF} }} }}
  }} }} }}
}}
"""
GAME_FIELDS = ("id", "startedAt", "endedAt", "finished", "duration", "patch", "gameVersion")
WORLD_LABEL = re.compile(r"\bworlds?\b|\bworld championship\b", re.IGNORECASE)

Payload = dict[str, Any]
Request = Callable[[str], Awaitable[Payload]]


class StateReader(Protocol):
    async def series_state(
        self, series_id: str, query: str, /, *, use_series_id_variable: bool
    ) -> Payload: ...


@dataclass
class DiscoveryReport:
    attempts: int = 0
    status: dict[str, str] = field(default_factory=dict)
    fields: dict[str, str] = field(default_factory=dict)
    checks: dict[str, bool] = field(default_factory=dict)
    pilot_has_minimum_fields: bool = False


class GridPilotFetchError(RuntimeError):
    """A redacted reason why no pilot dataset was returned."""


def _object(value: Any) -> Payload:
    return value if isinstance(value, dict) else {}


def _rows(value: Any) -> list[Payload]:
    return [_object(row) for row in value] if isinstance(value, list) else []


def _graphql_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _external_id(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value
    if type(value) is int:
        return str(value)
    return None


def _type_leaf(value: Any) -> Payload:
    node = _object(value)
    while isinstance(node.get("ofType"), dict):
        node = _object(node["ofType"])
    return node


def _field_map(fields: Any) -> dict[str, Payload]:
    return {row["name"]: row for row in _rows(fields) if isinstance(row.get("name"), str)}


def _field_type_query(name: str) -> str:
    return f"""query NexusFieldTypes {{
        __type(name: {_graphql_string(name)}) {{
            fields {{ name type {{ {TYPE_REF} }} args {{ name defaultValue type {{ {TYPE_REF} }} }} }}
        }}
    }}"""


def _central_query(
    cursor: str | None,
    *,
    start: str = WORLDS_FROM,
    end: str = WORLDS_TO,
    page_size: int = PAGE_SIZE,
    operation: str = "NexusWorlds2026",
    include_total: bool = False,
) -> str:
    after = _graphql_string(cursor) if cursor is not None else "null"
    return f"""query {operation} {{
        allSeries(first: {page_size}, after: {after}, orderBy: StartTimeScheduled,
          filter: {{ titleId: "{LOL_TITLE_ID}", startTimeScheduled: {{
            gte: {_graphql_string(start)}, lte: {_graphql_string(end)}
          }} }}
        ) {{
          {"totalCount" if include_total else ""}
          edges {{
            node {{ id startTimeScheduled tournament {{ id name }} teams {{ baseInfo {{ id name }} }} }}
          }}
          pageInfo {{ endCursor hasNextPage }}
        }}
    }}"""


def _series_query(
    series_id: str,
    game_fields: tuple[str, ...],
    *,
    loop: bool = False,
    match_filters: bool = False,
    player_statistics: str = "",
    team_statistics: str = "",
) -> str:
    identifier = _graphql_string(series_id)
    if loop:
        return f"""query NexusLoopfeed {{
            seriesState(id: {identifier}) {{ id started finished games {{ sequenceNumber }} }}
        }}"""
    optional = " ".join(game_fields)
    if match_filters:
        optional += " titleVersion { name }"
    players = (
        f"players {{ __typename id name character {{ id name }} {player_statistics} "
        "... on GamePlayerStateLol { participationStatus } }"
        if match_filters
        else ""
    )
    return f"""query NexusCompletedSeries {{
        seriesState(id: {identifier}) {{
          id started startedAt finished valid
          teams {{ id won score }}
          games {{ sequenceNumber {optional} teams {{ id won kills deaths {team_statistics} {players} }} }}
        }}
    }}"""


def _graphql_status(error: GridGraphQLError) -> str:
    codes = {
        _object(row.get("extensions")).get("code")
        for row in error.errors
        if isinstance(_object(row.get("extensions")).get("code"), str)
    }
    if codes & {"FORBIDDEN", "UNAUTHENTICATED", "UNAUTHORIZED", "PERMISSION_DENIED"}:
        return "denied"
    return "graphql_error"


async def _observe(request: Request, query: str, report: DiscoveryReport, step: str) -> Payload | None:
    try:
        payload = await request(query)
    except GridAttemptLimit:
        report.status[step] = "budget_exhausted"
    except GridGraphQLError as error:
        report.status[step] = _graphql_status(error)
    except httpx.HTTPStatusError as error:
        code = error.response.status_code
        report.status[step] = "denied" if code in {401, 403} else f"http_{code}"
    except httpx.RequestError:
        report.status[step] = "network_error"
    except GridClientError:
        report.status[step] = "invalid_response"
    else:
        report.status[step] = "ok"
        return payload
    return None


async def _root_fields(request: Request, report: DiscoveryReport, step: str) -> dict[str, Payload]:
    payload = await _observe(request, ROOT_QUERY, report, step)
    if payload is None:
        return {}
    fields = _field_map(_object(_object(payload.get("__schema")).get("queryType")).get("fields"))
    if not fields:
        report.status[step] = "invalid_response"
    return fields


async def _probe_game_fields(client: GridClient, report: DiscoveryReport) -> tuple[str, ...]:
    fields = await _root_fields(client.series_schema, report, "series_schema")
    series_root = fields.get("seriesState")
    if not series_root:
        return ()
    state_type = _type_leaf(series_root.get("type")).get("name")
    if not isinstance(state_type, str):
        return ()
    state_schema = await _observe(
        client.series_schema, _field_type_query(state_type), report, "series_field_schema"
    )
    games_field = _field_map(_object((state_schema or {}).get("__type")).get("fields")).get("games", {})
    game_type = _type_leaf(games_field.get("type")).get("name")
    if not isinstance(game_type, str):
        return ()
    game_schema = await _observe(
        client.series_schema, _field_type_query(game_type), report, "game_field_schema"
    )
    descriptors = _field_map(_object((game_schema or {}).get("__type")).get("fields"))
    selected = []
    for name in GAME_FIELDS:
        descriptor = descriptors.get(name, {})
        leaf = _type_leaf(descriptor.get("type"))
        args = _rows(descriptor.get("args"))
        requires_argument = any(
            _object(arg.get("type")).get("kind") == "NON_NULL" and arg.get("defaultValue") is None
            for arg in args
        )
        if leaf.get("kind") in {"SCALAR", "ENUM"} and not requires_argument:
            selected.append(name)
    return tuple(selected)


def _field_status(records: Iterable[Payload], name: str) -> str:
    rows = list(records)
    if not rows or not any(name in row for row in rows):
        return "not_returned"
    with_values = sum(row.get(name) is not None for row in rows)
    if with_values == len(rows):
        return "present"
    if with_values:
        return "partial"
    return "null" if all(name in row for row in rows) else "partial"


def _record_fields(
    report: DiscoveryReport, path: str, records: Iterable[Payload], names: Iterable[str]
) -> None:
    rows = list(records)
    for name in names:
        report.fields[f"{path}.{name}"] = _field_status(rows, name)


def _is_worlds_candidate(row: Payload) -> bool:
    label = _object(row.get("tournament")).get("name")
    scheduled = row.get("startTimeScheduled")
    if not isinstance(label, str) or not WORLD_LABEL.search(label) or not isinstance(scheduled, str):
        return False
    try:
        when = datetime.fromisoformat(scheduled)
        return when.tzinfo is not None and when.astimezone(UTC).date().isoformat() in {
            "2026-11-14",
            "2026-11-15",
        }
    except (ValueError, OverflowError):
        return False


async def _select_final(client: GridClient, report: DiscoveryReport) -> Payload | None:
    cursor: str | None = None
    seen_cursors: set[str] = set()
    candidates: list[Payload] = []
    for _ in range(PAGE_LIMIT):
        data = await _observe(client.central, _central_query(cursor), report, "central_sample")
        if data is None:
            return None
        connection = _object(data.get("allSeries"))
        edges = connection.get("edges")
        page = _object(connection.get("pageInfo"))
        has_next = page.get("hasNextPage")
        if not isinstance(edges, list) or len(edges) > PAGE_SIZE or type(has_next) is not bool:
            report.status["central_sample"] = "invalid_page"
            return None
        report.checks["central_page_shape"] = True
        candidates.extend(
            node for edge in _rows(edges) if _is_worlds_candidate(node := _object(edge.get("node")))
        )
        if not has_next:
            report.status["central_sample"] = (
                "match_found" if len(candidates) == 1 else "not_found" if not candidates else "ambiguous"
            )
            return candidates[0] if len(candidates) == 1 else None
        next_cursor = page.get("endCursor")
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
            report.status["central_sample"] = "invalid_cursor"
            return None
        seen_cursors.add(next_cursor)
        cursor = next_cursor
    report.status["central_sample"] = "page_limit"
    return None


def _team_ids(items: list[Payload]) -> set[str]:
    return {value for row in items if (value := _external_id(row.get("id"))) is not None}


def _record_central_fields(report: DiscoveryReport, candidate: Payload) -> None:
    _record_fields(report, "central.series", [candidate], ("id", "startTimeScheduled"))
    _record_fields(report, "central.tournament", [_object(candidate.get("tournament"))], ("id", "name"))
    teams = [_object(team.get("baseInfo")) for team in _rows(candidate.get("teams"))]
    _record_fields(report, "central.team", teams, ("id", "name"))


def _inspect_series(
    report: DiscoveryReport, candidate: Payload, state: Payload, game_fields: tuple[str, ...]
) -> None:
    teams = _rows(state.get("teams"))
    games = _rows(state.get("games"))
    game_teams = [team for game in games for team in _rows(game.get("teams"))]
    central_teams = [_object(team.get("baseInfo")) for team in _rows(candidate.get("teams"))]
    tournament = _object(candidate.get("tournament"))
    _record_fields(report, "state.series", [state], ("id", "started", "startedAt", "finished", "valid"))
    _record_fields(report, "state.series_team", teams, ("id", "won", "score"))
    _record_fields(report, "state.game", games, ("sequenceNumber", *game_fields))
    _record_fields(report, "state.game_team", game_teams, ("id", "won", "kills", "deaths"))
    for optional in GAME_FIELDS:
        if optional not in game_fields:
            report.fields[f"state.game.{optional}"] = "not_requested"

    series_id = _external_id(candidate.get("id"))
    sequence = [game.get("sequenceNumber") for game in games]
    ids = [_external_id(game.get("id")) for game in games]
    series_team_ids = _team_ids(teams)
    report.checks.update(
        {
            "series_id_matches": series_id is not None and series_id == _external_id(state.get("id")),
            "tournament_identified": _external_id(tournament.get("id")) is not None,
            "series_finished_valid": state.get("finished") is True and state.get("valid") is True,
            "series_teams_match": len(series_team_ids) == 2 and series_team_ids == _team_ids(central_teams),
            "game_teams_match": len(series_team_ids) == 2
            and bool(games)
            and all(_team_ids(_rows(game.get("teams"))) == series_team_ids for game in games),
            "game_sequence_ordered_unique": bool(sequence)
            and all(type(value) is int for value in sequence)
            and sequence == list(range(1, len(sequence) + 1)),
            "game_ids_present_distinct": bool(ids) and None not in ids and len(set(ids)) == len(ids),
        }
    )
    report.pilot_has_minimum_fields = all(report.checks.values())


def _configuration_status(settings: Settings) -> str | None:
    if (settings.grid_central_url, settings.grid_series_state_url) != (CENTRAL_URL, SERIES_URL):
        return "unexpected_endpoint"
    if not settings.grid_api_key or not settings.grid_api_key.get_secret_value().strip():
        return "key_missing"
    return None


async def _final_state(
    client: StateReader,
    report: DiscoveryReport,
    candidate: Payload,
    game_fields: tuple[str, ...],
    *,
    match_filters: bool = False,
) -> Payload | None:
    series_id = _external_id(candidate.get("id"))
    if series_id is None:
        report.status["final_state"] = "invalid_id"
        return None

    async def request(query: str) -> Payload:
        return await client.series_state(series_id, query, use_series_id_variable=False)

    query = _series_query(series_id, game_fields, match_filters=match_filters)
    result = await _observe(request, query, report, "final_state")
    if result is None:
        return None
    state = _object(result.get("seriesState"))
    if not state:
        report.status["final_state"] = "not_returned"
    return state or None


async def fetch_grid_pilot(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> FixtureDataset:
    """Fetch only the bounded audited series and map it to the normalized pilot contract."""
    issue = _configuration_status(settings)
    if issue is not None:
        raise GridPilotFetchError(issue)
    report = DiscoveryReport()
    limited = settings.model_copy(update={"http_max_retries": min(settings.http_max_retries, 1)})
    async with GridClient(limited, transport, attempt_limit=6, retry_wait_limit=20) as client:
        candidate = await _select_final(client, report)
        if candidate is None:
            raise GridPilotFetchError(f"central_sample_{report.status['central_sample']}")
        state = await _final_state(client, report, candidate, ("id", "startedAt", "finished"))
        if state is None:
            raise GridPilotFetchError(f"final_state_{report.status['final_state']}")
    try:
        return map_grid_pilot(candidate, state, extracted_at=datetime.now(UTC))
    except GridPilotMappingError as error:
        raise GridPilotFetchError(str(error)) from None
    except ValidationError:
        raise GridPilotFetchError("invalid_canonical_dataset") from None


async def discover_grid(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None, *, validate_pilot: bool = False
) -> DiscoveryReport:
    """Run a bounded read-only check. Only metadata and booleans leave this function."""
    report = DiscoveryReport()
    if validate_pilot:
        report.status["pilot_mapping"] = "not_attempted"
    issue = _configuration_status(settings)
    if issue is not None:
        report.status["configuration"] = issue
        return report
    limited = settings.model_copy(update={"http_max_retries": min(settings.http_max_retries, 1)})
    async with GridClient(limited, transport, attempt_limit=ATTEMPT_LIMIT, retry_wait_limit=20) as client:
        await _root_fields(client.central, report, "central_schema")
        game_fields = await _probe_game_fields(client, report)
        candidate = await _select_final(client, report)
        if candidate is not None:
            _record_central_fields(report, candidate)
            state = await _final_state(client, report, candidate, game_fields)
            if state is None and game_fields and report.status["final_state"] == "graphql_error":
                game_fields = ()
                state = await _final_state(client, report, candidate, ())
            if state is not None:
                _inspect_series(report, candidate, state, game_fields)
                if validate_pilot:
                    try:
                        map_grid_pilot(candidate, state, extracted_at=datetime.now(UTC))
                    except GridPilotMappingError as error:
                        report.status["pilot_mapping"] = str(error)
                    except ValidationError:
                        report.status["pilot_mapping"] = "invalid_canonical_dataset"
                    else:
                        report.status["pilot_mapping"] = "validated_in_memory"
        else:
            report.status["final_state"] = "not_attempted"

        async def loop_request(query: str) -> Payload:
            return await client.series_state(LOOPFEED_ID, query, use_series_id_variable=False)

        loop = await _observe(loop_request, _series_query(LOOPFEED_ID, (), loop=True), report, "loopfeed")
        if loop is not None:
            state = _object(loop.get("seriesState"))
            report.status["loopfeed"] = (
                "accessible" if _external_id(state.get("id")) == LOOPFEED_ID else "not_confirmed"
            )
        report.attempts = client.attempts
    return report
