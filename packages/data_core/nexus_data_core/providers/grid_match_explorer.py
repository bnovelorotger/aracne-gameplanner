from datetime import datetime

from nexus_data_core.providers.grid_match_fields import (
    grid_patch_label,
    grid_version_name,
    parse_grid_duration,
)
from nexus_data_core.providers.grid_pilot import (
    GridPilotMappingError,
    Payload,
    _entries,
    _id,
    map_grid_pilot,
)
from nexus_data_core.validation.schemas import (
    ChampionInput,
    FixtureDataset,
    GameInput,
    GamePlayerInput,
    PlayerInput,
)

MATCH_EXPLORER_QUERY_VERSION = "grid-match-explorer-v1"


def _named_entity(value: object, *, name_length: int) -> tuple[str, str] | None:
    if not isinstance(value, dict):
        return None
    identity, name = value.get("id"), value.get("name")
    if not isinstance(identity, str) or not identity.strip() or len(identity) > 255:
        return None
    if not isinstance(name, str) or not name.strip() or len(name) > name_length:
        return None
    return identity, name


def _map_match_fields(
    game: GameInput, row: Payload, players: dict[str, PlayerInput], champions: dict[str, ChampionInput]
) -> None:
    duration = parse_grid_duration(row.get("duration"))
    game.duration_seconds = duration[0] if duration is not None else None
    game.patch = grid_patch_label(grid_version_name(row.get("titleVersion")))
    seen_players: set[str] = set()
    for team in _entries(row.get("teams"), "invalid_team_set"):
        team_id = _id(team.get("id"))
        lineup = team.get("players")
        if not isinstance(lineup, list):
            continue
        for item in lineup:
            if not isinstance(item, dict):
                continue
            if item.get("__typename") != "GamePlayerStateLol" or item.get("participationStatus") != "active":
                continue
            identity = _named_entity(item, name_length=255)
            if identity is None:
                continue
            player_id, name = identity
            if player_id in seen_players:
                raise GridPilotMappingError("duplicate_active_player")
            seen_players.add(player_id)
            player = players.setdefault(player_id, PlayerInput(external_id=player_id, handle=name))
            if player.handle != name:
                raise GridPilotMappingError("conflicting_player_name")

            character = _named_entity(item.get("character"), name_length=128)
            champion_id = None
            if character is not None:
                champion_id, champion_name = character
                champion = champions.setdefault(
                    champion_id, ChampionInput(external_id=champion_id, name=champion_name)
                )
                if champion.name != champion_name:
                    raise GridPilotMappingError("conflicting_champion_name")
            game.players.append(
                GamePlayerInput(
                    player_external_id=player_id, team_external_id=team_id, champion_external_id=champion_id
                )
            )


def map_grid_match_explorer(central: Payload, state: Payload, *, extracted_at: datetime) -> FixtureDataset:
    """Map the verified fields for one series without fetching, writing or changing the pilot scope."""
    dataset = map_grid_pilot(central, state, extracted_at=extracted_at)
    raw_games = {_id(row.get("id")): row for row in _entries(state.get("games"), "no_games")}
    players: dict[str, PlayerInput] = {}
    champions: dict[str, ChampionInput] = {}
    for game in dataset.series[0].games:
        _map_match_fields(game, raw_games[game.external_id], players, champions)
    dataset.players = list(players.values())
    dataset.champions = list(champions.values())
    dataset.query_version = MATCH_EXPLORER_QUERY_VERSION
    return dataset
