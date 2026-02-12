# db_models.py

"""
SQLAlchemy ORM models for PostgreSQL persistence.
Defines schema for users, course sessions, learning blocks, sub-block content, and quizzes.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import relationship

from .database import Base


class User(Base):
    """
    Stores user authentication data.
    Designed to support multiple auth providers (Google, email magic link).
    """
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)

    # Auth provider fields
    google_id = Column(String(255), unique=True, nullable=True, index=True)  # Nullable for email-only users
    email = Column(String(255), unique=True, nullable=False, index=True)

    # New fields for email auth
    email_verified = Column(Boolean, default=False, nullable=False)

    # Role-based access control
    role = Column(String(20), default="consumer", nullable=False)  # 'creator' | 'consumer'

    # Support multiple auth providers for same account
    auth_providers = Column(ARRAY(String), default=list, nullable=False)  # ['google', 'email']

    # User profile
    name = Column(String(255), nullable=False)
    picture = Column(String(500), nullable=True)

    # Timestamps
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    last_login = Column(DateTime, nullable=False, default=datetime.utcnow)

    # Relationships
    course_sessions = relationship(
        "CourseSession",
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="selectin"
    )

    # Indexes
    __table_args__ = (
        Index('idx_user_google_id', 'google_id'),
        Index('idx_user_email', 'email'),
        Index('idx_user_role', 'role'),
    )


class CourseSession(Base):
    """
    Stores the final LangGraph CourseState when workflow completes.
    Includes denormalized fields for fast querying.
    """
    __tablename__ = "course_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    course_id = Column(String(255), unique=True, nullable=False, index=True)

    # User ownership (CRITICAL for security)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    # Complete final CourseState as JSONB
    final_state = Column(JSONB, nullable=False)

    # Denormalized fields for fast queries
    topic = Column(String(500), nullable=False, index=True)
    course_title = Column(String(500), nullable=True)
    current_stage = Column(String(100), nullable=False, index=True)

    # Privacy control - CRITICAL: Default to private
    is_public = Column(Boolean, nullable=False, default=False, index=True)

    # Course type - whether this is a technical/coding course
    is_technical = Column(Boolean, nullable=False, default=False)

    # Scoping data (new scoping_agent.py workflow)
    scoping_data = Column(JSONB, nullable=True)  # Full scoping context with negotiation history
    time_constraint_minutes = Column(Integer, nullable=True)  # Extracted for typed access

    # Banner image (generated during content creation)
    banner_image_url = Column(String(500), nullable=True)  # Cloudinary URL for course banner

    # Timestamps
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    content_generation_completed_at = Column(DateTime, nullable=True)

    # Relationships
    user = relationship("User", back_populates="course_sessions")
    learning_blocks = relationship(
        "LearningBlock",
        back_populates="course",
        cascade="all, delete-orphan",
        lazy="selectin"
    )

    # Indexes
    __table_args__ = (
        Index('idx_cs_user_created', 'user_id', 'created_at'),  # Dashboard queries
        Index('idx_cs_user_course', 'user_id', 'course_id'),     # Ownership checks
        Index('idx_cs_topic_stage', 'topic', 'current_stage'),
        Index('idx_cs_created', 'created_at'),
        Index('idx_cs_final_state_gin', 'final_state', postgresql_using='gin'),
    )


class LearningBlock(Base):
    """
    Stores individual learning blocks (modules) for a course.
    """
    __tablename__ = "learning_blocks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    course_id = Column(String(255), nullable=False)
    block_number = Column(Integer, nullable=False)

    # Block metadata
    title = Column(String(500), nullable=False)
    preview = Column(Text, nullable=True)  # Brief overview of main concepts covered
    status = Column(String(50), nullable=False, default="pending")  # pending, generating, completed, error
    error_message = Column(Text, nullable=True)

    # Timestamps
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Foreign key to course_sessions table
    course_session_id = Column(Integer, ForeignKey("course_sessions.id", ondelete="CASCADE"), nullable=False)

    # Relationships
    course = relationship("CourseSession", back_populates="learning_blocks")
    sub_blocks = relationship(
        "SubBlockContent",
        back_populates="learning_block",
        cascade="all, delete-orphan",
        lazy="selectin"
    )
    quizzes = relationship(
        "QuizQuestion",
        back_populates="learning_block",
        cascade="all, delete-orphan",
        lazy="selectin"
    )
    exercises = relationship(
        "CodingExercise",
        back_populates="learning_block",
        cascade="all, delete-orphan",
        lazy="selectin"
    )

    # Composite index for course_id + block_number lookups
    __table_args__ = (
        Index('idx_lb_composite', 'course_id', 'block_number'),
        Index('idx_lb_status', 'status'),
    )


class SubBlockContent(Base):
    """
    Stores content for individual sub-blocks within a learning block.
    """
    __tablename__ = "sub_block_content"

    id = Column(Integer, primary_key=True, autoincrement=True)
    learning_block_id = Column(Integer, ForeignKey("learning_blocks.id", ondelete="CASCADE"), nullable=False)

    sub_block_number = Column(Integer, nullable=False)
    title = Column(String(500), nullable=False)
    content = Column(Text, nullable=False)

    # Status tracking for progressive loading (pending, generating, completed, error)
    status = Column(String(50), nullable=False, default="pending")

    # Timestamps
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    learning_block = relationship("LearningBlock", back_populates="sub_blocks")

    # Composite index and content length constraint
    __table_args__ = (
        Index('idx_sbc_composite', 'learning_block_id', 'sub_block_number'),
        CheckConstraint('LENGTH(content) <= 50000', name='check_content_length'),
    )


class QuizQuestion(Base):
    """
    Stores quiz questions for learning blocks.
    """
    __tablename__ = "quiz_questions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    learning_block_id = Column(Integer, ForeignKey("learning_blocks.id", ondelete="CASCADE"), nullable=False)

    question_number = Column(Integer, nullable=False)
    question_text = Column(Text, nullable=False)

    # Store options as JSONB array
    options = Column(JSONB, nullable=False)
    correct_answer = Column(String(10), nullable=False)
    explanation = Column(Text, nullable=False)

    # Timestamps
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    learning_block = relationship("LearningBlock", back_populates="quizzes")


class CodingExercise(Base):
    """
    Stores coding exercises for learning blocks in technical courses.
    Generated on-demand when user requests an exercise.
    """
    __tablename__ = "coding_exercises"

    id = Column(Integer, primary_key=True, autoincrement=True)
    learning_block_id = Column(Integer, ForeignKey("learning_blocks.id", ondelete="CASCADE"), nullable=False)

    problem_description = Column(Text, nullable=False)
    starter_code = Column(Text, nullable=True)
    language = Column(String(50), nullable=False)

    # Timestamps
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    learning_block = relationship("LearningBlock", back_populates="exercises")

    # Index for efficient lookups
    __table_args__ = (
        Index('idx_exercise_block', 'learning_block_id'),
    )


class CourseView(Base):
    """
    Audit trail for course access.
    Logs every time a non-owner views a course.
    """
    __tablename__ = "course_views"

    id = Column(Integer, primary_key=True, autoincrement=True)

    # What was viewed
    course_id = Column(String(255), ForeignKey("course_sessions.course_id", ondelete="CASCADE"), nullable=False, index=True)

    # Who viewed it
    viewer_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    # When and from where
    viewed_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    ip_address = Column(String(45), nullable=True)  # IPv4 or IPv6

    # Relationships
    viewer = relationship("User", foreign_keys=[viewer_user_id])

    # Indexes
    __table_args__ = (
        Index('idx_cv_course_viewer', 'course_id', 'viewer_user_id'),
        Index('idx_cv_viewer_viewed', 'viewer_user_id', 'viewed_at'),
    )


class SubBlockAttachment(Base):
    """
    Stores metadata for uploaded attachments (images/videos/audio) in sub-blocks.
    Actual files are stored in filesystem or cloud storage.
    """
    __tablename__ = "sub_block_attachments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Location
    course_id = Column(String(255), ForeignKey("course_sessions.course_id", ondelete="CASCADE"), nullable=False, index=True)
    block_number = Column(Integer, nullable=False)
    sub_block_index = Column(Integer, nullable=False)  # 0-based

    # File metadata
    filename = Column(String(500), nullable=False)  # UUID-based filename
    original_filename = Column(String(500), nullable=False)  # User's original filename
    file_type = Column(String(20), nullable=False)  # 'image', 'video', 'audio'
    storage_path = Column(Text, nullable=False)  # Relative path in uploads/
    storage_url = Column(Text, nullable=False)  # Full URL for embedding
    mime_type = Column(String(100), nullable=True)
    size_bytes = Column(BigInteger, nullable=False)

    # Ownership
    uploaded_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    uploaded_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)

    # Optional metadata for images
    width = Column(Integer, nullable=True)
    height = Column(Integer, nullable=True)

    # Relationships
    uploader = relationship("User", foreign_keys=[uploaded_by])

    # Indexes and constraints
    __table_args__ = (
        CheckConstraint("file_type IN ('image', 'video', 'audio')", name='check_file_type'),
        Index('idx_attachments_course_block', 'course_id', 'block_number', 'sub_block_index'),
        Index('idx_attachments_course', 'course_id'),
    )


class IngestionSession(Base):
    """
    Tracks a user's ingestion session (PDF uploading -> extraction -> summarization).
    """
    __tablename__ = "ingestion_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    course_id = Column(String(255), ForeignKey("course_sessions.course_id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    status = Column(String(20), nullable=False, default="pending")
    error_message = Column(Text, nullable=True)

    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = relationship("User", foreign_keys=[user_id])
    documents = relationship(
        "IngestionDocument",
        back_populates="session",
        cascade="all, delete-orphan",
        lazy="selectin"
    )
    artifacts = relationship(
        "IngestionArtifact",
        back_populates="session",
        cascade="all, delete-orphan",
        lazy="selectin"
    )
    sections = relationship(
        "IngestionSection",
        back_populates="session",
        cascade="all, delete-orphan",
        lazy="selectin"
    )
    summary = relationship(
        "IngestionSummary",
        back_populates="session",
        cascade="all, delete-orphan",
        uselist=False,
        lazy="selectin"
    )

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'processing', 'completed', 'error')", name="check_ingestion_status"),
        Index("idx_ingestion_course_user", "course_id", "user_id"),
        Index("idx_ingestion_status", "status"),
    )


class IngestionDocument(Base):
    """
    Stores uploaded PDF metadata for ingestion.
    """
    __tablename__ = "ingestion_documents"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    ingestion_session_id = Column(UUID(as_uuid=True), ForeignKey("ingestion_sessions.id", ondelete="CASCADE"), nullable=False, index=True)

    filename = Column(String(500), nullable=False)
    original_filename = Column(String(500), nullable=False)
    storage_path = Column(Text, nullable=False)
    storage_url = Column(Text, nullable=False)
    mime_type = Column(String(100), nullable=True)
    size_bytes = Column(BigInteger, nullable=False)
    page_count = Column(Integer, nullable=True)
    text_extracted = Column(Boolean, nullable=False, default=False)
    toc_detected = Column(Boolean, nullable=False, default=False)

    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    session = relationship("IngestionSession", back_populates="documents")
    artifacts = relationship(
        "IngestionArtifact",
        back_populates="document",
        cascade="all, delete-orphan",
        lazy="selectin"
    )
    sections = relationship(
        "IngestionSection",
        back_populates="document",
        cascade="all, delete-orphan",
        lazy="selectin"
    )

    __table_args__ = (
        Index("idx_ingestion_doc_session", "ingestion_session_id"),
    )


class IngestionArtifact(Base):
    """
    Stores extracted artifacts (images/tables) from ingested PDFs.
    """
    __tablename__ = "ingestion_artifacts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    ingestion_session_id = Column(UUID(as_uuid=True), ForeignKey("ingestion_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id = Column(UUID(as_uuid=True), ForeignKey("ingestion_documents.id", ondelete="CASCADE"), nullable=False, index=True)

    artifact_type = Column(String(20), nullable=False)
    page_number = Column(Integer, nullable=False)
    bbox = Column(JSONB, nullable=True)
    caption = Column(Text, nullable=True)
    artifact_metadata = Column("metadata", JSONB, nullable=True)

    storage_path = Column(Text, nullable=False)
    storage_url = Column(Text, nullable=False)
    mime_type = Column(String(100), nullable=True)
    size_bytes = Column(BigInteger, nullable=False)
    width = Column(Integer, nullable=True)
    height = Column(Integer, nullable=True)

    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    session = relationship("IngestionSession", back_populates="artifacts")
    document = relationship("IngestionDocument", back_populates="artifacts")

    __table_args__ = (
        CheckConstraint("artifact_type IN ('image', 'table')", name="check_ingestion_artifact_type"),
        Index("idx_ingestion_artifact_session", "ingestion_session_id"),
        Index("idx_ingestion_artifact_doc", "document_id"),
    )


class IngestionSection(Base):
    """
    Stores full-text sections aligned with TOC entries for ingestion.
    """
    __tablename__ = "ingestion_sections"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    ingestion_session_id = Column(UUID(as_uuid=True), ForeignKey("ingestion_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id = Column(UUID(as_uuid=True), ForeignKey("ingestion_documents.id", ondelete="CASCADE"), nullable=False, index=True)

    section_order = Column(Integer, nullable=True)
    title = Column(Text, nullable=False)
    level = Column(Integer, nullable=False, default=1)
    page_start = Column(Integer, nullable=False)
    page_end = Column(Integer, nullable=False)
    summary = Column(Text, nullable=True)
    key_points = Column(JSONB, nullable=True)
    full_text = Column(Text, nullable=False)

    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    session = relationship("IngestionSession", back_populates="sections")
    document = relationship("IngestionDocument", back_populates="sections")

    __table_args__ = (
        Index("idx_ingestion_section_session", "ingestion_session_id"),
        Index("idx_ingestion_section_doc", "document_id"),
        Index("idx_ingestion_section_order", "ingestion_session_id", "section_order"),
    )


class IngestionSummary(Base):
    """
    Stores the final ingestion summary (TOC + section summaries + overall summary).
    """
    __tablename__ = "ingestion_summaries"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    ingestion_session_id = Column(UUID(as_uuid=True), ForeignKey("ingestion_sessions.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    summary = Column(JSONB, nullable=False)

    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    session = relationship("IngestionSession", back_populates="summary")


class EmailVerificationToken(Base):
    """
    Stores magic links for email authentication.
    Tokens expire after 15 minutes and can only be used once.
    """
    __tablename__ = "email_verification_tokens"

    id = Column(Integer, primary_key=True, autoincrement=True)
    email = Column(String(255), nullable=False, index=True)
    token = Column(String(255), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False, index=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    used_at = Column(DateTime, nullable=True)  # NULL if not used yet
    ip_address = Column(String(45), nullable=True)

    __table_args__ = (
        Index('idx_email_token_expiry', 'email', 'expires_at'),
    )


class MagicLinkRateLimit(Base):
    """
    Tracks rate limiting for magic link requests.
    Max 3 requests per email per hour.
    """
    __tablename__ = "magic_link_rate_limit"

    id = Column(Integer, primary_key=True, autoincrement=True)
    email = Column(String(255), nullable=False, index=True)
    request_count = Column(Integer, default=0, nullable=False)
    window_start = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)

    __table_args__ = (
        Index('idx_email_window', 'email', 'window_start'),
    )


class ContentQualityLog(Base):
    """
    Stores quality metrics for generated content.
    Used for production monitoring, A/B testing, and quality trend analysis.
    """
    __tablename__ = "content_quality_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    course_id = Column(String(255), ForeignKey("course_sessions.course_id", ondelete="CASCADE"), nullable=False, index=True)
    block_number = Column(Integer, nullable=False)
    sub_block_number = Column(Integer, nullable=False)
    sub_block_title = Column(String(500), nullable=False)

    # Generation metrics
    generation_time_ms = Column(Integer, nullable=True)
    content_length = Column(Integer, nullable=True)
    total_tokens = Column(Integer, nullable=True)
    visual_count = Column(Integer, default=0)
    search_count = Column(Integer, default=0)
    regenerated = Column(Boolean, default=False)

    # Lightweight validation metrics
    has_examples = Column(Boolean, nullable=True)
    code_block_count = Column(Integer, nullable=True)
    heading_count = Column(Integer, nullable=True)

    # LLM Judge scores (nullable - only populated on sampling)
    pedagogical_clarity = Column(Integer, nullable=True)
    example_quality = Column(Integer, nullable=True)
    flow_coherence = Column(Integer, nullable=True)
    visual_integration = Column(Integer, nullable=True)
    code_explanability = Column(Integer, nullable=True)
    overall_score = Column(Integer, nullable=True)

    # Weaknesses array for analysis
    weaknesses = Column(ARRAY(String), nullable=True)

    # Model and prompt tracking for A/B testing
    model_used = Column(String(100), nullable=True)
    prompt_version = Column(String(50), nullable=True)

    # Timestamps
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        Index('idx_quality_course_id', 'course_id'),
        Index('idx_quality_created_at', 'created_at'),
    )
