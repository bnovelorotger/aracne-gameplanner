from pydantic import BaseModel, ConfigDict, Field, model_validator

from nexus_data_core.validation.timestamps import UtcDatetime


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TournamentInput(StrictModel):
    external_id: str
    name: str
    region: str | None = None


class TeamInput(StrictModel):
    external_id: str
    name: str
    acronym: str | None = None


class PlayerInput(StrictModel):
    external_id: str
    handle: str
    role: str | None = None


class ChampionInput(StrictModel):
    external_id: str
    name: str


class GameTeamInput(StrictModel):
    team_external_id: str
    side: str | None = None
    won: bool | None = None
    kills: int | None = Field(default=None, ge=0)
    deaths: int | None = Field(default=None, ge=0)
    gold: int | None = Field(default=None, ge=0)
    towers: int | None = Field(default=None, ge=0)
    dragons: int | None = Field(default=None, ge=0)


class GamePlayerInput(StrictModel):
    player_external_id: str
    team_external_id: str
    champion_external_id: str | None = None
    kills: int | None = Field(default=None, ge=0)
    deaths: int | None = Field(default=None, ge=0)
    assists: int | None = Field(default=None, ge=0)


class GameInput(StrictModel):
    external_id: str
    sequence_number: int = Field(ge=1)
    started_at: UtcDatetime | None = None
    ended_at: UtcDatetime | None = None
    duration_seconds: int | None = Field(default=None, ge=0)
    patch: str | None = None
    winner_team_external_id: str | None = None
    status: str = "completed"
    teams: list[GameTeamInput]
    players: list[GamePlayerInput] = []

    @model_validator(mode="after")
    def validate_relations(self) -> "GameInput":
        team_ids = [team.team_external_id for team in self.teams]
        if len(team_ids) != len(set(team_ids)):
            raise ValueError("game team identifiers must be distinct")
        if self.winner_team_external_id is not None and self.winner_team_external_id not in team_ids:
            raise ValueError("game winner must be a game participant")
        player_ids = [player.player_external_id for player in self.players]
        if len(player_ids) != len(set(player_ids)):
            raise ValueError("game player identifiers must be distinct")
        if any(player.team_external_id not in team_ids for player in self.players):
            raise ValueError("game player team must be a game participant")
        if self.started_at is not None and self.ended_at is not None and self.ended_at < self.started_at:
            raise ValueError("game end must not precede game start")
        return self


class SeriesInput(StrictModel):
    external_id: str
    tournament_external_id: str
    start_time: UtcDatetime
    best_of: int | None = Field(default=None, ge=1)
    status: str = "completed"
    team_external_ids: list[str]
    winner_team_external_id: str | None = None
    team_scores: list[int | None]
    games: list[GameInput]

    @model_validator(mode="after")
    def validate_teams(self) -> "SeriesInput":
        if len(self.team_external_ids) != 2 or len(self.team_scores) != 2:
            raise ValueError("a competitive series must contain exactly two team slots")
        if len(set(self.team_external_ids)) != 2:
            raise ValueError("series team identifiers must be distinct")
        if any(score is not None and score < 0 for score in self.team_scores):
            raise ValueError("series scores must be nonnegative")
        if (
            self.winner_team_external_id is not None
            and self.winner_team_external_id not in self.team_external_ids
        ):
            raise ValueError("series winner must be a series participant")
        game_ids = [game.external_id for game in self.games]
        game_sequences = [game.sequence_number for game in self.games]
        if len(game_ids) != len(set(game_ids)) or len(game_sequences) != len(set(game_sequences)):
            raise ValueError("games must have unique identifiers and sequence numbers within a series")
        participants = set(self.team_external_ids)
        if any(
            team.team_external_id not in participants for game in self.games for team in game.teams
        ):
            raise ValueError("game teams must be series participants")
        return self


class FixtureDataset(StrictModel):
    query_version: str
    generated_at: UtcDatetime
    tournaments: list[TournamentInput]
    teams: list[TeamInput]
    players: list[PlayerInput]
    champions: list[ChampionInput]
    series: list[SeriesInput]
