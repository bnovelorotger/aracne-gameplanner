"""Read contracts for bounded, retrospective draft preparation."""

from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[str, Field(min_length=1, max_length=36, pattern=r"^\S+$")]
Label = Annotated[str, Field(min_length=1, max_length=128, pattern=r"\S")]
Patch = Annotated[str, Field(min_length=1, max_length=32, pattern=r"\S")]
Origin = Literal["synthetic", "real"]
Side = Literal["blue", "red"]
Lineup = Annotated[list[Identifier], Field(min_length=5, max_length=5)]
Metric = Literal[
    "pick",
    "against",
    "duo",
    "trio",
    "ban_made",
    "ban_faced",
    "first_team_pick",
    "first_global_pick",
    "lineup",
    "composition",
    "response",
    "role_pool",
    "role_player",
    "player_use",
    "head_to_head",
]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


LineupFilter = Lineup | Annotated[list[Lineup], Field(min_length=1)]


def roster_keys(value: LineupFilter | None) -> set[tuple[str, ...]]:
    if not value:
        return set()
    groups = [value] if isinstance(value[0], str) else value
    return {tuple(sorted(group)) for group in groups}


class LeagueScope(Request):
    competitions: list[Label] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def unique_codes(self) -> Self:
        if self.competitions and (self.competition or len(set(self.competitions)) != len(self.competitions)):
            raise ValueError("Select distinct competitions")
        return self

    tier: Literal["Tier 1", "Tier 2", "Tier 3"] | None = None
    competition: Label | None = None
    season: Label | None = None
    calendar_year: Annotated[int, Field(ge=2000, le=2100, strict=True)] | None = None
    edition: Label | None = None


class Context(Request):
    own_scope: LeagueScope | None = None
    rival_scope: LeagueScope | None = None
    category: Label | None = None
    competition: Label | None
    calendar_year: Annotated[int, Field(ge=2000, le=2100, strict=True)] | None
    season: Label | None
    rival_id: Identifier
    own_id: Identifier | None = None
    # Null selects the whole patch history. [null] isolates games without a patch.
    patches: list[Patch | None] | None = Field(min_length=1)
    reference_patch: Patch | None = None
    date_from: date | None = None
    date_to: date | None = None
    history_side: Side | None = None
    format_label: Patch | None = None
    rival_lineup: LineupFilter | None = None
    own_lineup: LineupFilter | None = None

    @model_validator(mode="after")
    def valid_context(self) -> Self:
        if self.reference_patch and self.patches and self.reference_patch not in self.patches:
            raise ValueError("Reference patch outside sample")
        if self.own_scope and not self.own_id:
            raise ValueError("Own scope requires a team")
        if self.own_id == self.rival_id or (self.own_lineup and not self.own_id):
            raise ValueError("Select distinct teams before specifying their lineups")
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("Start must precede end")
        if self.patches and len(set(self.patches)) != len(self.patches):
            raise ValueError("Duplicate values")
        for value in (self.rival_lineup, self.own_lineup):
            if value:
                keys = roster_keys(value)
                if len(keys) != (1 if isinstance(value[0], str) else len(value)) or any(
                    len(set(key)) != 5 for key in keys
                ):
                    raise ValueError("Select distinct lineups of five different players")
        return self


class EvidenceRequest(Request):
    context: Context
    stamp: str = Field(pattern=r"^[a-f0-9]{64}$")
    selector: str = Field(pattern=r"^[a-f0-9]{32}$")
    subset: Literal["positive", "partial", "comparable", "complete"] = "positive"
    page: int = Field(default=1, ge=1, le=100000, strict=True)
    page_size: int = Field(default=25, ge=1, le=100, strict=True)


class Name(BaseModel):
    id: str
    name: str


class PatchOption(BaseModel):
    patch: str | None
    games: int
    latest: datetime | None


class TeamOption(Name):
    acronym: str | None = None
    patches: list[PatchOption]


class Edition(BaseModel):
    tier: str | None = None
    edition: str | None = None
    category: str
    competition: str
    calendar_year: int
    season: str
    teams: list[TeamOption]
    formats: list[str]


class Options(BaseModel):
    origin: Origin
    editions: list[Edition]
    champions: list[Name]


class Support(BaseModel):
    games: int
    series: int


