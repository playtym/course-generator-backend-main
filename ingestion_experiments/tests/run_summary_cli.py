"""Standalone summary runner for visual inspection."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from ingestion_experiments.context_formatter import format_ingestion_summary
from ingestion_experiments.extraction_models import ExtractedDocument, ExtractionBundle
from ingestion_experiments.pdf_extractor import extract_pdf
from ingestion_experiments.summary_generator import DEFAULT_MODEL, summarize_bundle


def _bundle_documents(documents: List[ExtractedDocument]) -> ExtractionBundle:
    """Aggregate extracted documents for summarization."""
    total_pages = sum(doc.page_count for doc in documents)
    total_images = sum(len(doc.images) for doc in documents)
    total_tables = sum(len(doc.tables) for doc in documents)
    return ExtractionBundle(
        documents=documents,
        total_pages=total_pages,
        total_images=total_images,
        total_tables=total_tables
    )


def _resolve_output_path(tests_dir: Path, name: str, suffix: str) -> Path:
    """Resolve output filenames for summary artifacts."""
    if name.endswith(suffix):
        return tests_dir / name
    return tests_dir / f"{name}{suffix}"


def run(
    pdf_paths: List[str],
    output_prefix: str,
    model: str,
    page_limit: Optional[int],
    max_pages_per_chunk: Optional[int],
    max_toc_entries: Optional[int]
) -> None:
    """Run summary generation for one or more PDFs and write outputs."""
    tests_dir = Path(__file__).resolve().parent
    timestamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    prefix = output_prefix or f"summary_{timestamp}"

    documents: List[ExtractedDocument] = []
    for path in pdf_paths:
        doc_id = f"{Path(path).stem}_{uuid.uuid4().hex[:8]}"
        documents.append(
            extract_pdf(
                path,
                doc_id=doc_id,
                page_limit=page_limit,
                extract_images=False,
                extract_tables=False
            )
        )

    bundle = _bundle_documents(documents)
    summary = asyncio.run(
        summarize_bundle(
            bundle,
            model=model,
            max_pages_per_chunk=max_pages_per_chunk or 25,
            max_toc_entries=max_toc_entries
        )
    )

    summary_dict = summary.model_dump()

    json_path = _resolve_output_path(tests_dir, prefix, ".json")
    text_path = _resolve_output_path(tests_dir, prefix, ".txt")

    json_path.write_text(json.dumps(summary_dict, indent=2), encoding="utf-8")
    text_path.write_text(format_ingestion_summary(summary_dict), encoding="utf-8")

    print(f"[SUMMARY] JSON: {json_path}")
    print(f"[SUMMARY] TEXT: {text_path}")
    print(f"[SUMMARY] Sections: {len(summary_dict.get('sections', []))}")


def build_parser() -> argparse.ArgumentParser:
    """CLI argument parser for the summary-only test runner."""
    parser = argparse.ArgumentParser(description="Run ingestion summary for visual inspection.")
    parser.add_argument("--pdf", action="append", required=True, help="PDF path (repeatable)")
    parser.add_argument("--output-prefix", type=str, default="", help="Output filename prefix")
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL)
    parser.add_argument("--page-limit", type=int, default=None, help="Limit pages (optional)")
    parser.add_argument("--max-pages-per-chunk", type=int, default=None)
    parser.add_argument("--max-toc-entries", type=int, default=None)
    return parser


if __name__ == "__main__":
    args = build_parser().parse_args()
    run(
        pdf_paths=args.pdf,
        output_prefix=args.output_prefix,
        model=args.model,
        page_limit=args.page_limit,
        max_pages_per_chunk=args.max_pages_per_chunk,
        max_toc_entries=args.max_toc_entries
    )
