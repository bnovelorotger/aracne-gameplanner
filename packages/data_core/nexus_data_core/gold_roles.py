"""One active played-role assertion per retained game participation."""

from collections import defaultdict
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.sql.selectable import CTE

from nexus_data_core.models import Game, GamePlayer, GameTeam, Series
from nexus_data_core.models.history import campaign, retention
from nexus_data_core.models.roles import game_role_evidence as evidence


def role_schema_available(conn: Connection) -> bool:
    return sa.inspect(conn).has_table(evidence.name)


def active_game_roles(game_id: str | None = None) -> CTE:
    priority = {"provider_observed": 3, "external_verified": 2, "inferred_validated": 1}
    ranked = (
        sa.select(
            *evidence.c,
            sa.func.row_number()
            .over(
                partition_by=(evidence.c.game_id, evidence.c.player_id, evidence.c.source),
                order_by=(evidence.c.observed_at.desc(), evidence.c.id.desc()),
            )
            .label("position"),
        )
        .select_from(evidence)
        .join(campaign, campaign.c.id == evidence.c.campaign_id)
        .join(retention, retention.c.id == campaign.c.retention_id)
        .join(Game, Game.id == evidence.c.game_id)
        .join(Series, Series.id == Game.series_id)
        .join(
            GamePlayer,
            sa.and_(GamePlayer.game_id == evidence.c.game_id, GamePlayer.player_id == evidence.c.player_id),
        )
        .where(
            retention.c.revoked_at.is_(None),
            retention.c.origin == Series.data_origin,
            retention.c.provider == Series.provider,
            sa.or_(
                sa.and_(
                    campaign.c.purpose == "role_game_grid_verified",
                    evidence.c.evidence_type == "provider_observed",
                ),
                sa.and_(
                    campaign.c.purpose == "role_game_external_verified",
                    evidence.c.evidence_type == "external_verified",
                ),
                sa.and_(
                    campaign.c.purpose == "role_game_inference_validated",
                    evidence.c.evidence_type == "inferred_validated",
                ),
            ),
        )
    )
    if game_id is not None:
        ranked = ranked.where(evidence.c.game_id == game_id)
    rows = ranked.cte("role_latest_by_source")
    current = (
        sa.select(*rows.c)
        .join(
            GamePlayer,
            sa.and_(
                GamePlayer.game_id == rows.c.game_id,
                GamePlayer.player_id == rows.c.player_id,
                GamePlayer.team_id == rows.c.team_id,
                GamePlayer.champion_id == rows.c.champion_id,
            ),
        )
        .where(rows.c.position == 1)
        .cte("role_matching_participation")
    )
    resolved = current.c.status == "resolved"
    conflicts = sa.or_(
        sa.func.count(sa.distinct(current.c.canonical_role)).filter(resolved) > 1,
        sa.func.count().filter(current.c.status == "ambiguous") > 0,
    )
    selected = (
        sa.select(
            current.c.game_id,
            current.c.player_id,
            current.c.team_id,
            sa.case(
                (conflicts, "ambiguous"),
                (sa.func.count().filter(resolved) > 0, "resolved"),
                (sa.func.count().filter(current.c.status == "not_applicable") > 0, "not_applicable"),
                else_="unknown",
            ).label("status"),
            sa.func.min(current.c.canonical_role).filter(resolved).label("role"),
            sa.func.max(sa.case(priority, value=current.c.evidence_type)).filter(resolved).label("priority"),
            *(
                sa.func.min(current.c.source).filter(resolved, current.c.evidence_type == kind).label(kind)
                for kind in priority
            ),
        )
        .group_by(current.c.game_id, current.c.player_id, current.c.team_id)
        .cte("role_resolved_by_participation")
    )
    duplicate = (
        sa.func.count()
        .filter(selected.c.status == "resolved")
        .over(partition_by=(selected.c.game_id, selected.c.team_id, selected.c.role))
        > 1
    )
    good = sa.and_(selected.c.status == "resolved", ~duplicate)
    return sa.select(
        selected.c.game_id,
        selected.c.player_id,
        selected.c.team_id,
        sa.case((good, selected.c.role)).label("played_role"),
        sa.case((duplicate, "ambiguous"), else_=selected.c.status).label("role_status"),
        sa.case((good, sa.case({v: k for k, v in priority.items()}, value=selected.c.priority))).label(
            "role_evidence"
        ),
        sa.case(
            (good, sa.case({v: selected.c[k] for k, v in priority.items()}, value=selected.c.priority))
        ).label("role_source"),
    ).cte("active_played_roles")


