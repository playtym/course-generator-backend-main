"""fix_sub_block_status

Revision ID: 009_fix_sub_block_status
Revises: 008_email_auth
Create Date: 2025-12-04

Fix sub-blocks that have content but are marked as 'pending'.
This fixes the issue introduced by migration 007 where existing sub-blocks
with content were set to 'pending' instead of 'completed'.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '009_fix_sub_block_status'
down_revision: Union[str, Sequence[str], None] = '008_email_auth'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Update sub-blocks with content to 'completed' status."""
    # Update any sub-blocks that have content but are marked as 'pending' to 'completed'
    op.execute("""
        UPDATE sub_block_content
        SET status = 'completed'
        WHERE status = 'pending'
          AND content IS NOT NULL
          AND LENGTH(content) > 0
    """)


def downgrade() -> None:
    """Revert completed sub-blocks back to pending (not recommended)."""
    # This is a data migration - downgrade would lose information about which
    # sub-blocks were actually completed vs pending, so we'll leave them as-is
    pass
