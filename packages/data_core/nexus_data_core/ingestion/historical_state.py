import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic import ValidationError

from nexus_data_core.ingestion.grid_discovery import (
    DiscoveryReport,
    Payload,
    StateReader,
    _external_id,
    _final_state,
    _object,
    _observe,
    _rows,
)
from nexus_data_core.providers.grid_match_explorer import map_grid_match_explorer
from nexus_data_core.providers.grid_pilot import GridPilotMappingError
from nexus_data_core.validation.schemas import FixtureDataset, GameInput

CORE_FIELDS = ("id", "startedAt", "finished")
OPTIONAL = {
    "duration": "duration",
    "patch": "titleVersion { name }",
    "players": (
        "teams { id players { __typename id name character { id name } "
        "... on GamePlayerStateLol { participationStatus } } }"
    ),
}


@dataclass
class HistoricalState:
    dataset: FixtureDataset | None
    status: str
    incomplete_groups: dict[str, str] = field(default_factory=dict)


def transient_status(status: str) -> bool:
    return status in ("budget_exhausted", "network_error", "http_408", "http_429") or status.startswith(
        "http_5"
    )


def game_filter_evidence(game: GameInput) -> dict[str, int]:
    duration = game.duration_seconds is not None
    patch = game.patch is not None
    players = sorted(Counter(row.team_external_id for row in game.players).values()) == [5, 5]
    champions = players and all(row.champion_external_id is not None for row in game.players)
    return {
        "verified": 1,
        "duration": int(duration),
        "patch": int(patch),
        "players": int(players),
        "champions": int(champions),
        "all_filters": int(duration and patch and players and champions),
    }


def _identified(rows: object) -> dict[str, Payload] | None:
    if not isinstance(rows, list) or not rows:
        return None
    indexed = {}
    for row in _rows(rows):
        identity = _external_id(row.get("id"))
        if identity is None or identity in indexed:
            return None
        indexed[identity] = row
    return indexed


def _merge_group(base: Payload, optional: Payload, group: str) -> bool:
    if (
        optional.get("finished") is not True
        or optional.get("valid") is not True
        or _external_id(base.get("id")) != _external_id(optional.get("id"))
    ):
        return False
    games = _identified(base.get("games"))
    incoming = _identified(optional.get("games"))
    if games is None or incoming is None or games.keys() != incoming.keys():
        return False
    if group == "players":
        pairs: list[tuple[Payload, object]] = []
        for game_id, game in games.items():
            teams = _identified(game.get("teams"))
            additions = _identified(incoming[game_id].get("teams"))
            if teams is None or additions is None or teams.keys() != additions.keys():
                return False
            pairs.extend((team, additions[team_id].get("players")) for team_id, team in teams.items())
        for team, players in pairs:
            team["players"] = players
    else:
        name = "duration" if group == "duration" else "titleVersion"
        for game_id, game in games.items():
            game[name] = incoming[game_id].get(name)
    return True


async def fetch_historical_state(
    client: StateReader, candidate: Payload, *, allow_partial: bool
) -> HistoricalState:
    diagnostic = DiscoveryReport()
    full = await _final_state(client, diagnostic, candidate, (*CORE_FIELDS, "duration"), match_filters=True)
    incomplete = {}
    if full is None:
        status = diagnostic.status["final_state"]
        if not allow_partial or status != "graphql_error":
            return HistoricalState(None, status)
        full = await _final_state(client, diagnostic, candidate, CORE_FIELDS)
        if full is None:
            return HistoricalState(None, diagnostic.status["final_state"])
        identity = _external_id(candidate.get("id"))
        if identity is None:
            return HistoricalState(None, "invalid_id")

        async def request(query: str) -> Payload:
            return await client.series_state(identity, query, use_series_id_variable=False)

        for group, fields in OPTIONAL.items():
            query = (
                f"query NexusHistoricalFieldGroup {{ seriesState(id: {json.dumps(identity)}) "
                f"{{ id finished valid games {{ id {fields} }} }} }}"
            )
            response = await _observe(request, query, diagnostic, group)
            if response is None:
                incomplete[group] = diagnostic.status[group]
            elif not _merge_group(full, _object(response.get("seriesState")), group):
                incomplete[group] = "identity_unverified"
    try:
        dataset = map_grid_match_explorer(candidate, full, extracted_at=datetime.now(UTC))
    except GridPilotMappingError as error:
        return HistoricalState(None, str(error))
    except ValidationError:
        return HistoricalState(None, "invalid_canonical_dataset")
    return HistoricalState(dataset, "verified", incomplete)
