from typing import Any, Literal

from nexus_data_core.validation.timestamps import UtcDatetime
from pydantic import BaseModel, ConfigDict, Field

DataOrigin = Literal["synthetic", "real"]


class ApiModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TeamSummary(ApiModel):
    id: str
    name: str
    acronym: str | None
    score: int | None = None
    won: bool | None = None
    side: str | None = None
    stats: dict[str, int | None] | None = None


class PlayerSummary(ApiModel):
    id: str
    team_id: str | None = None
    handle: str
    role: str | None
    champion: str | None
    kills: int | None
    deaths: int | None
    assists: int | None


class MatchSummary(ApiModel):
    id: str
    external_id: str
    sequence_number: int
    started_at: UtcDatetime | None
    duration_seconds: int | None
    patch: str | None
    status: str
    data_origin: DataOrigin
    tournament: dict[str, str | None]
    series: dict[str, Any]
    teams: list[TeamSummary]
    winner_team_id: str | None


class Provenance(ApiModel):
    provider: str
    external_id: str
    data_origin: DataOrigin
    updated_at: UtcDatetime
    notice: str


class MatchDetail(MatchSummary):
    ended_at: UtcDatetime | None
    players: list[PlayerSummary]
    provenance: Provenance


class FilterCoverage(ApiModel):
    candidate_games: int
    evaluable_games: int
    unknown_games: int


class PaginatedMatches(ApiModel):
    items: list[MatchSummary]
    page: int
    page_size: int
    total: int
    total_pages: int
    filter_coverage: FilterCoverage | None = None


class SeriesDetail(ApiModel):
    id: str
    external_id: str
    start_time: UtcDatetime
    best_of: int | None
    status: str
    data_origin: str
    tournament: dict[str, str | None]
    teams: list[TeamSummary]
    games: list[MatchSummary]


class HealthResponse(ApiModel):
    status: str
    database: str
    mode: str


class CoverageResponse(ApiModel):
    provider: str
    data_origin: str
    entity_type: str
    record_count: int
    earliest_at: UtcDatetime | None
    latest_at: UtcDatetime | None
    completeness_ratio: float | None = Field(description="Metric-specific ratio; see notes")
    notes: str | None
    calculated_at: UtcDatetime
