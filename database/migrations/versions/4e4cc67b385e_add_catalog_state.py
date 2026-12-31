"""Add private catalog synchronization records."""

import sqlalchemy as sa
from alembic import op

revision = "4e4cc67b385e"
down_revision = "20cb1aded5ab"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "catalog_series",
        sa.Column("series_id", sa.String(36), sa.ForeignKey("series.id"), primary_key=True),
        sa.Column("competition", sa.String(32), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
    )
    op.create_table(
        "catalog_suppressions",
        sa.Column("player_digest", sa.String(64), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("catalog_suppressions")
    op.drop_table("catalog_series")
