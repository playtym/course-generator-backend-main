"""TOC detection and summary generation for ingestion.

Strategy:
- Use PDF outlines (TOC) when present and summarize each TOC section.
- If no TOC, ask the LLM to create a TOC per chunk and summarize each section.
- Group very small TOC sections into shared LLM calls while preserving per-section output.
- Always return a consistent schema (toc + sections + overall summary).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from typing import Dict, Iterable, List, Optional, Tuple, Type

import fitz  # PyMuPDF
from pydantic import BaseModel, Field

from ingestion_experiments.extraction_models import ExtractedDocument, ExtractionBundle
from ingestion_experiments.models import (
    IngestionSectionSummary,
    IngestionSourceDoc,
    IngestionSummary,
    IngestionTocEntry,
)
from utils.clients import get_client

DEFAULT_MODEL = "google/gemini-2.5-flash-lite"
MAX_SECTION_CHARS = 200000
DEFAULT_SUMMARY_WORKERS = 20


def _debug_enabled() -> bool:
    value = os.getenv("INGESTION_DEBUG", "")
    return value.strip().lower() in ("1", "true", "yes", "y")


def _debug_log(message: str) -> None:
    if not _debug_enabled():
        return
    now = time.strftime("%H:%M:%S")
    print(f"[INGESTION_DEBUG {now}] {message}")


def _summary_workers() -> int:
    value = os.getenv("INGESTION_SUMMARY_WORKERS", str(DEFAULT_SUMMARY_WORKERS))
    try:
        workers = int(value)
    except ValueError:
        workers = DEFAULT_SUMMARY_WORKERS
    return max(DEFAULT_SUMMARY_WORKERS, workers)


def _summary_min_section_chars() -> int:
    value = os.getenv("INGESTION_SECTION_MIN_CHARS", "4000")
    try:
        return max(0, int(value))
    except ValueError:
        return 4000


def _summary_group_max_chars() -> int:
    value = os.getenv("INGESTION_SECTION_GROUP_MAX_CHARS", str(MAX_SECTION_CHARS))
    try:
        return max(0, int(value))
    except ValueError:
        return MAX_SECTION_CHARS


def _summary_group_max_entries() -> int:
    value = os.getenv("INGESTION_SECTION_GROUP_MAX_ENTRIES", "6")
    try:
        return max(1, int(value))
    except ValueError:
        return 6


def _skip_toc_regex() -> str:
    return os.getenv(
        "INGESTION_SKIP_TOC_REGEX",
        r"\b(references|bibliography|acknowledg(?:e)?ments?|appendix|appendices)\b"
    )


def _reference_heading_regex() -> str:
    return os.getenv(
        "INGESTION_REFERENCE_HEADING_REGEX",
        r"^(?:\d+\s+)?(references|bibliography)\b"
    )


def _toc_should_skip(title: str) -> bool:
    pattern = _skip_toc_regex()
    if not pattern:
        return False
    try:
        return re.search(pattern, title, flags=re.IGNORECASE) is not None
    except re.error:
        return False


_ROMAN_PATTERN = re.compile(r"^[ivxlcdm]+$", re.IGNORECASE)


def _is_roman_numeral(value: str) -> bool:
    return bool(_ROMAN_PATTERN.match(value.strip()))

def _is_dot_leader(line: str) -> bool:
    return re.fullmatch(r"[.\s]+", line.strip()) is not None


def _strip_dot_leader(text: str) -> str:
    return re.sub(r"(?:\s*\.\s*){3,}$", "", text).strip()


def _match_inline_entry(line: str) -> Optional[Tuple[str, str]]:
    match = re.match(
        r"^(.*?)(?:\s+|\s*\.\s*\.\s*\.\s*)(\d+|[ivxlcdm]+)$",
        line,
        flags=re.IGNORECASE
    )
    if not match:
        return None
    return match.group(1).strip(), match.group(2).strip()


def _parse_contents_lines(lines: List[str]) -> List[Tuple[str, str]]:
    entries: List[Tuple[str, str]] = []
    parts: List[str] = []

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if re.fullmatch(r"contents", line, flags=re.IGNORECASE):
            continue
        if _is_dot_leader(line):
            continue

        inline = _match_inline_entry(line)
        if inline:
            title, page_token = inline
            title = _strip_dot_leader(title)
            if title:
                entries.append((title, page_token))
            parts = []
            continue

        is_number = line.isdigit() or _is_roman_numeral(line)
        if parts and is_number:
            title = _strip_dot_leader(" ".join(parts))
            if title:
                entries.append((title, line))
            parts = []
            continue

        parts.append(line)

    return entries


def _looks_like_toc_page(text: str) -> bool:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return False
    dot_hits = sum(1 for line in lines if re.search(r"\.\s*\.\s*\.", line))
    page_hits = sum(1 for line in lines if line.isdigit() or _is_roman_numeral(line))
    return dot_hits >= 3 or page_hits >= 8


def _find_contents_pages(pages_text: List[str], max_pages: int = 25) -> List[int]:
    toc_pages: List[int] = []
    in_toc = False
    for idx, text in enumerate(pages_text[:max_pages]):
        if not in_toc:
            if re.search(r"\bcontents\b", text, flags=re.IGNORECASE):
                in_toc = True
                toc_pages.append(idx)
        else:
            if _looks_like_toc_page(text):
                toc_pages.append(idx)
            else:
                break
    return toc_pages


def _infer_level_from_title(title: str) -> int:
    title = title.strip()
    match = re.match(r"^([0-9]+(?:\.[0-9]+)*)\b", title)
    if match:
        return max(1, match.group(1).count(".") + 1)
    if re.match(r"^[A-Z]\b", title):
        return 1
    if re.match(r"^[IVXLCDM]+\b", title, flags=re.IGNORECASE):
        return 1
    return 1


def _title_search_candidates(title: str) -> List[str]:
    title = title.strip()
    candidates = [title]
    stripped = re.sub(r"^[0-9]+(?:\.[0-9]+)*\s*", "", title).strip()
    if stripped and stripped != title:
        candidates.insert(0, stripped)
    return candidates


def _find_title_page(
    pages_text: List[str],
    start_page: int,
    candidates: List[str]
) -> Optional[int]:
    for page_index in range(start_page, len(pages_text)):
        page_text = pages_text[page_index].lower()
        for candidate in candidates:
            if not candidate:
                continue
            if candidate.lower() in page_text:
                return page_index + 1
    return None


def _compute_page_offset(
    toc_entries: List[Tuple[str, str]],
    pages_text: List[str],
    start_search_page: int
) -> int:
    offsets: List[int] = []
    for title, page_token in toc_entries:
        if not page_token.isdigit():
            continue
        page_number = int(page_token)
        if page_number <= 0:
            continue
        candidates = _title_search_candidates(title)
        match_page = _find_title_page(pages_text, start_search_page, candidates)
        if match_page:
            offsets.append(match_page - page_number)
        if len(offsets) >= 5:
            break
    if not offsets:
        return 0
    return max(set(offsets), key=offsets.count)


def _assign_page_ranges(
    toc_entries: List[Dict[str, int]],
    page_count: int
) -> List[IngestionTocEntry]:
    result: List[IngestionTocEntry] = []
    for i, entry in enumerate(toc_entries):
        start = max(1, min(page_count, entry["page_start"]))
        end = page_count
        for j in range(i + 1, len(toc_entries)):
            next_entry = toc_entries[j]
            if next_entry["level"] <= entry["level"]:
                next_start = max(1, min(page_count, next_entry["page_start"]))
                end = max(start, next_start - 1)
                break
        result.append(
            IngestionTocEntry(
                id=entry["id"],
                doc_id=entry.get("doc_id"),
                title=entry["title"],
                level=entry["level"],
                page_range=[start, end]
            )
        )
    return result


def detect_toc_from_contents(
    pages_text: List[str],
    doc_id: str,
    page_count: int
) -> List[IngestionTocEntry]:
    toc_pages = _find_contents_pages(pages_text)
    if not toc_pages:
        return []

    lines: List[str] = []
    for page_index in toc_pages:
        lines.extend(pages_text[page_index].splitlines())

    raw_entries = _parse_contents_lines(lines)
    if not raw_entries:
        return []

    start_search_page = max(toc_pages) + 1
    offset = _compute_page_offset(raw_entries, pages_text, start_search_page)
    _debug_log(f"Contents TOC entries={len(raw_entries)} offset={offset} start_search_page={start_search_page}")

    toc_items: List[Dict[str, int]] = []
    for idx, (title, page_token) in enumerate(raw_entries, start=1):
        if not title:
            continue
        if not page_token.isdigit():
            continue
        level = _infer_level_from_title(title)
        page_number = int(page_token) + offset
        page_number = max(1, min(page_count, page_number))
        toc_items.append({
            "id": str(uuid.uuid4()),
            "doc_id": doc_id,
            "title": title,
            "level": level,
            "page_start": page_number
        })

    if not toc_items:
        return []

    toc_items.sort(key=lambda item: item["page_start"])
    return _assign_page_ranges(toc_items, page_count)


def _line_matches_regex(line: str, pattern: re.Pattern) -> bool:
    candidate = line.strip()
    if not candidate:
        return False
    return pattern.match(candidate) is not None


def _find_heading_page(
    pages_text: List[str],
    start_page: int,
    end_page: int,
    heading_pattern: re.Pattern
) -> Optional[int]:
    for page_number in range(start_page, end_page + 1):
        if not (1 <= page_number <= len(pages_text)):
            continue
        for line in pages_text[page_number - 1].splitlines():
            if _line_matches_regex(line, heading_pattern):
                return page_number
    return None


def _inject_reference_entries(
    toc_entries: List[IngestionTocEntry],
    pages_text: List[str]
) -> List[IngestionTocEntry]:
    if not toc_entries or not pages_text:
        return toc_entries

    pattern_str = _reference_heading_regex()
    if not pattern_str:
        return toc_entries

    try:
        heading_pattern = re.compile(pattern_str, re.IGNORECASE)
    except re.error:
        return toc_entries

    for entry in toc_entries:
        if heading_pattern.search(entry.title):
            return toc_entries

    updated: List[IngestionTocEntry] = []
    for entry in toc_entries:
        if not entry.page_range:
            updated.append(entry)
            continue
        start, end = entry.page_range
        heading_page = _find_heading_page(pages_text, start, end, heading_pattern)
        if heading_page is None:
            updated.append(entry)
            continue

        if heading_page <= start:
            ref_entry = IngestionTocEntry(
                id=str(uuid.uuid4()),
                title="References",
                level=entry.level,
                page_range=[start, end],
                doc_id=entry.doc_id
            )
            updated.append(ref_entry)
            _debug_log(f"Injected references entry id={ref_entry.id} p{start}-{end} (replaced {entry.id})")
            continue

        trimmed_entry = IngestionTocEntry(
            id=entry.id,
            title=entry.title,
            level=entry.level,
            page_range=[start, heading_page - 1],
            doc_id=entry.doc_id
        )
        ref_entry = IngestionTocEntry(
            id=str(uuid.uuid4()),
            title="References",
            level=entry.level,
            page_range=[heading_page, end],
            doc_id=entry.doc_id
        )
        updated.append(trimmed_entry)
        updated.append(ref_entry)
        _debug_log(
            f"Injected references entry id={ref_entry.id} p{heading_page}-{end} "
            f"(trimmed {entry.id} to p{start}-{heading_page - 1})"
        )
    return updated


class SummaryParseError(ValueError):
    """Raised when LLM output cannot be parsed into JSON."""
    pass


class SectionSummaryPayload(BaseModel):
    """Structured payload for a single section summary."""
    summary: str
    key_points: List[str]


class SectionEntryPayload(BaseModel):
    """Structured payload for a TOC entry with summary."""
    title: str
    page_start: int = Field(ge=1)
    page_end: int = Field(ge=1)
    summary: str
    key_points: List[str]


class SectionsPayload(BaseModel):
    """Structured payload for a list of TOC entries."""
    sections: List[SectionEntryPayload]


class OverallSummaryPayload(BaseModel):
    """Structured payload for the overall summary."""
    overall_summary: str


class SectionGroupItemPayload(BaseModel):
    """Structured payload for grouped TOC summaries."""
    id: str
    summary: str
    key_points: List[str]


class SectionGroupPayload(BaseModel):
    """Structured payload for grouped TOC summaries."""
    sections: List[SectionGroupItemPayload]


def _parse_json(text: str) -> dict:
    """Parse JSON from LLM output with defensive escaping."""
    cleaned = text.strip()
    if "```json" in cleaned:
        cleaned = cleaned.split("```json", 1)[1]
    if "```" in cleaned:
        cleaned = cleaned.split("```", 1)[0]
    cleaned = cleaned.strip()

    cleaned = re.sub(r"\\(?![\"\\\\/bfnrtu])", r"\\\\", cleaned)
    cleaned = re.sub(r"\\u(?![0-9a-fA-F]{4})", r"\\\\u", cleaned)

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if match:
            extracted = re.sub(r"\\(?![\"\\\\/bfnrtu])", r"\\\\", match.group(0))
            extracted = re.sub(r"\\u(?![0-9a-fA-F]{4})", r"\\\\u", extracted)
            try:
                return json.loads(extracted)
            except json.JSONDecodeError:
                escaped = extracted.replace("\\", "\\\\")
                return json.loads(escaped)
        try:
            escaped = cleaned.replace("\\", "\\\\")
            return json.loads(escaped)
        except json.JSONDecodeError:
            pass
        raise SummaryParseError("Failed to parse JSON from LLM response")


def detect_toc(path: str, doc_id: str) -> List[IngestionTocEntry]:
    """Detect TOC using PDF outline entries and map them to page ranges."""
    with fitz.open(path) as pdf:
        raw_toc = pdf.get_toc(simple=True) or []
        if not raw_toc:
            return []

        page_count = pdf.page_count
        enriched: List[Dict[str, int]] = []
        for idx, (level, title, page) in enumerate(raw_toc, start=1):
            enriched.append({
                "id": str(uuid.uuid4()),
                "doc_id": doc_id,
                "title": title.strip() if title else f"Section {idx}",
                "level": max(1, int(level)),
                "page_start": max(1, int(page))
            })

        enriched.sort(key=lambda item: item["page_start"])
        return _assign_page_ranges(enriched, page_count)


def _pages_in_range(pages: List[str], start: int, end: int) -> str:
    """Concatenate extracted page text for a given page range."""
    chunks: List[str] = []
    for page_number in range(start, end + 1):
        if 1 <= page_number <= len(pages):
            text = pages[page_number - 1]
            chunks.append(f"[Page {page_number}]\n{text}")
    return "\n\n".join(chunks)


def _chunk_ranges(total_pages: int, max_pages_per_chunk: int) -> List[Tuple[int, int]]:
    """Split a document into page ranges for chunked processing."""
    ranges: List[Tuple[int, int]] = []
    start = 1
    while start <= total_pages:
        end = min(total_pages, start + max_pages_per_chunk - 1)
        ranges.append((start, end))
        start = end + 1
    return ranges


def _call_llm_structured(prompt: str, schema: Type[BaseModel], model: str) -> BaseModel:
    """Call the LLM using structured responses, with a parsing fallback."""
    client = get_client()
    messages = [{"role": "user", "content": prompt}]
    start = time.monotonic()
    _debug_log(
        f"LLM call start model={model} schema={schema.__name__} prompt_chars={len(prompt)}"
    )
    try:
        result = client.call_structured(messages, schema, model=model)
        elapsed = time.monotonic() - start
        _debug_log(
            f"LLM call done model={model} schema={schema.__name__} duration={elapsed:.2f}s"
        )
        return result
    except Exception as exc:
        elapsed = time.monotonic() - start
        _debug_log(
            "LLM structured failed "
            f"model={model} schema={schema.__name__} duration={elapsed:.2f}s error={exc}"
        )
        fallback_start = time.monotonic()
        text = client.call_llm(messages, model=model)
        fallback_elapsed = time.monotonic() - fallback_start
        _debug_log(
            f"LLM raw done model={model} schema={schema.__name__} duration={fallback_elapsed:.2f}s"
        )
        payload = _parse_json(text)
        return schema(**payload)

async def _call_llm_structured_async(prompt: str, schema: Type[BaseModel], model: str) -> BaseModel:
    """Async wrapper for structured LLM call using a thread."""
    return await asyncio.to_thread(_call_llm_structured, prompt, schema, model)


def _summarize_section(title: str, section_text: str, model: str) -> SectionSummaryPayload:
    """Summarize a single section of text into a structured payload."""
    prompt = f"""You are summarizing a section of a technical PDF for course ingestion.

