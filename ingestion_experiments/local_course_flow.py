"""Local test flow: prompt + PDFs + clarifications -> outline + content."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from course_planning_agent import generate_course_outline
from ingestion_experiments.context_formatter import (
    format_ingestion_artifacts,
    format_ingestion_summary,
)
from ingestion_experiments.extraction_models import ExtractedDocument, ExtractionBundle
from ingestion_experiments.models import IngestionArtifact
from ingestion_experiments.pdf_extractor import extract_pdf
from ingestion_experiments.processor import _assign_sections_to_artifacts
from ingestion_experiments.section_records import build_section_records
from ingestion_experiments.summary_generator import DEFAULT_MODEL, summarize_bundle
from scoping_agent import (
    ScopingOutput,
    start_scoping,
    submit_responses,
    submit_scope_approval,
)
from sub_block_agent import generate_sub_block_with_agent


def _slugify(text: str) -> str:
    """Convert a title into a filesystem-safe slug."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    return slug[:60] or "sub_block"


def _log_stage(message: str) -> None:
    """Log a stage marker for local flow output."""
    stamp = datetime.utcnow().strftime("%H:%M:%S")
    print(f"[LOCAL_FLOW {stamp}] {message}", flush=True)


def _bundle_documents(documents: List[ExtractedDocument]) -> ExtractionBundle:
    """Aggregate extracted documents into a summary bundle."""
    total_pages = sum(doc.page_count for doc in documents)
    total_images = sum(len(doc.images) for doc in documents)
    total_tables = sum(len(doc.tables) for doc in documents)
    return ExtractionBundle(
        documents=documents,
        total_pages=total_pages,
        total_images=total_images,
        total_tables=total_tables
    )


def _save_artifacts(
    documents: List[ExtractedDocument],
    output_dir: Path
) -> List[Dict]:
    """Persist verified artifact crops locally and return ingestion artifact dicts."""
    artifacts_dir = output_dir / "artifacts"
    images_dir = artifacts_dir / "images"
    tables_dir = artifacts_dir / "tables"
    images_dir.mkdir(parents=True, exist_ok=True)
    tables_dir.mkdir(parents=True, exist_ok=True)

    artifacts: List[Dict] = []

    for doc in documents:
        for idx, image in enumerate(doc.images, start=1):
            artifact_id = str(uuid.uuid4())
            ext = image.image_format or "png"
            metadata = dict(getattr(image, "metadata", {}) or {})
            source_type = metadata.get("source_type", "image")
            filename = f"{doc.doc_id}_p{image.page_number}_{idx}_{source_type}.{ext}"
            target_dir = tables_dir if source_type == "table" else images_dir
            path = target_dir / filename
            path.write_bytes(image.data)

            artifacts.append({
                "id": artifact_id,
                "type": "image",
                "page": image.page_number,
                "bbox": image.bbox,
                "caption": getattr(image, "caption", None) or metadata.get("description"),
                "storage_url": str(path),
                "metadata": {
                    **metadata,
                    "doc_id": doc.doc_id,
                    "content_hash": image.content_hash,
                    "image_format": image.image_format
                }
            })

    return artifacts


def _extract_questions(state: Dict) -> List[str]:
    """Normalize clarification questions from scoping state."""
    questions = state.get("clarification_questions")
    if not questions:
        return []
    if hasattr(questions, "questions"):
        return list(questions.questions)
    if isinstance(questions, dict):
        return list(questions.get("questions", []))
    return []


def _get_scoping_output(state: Dict) -> ScopingOutput:
    """Normalize scoping output payload into a ScopingOutput object."""
    output = state.get("scoping_output")
    if not output:
        raise RuntimeError("Scoping output missing after approval.")
    if isinstance(output, ScopingOutput):
        return output
    if hasattr(output, "model_dump"):
        return ScopingOutput(**output.model_dump())
    if isinstance(output, dict):
        return ScopingOutput(**output)
    raise RuntimeError("Unsupported scoping output type.")


