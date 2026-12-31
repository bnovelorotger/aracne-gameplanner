"""Canonical historical retention and campaign ledger.

Revision ID: eca04445d189
Revises: 3c42b49a98ce
"""

from alembic import op
from nexus_data_core.models.history import campaign, requests, retention, sources, watermarks

revision = "eca04445d189"
down_revision = "3c42b49a98ce"
branch_labels = None
depends_on = None

TABLES = (retention, campaign, sources, requests, watermarks)


def upgrade() -> None:
    for table in TABLES:
        table.create(op.get_bind())


def downgrade() -> None:
    for table in reversed(TABLES):
        table.drop(op.get_bind())