def detail_roles(conn: Connection, game_id: str) -> dict:
    if not role_schema_available(conn):
        return {}
    roles = active_game_roles(game_id)
    return {row["player_id"]: dict(row) for row in conn.execute(sa.select(roles)).mappings()}


def opposing_role_pairs() -> CTE:
    """One observed pair per game and shared played role, in stable team order."""
    roles = active_game_roles()
    opponent = roles.alias("opponent_role")
    their_player = GamePlayer.__table__.alias("opponent_role_participation")
    return (
        sa.select(
            roles.c.game_id,
            roles.c.played_role,
            roles.c.team_id,
            roles.c.player_id,
            GamePlayer.champion_id,
            roles.c.role_evidence,
            opponent.c.team_id.label("opponent_team_id"),
            opponent.c.player_id.label("opponent_player_id"),
            their_player.c.champion_id.label("opponent_champion_id"),
            opponent.c.role_evidence.label("opponent_role_evidence"),
        )
        .join(
            opponent,
            sa.and_(
                opponent.c.game_id == roles.c.game_id,
                opponent.c.team_id > roles.c.team_id,
                opponent.c.played_role == roles.c.played_role,
            ),
        )
        .join(
            GamePlayer,
            sa.and_(GamePlayer.game_id == roles.c.game_id, GamePlayer.player_id == roles.c.player_id),
        )
        .join(
            their_player,
            sa.and_(
                their_player.c.game_id == roles.c.game_id, their_player.c.player_id == opponent.c.player_id
            ),
        )
        .where(
            roles.c.played_role.is_not(None),
            ~sa.select(GameTeam.team_id)
            .where(
                GameTeam.game_id == roles.c.game_id,
                GameTeam.team_id.not_in((roles.c.team_id, opponent.c.team_id)),
            )
            .exists(),
        )
        .cte("opposing_played_role_pairs")
    )


def attach_pick_roles(lineup: list[dict[str, Any]], draft: list[dict[str, Any]]) -> None:
    players: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for participant in lineup:
        if participant["_champion_id"]:
            players[participant["_team_id"], participant["_champion_id"]].append(participant)
    for action in draft:
        actors = players.get((action.pop("_team_id"), action.pop("_champion_id")), [])
        if action["action_type"].casefold() == "pick" and len(actors) == 1:
            actor = actors[0]
            action.update(
                final_player=actor["handle"],
                final_played_role=actor["played_role"],
                final_role_evidence=actor["role_evidence"],
                final_role_status=actor["role_status"],
            )
            if "assigned_role" in actor:
                action.update(
                    final_assigned_role=actor["assigned_role"],
                    final_assignment_method=actor["assignment_method"],
                    final_lineup_consistency=actor["lineup_consistency"],
                )


def role_coverage(conn: Connection) -> list[dict]:
    year = sa.cast(sa.extract("year", Series.start_time), sa.Integer).label("calendar_year")
    statement = (
        sa.select(
            year,
            sa.func.count().label("participations"),
            sa.func.count().filter(GamePlayer.champion_id.is_not(None)).label("eligible"),
        )
        .select_from(GamePlayer)
        .join(Game, Game.id == GamePlayer.game_id)
        .join(Series, Series.id == Game.series_id)
        .group_by(year)
        .order_by(year)
    )
    if not role_schema_available(conn):
        return [dict(row) | {"resolved": 0, "ambiguous": 0} for row in conn.execute(statement).mappings()]
    roles = active_game_roles()
    statement = statement.outerjoin(
        roles, sa.and_(roles.c.game_id == GamePlayer.game_id, roles.c.player_id == GamePlayer.player_id)
    ).add_columns(
        sa.func.count(roles.c.played_role).label("resolved"),
        sa.func.count().filter(roles.c.role_status == "ambiguous").label("ambiguous"),
    )
    return [dict(row) for row in conn.execute(statement).mappings()]
