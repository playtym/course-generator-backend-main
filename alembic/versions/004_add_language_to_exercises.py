"""add language to exercises

Revision ID: 004_add_language
Revises: 003_coding_exercises
Create Date: 2025-01-05

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '004_add_language'
down_revision = '003_coding_exercises'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add language column to coding_exercises table."""
    # Add language column with default value
    op.add_column('coding_exercises', sa.Column('language', sa.String(50), nullable=False, server_default='python'))

    # Remove server_default after backfilling
    op.alter_column('coding_exercises', 'language', server_default=None)


def downgrade() -> None:
    """Remove language column from coding_exercises table."""
    op.drop_column('coding_exercises', 'language')
