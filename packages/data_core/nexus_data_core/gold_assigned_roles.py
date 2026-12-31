"""Serve operational role assignments and independent played-role evidence."""

from itertools import groupby
from operator import itemgetter

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.sql.selectable import CTE, Select

from nexus_data_core.gold_roles import active_game_roles
from nexus_data_core.models import Game, GamePlayer, GameTeam, Series
from nexus_data_core.models import enrichment as m
from nexus_data_core.models.history import campaign, retention, sources
from nexus_data_core.models.roles import (
    COMPLETE,
    DIRECT,
    OPERATIONAL_PURPOSE,
    REMAINING,
    profile_reads,
    profile_values,
)
from nexus_data_core.models.roles import game_role_assignments as a


def assignment_schema_available(conn: Connection) -> bool:
    return sa.inspect(conn).has_table(a.name)


def _assignment_pool(game_id: str | None = None, *, candidate_games: Select[str] | None = None) -> Select:
    profile_campaign = campaign.alias("assigned_profile_campaign")
    legacy_campaign = campaign.alias("assigned_legacy_campaign")
    read_scope = retention.alias("assigned_profile_retention")
    legacy_scope = retention.alias("assigned_legacy_retention")
    from_new_profile = sa.and_(
        profile_reads.c.player_id == a.c.player_id,
        profile_values.c.canonical_role == a.c.assigned_role,
        profile_campaign.c.purpose == "role_profile_grid",
        read_scope.c.id == retention.c.id,
        read_scope.c.revoked_at.is_(None),
    )
    from_legacy_profile = sa.and_(
        sa.func.upper(m.roles.c.role_name) == a.c.assigned_role,
        legacy_scope.c.id == retention.c.id,
        legacy_scope.c.revoked_at.is_(None),
    )
    pinned = sa.or_(from_new_profile, from_legacy_profile)
    pool = (
        sa.select(
            *a.c,
            GamePlayer.champion_id,
            Game.series_id,
            sa.case((pinned, a.c.assigned_role)).label("profile_role"),
            sa.case(
                (from_new_profile, profile_values.c.provider_role_name),
                (from_legacy_profile, m.roles.c.role_name),
            ).label("profile_original_role"),
            sa.case(
                (from_new_profile, profile_reads.c.observed_at),
                (from_legacy_profile, m.revisions.c.observed_at),
            ).label("profile_observed_at"),
        )
        .join(campaign, campaign.c.id == a.c.campaign_id)
        .join(retention, retention.c.id == campaign.c.retention_id)
        .join(Game, Game.id == a.c.game_id)
        .join(Series, Series.id == Game.series_id)
        .join(
            GamePlayer,
            sa.and_(
                GamePlayer.game_id == a.c.game_id,
                GamePlayer.player_id == a.c.player_id,
                GamePlayer.team_id == a.c.team_id,
            ),
        )
        .outerjoin(profile_reads, profile_reads.c.id == a.c.profile_read_id)
        .outerjoin(
            profile_values,
            sa.and_(
                profile_values.c.read_id == profile_reads.c.id,
                profile_values.c.provider_role_id == a.c.provider_role_id,
                profile_values.c.title_external_id == "3",
            ),
        )
        .outerjoin(profile_campaign, profile_campaign.c.id == profile_reads.c.campaign_id)
        .outerjoin(read_scope, read_scope.c.id == profile_campaign.c.retention_id)
        .outerjoin(m.revisions, m.revisions.c.id == a.c.legacy_revision_id)
        .outerjoin(
            m.roles,
            sa.and_(
                m.roles.c.revision_id == m.revisions.c.id,
                m.roles.c.player_id == a.c.player_id,
                m.roles.c.role_external_id == a.c.provider_role_id,
                m.roles.c.title_external_id == "3",
            ),
        )
        .outerjoin(sources, sources.c.revision_id == m.revisions.c.id)
        .outerjoin(legacy_campaign, legacy_campaign.c.id == sources.c.campaign_id)
        .outerjoin(legacy_scope, legacy_scope.c.id == legacy_campaign.c.retention_id)
        .where(
            a.c.is_current,
            campaign.c.purpose == OPERATIONAL_PURPOSE,
            campaign.c.status == "closed",
            retention.c.revoked_at.is_(None),
            retention.c.provider == Series.provider,
            retention.c.origin == Series.data_origin,
        )
    )
    if game_id is not None:
        pool = pool.where(a.c.game_id == game_id)
    if candidate_games is not None:
        pool = pool.where(a.c.game_id.in_(candidate_games))
    return pool


