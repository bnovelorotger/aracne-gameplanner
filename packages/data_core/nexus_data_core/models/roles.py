"""Dated role evidence with independently governed source campaigns."""

import sqlalchemy as sa

from nexus_data_core.models.enrichment import identifier, reference, table, timestamp
from nexus_data_core.models.history import campaign

ROLE_VALUES = "'TOP','JUNGLE','MID','BOTTOM','SUPPORT'"
OPERATIONAL_PURPOSE = "role_assignment_grid_operational"
DIRECT = "GRID_PROFILE_PROPAGATION"
REMAINING = "LINEUP_REMAINING_ROLE"
COMPLETE = ("complete_distinct_roles", "complete_with_remaining_role")

profile_reads = table(
    "player_role_profile_reads",
    identifier("id", primary_key=True),
    sa.Column("player_id", sa.String(36), sa.ForeignKey("players.id", ondelete="CASCADE"), nullable=False),
    sa.Column("campaign_id", sa.String(255), sa.ForeignKey(campaign.c.id), nullable=False),
    reference("query_version", nullable=False),
    reference("content_hash", nullable=False),
    reference("collection_status", nullable=False),
    timestamp("observed_at"),
    sa.UniqueConstraint("player_id", "campaign_id", "observed_at", name="uq_role_profile_read_observation"),
    sa.CheckConstraint("collection_status IN ('empty','observed')", name="ck_role_profile_read_status"),
    sa.Index("ix_role_profile_player_date", "player_id", "observed_at"),
)

