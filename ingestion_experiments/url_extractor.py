"""URL and YouTube content extractor for the ingestion pipeline.

Supports:
  - YouTube videos   → transcript + title via youtube-transcript-api
  - Web pages        → clean article text via trafilatura
"""

from __future__ import annotations

import json
import re
import urllib.request
from typing import Dict, Optional


# ---------------------------------------------------------------------------
# YouTube helpers
# ---------------------------------------------------------------------------

_YOUTUBE_PATTERNS = [
    r"youtube\.com/watch",
    r"youtu\.be/",
    r"youtube\.com/embed/",
    r"youtube\.com/v/",
    r"youtube\.com/shorts/",
]
_VIDEO_ID_PATTERNS = [
    r"youtube\.com/watch\?(?:.*&)?v=([a-zA-Z0-9_-]{11})",
    r"youtu\.be/([a-zA-Z0-9_-]{11})",
    r"youtube\.com/embed/([a-zA-Z0-9_-]{11})",
    r"youtube\.com/v/([a-zA-Z0-9_-]{11})",
    r"youtube\.com/shorts/([a-zA-Z0-9_-]{11})",
]


def is_youtube_url(url: str) -> bool:
    """Return True if the URL points to a YouTube video."""
    return any(re.search(p, url, re.IGNORECASE) for p in _YOUTUBE_PATTERNS)


def _extract_video_id(url: str) -> Optional[str]:
    for pattern in _VIDEO_ID_PATTERNS:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None


def _fetch_oembed_title(video_url: str) -> str:
    """Fetch video title via YouTube oEmbed (no API key required)."""
    try:
        oembed = f"https://www.youtube.com/oembed?url={video_url}&format=json"
        req = urllib.request.Request(oembed, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
            return data.get("title", "")
    except Exception:
        return ""


def extract_youtube(url: str) -> Dict:
    """
    Extract transcript and metadata from a YouTube video.

    Returns a dict with keys: title, text, url, source_type, video_id.
    Raises ValueError if transcript is unavailable.
    """
    try:
        from youtube_transcript_api import YouTubeTranscriptApi, NoTranscriptFound, TranscriptsDisabled  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "youtube-transcript-api is required for YouTube ingestion. "
            "Install it with: pip install youtube-transcript-api"
        ) from exc

    video_id = _extract_video_id(url)
    if not video_id:
        raise ValueError(f"Could not extract video ID from URL: {url}")

    try:
        transcript_entries = YouTubeTranscriptApi.get_transcript(video_id)
    except (NoTranscriptFound, TranscriptsDisabled) as exc:
        raise ValueError(
            f"No transcript available for this YouTube video ({video_id}). "
            "The video may have captions disabled."
        ) from exc

    # Merge into readable paragraphs (group every 30 entries ≈ ~1 minute)
    chunk_size = 30
    paragraphs = []
    for i in range(0, len(transcript_entries), chunk_size):
        chunk = transcript_entries[i: i + chunk_size]
        paragraphs.append(" ".join(entry["text"] for entry in chunk))
    transcript_text = "\n\n".join(paragraphs)

    title = _fetch_oembed_title(url) or f"YouTube Video {video_id}"

    return {
        "title": title,
        "text": transcript_text,
        "url": url,
        "source_type": "youtube",
        "video_id": video_id,
    }


# ---------------------------------------------------------------------------
# Web page helpers
# ---------------------------------------------------------------------------

def extract_webpage(url: str) -> Dict:
    """
    Extract clean article text from a web page using trafilatura.

    Returns a dict with keys: title, text, url, source_type.
    Raises ValueError if no content can be extracted.
    """
    try:
        import trafilatura  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "trafilatura is required for web URL ingestion. "
            "Install it with: pip install trafilatura"
        ) from exc

    downloaded = trafilatura.fetch_url(url)
    if not downloaded:
        raise ValueError(f"Failed to fetch URL (network error or blocked): {url}")

    text = trafilatura.extract(
        downloaded,
        include_comments=False,
        include_tables=True,
        favor_precision=True,
    )
    if not text or len(text.strip()) < 100:
        raise ValueError(
            f"No meaningful content could be extracted from URL: {url}. "
            "The page may be behind a login, paywall, or is mostly JavaScript."
        )

    # Get metadata for title
    metadata = trafilatura.extract_metadata(downloaded)
    title = (metadata.title if metadata and metadata.title else None) or url

    return {
        "title": title,
        "text": text.strip(),
        "url": url,
        "source_type": "web",
    }


# ---------------------------------------------------------------------------
# Unified entry point
# ---------------------------------------------------------------------------

def extract_url(url: str) -> Dict:
    """
    Auto-detect and extract content from a URL.

    Returns:
        dict with keys: title, text, url, source_type, and optionally video_id.
    Raises:
        ValueError on extraction failure.
        ImportError if required package is not installed.
    """
    url = url.strip()
    if is_youtube_url(url):
        return extract_youtube(url)
    return extract_webpage(url)
