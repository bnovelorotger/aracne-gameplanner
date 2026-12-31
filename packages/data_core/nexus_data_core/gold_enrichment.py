"""Reusable serving policy for versioned historical enrichment."""

from datetime import UTC, date, datetime, time
from itertools import groupby
from operator import itemgetter
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import CTE

from nexus_data_core.competitive_taxonomy import (
    DIMENSIONS,
    competition_context,
    context_conditions,
    facet_value,
    stage_context_join,
)
from nexus_data_core.feature_engine import ENRICHED_METHOD_VERSION, enriched_player_metrics, ratio
from nexus_data_core.gold_assigned_roles import active_assigned_roles, assignment_schema_available
from nexus_data_core.gold_roles import (
    active_game_roles,
    attach_pick_roles,
    detail_roles,
    role_schema_available,
)
from nexus_data_core.match_queries import game_metric
from nexus_data_core.models import (
    Champion,
    Game,
    GamePlayer,
    GameTeam,
    Player,
    Series,
    SeriesTeam,
    Team,
    Tournament,
)
from nexus_data_core.models import enrichment as m
from nexus_data_core.models import history as h
from nexus_data_core.models.roles import COMPLETE

GAME_RANGES = (
    "duration_seconds",
    "total_kills",
    "absolute_gold_difference",
    "absolute_kill_difference",
    "absolute_tower_difference",
    "absolute_dragon_difference",
)
TEAM_CORE_RANGES = ("kills", "deaths", "towers", "dragons")
TEAM_ENRICHED_RANGES = ("total_money_earned", "net_worth", "damage_dealt", "vision_score")
PLAYER_CORE_RANGES = (
    "kills",
    "deaths",
    "assists_given",
    "total_money_earned",
    "damage_dealt",
    "vision_score",
    "experience_points",
)
PLAYER_DERIVED_RANGES = (
    "kda",
    "kill_participation_pct",
    "gold_share_pct",
    "damage_share_pct",
    "gold_per_minute",
    "damage_per_minute",
    "vision_per_minute",
    "damage_per_money",
)
MetricRange = tuple[str, float | None, float | None]


def range_conditions(metric: Any, requested: MetricRange) -> list:
    _, minimum, maximum = requested
    bounds = []
    if minimum is not None:
        bounds.append(metric >= minimum)
    if maximum is not None:
        bounds.append(metric <= maximum)
    return bounds


def canonical_page(
    conn: Connection,
    scope: Any,
    matches: Any,
    comparable: Any,
    sort_field: str,
    descending: bool,
    page: int,
    page_size: int,
) -> tuple[list[dict[str, Any]], int, int]:
    """Share one actor classification and hydrate only the requested game IDs."""
    game_id = scope.selected_columns.id
    sort_value = scope.selected_columns[sort_field]
    candidates = (
        scope.with_only_columns(game_id, sort_value.label("sort_value"))
        .select_from(Game)
        .add_columns(matches.label("is_match"), comparable.label("is_comparable"))
        .cte("canonical_search_candidates")
        .prefix_with("MATERIALIZED")
    )
    counts = sa.select(
        sa.func.count().filter(candidates.c.is_match).label("match_count"),
        sa.func.count().filter(candidates.c.is_comparable | candidates.c.is_match).label("evaluable_count"),
    ).cte("canonical_search_counts")

    def ordering(columns: Any) -> tuple:
        value = columns.sort_value
        return (value.desc() if descending else value.asc()).nulls_last(), columns.id

    members = (
        sa.select(candidates.c.id, candidates.c.sort_value)
        .where(candidates.c.is_match)
        .order_by(*ordering(candidates.c))
        .limit(page_size)
        .offset((page - 1) * page_size)
        .subquery("canonical_search_page")
    )
    rows = (
        conn.execute(
            sa.select(counts.c.match_count, counts.c.evaluable_count, *members.c)
            .select_from(counts.outerjoin(members, sa.true()))
            .order_by(*ordering(members.c))
        )
        .mappings()
        .all()
    )
    ids = [row["id"] for row in rows if row["id"] is not None]
    values = {}
    if ids:
        values = {row["id"]: dict(row) for row in conn.execute(scope.where(Game.id.in_(ids))).mappings()}
    return [values[id_] for id_ in ids], rows[0]["match_count"], rows[0]["evaluable_count"]


def active_enrichment_revisions(
    *, now: datetime | None = None, permanent: bool = False, series_id: str | None = None
) -> CTE:
    """Resolve the checkpoint's exact revision under the current serving grant."""
    at = now or datetime.now(UTC)
    query = (
        sa.select(
            m.revisions.c.id.label("revision_id"),
            m.jobs.c.series_id,
            m.jobs.c.group_name,
            m.revisions.c.number,
            m.revisions.c.observed_at,
            m.revisions.c.query_version,
        )
        .join(
            m.jobs,
            sa.and_(m.jobs.c.id == m.revisions.c.job_id, m.jobs.c.revision_number == m.revisions.c.number),
        )
        .join(Series, Series.id == m.jobs.c.series_id)
    )
    if series_id is not None:
        query = query.where(m.jobs.c.series_id == series_id)
    if permanent:
        return (
            query.join(h.sources, h.sources.c.revision_id == m.revisions.c.id)
            .join(h.campaign, h.campaign.c.id == h.sources.c.campaign_id)
            .join(h.retention, h.retention.c.id == h.campaign.c.retention_id)
            .where(
                h.retention.c.revoked_at.is_(None),
                h.retention.c.origin == Series.data_origin,
                h.retention.c.provider == Series.provider,
            )
            .cte("active_enrichment_revisions")
        )
    return (
        query.join(
            m.scope,
            sa.and_(
                m.scope.c.id == 1,
                m.scope.c.provider == Series.provider,
                m.scope.c.origin == Series.data_origin,
            ),
        )
        .where(m.scope.c.status == "active", m.scope.c.expires_at > at)
        .cte("active_enrichment_revisions")
    )


def permit_scope(conn: Connection, now: datetime | None = None, *, permanent: bool = False) -> bool:
    if permanent:
        return (
            conn.scalar(
                sa.select(h.retention.c.id).where(h.retention.c.id == 1, h.retention.c.revoked_at.is_(None))
            )
            is not None
        )
    return (
        conn.scalar(
            sa.select(m.scope.c.id).where(
                m.scope.c.id == 1,
                m.scope.c.status == "active",
                m.scope.c.expires_at > (now or datetime.now(UTC)),
            )
        )
        is not None
    )


def active_facts(table: sa.Table, active: CTE, group: str, *, game_ids: list[str] | None = None) -> CTE:
    query = sa.select(*table.c).join(
        active, sa.and_(active.c.revision_id == table.c.revision_id, active.c.group_name == group)
    )
    if game_ids is not None:
        query = query.where(table.c.game_id.in_(game_ids))
    return query.cte(f"active_{table.name}")


def _canonical_counts(conn: Connection, active: CTE, state: dict[str, Any]) -> None:
    # Count games once across all groups, retaining the original join multiplicity
    # within each group. Absent groups must stay absent from coverage.
    groups = ("draft", "objectives", "performance")
    row = conn.execute(
        sa.select(
            sa.func.count(sa.distinct(Game.id)),
            *(sa.func.count(Game.id).filter(active.c.group_name == group) for group in groups),
        )
        .select_from(active)
        .join(Game, Game.series_id == active.c.series_id)
    ).one()
    state["active_game_count"] = row[0]
    state["group_counts"] = {group: count for group, count in zip(groups, row[1:], strict=True) if count}


def canonical_game_coverage(conn: Connection) -> dict[str, int]:
    state = snapshot_cache(conn)
    if "group_counts" in state:
        return state["group_counts"]
    active = active_enrichment_revisions(permanent=True)
    counts: dict[str, int] = dict(
        conn.execute(
            sa.select(active.c.group_name, sa.func.count(Game.id))
            .join(Game, Game.series_id == active.c.series_id)
            .where(active.c.group_name.in_(("draft", "performance", "objectives")))
            .group_by(active.c.group_name)
        )
        .tuples()
        .all()
    )
    state["group_counts"] = counts
    return counts


