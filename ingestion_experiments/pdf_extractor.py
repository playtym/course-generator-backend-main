"""PDF extraction utilities for text and verified visual artifacts.

Text comes from PyMuPDF. Visual artifacts (tables/figures) are detected and
verified by the YOLOv8 + LLM pipeline in artifact_extractor.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import List, Optional

import fitz  # PyMuPDF

from ingestion_experiments.extraction_models import (
    ExtractedDocument,
    ExtractedImage,
    ExtractedPage,
    ExtractedTable,
    ExtractionBundle,
)


def extract_pdf(
    path: str,
    doc_id: Optional[str] = None,
    page_limit: Optional[int] = None,
    extract_text: bool = True,
    extract_images: bool = True,
    extract_tables: bool = True
) -> ExtractedDocument:
    """Extract text plus verified table/figure artifacts from a single PDF.

Notes:
- Visual artifacts are returned as ExtractedImage entries (PNG crops + captions).
- The legacy table list is left empty because tables are represented as images.
"""
    doc_path = Path(path)
    if not doc_path.exists():
        raise FileNotFoundError(f"PDF not found: {path}")

    resolved_id = doc_id or str(uuid.uuid4())
    pages: List[ExtractedPage] = []
    images: List[ExtractedImage] = []
    tables: List[ExtractedTable] = []

    with fitz.open(path) as pdf:
        page_count = pdf.page_count
        if page_limit:
            page_count = min(page_count, page_limit)

        if extract_text:
            for page_index in range(page_count):
                page = pdf[page_index]
                page_number = page_index + 1

                text = page.get_text("text") or ""
                pages.append(
                    ExtractedPage(
                        page_number=page_number,
                        text=text,
                        char_count=len(text)
                    )
                )

    if extract_images or extract_tables:
        from ingestion_experiments.artifact_extractor import extract_artifacts

        images = extract_artifacts(
            path,
            doc_id=resolved_id,
            page_limit=page_limit,
            extract_images=extract_images,
            extract_tables=extract_tables
        )

    return ExtractedDocument(
        doc_id=resolved_id,
        filename=doc_path.name,
        path=str(doc_path),
        page_count=page_count,
        pages=pages,
        images=images,
        tables=tables
    )


def extract_pdfs(
    paths: List[str],
    page_limit: Optional[int] = None,
    extract_text: bool = True,
    extract_images: bool = True,
    extract_tables: bool = True
) -> ExtractionBundle:
    """Extract from multiple PDFs and return a combined bundle."""
    documents: List[ExtractedDocument] = []
    total_pages = 0
    total_images = 0
    total_tables = 0

    for path in paths:
        doc = extract_pdf(
            path,
            page_limit=page_limit,
            extract_text=extract_text,
            extract_images=extract_images,
            extract_tables=extract_tables
        )
        documents.append(doc)
        total_pages += doc.page_count
        total_images += len(doc.images)
        total_tables += len(doc.tables)

    return ExtractionBundle(
        documents=documents,
        total_pages=total_pages,
        total_images=total_images,
        total_tables=total_tables
    )