async def _generate_content(
    outline,
    scoping_output: ScopingOutput,
    ingestion_summary_text: Optional[str],
    ingestion_artifacts: List[Dict],
    ingestion_sections: List[Dict],
    output_dir: Path
) -> None:
    """Generate sub-block content locally and write markdown files."""
    content_dir = output_dir / "content"
    content_dir.mkdir(parents=True, exist_ok=True)

    questions = [c.question for c in scoping_output.user_clarifications]
    responses = [c.answer for c in scoping_output.user_clarifications]

    course_context = {
        "topic": scoping_output.topic,
        "user_level": scoping_output.current_user_level or "Not specified",
        "intent": scoping_output.intent or "Not specified",
        "is_technical": scoping_output.is_technical,
        "content_mode": scoping_output.content_mode,
        "user_responses": responses,
        "questions": questions,
        "ingestion_summary_text": ingestion_summary_text or "No ingestion summary available.",
        "ingestion_artifacts": ingestion_artifacts,
        "ingestion_artifacts_text": format_ingestion_artifacts(ingestion_artifacts),
        "ingestion_sections": ingestion_sections
    }

    _log_stage(f"Content generation start (blocks={len(outline.learning_blocks)})")
    for block in outline.learning_blocks:
        block_dir = content_dir / f"block_{block.block_number:02d}_{_slugify(block.title)}"
        block_dir.mkdir(parents=True, exist_ok=True)

        _log_stage(f"Generating block {block.block_number}: {block.title} (sub_blocks={len(block.sub_blocks)})")
        block_context = {
            "block_title": block.title,
            "block_preview": block.preview
        }

        for idx, title in enumerate(block.sub_blocks, start=1):
            _log_stage(f"Generating sub-block {block.block_number}.{idx}: {title}")
            result = await generate_sub_block_with_agent(
                sub_block_title=title,
                course_context=course_context,
                block_context=block_context
            )
            filename = block_dir / f"{idx:02d}_{_slugify(title)}.md"
            filename.write_text(result["content"], encoding="utf-8")
            _log_stage(f"Wrote {filename}")