Section title: {title}

SECTION TEXT:
{section_text}

Return ONLY JSON:
{{
  \"summary\": \"Detailed summary of this section with appropriate depth.\",
  \"key_points\": [\"Point 1\", \"Point 2\"]
}}
"""
    return _call_llm_structured(prompt, SectionSummaryPayload, model)

async def _summarize_section_async(title: str, section_text: str, model: str) -> SectionSummaryPayload:
    """Summarize a single section asynchronously."""
    prompt = f"""You are summarizing a section of a technical PDF for course ingestion.

Section title: {title}

SECTION TEXT:
{section_text}

Return ONLY JSON:
{{
  \"summary\": \"Detailed summary of this section with appropriate depth.\",
  \"key_points\": [\"Point 1\", \"Point 2\"]
}}
"""
    return await _call_llm_structured_async(prompt, SectionSummaryPayload, model)



def _generate_sections_for_chunk(
    chunk_text: str,
    chunk_start: int,
    chunk_end: int,
    model: str,
    doc_id: str
) -> List[IngestionSectionSummary]:
    """Generate a synthetic TOC and summaries for a chunk of pages."""
    prompt = f"""This PDF has no table of contents. Create a table of contents and summaries for pages {chunk_start}-{chunk_end}.

RULES:
- Cover all content in the chunk (no gaps).
- Use 2-8 sections for this chunk.
- Provide page_start/page_end within {chunk_start}-{chunk_end}.
- Depth should match the content; do not be shallow.

