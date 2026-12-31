"""Dated competitive reference overlay."""

import sqlalchemy as sa
from alembic import op

revision = "3c42b49a98ce"
down_revision = "1df70b2dc941"
branch_labels = None
depends_on = None


def upgrade() -> None:
    attributes = (
        "competition_name", "competition_code", "scope", "region", "region_status", "subregion", "tier",
        "category", "split", "edition", "phase", "stage_group", "group_status", "round", "source_url",
        "territory_source_url", "status", "confidence", "method",
    )
    op.create_table(
        "competition_context",
        sa.Column("provider", sa.String(32), nullable=False, primary_key=True),
        sa.Column("stage_external_id", sa.String(255), nullable=False, primary_key=True),
        sa.Column("valid_from", sa.Date, nullable=False, primary_key=True),
        sa.Column("valid_to", sa.Date, nullable=False),
        sa.Column("verified_at", sa.Date, nullable=False),
        sa.Column("competition_id", sa.String(36)),
        sa.Column("season", sa.Integer),
        *(sa.Column(field, sa.String(255)) for field in attributes),
        sa.CheckConstraint("valid_from < valid_to", name="ck_competition_context_interval"),
    )


def downgrade() -> None:
    op.drop_table("competition_context")
