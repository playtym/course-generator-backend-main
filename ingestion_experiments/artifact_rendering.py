"""Helpers for rendering ingestion artifacts into markdown."""

from __future__ import annotations

from typing import Dict, List, Optional


def _normalize_cell(value: Optional[str]) -> str:
    if value is None:
        return ""
    return str(value).replace("|", "\\|").strip()


def table_to_markdown(data: List[List[Optional[str]]]) -> str:
    """Convert table data to markdown."""
    if not data:
        return ""

    rows = [[_normalize_cell(cell) for cell in row] for row in data]
    max_cols = max((len(row) for row in rows), default=0)
    if max_cols == 0:
        return ""

    padded_rows = [row + [""] * (max_cols - len(row)) for row in rows]
    header = padded_rows[0]

    if all(not cell for cell in header):
        header = [f"Column {idx + 1}" for idx in range(max_cols)]
        body = padded_rows
    else:
        body = padded_rows[1:] if len(padded_rows) > 1 else []

    header_line = "| " + " | ".join(header) + " |"
    separator_line = "| " + " | ".join(["---"] * max_cols) + " |"
    body_lines = ["| " + " | ".join(row) + " |" for row in body]

    return "\n".join([header_line, separator_line, *body_lines]).strip()


def build_artifact_markdown(artifact: Dict) -> str:
    """Render an artifact (image/table) into markdown."""
    artifact_type = artifact.get("type") or artifact.get("artifact_type")
    caption = artifact.get("caption") or ""
    url = artifact.get("storage_url") or ""
    metadata = artifact.get("metadata") or {}

    if artifact_type == "image":
        source_type = metadata.get("source_type")
        alt_text = caption
        if not alt_text:
            alt_text = "Extracted table" if source_type == "table" else "Ingestion image"
        markdown = f"![{alt_text}]({url})" if url else ""
        if caption:
            markdown = f"{markdown}\n\n*{caption}*".strip()
        return markdown.strip()

    if artifact_type == "table":
        table_markdown = metadata.get("table_markdown")
        if not table_markdown and metadata.get("data"):
            table_markdown = table_to_markdown(metadata.get("data", []))
        if caption:
            return f"{caption}\n\n{table_markdown}".strip()
        return (table_markdown or "").strip()

    return ""


def apply_artifact_markers(
    content: str,
    artifact_plan: List[Dict],
    artifacts_by_id: Dict[str, Dict]
) -> str:
    """Replace artifact markers in content with rendered markdown."""
    updated = content
    for entry in artifact_plan:
        marker = entry.get("placement_marker")
        artifact_id = entry.get("artifact_id")
        if not marker or not artifact_id:
            continue
        artifact = artifacts_by_id.get(artifact_id)
        markdown = build_artifact_markdown(artifact) if artifact else ""
        updated = updated.replace(f"[[{marker}]]", markdown)

    return updated