CHUNK TEXT:
{chunk_text}

Return ONLY JSON:
{{
  \"sections\": [
    {{
      \"title\": \"Section Title\",
      \"page_start\": {chunk_start},
      \"page_end\": {chunk_end},
      \"summary\": \"Section summary\",
      \"key_points\": [\"Point 1\", \"Point 2\"]
    }}
  ]
}}
"""
    payload = _call_llm_structured(prompt, SectionsPayload, model)
    sections = []
    for idx, entry in enumerate(payload.sections, start=1):
        page_start = int(entry.page_start or chunk_start)
        page_end = int(entry.page_end or chunk_end)
        if page_start < chunk_start:
            page_start = chunk_start
        if page_end > chunk_end:
            page_end = chunk_end
        if page_end < page_start:
            page_end = page_start
        section_id = str(uuid.uuid4())
        sections.append(
            IngestionSectionSummary(
                id=section_id,
                doc_id=doc_id,
                title=entry.title or f"Section {idx}",
                summary=entry.summary or "",
                key_points=entry.key_points or [],
                sources=[f"{doc_id}#p{page_start}-{page_end}"],
                page_range=[page_start, page_end]
            )
        )
    return sections

async def _generate_sections_for_chunk_async(
    chunk_text: str,
    chunk_start: int,
    chunk_end: int,
    model: str,
    doc_id: str
) -> List[IngestionSectionSummary]:
    """Generate a synthetic TOC and summaries for a chunk of pages asynchronously."""
    prompt = f"""This PDF has no table of contents. Create a table of contents and summaries for pages {chunk_start}-{chunk_end}.