def active_assigned_roles(game_id: str | None = None, *, candidate_games: Select[str] | None = None) -> CTE:
    pool = _assignment_pool(game_id, candidate_games=candidate_games)
    candidates = pool.cte("current_operational_role_candidates")
    direct = candidates.c.profile_role.is_not(None)
    context = (
        sa.select(
            candidates.c.game_id,
            candidates.c.team_id,
            candidates.c.campaign_id,
            sa.func.count().label("actors"),
            sa.func.count(sa.distinct(candidates.c.profile_role)).label("direct_roles"),
            sa.func.count().filter(direct).label("direct_actors"),
        )
        .where(candidates.c.lineup_consistency.in_(COMPLETE))
        .group_by(candidates.c.game_id, candidates.c.team_id, candidates.c.campaign_id)
        .cte("role_assignment_lineup_support")
    )
    live_actors = (
        sa.select(sa.func.count())
        .select_from(GamePlayer)
        .where(
            GamePlayer.game_id == candidates.c.game_id,
            GamePlayer.team_id == candidates.c.team_id,
        )
        .correlate(candidates)
        .scalar_subquery()
    )
    current_context = sa.and_(context.c.actors == 5, live_actors == 5)
    remaining = sa.and_(
        candidates.c.assignment_method == REMAINING,
        current_context,
        context.c.direct_actors == 4,
        context.c.direct_roles == 4,
    )
    consistent = sa.and_(
        current_context,
        sa.or_(
            sa.and_(candidates.c.lineup_consistency == COMPLETE[0], context.c.direct_roles == 5),
            sa.and_(
                candidates.c.lineup_consistency == COMPLETE[1],
                context.c.direct_roles == 4,
                context.c.direct_actors == 4,
            ),
        ),
    )
    known = sa.or_(direct, remaining)
    projected = (
        sa.case((known, candidates.c.assigned_role)).label("assigned_role"),
        sa.case((known, candidates.c.assignment_method)).label("assignment_method"),
        sa.case(
            (sa.and_(~sa.func.coalesce(known, False), candidates.c.assigned_role.is_not(None)), "unknown"),
            else_=candidates.c.assignment_status,
        ).label("assignment_status"),
    )
    join_keys = sa.and_(
        context.c.game_id == candidates.c.game_id,
        context.c.team_id == candidates.c.team_id,
        context.c.campaign_id == candidates.c.campaign_id,
    )
    return (
        sa.select(
            candidates.c.game_id,
            candidates.c.series_id,
            candidates.c.team_id,
            candidates.c.player_id,
            candidates.c.champion_id,
            candidates.c.profile_role,
            candidates.c.profile_original_role,
            candidates.c.profile_observed_at,
            candidates.c.assignment_version,
            candidates.c.campaign_id,
            sa.case((direct, candidates.c.provider_role_id)).label("provider_role_id"),
            *projected,
            sa.case(
                (
                    sa.and_(
                        ~sa.func.coalesce(consistent, False), candidates.c.lineup_consistency.in_(COMPLETE)
                    ),
                    "unresolved",
                ),
                else_=candidates.c.lineup_consistency,
            ).label("lineup_consistency"),
            sa.case(
                (
                    sa.and_(~sa.func.coalesce(known, False), candidates.c.assigned_role.is_not(None)),
                    "basis_unavailable",
                ),
                else_=candidates.c.reason,
            ).label("reason"),
        )
        .outerjoin(context, join_keys)
        .cte("active_operational_roles")
    )


def assigned_participations(game_id: str | None = None, *, candidate_games: Select[str] | None = None) -> CTE:
    """One row per participant, with operational, profile and played fields separated."""
    assigned = active_assigned_roles(game_id, candidate_games=candidate_games)
    played = active_game_roles(game_id)
    query = (
        sa.select(
            GamePlayer.game_id,
            Game.series_id,
            GamePlayer.team_id,
            GamePlayer.player_id,
            GamePlayer.champion_id,
            *(
                assigned.c[name]
                for name in (
                    "profile_role",
                    "profile_original_role",
                    "profile_observed_at",
                    "provider_role_id",
                    "assigned_role",
                    "assignment_method",
                    "lineup_consistency",
                    "assignment_version",
                    "campaign_id",
                    "reason",
                )
            ),
            sa.func.coalesce(assigned.c.assignment_status, "unknown").label("assignment_status"),
            played.c.played_role,
            played.c.role_evidence,
        )
        .select_from(GamePlayer)
        .join(Game, Game.id == GamePlayer.game_id)
        .outerjoin(
            assigned,
            sa.and_(assigned.c.game_id == GamePlayer.game_id, assigned.c.player_id == GamePlayer.player_id),
        )
        .outerjoin(
            played,
            sa.and_(played.c.game_id == GamePlayer.game_id, played.c.player_id == GamePlayer.player_id),
        )
    )
    if game_id is not None:
        query = query.where(GamePlayer.game_id == game_id)
    if candidate_games is not None:
        query = query.where(GamePlayer.game_id.in_(candidate_games))
    return query.cte("role_participations")


