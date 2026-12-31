"""Add historical enrichment domains and governance to Data Core v2."""

import sqlalchemy as sa
from alembic import op

revision = "c3e17b29d4a0"
down_revision = "8c41d8a2f6b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "enrichment_scope",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column("grant_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.CheckConstraint("origin IN ('synthetic', 'real')", name="ck_enrichment_origin"),
        sa.CheckConstraint("status IN ('active', 'halted', 'revoked')", name="ck_enrichment_scope_status"),
        sa.CheckConstraint("attempts >= 0", name="ck_enrichment_attempts_nonnegative"),
        sa.CheckConstraint("id = 1", name="ck_enrichment_single_scope"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "enrichment_suppressions",
        sa.Column("subject_kind", sa.String(length=16), nullable=False),
        sa.Column("subject_digest", sa.String(length=64), nullable=False),
        sa.Column("suppressed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("subject_kind IN ('player', 'series')", name="ck_enrichment_suppression_kind"),
        sa.PrimaryKeyConstraint("subject_kind", "subject_digest"),
    )
    op.create_table(
        "enrichment_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("series_id", sa.String(length=36), nullable=False),
        sa.Column("group_name", sa.String(length=255), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=True),
        sa.Column("lease", sa.String(length=36), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=32), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["series_id"], ["series.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("series_id", "group_name", name="uq_enrichment_series_group"),
    )
    op.create_table(
        "enrichment_attempts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("endpoint", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=255), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["enrichment_jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_enrichment_attempts_job", "enrichment_attempts", ["job_id"], unique=False)
    op.create_index(
        "ix_enrichment_attempts_window", "enrichment_attempts", ["endpoint", "attempted_at"], unique=False
    )
    op.create_table(
        "enrichment_revisions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("query_version", sa.String(length=255), nullable=False),
        sa.Column("provider_version", sa.String(length=255), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("number > 0", name="ck_enrichment_revision_positive"),
        sa.ForeignKeyConstraint(["job_id"], ["enrichment_jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "number", name="uq_enrichment_job_revision"),
    )
    op.create_table(
        "competition_observations",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("stage_id", sa.String(length=36), nullable=False),
        sa.Column("tournament_type", sa.String(length=255), nullable=True),
        sa.Column("venue_type", sa.String(length=255), nullable=True),
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["stage_id"], ["tournaments.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "stage_id"),
    )
    op.create_index(
        "ix_competition_observations_stage", "competition_observations", ["stage_id"], unique=False
    )
    op.create_table(
        "competition_parent_edges",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("child_external_id", sa.String(length=255), nullable=False),
        sa.Column("parent_external_id", sa.String(length=255), nullable=False),
        sa.CheckConstraint("child_external_id <> parent_external_id", name="ck_competition_edge_no_self"),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "child_external_id"),
    )
    op.create_table(
        "enrichment_field_coverage",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("path", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.CheckConstraint("row_count > 0", name="ck_enrichment_coverage_positive"),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "path", "status"),
    )
    op.create_table(
        "game_draft_actions",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("team_id", sa.String(length=36), nullable=False),
        sa.Column("action_type", sa.String(length=255), nullable=False),
        sa.Column("target_external_id", sa.String(length=255), nullable=True),
        sa.Column("target_type", sa.String(length=255), nullable=True),
        sa.Column("champion_id", sa.String(length=36), nullable=True),
        sa.Column("original_sequence", sa.String(length=255), nullable=True),
        sa.Column("normalized_order", sa.BigInteger(), nullable=True),
        sa.Column("phase", sa.String(length=255), nullable=True),
        sa.Column("validation_status", sa.String(length=24), nullable=False),
        sa.CheckConstraint(
            "normalized_order IS NULL OR normalized_order >= 0", name="ck_draft_order_nonnegative"
        ),
        sa.ForeignKeyConstraint(["champion_id"], ["champions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["game_id", "team_id"], ["game_teams.game_id", "game_teams.team_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "game_id", "external_id"),
    )
    op.create_index("ix_draft_champion", "game_draft_actions", ["champion_id"], unique=False)
    op.create_index(
        "ix_draft_game_order", "game_draft_actions", ["game_id", "normalized_order"], unique=False
    )
    op.create_index("ix_draft_participant", "game_draft_actions", ["game_id", "team_id"], unique=False)
    op.create_table(
        "game_team_baron_power_plays",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("team_id", sa.String(length=36), nullable=False),
        sa.Column("entry_number", sa.Integer(), nullable=False),
        sa.Column("value", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["game_id", "team_id"], ["game_teams.game_id", "game_teams.team_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "game_id", "team_id", "entry_number"),
    )
    op.create_index(
        "ix_baron_power_play_participant", "game_team_baron_power_plays", ["game_id", "team_id"], unique=False
    )
    op.create_table(
        "game_team_objective_coverage",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("team_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=255), nullable=False),
        sa.CheckConstraint(
            "status IN ('observed', 'empty', 'null', 'absent', 'not_selected', 'unavailable', 'invalid')",
            name="ck_team_objective_collection_status",
        ),
        sa.ForeignKeyConstraint(
            ["game_id", "team_id"], ["game_teams.game_id", "game_teams.team_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "game_id", "team_id"),
    )
    op.create_index(
        "ix_team_objective_coverage_participant",
        "game_team_objective_coverage",
        ["game_id", "team_id"],
        unique=False,
    )
    op.create_table(
        "game_team_performance",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("team_id", sa.String(length=36), nullable=False),
        sa.Column("total_money_earned", sa.BigInteger(), nullable=True),
        sa.Column("money", sa.BigInteger(), nullable=True),
        sa.Column("loadout_value", sa.BigInteger(), nullable=True),
        sa.Column("net_worth", sa.BigInteger(), nullable=True),
        sa.Column("damage_dealt", sa.BigInteger(), nullable=True),
        sa.Column("damage_taken", sa.BigInteger(), nullable=True),
        sa.Column("experience_points", sa.BigInteger(), nullable=True),
        sa.Column("kills", sa.BigInteger(), nullable=True),
        sa.Column("deaths", sa.BigInteger(), nullable=True),
        sa.Column("assists_given", sa.BigInteger(), nullable=True),
        sa.Column("assists_received", sa.BigInteger(), nullable=True),
        sa.Column("structures_destroyed", sa.BigInteger(), nullable=True),
        sa.Column("structures_captured", sa.BigInteger(), nullable=True),
        sa.Column("major_money_lead", sa.Float(), nullable=True),
        sa.Column("major_money_deficit", sa.Float(), nullable=True),
        sa.Column("vision_score", sa.Float(), nullable=True),
        sa.Column("vision_score_per_minute", sa.Float(), nullable=True),
        sa.Column("damage_per_money", sa.Float(), nullable=True),
        sa.Column("damage_per_minute", sa.Float(), nullable=True),
        sa.Column("money_per_minute", sa.Float(), nullable=True),
        sa.Column("forward_percentage", sa.Float(), nullable=True),
        sa.Column("kda_ratio", sa.Float(), nullable=True),
        sa.Column("kills_and_assists", sa.Float(), nullable=True),
        sa.Column("money_difference", sa.BigInteger(), nullable=True),
        sa.Column("side", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(
            ["game_id", "team_id"], ["game_teams.game_id", "game_teams.team_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "game_id", "team_id"),
    )
    op.create_index(
        "ix_team_performance_participant", "game_team_performance", ["game_id", "team_id"], unique=False
    )
    op.create_table(
        "objective_types",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("provider_type", sa.String(length=255), nullable=False),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "provider_type"),
    )
    op.create_table(
        "player_profile_observations",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("player_id", sa.String(length=36), nullable=False),
        sa.Column("profile_team_id", sa.String(length=36), nullable=True),
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["player_id"], ["players.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_team_id"], ["teams.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "player_id"),
    )
    op.create_index("ix_player_profile_player", "player_profile_observations", ["player_id"], unique=False)
    op.create_index(
        "ix_player_profile_team", "player_profile_observations", ["profile_team_id"], unique=False
    )
    op.create_table(
        "series_enrichment",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("format_external_id", sa.String(length=255), nullable=True),
        sa.Column("format_label", sa.String(length=255), nullable=True),
        sa.Column("recreated_from", sa.String(length=255), nullable=True),
        sa.Column("recreated_as", sa.String(length=255), nullable=True),
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id"),
    )
    op.create_table(
        "series_score_advantages",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("series_id", sa.String(length=36), nullable=False),
        sa.Column("team_id", sa.String(length=36), nullable=False),
        sa.Column("score_advantage", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["series_id", "team_id"], ["series_teams.series_id", "series_teams.team_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("revision_id", "team_id"),
    )
    op.create_index(
        "ix_series_score_advantage_participant",
        "series_score_advantages",
        ["series_id", "team_id"],
        unique=False,
    )
    op.create_table(
        "series_service_levels",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("product_name", sa.String(length=255), nullable=False),
        sa.Column("service_level", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "product_name"),
    )
    op.create_table(
        "team_profile_observations",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("team_id", sa.String(length=36), nullable=False),
        sa.Column("organization_external_id", sa.String(length=255), nullable=True),
        sa.Column("short_name", sa.String(length=255), nullable=True),
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "team_id"),
    )
    op.create_index("ix_team_profile_team", "team_profile_observations", ["team_id"], unique=False)
    op.create_table(
        "game_player_inventory",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("player_id", sa.String(length=36), nullable=False),
        sa.Column("entry_number", sa.Integer(), nullable=False),
        sa.Column("stack_external_id", sa.String(length=255), nullable=True),
        sa.Column("quantity", sa.BigInteger(), nullable=True),
        sa.CheckConstraint("quantity IS NULL OR quantity >= 0", name="ck_inventory_quantity_nonnegative"),
        sa.ForeignKeyConstraint(
            ["game_id", "player_id"], ["game_players.game_id", "game_players.player_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "game_id", "player_id", "entry_number"),
    )
    op.create_index(
        "ix_inventory_participant", "game_player_inventory", ["game_id", "player_id"], unique=False
    )
    op.create_table(
        "game_player_objective_coverage",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("player_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=255), nullable=False),
        sa.CheckConstraint(
            "status IN ('observed', 'empty', 'null', 'absent', 'not_selected', 'unavailable', 'invalid')",
            name="ck_player_objective_collection_status",
        ),
        sa.ForeignKeyConstraint(
            ["game_id", "player_id"], ["game_players.game_id", "game_players.player_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "game_id", "player_id"),
    )
    op.create_index(
        "ix_player_objective_coverage_participant",
        "game_player_objective_coverage",
        ["game_id", "player_id"],
        unique=False,
    )
    op.create_table(
        "game_player_performance",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("player_id", sa.String(length=36), nullable=False),
        sa.Column("total_money_earned", sa.BigInteger(), nullable=True),
        sa.Column("money", sa.BigInteger(), nullable=True),
        sa.Column("loadout_value", sa.BigInteger(), nullable=True),
        sa.Column("net_worth", sa.BigInteger(), nullable=True),
        sa.Column("damage_dealt", sa.BigInteger(), nullable=True),
        sa.Column("damage_taken", sa.BigInteger(), nullable=True),
        sa.Column("experience_points", sa.BigInteger(), nullable=True),
        sa.Column("kills", sa.BigInteger(), nullable=True),
        sa.Column("deaths", sa.BigInteger(), nullable=True),
        sa.Column("assists_given", sa.BigInteger(), nullable=True),
        sa.Column("assists_received", sa.BigInteger(), nullable=True),
        sa.Column("structures_destroyed", sa.BigInteger(), nullable=True),
        sa.Column("structures_captured", sa.BigInteger(), nullable=True),
        sa.Column("damage_percentage", sa.Float(), nullable=True),
        sa.Column("money_percentage", sa.Float(), nullable=True),
        sa.Column("kill_participation", sa.Float(), nullable=True),
        sa.Column("vision_score", sa.Float(), nullable=True),
        sa.Column("vision_score_per_minute", sa.Float(), nullable=True),
        sa.Column("damage_per_money", sa.Float(), nullable=True),
        sa.Column("damage_per_minute", sa.Float(), nullable=True),
        sa.Column("money_per_minute", sa.Float(), nullable=True),
        sa.Column("forward_percentage", sa.Float(), nullable=True),
        sa.Column("kda_ratio", sa.Float(), nullable=True),
        sa.Column("kills_and_assists", sa.Float(), nullable=True),
        sa.Column("participation_status", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(
            ["game_id", "player_id"], ["game_players.game_id", "game_players.player_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "game_id", "player_id"),
    )
    op.create_index(
        "ix_player_performance_participant", "game_player_performance", ["game_id", "player_id"], unique=False
    )
    op.create_table(
        "game_player_unit_kills",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("player_id", sa.String(length=36), nullable=False),
        sa.Column("entry_number", sa.Integer(), nullable=False),
        sa.Column("unit_name", sa.String(length=255), nullable=True),
        sa.Column("kill_count", sa.BigInteger(), nullable=True),
        sa.CheckConstraint("kill_count IS NULL OR kill_count >= 0", name="ck_unit_kill_count_nonnegative"),
        sa.ForeignKeyConstraint(
            ["game_id", "player_id"], ["game_players.game_id", "game_players.player_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "game_id", "player_id", "entry_number"),
    )
    op.create_index(
        "ix_unit_kills_participant", "game_player_unit_kills", ["game_id", "player_id"], unique=False
    )
    op.create_table(
        "game_team_objectives",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("team_id", sa.String(length=36), nullable=False),
        sa.Column("entry_number", sa.Integer(), nullable=False),
        sa.Column("provider_type", sa.String(length=255), nullable=False),
        sa.Column("completion_count", sa.BigInteger(), nullable=True),
        sa.Column("count_status", sa.String(length=255), nullable=False),
        sa.Column("completed_first", sa.Boolean(), nullable=True),
        sa.CheckConstraint(
            "(count_status = 'observed' AND completion_count IS NOT NULL AND completion_count >= 0) OR "
            "(count_status IN ('absent', 'null', 'invalid') AND completion_count IS NULL)",
            name="ck_team_objective_count_status",
        ),
        sa.CheckConstraint("entry_number >= 0", name="ck_team_objective_entry_nonnegative"),
        sa.ForeignKeyConstraint(
            ["revision_id", "game_id", "team_id"],
            [
                "game_team_objective_coverage.revision_id",
                "game_team_objective_coverage.game_id",
                "game_team_objective_coverage.team_id",
            ],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["revision_id", "provider_type"],
            ["objective_types.revision_id", "objective_types.provider_type"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "game_id", "team_id", "entry_number"),
    )
    op.create_index(
        "ix_team_objectives_type", "game_team_objectives", ["revision_id", "provider_type"], unique=False
    )
    op.create_table(
        "player_profile_roles",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("player_id", sa.String(length=36), nullable=False),
        sa.Column("role_external_id", sa.String(length=255), nullable=False),
        sa.Column("title_external_id", sa.String(length=255), nullable=True),
        sa.Column("role_name", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(
            ["revision_id", "player_id"],
            ["player_profile_observations.revision_id", "player_profile_observations.player_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "player_id", "role_external_id"),
    )
    op.create_table(
        "game_player_objectives",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("game_id", sa.String(length=36), nullable=False),
        sa.Column("player_id", sa.String(length=36), nullable=False),
        sa.Column("entry_number", sa.Integer(), nullable=False),
        sa.Column("provider_type", sa.String(length=255), nullable=False),
        sa.Column("completion_count", sa.BigInteger(), nullable=True),
        sa.Column("count_status", sa.String(length=255), nullable=False),
        sa.Column("completed_first", sa.Boolean(), nullable=True),
        sa.CheckConstraint(
            "(count_status = 'observed' AND completion_count IS NOT NULL AND completion_count >= 0) OR "
            "(count_status IN ('absent', 'null', 'invalid') AND completion_count IS NULL)",
            name="ck_player_objective_count_status",
        ),
        sa.CheckConstraint("entry_number >= 0", name="ck_player_objective_entry_nonnegative"),
        sa.ForeignKeyConstraint(
            ["revision_id", "game_id", "player_id"],
            [
                "game_player_objective_coverage.revision_id",
                "game_player_objective_coverage.game_id",
                "game_player_objective_coverage.player_id",
            ],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["revision_id", "provider_type"],
            ["objective_types.revision_id", "objective_types.provider_type"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["revision_id"], ["enrichment_revisions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("revision_id", "game_id", "player_id", "entry_number"),
    )
    op.create_index(
        "ix_player_objectives_type", "game_player_objectives", ["revision_id", "provider_type"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_player_objectives_type", table_name="game_player_objectives")
    op.drop_table("game_player_objectives")
    op.drop_table("player_profile_roles")
    op.drop_index("ix_team_objectives_type", table_name="game_team_objectives")
    op.drop_table("game_team_objectives")
    op.drop_index("ix_unit_kills_participant", table_name="game_player_unit_kills")
    op.drop_table("game_player_unit_kills")
    op.drop_index("ix_player_performance_participant", table_name="game_player_performance")
    op.drop_table("game_player_performance")
    op.drop_index("ix_player_objective_coverage_participant", table_name="game_player_objective_coverage")
    op.drop_table("game_player_objective_coverage")
    op.drop_index("ix_inventory_participant", table_name="game_player_inventory")
    op.drop_table("game_player_inventory")
    op.drop_index("ix_team_profile_team", table_name="team_profile_observations")
    op.drop_table("team_profile_observations")
    op.drop_table("series_service_levels")
    op.drop_index("ix_series_score_advantage_participant", table_name="series_score_advantages")
    op.drop_table("series_score_advantages")
    op.drop_table("series_enrichment")
    op.drop_index("ix_player_profile_team", table_name="player_profile_observations")
    op.drop_index("ix_player_profile_player", table_name="player_profile_observations")
    op.drop_table("player_profile_observations")
    op.drop_table("objective_types")
    op.drop_index("ix_team_performance_participant", table_name="game_team_performance")
    op.drop_table("game_team_performance")
    op.drop_index("ix_team_objective_coverage_participant", table_name="game_team_objective_coverage")
    op.drop_table("game_team_objective_coverage")
    op.drop_index("ix_baron_power_play_participant", table_name="game_team_baron_power_plays")
    op.drop_table("game_team_baron_power_plays")
    op.drop_index("ix_draft_participant", table_name="game_draft_actions")
    op.drop_index("ix_draft_game_order", table_name="game_draft_actions")
    op.drop_index("ix_draft_champion", table_name="game_draft_actions")
    op.drop_table("game_draft_actions")
    op.drop_table("enrichment_field_coverage")
    op.drop_table("competition_parent_edges")
    op.drop_index("ix_competition_observations_stage", table_name="competition_observations")
    op.drop_table("competition_observations")
    op.drop_table("enrichment_revisions")
    op.drop_index("ix_enrichment_attempts_window", table_name="enrichment_attempts")
    op.drop_index("ix_enrichment_attempts_job", table_name="enrichment_attempts")
    op.drop_table("enrichment_attempts")
    op.drop_table("enrichment_jobs")
    op.drop_table("enrichment_suppressions")
    op.drop_table("enrichment_scope")
