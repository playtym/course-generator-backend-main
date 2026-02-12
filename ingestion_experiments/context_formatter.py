"""Formatting helpers for ingestion summaries and artifacts."""

from typing import Dict, List


def format_ingestion_summary(summary: Dict) -> str:
    """Format ingestion summary into a prompt-ready string."""
    if not summary:
        return "No ingestion summary available."

    lines: List[str] = []
    overall = summary.get("overall_summary")
    if overall:
        lines.append("OVERALL SUMMARY:")
        lines.append(overall)
        lines.append("")

    toc = summary.get("toc", [])
    if toc:
        lines.append("TABLE OF CONTENTS:")
        for entry in toc:
            title = entry.get("title", "Untitled")
            level = entry.get("level", 1)
            page_range = entry.get("page_range")
            page_text = f" pages {page_range[0]}-{page_range[1]}" if page_range else ""
            lines.append(f"- L{level}: {title}{page_text}")
        lines.append("")

    sections = summary.get("sections", [])
    if sections:
        lines.append("SECTION SUMMARIES:")
        for section in sections:
            title = section.get("title", "Untitled")
            summary_text = section.get("summary", "")
            key_points = section.get("key_points", [])
            sources = section.get("sources", [])
            lines.append(f"- {title}:")
            if summary_text:
                lines.append(f"  Summary: {summary_text}")
            if key_points:
                lines.append(f"  Key Points: {', '.join(key_points)}")
            if sources:
                lines.append(f"  Sources: {', '.join(sources)}")
        lines.append("")

    artifacts = summary.get("artifacts", [])
    if artifacts:
        lines.append("ARTIFACTS:")
        for artifact in artifacts:
            art_type = artifact.get("type", "unknown")
            caption = artifact.get("caption", "")
            page = artifact.get("page")
            url = artifact.get("storage_url")
            section_id = artifact.get("section_id")
            meta = artifact.get("metadata", {}) or {}
            meta_summary = {}
            source_type = meta.get("source_type")
            if source_type:
                meta_summary["source_type"] = source_type
            if meta.get("rows") is not None:
                meta_summary["rows"] = meta.get("rows")
            if meta.get("columns") is not None:
                meta_summary["columns"] = meta.get("columns")
            if meta.get("table_markdown"):
                meta_summary["table_markdown"] = meta.get("table_markdown")
            if meta.get("image_format"):
                meta_summary["image_format"] = meta.get("image_format")
            meta_bits = []
            if section_id:
                meta_bits.append(f"section={section_id}")
            if page:
                meta_bits.append(f"page={page}")
            if meta_bits:
                meta_text = " (" + ", ".join(meta_bits) + ")"
            else:
                meta_text = ""
            label = f"{art_type}{meta_text}"
            line = f"- {label}"
            if caption:
                line += f": {caption}"
            if url:
                line += f" | {url}"
            if meta_summary:
                line += f" | meta={meta_summary}"
            lines.append(line)
        lines.append("")

    return "\n".join(lines).strip()


def format_ingestion_artifacts(artifacts: List[Dict]) -> str:
    """Format ingestion artifacts into a prompt-friendly list."""
    if not artifacts:
        return "No ingestion artifacts available."

    lines: List[str] = []
    for artifact in artifacts:
        artifact_id = artifact.get("id", "unknown")
        art_type = artifact.get("type") or artifact.get("artifact_type", "unknown")
        page = artifact.get("page") or artifact.get("page_number")
        caption = artifact.get("caption", "")
        url = artifact.get("storage_url", "")
        meta = artifact.get("metadata", {}) or {}

        meta_summary = {}
        source_type = meta.get("source_type")
        if source_type:
            meta_summary["source_type"] = source_type
        if meta.get("rows") is not None:
            meta_summary["rows"] = meta.get("rows")
        if meta.get("columns") is not None:
            meta_summary["columns"] = meta.get("columns")
        if meta.get("table_markdown"):
            meta_summary["table_markdown"] = meta.get("table_markdown")
        if meta.get("image_format"):
            meta_summary["image_format"] = meta.get("image_format")

        details = [f"id={artifact_id}", f"type={art_type}"]
        if page:
            details.append(f"page={page}")
        if caption:
            details.append(f"caption={caption}")
        if url:
            details.append(f"url={url}")
        if meta_summary:
            details.append(f"meta={meta_summary}")

        lines.append("- " + " | ".join(details))

    return "\n".join(lines).strip()
