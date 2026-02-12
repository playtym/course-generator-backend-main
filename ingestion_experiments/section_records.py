"""Helpers to build full-text section records from extracted PDFs and TOC data."""

from __future__ import annotations

import os
import re
from typing import Dict, List, Optional

from ingestion_experiments.extraction_models import ExtractedDocument
from ingestion_experiments.models import IngestionSectionSummary, IngestionTocEntry


def _skip_toc_regex() -> str:
    """Fetch the regex used to skip TOC entries."""
    return os.getenv(
        "INGESTION_SKIP_TOC_REGEX",
        r"\b(references|bibliography|acknowledg(?:e)?ments?|appendix|appendices)\b"
    )


def _toc_should_skip(title: str) -> bool:
    """Return True if a TOC title should be excluded."""
    pattern = _skip_toc_regex()
    if not pattern:
        return False
    try:
        return re.search(pattern, title, flags=re.IGNORECASE) is not None
    except re.error:
        return False


def _pages_in_range(pages_text: List[str], start: int, end: int) -> str:
    """Concatenate extracted page text for a given page range."""
    chunks: List[str] = []
    for page_number in range(start, end + 1):
        if 1 <= page_number <= len(pages_text):
            text = pages_text[page_number - 1]
            chunks.append(f"[Page {page_number}]\n{text}")
    return "\n\n".join(chunks)


def _doc_id_from_sources(section: Optional[IngestionSectionSummary]) -> Optional[str]:
    """Fallback doc_id extraction from section sources."""
    if not section:
        return None
    for source in section.sources:
        match = re.match(r"([^#]+)#p\\d+-\\d+", source)
        if match:
            return match.group(1)
    return None


def build_section_records(
    extracted_docs: List[ExtractedDocument],
    toc_entries: List[IngestionTocEntry],
    sections: List[IngestionSectionSummary],
    ingestion_session_id: str
) -> List[Dict]:
    """Build section records with full text for database storage."""
    docs_by_id = {doc.doc_id: doc for doc in extracted_docs}
    sections_by_id = {section.id: section for section in sections}
    records: List[Dict] = []

    section_order = 1
    for entry in toc_entries:
        if _toc_should_skip(entry.title):
            continue
        if not entry.page_range or len(entry.page_range) != 2:
            continue

        start, end = entry.page_range
        section_summary = sections_by_id.get(entry.id)
        doc_id = entry.doc_id or _doc_id_from_sources(section_summary)
        if not doc_id and entry.id and "_" in entry.id:
            doc_id = entry.id.split("_", 1)[0]
        if not doc_id:
            continue

        doc = docs_by_id.get(doc_id)
        if not doc:
            continue

        pages_text = [page.text for page in doc.pages]
        full_text = _pages_in_range(pages_text, start, end)

        records.append({
            "id": entry.id,
            "ingestion_session_id": ingestion_session_id,
            "document_id": doc_id,
            "section_order": section_order,
            "title": entry.title,
            "level": entry.level,
            "page_start": start,
            "page_end": end,
            "summary": section_summary.summary if section_summary else "",
            "key_points": section_summary.key_points if section_summary else [],
            "full_text": full_text
        })
        section_order += 1

    return records
