"""add_ingestion_sections

Revision ID: 012_add_ingestion_sections
Revises: 011_add_ingestion_tables
Create Date: 2025-12-19

Add ingestion_sections table for full-text section storage.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "012_add_ingestion_sections"
down_revision: Union[str, Sequence[str], None] = "011_add_ingestion_tables"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ingestion_sections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "ingestion_session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ingestion_sessions.id", ondelete="CASCADE"),
            nullable=False
        ),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ingestion_documents.id", ondelete="CASCADE"),
            nullable=False
        ),
        sa.Column("section_order", sa.Integer(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("page_start", sa.Integer(), nullable=False),
        sa.Column("page_end", sa.Integer(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("key_points", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("full_text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("idx_ingestion_section_session", "ingestion_sections", ["ingestion_session_id"], unique=False)
    op.create_index("idx_ingestion_section_doc", "ingestion_sections", ["document_id"], unique=False)
    op.create_index(
        "idx_ingestion_section_order",
        "ingestion_sections",
        ["ingestion_session_id", "section_order"],
        unique=False
    )
    op.create_index(op.f("ix_ingestion_sections_ingestion_session_id"), "ingestion_sections", ["ingestion_session_id"], unique=False)
    op.create_index(op.f("ix_ingestion_sections_document_id"), "ingestion_sections", ["document_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_ingestion_sections_document_id"), table_name="ingestion_sections")
    op.drop_index(op.f("ix_ingestion_sections_ingestion_session_id"), table_name="ingestion_sections")
    op.drop_index("idx_ingestion_section_order", table_name="ingestion_sections")
    op.drop_index("idx_ingestion_section_doc", table_name="ingestion_sections")
    op.drop_index("idx_ingestion_section_session", table_name="ingestion_sections")
    op.drop_table("ingestion_sections")
