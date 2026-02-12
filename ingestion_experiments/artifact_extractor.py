"""YOLOv8 DocLayNet artifact extraction with LLM verification.

Pipeline:
1) Render PDF pages to RGB images.
2) Detect candidate regions with YOLOv8 DocLayNet.
3) Verify candidates with a vision-capable LLM (page + crop).
4) Emit ExtractedImage items (PNG bytes) with captions + metadata.

Required env var:
- INGESTION_OPENROUTER_API_KEY (or OPENROUTER_API_KEY)

Configuration constants are defined at the top of this module.
"""

from __future__ import annotations

import base64
import hashlib
import importlib
import inspect
import io
import logging
import os
import pkgutil
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import fitz  # PyMuPDF
import requests

from ingestion_experiments.extraction_models import ExtractedImage

logger = logging.getLogger(__name__)

WEIGHTS_URL = "https://huggingface.co/hantian/yolo-doclaynet/resolve/main/yolov8n-doclaynet.pt"
VERIFY_MODEL = "google/gemini-2.5-flash-lite"
ARTIFACT_BATCH_SIZE = 10
ARTIFACT_TIMEOUT = 300
YOLO_CONFIDENCE = 0.25
YOLO_DPI = 200
YOLO_TABLE_LABELS = {"table"}
YOLO_IMAGE_LABELS = {"figure", "picture", "image"}
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"

_YOLO_MODEL = None
_YOLO_MODEL_PATH: Optional[Path] = None
_SAFE_GLOBALS: Optional[List[type]] = None


@dataclass
class PageRender:
    """Rendered page plus scale needed to map pixel coords back to PDF coords."""
    page_number: int
    image: Any
    scale_x: float
    scale_y: float
    width: int
    height: int


@dataclass
class CropCandidate:
    """YOLO candidate crop with both pixel and PDF-space coordinates."""
    crop: Any
    page_number: int
    yolo_label: str
    yolo_confidence: float
    bbox_pdf: Optional[List[float]]
    bbox_pixels: List[int]
    page_image: Any


@dataclass
class VerifiedCrop:
    """LLM-confirmed candidate with a normalized label and description."""
    index: int
    label: str
    description: str


def _hash_bytes(data: bytes) -> str:
    """Hash bytes for deduping/metadata."""
    return hashlib.sha256(data).hexdigest()


def _allow_unsafe_torch_load() -> bool:
    """Allow torch.load(weights_only=False) for trusted weights only."""
    value = os.getenv("INGESTION_ALLOW_UNSAFE_TORCH_LOAD", "").strip().lower()
    return value in {"1", "true", "yes", "y", "on"}


def _get_safe_globals() -> List[type]:
    """Gather safe globals for torch.load when loading Ultralytics weights."""
    global _SAFE_GLOBALS
    if _SAFE_GLOBALS is not None:
        return _SAFE_GLOBALS

    safe: List[type] = []
    try:
        import torch.nn as nn
        safe.extend([
            nn.Sequential,
            nn.ModuleList,
            nn.ModuleDict,
            nn.Conv2d,
            nn.BatchNorm2d,
            nn.SiLU,
            nn.Upsample,
            nn.MaxPool2d,
            nn.BCEWithLogitsLoss
        ])
    except Exception:
        pass

    try:
        import ultralytics
        for _, modname, _ in pkgutil.walk_packages(ultralytics.__path__, ultralytics.__name__ + "."):
            try:
                module = importlib.import_module(modname)
            except Exception:
                continue
            for _, obj in inspect.getmembers(module, inspect.isclass):
                if obj.__module__.startswith("ultralytics."):
                    safe.append(obj)
    except Exception:
        pass

    seen = set()
    deduped: List[type] = []
    for obj in safe:
        if obj not in seen:
            deduped.append(obj)
            seen.add(obj)

    _SAFE_GLOBALS = deduped
    return _SAFE_GLOBALS