def competitive_games(active: CTE, *, taxonomy: bool, permanent: bool = False) -> Any:
    """Keep the original game grain with optional dated competition facts."""
    statement = (
        sa.select(
            Game.id,
            Game.sequence_number,
            Game.started_at,
            Game.patch,
            Game.duration_seconds,
            Game.winner_team_id,
            Tournament.name.label("competition"),
            Series.id.label("series_id"),
        )
        .join(Series, Series.id == Game.series_id)
        .join(Tournament, Tournament.id == Series.tournament_id)
    )
    if permanent:
        statement = statement.where(
            sa.select(h.retention.c.id)
            .where(
                h.retention.c.id == 1,
                h.retention.c.revoked_at.is_(None),
                h.retention.c.origin == Series.data_origin,
                h.retention.c.provider == Series.provider,
            )
            .exists()
        )
    else:
        statement = statement.where(Series.id.in_(sa.select(active.c.series_id)))
    if taxonomy:
        statement = statement.outerjoin(competition_context, stage_context_join()).add_columns(
            *(facet_value(key).label(key) for key in DIMENSIONS),
            competition_context.c.competition_name,
            competition_context.c.status.label("context_status"),
        )
    return statement


def canonical_coverage_by_year(
    conn: Connection,
    *,
    facets: dict[str, list[str]],
    patch: str | None,
    date_from: date | None,
    date_to: date | None,
) -> list[dict[str, Any]]:
    """Revision coverage for the selected competitive, patch and date cohort."""
    cache = snapshot_cache(conn)
    key = (
        tuple(sorted((name, tuple(sorted(values))) for name, values in facets.items())),
        patch,
        date_from,
        date_to,
    )
    cohorts = cache.setdefault("cohort_counts", {})
    if key in cohorts:
        return cohorts[key]
    active = active_enrichment_revisions(permanent=True)
    games = competitive_games(active, taxonomy=True, permanent=True).where(*context_conditions(facets))
    if patch:
        games = games.where(Game.patch == patch)
    if date_from:
        games = games.where(Game.started_at >= datetime.combine(date_from, time.min, tzinfo=UTC))
    if date_to:
        games = games.where(Game.started_at <= datetime.combine(date_to, time.max, tzinfo=UTC))
    eligible = games.subquery()
    result = [
        dict(row)
        for row in conn.execute(
            sa.select(
                eligible.c.calendar_year,
                sa.func.count(sa.distinct(eligible.c.id)).label("games"),
                *(
                    sa.func.count(sa.distinct(eligible.c.id))
                    .filter(active.c.group_name == group)
                    .label(group)
                    for group in ("draft", "performance", "objectives")
                ),
            )
            .outerjoin(active, active.c.series_id == eligible.c.series_id)
            .group_by(eligible.c.calendar_year)
            .order_by(eligible.c.calendar_year)
        ).mappings()
    ]
    if len(cohorts) >= 24:
        cohorts.pop(next(iter(cohorts)))
    cohorts[key] = result
    return result


def snapshot_cache(conn: Connection) -> dict[str, Any]:
    if conn.dialect.name != "sqlite" or not conn.info.get("canonical_read_snapshot"):
        return {}
    version = conn.exec_driver_sql("PRAGMA data_version").scalar_one()
    if conn.info.get("snapshot_cache_version") != version:
        conn.info["snapshot_cache_version"] = version
        conn.info["snapshot_cache"] = {}
    return conn.info["snapshot_cache"]


def draft_crosswalk(active: CTE) -> CTE:
    """Anchor a target namespace to complete, exact same-team player lineups."""
    # Keep the global namespace evidence, but build it from narrow player and pick
    # relations. The serving branch can use the game index independently.
    draft = m.draft
    active_picks = (
        sa.select(
            draft.c.game_id,
            draft.c.team_id,
            draft.c.target_type,
            draft.c.target_external_id,
            draft.c.normalized_order,
        )
        .join(active, active.c.revision_id == draft.c.revision_id)
        .where(
            active.c.group_name == "draft",
            sa.func.lower(draft.c.action_type) == "pick",
            sa.func.lower(draft.c.target_type).in_(("character", "champion")),
        )
        .cte("active_draft_picks")
        .prefix_with("MATERIALIZED")
    )
    known_roster = (
        sa.select(GamePlayer.game_id, GamePlayer.team_id)
        .group_by(GamePlayer.game_id, GamePlayer.team_id)
        .having(sa.func.count() == 5, sa.func.count(sa.distinct(GamePlayer.champion_id)) == 5)
        .cte("known_enrichment_rosters")
    )
    viable_picks = (
        sa.select(active_picks.c.game_id, active_picks.c.team_id)
        .group_by(active_picks.c.game_id, active_picks.c.team_id)
        .having(sa.func.count() == 5, sa.func.count(sa.distinct(active_picks.c.normalized_order)) == 5)
        .cte("draft_evaluable_pick_order")
    )
    roster_match = (
        sa.select(
            active_picks.c.game_id,
            active_picks.c.team_id,
            active_picks.c.target_type,
            active_picks.c.target_external_id,
            Champion.id.label("verified_champion_id"),
        )
        .join(
            known_roster,
            sa.and_(
                known_roster.c.game_id == active_picks.c.game_id,
                known_roster.c.team_id == active_picks.c.team_id,
            ),
        )
        .join(
            viable_picks,
            sa.and_(
                viable_picks.c.game_id == active_picks.c.game_id,
                viable_picks.c.team_id == active_picks.c.team_id,
            ),
        )
        .join(
            GamePlayer,
            sa.and_(
                GamePlayer.game_id == active_picks.c.game_id, GamePlayer.team_id == active_picks.c.team_id
            ),
        )
        .join(
            Champion,
            sa.and_(
                Champion.id == GamePlayer.champion_id,
                Champion.external_id == active_picks.c.target_external_id,
            ),
        )
        .distinct()
        .cte("draft_pick_roster_matches")
    )
    full_matches = (
        sa.select(roster_match.c.game_id, roster_match.c.team_id)
        .group_by(roster_match.c.game_id, roster_match.c.team_id)
        .having(sa.func.count() == 5, sa.func.count(sa.distinct(roster_match.c.verified_champion_id)) == 5)
        .cte("draft_complete_pick_matches")
    )
    return (
        sa.select(
            roster_match.c.target_type,
            roster_match.c.target_external_id,
            sa.func.min(roster_match.c.verified_champion_id).label("champion_id"),
        )
        .join(
            full_matches,
            sa.and_(
                full_matches.c.game_id == roster_match.c.game_id,
                full_matches.c.team_id == roster_match.c.team_id,
            ),
        )
        .group_by(roster_match.c.target_type, roster_match.c.target_external_id)
        .having(sa.func.count(sa.distinct(roster_match.c.verified_champion_id)) == 1)
        .cte("draft_target_crosswalk")
    )


def snapshot_draft_crosswalk(
    conn: Connection, active: CTE, *, permanent: bool, streamed: bool = False
) -> ColumnElement[str] | None:
    """Reuse exact anchors on one read-only SQLite connection and snapshot version."""
    if not permanent or conn.dialect.name != "sqlite" or not conn.info.get("canonical_read_snapshot"):
        return None
    version = conn.exec_driver_sql("PRAGMA data_version").scalar_one()
    if conn.info.get("draft_crosswalk_version") != version:
        if streamed:
            targets = _snapshot_filter_anchors(conn, active)
        else:
            rows = conn.execute(sa.select(draft_crosswalk(active)).limit(501)).all()
            targets = {(kind, external_id): champion for kind, external_id, champion in rows}

        def resolve(kind: str | None, external_id: str | None) -> str | None:
            return targets.get((kind, external_id)) if kind is not None and external_id is not None else None

        applicable = len(targets) <= 500
        driver = conn.connection.driver_connection
        if driver is None:
            return None
        driver.create_function("nexus_draft_champion", 2, resolve if applicable else None, deterministic=True)
        conn.info["draft_crosswalk_version"] = version
        conn.info["draft_crosswalk_available"] = applicable
    if not conn.info["draft_crosswalk_available"]:
        return None
    return sa.func.nexus_draft_champion(m.draft.c.target_type, m.draft.c.target_external_id, type_=sa.String)