profile_values = table(
    "player_role_profile_values",
    sa.Column(
        "read_id",
        sa.String(36),
        sa.ForeignKey("player_role_profile_reads.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    sa.Column("provider_role_id", sa.String(255), primary_key=True),
    reference("provider_role_name"),
    reference("title_external_id", nullable=False),
    reference("canonical_role"),
    sa.CheckConstraint(
        f"canonical_role IS NULL OR canonical_role IN ({ROLE_VALUES})", name="ck_role_profile_value_role"
    ),
)

game_role_evidence = table(
    "game_player_role_evidence",
    identifier("id", primary_key=True),
    identifier("game_id"),
    identifier("player_id"),
    identifier("team_id"),
    sa.Column("champion_id", sa.String(36), sa.ForeignKey("champions.id"), nullable=False),
    sa.Column("campaign_id", sa.String(255), sa.ForeignKey(campaign.c.id), nullable=False),
    reference("source", nullable=False),
    reference("evidence_type", nullable=False),
    reference("method_version", nullable=False),
    reference("canonical_role"),
    reference("provider_role_id"),
    reference("status", nullable=False),
    reference("content_hash", nullable=False),
    timestamp("observed_at"),
    sa.ForeignKeyConstraint(
        ("game_id", "player_id"), ("game_players.game_id", "game_players.player_id"), ondelete="CASCADE"
    ),
    sa.ForeignKeyConstraint(
        ("game_id", "team_id"), ("game_teams.game_id", "game_teams.team_id"), ondelete="CASCADE"
    ),
    sa.UniqueConstraint(
        "game_id", "player_id", "source", "observed_at", name="uq_game_role_evidence_observation"
    ),
    sa.CheckConstraint(
        f"canonical_role IS NULL OR canonical_role IN ({ROLE_VALUES})", name="ck_game_role_evidence_role"
    ),
    sa.CheckConstraint(
        "status IN ('resolved','provisional','ambiguous','unknown','not_applicable')",
        name="ck_game_role_evidence_status",
    ),
    sa.CheckConstraint(
        "evidence_type IN ('provider_observed','external_verified',"
        "'inferred_validated','inferred_provisional')",
        name="ck_game_role_evidence_type",
    ),
    sa.CheckConstraint(
        "(canonical_role IS NOT NULL AND status IN ('resolved','provisional')) OR "
        "(canonical_role IS NULL AND status NOT IN ('resolved','provisional'))",
        name="ck_game_role_evidence_binding",
    ),
    sa.CheckConstraint(
        "status <> 'resolved' OR evidence_type <> 'inferred_provisional'",
        name="ck_game_role_evidence_publication",
    ),
    sa.Index("ix_game_role_player_source_date", "game_id", "player_id", "source", "observed_at"),
)

_CURRENT = sa.text("is_current")
game_role_assignments = table(
    "game_player_role_assignments",
    identifier("game_id", primary_key=True),
    identifier("player_id", primary_key=True),
    sa.Column("campaign_id", sa.String(255), sa.ForeignKey(campaign.c.id), primary_key=True),
    identifier("team_id"),
    sa.Column("is_current", sa.Boolean, nullable=False),
    sa.Column("assignment_version", sa.String(48), nullable=False),
    sa.Column("input_hash", sa.String(64), nullable=False),
    sa.Column("assigned_role", sa.String(16)),
    sa.Column("assignment_method", sa.String(32)),
    sa.Column("assignment_status", sa.String(16), nullable=False),
    sa.Column("lineup_consistency", sa.String(32), nullable=False),
    sa.Column("reason", sa.String(48), nullable=False),
    sa.Column("profile_read_id", sa.String(36)),
    sa.Column("legacy_revision_id", sa.String(36)),
    reference("provider_role_id"),
    sa.ForeignKeyConstraint(
        ("game_id", "player_id"), ("game_players.game_id", "game_players.player_id"), ondelete="CASCADE"
    ),
    sa.ForeignKeyConstraint(
        ("game_id", "team_id"), ("game_teams.game_id", "game_teams.team_id"), ondelete="CASCADE"
    ),
    sa.ForeignKeyConstraint(
        ("profile_read_id", "provider_role_id"),
        ("player_role_profile_values.read_id", "player_role_profile_values.provider_role_id"),
        ondelete="CASCADE",
    ),
    sa.ForeignKeyConstraint(
        ("legacy_revision_id", "player_id", "provider_role_id"),
        (
            "player_profile_roles.revision_id",
            "player_profile_roles.player_id",
            "player_profile_roles.role_external_id",
        ),
        ondelete="CASCADE",
    ),
    sa.CheckConstraint(
        f"assigned_role IS NULL OR assigned_role IN ({ROLE_VALUES})", name="ck_assigned_role_value"
    ),
    sa.CheckConstraint(
        "assignment_status IN ('assigned','unknown','ambiguous','conflict','not_applicable')",
        name="ck_assigned_role_status",
    ),
    sa.CheckConstraint(
        "lineup_consistency IN ('complete_distinct_roles','complete_with_remaining_role','conflict',"
        "'incomplete','additional','nonconventional','unresolved')",
        name="ck_assigned_lineup_status",
    ),
    sa.CheckConstraint(
        "(assigned_role IS NULL AND assignment_method IS NULL AND assignment_status <> 'assigned') OR "
        f"(assigned_role IS NOT NULL AND assignment_method IN ('{DIRECT}','{REMAINING}') "
        "AND assignment_status IN ('assigned','conflict'))",
        name="ck_assigned_role_method",
    ),
    sa.CheckConstraint(
        f"(assignment_method = '{DIRECT}' AND provider_role_id IS NOT NULL "
        "AND ((profile_read_id IS NULL) <> (legacy_revision_id IS NULL))) OR "
        f"((assignment_method IS NULL OR assignment_method <> '{DIRECT}') "
        "AND provider_role_id IS NULL AND profile_read_id IS NULL AND legacy_revision_id IS NULL)",
        name="ck_assigned_role_profile_binding",
    ),
    sa.Index(
        "ux_assigned_role_current",
        "game_id",
        "player_id",
        unique=True,
        sqlite_where=_CURRENT,
        postgresql_where=_CURRENT,
    ),
    sa.Index(
        "ix_assigned_role_current_value",
        "assigned_role",
        "game_id",
        sqlite_where=_CURRENT,
        postgresql_where=_CURRENT,
    ),
)