class Record(BaseModel):
    games: int
    outcomes: int
    wins: int | None
    lower: float | None = None
    upper: float | None = None


class Axis(BaseModel):
    name: str
    overall: float | None
    victories: float | None
    games: int
    wins: int
    highlighted: bool


class Partners(BaseModel):
    names: list[str]
    games: int


class MatchResult(BaseModel):
    side: Side | None = None
    opponent: Name
    won: bool | None


class Row(BaseModel):
    partners: list[Partners] | None = None
    latest_game: datetime | None = None
    member_slots: list[list[int]] | None = None
    member_ban_games: int | None = None
    record: Record | None = None
    weighted_rate: float | None = None
    members: list[str] = []
    splits: dict[str, Record] = {}
    selector: str
    label: str
    champion_id: str | None = None
    role: str | None = None
    player_id: str | None = None
    positive: Support
    partial: Support
    # Slot counts describe structurally qualified appearances only.
    slots: list[int] | None = None
    players: list[str] = []
    roles: list[str] = []
    lineup_ids: list[str] = []


class Replay(BaseModel):
    series: int
    baseline_hits: int
    recent_hits: int
    use_recent: bool


class DraftTurn(BaseModel):
    champion: str | None
    kind: Literal["pick", "ban"]
    side: Side | None


class LineupChoice(BaseModel):
    lineup_ids: list[str]
    label: str
    positive: Support
    latest_game: datetime | None


class LineupMenu(BaseModel):
    origin: Origin
    own: list[LineupChoice]
    rival: list[LineupChoice]


class Table(BaseModel):
    opposing_block: list[str] | None = None
    draft_indices: list[int] = []
    response_turns: list[int] = []
    opposing_turns: list[int] = []
    before: bool = False
    replay: Replay | None = None
    metric: Metric
    group: str | None = None
    comparable: Support
    rows: list[Row]
    small_sample: bool
    partial_coverage: bool


class BanHistory(BaseModel):
    games: int
    # Sparse normalized action orders by champion and perspective.
    counts: dict[str, dict[str, dict[int, int]]] = {}

    def add(self, kind: str, champion: str, order: int) -> None:
        slots = self.counts.setdefault(kind, {}).setdefault(champion, {})
        slots[order] = slots.get(order, 0) + 1


class Window(BaseModel):
    matchup_counts: dict[str, dict[str, list[int]]] | None = None
    ban_history: BanHistory | None = None
    draft_results: list[MatchResult] = []
    drafts: list[list[DraftTurn]] = []
    lineup_choices: list[LineupChoice] = []
    reference_patch: str | None = None
    combined: bool = False
    axes: list[Axis] = []
    record: Record | None = None
    team: Name
    patch: str | None
    all_patches: bool = False
    candidate: Support
    earliest: datetime | None
    latest: datetime | None
    exclusions: dict[str, int]
    tables: list[Table]


class Report(BaseModel):
    aggregate_only: bool = False
    ban_b12: bool = False
    ban_meta: BanHistory | None = None
    cost_limits: tuple[int, int] | None = None
    standard_hybrid: bool = False
    fearless_risk: bool = False
    fearless_cost_limits: tuple[int, int] | None = None
    urgency_weights: tuple[float, float, float, float, float] | None = None
    version: Literal["draft-observation-v1"] = "draft-observation-v1"
    origin: Origin
    context: Context
    stamp: str
    windows: list[Window]
    combined: list[Window] = []


class TurnCounts(BaseModel):
    champion: str
    counts: list[int]


class Example(BaseModel):
    opponent_id: str | None = None
    draft: list[DraftTurn] = []
    highlights: list[int] = []
    won: bool | None = None
    game_id: str
    competition: str | None
    season: str | None
    patch: str | None
    series_id: str
    sequence_number: int
    started_at: datetime | None
    opponent: str
    side: Side | None
    format_label: str | None
    order: int | None = None
    player: str | None = None
    assigned_role: str | None = None
    played_role: str | None = None
    assignment_method: str | None = None
    lineup_consistency: str | None = None


class Evidence(BaseModel):
    turn_counts: list[TurnCounts] = []
    origin: Origin
    stamp: str
    selector: str
    total: Support
    page: int
    page_size: int
    items: list[Example]
