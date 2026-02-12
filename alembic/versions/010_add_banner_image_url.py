"""add_banner_image_url

Revision ID: 010_add_banner_image_url
Revises: 009_fix_sub_block_status
Create Date: 2025-12-19

Add banner_image_url column to course_sessions table.
Stores Cloudinary URL for course banner images generated during content creation.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '010_add_banner_image_url'
down_revision: Union[str, Sequence[str], None] = '009_fix_sub_block_status'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add banner_image_url column to course_sessions table."""
    # Add banner_image_url column (nullable for backward compatibility with existing courses)
    op.add_column('course_sessions', sa.Column('banner_image_url', sa.String(500), nullable=True))


def downgrade() -> None:
    """Remove banner_image_url column from course_sessions table."""
    op.drop_column('course_sessions', 'banner_image_url')