RULES:
- Cover all content in the chunk (no gaps).
- Use 2-8 sections for this chunk.
- Provide page_start/page_end within {chunk_start}-{chunk_end}.
- Depth should match the content; do not be shallow.

CHUNK TEXT:
{chunk_text}

Return ONLY JSON:
{{
  \"sections\": [
    {{
      \"title\": \"Section Title\",
      \"page_start\": {chunk_start},
      \"page_end\": {chunk_end},
      \"summary\": \"Section summary\",
      \"key_points\": [\"Point 1\", \"Point 2\"]
    }}
  ]
}}
"""
    payload = await _call_llm_structured_async(prompt, SectionsPayload, model)
    sections = []
    for idx, entry in enumerate(payload.sections, start=1):
        page_start = int(entry.page_start or chunk_start)
        page_end = int(entry.page_end or chunk_end)
        if page_start < chunk_start:
            page_start = chunk_start
        if page_end > chunk_end:
            page_end = chunk_end
        if page_end < page_start:
            page_end = page_start
        section_id = str(uuid.uuid4())
        sections.append(
            IngestionSectionSummary(
                id=section_id,
                doc_id=doc_id,
                title=entry.title or f"Section {idx}",
                summary=entry.summary or "",
                key_points=entry.key_points or [],
                sources=[f"{doc_id}#p{page_start}-{page_end}"],
                page_range=[page_start, page_end]
            )
        )
    return sections


def _build_section_groups(
    toc_entries: List[IngestionTocEntry],
    pages_text: List[str]
) -> Tuple[List[Dict], Dict[str, Dict[str, List[str]]]]:
    min_chars = _summary_min_section_chars()
    max_chars = _summary_group_max_chars()
    max_entries = _summary_group_max_entries()
    groups: List[Dict] = []
    summary_seed: Dict[str, Dict[str, List[str]]] = {}

    current_entries: List[IngestionTocEntry] = []
    current_texts: List[str] = []
    current_len = 0

    for entry in toc_entries:
        if _toc_should_skip(entry.title):
            summary_seed[entry.id] = {"summary": "", "key_points": []}
            _debug_log(f"Skip TOC entry id={entry.id} title={entry.title!r}")
            continue
        if not entry.page_range:
            summary_seed[entry.id] = {"summary": "", "key_points": []}
            continue

        start, end = entry.page_range
        section_text = _pages_in_range(pages_text, start, end)
        section_len = len(section_text)

        if section_len == 0:
            summary_seed[entry.id] = {"summary": "", "key_points": []}
            continue

        if section_len >= min_chars:
            if current_entries:
                groups.append({"entries": current_entries, "texts": current_texts, "mode": "group"})
                current_entries = []
                current_texts = []
                current_len = 0
            if max_chars > 0 and section_len > max_chars:
                groups.append({"entries": [entry], "texts": [section_text], "mode": "fallback"})
            else:
                groups.append({"entries": [entry], "texts": [section_text], "mode": "group"})
            continue

        should_flush = False
        if current_entries:
            if max_chars > 0 and current_len + section_len > max_chars:
                should_flush = True
            if len(current_entries) >= max_entries:
                should_flush = True

        if should_flush:
            groups.append({"entries": current_entries, "texts": current_texts, "mode": "group"})
            current_entries = []
            current_texts = []
            current_len = 0

        current_entries.append(entry)
        current_texts.append(section_text)
        current_len += section_len

        if current_len >= min_chars:
            groups.append({"entries": current_entries, "texts": current_texts, "mode": "group"})
            current_entries = []
            current_texts = []
            current_len = 0

    if current_entries:
        groups.append({"entries": current_entries, "texts": current_texts, "mode": "group"})

    return groups, summary_seed


async def _summarize_section_group_async(
    entries: List[IngestionTocEntry],
    texts: List[str],
    model: str,
    semaphore: asyncio.Semaphore,
    group_id: Optional[int] = None
) -> Dict[str, Dict[str, List[str]]]:
    async with semaphore:
        total_chars = sum(len(text) for text in texts)
        label = f"group={group_id}" if group_id is not None else "group"
        _debug_log(f"Summary start {label} sections={len(entries)} chars={total_chars}")
        sections_input = []
        for entry, text in zip(entries, texts):
            sections_input.append(
                f"ID: {entry.id}\nTITLE: {entry.title}\nTEXT:\n{text}"
            )
        prompt = """You are summarizing multiple TOC sections from a technical PDF.

