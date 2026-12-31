"""Version GRID profile propagation as a local, zero-request history operation."""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import groupby
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from nexus_data_core.gold_enrichment import active_enrichment_revisions, active_facts
from nexus_data_core.gold_roles import active_game_roles
from nexus_data_core.ingestion.enrichment import EnrichmentError, content_digest
from nexus_data_core.models import Game, GamePlayer, GameTeam, Series
from nexus_data_core.models import enrichment as m
from nexus_data_core.models.history import campaign, retention
from nexus_data_core.models.roles import DIRECT, OPERATIONAL_PURPOSE, REMAINING, profile_reads, profile_values
from nexus_data_core.models.roles import game_role_assignments as assignments
from nexus_data_core.role_resolution import ROLES

VERSION = "grid-profile-lineup-v1"


@dataclass(frozen=True)
class Profile:
    value: str | None = None
    provider_role_id: str | None = None
    read_id: str | None = None
    legacy_revision: str | None = None
    ambiguous: bool = False


@dataclass(frozen=True)
class Participant:
    player: str
    champion: str | None
    participation: str | None = None
    played_role: str | None = None
    played_status: str | None = None


def resolve_lineup(
    actors: Sequence[Participant],
    profiles: Mapping[str, Profile],
    *,
    conventional_game: bool,
) -> list[dict[str, Any]]:
    """Use a profile for each exact actor and at most one elimination per eligible team-game."""
    values = {actor.player: profiles.get(actor.player, Profile()) for actor in actors}
    duplicates = Counter(role.value for role in values.values() if role.value is not None)
    conflicting = {
        actor.player
        for actor in actors
        if duplicates[values[actor.player].value or ""] > 1
        or actor.played_status == "ambiguous"
        or (
            actor.played_role is not None
            and values[actor.player].value is not None
            and actor.played_role != values[actor.player].value
        )
    }
    disputed_profile = any(profile.ambiguous for profile in values.values())
    conventional = (
        conventional_game
        and len(actors) == len(values) == 5
        and all(actor.champion is not None and actor.participation in (None, "active") for actor in actors)
    )
    unrepresented = set(ROLES) - duplicates.keys()
    remainder = next(iter(unrepresented)) if len(unrepresented) == 1 else None
    if conflicting or disputed_profile:
        context = "conflict"
    elif len(actors) < 5:
        context = "incomplete"
    elif len(actors) > 5:
        context = "additional"
    elif not conventional:
        context = "nonconventional"
    elif not unrepresented:
        context = "complete_distinct_roles"
    elif remainder and all(
        actor.played_role in (None, remainder) for actor in actors if values[actor.player].value is None
    ):
        context = "complete_with_remaining_role"
    else:
        context = "unresolved"
    rows = []
    for actor in actors:
        profile = values[actor.player]
        value = profile.value
        method = DIRECT if value else None
        status = "assigned" if value else "unknown"
        reason = "recognized_profile" if value else "profile_unavailable"
        if actor.player in conflicting:
            status, reason = "conflict", "incompatible_role_evidence"
        elif profile.ambiguous:
            status, reason = "ambiguous", "multiple_profile_roles"
        elif value is None and context == "complete_with_remaining_role":
            value, method, status, reason = remainder, REMAINING, "assigned", "four_distinct_profiles"
        elif value is None and actor.participation == "inactive":
            status, reason = "not_applicable", "inactive_participant"
        elif value is None and context != "unresolved":
            reason = context
        rows.append(
            {
                "player_id": actor.player,
                "assigned_role": value,
                "assignment_method": method,
                "assignment_status": status,
                "lineup_consistency": context,
                "reason": reason,
                "provider_role_id": profile.provider_role_id if method == DIRECT else None,
                "profile_read_id": profile.read_id if method == DIRECT else None,
                "legacy_revision_id": profile.legacy_revision if method == DIRECT else None,
            }
        )
    return rows


