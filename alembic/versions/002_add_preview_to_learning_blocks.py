"""add_preview_to_learning_blocks

Revision ID: 002_add_preview
Revises: 001_baseline
Create Date: 2025-11-05

Add preview column to learning_blocks table.
This migration only adds the preview column and nothing else.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '002_add_preview'
down_revision: Union[str, Sequence[str], None] = '001_baseline'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add preview column to learning_blocks table."""
    op.add_column('learning_blocks', sa.Column('preview', sa.Text(), nullable=True))


def downgrade() -> None:
    """Remove preview column from learning_blocks table."""
    op.drop_column('learning_blocks', 'preview')
