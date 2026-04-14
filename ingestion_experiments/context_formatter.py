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


def format_ingestion_sections(sections: List[Dict], max_chars_per_section: int = 1500) -> str:
    """
    Format DB ingestion sections (from get_latest_ingestion_sections_for_course)
    into a concise prompt-ready RAG context block.

    Each section includes its LLM-generated summary, key points, and a truncated
    excerpt of the raw full_text so sub-block agents can ground their writing in
    the actual uploaded material.

    Args:
        sections: List of section dicts returned by pg_storage.get_latest_ingestion_sections_for_course
        max_chars_per_section: Maximum characters to include from full_text per section

    Returns:
        Formatted string ready to append to an LLM prompt
    """
    if not sections:
        return ""

    lines: List[str] = ["REFERENCE MATERIAL FROM UPLOADED DOCUMENTS:"]
    lines.append("(Use this as authoritative source material. Ground your explanations in this content.)")
    lines.append("")

    for section in sections:
        title = section.get("title", "Untitled")
        level = section.get("level", 1)
        page_start = section.get("page_start")
        page_end = section.get("page_end")
        summary = section.get("summary", "")
        key_points = section.get("key_points") or []
        full_text = section.get("full_text", "") or ""

        # Header with page range
        page_info = ""
        if page_start is not None and page_end is not None:
            page_info = f" (pp. {page_start}–{page_end})"
        lines.append(f"{'#' * level} {title}{page_info}")

        if summary:
            lines.append(f"Summary: {summary}")

        if key_points:
            if isinstance(key_points, list):
                lines.append("Key points: " + "; ".join(str(p) for p in key_points))
            else:
                lines.append(f"Key points: {key_points}")

        if full_text:
            excerpt = full_text[:max_chars_per_section].strip()
            if len(full_text) > max_chars_per_section:
                excerpt += " [...]"
            lines.append("Excerpt:")
            lines.append(excerpt)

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
