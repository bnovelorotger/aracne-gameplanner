"""Scope expiry and competitive labels for selective enrichment."""

import sqlalchemy as sa
from alembic import op

revision = "1df70b2dc941"
down_revision = "c3e17b29d4a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("enrichment_scope", sa.Column("expires_at", sa.DateTime(timezone=True)))
    op.add_column("competition_parent_edges", sa.Column("parent_name", sa.String(255)))
    op.add_column("competition_parent_edges", sa.Column("parent_type", sa.String(255)))


def downgrade() -> None:
    op.drop_column("competition_parent_edges", "parent_type")
    op.drop_column("competition_parent_edges", "parent_name")
    op.drop_column("enrichment_scope", "expires_at")
