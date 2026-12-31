"""Persist revisable operational roles separately from played-role evidence."""

from alembic import op
from nexus_data_core.models.roles import game_role_assignments

revision = "71abc3829d40"
down_revision = "57a38c294e71"
branch_labels = None
depends_on = None


def upgrade() -> None:
    game_role_assignments.create(op.get_bind())


def downgrade() -> None:
    game_role_assignments.drop(op.get_bind())
