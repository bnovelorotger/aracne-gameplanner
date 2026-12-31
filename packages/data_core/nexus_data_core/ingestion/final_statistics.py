import json
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field

from nexus_data_core.ingestion.grid_client import GridClient
from nexus_data_core.ingestion.grid_discovery import DiscoveryReport, Payload, _object, _observe
from nexus_data_core.ingestion.historical_state import _identified
from nexus_data_core.validation.schemas import FixtureDataset

PLAYER_FIELDS = {"kills": "kills", "deaths": "deaths", "assists": "killAssistsGiven"}
TEAM_FIELDS = {"gold": "totalMoneyEarned"}
OBJECTIVES = {"towers": "destroyTower", "dragons": "slayDragon"}

StatAddress = tuple[str, str, str | None]
StatPatch = dict[StatAddress, dict[str, int | None]]


@dataclass
class FinalStatistics:
    status: str
    values: StatPatch = field(default_factory=dict, repr=False)
    objectives: Counter[str] = field(default_factory=Counter)


def _read_fields(row: Payload, fields: Mapping[str, str]) -> dict[str, int | None]:
    result: dict[str, int | None] = {}
    for canonical, source in fields.items():
        if source in row:
            value = row[source]
            if value is None or (type(value) is int and value >= 0):
                result[canonical] = value
    return result


def match_final_statistics(
    dataset: FixtureDataset, payload: Payload, *, audit: bool = False
) -> FinalStatistics:
    series = dataset.series[0]
    if payload.get("id") != series.external_id or payload.get("finished") is not True:
        return FinalStatistics("identity_unverified")
    games = _identified(payload.get("games"))
    if games is None or games.keys() != {game.external_id for game in series.games}:
        return FinalStatistics("identity_unverified")

    result = FinalStatistics("verified")
    for game in series.games:
        teams = _identified(games[game.external_id].get("teams"))
        if teams is None or teams.keys() != {team.team_external_id for team in game.teams}:
            return FinalStatistics("identity_unverified")
        for team_id, team in teams.items():
            fields = _read_fields(team, TEAM_FIELDS)
            objectives = team.get("objectives")
            if isinstance(objectives, list):
                counts: dict[str, list[int | None]] = {}
                for objective in objectives:
                    row = _object(objective)
                    kind = row.get("type")
                    if not isinstance(kind, str) or re.fullmatch(r"[a-zA-Z][a-zA-Z0-9]{0,63}", kind) is None:
                        continue
                    value = _read_fields(row, {"count": "completionCount"})
                    if audit:
                        result.objectives[kind] += int(value.get("count") is not None)
                    if "count" in value:
                        counts.setdefault(kind, []).append(value["count"])
                for name, kind in OBJECTIVES.items():
                    if len(counts.get(kind, [])) == 1:
                        fields[name] = counts[kind][0]
            result.values[game.external_id, team_id, None] = fields

            lineup = team.get("players")
            if not isinstance(lineup, list):
                continue
            active = [
                row
                for row in lineup
                if isinstance(row, dict)
                and row.get("__typename") == "GamePlayerStateLol"
                and row.get("participationStatus") == "active"
            ]
            actual = _identified(active)
            expected = {p.player_external_id for p in game.players if p.team_external_id == team_id}
            if (active and actual is None) or (actual and not actual.keys() <= expected):
                return FinalStatistics("identity_unverified")
            for identity, player in (actual or {}).items():
                result.values[game.external_id, team_id, identity] = _read_fields(player, PLAYER_FIELDS)
    return result


async def fetch_final_statistics(
    client: GridClient, dataset: FixtureDataset, *, audit: bool = False
) -> FinalStatistics:
    series_id = dataset.series[0].external_id
    player_fields = " ".join(dict.fromkeys(PLAYER_FIELDS.values()))
    team_fields = " ".join(dict.fromkeys(TEAM_FIELDS.values()))
    objectives = "objectives { type completionCount }" if audit or OBJECTIVES else ""
    query = f"""query NexusFinalStatistics {{
        seriesState(id: {json.dumps(series_id)}) {{
            id finished valid games {{ id teams {{
                id ... on GameTeamStateLol {{ {team_fields} }}
                {objectives}
                players {{ __typename id participationStatus {player_fields} }}
            }} }}
        }}
    }}"""

    async def request(document: str) -> Payload:
        return await client.series_state(series_id, document, use_series_id_variable=False)

    diagnostic = DiscoveryReport()
    response = await _observe(request, query, diagnostic, "statistics")
    if response is None:
        return FinalStatistics(diagnostic.status["statistics"])
    state = _object(response.get("seriesState"))
    if state.get("valid") is not True:
        return FinalStatistics("invalid_final_state")
    return match_final_statistics(dataset, state, audit=audit)