def _ensure_weights(weights_path: Path, weights_url: str) -> Path:
    """Ensure YOLO weights exist locally or download them."""
    if weights_path.exists():
        return weights_path

    weights_path.parent.mkdir(parents=True, exist_ok=True)
    logger.info("Downloading YOLO weights from %s", weights_url)
    try:
        response = requests.get(weights_url, stream=True, timeout=60)
        response.raise_for_status()
        with weights_path.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    handle.write(chunk)
        return weights_path
    except Exception as exc:
        raise RuntimeError(
            f"Unable to download YOLO weights from {weights_url}. "
            f"Please manually download and place at {weights_path}. ({exc})"
        ) from exc


def _load_yolo_model(weights_path: Path):
    """Load and cache the YOLO model for reuse."""
    global _YOLO_MODEL, _YOLO_MODEL_PATH
    if _YOLO_MODEL is None or _YOLO_MODEL_PATH != weights_path:
        # PyTorch 2.6+ defaults to weights_only=True, so allowlist the YOLO model class.
        from ultralytics import YOLO
        try:
            import torch
        except Exception:
            _YOLO_MODEL = YOLO(str(weights_path))
        else:
            if _allow_unsafe_torch_load():
                original_load = torch.load

                def _load_with_weights_only_false(*args, **kwargs):
                    kwargs.setdefault("weights_only", False)
                    return original_load(*args, **kwargs)

                try:
                    torch.load = _load_with_weights_only_false
                    _YOLO_MODEL = YOLO(str(weights_path))
                finally:
                    torch.load = original_load
            else:
                safe_globals = _get_safe_globals()
                if hasattr(torch, "serialization") and hasattr(torch.serialization, "safe_globals") and safe_globals:
                    with torch.serialization.safe_globals(safe_globals):
                        _YOLO_MODEL = YOLO(str(weights_path))
                else:
                    _YOLO_MODEL = YOLO(str(weights_path))

        _YOLO_MODEL_PATH = weights_path
    return _YOLO_MODEL


def _render_pdf_pages(
    pdf_path: Path,
    dpi: int,
    page_limit: Optional[int]
) -> List[PageRender]:
    """Render PDF pages to PIL images and capture scale for bbox conversion."""
    from PIL import Image

    pages: List[PageRender] = []
    with fitz.open(pdf_path) as pdf:
        page_count = pdf.page_count
        if page_limit:
            page_count = min(page_count, page_limit)
        for page_index in range(page_count):
            page = pdf[page_index]
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            image = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
            scale_x = pix.width / page.rect.width if page.rect.width else 1.0
            scale_y = pix.height / page.rect.height if page.rect.height else 1.0
            pages.append(
                PageRender(
                    page_number=page_index + 1,
                    image=image,
                    scale_x=scale_x,
                    scale_y=scale_y,
                    width=pix.width,
                    height=pix.height
                )
            )
    return pages


def _collect_candidates(
    model,
    pages: List[PageRender],
    class_ids: Set[int],
    confidence: float,
    label_by_id: Dict[int, str]
) -> List[CropCandidate]:
    """Run YOLO on rendered pages and build crop candidates."""
    candidates: List[CropCandidate] = []
    for page in pages:
        results = model.predict(page.image, conf=confidence, verbose=False, save=False)
        if not results:
            continue
        result = results[0]
        for box in result.boxes:
            cls_id = int(box.cls[0])
            if cls_id not in class_ids:
                continue
            xyxy = box.xyxy[0].tolist()
            x1, y1, x2, y2 = map(int, xyxy)
            x1 = max(0, x1)
            y1 = max(0, y1)
            x2 = min(page.width, x2)
            y2 = min(page.height, y2)
            if x2 <= x1 or y2 <= y1:
                continue

            bbox_pdf = None
            if page.scale_x > 0 and page.scale_y > 0:
                bbox_pdf = [
                    x1 / page.scale_x,
                    y1 / page.scale_y,
                    x2 / page.scale_x,
                    y2 / page.scale_y
                ]

            yolo_confidence = 0.0
            if hasattr(box, "conf") and box.conf is not None:
                try:
                    yolo_confidence = float(box.conf[0])
                except Exception:
                    yolo_confidence = 0.0

            candidates.append(
                CropCandidate(
                    crop=page.image.crop((x1, y1, x2, y2)),
                    page_number=page.page_number,
                    yolo_label=label_by_id.get(cls_id, "unknown"),
                    yolo_confidence=yolo_confidence,
                    bbox_pdf=bbox_pdf,
                    bbox_pixels=[x1, y1, x2, y2],
                    page_image=page.image
                )
            )
    return candidates


