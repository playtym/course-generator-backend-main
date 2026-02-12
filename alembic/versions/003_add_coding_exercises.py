"""add_coding_exercises

Revision ID: 003_coding_exercises
Revises: 002_add_preview
Create Date: 2025-11-05

Add coding_exercises table for technical courses and is_technical field to course_sessions.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '003_coding_exercises'
down_revision: Union[str, Sequence[str], None] = '002_add_preview'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add coding_exercises table and is_technical field."""

    # Add is_technical column to course_sessions
    op.add_column('course_sessions', sa.Column('is_technical', sa.Boolean(), nullable=False, server_default='false'))

    # Create coding_exercises table
    op.create_table(
        'coding_exercises',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('learning_block_id', sa.Integer(), nullable=False),
        sa.Column('problem_description', sa.Text(), nullable=False),
        sa.Column('starter_code', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
        sa.ForeignKeyConstraint(['learning_block_id'], ['learning_blocks.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )

    # Create index for efficient lookups
    op.create_index('idx_exercise_block', 'coding_exercises', ['learning_block_id'], unique=False)


def downgrade() -> None:
    """Remove coding_exercises table and is_technical field."""

    # Drop index
    op.drop_index('idx_exercise_block', table_name='coding_exercises')

    # Drop table
    op.drop_table('coding_exercises')

    # Remove is_technical column
    op.drop_column('course_sessions', 'is_technical')
