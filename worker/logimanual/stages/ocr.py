"""Stage 4 (assist): OCR for coordinate grounding.

PaddleOCR is primary, pytesseract is the fallback (selected by OCR_ENGINE).
Returns a list of ``{"text": str, "bbox": (x1, y1, x2, y2)}``.

``match_target`` does fuzzy text matching between an LLM annotation target and
the OCR results, returning the best matching bbox or None.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Tuple

import numpy as np

from ..config import settings

BBox = Tuple[int, int, int, int]

_paddle_singleton = None


@dataclass
class OcrResult:
    text: str
    bbox: BBox  # (x1, y1, x2, y2)

    def as_dict(self) -> Dict:
        return {"text": self.text, "bbox": list(self.bbox)}


# --------------------------------------------------------------------------- #
# Engines
# --------------------------------------------------------------------------- #
def _poly_to_bbox(poly) -> BBox:
    xs = [int(p[0]) for p in poly]
    ys = [int(p[1]) for p in poly]
    return (min(xs), min(ys), max(xs), max(ys))


def _ocr_paddle(img: np.ndarray) -> List[OcrResult]:
    global _paddle_singleton
    from paddleocr import PaddleOCR  # type: ignore

    if _paddle_singleton is None:
        _paddle_singleton = PaddleOCR(use_angle_cls=True, lang="japan", show_log=False)
    raw = _paddle_singleton.ocr(img, cls=True)
    results: List[OcrResult] = []
    # raw is [[ [poly, (text, conf)], ... ]] but PaddleOCR can also return None
    # pages / malformed lines; guard each access so one bad line can't crash OCR.
    for page in raw or []:
        for line in page or []:
            try:
                poly, (text, _conf) = line[0], line[1]
            except (TypeError, ValueError, IndexError):
                continue
            text = (text or "").strip()
            if text:
                results.append(OcrResult(text=text, bbox=_poly_to_bbox(poly)))
    return results


def _ocr_tesseract(img: np.ndarray) -> List[OcrResult]:
    import pytesseract  # type: ignore
    from PIL import Image  # type: ignore

    pil = Image.fromarray(img[..., ::-1] if img.ndim == 3 else img)  # BGR->RGB
    data = pytesseract.image_to_data(
        pil, lang="jpn+eng", output_type=pytesseract.Output.DICT
    )
    results: List[OcrResult] = []
    n = len(data.get("text", []))
    for i in range(n):
        text = (data["text"][i] or "").strip()
        if not text:
            continue
        x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        results.append(OcrResult(text=text, bbox=(int(x), int(y), int(x + w), int(y + h))))
    return results


def run_ocr(img: np.ndarray, engine: Optional[str] = None) -> List[OcrResult]:
    """Run OCR with the configured engine, falling back to tesseract on failure."""
    engine = (engine or settings.ocr_engine).lower()
    if engine == "paddle":
        try:
            return _ocr_paddle(img)
        except Exception:
            return _ocr_tesseract(img)
    return _ocr_tesseract(img)


# --------------------------------------------------------------------------- #
# Fuzzy matching (pure / unit-testable)
# --------------------------------------------------------------------------- #
_QUOTE_RE = re.compile(r"[『』「」“”\"'（）()\[\]【】]")


def _normalize(s: str) -> str:
    s = _QUOTE_RE.sub("", s or "")
    return "".join(s.split()).lower()


def _similarity(a: str, b: str) -> float:
    na, nb = _normalize(a), _normalize(b)
    if not na or not nb:
        return 0.0
    if na in nb or nb in na:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


def match_target(
    target: str, ocr_results: List, threshold: float = 0.6
) -> Optional[BBox]:
    """Return the bbox of the OCR result best matching ``target`` (or None).

    ``ocr_results`` may be OcrResult objects or ``{"text","bbox"}`` dicts.
    Tolerates ``None``/empty ``ocr_results`` and ``None``/empty ``target``.
    """
    if not target or not ocr_results:
        return None
    best_score = 0.0
    best_bbox: Optional[BBox] = None
    for r in ocr_results or []:
        if isinstance(r, OcrResult):
            text, bbox = r.text, r.bbox
        elif isinstance(r, dict):
            text, bbox = r.get("text", ""), tuple(r.get("bbox") or ())
        else:
            continue
        score = _similarity(target, text)
        if score > best_score:
            best_score = score
            best_bbox = tuple(bbox) if bbox else None  # type: ignore
    if best_score >= threshold and best_bbox is not None:
        return best_bbox
    return None
