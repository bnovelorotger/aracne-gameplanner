from datetime import UTC, datetime

from nexus_data_core.validation.schemas import (
    FixtureDataset,
    GameInput,
    GameTeamInput,
    SeriesInput,
    TeamInput,
    TournamentInput,
)

type Payload = dict[str, object]
PILOT_QUERY_VERSION = "grid-worlds-pilot-v1"


class GridPilotMappingError(ValueError):
    """A fixed diagnostic code. Never include a provider value in this exception."""


def _object(value: object, error: str) -> Payload:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise GridPilotMappingError(error)
    return value


def _entries(value: object, error: str) -> list[Payload]:
    if not isinstance(value, list) or not value:
        raise GridPilotMappingError(error)
    return [_object(row, error) for row in value]


def _text(value: object, error: str, *, length: int = 255) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > length:
        raise GridPilotMappingError(error)
    return value


def _id(value: object) -> str:
    if type(value) is int:
        value = str(value)
    return _text(value, "invalid_provider_id")


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise GridPilotMappingError("invalid_timestamp")
    try:
        when = datetime.fromisoformat(value)
        if when.utcoffset() is not None:
            return when.astimezone(UTC)
    except (ValueError, OverflowError):
        pass
    raise GridPilotMappingError("invalid_timestamp")


def _optional_stat(value: object) -> int | None:
    if value is None:
        return None
    if type(value) is not int or not 0 <= value <= 2_147_483_647:
        raise GridPilotMappingError("invalid_integer_stat")
    return value


def _team_states(value: object, expected: set[str]) -> dict[str, Payload]:
    entries = _entries(value, "invalid_team_set")
    result = {_id(item.get("id")): item for item in entries}
    if len(entries) != 2 or set(result) != expected:
        raise GridPilotMappingError("invalid_team_set")
    return result


def _win(value: object) -> bool | None:
    if value is not None and type(value) is not bool:
        raise GridPilotMappingError("invalid_win_state")
    return value


def _winner(teams: dict[str, Payload]) -> str | None:
    winners = [team_id for team_id, team in teams.items() if _win(team.get("won")) is True]
    if len(winners) > 1:
        raise GridPilotMappingError("conflicting_winners")
    return next(iter(winners), None)


def _game(row: Payload, participants: set[str]) -> GameInput:
    if row.get("finished") is not True:
        raise GridPilotMappingError("game_not_finished")
    number = row.get("sequenceNumber")
    if type(number) is not int or not 1 <= number <= 2_147_483_647:
        raise GridPilotMappingError("invalid_game_order")
    states = _team_states(row.get("teams"), participants)
    started_at = row.get("startedAt")
    return GameInput(
        external_id=_id(row.get("id")),
        sequence_number=number,
        started_at=_timestamp(started_at) if started_at is not None else None,
        winner_team_external_id=_winner(states),
        teams=[
            GameTeamInput(
                team_external_id=team_id,
                won=_win(stats.get("won")),
                kills=_optional_stat(stats.get("kills")),
                deaths=_optional_stat(stats.get("deaths")),
            )
            for team_id, stats in states.items()
        ],
    )


def map_grid_pilot(central: Payload, state: Payload, *, extracted_at: datetime) -> FixtureDataset:
    """Map one completed LoL series in memory. This function performs no I/O."""
    series_id = _id(central.get("id"))
    if series_id != _id(state.get("id")):
        raise GridPilotMappingError("series_identity_mismatch")
    if state.get("finished") is not True or state.get("valid") is not True:
        raise GridPilotMappingError("series_not_finished_valid")
    if extracted_at.utcoffset() is None:
        raise GridPilotMappingError("invalid_extraction_timestamp")

    tournament = _object(central.get("tournament"), "invalid_tournament")
    tournament_id = _id(tournament.get("id"))
    bases = [
        _object(row.get("baseInfo"), "invalid_team_set")
        for row in _entries(central.get("teams"), "invalid_team_set")
    ]
    teams = [
        TeamInput(external_id=_id(row.get("id")), name=_text(row.get("name"), "invalid_team_name"))
        for row in bases
    ]
    team_ids = [team.external_id for team in teams]
    participant_ids = set(team_ids)
    states = _team_states(state.get("teams"), participant_ids)
    if len(teams) != 2:
        raise GridPilotMappingError("invalid_team_set")

    games = [_game(row, participant_ids) for row in _entries(state.get("games"), "no_games")]
    games.sort(key=lambda game: game.sequence_number)
    if [game.sequence_number for game in games] != list(range(1, len(games) + 1)):
        raise GridPilotMappingError("invalid_game_order")
    if len({game.external_id for game in games}) != len(games):
        raise GridPilotMappingError("duplicate_game_id")

    return FixtureDataset(
        query_version=PILOT_QUERY_VERSION,
        generated_at=extracted_at,
        tournaments=[
            TournamentInput(
                external_id=tournament_id,
                name=_text(tournament.get("name"), "invalid_tournament"),
            )
        ],
        teams=teams,
        players=[],
        champions=[],
        series=[
            SeriesInput(
                external_id=series_id,
                tournament_external_id=tournament_id,
                start_time=_timestamp(central.get("startTimeScheduled")),
                team_external_ids=team_ids,
                winner_team_external_id=_winner(states),
                team_scores=[_optional_stat(states[team_id].get("score")) for team_id in team_ids],
                games=games,
            )
        ],
    )
