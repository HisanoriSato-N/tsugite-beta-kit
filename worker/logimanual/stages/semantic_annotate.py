"""Semantic annotation renderer (Manus reference port).

Annotations are described SEMANTICALLY — by element ``type`` and a ``position``
*label* — and this renderer computes the pixel positions. No pixel coordinates
ever come from the LLM. This mirrors the proven Manus reference pipeline that
produced high-quality illustrated manuals.

Element types (visuals replicated faithfully from the reference):
  - ``step_number``    : red circle, white outline, white number.
  - ``callout``        : white box, red border, multi-line text (★ lines red).
  - ``arrow``          : red arrow (down/up/right).
  - ``highlight_circle``: outline-only circle.
  - ``label``          : colored text in a white box with colored outline.

Drawing uses an RGBA overlay composited onto the base image (so boxes can be
slightly translucent), exactly like the reference:
``Image.new RGBA → ImageDraw → alpha_composite → convert RGB``.

The pure geometry resolvers (``resolve_box_position`` / ``resolve_point``) are
dependency-light and unit-tested without PIL.
"""
from __future__ import annotations

import io
from typing import Dict, List, Optional, Sequence, Tuple

try:
    from PIL import Image, ImageDraw, ImageFont  # type: ignore

    _HAVE_PIL = True
except Exception:  # pragma: no cover
    Image = ImageDraw = ImageFont = None  # type: ignore
    _HAVE_PIL = False


RGB = Tuple[int, int, int]
Point = Tuple[int, int]

# --- reference visual constants ---
RED: RGB = (220, 30, 30)
DARK_GRAY: RGB = (50, 50, 50)
WHITE: RGB = (255, 255, 255)

STEP_NUMBER_FONT_PX = 32
CALLOUT_FONT_PX = 26
LABEL_FONT_PX = 36

ARROW_LENGTH = 80
ARROW_HEAD = 25
ARROW_WIDTH = 4

CALLOUT_PADDING = 12
CALLOUT_BORDER = 3
CALLOUT_BOX_ALPHA = 235  # slightly translucent white box (RGBA overlay)


# --------------------------------------------------------------------------- #
# Font loading (CJK fallback chain, sizes in PX not PT)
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


def _load_font(px: int):
    """Load a CJK-capable font at the given pixel size."""
    import os

    for path in _FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, px)
            except Exception:
                continue
    return ImageFont.load_default()


