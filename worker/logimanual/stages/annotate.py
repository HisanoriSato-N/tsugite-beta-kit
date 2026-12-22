"""Stage 5: annotation rendering (v4.1 spec).

Numbered circle markers — NOT red bounding boxes:
  - 赤丸 (#FF0000) 直径 36px
  - 白抜き数字 22pt 太字
  - マーカー中心 = bbox 左上 + (-20, -20)、画面端では右上にフォールバック

Also: danger overlay (黄#FFC107/黒 diagonal hatch, 50% alpha) and
PII mask (#333 rect + "[*****]").

``marker_center`` is a pure geometry helper and is unit-tested.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Optional, Tuple

try:
    from PIL import Image, ImageDraw, ImageFont  # type: ignore

    _HAVE_PIL = True
except Exception:  # pragma: no cover
    Image = ImageDraw = ImageFont = None  # type: ignore
    _HAVE_PIL = False

BBox = Tuple[int, int, int, int]

# --- v4.1 spec constants ---
MARKER_DIAMETER = 36
MARKER_RADIUS = MARKER_DIAMETER // 2
MARKER_OFFSET = 20  # bbox top-left + (-20, -20)
MARKER_COLOR = (255, 0, 0)  # #FF0000
DIGIT_COLOR = (255, 255, 255)  # white
DIGIT_PT = 22

DANGER_COLOR = (255, 193, 7)  # #FFC107
DANGER_HATCH = (0, 0, 0)  # black
DANGER_ALPHA = 128  # ~50%

MASK_COLOR = (51, 51, 51)  # #333
MASK_TEXT = "[*****]"


# --------------------------------------------------------------------------- #
# Pure geometry helper (unit-testable, no PIL required)
# --------------------------------------------------------------------------- #
def marker_center(bbox: BBox, img_w: int, img_h: int) -> Tuple[int, int]:
    """Marker center for a numbered circle, per v4.1.

    Default: bbox top-left offset by (-20, -20). If that places the marker off
    the left/top screen edge (so the 36px circle wouldn't fit), fall back to the
    top-right of the bbox, offset by (+20, -20), clamped on-screen.
    """
    x1, y1, x2, y2 = bbox
    cx = x1 - MARKER_OFFSET
    cy = y1 - MARKER_OFFSET

    # Off the top-left edge? -> fall back to top-right.
    if cx - MARKER_RADIUS < 0 or cy - MARKER_RADIUS < 0:
        cx = x2 + MARKER_OFFSET
        cy = y1 - MARKER_OFFSET

    # Final clamp so the whole circle stays on-screen.
    cx = max(MARKER_RADIUS, min(cx, img_w - MARKER_RADIUS))
    cy = max(MARKER_RADIUS, min(cy, img_h - MARKER_RADIUS))
    return (int(cx), int(cy))


# --------------------------------------------------------------------------- #
# Drawing data model
# --------------------------------------------------------------------------- #
@dataclass
class MarkerSpec:
    number: int
    bbox: BBox


@dataclass
class DangerSpec:
    bbox: BBox


@dataclass
class MaskSpec:
    bbox: BBox


# --------------------------------------------------------------------------- #
# Font loading
# --------------------------------------------------------------------------- #
_FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    # Fallbacks for environments without Noto CJK (e.g. IPAGothic on Debian).
    "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
    "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def _load_font(pt: int):
    px = int(pt * 96 / 72)  # pt -> px at 96 dpi
    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, px)
            except Exception:
                continue
    return ImageFont.load_default()


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
def _draw_marker(draw, center: Tuple[int, int], number: int, font) -> None:
    cx, cy = center
    r = MARKER_RADIUS
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=MARKER_COLOR)
    label = str(number)
    try:
        l, t, rr, b = draw.textbbox((0, 0), label, font=font)
        tw, th = rr - l, b - t
        draw.text((cx - tw / 2 - l, cy - th / 2 - t), label, font=font, fill=DIGIT_COLOR)
    except Exception:
        draw.text((cx - 6, cy - 8), label, fill=DIGIT_COLOR)


def _draw_danger(base, bbox: BBox) -> None:
    """Diagonal yellow/black hatch overlay at 50% alpha."""
    x1, y1, x2, y2 = bbox
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rectangle([x1, y1, x2, y2], fill=DANGER_COLOR + (DANGER_ALPHA,))
    step = 14
    # Diagonal black stripes for the hazard look.
    for x in range(x1 - (y2 - y1), x2, step):
        od.line([(x, y1), (x + (y2 - y1), y2)], fill=DANGER_HATCH + (DANGER_ALPHA,), width=4)
    base.alpha_composite(overlay)


def _draw_mask(draw, bbox: BBox, font) -> None:
    x1, y1, x2, y2 = bbox
    draw.rectangle([x1, y1, x2, y2], fill=MASK_COLOR)
    try:
        l, t, rr, b = draw.textbbox((0, 0), MASK_TEXT, font=font)
        tw, th = rr - l, b - t
        draw.text(
            ((x1 + x2) / 2 - tw / 2 - l, (y1 + y2) / 2 - th / 2 - t),
            MASK_TEXT,
            font=font,
            fill=DIGIT_COLOR,
        )
    except Exception:
        draw.text((x1 + 4, y1 + 4), MASK_TEXT, fill=DIGIT_COLOR)


def annotate_image(
    image_bytes: bytes,
    markers: List[MarkerSpec],
    dangers: Optional[List[DangerSpec]] = None,
    masks: Optional[List[MaskSpec]] = None,
) -> bytes:
    """Render numbered markers, danger overlays, and PII masks onto a PNG.

    Returns the annotated image as PNG bytes.
    """
    if not _HAVE_PIL:
        raise RuntimeError("Pillow not installed; cannot annotate")

    import io

    base = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    w, h = base.size

    # Danger overlays first (under markers).
    for d in dangers or []:
        _draw_danger(base, d.bbox)

    draw = ImageDraw.Draw(base)
    mask_font = _load_font(DIGIT_PT)
    for m in masks or []:
        _draw_mask(draw, m.bbox, mask_font)

    digit_font = _load_font(DIGIT_PT)
    for mk in markers:
        center = marker_center(mk.bbox, w, h)
        _draw_marker(draw, center, mk.number, digit_font)

    out = io.BytesIO()
    base.convert("RGB").save(out, format="PNG")
    return out.getvalue()