def _encode_image_to_base64(image: Any) -> str:
    """Convert a PIL image to base64 PNG string."""
    buffered = io.BytesIO()
    image.save(buffered, format="PNG")
    return base64.b64encode(buffered.getvalue()).decode("utf-8")


def _parse_llm_line(line: str) -> Optional[Tuple[int, str, str]]:
    """Parse a single LLM response line into (index, label, description)."""
    if "|" not in line:
        return None
    left, right = line.split("|", 1)
    match = re.match(r"\s*(\d+)\s*[:\.\)]\s*([A-Za-z/]+)", left.strip())
    if not match:
        return None
    index = int(match.group(1))
    raw_label = match.group(2).upper()
    label_token = re.split(r"[\/\s]+", raw_label)[0]
    if label_token in {"FIGURE", "PICTURE"}:
        label_token = "IMAGE"
    if label_token not in {"TABLE", "IMAGE", "NEITHER"}:
        return None
    description = right.strip().strip('"').strip()
    if not description:
        return None
    return index, label_token, description


def _verify_crops_with_llm(
    crops: List[CropCandidate],
    allowed_types: Set[str],
    model_name: str,
    api_key: str,
    batch_size: int,
    timeout_s: int
) -> List[VerifiedCrop]:
    """Verify YOLO crops with an LLM, expecting 'N: TYPE | DESCRIPTION' per item."""
    if not crops:
        return []

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }

    verified: List[VerifiedCrop] = []
    session = requests.Session()
    total_batches = (len(crops) + batch_size - 1) // batch_size

    for batch_start in range(0, len(crops), batch_size):
        batch = crops[batch_start:batch_start + batch_size]
        prompt = (
            "I'm sending you {count} items. For each item, I provide:\n"
            "- The full PDF page (for context)\n"
            "- The cropped region from that page\n\n"
            "For each item (1 to {count}), tell me:\n"
            "1. Is the cropped region a TABLE, IMAGE/FIGURE, or NEITHER?\n"
            "2. A brief description (1 sentence) of what it shows.\n\n"
            "Reply in this EXACT format for each item:\n"
            "1: TYPE | DESCRIPTION\n"
            "2: TYPE | DESCRIPTION\n"
            "...\n"
        ).format(count=len(batch))

        content = [{"type": "text", "text": prompt}]
        for idx, crop in enumerate(batch, start=1):
            content.append(
                {
                    "type": "text",
                    "text": f"\n--- Item {idx} (page {crop.page_number}) - Page then Crop ---"
                }
            )
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{_encode_image_to_base64(crop.page_image)}"}
                }
            )
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{_encode_image_to_base64(crop.crop)}"}
                }
            )

        payload = {
            "model": model_name,
            "messages": [{"role": "user", "content": content}],
            "temperature": 0.0
        }

        try:
            response = session.post(
                OPENROUTER_API_URL,
                headers=headers,
                json=payload,
                timeout=timeout_s
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            logger.warning("LLM verification request failed: %s", exc)
            continue

        data = response.json()
        message = data.get("choices", [{}])[0].get("message", {})
        llm_text = message.get("content", "") or ""

        for line in llm_text.splitlines():
            parsed = _parse_llm_line(line.strip())
            if not parsed:
                continue
            index, label, description = parsed
            if label not in allowed_types:
                continue
            global_index = batch_start + index - 1
            if global_index < 0 or global_index >= len(crops):
                continue
            verified.append(
                VerifiedCrop(
                    index=global_index,
                    label=label,
                    description=description
                )
            )

        logger.info(
            "LLM verification batch %s/%s complete (confirmed=%s)",
            (batch_start // batch_size) + 1,
            total_batches,
            len(verified)
        )

    return verified


def extract_artifacts(
    path: str,
    doc_id: str,
    page_limit: Optional[int],
    extract_images: bool,
    extract_tables: bool
) -> List[ExtractedImage]:
    """Extract verified table/figure crops from a PDF as ExtractedImage entries."""
    if not extract_images and not extract_tables:
        return []

    weights_path = Path(__file__).resolve().parent / "models" / "yolov8n-doclaynet.pt"
    confidence = YOLO_CONFIDENCE
    dpi = YOLO_DPI
    batch_size = ARTIFACT_BATCH_SIZE
    timeout_s = ARTIFACT_TIMEOUT

    table_labels = YOLO_TABLE_LABELS
    image_labels = YOLO_IMAGE_LABELS
    target_labels: Set[str] = set()
    if extract_tables:
        target_labels |= table_labels
    if extract_images:
        target_labels |= image_labels

    if not target_labels:
        return []

    model_name = VERIFY_MODEL
    api_key = os.getenv("INGESTION_OPENROUTER_API_KEY") or os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY not configured for artifact verification.")

    weights_path = _ensure_weights(weights_path, WEIGHTS_URL)
    model = _load_yolo_model(weights_path)
    model_names = model.names or {}
    if isinstance(model_names, list):
        label_by_id = {idx: str(name).lower() for idx, name in enumerate(model_names)}
    else:
        label_by_id = {int(cid): str(name).lower() for cid, name in model_names.items()}

    class_ids = {
        cid
        for cid, name in label_by_id.items()
        if name in target_labels
    }
    if not class_ids:
        raise RuntimeError(
            f"No matching classes found in YOLO model for {sorted(target_labels)}."
        )

    pages = _render_pdf_pages(Path(path), dpi=dpi, page_limit=page_limit)
    candidates = _collect_candidates(model, pages, class_ids, confidence, label_by_id)
    if not candidates:
        return []

    allowed_types: Set[str] = set()
    if extract_tables:
        allowed_types.add("TABLE")
    if extract_images:
        allowed_types.add("IMAGE")

    verified = _verify_crops_with_llm(
        candidates,
        allowed_types=allowed_types,
        model_name=model_name,
        api_key=api_key,
        batch_size=batch_size,
        timeout_s=timeout_s
    )

    extracted: List[ExtractedImage] = []
    for entry in verified:
        candidate = candidates[entry.index]
        image_bytes = _image_to_png_bytes(candidate.crop)
        classification = entry.label
        source_type = "table" if classification == "TABLE" else "figure"

        metadata: Dict[str, Any] = {
            "doc_id": doc_id,
            "source_type": source_type,
            "yolo_label": candidate.yolo_label,
            "yolo_confidence": candidate.yolo_confidence,
            "llm_label": classification.lower(),
            "description": entry.description,
            "render_dpi": dpi,
            "pixel_bbox": candidate.bbox_pixels
        }

        extracted.append(
            ExtractedImage(
                id=str(uuid.uuid4()),
                doc_id=doc_id,
                page_number=candidate.page_number,
                bbox=candidate.bbox_pdf,
                width=candidate.crop.width,
                height=candidate.crop.height,
                image_format="png",
                content_hash=_hash_bytes(image_bytes),
                data=image_bytes,
                caption=entry.description,
                metadata=metadata
            )
        )

    return extracted


def _image_to_png_bytes(image: Any) -> bytes:
    """Serialize a PIL image into PNG bytes."""
    buffered = io.BytesIO()
    image.save(buffered, format="PNG")
    return buffered.getvalue()
