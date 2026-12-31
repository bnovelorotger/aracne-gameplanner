"""Private, evidence-aware performance profiles over retained canonical Gold facts.

The profile vector is descriptive. It does not estimate individual causal impact or
within-game drivers. Every score is relative to an explicit comparable cohort.
"""

from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from statistics import median
from typing import Any, Literal

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.engine import Connection

from nexus_data_core.competitive_taxonomy import competition_context, stage_context_join
from nexus_data_core.feature_engine import enriched_player_metrics, ratio
from nexus_data_core.gold_assigned_roles import active_assigned_roles, assignment_schema_available
from nexus_data_core.gold_enrichment import (
    active_enrichment_revisions,
    active_facts,
    draft_with_champions,
)
from nexus_data_core.models import Champion, Game, GamePlayer, Player, Series, Team, Tournament
from nexus_data_core.models import enrichment as m

PROFILE_VERSION: Literal["performance-profile-v0"] = "performance-profile-v0"
METRIC_VERSION: Literal["enriched-final-v1"] = "enriched-final-v1"
MIN_ENTITY_GAMES = 10
SUPPORTED_ENTITY_GAMES = 30
MIN_REFERENCE_OBSERVATIONS = 30
MIN_EFFECTIVENESS_ENTITIES = 30

EntityType = Literal["champion", "player", "team"]
Reliability = Literal["insufficient", "provisional", "supported"]


class ProfileRequest(BaseModel):
    """Explicit profile window and hard comparison boundaries."""

    model_config = ConfigDict(frozen=True)

    entity_type: EntityType
    season: int
    entity_id: str | None = None
    patch: str | None = None
    tier: str | None = None
    assigned_role: str | None = None
    region: str | None = None
    competition: str | None = None

    @field_validator("season")
    @classmethod
    def supported_season(cls, value: int) -> int:
        if value not in (2025, 2026):
            raise ValueError("performance-profile-v0 supports seasons 2025 and 2026")
        return value

    @field_validator("assigned_role")
    @classmethod
    def normalize_role(cls, value: str | None) -> str | None:
        if value is None:
            return None
        role = value.strip().upper()
        if role not in {"TOP", "JUNGLE", "MID", "BOTTOM", "SUPPORT"}:
            raise ValueError("assigned_role must be a canonical LoL role")
        return role

    @field_validator("entity_id", "patch", "tier", "region", "competition")
    @classmethod
    def reject_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("profile filters cannot be blank")
        return value


class ProfileContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    season: int
    patch: str | None
    tier: str | None
    assigned_role: str | None
    region: str | None
    competition: str | None
    reference_level: str | None
    role_semantics: Literal["operational_assignment", "not_applicable"]