For each section, return a detailed summary and key points.
DO NOT merge sections. Keep them separate and keep the same IDs.
Return one entry for every input ID (no omissions or extras).

SECTIONS:
"""
        prompt += "\n\n---\n\n".join(sections_input)
        prompt += """

Return ONLY JSON:
{
  "sections": [
    {
      "id": "section-id",
      "summary": "Detailed summary for this section.",
      "key_points": ["Point 1", "Point 2"]
    }
  ]
}
"""
        payload = await _call_llm_structured_async(prompt, SectionGroupPayload, model)
        result: Dict[str, Dict[str, List[str]]] = {}
        for item in payload.sections:
            result[item.id] = {
                "summary": item.summary,
                "key_points": item.key_points or []
            }
        _debug_log(f"Summary done {label}")
        return result


async def _summarize_single_entry_async(
    entry: IngestionTocEntry,
    text: str,
    model: str,
    semaphore: asyncio.Semaphore,
    group_id: Optional[int] = None
) -> Dict[str, Dict[str, List[str]]]:
    async with semaphore:
        label = f"group={group_id}" if group_id is not None else "group"
        _debug_log(f"Summary start {label} sections=1 chars={len(text)}")
        data = await _summarize_section_with_fallback(entry.title, text, model)
        _debug_log(f"Summary done {label}")
        return {entry.id: {"summary": data.get("summary", ""), "key_points": data.get("key_points", [])}}


async def _summarize_toc_sections_grouped(
    toc_entries: List[IngestionTocEntry],
    pages_text: List[str],
    doc_id: str,
    model: str
) -> List[IngestionSectionSummary]:
    groups, summary_seed = _build_section_groups(toc_entries, pages_text)
    workers = _summary_workers()
    semaphore = asyncio.Semaphore(workers)
    _debug_log(f"TOC grouping entries={len(toc_entries)} groups={len(groups)} workers={workers}")

    tasks = []
    for group_id, group in enumerate(groups, start=1):
        entries = group.get("entries") or []
        texts = group.get("texts") or []
        if not entries:
            continue
        if _debug_enabled():
            details = []
            for entry in entries:
                if entry.page_range:
                    page_label = f"{entry.page_range[0]}-{entry.page_range[1]}"
                else:
                    page_label = "?"
                details.append(f"{entry.id} '{entry.title}' p{page_label}")
            _debug_log(f"Group map group={group_id} entries={len(entries)}: " + "; ".join(details))
        mode = group.get("mode", "group")
        if mode == "fallback" and len(entries) == 1:
            tasks.append(_summarize_single_entry_async(entries[0], texts[0], model, semaphore, group_id))
        else:
            tasks.append(_summarize_section_group_async(entries, texts, model, semaphore, group_id))
    _debug_log(f"Summary tasks queued={len(tasks)}")
    results = await asyncio.gather(*tasks) if tasks else []

    summary_by_id = summary_seed.copy()
    for result in results:
        summary_by_id.update(result)

    sections: List[IngestionSectionSummary] = []
    for entry in toc_entries:
        summary_data = summary_by_id.get(entry.id, {"summary": "", "key_points": []})
        sources: List[str] = []
        if entry.page_range:
            start, end = entry.page_range
            sources = [f"{doc_id}#p{start}-{end}"]
        sections.append(
            IngestionSectionSummary(
                id=entry.id,
                doc_id=entry.doc_id,
                title=entry.title,
                summary=summary_data.get("summary", ""),
                key_points=summary_data.get("key_points", []),
                sources=sources,
                page_range=entry.page_range
            )
        )

    return sections


async def summarize_document(
    doc: ExtractedDocument,
    model: str = DEFAULT_MODEL,
    max_pages_per_chunk: int = 25,
    max_toc_entries: Optional[int] = None
) -> Tuple[List[IngestionTocEntry], List[IngestionSectionSummary]]:
    """Summarize a single document into TOC entries and section summaries."""
    pages_text = [page.text for page in doc.pages]
    toc_entries = detect_toc(doc.path, doc.doc_id)
    if toc_entries:
        _debug_log(f"Outline TOC detected entries={len(toc_entries)}")
    else:
        toc_entries = detect_toc_from_contents(pages_text, doc.doc_id, doc.page_count)
        if toc_entries:
            _debug_log(f"Contents TOC detected entries={len(toc_entries)}")
        else:
            _debug_log("No TOC detected; using chunking")
    toc_entries = _inject_reference_entries(toc_entries, pages_text)
    if max_toc_entries is not None:
        toc_entries = toc_entries[:max_toc_entries]

    if toc_entries:
        sections = await _summarize_toc_sections_grouped(
            toc_entries,
            pages_text,
            doc.doc_id,
            model
        )
        return toc_entries, sections

    sections = []
    toc_entries = []
    chunk_results = await _generate_chunk_sections_parallel(
        pages_text,
        doc.page_count,
        max_pages_per_chunk,
        model,
        doc.doc_id
    )
    for chunk_start, chunk_end, chunk_sections in chunk_results:
        for section in chunk_sections:
            section_id = section.id
            page_start = chunk_start
            page_end = chunk_end
            if section.page_range:
                page_start, page_end = section.page_range
            elif section.sources:
                source = section.sources[0]
                match = re.search(r"#p(\d+)-(\d+)", source)
                if match:
                    page_start = int(match.group(1))
                    page_end = int(match.group(2))

            toc_entries.append(
                IngestionTocEntry(
                    id=section_id,
                    title=section.title,
                    level=1,
                    page_range=[page_start, page_end],
                    doc_id=section.doc_id
                )
            )
        sections.extend(chunk_sections)

    return toc_entries, sections


async def _summarize_section_with_fallback(title: str, section_text: str, model: str) -> Dict[str, List[str]]:
    """Summarize a section, splitting into chunks if the text is very large."""
    if len(section_text) <= MAX_SECTION_CHARS:
        result = await _summarize_section_async(title, section_text, model)
        return {"summary": result.summary, "key_points": result.key_points}

    chunk_summaries: List[str] = []
    chunk_key_points: List[str] = []
    pages = section_text.split("\n\n")
    current_chunk: List[str] = []
    current_len = 0

    for page in pages:
        if current_len + len(page) > MAX_SECTION_CHARS and current_chunk:
            chunk_text = "\n\n".join(current_chunk)
            data = await _summarize_section_async(title, chunk_text, model)
            chunk_summaries.append(data.summary)
            chunk_key_points.extend(data.key_points)
            current_chunk = [page]
            current_len = len(page)
        else:
            current_chunk.append(page)
            current_len += len(page)

    if current_chunk:
        chunk_text = "\n\n".join(current_chunk)
        data = await _summarize_section_async(title, chunk_text, model)
        chunk_summaries.append(data.summary)
        chunk_key_points.extend(data.key_points)

    combined = "\n".join(chunk_summaries)
    prompt = f"""Combine the chunk summaries into a single detailed summary for the section titled: {title}.

