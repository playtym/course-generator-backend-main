"""Ingestion processing pipeline: download, extract, summarize, store artifacts."""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

from database import pg_storage
from ingestion_experiments.extraction_models import ExtractedDocument, ExtractedPage, ExtractionBundle
from ingestion_experiments.models import IngestionArtifact
from ingestion_experiments.pdf_extractor import extract_pdf
from ingestion_experiments.section_records import build_section_records
from ingestion_experiments.summary_generator import (
    DEFAULT_MODEL,
    detect_toc,
    detect_toc_from_contents,
    summarize_bundle,
)
from utils.file_storage import FileStorageService

_file_storage = FileStorageService()


def _debug_enabled() -> bool:
    value = os.getenv("INGESTION_DEBUG", "")
    return value.strip().lower() in ("1", "true", "yes", "y")


def _debug_log(message: str) -> None:
    if not _debug_enabled():
        return
    now = time.strftime("%H:%M:%S")
    print(f"[INGESTION_DEBUG {now}] {message}")


def _get_env_int(name: str) -> Optional[int]:
    """Read an optional int env var for ingestion tuning."""
    value = os.getenv(name)
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _download_document(url: str, dest_path: Path) -> None:
    """Download a PDF to a local temp path."""
    response = requests.get(url, stream=True, timeout=60)
    response.raise_for_status()
    with dest_path.open("wb") as handle:
        for chunk in response.iter_content(chunk_size=1024 * 1024):
            if chunk:
                handle.write(chunk)


def _bundle_documents(documents: List[ExtractedDocument]) -> ExtractionBundle:
    """Aggregate extracted documents into a bundle summary."""
    total_pages = sum(doc.page_count for doc in documents)
    total_images = sum(len(doc.images) for doc in documents)
    total_tables = sum(len(doc.tables) for doc in documents)
    return ExtractionBundle(
        documents=documents,
        total_pages=total_pages,
        total_images=total_images,
        total_tables=total_tables
    )


def _assign_sections_to_artifacts(
    artifacts: List[Dict],
    toc_entries: List[Dict]
) -> None:
    """Attach section IDs to artifacts based on TOC page ranges."""
    ranges_by_doc: Dict[str, List[Tuple[int, int, str]]] = {}
    for entry in toc_entries:
        entry_id = entry.get("id", "")
        doc_id = entry.get("doc_id")
        if not doc_id:
            doc_id = entry_id.split("_", 1)[0] if "_" in entry_id else entry_id
        page_range = entry.get("page_range") or []
        if len(page_range) != 2:
            continue
        ranges_by_doc.setdefault(doc_id, []).append((page_range[0], page_range[1], entry_id))

    for ranges in ranges_by_doc.values():
        ranges.sort(key=lambda r: r[0])

    for artifact in artifacts:
        metadata = artifact.get("metadata") or {}
        doc_id = metadata.get("doc_id")
        page_number = artifact.get("page_number")
        if not doc_id or not page_number:
            continue
        section_id = None
        for start, end, entry_id in ranges_by_doc.get(doc_id, []):
            if start <= page_number <= end:
                section_id = entry_id
                break
        if section_id:
            metadata["section_id"] = section_id
            artifact["metadata"] = metadata
            artifact["section_id"] = section_id


_URL_MIME_TYPES = {"text/url", "text/youtube"}

# Characters per simulated "page" – keeps chunks manageable for summarisation
_URL_CHARS_PER_PAGE = 3000


