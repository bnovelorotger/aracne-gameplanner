"""Bind played-role evidence and append an idempotent revision under its campaign."""

from datetime import UTC, datetime
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from nexus_data_core.ingestion.enrichment import EnrichmentError, content_digest
from nexus_data_core.models import Champion, Game, GamePlayer, Player, Series, Team
from nexus_data_core.models.history import campaign, retention
from nexus_data_core.models.roles import game_role_evidence as evidence
from nexus_data_core.role_resolution import ROLES

PURPOSES = {
    "provider_observed": "role_game_grid_verified",
    "external_verified": "role_game_external_verified",
    "inferred_validated": "role_game_inference_validated",
}


def append_role_evidence(
    conn: Connection,
    *,
    campaign_id: str,
    series_external_id: str,
    game_external_id: str,
    team_external_id: str,
    player_external_id: str,
    champion_external_id: str,
    source: str,
    evidence_type: str,
    method_version: str,
    role: str | None,
    status: str,
    observed_at: datetime,
    provider_role_id: str | None = None,
) -> str:
    if (
        evidence_type not in PURPOSES
        or observed_at.utcoffset() is None
        or (status == "resolved" and role not in ROLES)
        or (status in {"unknown", "ambiguous", "not_applicable"} and role is not None)
        or status not in {"resolved", "unknown", "ambiguous", "not_applicable"}
        or not source
        or not method_version
    ):
        raise EnrichmentError("invalid_played_role_evidence")
    if evidence_type == "provider_observed" and (
        source != "grid-open-access" or (status == "resolved" and not provider_role_id)
    ):
        raise EnrichmentError("provider_played_role_requires_original_identity")
    authorization = conn.execute(
        sa.select(retention.c.provider, retention.c.origin)
        .join(campaign)
        .where(
            campaign.c.id == campaign_id,
            campaign.c.purpose == PURPOSES[evidence_type],
            retention.c.revoked_at.is_(None),
        )
    ).one_or_none()
    if authorization is None:
        raise EnrichmentError("played_role_campaign_not_authorized")
    member = conn.execute(
        sa.select(GamePlayer.game_id, GamePlayer.player_id, GamePlayer.team_id, GamePlayer.champion_id)
        .select_from(GamePlayer)
        .join(Game, Game.id == GamePlayer.game_id)
        .join(Series, Series.id == Game.series_id)
        .join(Player, Player.id == GamePlayer.player_id)
        .join(Team, Team.id == GamePlayer.team_id)
        .join(Champion, Champion.id == GamePlayer.champion_id)
        .where(
            Series.external_id == series_external_id,
            Game.external_id == game_external_id,
            Player.external_id == player_external_id,
            Team.external_id == team_external_id,
            Champion.external_id == champion_external_id,
            Series.provider == authorization.provider,
            Series.data_origin == authorization.origin,
        )
    ).one_or_none()
    if member is None:
        raise EnrichmentError("played_role_actor_binding_failed")
    content = content_digest(
        (tuple(member), campaign_id, source, evidence_type, method_version, role, status, provider_role_id)
    )
    prior = conn.execute(
        sa.select(evidence.c.content_hash, evidence.c.observed_at)
        .where(
            evidence.c.game_id == member.game_id,
            evidence.c.player_id == member.player_id,
            evidence.c.source == source,
        )
        .order_by(evidence.c.observed_at.desc())
        .limit(1)
    ).one_or_none()
    if prior and prior.content_hash == content:
        return "unchanged"
    if prior:
        previous_time = prior.observed_at
        if previous_time.tzinfo is None:
            previous_time = previous_time.replace(tzinfo=UTC)
        if observed_at <= previous_time:
            raise EnrichmentError("played_role_correction_requires_new_observation")
    conn.execute(
        evidence.insert().values(
            id=str(uuid4()),
            campaign_id=campaign_id,
            source=source,
            evidence_type=evidence_type,
            method_version=method_version,
            canonical_role=role,
            provider_role_id=provider_role_id,
            status=status,
            content_hash=content,
            observed_at=observed_at,
            **member._mapping,
        )
    )
    return "corrected" if prior else "created"
