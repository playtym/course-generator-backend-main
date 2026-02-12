"""add_status_to_sub_blocks

Revision ID: 007_add_status
Revises: 006_add_content_attachments
Create Date: 2025-12-02

Add status column to sub_block_content table for progressive content loading.
This allows tracking which sub-blocks are ready for display while others are still generating.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '007_add_status'
down_revision: Union[str, Sequence[str], None] = '006_add_content_attachments'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add status column to sub_block_content table."""
    # Add status column with default value 'pending'
    op.add_column('sub_block_content', sa.Column('status', sa.String(50), nullable=False, server_default='pending'))


def downgrade() -> None:
    """Remove status column from sub_block_content table."""
    op.drop_column('sub_block_content', 'status')