CHUNK SUMMARIES:
{combined}

Return ONLY JSON:
{{"summary": "...", "key_points": ["Point 1", "Point 2"]}}
"""
    combined_data = await _call_llm_structured_async(prompt, SectionSummaryPayload, model)
    key_points = combined_data.key_points or chunk_key_points
    return {"summary": combined_data.summary, "key_points": key_points}


async def summarize_bundle(
    bundle: ExtractionBundle,
    model: str = DEFAULT_MODEL,
    max_pages_per_chunk: int = 25,
    max_toc_entries: Optional[int] = None
) -> IngestionSummary:
    """Summarize multiple documents into a single ingestion summary."""
    all_toc: List[IngestionTocEntry] = []
    all_sections: List[IngestionSectionSummary] = []
    source_docs: List[IngestionSourceDoc] = []

    for doc in bundle.documents:
        source_docs.append(
            IngestionSourceDoc(
                doc_id=doc.doc_id,
                filename=doc.filename,
                pages=doc.page_count
            )
        )
        toc_entries, sections = await summarize_document(
            doc,
            model=model,
            max_pages_per_chunk=max_pages_per_chunk,
            max_toc_entries=max_toc_entries
        )
        all_toc.extend(toc_entries)
        all_sections.extend(sections)

    overall_summary = await _summarize_overall(all_sections, model=model)

    return IngestionSummary(
        source_docs=source_docs,
        toc=all_toc,
        sections=all_sections,
        overall_summary=overall_summary,
        artifacts=[]
    )


async def _summarize_overall(sections: Iterable[IngestionSectionSummary], model: str) -> str:
    """Create an overall summary from section summaries."""
    summaries = [f"{s.title}: {s.summary}" for s in sections]
    combined = "\n".join(summaries)
    _debug_log(f"Overall summary start sections={len(summaries)} chars={len(combined)}")
    prompt = f"""Create a comprehensive overall summary from the section summaries below.