def _write_json(path: Path, payload: Dict) -> None:
    """Serialize JSON output for local inspection."""
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def run_flow(args: argparse.Namespace) -> None:
    """Execute the local end-to-end ingestion + content flow."""
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    _log_stage(f"Output dir: {output_dir}")

    documents: List[ExtractedDocument] = []
    if args.pdf:
        for pdf_path in args.pdf:
            _log_stage(f"Extracting PDF: {pdf_path}")
            doc_id = f"{Path(pdf_path).stem}_{uuid.uuid4().hex[:8]}"
            documents.append(
                extract_pdf(
                    pdf_path,
                    doc_id=doc_id,
                    extract_images=False,
                    extract_tables=False
                )
            )
            _log_stage(f"Extracted {pdf_path} (pages={documents[-1].page_count})")

    ingestion_summary_text = None
    ingestion_artifacts: List[Dict] = []
    ingestion_sections: List[Dict] = []

    if documents:
        _log_stage("Summarization start")
        bundle = _bundle_documents(documents)
        summary = asyncio.run(summarize_bundle(bundle, model=DEFAULT_MODEL))
        summary_dict = summary.model_dump()
        ingestion_sections = build_section_records(
            documents,
            summary.toc,
            summary.sections,
            "local"
        )

        if args.include_artifacts:
            _log_stage("Artifact extraction start")
            artifact_documents: List[ExtractedDocument] = []
            for doc in documents:
                artifact_documents.append(
                    extract_pdf(
                        doc.path,
                        doc_id=doc.doc_id,
                        extract_text=False,
                        extract_images=True,
                        extract_tables=True
                    )
                )
            ingestion_artifacts = _save_artifacts(artifact_documents, output_dir)
            _assign_sections_to_artifacts(ingestion_artifacts, summary_dict.get("toc", []))
            summary_artifacts = [
                IngestionArtifact(
                    id=artifact["id"],
                    type=artifact["type"],
                    page=artifact["page"],
                    bbox=artifact.get("bbox"),
                    caption=artifact.get("caption"),
                    storage_url=artifact["storage_url"],
                    metadata=artifact.get("metadata") or {},
                    section_id=artifact.get("section_id")
                )
                for artifact in ingestion_artifacts
            ]
            summary = summary.model_copy(update={"artifacts": summary_artifacts})
            summary_dict = summary.model_dump()

        _write_json(output_dir / "ingestion_summary.json", summary_dict)
        _write_json(output_dir / "ingestion_sections.json", ingestion_sections)
        ingestion_summary_text = format_ingestion_summary(summary_dict)
        _log_stage(f"Summarization done (sections={len(summary_dict.get('sections', []))}, artifacts={len(summary_dict.get('artifacts', []))})")

    _log_stage("Scoping start")
    thread_id, result = start_scoping(args.prompt, args.time_constraint)
    if result.get("status") != "in_progress":
        _write_json(output_dir / "scoping_status.json", result)
        print(result.get("feedback", "Scoping failed"))
        return

    state = result["state"]
    answers_iter: Optional[iter] = None
    if args.answers_json:
        answers_list = json.loads(Path(args.answers_json).read_text(encoding="utf-8"))
        answers_iter = iter(answers_list)

    while not state.get("scoping_complete"):
        questions = _extract_questions(state)
        if questions:
            _log_stage(f"Clarifications requested (count={len(questions)})")
            answers = []
            for question in questions:
                if answers_iter:
                    try:
                        answers.append(next(answers_iter))
                        continue
                    except StopIteration:
                        answers_iter = None
                answers.append(input(f"{question}\n> ").strip())
            state = submit_responses(thread_id, answers)
            _log_stage("Clarifications submitted")
            continue

        if state.get("proposed_scope"):
            if args.auto_approve_scope:
                _log_stage("Scope auto-approval")
                state = submit_scope_approval(thread_id, approved=True)
            else:
                feedback = input("Approve scope? (y/n): ").strip().lower()
                approved = feedback.startswith("y")
                response = None if approved else input("Scope feedback: ").strip()
                state = submit_scope_approval(thread_id, approved=approved, feedback=response)
            continue

        break

    scoping_output = _get_scoping_output(state)
    if ingestion_summary_text:
        scoping_output = scoping_output.model_copy(
            update={"ingestion_summary": ingestion_summary_text}
        )

    _write_json(output_dir / "scoping_output.json", scoping_output.model_dump())
    _log_stage("Course planning start")

    outline = generate_course_outline(scoping_output)
    _write_json(output_dir / "course_outline.json", outline.model_dump())
    _log_stage("Course planning done")

    if not args.skip_content:
        asyncio.run(
            _generate_content(
                outline,
                scoping_output,
                ingestion_summary_text,
                ingestion_artifacts,
                ingestion_sections,
                output_dir
            )
        )


def build_parser() -> argparse.ArgumentParser:
    """CLI argument parser for local ingestion experiments."""
    parser = argparse.ArgumentParser(description="Run a local course flow without API auth.")
    parser.add_argument("--prompt", required=True, help="User course request")
    parser.add_argument("--pdf", action="append", help="Path to a PDF (repeatable)")
    parser.add_argument("--time-constraint", type=int, default=None)
    parser.add_argument("--answers-json", type=str, help="JSON file with clarification answers")
    parser.add_argument("--output-dir", type=str, default="backend/ingestion_experiments/local_output")
    parser.add_argument("--auto-approve-scope", dest="auto_approve_scope", action="store_true")
    parser.add_argument("--no-auto-approve-scope", dest="auto_approve_scope", action="store_false")
    parser.add_argument("--skip-content", action="store_true", help="Skip sub-block content generation")
    parser.add_argument("--include-artifacts", dest="include_artifacts", action="store_true")
    parser.add_argument("--no-include-artifacts", dest="include_artifacts", action="store_false")
    parser.set_defaults(auto_approve_scope=True, include_artifacts=True)
    return parser


if __name__ == "__main__":
    run_flow(build_parser().parse_args())
