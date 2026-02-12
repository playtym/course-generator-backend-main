"""Data models for PDF extraction output."""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ExtractedPage(BaseModel):
    page_number: int
    text: str
    char_count: int


class ExtractedImage(BaseModel):
    """Verified table/figure crop extracted from a PDF page."""
    id: str
    doc_id: str
    page_number: int
    bbox: Optional[List[float]] = None
    width: int
    height: int
    image_format: str
    content_hash: str
    data: bytes
    caption: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ExtractedTable(BaseModel):
    id: str
    doc_id: str
    page_number: int
    bbox: Optional[List[float]] = None
    rows: int
    columns: int
    data: List[List[Optional[str]]]
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ExtractedDocument(BaseModel):
    doc_id: str
    filename: str
    path: str
    page_count: int
    pages: List[ExtractedPage]
    images: List[ExtractedImage]
    tables: List[ExtractedTable]


class ExtractionBundle(BaseModel):
    documents: List[ExtractedDocument]
    total_pages: int
    total_images: int
    total_tables: int
