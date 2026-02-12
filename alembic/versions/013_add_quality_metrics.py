"""add_quality_metrics

Revision ID: 013_add_quality_metrics
Revises: 012_add_ingestion_sections
Create Date: 2026-02-03

Add content_quality_logs table for tracking content generation quality metrics.
Supports production monitoring, A/B testing, and quality trend analysis.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, ARRAY


# revision identifiers, used by Alembic.
revision: str = '013_add_quality_metrics'
down_revision: Union[str, Sequence[str], None] = '012_add_ingestion_sections'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add content_quality_logs table for quality tracking."""
    
    op.create_table(
        'content_quality_logs',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('course_id', sa.String(255), sa.ForeignKey('course_sessions.course_id', ondelete='CASCADE'), nullable=False),
        sa.Column('block_number', sa.Integer(), nullable=False),
        sa.Column('sub_block_number', sa.Integer(), nullable=False),
        sa.Column('sub_block_title', sa.String(500), nullable=False),
        
        # Generation metrics
        sa.Column('generation_time_ms', sa.Integer(), nullable=True),
        sa.Column('content_length', sa.Integer(), nullable=True),
        sa.Column('total_tokens', sa.Integer(), nullable=True),
        sa.Column('visual_count', sa.Integer(), default=0),
        sa.Column('search_count', sa.Integer(), default=0),
        sa.Column('regenerated', sa.Boolean(), default=False),
        
        # Lightweight validation metrics
        sa.Column('has_examples', sa.Boolean(), nullable=True),
        sa.Column('code_block_count', sa.Integer(), nullable=True),
        sa.Column('heading_count', sa.Integer(), nullable=True),
        
        # LLM Judge scores (nullable - only populated on sampling)
        sa.Column('pedagogical_clarity', sa.Float(), nullable=True),
        sa.Column('example_quality', sa.Float(), nullable=True),
        sa.Column('flow_coherence', sa.Float(), nullable=True),
        sa.Column('visual_integration', sa.Float(), nullable=True),
        sa.Column('code_explanability', sa.Float(), nullable=True),
        sa.Column('overall_score', sa.Float(), nullable=True),
        
        # Weaknesses array for analysis
        sa.Column('weaknesses', ARRAY(sa.String), nullable=True),
        
        # Model and prompt tracking for A/B testing
        sa.Column('model_used', sa.String(100), nullable=True),
        sa.Column('prompt_version', sa.String(50), nullable=True),
        
        # Timestamps
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    
    # Indexes for efficient querying
    op.create_index('idx_quality_course_id', 'content_quality_logs', ['course_id'])
    op.create_index('idx_quality_created_at', 'content_quality_logs', ['created_at'])
    op.create_index('idx_quality_overall_score', 'content_quality_logs', ['overall_score'], 
                    postgresql_where=sa.text('overall_score IS NOT NULL'))
    op.create_index('idx_quality_regenerated', 'content_quality_logs', ['regenerated'],
                    postgresql_where=sa.text('regenerated = true'))


def downgrade() -> None:
    """Remove content_quality_logs table."""
    op.drop_index('idx_quality_regenerated', table_name='content_quality_logs')
    op.drop_index('idx_quality_overall_score', table_name='content_quality_logs')
    op.drop_index('idx_quality_created_at', table_name='content_quality_logs')
    op.drop_index('idx_quality_course_id', table_name='content_quality_logs')
    op.drop_table('content_quality_logs')
