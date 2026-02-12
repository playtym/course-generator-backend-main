"""add content attachments

Revision ID: 006_add_content_attachments
Revises: 005_add_scoping_data
Create Date: 2025-11-23

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '006_add_content_attachments'
down_revision = '005_add_scoping_data'
branch_labels = None
depends_on = None


def upgrade():
    # Create sub_block_attachments table
    op.create_table(
        'sub_block_attachments',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text('gen_random_uuid()')),
        sa.Column('course_id', sa.String(255), nullable=False),
        sa.Column('block_number', sa.Integer, nullable=False),
        sa.Column('sub_block_index', sa.Integer, nullable=False, comment='0-based index'),
        sa.Column('filename', sa.String(500), nullable=False, comment='UUID-based filename'),
        sa.Column('original_filename', sa.String(500), nullable=False, comment='User\'s original filename'),
        sa.Column('file_type', sa.String(20), nullable=False),
        sa.Column('storage_path', sa.Text, nullable=False, comment='Relative path in uploads/'),
        sa.Column('storage_url', sa.Text, nullable=False, comment='Full URL for embedding'),
        sa.Column('mime_type', sa.String(100), nullable=True),
        sa.Column('size_bytes', sa.BigInteger, nullable=False),
        sa.Column('uploaded_by', sa.Integer, nullable=True),
        sa.Column('uploaded_at', sa.TIMESTAMP, nullable=False, server_default=sa.text('CURRENT_TIMESTAMP')),

        # Optional metadata for images
        sa.Column('width', sa.Integer, nullable=True),
        sa.Column('height', sa.Integer, nullable=True),

        # Foreign keys
        sa.ForeignKeyConstraint(['course_id'], ['course_sessions.course_id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['uploaded_by'], ['users.id'], ondelete='SET NULL'),

        # Check constraint for file_type
        sa.CheckConstraint("file_type IN ('image', 'video', 'audio')", name='check_file_type')
    )

    # Create indexes for efficient queries
    op.create_index(
        'idx_attachments_course_block',
        'sub_block_attachments',
        ['course_id', 'block_number', 'sub_block_index']
    )

    op.create_index(
        'idx_attachments_course',
        'sub_block_attachments',
        ['course_id']
    )


def downgrade():
    # Drop indexes first
    op.drop_index('idx_attachments_course', table_name='sub_block_attachments')
    op.drop_index('idx_attachments_course_block', table_name='sub_block_attachments')

    # Drop table
    op.drop_table('sub_block_attachments')