def assigned_role_pairs() -> CTE:
    home = active_assigned_roles()
    away = home.alias("other_operational_role")
    return (
        sa.select(
            home.c.game_id,
            home.c.assigned_role,
            home.c.player_id,
            home.c.champion_id,
            home.c.team_id,
            away.c.team_id.label("opponent_team_id"),
            away.c.player_id.label("opponent_player_id"),
            away.c.champion_id.label("opponent_champion_id"),
        )
        .join(
            away,
            sa.and_(
                home.c.game_id == away.c.game_id,
                home.c.team_id < away.c.team_id,
                home.c.assigned_role == away.c.assigned_role,
            ),
        )
        .where(
            home.c.lineup_consistency.in_(COMPLETE),
            away.c.lineup_consistency.in_(COMPLETE),
            ~sa.select(GameTeam.team_id)
            .where(
                GameTeam.game_id == home.c.game_id, GameTeam.team_id.not_in((home.c.team_id, away.c.team_id))
            )
            .exists(),
        )
        .cte("opposing_assigned_roles")
    )


def assigned_role_coverage(conn: Connection) -> dict[int, dict]:
    if not assignment_schema_available(conn):
        return {}
    roles = active_assigned_roles()
    year = sa.cast(sa.extract("year", Series.start_time), sa.Integer).label("year")
    rows = conn.execute(
        sa.select(
            year,
            sa.func.count(roles.c.assigned_role).label("assigned"),
            sa.func.count().filter(roles.c.assignment_method == DIRECT).label("assigned_direct"),
            sa.func.count().filter(roles.c.assignment_method == REMAINING).label("assigned_remaining"),
            sa.func.count().filter(roles.c.assignment_status == "conflict").label("assignment_conflicts"),
        )
        .select_from(roles)
        .join(Series, Series.id == roles.c.series_id)
        .group_by(year)
    ).mappings()
    return {row["year"]: {key: value for key, value in row.items() if key != "year"} for row in rows}


def streamed_role_coverage(conn: Connection) -> dict[int, dict]:
    """Yearly operational totals from the same authorized candidates as detail."""
    if not assignment_schema_available(conn):
        return {}
    pool = _assignment_pool()
    live = (
        sa.select(sa.func.count())
        .select_from(GamePlayer)
        .where(GamePlayer.game_id == a.c.game_id, GamePlayer.team_id == a.c.team_id)
        .correlate(a)
        .scalar_subquery()
    )
    statement = pool.with_only_columns(
        a.c.game_id,
        a.c.team_id,
        a.c.campaign_id,
        sa.cast(sa.extract("year", Series.start_time), sa.Integer),
        a.c.assigned_role,
        a.c.assignment_method,
        a.c.assignment_status,
        a.c.lineup_consistency,
        pool.selected_columns.profile_role,
        sa.case((a.c.assignment_method == REMAINING, live)),
    ).order_by(a.c.game_id, a.c.team_id, a.c.campaign_id)
    totals: dict[int, dict] = {}
    with conn.execute(statement) as rows:
        for _, group in groupby(rows, itemgetter(0, 1, 2)):
            lineup = [tuple(row)[3:] for row in group]
            complete = [profile for _, _, _, _, status, profile, _ in lineup if status in COMPLETE]
            profiles = [role for role in complete if role is not None]
            supported = len(complete) == 5 and len(profiles) == 4 and len(set(profiles)) == 4
            for year, role, method, status, _, profile, actors in lineup:
                counts = totals.setdefault(
                    year, dict(assigned=0, assigned_direct=0, assigned_remaining=0, assignment_conflicts=0)
                )
                known = profile is not None or (method == REMAINING and actors == 5 and supported)
                if known:
                    counts["assigned"] += role is not None
                    counts["assigned_direct"] += method == DIRECT
                    counts["assigned_remaining"] += method == REMAINING
                counts["assignment_conflicts"] += status == "conflict" and (known or role is None)
    return totals