def _url_to_extracted_document(doc: Dict) -> ExtractedDocument:
    """
    Convert a URL/YouTube ingestion document record into an ExtractedDocument
    by fetching and chunking its text content into synthetic pages.

    doc must have:
        id           – UUID string used as doc_id
        storage_path – the original URL
        mime_type    – "text/url" or "text/youtube"
    """
    from ingestion_experiments.url_extractor import extract_url  # local import to avoid startup cost

    url = doc["storage_path"]
    _debug_log(f"URL extraction start url={url}")
    result = extract_url(url)
    text = result.get("text", "")

    # Split into fixed-size page chunks
    pages: List[ExtractedPage] = []
    for i in range(0, max(len(text), 1), _URL_CHARS_PER_PAGE):
        chunk = text[i: i + _URL_CHARS_PER_PAGE]
        pages.append(ExtractedPage(
            page_number=len(pages) + 1,
            text=chunk,
            char_count=len(chunk),
        ))

    if not pages:
        pages.append(ExtractedPage(page_number=1, text="", char_count=0))

    title = result.get("title") or url
    # Use a dummy path (no real file) – only text fields are used downstream
    return ExtractedDocument(
        doc_id=doc["id"],
        filename=title[:490],
        path="",
        page_count=len(pages),
        pages=pages,
        images=[],
        tables=[],
    )


async def _upload_image_artifact(
    image,
    course_id: str,
    ingestion_session_id: str
) -> Dict:
    """Upload a verified artifact crop and return the ingestion artifact record."""
    artifact_id = str(uuid.uuid4())
    image_ext = image.image_format or "png"
    mime_type = f"image/{image_ext.lower()}"

    upload_result = await _file_storage.upload_ingestion_artifact(
        data=image.data,
        file_ext=f".{image_ext}",
        mime_type=mime_type,
        course_id=course_id,
        ingestion_session_id=ingestion_session_id,
        artifact_id=artifact_id,
        artifact_type="image"
    )

    metadata = dict(getattr(image, "metadata", {}) or {})
    metadata.update(
        {
            "doc_id": image.doc_id,
            "content_hash": image.content_hash,
            "image_format": image.image_format
        }
    )
    caption = getattr(image, "caption", None) or metadata.get("description")

    return {
        "id": artifact_id,
        "document_id": image.doc_id,
        "artifact_type": "image",
        "page_number": image.page_number,
        "bbox": image.bbox,
        "caption": caption,
        "metadata": metadata,
        "storage_path": upload_result["storage_path"],
        "storage_url": upload_result["storage_url"],
        "mime_type": mime_type,
        "size_bytes": upload_result["size_bytes"],
        "width": upload_result.get("width"),
        "height": upload_result.get("height")
    }


async def _run_artifact_extraction(
    course_id: str,
    ingestion_session_id: str,
    user_id: int,
    downloaded_files: List[Tuple[Dict, Path]],
    summary_future: "asyncio.Future[Dict]",
    page_limit: Optional[int],
    temp_dir: Path
) -> None:
    """Extract artifacts in the background and update storage records."""
    start_time = time.monotonic()
    artifact_records: List[Dict] = []
    artifacts_error: Optional[str] = None
    try:
        _debug_log(f"Artifact extraction start docs={len(downloaded_files)}")
        for doc, dest in downloaded_files:
            doc_start = time.monotonic()
            artifact_doc = await asyncio.to_thread(
                extract_pdf,
                str(dest),
                doc_id=doc["id"],
                page_limit=page_limit,
                extract_text=False,
                extract_images=True,
                extract_tables=True
            )
            _debug_log(
                "Artifact extraction doc "
                f"doc_id={doc['id']} images={len(artifact_doc.images)} "
                f"duration={time.monotonic() - doc_start:.2f}s"
            )
            for image in artifact_doc.images:
                artifact_records.append(
                    await _upload_image_artifact(image, course_id, ingestion_session_id)
                )
        _debug_log(
            "Artifact extraction raw complete "
            f"artifacts={len(artifact_records)} duration={time.monotonic() - start_time:.2f}s"
        )
    except Exception as exc:
        artifacts_error = str(exc)
        print(
            "[ERROR ingestion artifacts] "
            f"session={ingestion_session_id} error={exc}"
        )

    summary_dict: Optional[Dict]
    try:
        summary_dict = await summary_future
    except Exception:
        summary_dict = None

    try:
        if summary_dict is not None:
            _assign_sections_to_artifacts(artifact_records, summary_dict.get("toc", []))

            await pg_storage.replace_ingestion_artifacts(
                ingestion_session_id,
                user_id,
                artifact_records
            )

            summary_artifacts = [
                IngestionArtifact(
                    id=artifact["id"],
                    type=artifact["artifact_type"],
                    page=artifact["page_number"],
                    bbox=artifact.get("bbox"),
                    caption=artifact.get("caption"),
                    storage_url=artifact["storage_url"],
                    metadata=artifact.get("metadata") or {},
                    section_id=artifact.get("section_id")
                )
                for artifact in artifact_records
            ]
            summary_payload = dict(summary_dict)
            summary_payload["artifacts"] = [artifact.model_dump() for artifact in summary_artifacts]
            summary_payload["artifacts_complete"] = True
            if artifacts_error:
                summary_payload["artifacts_error"] = artifacts_error
            await pg_storage.save_ingestion_summary(
                ingestion_session_id,
                summary_payload
            )

            _debug_log(
                "Artifact extraction annotated "
                f"artifacts={len(artifact_records)} duration={time.monotonic() - start_time:.2f}s"
            )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