def draft_with_champions(
    active: CTE,
    *,
    materialize: bool = False,
    game_id: str | None = None,
    lookup: ColumnElement[str] | None = None,
    action_types: tuple[str, ...] = (),
    cohort: CTE | None = None,
) -> CTE:
    draft = m.draft
    crosswalk = draft_crosswalk(active) if lookup is None else None
    resolved = crosswalk.c.champion_id if crosswalk is not None else lookup
    columns = (
        (draft.c.game_id, draft.c.team_id, draft.c.external_id, draft.c.action_type, draft.c.normalized_order)
        if action_types
        else tuple(draft.c)
    )
    query = sa.select(
        *columns, sa.func.coalesce(draft.c.champion_id, resolved).label("resolved_champion_id")
    ).join(active, sa.and_(active.c.revision_id == draft.c.revision_id, active.c.group_name == "draft"))
    if crosswalk is not None:
        query = query.outerjoin(
            crosswalk,
            sa.and_(
                crosswalk.c.target_type == draft.c.target_type,
                crosswalk.c.target_external_id == draft.c.target_external_id,
            ),
        )
    if game_id is not None:
        query = query.where(draft.c.game_id == game_id)
    if action_types:
        query = query.where(sa.func.lower(draft.c.action_type).in_(action_types))
    if cohort is not None:
        query = query.join(cohort, cohort.c.id == draft.c.game_id)
    serving = query.cte("gold_draft_actions")
    return serving.prefix_with("MATERIALIZED") if materialize else serving


def assigned_draft_picks() -> CTE:
    """One active pick with its uniquely bound post-draft actor and assigned role."""
    revisions = active_enrichment_revisions(permanent=True)
    picks = draft_with_champions(revisions)
    assignments = active_assigned_roles()
    unique_actor = (
        sa.select(
            GamePlayer.game_id,
            GamePlayer.team_id,
            GamePlayer.champion_id,
            sa.func.min(GamePlayer.player_id).label("player_id"),
        )
        .where(GamePlayer.champion_id.is_not(None))
        .group_by(GamePlayer.game_id, GamePlayer.team_id, GamePlayer.champion_id)
        .having(sa.func.count() == 1)
        .cte("unique_final_pick_actors")
    )
    return (
        sa.select(
            picks.c.game_id,
            Game.series_id,
            picks.c.team_id,
            picks.c.external_id,
            picks.c.resolved_champion_id.label("champion_id"),
            picks.c.original_sequence,
            picks.c.normalized_order,
            unique_actor.c.player_id,
            assignments.c.assigned_role,
            assignments.c.assignment_method,
            assignments.c.lineup_consistency,
        )
        .join(Game, Game.id == picks.c.game_id)
        .outerjoin(
            unique_actor,
            sa.and_(
                unique_actor.c.game_id == picks.c.game_id,
                unique_actor.c.team_id == picks.c.team_id,
                unique_actor.c.champion_id == picks.c.resolved_champion_id,
            ),
        )
        .outerjoin(
            assignments,
            sa.and_(
                assignments.c.game_id == picks.c.game_id, assignments.c.player_id == unique_actor.c.player_id
            ),
        )
        .where(sa.func.lower(picks.c.action_type) == "pick")
        .cte("draft_picks_with_assigned_roles")
    )


