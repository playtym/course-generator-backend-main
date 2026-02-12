"""Pydantic models for ingestion experiments."""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

IngestionStatus = Literal["pending", "processing", "completed", "error"]
ArtifactType = Literal["image", "table"]


class IngestionDocumentRecord(BaseModel):
    id: str
    ingestion_session_id: str
    original_filename: str
    filename: str
    storage_path: str
    storage_url: str
    mime_type: str
    size_bytes: int
    page_count: Optional[int] = None
    text_extracted: bool = False
    toc_detected: bool = False


class IngestionSessionRecord(BaseModel):
    id: str
    course_id: str
    user_id: int
    status: IngestionStatus
    error_message: Optional[str] = None


class IngestionSourceDoc(BaseModel):
    doc_id: str
    filename: str
    pages: Optional[int] = None


class IngestionTocEntry(BaseModel):
    id: str
    doc_id: Optional[str] = None
    title: str
    level: int = Field(ge=1)
    page_range: Optional[List[int]] = None


class IngestionSectionSummary(BaseModel):
    id: str
    doc_id: Optional[str] = None
    title: str
    summary: str
    key_points: List[str] = Field(default_factory=list)
    sources: List[str] = Field(default_factory=list)
    page_range: Optional[List[int]] = None


class IngestionSectionRecord(BaseModel):
    id: str
    ingestion_session_id: Optional[str] = None
    document_id: str
    title: str
    level: int = Field(ge=1)
    page_start: int = Field(ge=1)
    page_end: int = Field(ge=1)
    summary: str
    key_points: List[str] = Field(default_factory=list)
    full_text: str
    section_order: Optional[int] = None


class IngestionArtifact(BaseModel):
    """Stored artifact reference with metadata + optional caption for sub-block use."""
    id: str
    type: ArtifactType
    page: int
    bbox: Optional[List[float]] = None
    caption: Optional[str] = None
    storage_url: str
    metadata: Dict[str, Any] = Field(default_factory=dict)
    section_id: Optional[str] = None


class IngestionSummary(BaseModel):
    source_docs: List[IngestionSourceDoc]
    toc: List[IngestionTocEntry]
    sections: List[IngestionSectionSummary]
    overall_summary: str
    artifacts: List[IngestionArtifact] = Field(default_factory=list)


class IngestionSummaryRecord(BaseModel):
    ingestion_session_id: str
    summary: IngestionSummary


class IngestionDocumentCreate(BaseModel):
    original_filename: str
    filename: str
    storage_path: str
    storage_url: str
    mime_type: str
    size_bytes: int
    page_count: Optional[int] = None


class IngestionSessionResponse(BaseModel):
    success: bool
    session: IngestionSessionRecord


class IngestionDocumentResponse(BaseModel):
    success: bool
    document: IngestionDocumentRecord
