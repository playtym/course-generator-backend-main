"""baseline_with_privacy_controls

Revision ID: 001_baseline
Revises:
Create Date: 2025-10-24

This is a baseline migration marking the current database state
which includes all tables with privacy controls (is_public, course_views).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '001_baseline'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """
    Empty upgrade - database already has all tables from init_db.py
    This migration just marks the baseline state.
    """
    pass


def downgrade() -> None:
    """
    Empty downgrade - baseline migration
    """
    pass
