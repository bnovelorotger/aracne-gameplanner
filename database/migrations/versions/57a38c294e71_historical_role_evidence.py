"""Add scoped historical role evidence and player profile observations."""

from alembic import op
from nexus_data_core.models.roles import game_role_evidence, profile_reads, profile_values

revision = "57a38c294e71"
down_revision = "eca04445d189"
branch_labels = None
depends_on = None

TABLES = (profile_reads, profile_values, game_role_evidence)


def upgrade() -> None:
    for relation in TABLES:
        relation.create(op.get_bind())


def downgrade() -> None:
    for relation in reversed(TABLES):
        relation.drop(op.get_bind())