SECTION SUMMARIES:
{combined}

Return ONLY JSON:
{{"overall_summary": "..."}}
"""
    payload = await _call_llm_structured_async(prompt, OverallSummaryPayload, model)
    _debug_log("Overall summary done")
    return payload.overall_summary


async def _generate_chunk_sections_parallel(
    pages_text: List[str],
    total_pages: int,
    max_pages_per_chunk: int,
    model: str,
    doc_id: str
) -> List[Tuple[int, int, List[IngestionSectionSummary]]]:
    workers = _summary_workers()
    semaphore = asyncio.Semaphore(workers)
    ranges = _chunk_ranges(total_pages, max_pages_per_chunk)
    _debug_log(f"Chunking ranges={len(ranges)} workers={workers}")
    tasks = []

    async def _run(chunk_start: int, chunk_end: int) -> Tuple[int, int, List[IngestionSectionSummary]]:
        async with semaphore:
            chunk_text = _pages_in_range(pages_text, chunk_start, chunk_end)
            sections = await _generate_sections_for_chunk_async(
                chunk_text,
                chunk_start,
                chunk_end,
                model,
                doc_id
            )
            return chunk_start, chunk_end, sections

    for chunk_start, chunk_end in ranges:
        tasks.append(_run(chunk_start, chunk_end))

    results = await asyncio.gather(*tasks)
    results.sort(key=lambda item: item[0])
    return results