# --------------------------------------------------------------------------- #
# Pure geometry resolvers (no PIL required — unit-tested)
# --------------------------------------------------------------------------- #
def resolve_box_position(
    position: Optional[str], box_w: int, box_h: int, img_w: int, img_h: int
) -> Point:
    """Top-left (x, y) for a box of ``box_w × box_h`` at a semantic ``position``.

    Unknown / None positions fall back to ``top_left``. Results are clamped so
    the box stays on-screen.
    """
    m = 15  # screen margin
    cx = (img_w - box_w) // 2
    cy = (img_h - box_h) // 2
    right = img_w - box_w - m
    bottom = img_h - box_h - m

    table = {
        "top_left": (m, m),
        "top_center": (cx, m),
        "top_right": (right, m),
        "center_left": (m, cy),
        "center": (cx, cy),
        "center_right": (right, cy),
        "bottom_left": (m, bottom),
        "bottom_center": (cx, bottom),
        "bottom_right": (right, bottom),
        # reference-specific callout anchors
        "top_left_callout": (100, 15),
        "center_top": (cx, img_h // 3),
        "center_bottom": (cx, (2 * img_h) // 3),
        "top_center_arrow": (cx, img_h // 4),
    }
    x, y = table.get((position or "").strip(), table["top_left"])
    # clamp on-screen
    x = max(0, min(int(x), max(0, img_w - box_w)))
    y = max(0, min(int(y), max(0, img_h - box_h)))
    return (x, y)


def resolve_point(position: Optional[str], img_w: int, img_h: int) -> Point:
    """A semantic ``position`` resolved to an (x, y) anchor point.

    Used for step-number circle centers, arrow/highlight anchors, etc. Unknown
    positions fall back to ``center``.
    """
    cx, cy = img_w // 2, img_h // 2
    table = {
        "top_left": (50, 50),
        "top_center": (cx, 50),
        "top_right": (img_w - 50, 50),
        "center_left": (50, cy),
        "center": (cx, cy),
        "center_right": (img_w - 50, cy),
        "bottom_left": (50, img_h - 50),
        "bottom_center": (cx, img_h - 50),
        "bottom_right": (img_w - 50, img_h - 50),
        "top_left_callout": (100, 15),
        "center_top": (cx, img_h // 3),
        "center_bottom": (cx, (2 * img_h) // 3),
        "top_center_arrow": (cx, img_h // 4),
    }
    return table.get((position or "").strip(), (cx, cy))


def _as_rgb(color, default: RGB = RED) -> RGB:
    """Coerce a list/tuple of 3 ints into an RGB tuple; default on bad input."""
    if color is None:
        return default
    try:
        seq: Sequence = color
        r, g, b = int(seq[0]), int(seq[1]), int(seq[2])
        return (r, g, b)
    except Exception:
        return default


# --------------------------------------------------------------------------- #
# Element drawing (onto an RGBA overlay)
# --------------------------------------------------------------------------- #
def _text_size(draw, text: str, font) -> Tuple[int, int]:
    try:
        l, t, r, b = draw.textbbox((0, 0), text, font=font)
        return (r - l, b - t)
    except Exception:
        return (len(text) * 8, 14)


def _draw_step_number(draw, el: Dict, img_w: int, img_h: int) -> None:
    number = str(el.get("number", el.get("text", "")))
    radius = 35 if len(number) <= 2 else 50
    cx, cy = resolve_point(el.get("position") or "top_left", img_w, img_h)
    # keep circle on-screen
    cx = max(radius, min(cx, img_w - radius))
    cy = max(radius, min(cy, img_h - radius))
    color = _as_rgb(el.get("color"), RED)
    draw.ellipse(
        [cx - radius, cy - radius, cx + radius, cy + radius],
        fill=color + (255,),
        outline=WHITE + (255,),
        width=3,
    )
    font = _load_font(STEP_NUMBER_FONT_PX)
    tw, th = _text_size(draw, number, font)
    try:
        l, t, _, _ = draw.textbbox((0, 0), number, font=font)
    except Exception:
        l = t = 0
    draw.text((cx - tw / 2 - l, cy - th / 2 - t), number, font=font, fill=WHITE + (255,))


def _draw_callout(draw, el: Dict, img_w: int, img_h: int) -> None:
    text = str(el.get("text", "") or "")
    if not text:
        return
    lines = text.split("\n")
    font = _load_font(CALLOUT_FONT_PX)
    color = _as_rgb(el.get("color"), RED)

    sizes = [_text_size(draw, ln or " ", font) for ln in lines]
    line_h = max((h for _, h in sizes), default=CALLOUT_FONT_PX) + 6
    box_w = max((w for w, _ in sizes), default=0) + 2 * CALLOUT_PADDING
    box_h = line_h * len(lines) + 2 * CALLOUT_PADDING

    x, y = resolve_box_position(el.get("position") or "top_right", box_w, box_h, img_w, img_h)
    draw.rectangle(
        [x, y, x + box_w, y + box_h],
        fill=WHITE + (CALLOUT_BOX_ALPHA,),
        outline=color + (255,),
        width=CALLOUT_BORDER,
    )
    ty = y + CALLOUT_PADDING
    for ln in lines:
        line_color = color if "★" in ln else DARK_GRAY
        draw.text((x + CALLOUT_PADDING, ty), ln, font=font, fill=line_color + (255,))
        ty += line_h


def _draw_arrow(draw, el: Dict, img_w: int, img_h: int) -> None:
    direction = (el.get("direction") or "down").strip()
    color = _as_rgb(el.get("color"), RED)
    ax, ay = resolve_point(el.get("position") or "center", img_w, img_h)
    L = ARROW_LENGTH
    hd = ARROW_HEAD

    # tail -> head; the head points toward the action.
    if direction == "up":
        start = (ax, ay + L)
        end = (ax, ay)
        head = [(end[0] - hd // 2, end[1] + hd), (end[0] + hd // 2, end[1] + hd), end]
    elif direction == "right":
        start = (ax - L, ay)
        end = (ax, ay)
        head = [(end[0] - hd, end[1] - hd // 2), (end[0] - hd, end[1] + hd // 2), end]
    else:  # down (default)
        start = (ax, ay - L)
        end = (ax, ay)
        head = [(end[0] - hd // 2, end[1] - hd), (end[0] + hd // 2, end[1] - hd), end]

    draw.line([start, end], fill=color + (255,), width=ARROW_WIDTH)
    draw.polygon(head, fill=color + (255,))


def _draw_highlight_circle(draw, el: Dict, img_w: int, img_h: int) -> None:
    color = _as_rgb(el.get("color"), RED)
    cx, cy = resolve_point(el.get("position") or "center", img_w, img_h)
    radius = min(img_w, img_h) // 4
    draw.ellipse(
        [cx - radius, cy - radius, cx + radius, cy + radius],
        outline=color + (255,),
        width=4,
    )


def _draw_label(draw, el: Dict, img_w: int, img_h: int) -> None:
    text = str(el.get("text", "") or "")
    if not text:
        return
    color = _as_rgb(el.get("color"), RED)
    font = _load_font(LABEL_FONT_PX)
    tw, th = _text_size(draw, text, font)
    pad = 10
    box_w = tw + 2 * pad
    box_h = th + 2 * pad
    position = el.get("position") or "top_center"

    # Reference label anchor points (y for top/bottom), x centered.
    cx = (img_w - box_w) // 2
    if position == "bottom_center":
        y = img_h - th - 100
    elif position == "center":
        y = (img_h - box_h) // 2
    else:  # top_center default
        y = 100
    x = max(0, min(cx, img_w - box_w))
    y = max(0, min(int(y), img_h - box_h))

    draw.rectangle(
        [x, y, x + box_w, y + box_h],
        fill=WHITE + (CALLOUT_BOX_ALPHA,),
        outline=color + (255,),
        width=3,
    )
    try:
        l, t, _, _ = draw.textbbox((0, 0), text, font=font)
    except Exception:
        l = t = 0
    draw.text((x + pad - l, y + pad - t), text, font=font, fill=color + (255,))


_DRAWERS = {
    "step_number": _draw_step_number,
    "callout": _draw_callout,
    "arrow": _draw_arrow,
    "highlight_circle": _draw_highlight_circle,
    "label": _draw_label,
}


# --------------------------------------------------------------------------- #
# Public render entry points
# --------------------------------------------------------------------------- #
def render_semantic(image_bytes: bytes, elements: List[Dict]) -> bytes:
    """Render semantic ``elements`` onto ``image_bytes`` and return PNG bytes.

    Each element: ``{"type", "text"?, "number"?, "position"?, "direction"?,
    "color"?}``. Unknown types are skipped gracefully.
    """
    if not _HAVE_PIL:
        raise RuntimeError("Pillow not installed; cannot render semantic annotations")

    base = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    w, h = base.size

    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for el in elements or []:
        if not isinstance(el, dict):
            continue
        drawer = _DRAWERS.get(str(el.get("type", "")).strip())
        if drawer is None:
            continue
        try:
            drawer(draw, el, w, h)
        except Exception:  # pragma: no cover - defensive, never crash on one element
            continue

    base.alpha_composite(overlay)
    out = io.BytesIO()
    base.convert("RGB").save(out, format="PNG")
    return out.getvalue()


def render_semantic_ndarray(bgr_ndarray, elements: List[Dict]) -> bytes:
    """Convenience: cv2-encode a BGR ndarray to PNG, then ``render_semantic``."""
    import cv2  # type: ignore

    ok, buf = cv2.imencode(".png", bgr_ndarray)
    if not ok:
        raise RuntimeError("failed to encode ndarray to PNG")
    return render_semantic(buf.tobytes(), elements)
