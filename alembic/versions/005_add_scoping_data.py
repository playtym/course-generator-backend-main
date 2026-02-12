"""add_scoping_data

Revision ID: 005_add_scoping_data
Revises: 004_add_language
Create Date: 2025-11-20

Add scoping_data JSONB and time_constraint_minutes INTEGER columns to course_sessions.
These columns support the new scoping_agent.py workflow with negotiation history.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


# revision identifiers, used by Alembic.
revision: str = '005_add_scoping_data'
down_revision: Union[str, Sequence[str], None] = '004_add_language'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add scoping_data and time_constraint_minutes columns to course_sessions table."""
    # Add scoping_data JSONB column (nullable for backward compatibility)
    op.add_column('course_sessions', sa.Column('scoping_data', JSONB, nullable=True))

    # Add time_constraint_minutes INTEGER column (nullable)
    op.add_column('course_sessions', sa.Column('time_constraint_minutes', sa.Integer(), nullable=True))

    # Add GIN index on scoping_data for efficient JSONB queries
    op.create_index(
        'idx_scoping_data_gin',
        'course_sessions',
        ['scoping_data'],
        postgresql_using='gin'
    )

    # Add index on time_constraint for filtering (partial index for non-NULL values)
    op.create_index(
        'idx_time_constraint',
        'course_sessions',
        ['time_constraint_minutes'],
        postgresql_where=sa.text('time_constraint_minutes IS NOT NULL')
    )


def downgrade() -> None:
    """Remove scoping_data and time_constraint_minutes columns from course_sessions table."""
    # Drop indexes first
    op.drop_index('idx_time_constraint', table_name='course_sessions')
    op.drop_index('idx_scoping_data_gin', table_name='course_sessions')

    # Drop columns
    op.drop_column('course_sessions', 'time_constraint_minutes')
    op.drop_column('course_sessions', 'scoping_data')
