"""Normalized, revisioned enrichment in an explicitly initialized successor store."""

import sqlalchemy as sa

from nexus_data_core.models.entities import Base


def identifier(name: str, *args: sa.ForeignKey, primary_key: bool = False) -> sa.Column[str]:
    return sa.Column(name, sa.String(36), *args, primary_key=primary_key, nullable=False)


def parent(table: str, column: str = "id") -> sa.ForeignKey:
    return sa.ForeignKey(f"{table}.{column}", ondelete="CASCADE")


def reference(name: str, *, nullable: bool = True) -> sa.Column[str]:
    return sa.Column(name, sa.String(255), nullable=nullable)


def timestamp(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def table(name: str, *parts: sa.Column | sa.Constraint | sa.Index) -> sa.Table:
    return sa.Table(name, Base.metadata, *parts)


def attempt_check(name: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(f"{name} >= 0", name=f"ck_enrichment_{name}_nonnegative")


scope = table(
    "enrichment_scope",
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("provider", sa.String(32), nullable=False),
    sa.Column("origin", sa.String(16), nullable=False),
    sa.Column("grant_hash", sa.String(64), nullable=False),
    sa.Column("status", sa.String(16), nullable=False),
    sa.Column("attempts", sa.Integer, nullable=False),
    timestamp("expires_at", nullable=True),
    sa.CheckConstraint("id = 1", name="ck_enrichment_single_scope"),
    sa.CheckConstraint("origin IN ('synthetic', 'real')", name="ck_enrichment_origin"),
    sa.CheckConstraint("status IN ('active', 'halted', 'revoked')", name="ck_enrichment_scope_status"),
    attempt_check("attempts"),
)

suppression = table(
    "enrichment_suppressions",
    sa.Column("subject_kind", sa.String(16), primary_key=True),
    sa.Column("subject_digest", sa.String(64), primary_key=True),
    timestamp("suppressed_at"),
    sa.CheckConstraint("subject_kind IN ('player', 'series')", name="ck_enrichment_suppression_kind"),
)

jobs = table(
    "enrichment_jobs",
    identifier("id", primary_key=True),
    identifier("series_id", parent("series")),
    reference("group_name", nullable=False),
    sa.Column("revision_number", sa.Integer),
    sa.Column("lease", sa.String(36)),
    timestamp("lease_until", nullable=True),
    sa.Column("last_status", sa.String(32), nullable=False),
    timestamp("attempted_at"),
    sa.UniqueConstraint("series_id", "group_name", name="uq_enrichment_series_group"),
)

attempts = table(
    "enrichment_attempts",
    identifier("id", primary_key=True),
    identifier("job_id", parent("enrichment_jobs")),
    reference("endpoint", nullable=False),
    reference("status", nullable=False),
    timestamp("attempted_at"),
    sa.Index("ix_enrichment_attempts_window", "endpoint", "attempted_at"),
    sa.Index("ix_enrichment_attempts_job", "job_id"),
)

revisions = table(
    "enrichment_revisions",
    identifier("id", primary_key=True),
    identifier("job_id", parent("enrichment_jobs")),
    sa.Column("number", sa.Integer, nullable=False),
    sa.Column("content_hash", sa.String(64), nullable=False),
    reference("query_version", nullable=False),
    reference("provider_version"),
    timestamp("observed_at"),
    sa.UniqueConstraint("job_id", "number", name="uq_enrichment_job_revision"),
    sa.CheckConstraint("number > 0", name="ck_enrichment_revision_positive"),
)


def revision_key() -> sa.Column[str]:
    return identifier("revision_id", parent("enrichment_revisions"), primary_key=True)


def participant_fk(kind: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["game_id", f"{kind}_id"], [f"game_{kind}s.game_id", f"game_{kind}s.{kind}_id"], ondelete="CASCADE"
    )


field_coverage = table(
    "enrichment_field_coverage",
    revision_key(),
    sa.Column("path", sa.String(255), primary_key=True),
    sa.Column("status", sa.String(24), primary_key=True),
    sa.Column("row_count", sa.Integer, nullable=False),
    sa.CheckConstraint("row_count > 0", name="ck_enrichment_coverage_positive"),
)

competition = table(
    "competition_observations",
    revision_key(),
    identifier("stage_id", parent("tournaments"), primary_key=True),
    reference("tournament_type"),
    reference("venue_type"),
    timestamp("provider_updated_at", nullable=True),
    sa.Index("ix_competition_observations_stage", "stage_id"),
)

competition_edges = table(
    "competition_parent_edges",
    revision_key(),
    sa.Column("child_external_id", sa.String(255), primary_key=True),
    reference("parent_external_id", nullable=False),
    reference("parent_name"),
    reference("parent_type"),
    sa.CheckConstraint("child_external_id <> parent_external_id", name="ck_competition_edge_no_self"),
)

team_profiles = table(
    "team_profile_observations",
    revision_key(),
    identifier("team_id", parent("teams"), primary_key=True),
    reference("organization_external_id"),
    reference("short_name"),
    timestamp("provider_updated_at", nullable=True),
    sa.Index("ix_team_profile_team", "team_id"),
)

profiles = table(
    "player_profile_observations",
    revision_key(),
    identifier("player_id", parent("players"), primary_key=True),
    sa.Column("profile_team_id", sa.String(36), sa.ForeignKey("teams.id", ondelete="SET NULL")),
    timestamp("provider_updated_at", nullable=True),
    sa.Index("ix_player_profile_player", "player_id"),
    sa.Index("ix_player_profile_team", "profile_team_id"),
)

roles = table(
    "player_profile_roles",
    revision_key(),
    identifier("player_id", primary_key=True),
    sa.Column("role_external_id", sa.String(255), primary_key=True),
    reference("title_external_id"),
    reference("role_name"),
    sa.ForeignKeyConstraint(
        ["revision_id", "player_id"],
        ["player_profile_observations.revision_id", "player_profile_observations.player_id"],
        ondelete="CASCADE",
    ),
)

series_metadata = table(
    "series_enrichment",
    revision_key(),
    reference("format_external_id"),
    reference("format_label"),
    reference("recreated_from"),
    reference("recreated_as"),
    timestamp("provider_updated_at", nullable=True),
)

series_advantages = table(
    "series_score_advantages",
    revision_key(),
    identifier("series_id"),
    identifier("team_id", primary_key=True),
    sa.Column("score_advantage", sa.Integer),
    sa.ForeignKeyConstraint(
        ["series_id", "team_id"], ["series_teams.series_id", "series_teams.team_id"], ondelete="CASCADE"
    ),
    sa.Index("ix_series_score_advantage_participant", "series_id", "team_id"),
)

service_levels = table(
    "series_service_levels",
    revision_key(),
    sa.Column("product_name", sa.String(255), primary_key=True),
    reference("service_level"),
)

draft = table(
    "game_draft_actions",
    revision_key(),
    identifier("game_id", primary_key=True),
    sa.Column("external_id", sa.String(255), primary_key=True),
    identifier("team_id"),
    reference("action_type", nullable=False),
    reference("target_external_id"),
    reference("target_type"),
    sa.Column("champion_id", sa.String(36), sa.ForeignKey("champions.id", ondelete="SET NULL")),
    reference("original_sequence"),
    sa.Column("normalized_order", sa.BigInteger),
    reference("phase"),
    sa.Column("validation_status", sa.String(24), nullable=False),
    participant_fk("team"),
    sa.Index("ix_draft_participant", "game_id", "team_id"),
    sa.Index("ix_draft_champion", "champion_id"),
    sa.Index("ix_draft_game_order", "game_id", "normalized_order"),
    sa.CheckConstraint(
        "normalized_order IS NULL OR normalized_order >= 0", name="ck_draft_order_nonnegative"
    ),
)

ECONOMY = {
    "totalMoneyEarned": "total_money_earned",
    "money": "money",
    "loadoutValue": "loadout_value",
    "netWorth": "net_worth",
}
COUNTS = {
    "damageDealt": "damage_dealt",
    "damageTaken": "damage_taken",
    "experiencePoints": "experience_points",
    "kills": "kills",
    "deaths": "deaths",
    "killAssistsGiven": "assists_given",
    "killAssistsReceived": "assists_received",
    "structuresDestroyed": "structures_destroyed",
    "structuresCaptured": "structures_captured",
}
RATES = {
    "visionScore": "vision_score",
    "visionScorePerMinute": "vision_score_per_minute",
    "damagePerMoney": "damage_per_money",
    "damagePerMinute": "damage_per_minute",
    "moneyPerMinute": "money_per_minute",
    "forwardPercentage": "forward_percentage",
    "kdaRatio": "kda_ratio",
    "killsAndAssists": "kills_and_assists",
}
TEAM_RATES = {"majorMoneyLead": "major_money_lead", "majorMoneyDeficit": "major_money_deficit"}
PLAYER_RATES = {
    "damagePercentage": "damage_percentage",
    "moneyPercentage": "money_percentage",
    "killParticipation": "kill_participation",
}


def performance_table(kind: str) -> sa.Table:
    specific = (
        [reference("participation_status")]
        if kind == "player"
        else [sa.Column("money_difference", sa.BigInteger), reference("side")]
    )
    rates = (PLAYER_RATES if kind == "player" else TEAM_RATES) | RATES
    fields = [sa.Column(key, sa.BigInteger) for key in (ECONOMY | COUNTS).values()]
    fields.extend(sa.Column(key, sa.Float) for key in rates.values())
    return table(
        f"game_{kind}_performance",
        revision_key(),
        identifier("game_id", primary_key=True),
        identifier(f"{kind}_id", primary_key=True),
        participant_fk(kind),
        sa.Index(f"ix_{kind}_performance_participant", "game_id", f"{kind}_id"),
        *fields,
        *specific,
    )


team_performance = performance_table("team")
player_performance = performance_table("player")

objective_types = table(
    "objective_types",
    revision_key(),
    sa.Column("provider_type", sa.String(255), primary_key=True),
)

COLLECTION_STATUSES = ("observed", "empty", "null", "absent", "not_selected", "unavailable", "invalid")


def observations(kind: str) -> tuple[sa.Table, sa.Table]:
    collection = table(
        f"game_{kind}_objective_coverage",
        revision_key(),
        identifier("game_id", primary_key=True),
        identifier(f"{kind}_id", primary_key=True),
        reference("status", nullable=False),
        participant_fk(kind),
        sa.Index(f"ix_{kind}_objective_coverage_participant", "game_id", f"{kind}_id"),
        sa.CheckConstraint(
            "status IN (" + ", ".join(f"'{status}'" for status in COLLECTION_STATUSES) + ")",
            name=f"ck_{kind}_objective_collection_status",
        ),
    )
    rows = table(
        f"game_{kind}_objectives",
        revision_key(),
        identifier("game_id", primary_key=True),
        identifier(f"{kind}_id", primary_key=True),
        sa.Column("entry_number", sa.Integer, primary_key=True),
        reference("provider_type", nullable=False),
        sa.Column("completion_count", sa.BigInteger),
        reference("count_status", nullable=False),
        sa.Column("completed_first", sa.Boolean),
        sa.CheckConstraint("entry_number >= 0", name=f"ck_{kind}_objective_entry_nonnegative"),
        sa.CheckConstraint(
            "(count_status = 'observed' AND completion_count IS NOT NULL AND completion_count >= 0) OR "
            "(count_status IN ('absent', 'null', 'invalid') AND completion_count IS NULL)",
            name=f"ck_{kind}_objective_count_status",
        ),
        sa.ForeignKeyConstraint(
            ["revision_id", "provider_type"],
            ["objective_types.revision_id", "objective_types.provider_type"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["revision_id", "game_id", f"{kind}_id"],
            [f"{collection.name}.revision_id", f"{collection.name}.game_id", f"{collection.name}.{kind}_id"],
            ondelete="CASCADE",
        ),
        sa.Index(f"ix_{kind}_objectives_type", "revision_id", "provider_type"),
    )
    return collection, rows


team_objective_coverage, team_objectives = observations("team")
player_objective_coverage, player_objectives = observations("player")

baron_plays = table(
    "game_team_baron_power_plays",
    revision_key(),
    identifier("game_id", primary_key=True),
    identifier("team_id", primary_key=True),
    sa.Column("entry_number", sa.Integer, primary_key=True),
    sa.Column("value", sa.BigInteger),
    participant_fk("team"),
    sa.Index("ix_baron_power_play_participant", "game_id", "team_id"),
)

player_inventory = table(
    "game_player_inventory",
    revision_key(),
    identifier("game_id", primary_key=True),
    identifier("player_id", primary_key=True),
    sa.Column("entry_number", sa.Integer, primary_key=True),
    reference("stack_external_id"),
    sa.Column("quantity", sa.BigInteger),
    participant_fk("player"),
    sa.CheckConstraint("quantity IS NULL OR quantity >= 0", name="ck_inventory_quantity_nonnegative"),
    sa.Index("ix_inventory_participant", "game_id", "player_id"),
)


unit_kills = table(
    "game_player_unit_kills",
    revision_key(),
    identifier("game_id", primary_key=True),
    identifier("player_id", primary_key=True),
    sa.Column("entry_number", sa.Integer, primary_key=True),
    reference("unit_name"),
    sa.Column("kill_count", sa.BigInteger),
    participant_fk("player"),
    sa.CheckConstraint("kill_count IS NULL OR kill_count >= 0", name="ck_unit_kill_count_nonnegative"),
    sa.Index("ix_unit_kills_participant", "game_id", "player_id"),
)