class ProfileComponent(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: str
    value: float | None
    score: float | None = Field(default=None, ge=0, le=100)
    observations: int = Field(ge=0)
    reference_observations: int = Field(ge=0)
    unit: str


class ProfileAttribute(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: str
    score: float | None = Field(default=None, ge=0, le=100)
    status: Reliability
    components: tuple[ProfileComponent, ...]


class EffectivenessSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    known_results: int = Field(ge=0)
    wins: int = Field(ge=0)
    win_rate_pct: float | None = Field(default=None, ge=0, le=100)
    interval_low_pct: float | None = Field(default=None, ge=0, le=100)
    interval_high_pct: float | None = Field(default=None, ge=0, le=100)
    reference_win_rate_pct: float | None = Field(default=None, ge=0, le=100)
    delta_pct_points: float | None = None
    peer_percentile: float | None = Field(default=None, ge=0, le=100)
    peer_entities: int = Field(ge=0)
    interpretation: str = "Contextual outcome association, not individual causal impact."


class BootstrapInterval(BaseModel):
    model_config = ConfigDict(frozen=True)

    replicates: int = Field(ge=0)
    low: float | None = Field(default=None, ge=0, le=100)
    high: float | None = Field(default=None, ge=0, le=100)
    width: float | None = Field(default=None, ge=0, le=100)
    stable: bool | None


class PerformanceProfile(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: Literal["performance-profile-v0"] = PROFILE_VERSION
    metric_version: Literal["enriched-final-v1"] = METRIC_VERSION
    entity_type: EntityType
    entity_id: str
    label: str
    context: ProfileContext
    observed_games: int = Field(ge=0)
    observed_series: int = Field(ge=0)
    reliability: Reliability
    role_assignment_methods: dict[str, int]
    attributes: tuple[ProfileAttribute, ...]
    effectiveness: EffectivenessSummary
    modules: dict[str, Any]
    stability: dict[str, BootstrapInterval]
    warnings: tuple[str, ...]


class PerformanceProfileBatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: Literal["performance-profile-v0"] = PROFILE_VERSION
    request: ProfileRequest
    profiles: tuple[PerformanceProfile, ...]
    source_observations: int = Field(ge=0)
    window_observations: int = Field(ge=0)
    reference_observations: int = Field(ge=0)
    reference_level: str | None
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProfileObservation:
    entity_id: str
    label: str
    game_id: str
    series_id: str
    team_id: str
    player_id: str | None
    champion_id: str | None
    patch: str | None
    tier: str | None
    region: str | None
    competition: str | None
    assigned_role: str | None
    assignment_method: str | None
    won: bool | None
    metrics: Mapping[str, float | None]


@dataclass(frozen=True, slots=True)
class AttributeDefinition:
    key: str
    components: tuple[tuple[str, str], ...]


PARTICIPANT_ATTRIBUTES = (
    AttributeDefinition("resources", (("gold_per_minute", "gold/min"), ("gold_share_pct", "%"))),
    AttributeDefinition("combat_presence", (("kda", "ratio"), ("kill_participation_pct", "%"))),
    AttributeDefinition("damage_output", (("damage_per_minute", "damage/min"), ("damage_share_pct", "%"))),
    AttributeDefinition("efficiency", (("damage_per_money", "damage/gold"),)),
    AttributeDefinition("information", (("vision_per_minute", "vision/min"),)),
)
TEAM_ATTRIBUTES = (
    AttributeDefinition("resources", (("gold_per_minute", "gold/min"), ("gold_share_pct", "%"))),
    AttributeDefinition("combat_presence", (("kills_per_minute", "kills/min"), ("kill_share_pct", "%"))),
    AttributeDefinition("damage_output", (("damage_per_minute", "damage/min"), ("damage_share_pct", "%"))),
    AttributeDefinition("efficiency", (("damage_per_money", "damage/gold"),)),
    AttributeDefinition("information", (("vision_per_minute", "vision/min"),)),
)


def midrank_percentile(value: float, reference: Sequence[float]) -> float | None:
    """Return a deterministic 0-100 ECDF mid-rank without hiding ties."""
    finite = [item for item in reference if math.isfinite(item)]
    if not finite or not math.isfinite(value):
        return None
    below = sum(item < value for item in finite)
    equal = sum(item == value for item in finite)
    return 100 * (below + 0.5 * equal) / len(finite)


def wilson_interval(wins: int, total: int, z: float = 1.959963984540054) -> tuple[float, float] | None:
    """Return the Wilson score interval as fractions."""
    if total <= 0 or wins < 0 or wins > total:
        return None
    proportion = wins / total
    denominator = 1 + z * z / total
    center = (proportion + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(proportion * (1 - proportion) / total + z * z / (4 * total**2))
    margin /= denominator
    return max(0.0, center - margin), min(1.0, center + margin)


def _year_expression() -> Any:
    return sa.cast(sa.extract("year", Series.start_time), sa.Integer)


def _verified_context() -> Any:
    return competition_context.c.status == "verified"


def _base_conditions(request: ProfileRequest) -> list[Any]:
    conditions = [_year_expression() == request.season, _verified_context()]
    if request.region is not None:
        conditions.append(competition_context.c.region == request.region)
    if request.competition is not None:
        conditions.append(competition_context.c.competition_name == request.competition)
    return conditions


def _participant_statement(conn: Connection, request: ProfileRequest) -> Any:
    active = active_enrichment_revisions(permanent=True)
    players = active_facts(m.player_performance, active, "performance")
    teams = active_facts(m.team_performance, active, "performance")
    derived = enriched_player_metrics(players.c, teams.c, Game.duration_seconds)
    entity_id: Any
    label: Any
    if request.entity_type == "player":
        entity_id = players.c.player_id
        label = Player.handle
    else:
        entity_id = GamePlayer.champion_id
        label = Champion.name

    if assignment_schema_available(conn):
        roles = active_assigned_roles()
        role_join = sa.and_(
            roles.c.game_id == players.c.game_id,
            roles.c.team_id == GamePlayer.team_id,
            roles.c.player_id == players.c.player_id,
        )
        assigned_role = sa.case(
            (roles.c.assignment_status == "assigned", roles.c.assigned_role)
        ).label("assigned_role")
        assignment_method = sa.case(
            (roles.c.assignment_status == "assigned", roles.c.assignment_method)
        ).label("assignment_method")
    else:
        roles = None
        role_join = None
        assigned_role = sa.null().label("assigned_role")
        assignment_method = sa.null().label("assignment_method")

    statement = (
        sa.select(
            entity_id.label("entity_id"),
            label.label("label"),
            players.c.game_id,
            Game.series_id,
            GamePlayer.team_id,
            players.c.player_id,
            GamePlayer.champion_id,
            Game.patch,
            competition_context.c.tier,
            competition_context.c.region,
            competition_context.c.competition_name.label("competition"),
            assigned_role,
            assignment_method,
            sa.case(
                (Game.winner_team_id.is_not(None), Game.winner_team_id == GamePlayer.team_id)
            ).label("won"),
            *(value.label(key) for key, value in derived.items()),
        )
        .select_from(players)
        .join(Game, Game.id == players.c.game_id)
        .join(Series, Series.id == Game.series_id)
        .join(Tournament, Tournament.id == Series.tournament_id)
        .join(
            GamePlayer,
            sa.and_(
                GamePlayer.game_id == players.c.game_id,
                GamePlayer.player_id == players.c.player_id,
            ),
        )
        .join(Player, Player.id == players.c.player_id)
        .outerjoin(Champion, Champion.id == GamePlayer.champion_id)
        .outerjoin(
            teams,
            sa.and_(
                teams.c.revision_id == players.c.revision_id,
                teams.c.game_id == players.c.game_id,
                teams.c.team_id == GamePlayer.team_id,
            ),
        )
        .outerjoin(competition_context, stage_context_join())
        .where(
            entity_id.is_not(None),
            sa.or_(
                players.c.participation_status.is_(None),
                sa.func.lower(players.c.participation_status) != "inactive",
            ),
            *_base_conditions(request),
        )
    )
    if roles is not None and role_join is not None:
        statement = statement.outerjoin(roles, role_join)
    return statement


def _team_statement(request: ProfileRequest) -> Any:
    active = active_enrichment_revisions(permanent=True)
    teams = active_facts(m.team_performance, active, "performance")
    opponent = teams.alias("profile_opponent_performance")
    team_count = (
        sa.select(sa.func.count())
        .select_from(opponent)
        .where(
            opponent.c.revision_id == teams.c.revision_id,
            opponent.c.game_id == teams.c.game_id,
        )
        .correlate(teams)
        .scalar_subquery()
    )
    return (
        sa.select(
            teams.c.team_id.label("entity_id"),
            Team.name.label("label"),
            teams.c.game_id,
            Game.series_id,
            teams.c.team_id,
            sa.null().label("player_id"),
            sa.null().label("champion_id"),
            Game.patch,
            competition_context.c.tier,
            competition_context.c.region,
            competition_context.c.competition_name.label("competition"),
            sa.null().label("assigned_role"),
            sa.null().label("assignment_method"),
            sa.case(
                (Game.winner_team_id.is_not(None), Game.winner_team_id == teams.c.team_id)
            ).label("won"),
            ratio(teams.c.total_money_earned, Game.duration_seconds, 60).label("gold_per_minute"),
            ratio(
                teams.c.total_money_earned,
                teams.c.total_money_earned + opponent.c.total_money_earned,
                100,
            ).label("gold_share_pct"),
            ratio(teams.c.kills, Game.duration_seconds, 60).label("kills_per_minute"),
            ratio(teams.c.kills, teams.c.kills + opponent.c.kills, 100).label("kill_share_pct"),
            ratio(teams.c.damage_dealt, Game.duration_seconds, 60).label("damage_per_minute"),
            ratio(teams.c.damage_dealt, teams.c.damage_dealt + opponent.c.damage_dealt, 100).label(
                "damage_share_pct"
            ),
            ratio(teams.c.damage_dealt, teams.c.total_money_earned).label("damage_per_money"),
            ratio(teams.c.vision_score, Game.duration_seconds, 60).label("vision_per_minute"),
        )
        .select_from(teams)
        .join(Game, Game.id == teams.c.game_id)
        .join(Series, Series.id == Game.series_id)
        .join(Tournament, Tournament.id == Series.tournament_id)
        .join(Team, Team.id == teams.c.team_id)
        .join(
            opponent,
            sa.and_(
                opponent.c.revision_id == teams.c.revision_id,
                opponent.c.game_id == teams.c.game_id,
                opponent.c.team_id != teams.c.team_id,
            ),
        )
        .outerjoin(competition_context, stage_context_join())
        .where(team_count == 2, *_base_conditions(request))
    )


def load_profile_observations(conn: Connection, request: ProfileRequest) -> list[ProfileObservation]:
    """Read retained active revisions at the entity-game grain."""
    statement = (
        _team_statement(request)
        if request.entity_type == "team"
        else _participant_statement(conn, request)
    )
    metric_names = {
        component
        for definition in (TEAM_ATTRIBUTES if request.entity_type == "team" else PARTICIPANT_ATTRIBUTES)
        for component, _ in definition.components
    }
    rows = conn.execute(statement).mappings()
    return [
        ProfileObservation(
            entity_id=row["entity_id"],
            label=row["label"],
            game_id=row["game_id"],
            series_id=row["series_id"],
            team_id=row["team_id"],
            player_id=row["player_id"],
            champion_id=row["champion_id"],
            patch=row["patch"],
            tier=row["tier"],
            region=row["region"],
            competition=row["competition"],
            assigned_role=row["assigned_role"],
            assignment_method=row["assignment_method"],
            won=row["won"],
            metrics={key: _finite_or_none(row[key]) for key in metric_names},
        )
        for row in rows
    ]


def _finite_or_none(value: Any) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _matches_window(row: ProfileObservation, request: ProfileRequest) -> bool:
    return (
        (request.patch is None or row.patch == request.patch)
        and (request.tier is None or row.tier == request.tier)
        and (request.assigned_role is None or row.assigned_role == request.assigned_role)
    )


def _reference_levels(request: ProfileRequest) -> list[tuple[str, str | None, str | None]]:
    role = request.assigned_role
    candidates = [
        ("season_patch_tier_role", request.patch, request.tier),
        ("season_patch_role", request.patch, None),
        ("season_tier_role", None, request.tier),
        ("season_role", None, None),
    ]
    result: list[tuple[str, str | None, str | None]] = []
    seen: set[tuple[str | None, str | None, str | None]] = set()
    for _label, patch, tier in candidates:
        key = patch, tier, role
        if key in seen:
            continue
        seen.add(key)
        active = [part for part, value in (("patch", patch), ("tier", tier), ("role", role)) if value]
        result.append(("season_" + "_".join(active) if active else "season", patch, tier))
    return result


def _reference_rows(
    rows: Sequence[ProfileObservation], request: ProfileRequest, definitions: Sequence[AttributeDefinition]
) -> tuple[list[ProfileObservation], str | None]:
    required = {key for definition in definitions for key, _ in definition.components}
    for label, patch, tier in _reference_levels(request):
        candidate = [
            row
            for row in rows
            if (patch is None or row.patch == patch)
            and (tier is None or row.tier == tier)
            and (request.assigned_role is None or row.assigned_role == request.assigned_role)
        ]
        if candidate and all(
            sum(row.metrics.get(key) is not None for row in candidate) >= MIN_REFERENCE_OBSERVATIONS
            for key in required
        ):
            return candidate, label
    return [], None


def _reliability(games: int) -> Reliability:
    if games < MIN_ENTITY_GAMES:
        return "insufficient"
    if games < SUPPORTED_ENTITY_GAMES:
        return "provisional"
    return "supported"


def _attribute(
    definition: AttributeDefinition,
    rows: Sequence[ProfileObservation],
    reference: Sequence[ProfileObservation],
) -> ProfileAttribute:
    components = []
    scores = []
    for key, unit in definition.components:
        values = [value for row in rows if (value := row.metrics.get(key)) is not None]
        reference_values = [
            value for row in reference if (value := row.metrics.get(key)) is not None
        ]
        aggregate = float(median(values)) if values else None
        score = (
            midrank_percentile(aggregate, reference_values)
            if aggregate is not None
            and len(values) >= MIN_ENTITY_GAMES
            and len(reference_values) >= MIN_REFERENCE_OBSERVATIONS
            else None
        )
        components.append(
            ProfileComponent(
                key=key,
                value=_round(aggregate),
                score=_round(score),
                observations=len(values),
                reference_observations=len(reference_values),
                unit=unit,
            )
        )
        if score is not None:
            scores.append(score)
    complete = len(scores) == len(definition.components)
    games = len({row.game_id for row in rows})
    return ProfileAttribute(
        key=definition.key,
        score=_round(sum(scores) / len(scores)) if complete else None,
        status=_reliability(games) if complete else "insufficient",
        components=tuple(components),
    )


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 4)


def _effectiveness(
    rows: Sequence[ProfileObservation], reference: Sequence[ProfileObservation]
) -> EffectivenessSummary:
    outcomes = [row.won for row in rows if row.won is not None]
    wins = sum(outcomes)
    total = len(outcomes)
    rate = 100 * wins / total if total else None
    reference_outcomes = [row.won for row in reference if row.won is not None]
    reference_rate = 100 * sum(reference_outcomes) / len(reference_outcomes) if reference_outcomes else None
    peers: defaultdict[str, list[bool]] = defaultdict(list)
    for row in reference:
        if row.won is not None:
            peers[row.entity_id].append(row.won)
    peer_rates = [
        100 * sum(values) / len(values)
        for values in peers.values()
        if len(values) >= MIN_ENTITY_GAMES
    ]
    interval = wilson_interval(wins, total)
    return EffectivenessSummary(
        known_results=total,
        wins=wins,
        win_rate_pct=_round(rate),
        interval_low_pct=_round(100 * interval[0]) if interval else None,
        interval_high_pct=_round(100 * interval[1]) if interval else None,
        reference_win_rate_pct=_round(reference_rate),
        delta_pct_points=_round(rate - reference_rate)
        if rate is not None and reference_rate is not None
        else None,
        peer_percentile=_round(midrank_percentile(rate, peer_rates))
        if rate is not None and total >= MIN_ENTITY_GAMES and len(peer_rates) >= MIN_EFFECTIVENESS_ENTITIES
        else None,
        peer_entities=len(peer_rates),
    )


def _basic_modules(entity_type: EntityType, rows: Sequence[ProfileObservation]) -> dict[str, Any]:
    roles = Counter(row.assigned_role for row in rows if row.assigned_role is not None)
    champions = Counter(row.champion_id for row in rows if row.champion_id is not None)
    if entity_type == "team":
        return {"role_semantics": "not_applicable"}
    modules: dict[str, Any] = {
        "role_distribution": dict(sorted(roles.items())),
        "role_semantics": "operational_assignment",
    }
    if entity_type == "player":
        modules["champion_pool"] = {
            "observed_champions": len(champions),
            "most_played_share_pct": _round(100 * max(champions.values()) / sum(champions.values()))
            if champions
            else None,
        }
    elif entity_type == "champion":
        modules["observed_players"] = len({row.player_id for row in rows if row.player_id})
        modules["observed_teams"] = len({row.team_id for row in rows})
    return modules


def _quantile(values: Sequence[float], probability: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def _bootstrap(
    rows: Sequence[ProfileObservation],
    reference: Sequence[ProfileObservation],
    definitions: Sequence[AttributeDefinition],
    replicates: int,
    seed: int,
) -> dict[str, BootstrapInterval]:
    if replicates <= 0:
        return {}
    series: defaultdict[str, list[ProfileObservation]] = defaultdict(list)
    for row in rows:
        series[row.series_id].append(row)
    keys = sorted(series)
    if not keys:
        return {}
    generator = random.Random(f"{seed}:{rows[0].entity_id}")
    samples: defaultdict[str, list[float]] = defaultdict(list)
    for _ in range(replicates):
        selected = [generator.choice(keys) for _ in keys]
        sampled = [row for key in selected for row in series[key]]
        for definition in definitions:
            result = _attribute(definition, sampled, reference)
            if result.score is not None:
                samples[definition.key].append(result.score)
    intervals = {}
    for definition in definitions:
        values = samples[definition.key]
        low = _quantile(values, 0.05)
        high = _quantile(values, 0.95)
        width = high - low if low is not None and high is not None else None
        intervals[definition.key] = BootstrapInterval(
            replicates=len(values),
            low=_round(low),
            high=_round(high),
            width=_round(width),
            stable=width <= 20 if width is not None else None,
        )
    return intervals


def score_profile_observations(
    observations: Sequence[ProfileObservation],
    request: ProfileRequest,
    *,
    extra_modules: Mapping[str, Mapping[str, Any]] | None = None,
    bootstrap_replicates: int = 0,
    bootstrap_seed: int = 20261214,
) -> PerformanceProfileBatch:
    """Build deterministic profiles from already authorized entity-game observations."""
    if bootstrap_replicates < 0:
        raise ValueError("bootstrap_replicates cannot be negative")
    if bootstrap_replicates and request.entity_id is None:
        raise ValueError("bootstrap requires one explicit entity_id")
    definitions = TEAM_ATTRIBUTES if request.entity_type == "team" else PARTICIPANT_ATTRIBUTES
    source_rows = list(observations)
    window = [row for row in source_rows if _matches_window(row, request)]
    reference, reference_level = _reference_rows(source_rows, request, definitions)
    groups: defaultdict[str, list[ProfileObservation]] = defaultdict(list)
    for row in window:
        if request.entity_id is None or row.entity_id == request.entity_id:
            groups[row.entity_id].append(row)

    profiles = []
    for entity_id, rows in sorted(groups.items(), key=lambda item: (item[1][0].label.casefold(), item[0])):
        games = len({row.game_id for row in rows})
        reliability = _reliability(games)
        warnings = []
        if reference_level is None:
            warnings.append("No reference cohort has all required component denominators.")
        if reliability == "insufficient":
            warnings.append("Fewer than 10 eligible games; attribute scores are withheld.")
        elif reliability == "provisional":
            warnings.append("Between 10 and 29 eligible games; scores are provisional.")
        if request.entity_type != "team" and request.assigned_role is not None:
            warnings.append(
                "Role-conditioned values use operational assigned_role, not confirmed played_role."
            )
        methods = Counter(row.assignment_method for row in rows if row.assignment_method is not None)
        modules = _basic_modules(request.entity_type, rows)
        if extra_modules and entity_id in extra_modules:
            modules.update(extra_modules[entity_id])
        attributes = tuple(_attribute(definition, rows, reference) for definition in definitions)
        stability = _bootstrap(rows, reference, definitions, bootstrap_replicates, bootstrap_seed)
        unstable = {key for key, interval in stability.items() if interval.stable is False}
        if unstable:
            warnings.append(
                "At least one 90% series-clustered bootstrap interval exceeds 20 score points."
            )
            if reliability == "supported":
                reliability = "provisional"
            attributes = tuple(
                attribute.model_copy(update={"status": "provisional"})
                if attribute.key in unstable and attribute.score is not None
                else attribute
                for attribute in attributes
            )
        profiles.append(
            PerformanceProfile(
                entity_type=request.entity_type,
                entity_id=entity_id,
                label=rows[0].label,
                context=ProfileContext(
                    season=request.season,
                    patch=request.patch,
                    tier=request.tier,
                    assigned_role=request.assigned_role,
                    region=request.region,
                    competition=request.competition,
                    reference_level=reference_level,
                    role_semantics="not_applicable"
                    if request.entity_type == "team"
                    else "operational_assignment",
                ),
                observed_games=games,
                observed_series=len({row.series_id for row in rows}),
                reliability=reliability,
                role_assignment_methods=dict(sorted(methods.items())),
                attributes=attributes,
                effectiveness=_effectiveness(rows, reference),
                modules=modules,
                stability=stability,
                warnings=tuple(warnings),
            )
        )
    batch_warnings = (
        "Final-state profiles describe observed performance and contextual outcomes; "
        "they do not prove win drivers.",
        "Unknown values remain null and objective or draft absence is never inferred from a missing row.",
    )
    return PerformanceProfileBatch(
        request=request,
        profiles=tuple(profiles),
        source_observations=len(source_rows),
        window_observations=len(window),
        reference_observations=len(reference),
        reference_level=reference_level,
        warnings=batch_warnings,
    )


def _contextual_statement(request: ProfileRequest, columns: Iterable[Any]) -> Any:
    return (
        sa.select(*columns)
        .select_from(Game)
        .join(Series, Series.id == Game.series_id)
        .join(Tournament, Tournament.id == Series.tournament_id)
        .outerjoin(competition_context, stage_context_join())
        .where(*_base_conditions(request))
    )


def _window_conditions(request: ProfileRequest) -> list[Any]:
    conditions = []
    if request.patch is not None:
        conditions.append(Game.patch == request.patch)
    if request.tier is not None:
        conditions.append(competition_context.c.tier == request.tier)
    return conditions


def _team_lineup_modules(conn: Connection, request: ProfileRequest) -> dict[str, dict[str, Any]]:
    statement = _contextual_statement(
        request,
        (
            GamePlayer.game_id,
            GamePlayer.team_id,
            GamePlayer.player_id,
            GamePlayer.champion_id,
        ),
    ).join(GamePlayer, GamePlayer.game_id == Game.id).where(*_window_conditions(request))
    lineups: defaultdict[str, defaultdict[str, list[tuple[str, str | None]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for row in conn.execute(statement).mappings():
        lineups[row["team_id"]][row["game_id"]].append((row["player_id"], row["champion_id"]))
    result = {}
    for team_id, games in lineups.items():
        player_lineups = [tuple(sorted(player for player, _ in members)) for members in games.values()]
        result[team_id] = {
            "lineup_continuity": {
                "observed_players": len({player for members in games.values() for player, _ in members}),
                "observed_champions": len(
                    {champion for members in games.values() for _, champion in members if champion}
                ),
                "distinct_lineups": len(set(player_lineups)),
                "repeated_lineups": sum(count >= 2 for count in Counter(player_lineups).values()),
            }
        }
    return result


def _draft_modules(conn: Connection, request: ProfileRequest) -> dict[str, dict[str, Any]]:
    if request.entity_type not in {"champion", "team"}:
        return {}
    active = active_enrichment_revisions(permanent=True)
    draft = draft_with_champions(active)
    entity = draft.c.resolved_champion_id if request.entity_type == "champion" else draft.c.team_id
    action = sa.func.lower(draft.c.action_type)
    statement = (
        _contextual_statement(
            request,
            (
                entity.label("entity_id"),
                action.label("action"),
                sa.func.count().label("observed_actions"),
                sa.func.count(sa.distinct(draft.c.game_id)).label("games_with_action"),
            ),
        )
        .join(draft, draft.c.game_id == Game.id)
        .where(
            entity.is_not(None),
            action.in_(("pick", "ban")),
            draft.c.normalized_order.is_not(None),
            *_window_conditions(request),
        )
        .group_by(entity, action)
    )
    values: defaultdict[str, dict[str, Any]] = defaultdict(dict)
    for row in conn.execute(statement).mappings():
        values[row["entity_id"]][row["action"]] = {
            "observed_actions": row["observed_actions"],
            "games_with_action": row["games_with_action"],
        }
    return {
        entity_id: {
            "draft_observations": actions,
            "draft_denominator_note": (
                "Positive observed actions only; absence and opportunity are not inferred."
            ),
            "draft_role_scope": "role-unconditioned" if request.assigned_role else "selected window",
        }
        for entity_id, actions in values.items()
    }


def _team_objective_modules(conn: Connection, request: ProfileRequest) -> dict[str, dict[str, Any]]:
    if request.entity_type != "team":
        return {}
    active = active_enrichment_revisions(permanent=True)
    objectives = active_facts(m.team_objectives, active, "objectives")
    statement = (
        _contextual_statement(
            request,
            (
                objectives.c.team_id.label("entity_id"),
                objectives.c.provider_type,
                sa.func.sum(objectives.c.completion_count).label("observed_completions"),
                sa.func.count(sa.distinct(objectives.c.game_id)).label("games_with_entry"),
                sa.func.count().filter(objectives.c.completion_count == 0).label("explicit_zero_entries"),
            ),
        )
        .join(objectives, objectives.c.game_id == Game.id)
        .where(
            objectives.c.count_status == "observed",
            objectives.c.completion_count.is_not(None),
            *_window_conditions(request),
        )
        .group_by(objectives.c.team_id, objectives.c.provider_type)
    )
    values: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in conn.execute(statement).mappings():
        values[row["entity_id"]].append(
            {
                "provider_type": row["provider_type"],
                "observed_completions": row["observed_completions"],
                "games_with_entry": row["games_with_entry"],
                "explicit_zero_entries": row["explicit_zero_entries"],
            }
        )
    return {
        entity_id: {
            "objective_signature": sorted(entries, key=lambda item: item["provider_type"]),
            "objective_denominator_note": "Observed entries only; a missing type remains unknown.",
        }
        for entity_id, entries in values.items()
    }


def _merge_modules(*sources: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    merged: defaultdict[str, dict[str, Any]] = defaultdict(dict)
    for source in sources:
        for entity_id, values in source.items():
            merged[entity_id].update(values)
    return dict(merged)


def build_performance_profiles(
    conn: Connection,
    request: ProfileRequest,
    *,
    bootstrap_replicates: int = 0,
    bootstrap_seed: int = 20261214,
) -> PerformanceProfileBatch:
    """Run the complete private profile flow against retained active Gold revisions."""
    observations = load_profile_observations(conn, request)
    modules = _merge_modules(
        _team_lineup_modules(conn, request) if request.entity_type == "team" else {},
        _draft_modules(conn, request),
        _team_objective_modules(conn, request),
    )
    return score_profile_observations(
        observations,
        request,
        extra_modules=modules,
        bootstrap_replicates=bootstrap_replicates,
        bootstrap_seed=bootstrap_seed,
    )