async def process_ingestion_session(
    course_id: str,
    ingestion_session_id: str,
    user_id: int,
    model: str = DEFAULT_MODEL
) -> Dict:
    """
    Process ingestion session end-to-end.
    Downloads PDFs, extracts content, summarizes, stores summary/sections, and
    kicks off artifact extraction in the background.

    Artifact extraction uses the YOLOv8 + LLM verification pipeline exposed by
    ingestion_experiments.pdf_extractor.
    """
    await pg_storage.update_ingestion_session_status(
        ingestion_session_id, user_id, "processing"
    )

    document_records = await pg_storage.list_ingestion_documents(ingestion_session_id, user_id)
    if not document_records:
        await pg_storage.update_ingestion_session_status(
            ingestion_session_id, user_id, "error", "No documents found for ingestion session"
        )
        return {"success": False, "error": "No documents found"}

    page_limit = _get_env_int("INGESTION_TEST_MAX_PAGES")
    max_toc_entries = _get_env_int("INGESTION_TEST_MAX_TOC_ENTRIES")
    max_pages_per_chunk = _get_env_int("INGESTION_TEST_MAX_PAGES_PER_CHUNK") or 25

    extracted_docs: List[ExtractedDocument] = []
    doc_updates: List[Tuple[str, int, bool, bool]] = []
    downloaded_files: List[Tuple[Dict, Path]] = []
    summary_dict: Optional[Dict] = None
    summary_future: Optional["asyncio.Future[Dict]"] = None

    tmp_path = Path(tempfile.mkdtemp(prefix="ingestion_"))
    cleanup_tmp = True

    start_time = time.monotonic()

    try:
        _debug_log(
            f"Ingestion start session={ingestion_session_id} docs={len(document_records)}"
        )
        for doc in document_records:
            mime_type = doc.get("mime_type", "application/pdf")

            if mime_type in _URL_MIME_TYPES:
                # ── URL / YouTube document ──────────────────────────────────
                _debug_log(f"URL doc id={doc['id']} mime={mime_type}")
                try:
                    extracted = await asyncio.to_thread(_url_to_extracted_document, doc)
                except Exception as url_exc:
                    _debug_log(f"URL extraction failed doc_id={doc['id']} err={url_exc}")
                    await pg_storage.update_ingestion_document_metadata(
                        doc["id"], 0, False, False
                    )
                    continue

                extracted_docs.append(extracted)
                await pg_storage.update_ingestion_document_metadata(
                    doc["id"],
                    extracted.page_count,
                    any(p.char_count > 0 for p in extracted.pages),
                    False,  # no TOC for URL sources
                )
            else:
                # ── PDF document ───────────────────────────────────────────
                filename = doc.get("filename") or doc.get("original_filename") or f"{doc['id']}.pdf"
                dest = tmp_path / filename
                download_start = time.monotonic()
                await asyncio.to_thread(_download_document, doc["storage_url"], dest)
                download_elapsed = time.monotonic() - download_start
                _debug_log(
                    "Downloaded "
                    f"doc_id={doc['id']} size_bytes={dest.stat().st_size} "
                    f"duration={download_elapsed:.2f}s"
                )
                downloaded_files.append((doc, dest))

        summary_future = asyncio.get_running_loop().create_future()
        asyncio.create_task(
            _run_artifact_extraction(
                course_id=course_id,
                ingestion_session_id=ingestion_session_id,
                user_id=user_id,
                downloaded_files=downloaded_files,
                summary_future=summary_future,
                page_limit=page_limit,
                temp_dir=tmp_path
            )
        )
        _debug_log("Artifact extraction started")
        cleanup_tmp = False

        # Text-extract PDF documents (URL docs are already in extracted_docs)
        for doc, dest in downloaded_files:
            extract_start = time.monotonic()
            extracted = await asyncio.to_thread(
                extract_pdf,
                str(dest),
                doc_id=doc["id"],
                page_limit=page_limit,
                extract_images=False,
                extract_tables=False
            )
            extract_elapsed = time.monotonic() - extract_start
            extracted_docs.append(extracted)
            _debug_log(
                "Text extraction "
                f"doc_id={doc['id']} pages={extracted.page_count} "
                f"duration={extract_elapsed:.2f}s"
            )

        bundle = _bundle_documents(extracted_docs)
        _debug_log(
            "Summarization start "
            f"docs={len(extracted_docs)} pages={bundle.total_pages}"
        )
        summary_start = time.monotonic()
        summary = await summarize_bundle(
            bundle,
            model=model,
            max_pages_per_chunk=max_pages_per_chunk,
            max_toc_entries=max_toc_entries
        )
        summary_elapsed = time.monotonic() - summary_start
        summary_dict = summary.model_dump()
        summary_dict["artifacts_complete"] = False
        _debug_log(
            "Summarization done "
            f"sections={len(summary_dict.get('sections', []))} "
            f"duration={summary_elapsed:.2f}s"
        )

        section_records = build_section_records(
            extracted_docs,
            summary.toc,
            summary.sections,
            ingestion_session_id
        )
        await pg_storage.replace_ingestion_sections(
            ingestion_session_id,
            user_id,
            section_records
        )
        _debug_log(f"Saved sections count={len(section_records)}")

        for doc in extracted_docs:
            # URL-sourced docs have no physical path – skip fitz TOC detection
            if doc.path:
                toc_entries = detect_toc(doc.path, doc.doc_id)
                if not toc_entries:
                    pages_text = [page.text for page in doc.pages]
                    toc_entries = detect_toc_from_contents(pages_text, doc.doc_id, doc.page_count)
            else:
                toc_entries = []
            text_extracted = any(page.char_count > 0 for page in doc.pages)
            doc_updates.append((doc.doc_id, doc.page_count, text_extracted, bool(toc_entries)))

        for doc_id, page_count, text_extracted, toc_detected in doc_updates:
            await pg_storage.update_ingestion_document_metadata(
                doc_id,
                page_count,
                text_extracted,
                toc_detected
            )

        await pg_storage.save_ingestion_summary(
            ingestion_session_id,
            summary_dict
        )

        await pg_storage.update_ingestion_session_status(
            ingestion_session_id, user_id, "completed"
        )

        if summary_future and not summary_future.done():
            summary_future.set_result(summary_dict)

        _debug_log(
            f"Ingestion summary ready duration={time.monotonic() - start_time:.2f}s"
        )

        return {"success": True, "summary": summary_dict}

    except Exception as exc:
        if summary_future and not summary_future.done():
            summary_future.set_exception(exc)
        await pg_storage.update_ingestion_session_status(
            ingestion_session_id, user_id, "error", str(exc)
        )
        return {"success": False, "error": str(exc)}
    finally:
        if cleanup_tmp:
            shutil.rmtree(tmp_path, ignore_errors=True)