def _single_profile(rows: Sequence[Any], *, legacy: bool = False) -> Profile:
    tokens = {row.canonical_role for row in rows if row.canonical_role in ROLES}
    if len(tokens) != 1:
        return Profile(ambiguous=len(tokens) > 1)
    token = next(iter(tokens))
    selected = min((row for row in rows if row.canonical_role == token), key=lambda row: row.role_id)
    return Profile(
        token,
        selected.role_id,
        None if legacy else selected.source_id,
        selected.source_id if legacy else None,
    )


def retained_profiles(conn: Connection, scope_id: int) -> dict[str, Profile]:
    latest = (
        sa.select(
            profile_reads.c.player_id,
            profile_reads.c.id,
            sa.func.row_number()
            .over(
                partition_by=profile_reads.c.player_id,
                order_by=(profile_reads.c.observed_at.desc(), profile_reads.c.id.desc()),
            )
            .label("position"),
        )
        .join(campaign, campaign.c.id == profile_reads.c.campaign_id)
        .where(campaign.c.retention_id == scope_id, campaign.c.purpose == "role_profile_grid")
        .cte("assignment_latest_profiles")
    )
    observed = conn.execute(
        sa.select(
            latest.c.player_id,
            latest.c.id.label("source_id"),
            profile_values.c.canonical_role,
            profile_values.c.provider_role_id.label("role_id"),
        )
        .outerjoin(
            profile_values,
            sa.and_(profile_values.c.read_id == latest.c.id, profile_values.c.title_external_id == "3"),
        )
        .where(latest.c.position == 1)
        .order_by(latest.c.player_id)
    )
    profiles = {
        player: _single_profile(list(rows)) for player, rows in groupby(observed, lambda row: row.player_id)
    }
    active = active_enrichment_revisions(permanent=True)
    fallback = conn.execute(
        sa.select(
            m.roles.c.player_id,
            active.c.revision_id.label("source_id"),
            active.c.observed_at,
            sa.func.upper(m.roles.c.role_name).label("canonical_role"),
            m.roles.c.role_external_id.label("role_id"),
        )
        .join(active, active.c.revision_id == m.roles.c.revision_id)
        .where(m.roles.c.title_external_id == "3")
        .order_by(m.roles.c.player_id, active.c.observed_at.desc(), active.c.revision_id.desc())
    )
    for player, group in groupby(fallback, lambda row: row.player_id):
        if player not in profiles:
            rows = list(group)
            profiles[player] = _single_profile(
                [row for row in rows if row.source_id == rows[0].source_id], legacy=True
            )
    return profiles


