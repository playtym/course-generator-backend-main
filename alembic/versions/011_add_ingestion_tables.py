"""add_ingestion_tables

Revision ID: 011_add_ingestion_tables
Revises: 010_add_banner_image_url
Create Date: 2025-12-19

Add ingestion tables for PDF ingestion sessions, documents, artifacts, and summaries.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '011_add_ingestion_tables'
down_revision: Union[str, Sequence[str], None] = '010_add_banner_image_url'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'ingestion_sessions',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('course_id', sa.String(length=255), sa.ForeignKey('course_sessions.course_id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='pending'),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'processing', 'completed', 'error')", name='check_ingestion_status')
    )
    op.create_index('idx_ingestion_course_user', 'ingestion_sessions', ['course_id', 'user_id'], unique=False)
    op.create_index('idx_ingestion_status', 'ingestion_sessions', ['status'], unique=False)
    op.create_index(op.f('ix_ingestion_sessions_course_id'), 'ingestion_sessions', ['course_id'], unique=False)
    op.create_index(op.f('ix_ingestion_sessions_user_id'), 'ingestion_sessions', ['user_id'], unique=False)

    op.create_table(
        'ingestion_documents',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('ingestion_session_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('ingestion_sessions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('filename', sa.String(length=500), nullable=False),
        sa.Column('original_filename', sa.String(length=500), nullable=False),
        sa.Column('storage_path', sa.Text(), nullable=False),
        sa.Column('storage_url', sa.Text(), nullable=False),
        sa.Column('mime_type', sa.String(length=100), nullable=True),
        sa.Column('size_bytes', sa.BigInteger(), nullable=False),
        sa.Column('page_count', sa.Integer(), nullable=True),
        sa.Column('text_extracted', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('toc_detected', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('idx_ingestion_doc_session', 'ingestion_documents', ['ingestion_session_id'], unique=False)
    op.create_index(op.f('ix_ingestion_documents_ingestion_session_id'), 'ingestion_documents', ['ingestion_session_id'], unique=False)

    op.create_table(
        'ingestion_artifacts',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('ingestion_session_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('ingestion_sessions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('document_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('ingestion_documents.id', ondelete='CASCADE'), nullable=False),
        sa.Column('artifact_type', sa.String(length=20), nullable=False),
        sa.Column('page_number', sa.Integer(), nullable=False),
        sa.Column('bbox', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('caption', sa.Text(), nullable=True),
        sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('storage_path', sa.Text(), nullable=False),
        sa.Column('storage_url', sa.Text(), nullable=False),
        sa.Column('mime_type', sa.String(length=100), nullable=True),
        sa.Column('size_bytes', sa.BigInteger(), nullable=False),
        sa.Column('width', sa.Integer(), nullable=True),
        sa.Column('height', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.CheckConstraint("artifact_type IN ('image', 'table')", name='check_ingestion_artifact_type')
    )
    op.create_index('idx_ingestion_artifact_session', 'ingestion_artifacts', ['ingestion_session_id'], unique=False)
    op.create_index('idx_ingestion_artifact_doc', 'ingestion_artifacts', ['document_id'], unique=False)
    op.create_index(op.f('ix_ingestion_artifacts_document_id'), 'ingestion_artifacts', ['document_id'], unique=False)
    op.create_index(op.f('ix_ingestion_artifacts_ingestion_session_id'), 'ingestion_artifacts', ['ingestion_session_id'], unique=False)

    op.create_table(
        'ingestion_summaries',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('ingestion_session_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('ingestion_sessions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('summary', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    )
    op.create_index(op.f('ix_ingestion_summaries_ingestion_session_id'), 'ingestion_summaries', ['ingestion_session_id'], unique=True)


def downgrade() -> None:
    op.drop_index(op.f('ix_ingestion_summaries_ingestion_session_id'), table_name='ingestion_summaries')
    op.drop_table('ingestion_summaries')

    op.drop_index(op.f('ix_ingestion_artifacts_ingestion_session_id'), table_name='ingestion_artifacts')
    op.drop_index(op.f('ix_ingestion_artifacts_document_id'), table_name='ingestion_artifacts')
    op.drop_index('idx_ingestion_artifact_doc', table_name='ingestion_artifacts')
    op.drop_index('idx_ingestion_artifact_session', table_name='ingestion_artifacts')
    op.drop_table('ingestion_artifacts')

    op.drop_index(op.f('ix_ingestion_documents_ingestion_session_id'), table_name='ingestion_documents')
    op.drop_index('idx_ingestion_doc_session', table_name='ingestion_documents')
    op.drop_table('ingestion_documents')

    op.drop_index(op.f('ix_ingestion_sessions_user_id'), table_name='ingestion_sessions')
    op.drop_index(op.f('ix_ingestion_sessions_course_id'), table_name='ingestion_sessions')
    op.drop_index('idx_ingestion_status', table_name='ingestion_sessions')
    op.drop_index('idx_ingestion_course_user', table_name='ingestion_sessions')
    op.drop_table('ingestion_sessions')
