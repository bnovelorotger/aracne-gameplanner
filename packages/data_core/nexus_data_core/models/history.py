"""Canonical history governance, independent of individual campaign deadlines."""

import sqlalchemy as sa

from nexus_data_core.models.enrichment import identifier, reference, table, timestamp

retention = table(
    "history_retention",
    sa.Column("id", sa.Integer, primary_key=True),
    reference("provider", nullable=False),
    reference("origin", nullable=False),
    reference("approval_reference", nullable=False),
    timestamp("authorized_at"),
    timestamp("revoked_at", nullable=True),
    sa.CheckConstraint("origin IN ('real', 'synthetic')", name="ck_history_retention_origin"),
)

campaign = table(
    "history_campaigns",
    reference("id", nullable=False),
    sa.Column("retention_id", sa.ForeignKey("history_retention.id"), nullable=False),
    reference("grant_hash", nullable=False),
    reference("purpose", nullable=False),
    reference("status", nullable=False),
    sa.Column("budget", sa.Integer, nullable=False),
    sa.Column("attempts", sa.Integer, nullable=False),
    timestamp("started_at"),
    timestamp("ends_at"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("grant_hash", name="uq_history_campaign_grant"),
    sa.CheckConstraint("attempts >= 0 AND attempts <= budget", name="ck_history_campaign_budget"),
    sa.CheckConstraint("status IN ('active', 'halted', 'closed')", name="ck_history_campaign_status"),
)

sources = table(
    "history_revision_sources",
    identifier("revision_id", sa.ForeignKey("enrichment_revisions.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("campaign_id", sa.ForeignKey("history_campaigns.id"), nullable=False),
    sa.Index("ix_history_revision_campaign", "campaign_id"),
)

requests = table(
    "history_requests",
    identifier("id", primary_key=True),
    sa.Column("campaign_id", sa.ForeignKey("history_campaigns.id"), nullable=False),
    reference("endpoint", nullable=False),
    reference("group_name", nullable=False),
    reference("subject_digest"),
    reference("status", nullable=False),
    timestamp("attempted_at"),
    sa.Index("ix_history_requests_window", "endpoint", "attempted_at"),
    sa.Index("ix_history_requests_campaign", "campaign_id"),
)

watermarks = table(
    "history_watermarks",
    reference("stream", nullable=False),
    timestamp("through_at"),
    timestamp("updated_at"),
    sa.PrimaryKeyConstraint("stream"),
)