def materialize_assignments(
    conn: Connection,
    *,
    series_ids: Sequence[str] | None = None,
    reconcile: bool = False,
    provider: str = "grid-open-access",
    origin: str = "real",
) -> dict[str, int]:
    """Write new games only by default. An explicit reconciliation can append corrected game revisions."""
    retained = conn.scalar(
        sa.select(retention.c.id).where(
            retention.c.id == 1,
            retention.c.revoked_at.is_(None),
            retention.c.provider == provider,
            retention.c.origin == origin,
        )
    )
    if retained is None:
        raise EnrichmentError("operational_role_retention_closed")
    if series_ids is not None and not series_ids:
        return {"games_created": 0, "games_revised": 0, "games_unchanged": 0, "rows_written": 0}
    eligible = (
        sa.select(Game.id)
        .join(Series, Series.id == Game.series_id)
        .where(
            Series.provider == provider,
            Series.data_origin == origin,
        )
    )
    if series_ids is not None:
        eligible = eligible.where(Game.series_id.in_(series_ids))
    prior = dict(
        conn.execute(
            sa.select(assignments.c.game_id, sa.func.min(assignments.c.input_hash))
            .where(assignments.c.is_current, assignments.c.game_id.in_(eligible))
            .group_by(assignments.c.game_id)
        )
        .tuples()
        .all()
    )
    if not reconcile:
        eligible = eligible.where(
            ~sa.select(assignments.c.game_id)
            .where(
                assignments.c.game_id == Game.id,
                assignments.c.is_current,
            )
            .exists()
        )
    scope = eligible.cte("assignment_batch_games")
    profiles = retained_profiles(conn, retained)
    active = active_enrichment_revisions(permanent=True)
    performance = active_facts(m.player_performance, active, "performance")
    actual = active_game_roles()
    teams = dict(
        conn.execute(
            sa.select(GameTeam.game_id, sa.func.count())
            .where(GameTeam.game_id.in_(sa.select(scope.c.id)))
            .group_by(GameTeam.game_id)
        )
        .tuples()
        .all()
    )
    roster = conn.execute(
        sa.select(
            GamePlayer.game_id,
            GamePlayer.team_id,
            GamePlayer.player_id,
            GamePlayer.champion_id,
            Game.status,
            performance.c.participation_status,
            actual.c.played_role,
            actual.c.role_status,
        )
        .select_from(GamePlayer)
        .join(scope, scope.c.id == GamePlayer.game_id)
        .join(Game, Game.id == scope.c.id)
        .outerjoin(
            performance,
            sa.and_(
                performance.c.game_id == GamePlayer.game_id, performance.c.player_id == GamePlayer.player_id
            ),
        )
        .outerjoin(
            actual,
            sa.and_(actual.c.game_id == GamePlayer.game_id, actual.c.player_id == GamePlayer.player_id),
        )
        .order_by(GamePlayer.game_id, GamePlayer.team_id, GamePlayer.player_id)
    )
    batch = f"assigned-roles-{uuid4()}"
    evaluation: list[dict[str, Any]] = []
    changed: list[str] = []
    counts = dict(
        games_created=0, games_revised=0, games_unchanged=len(prior) if not reconcile else 0, rows_written=0
    )
    for game_id, source_rows in groupby(roster, lambda row: row.game_id):
        grouped: dict[str, list[Participant]] = defaultdict(list)
        completed = False
        actors = set()
        for row in source_rows:
            if row.player_id in actors:
                raise EnrichmentError("operational_role_source_multiplies_participation")
            actors.add(row.player_id)
            completed = row.status == "completed"
            grouped[row.team_id].append(
                Participant(
                    row.player_id,
                    row.champion_id,
                    row.participation_status,
                    row.played_role,
                    row.role_status,
                )
            )
        rows = [
            dict(team_id=team, **row)
            for team, players in grouped.items()
            for row in resolve_lineup(players, profiles, conventional_game=completed and teams[game_id] == 2)
        ]
        fingerprint = content_digest((VERSION, rows))
        if prior.get(game_id) == fingerprint:
            counts["games_unchanged"] += 1
            continue
        counts["games_revised" if game_id in prior else "games_created"] += 1
        changed.append(game_id)
        evaluation.extend(
            dict(
                row,
                game_id=game_id,
                campaign_id=batch,
                assignment_version=VERSION,
                input_hash=fingerprint,
                is_current=True,
            )
            for row in rows
        )
    if evaluation:
        instant = datetime.now(UTC)
        conn.execute(
            campaign.insert().values(
                id=batch,
                retention_id=retained,
                grant_hash=content_digest((OPERATIONAL_PURPOSE, batch)),
                purpose=OPERATIONAL_PURPOSE,
                status="closed",
                budget=0,
                attempts=0,
                started_at=instant,
                ends_at=instant,
            )
        )
        for index in range(0, len(changed), 500):
            conn.execute(
                assignments.update()
                .where(
                    assignments.c.game_id.in_(changed[index : index + 500]),
                    assignments.c.is_current,
                )
                .values(is_current=False)
            )
        for index in range(0, len(evaluation), 3000):
            conn.execute(assignments.insert(), evaluation[index : index + 3000])
        counts["rows_written"] = len(evaluation)
    return counts