def search_enriched(
    conn: Connection,
    *,
    team_id: str | None = None,
    winner_only: bool = False,
    pick: str | None = None,
    ban: str | None = None,
    opponent_ban: str | None = None,
    opponent_pick: str | None = None,
    additional_picks: tuple[str, ...] = (),
    additional_bans: tuple[str, ...] = (),
    composition: tuple[str, ...] = (),
    draft_order: int | None = None,
    ban_order: int | None = None,
    opponent_id: str | None = None,
    player_id: str | None = None,
    champion_id: str | None = None,
    played_role: str | None = None,
    opponent_role: str | None = None,
    role_evidence: str | None = None,
    role_available: bool | None = None,
    assigned_role: str | None = None,
    assigned_opponent_role: str | None = None,
    assignment_method: str | None = None,
    lineup_consistency: str | None = None,
    assignment_available: bool | None = None,
    loser_only: bool = False,
    side: str | None = None,
    min_team_damage: int | None = None,
    min_player_gold: int | None = None,
    min_player_dpm: float | None = None,
    min_vision: float | None = None,
    format_label: str | None = None,
    taxonomy: bool = False,
    permanent: bool = False,
    facets: dict[str, list[str]] | None = None,
    patch: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    objective: str | None = None,
    min_objective: int | None = None,
    result_condition: str | None = None,
    game_range: MetricRange | None = None,
    team_range: MetricRange | None = None,
    player_range: MetricRange | None = None,
    sort: str = "date",
    order: str = "desc",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    active = active_enrichment_revisions(permanent=permanent)
    performance = active_facts(m.team_performance, active, "performance")
    players = active_facts(m.player_performance, active, "performance")
    formats = active_facts(m.series_metadata, active, "series")
    query = competitive_games(active, taxonomy=taxonomy, permanent=permanent)
    if taxonomy:
        query = query.where(*context_conditions(facets or {}))
    if patch:
        query = query.where(Game.patch == patch)
    if date_from:
        query = query.where(Game.started_at >= datetime.combine(date_from, time.min, tzinfo=UTC))
    if date_to:
        query = query.where(Game.started_at <= datetime.combine(date_to, time.max, tzinfo=UTC))
    scope_count = None
    if taxonomy:
        state = snapshot_cache(conn) if permanent else {}
        if permanent and conn.info.get("canonical_read_snapshot") and "active_game_count" not in state:
            _canonical_counts(conn, active, state)
        if "active_game_count" not in state:
            state["active_game_count"] = conn.scalar(
                sa.select(sa.func.count())
                .select_from(Game)
                .where(Game.series_id.in_(sa.select(active.c.series_id)))
            )
        scope_count = state["active_game_count"]
    team = sa.select(GameTeam.game_id).where(GameTeam.game_id == Game.id).correlate(Game)
    if team_id:
        team = team.where(GameTeam.team_id == team_id)
    if winner_only:
        team = team.where(GameTeam.team_id == Game.winner_team_id)
    if loser_only:
        team = team.where(Game.winner_team_id.is_not(None), GameTeam.team_id != Game.winner_team_id)
    if opponent_id:
        opponent = GameTeam.__table__.alias("opponent_filter")
        team = team.where(
            sa.select(opponent.c.team_id)
            .where(
                opponent.c.game_id == GameTeam.game_id,
                opponent.c.team_id == opponent_id,
                opponent.c.team_id != GameTeam.team_id,
            )
            .exists()
        )
    evaluable = team
    draft_filters = (
        ("pick", pick, False),
        ("ban", ban, False),
        ("ban", opponent_ban, True),
        ("pick", opponent_pick, True),
        *(("pick", target, False) for target in additional_picks),
        *(("ban", target, False) for target in additional_bans),
    )
    needs_draft = any(champion is not None for _, champion, _ in draft_filters)
    draft_cohort = (
        query.with_only_columns(Game.id).cte("draft_candidate_games").prefix_with("MATERIALIZED")
        if permanent and needs_draft and (facets or patch or date_from or date_to)
        else None
    )
    draft = draft_with_champions(
        active,
        materialize=permanent,
        lookup=snapshot_draft_crosswalk(conn, active, permanent=permanent, streamed=True)
        if needs_draft
        else None,
        action_types=tuple(sorted({kind for kind, champion, _ in draft_filters if champion is not None})),
        cohort=draft_cohort,
    )
    for action_type, champion, is_rival in draft_filters:
        if champion is not None:
            actor_condition = (
                draft.c.team_id != GameTeam.team_id if is_rival else draft.c.team_id == GameTeam.team_id
            )
            actions = sa.select(draft.c.external_id).where(
                draft.c.game_id == GameTeam.game_id,
                actor_condition,
                sa.func.lower(draft.c.action_type) == action_type,
            )
            action = actions.where(draft.c.resolved_champion_id == champion)
            missing: ColumnElement[bool] = draft.c.resolved_champion_id.is_(None)
            action_order = draft_order if action_type == "pick" else ban_order
            if action_order is not None and not is_rival:
                action = action.where(draft.c.normalized_order == action_order)
                missing = sa.or_(missing, draft.c.normalized_order.is_(None))
            team = team.where(action.exists())
            evaluable = evaluable.where(actions.exists(), ~actions.where(missing).exists())
    for champion in composition:
        teammate = sa.select(GamePlayer.player_id).where(
            GamePlayer.game_id == GameTeam.game_id,
            GamePlayer.team_id == GameTeam.team_id,
            GamePlayer.champion_id == champion,
        )
        team = team.where(teammate.exists())
        # A partial roster does not prove that the selected composition was absent.
        evaluable = evaluable.where(teammate.exists())
    if team_range and team_range[0] in TEAM_CORE_RANGES:
        core_metric = GameTeam.__table__.c[team_range[0]]
        team = team.where(*range_conditions(core_metric, team_range))
        evaluable = evaluable.where(core_metric.is_not(None))
    enriched_team_range = team_range if team_range and team_range[0] in TEAM_ENRICHED_RANGES else None
    needs_team_stats = min_team_damage is not None or min_vision is not None or enriched_team_range
    if needs_team_stats or side is not None:
        metric = sa.select(performance.c.game_id).where(
            performance.c.game_id == GameTeam.game_id,
            performance.c.team_id == GameTeam.team_id,
        )
        observed_metric = metric
        if min_team_damage is not None:
            metric = metric.where(performance.c.damage_dealt >= min_team_damage)
            observed_metric = observed_metric.where(performance.c.damage_dealt.is_not(None))
        if min_vision is not None:
            metric = metric.where(performance.c.vision_score >= min_vision)
            observed_metric = observed_metric.where(performance.c.vision_score.is_not(None))
        if enriched_team_range:
            column = performance.c[enriched_team_range[0]]
            metric = metric.where(*range_conditions(column, enriched_team_range))
            observed_metric = observed_metric.where(column.is_not(None))
        if side is not None:
            # The canonical side remains valid when optional performance is unavailable.
            side_value = sa.func.coalesce(performance.c.side, GameTeam.side)
            metric = metric.where(sa.func.lower(side_value) == side.casefold())
            observed_metric = observed_metric.where(sa.func.lower(side_value).in_(("blue", "red")))
            if not needs_team_stats:
                team = team.where(
                    sa.or_(
                        metric.exists(),
                        sa.and_(~observed_metric.exists(), sa.func.lower(GameTeam.side) == side),
                    )
                )
                evaluable = evaluable.where(
                    sa.or_(sa.func.lower(GameTeam.side).in_(("blue", "red")), observed_metric.exists())
                )
            else:
                team = team.where(metric.exists())
                evaluable = evaluable.where(observed_metric.exists())
        else:
            team = team.where(metric.exists())
            evaluable = evaluable.where(observed_metric.exists())
    needs_player_stats = min_player_gold is not None or min_player_dpm is not None or player_range
    own_role_filter = played_role is not None or role_evidence is not None or role_available is not None
    own_assigned_filter = any(
        value is not None
        for value in (
            assigned_role,
            assignment_method,
            lineup_consistency,
            assignment_available,
        )
    )
    actor_games = None
    if own_assigned_filter and (player_id or champion_id):
        actor_games = sa.select(GamePlayer.game_id)
        if player_id is not None:
            actor_games = actor_games.where(GamePlayer.player_id == player_id)
        if champion_id is not None:
            actor_games = actor_games.where(GamePlayer.champion_id == champion_id)
    assigned = (
        active_assigned_roles(candidate_games=actor_games)
        if permanent and (own_assigned_filter or assigned_opponent_role) and assignment_schema_available(conn)
        else None
    )
    if assigned is not None:
        # Share only the search columns across hit, coverage and opponent predicates.
        # The projection lives for this statement and retains all active-role checks.
        assigned = (
            sa.select(
                assigned.c.game_id,
                assigned.c.team_id,
                assigned.c.player_id,
                assigned.c.assigned_role,
                assigned.c.assignment_method,
                assigned.c.lineup_consistency,
            )
            .cte("search_assignments")
            .prefix_with("MATERIALIZED")
        )
    roles = (
        active_game_roles()
        if permanent and (own_role_filter or opponent_role) and role_schema_available(conn)
        else None
    )
    if opponent_role is not None:
        if roles is None:
            team, evaluable = team.where(sa.false()), evaluable.where(sa.false())
        else:
            rival_role = (
                sa.select(roles.c.player_id)
                .where(
                    roles.c.game_id == GameTeam.game_id,
                    roles.c.team_id != GameTeam.team_id,
                )
                .correlate(GameTeam)
            )
            if opponent_id is not None:
                rival_role = rival_role.where(roles.c.team_id == opponent_id)
            rival_match = rival_role.where(roles.c.played_role == opponent_role).exists()
            team, evaluable = team.where(rival_match), evaluable.where(rival_match)
    if assigned_opponent_role is not None:
        if assigned is None:
            team, evaluable = team.where(sa.false()), evaluable.where(sa.false())
        else:
            rival = assigned.alias("opponent_assigned_roles")
            selected = (
                sa.select(rival.c.player_id)
                .where(
                    rival.c.game_id == GameTeam.game_id,
                    rival.c.team_id != GameTeam.team_id,
                    rival.c.assigned_role == assigned_opponent_role,
                    rival.c.lineup_consistency.in_(COMPLETE),
                )
                .correlate(GameTeam)
            )
            if opponent_id is not None:
                selected = selected.where(rival.c.team_id == opponent_id)
            team, evaluable = team.where(selected.exists()), evaluable.where(selected.exists())
    if (
        needs_player_stats
        or player_id is not None
        or champion_id is not None
        or own_role_filter
        or own_assigned_filter
    ):
        participant = sa.select(GamePlayer.player_id).where(
            GamePlayer.game_id == GameTeam.game_id, GamePlayer.team_id == GameTeam.team_id
        )
        participant = participant.correlate(GameTeam, Game)
        if player_id is not None:
            participant = participant.where(GamePlayer.player_id == player_id)
        observed_participant = participant
        if champion_id is not None:
            participant = participant.where(GamePlayer.champion_id == champion_id)
            if own_role_filter or own_assigned_filter or (player_id is None and needs_player_stats):
                observed_participant = observed_participant.where(GamePlayer.champion_id == champion_id)
            else:
                observed_participant = observed_participant.where(GamePlayer.champion_id.is_not(None))
        if own_role_filter:
            if roles is None:
                if role_available is not False:
                    participant = participant.where(sa.false())
                    observed_participant = observed_participant.where(sa.false())
            else:
                binding = sa.and_(
                    roles.c.game_id == GamePlayer.game_id, roles.c.player_id == GamePlayer.player_id
                )
                participant = participant.outerjoin(roles, binding)
                observed_participant = observed_participant.outerjoin(roles, binding)
                if role_available is not False:
                    participant = participant.where(roles.c.played_role.is_not(None))
                    observed_participant = observed_participant.where(roles.c.played_role.is_not(None))
                else:
                    participant = participant.where(roles.c.played_role.is_(None))
                if played_role is not None:
                    participant = participant.where(roles.c.played_role == played_role)
                if role_evidence is not None:
                    participant = participant.where(roles.c.role_evidence == role_evidence)
                    observed_participant = observed_participant.where(roles.c.role_evidence == role_evidence)
        if own_assigned_filter:
            if assigned is None:
                if assignment_available is not False:
                    participant = participant.where(sa.false())
                    observed_participant = observed_participant.where(sa.false())
            else:
                binding = sa.and_(
                    assigned.c.game_id == GameTeam.game_id,
                    assigned.c.team_id == GameTeam.team_id,
                    assigned.c.player_id == GamePlayer.player_id,
                )
                participant = participant.outerjoin(assigned, binding)
                observed_participant = observed_participant.outerjoin(assigned, binding)
                if assignment_available is not False and (
                    assigned_role or assignment_method or assignment_available
                ):
                    participant = participant.where(assigned.c.assigned_role.is_not(None))
                    observed_participant = observed_participant.where(assigned.c.assigned_role.is_not(None))
                elif assignment_available is False:
                    participant = participant.where(assigned.c.assigned_role.is_(None))
                if assigned_role is not None:
                    participant = participant.where(assigned.c.assigned_role == assigned_role)
                if assignment_method is not None:
                    participant = participant.where(assigned.c.assignment_method == assignment_method)
                    observed_participant = observed_participant.where(
                        assigned.c.assignment_method == assignment_method
                    )
                if lineup_consistency is not None:
                    condition = (
                        assigned.c.lineup_consistency.in_(COMPLETE)
                        if lineup_consistency == "complete"
                        else assigned.c.lineup_consistency == lineup_consistency
                    )
                    participant = participant.where(condition)
                    observed_participant = observed_participant.where(
                        assigned.c.lineup_consistency.is_not(None)
                    )
        if needs_player_stats:
            player_key = sa.and_(
                players.c.game_id == GamePlayer.game_id, players.c.player_id == GamePlayer.player_id
            )
            participant = participant.join(players, player_key)
            observed_participant = observed_participant.join(players, player_key)
            if min_player_gold is not None:
                participant = participant.where(players.c.total_money_earned >= min_player_gold)
                observed_participant = observed_participant.where(players.c.total_money_earned.is_not(None))
            if min_player_dpm is not None:
                damage_per_minute = ratio(players.c.damage_dealt, Game.duration_seconds, 60)
                participant = participant.where(damage_per_minute >= min_player_dpm)
                observed_participant = observed_participant.where(damage_per_minute.is_not(None))
            if player_range:
                key = player_range[0]
                if key in PLAYER_CORE_RANGES:
                    metric_expression = players.c[key]
                else:
                    represented_team = sa.and_(
                        performance.c.game_id == GamePlayer.game_id,
                        performance.c.team_id == GamePlayer.team_id,
                        performance.c.revision_id == players.c.revision_id,
                    )
                    participant = participant.outerjoin(performance, represented_team)
                    observed_participant = observed_participant.outerjoin(performance, represented_team)
                    metric_expression = enriched_player_metrics(
                        players.c, performance.c, Game.duration_seconds
                    )[key]
                participant = participant.where(*range_conditions(metric_expression, player_range))
                observed_participant = observed_participant.where(metric_expression.is_not(None))
        team = team.where(participant.exists())
        evaluable = evaluable.where(observed_participant.exists())
    if objective is not None:
        observed = m.team_objectives
        selection = (
            sa.select(observed.c.game_id, observed.c.team_id, observed.c.completion_count)
            .join(active, active.c.revision_id == observed.c.revision_id)
            .where(
                active.c.group_name == "objectives",
                observed.c.provider_type == objective,
                observed.c.count_status == "observed",
            )
        )
        if not conn.scalar(sa.select(selection.exists())):
            empty = {"items": [], "total": 0, "page": page, "page_size": page_size}
            if taxonomy:
                empty.update(enriched_games=scope_count or 0, evaluable_games=0)
            return empty
        objectives = selection.cte("selected_team_objectives")
        observed_objective = sa.select(objectives.c.game_id).where(
            objectives.c.game_id == GameTeam.game_id,
            objectives.c.team_id == GameTeam.team_id,
        )
        team = team.where(
            observed_objective.where(
                objectives.c.completion_count >= (min_objective if min_objective is not None else 1)
            ).exists()
        )
        evaluable = evaluable.where(observed_objective.exists())
    if result_condition == "winner_less_gold":
        rival = performance.alias("rival_money")
        gold = (
            sa.select(performance.c.game_id)
            .join(
                rival,
                sa.and_(rival.c.game_id == performance.c.game_id, rival.c.team_id != performance.c.team_id),
            )
            .where(
                performance.c.game_id == GameTeam.game_id,
                performance.c.team_id == GameTeam.team_id,
                performance.c.total_money_earned.is_not(None),
                rival.c.total_money_earned.is_not(None),
            )
        )
        winner = GameTeam.team_id == Game.winner_team_id
        team = team.where(
            winner, gold.where(performance.c.total_money_earned < rival.c.total_money_earned).exists()
        )
        evaluable = evaluable.where(winner, gold.exists())
    if result_condition == "loser_more_towers":
        tower_opponent = GameTeam.__table__.alias("tower_opponent")
        towers = sa.select(tower_opponent.c.game_id).where(
            tower_opponent.c.game_id == GameTeam.game_id,
            tower_opponent.c.team_id == Game.winner_team_id,
            GameTeam.towers.is_not(None),
            tower_opponent.c.towers.is_not(None),
        )
        loser = GameTeam.team_id != Game.winner_team_id
        team = team.where(loser, towers.where(GameTeam.towers > tower_opponent.c.towers).exists())
        evaluable = evaluable.where(loser, towers.exists())
    format_value = (
        sa.select(formats.c.format_label)
        .join(active, active.c.revision_id == formats.c.revision_id)
        .where(active.c.series_id == Series.id)
        .scalar_subquery()
    )
    query = query.add_columns(format_value.label("format_label"))
    if format_label:
        query = query.where(format_value == format_label)
    # Positive proof also counts when part of an observed collection lacks identity.
    evaluated = {}
    criteria = [team.exists()]
    if game_range:
        match_metric = (
            Game.duration_seconds if game_range[0] == "duration_seconds" else game_metric(game_range[0])
        )
        query = query.where(match_metric.is_not(None))
        criteria.extend(range_conditions(match_metric, game_range))
    if permanent and (needs_draft or assigned is not None):
        field = {"date": "started_at", "duration": "duration_seconds", "competition": "competition"}[sort]
        result, total, known = canonical_page(
            conn,
            query,
            sa.and_(*criteria),
            # A range can reject an otherwise positive team with comparable evidence.
            sa.or_(team.exists(), evaluable.exists()) if game_range else evaluable.exists(),
            field,
            order == "desc",
            page,
            page_size,
        )
        evaluated = {"enriched_games": scope_count or 0, "evaluable_games": known}
    else:
        # Select.where returns a new statement. Identity proves the two team
        # predicates still coincide. Game ranges can independently reduce hits.
        shared_count = team is evaluable and game_range is None
        if taxonomy and not shared_count:
            cohort = query.where(sa.or_(team.exists(), evaluable.exists())).subquery()
            evaluated = {
                "enriched_games": scope_count or 0,
                "evaluable_games": conn.scalar(sa.select(sa.func.count()).select_from(cohort)) or 0,
            }
        query = query.where(*criteria)
        total = conn.scalar(sa.select(sa.func.count()).select_from(query.subquery())) or 0
        if taxonomy and shared_count:
            evaluated = {"enriched_games": scope_count or 0, "evaluable_games": total}
        sort_column = {
            "date": Game.started_at,
            "duration": Game.duration_seconds,
            "competition": Tournament.name,
        }[sort]
        ordering = (sort_column.asc() if order == "asc" else sort_column.desc()).nulls_last()
        result = [
            dict(row)
            for row in conn.execute(
                query.order_by(ordering, Game.id).limit(page_size).offset((page - 1) * page_size)
            ).mappings()
        ]
    if result:
        game_ids = [row["id"] for row in result]
        performance = active_facts(m.team_performance, active, "performance", game_ids=game_ids)
        summaries: dict[str, list] = {}
        for row in conn.execute(
            sa.select(
                GameTeam.game_id,
                Team.name,
                Team.id.label("team_id"),
                GameTeam.won,
                sa.func.coalesce(performance.c.side, GameTeam.side).label("side"),
                GameTeam.kills,
                GameTeam.gold,
            )
            .join(Team, Team.id == GameTeam.team_id)
            .outerjoin(
                performance,
                sa.and_(performance.c.game_id == GameTeam.game_id, performance.c.team_id == GameTeam.team_id),
            )
            .where(GameTeam.game_id.in_(game_ids))
            .order_by(GameTeam.game_id, Team.name)
        ).mappings():
            summaries.setdefault(row["game_id"], []).append(dict(row))
        for item in result:
            item["teams"] = summaries.get(item["id"], [])
    return {"items": result, "total": total, "page": page, "page_size": page_size, **evaluated}


def _filter_crosswalk(conn: Connection, active: CTE) -> dict[tuple[str, str], str]:
    """Merge two ordered streams with the same completeness tests as draft_crosswalk."""
    draft = m.draft.c
    revisions = sa.select(active.c.revision_id).where(active.c.group_name == "draft")
    picks = (
        sa.select(
            draft.game_id, draft.team_id, draft.target_type, draft.target_external_id, draft.normalized_order
        )
        .where(
            draft.revision_id.in_(revisions),
            sa.func.lower(draft.action_type) == "pick",
            sa.func.lower(draft.target_type).in_(("character", "champion")),
        )
        .order_by(draft.game_id, draft.team_id)
    )
    roster = sa.select(GamePlayer.game_id, GamePlayer.team_id, GamePlayer.champion_id).order_by(
        GamePlayer.game_id, GamePlayer.team_id
    )
    external = dict(conn.execute(sa.select(Champion.id, Champion.external_id)).tuples().all())
    anchors: dict[tuple[str, str], set[str]] = {}
    pair = itemgetter(0, 1)
    with conn.execute(roster) as seats, conn.execute(picks) as actions:
        lineups = groupby(seats, pair)
        lineup = next(lineups, None)
        for key, group in groupby(actions, pair):
            while lineup is not None and lineup[0] < key:
                lineup = next(lineups, None)
            if lineup is None:
                break
            if lineup[0] != key:
                continue
            rows = list(group)
            if len(rows) != 5 or len({r[4] for r in rows if r[4] is not None}) != 5:
                continue
            players = [r[2] for r in lineup[1]]
            if len(players) != 5 or len(set(players)) != 5 or None in players:
                continue
            # Keep all matches even when providers share an external ID.
            matched = {
                (r[2], r[3], champion)
                for r in rows
                for champion in players
                if champion is not None and r[3] is not None and external.get(champion) == r[3]
            }
            if len(matched) == 5 and len({row[2] for row in matched}) == 5:
                for kind, target, champion in matched:
                    anchors.setdefault((kind, target), set()).add(champion)
    return {key: next(iter(ids)) for key, ids in anchors.items() if len(ids) == 1}


def _snapshot_filter_anchors(conn: Connection, active: CTE) -> dict[tuple[str, str], str]:
    """Reuse global anchors only inside one checked catalog snapshot."""
    state = snapshot_cache(conn)
    anchors = state.get("filter_anchors")
    if anchors is None:
        anchors = _filter_crosswalk(conn, active)
        if len(anchors) <= 500:
            state["filter_anchors"] = anchors
    return anchors


def _filter_references(conn: Connection, active: CTE) -> dict[str, Any]:
    """Restrict membership once, without multiplying participants by revision group."""
    anchors = _snapshot_filter_anchors(conn, active)
    current = active.prefix_with("MATERIALIZED")
    series = sa.select(current.c.series_id).distinct().cte("filter_series").prefix_with("MATERIALIZED")
    participants = (
        sa.select(GamePlayer.player_id, GamePlayer.champion_id)
        .join(Game, Game.id == GamePlayer.game_id)
        .join(series, series.c.series_id == Game.series_id)
        .cte("filter_participants")
        .prefix_with("MATERIALIZED")
    )

    def revisions(group: str) -> Any:
        return sa.select(current.c.revision_id).where(current.c.group_name == group)

    draft = m.draft.c
    # SQL COALESCE in the original projection takes direct IDs before anchors.
    targets = conn.execute(
        sa.select(draft.target_type, draft.target_external_id, draft.champion_id)
        .where(draft.revision_id.in_(revisions("draft")))
        .distinct()
    )
    champions = {
        direct if direct is not None else anchors.get((kind, target)) for kind, target, direct in targets
    }
    champions.discard(None)
    formats = m.series_metadata.c
    objectives = m.team_objectives.c
    union = sa.union_all(
        sa.select(sa.literal("teams"), Team.id, Team.name).where(
            Team.id.in_(
                sa.select(SeriesTeam.team_id).join(series, series.c.series_id == SeriesTeam.series_id)
            )
        ),
        sa.select(sa.literal("players"), Player.id, Player.handle).where(
            Player.id.in_(sa.select(participants.c.player_id))
        ),
        sa.select(sa.literal("played_champions"), Champion.id, Champion.name).where(
            Champion.id.in_(sa.select(participants.c.champion_id))
        ),
        sa.select(sa.literal("formats"), sa.null(), formats.format_label)
        .where(formats.revision_id.in_(revisions("series")), formats.format_label.is_not(None))
        .distinct(),
        sa.select(sa.literal("objective_types"), sa.null(), objectives.provider_type)
        .where(objectives.revision_id.in_(revisions("objectives")))
        .distinct(),
    ).subquery()
    result: dict[str, Any] = {
        "champions": list(
            map(
                dict,
                conn.execute(
                    sa.select(Champion.id, Champion.name)
                    .where(Champion.id.in_(champions))
                    .order_by(Champion.name)
                ).mappings(),
            )
        ),
        "teams": [],
        "players": [],
        "played_champions": [],
        "formats": [],
        "objective_types": [],
    }
    for key, identity, name in conn.execute(sa.select(union).order_by(union.c.name)):
        result[key].append(name if identity is None else {"id": identity, "name": name})
    return result


def reference_options(
    conn: Connection,
    active: CTE,
    *,
    taxonomy: bool,
    permanent: bool,
) -> dict[str, Any]:
    if taxonomy and permanent and conn.dialect.name == "sqlite" and conn.info.get("canonical_read_snapshot"):
        return _filter_references(conn, active)
    return _reference_options_sql(conn, active, taxonomy=taxonomy, permanent=permanent)


def _reference_options_sql(
    conn: Connection, active: CTE, *, taxonomy: bool, permanent: bool
) -> dict[str, Any]:
    draft = draft_with_champions(active, lookup=snapshot_draft_crosswalk(conn, active, permanent=permanent))
    formats = active_facts(m.series_metadata, active, "series")
    draft_targets = sa.select(draft.c.resolved_champion_id).distinct().subquery()
    champions = conn.execute(
        sa.select(Champion.id, Champion.name)
        .join(draft_targets, Champion.id == draft_targets.c.resolved_champion_id)
        .order_by(Champion.name)
    ).mappings()
    teams = conn.execute(
        sa.select(Team.id, Team.name)
        .where(
            Team.id.in_(
                sa.select(SeriesTeam.team_id).join(active, active.c.series_id == SeriesTeam.series_id)
            )
        )
        .order_by(Team.name)
    ).mappings()
    result: dict[str, Any] = {
        "champions": list(map(dict, champions)),
        "teams": list(map(dict, teams)),
        "formats": list(
            conn.scalars(
                sa.select(formats.c.format_label)
                .where(formats.c.format_label.is_not(None))
                .distinct()
                .order_by(formats.c.format_label)
            )
        ),
    }
    if taxonomy:
        players = conn.execute(
            sa.select(Player.id, Player.handle.label("name"))
            .where(
                Player.id.in_(
                    sa.select(GamePlayer.player_id)
                    .join(Game, Game.id == GamePlayer.game_id)
                    .join(active, active.c.series_id == Game.series_id)
                )
            )
            .order_by(Player.handle)
        )
        result["players"] = list(map(dict, players.mappings()))
        participant_champions = conn.execute(
            sa.select(Champion.id, Champion.name)
            .where(
                Champion.id.in_(
                    sa.select(GamePlayer.champion_id)
                    .join(Game, Game.id == GamePlayer.game_id)
                    .join(active, active.c.series_id == Game.series_id)
                )
            )
            .order_by(Champion.name)
        )
        result["played_champions"] = list(map(dict, participant_champions.mappings()))
        objectives = active_facts(m.team_objectives, active, "objectives")
        result["objective_types"] = list(
            conn.scalars(
                sa.select(objectives.c.provider_type).distinct().order_by(objectives.c.provider_type)
            )
        )
    return result


def competitive_facet_options(
    conn: Connection,
    active: CTE,
    filters: dict[str, list[str]],
    *,
    permanent: bool,
) -> dict[str, Any]:
    # Resolve dated context once and evaluate each facet with its own filter omitted.
    games = (
        competitive_games(active, taxonomy=True, permanent=permanent)
        .cte("competition_facet_games")
        .prefix_with("MATERIALIZED")
    )

    def conditions(omit: str | None = None) -> list:
        return [games.c[key].in_(filters[key]) for key in DIMENSIONS if key != omit and filters.get(key)]

    queries = []
    for key in DIMENSIONS:
        name = games.c.competition_name if key == "competition_code" else games.c[key]
        queries.append(
            sa.select(
                sa.literal(key).label("dimension"),
                games.c[key].label("id"),
                sa.func.coalesce(name, "Unknown").label("name"),
            )
            .where(*conditions(omit=key))
            .distinct()
        )
    queries.extend(
        (
            sa.select(sa.literal("patch"), games.c.patch, games.c.patch)
            .where(games.c.patch.is_not(None), *conditions())
            .distinct(),
            sa.select(sa.literal("evaluated_games"), sa.cast(sa.func.count(), sa.String), sa.literal(""))
            .select_from(games)
            .where(*conditions()),
        )
    )
    available = sa.union_all(*queries).subquery()
    options: dict[str, list[dict[str, str]]] = {key: [] for key in DIMENSIONS}
    patches: list[str] = []
    count = 0
    for kind, identity, name in conn.execute(sa.select(available).order_by(available.c.name)):
        if kind == "patch":
            patches.append(name)
        elif kind == "evaluated_games":
            count = int(identity)
        else:
            options[kind].append({"id": identity, "name": name})
    return {"facets": options, "patches": patches, "evaluated_games": count}


def enrichment_options(
    conn: Connection,
    *,
    taxonomy: bool = False,
    permanent: bool = False,
    filters: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    active = active_enrichment_revisions(permanent=permanent)
    cache = snapshot_cache(conn) if permanent else {}
    cached_references = cache.setdefault("filter_references", {})
    if taxonomy not in cached_references:
        cached_references[taxonomy] = reference_options(conn, active, taxonomy=taxonomy, permanent=permanent)
    references = cached_references[taxonomy]
    if not taxonomy:
        return references
    selected = filters or {}
    # Facets omit their own dimension. Key on every supplied dimension and
    # keep the intermediate on the same connection and committed version.
    key = tuple(sorted((name, tuple(values)) for name, values in selected.items()))
    facets = cache.setdefault("competitive_facets", {})
    if key not in facets:
        if len(facets) >= 8:
            del facets[next(iter(facets))]
        facets[key] = competitive_facet_options(conn, active, selected, permanent=permanent)
    return references | facets[key]


def stage_hierarchy(conn: Connection, active: CTE, series_id: str) -> dict[str, Any] | None:
    observation = (
        conn.execute(
            sa.select(
                active.c.revision_id,
                active.c.observed_at,
                active.c.query_version,
                Tournament.external_id.label("stage_external_id"),
            )
            .join(m.competition, m.competition.c.revision_id == active.c.revision_id)
            .join(Tournament, Tournament.id == m.competition.c.stage_id)
            .join(Series, Series.tournament_id == Tournament.id)
            .where(Series.id == series_id, active.c.group_name == "competition")
            .order_by(active.c.observed_at.desc(), active.c.revision_id)
            .limit(1)
        )
        .mappings()
        .first()
    )
    if observation is None:
        return None
    edges = {
        row.child_external_id: row
        for row in conn.execute(
            sa.select(
                m.competition_edges.c.child_external_id,
                m.competition_edges.c.parent_external_id,
                m.competition_edges.c.parent_name,
                m.competition_edges.c.parent_type,
            ).where(m.competition_edges.c.revision_id == observation["revision_id"])
        )
    }
    chain = []
    current = observation["stage_external_id"]
    while (edge := edges.pop(current, None)) is not None:
        chain.append({"parent_name": edge.parent_name, "parent_type": edge.parent_type})
        current = edge.parent_external_id
    return {
        "ancestors": chain,
        "observed_at": observation["observed_at"],
        "query_version": observation["query_version"],
    }


def match_enrichment(
    conn: Connection, game_id: str, *, taxonomy: bool = False, permanent: bool = False
) -> dict[str, Any] | None:
    game = conn.execute(
        sa.select(Game.id, Game.series_id, Game.winner_team_id).where(Game.id == game_id)
    ).first()
    if game is None:
        return None
    active = active_enrichment_revisions(permanent=permanent, series_id=game.series_id)
    provenance = [
        dict(row)
        for row in conn.execute(
            sa.select(active.c.group_name, active.c.number, active.c.observed_at, active.c.query_version)
            .where(active.c.series_id == game.series_id)
            .order_by(active.c.group_name)
        ).mappings()
    ]
    if not provenance and not permanent:
        return None
    draft_scope = active_enrichment_revisions(permanent=permanent)
    draft = draft_with_champions(
        draft_scope,
        game_id=game_id,
        lookup=snapshot_draft_crosswalk(conn, draft_scope, permanent=permanent, streamed=True),
    )
    draft_rows = conn.execute(
        sa.select(
            draft.c.action_type,
            draft.c.target_type,
            Champion.name.label("champion"),
            Team.name.label("team"),
            draft.c.original_sequence,
            draft.c.normalized_order,
            draft.c.team_id.label("_team_id"),
            draft.c.resolved_champion_id.label("_champion_id"),
        )
        .join(Team, Team.id == draft.c.team_id)
        .outerjoin(Champion, Champion.id == draft.c.resolved_champion_id)
        .where(draft.c.game_id == game_id)
        .order_by(draft.c.normalized_order.asc().nulls_last(), draft.c.external_id)
    ).mappings()
    metrics = active_facts(m.team_performance, active, "performance")
    team_stats = conn.execute(
        sa.select(
            Team.name.label("team"),
            metrics.c.side,
            metrics.c.damage_dealt,
            metrics.c.damage_taken,
            metrics.c.total_money_earned,
            metrics.c.net_worth,
            metrics.c.vision_score,
            metrics.c.experience_points,
            metrics.c.kills,
            metrics.c.deaths,
        )
        .join(Team, Team.id == metrics.c.team_id)
        .where(metrics.c.game_id == game_id)
    ).mappings()
    performance_players = active_facts(m.player_performance, active, "performance")
    derived = enriched_player_metrics(performance_players.c, metrics.c, Game.duration_seconds)
    player_stats = conn.execute(
        sa.select(
            Team.name.label("team"),
            Player.handle,
            Champion.name.label("champion"),
            performance_players.c.damage_dealt,
            performance_players.c.total_money_earned,
            performance_players.c.vision_score,
            performance_players.c.kills,
            performance_players.c.deaths,
            performance_players.c.assists_given,
            performance_players.c.experience_points,
            *(value.label(key) for key, value in derived.items()),
        )
        .join(
            GamePlayer,
            sa.and_(
                GamePlayer.game_id == performance_players.c.game_id,
                GamePlayer.player_id == performance_players.c.player_id,
            ),
        )
        .join(Game, Game.id == GamePlayer.game_id)
        .join(Player, Player.id == GamePlayer.player_id)
        .outerjoin(Champion, Champion.id == GamePlayer.champion_id)
        .join(Team, Team.id == GamePlayer.team_id)
        .outerjoin(
            metrics,
            sa.and_(
                metrics.c.game_id == GamePlayer.game_id,
                metrics.c.team_id == GamePlayer.team_id,
                metrics.c.revision_id == performance_players.c.revision_id,
            ),
        )
        .where(GamePlayer.game_id == game_id)
        .order_by(Team.name, Player.handle)
    ).mappings()
    objectives = active_facts(m.team_objectives, active, "objectives")
    objective_rows = conn.execute(
        sa.select(
            Team.name.label("team"),
            objectives.c.provider_type,
            objectives.c.completion_count,
            objectives.c.count_status,
            objectives.c.completed_first,
        )
        .join(Team, Team.id == objectives.c.team_id)
        .where(objectives.c.game_id == game_id)
        .order_by(Team.name, objectives.c.entry_number)
    ).mappings()
    hierarchy = []
    if not taxonomy:
        edges = active_facts(m.competition_edges, active, "competition")
        hierarchy = [
            dict(row)
            for row in conn.execute(
                sa.select(edges.c.parent_name, edges.c.parent_type)
                .join(active, active.c.revision_id == edges.c.revision_id)
                .where(active.c.series_id == game.series_id)
            ).mappings()
        ]
    covered = conn.execute(
        sa.select(m.field_coverage.c.path, m.field_coverage.c.status, m.field_coverage.c.row_count)
        .join(active, active.c.revision_id == m.field_coverage.c.revision_id)
        .where(active.c.series_id == game.series_id)
    ).mappings()
    result: dict[str, Any] = {
        "provenance": provenance,
        "draft": list(map(dict, draft_rows)),
        "performance": list(map(dict, team_stats)),
        "player_performance": list(map(dict, player_stats)),
        "metric_version": ENRICHED_METHOD_VERSION,
        "objectives": list(map(dict, objective_rows)),
        "hierarchy": hierarchy,
        "coverage": list(map(dict, covered)),
    }
    if taxonomy:
        match = (
            conn.execute(
                competitive_games(active, taxonomy=True, permanent=permanent).where(Game.id == game_id)
            )
            .mappings()
            .first()
        )
        if match is None:
            return None
        result["context"] = dict(match)
        series = series_enrichment(conn, game.series_id, include_games=False, permanent=permanent)
        result["series"] = series
        stage_evidence = series["stage_evidence"] if series else None
        if stage_evidence:
            result["hierarchy"] = stage_evidence["ancestors"]
            result["stage_evidence"] = stage_evidence
        result["context"]["teams"] = [
            dict(row)
            for row in conn.execute(
                sa.select(
                    Team.name,
                    Team.id.label("team_id"),
                    sa.func.coalesce(metrics.c.side, GameTeam.side).label("side"),
                    GameTeam.won,
                )
                .join(Team, Team.id == GameTeam.team_id)
                .outerjoin(
                    metrics,
                    sa.and_(metrics.c.game_id == GameTeam.game_id, metrics.c.team_id == GameTeam.team_id),
                )
                .where(GameTeam.game_id == game_id)
                .order_by(Team.name)
            ).mappings()
        ]
        result["lineup"] = [
            dict(row)
            for row in conn.execute(
                sa.select(
                    Team.name.label("team"),
                    Player.handle,
                    Champion.name.label("champion"),
                    GamePlayer.team_id.label("_team_id"),
                    GamePlayer.champion_id.label("_champion_id"),
                    GamePlayer.player_id.label("_player_id"),
                )
                .select_from(GamePlayer)
                .join(Team, Team.id == GamePlayer.team_id)
                .join(Player, Player.id == GamePlayer.player_id)
                .outerjoin(Champion, Champion.id == GamePlayer.champion_id)
                .where(GamePlayer.game_id == game_id)
                .order_by(Team.name, Player.handle)
            ).mappings()
        ]
        if permanent:
            roles = detail_roles(conn, game_id)
            assigned_by_player = {}
            if assignment_schema_available(conn):
                game_assignments = active_assigned_roles(game_id)
                assigned_by_player = {
                    row["player_id"]: dict(row)
                    for row in conn.execute(sa.select(game_assignments)).mappings()
                }
            for actor in result["lineup"]:
                role = roles.get(actor["_player_id"], {})
                assignment = assigned_by_player.get(actor["_player_id"], {})
                actor.update(
                    played_role=role.get("played_role"),
                    role_status=role.get("role_status", "unknown"),
                    role_evidence=role.get("role_evidence"),
                    role_source=role.get("role_source"),
                    assigned_role=assignment.get("assigned_role"),
                    profile_role=assignment.get("profile_role"),
                    profile_original_role=assignment.get("profile_original_role"),
                    provider_role_id=assignment.get("provider_role_id"),
                    profile_observed_at=assignment.get("profile_observed_at"),
                    assignment_status=assignment.get("assignment_status", "unknown"),
                    assignment_method=assignment.get("assignment_method"),
                    assignment_version=assignment.get("assignment_version"),
                    lineup_consistency=assignment.get("lineup_consistency"),
                    assignment_reason=assignment.get("reason", "assignment_not_available"),
                )
            attach_pick_roles(result["lineup"], result["draft"])
        for actor in result["lineup"]:
            for internal in ("_team_id", "_champion_id", "_player_id"):
                actor.pop(internal)
    if not (taxonomy and permanent):
        for action in result["draft"]:
            action.pop("_team_id")
            action.pop("_champion_id")
    return result


def series_enrichment(
    conn: Connection,
    series_id: str,
    *,
    include_games: bool = True,
    permanent: bool = False,
) -> dict[str, Any] | None:
    active = active_enrichment_revisions(permanent=permanent, series_id=series_id)
    if permanent:
        if not permit_scope(conn, permanent=True):
            return None
    elif not conn.scalar(sa.select(active.c.revision_id).where(active.c.series_id == series_id).limit(1)):
        return None
    metadata = active_facts(m.series_metadata, active, "series")
    advantages = active_facts(m.series_advantages, active, "series")
    series = (
        conn.execute(
            sa.select(
                Series.id,
                Series.team_one_score,
                Series.team_two_score,
                Series.start_time,
                competition_context.c.competition_name,
                Tournament.name.label("provider_stage"),
                *(facet_value(key).label(key) for key in DIMENSIONS),
            )
            .join(Tournament, Tournament.id == Series.tournament_id)
            .outerjoin(competition_context, stage_context_join())
            .where(Series.id == series_id)
        )
        .mappings()
        .first()
    )
    if series is None:
        return None
    detail = dict(series)
    detail["stage_evidence"] = stage_hierarchy(conn, active, series_id)
    detail["format_label"] = conn.scalar(
        sa.select(metadata.c.format_label)
        .join(active, active.c.revision_id == metadata.c.revision_id)
        .where(active.c.series_id == series_id)
    )
    games = [
        dict(row)
        for row in conn.execute(
            sa.select(Game.id, Game.sequence_number, Game.winner_team_id, Game.patch)
            .where(Game.series_id == series_id)
            .order_by(Game.sequence_number)
        ).mappings()
    ]
    known_wins = sum(game["winner_team_id"] is not None for game in games)
    detail["games_with_known_winner"] = known_wins
    detail["games_in_scope"] = len(games)
    teams = conn.execute(
        sa.select(Team.id, Team.name, SeriesTeam.slot, advantages.c.score_advantage)
        .join(SeriesTeam, SeriesTeam.team_id == Team.id)
        .outerjoin(
            advantages,
            sa.and_(
                advantages.c.series_id == SeriesTeam.series_id, advantages.c.team_id == SeriesTeam.team_id
            ),
        )
        .where(SeriesTeam.series_id == series_id)
        .order_by(SeriesTeam.slot)
    ).mappings()
    detail["teams"] = [
        dict(team)
        | {
            "observed_wins": sum(game["winner_team_id"] == team["id"] for game in games)
            if known_wins
            else None
        }
        for team in teams
    ]
    if include_games:
        game_draft = active_facts(m.draft, active, "draft")
        draft_counts: dict[str, int] = dict(
            conn.execute(
                sa.select(game_draft.c.game_id, sa.func.count())
                .where(game_draft.c.game_id.in_([row["id"] for row in games]))
                .group_by(game_draft.c.game_id)
            ).all()
        )
        detail["games"] = [game | {"draft_actions": draft_counts.get(game["id"])} for game in games]
    return detail
