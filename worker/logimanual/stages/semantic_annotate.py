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
# Layout: 文字の枠を画像の幅で折り返し、互いに・対象に重ならない場所へ置く
# --------------------------------------------------------------------------- #
Rect = Tuple[int, int, int, int]

_NO_LINE_START = "、。，．,.!?！？）)」』】〕・ーぁぃぅぇぉっゃゅょァィゥェォッャュョ:：%％"
_NO_LINE_END = "（(「『【〔"

MAX_CALLOUT_LINES = 3


def wrap_text(text: str, max_width: int, measure, max_lines: int = MAX_CALLOUT_LINES) -> List[str]:
    """``measure(str) -> 幅`` を使って折り返す。入りきらない分は「…」（全文は写真の下に出る）。"""
    lines: List[str] = []
    for para in str(text).split("\n"):
        cur = ""
        for ch in para:
            if cur and measure(cur + ch) > max_width:
                carry = ""
                if ch in _NO_LINE_START and len(cur) > 1:
                    cur, carry = cur[:-1], cur[-1]
                while len(cur) > 1 and cur[-1] in _NO_LINE_END:
                    cur, carry = cur[:-1], cur[-1] + carry
                lines.append(cur)
                cur = carry
            cur += ch
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and measure(last + "…") > max_width:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


def _overlap(a: Rect, b: Rect) -> int:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0


# 希望の場所が空いていないときに試す順
_FALLBACK_POSITIONS = (
    "top_right", "bottom_center", "bottom_left", "bottom_right", "top_center",
    "center_right", "center_left", "center_top", "center_bottom",
)


def place_box(
    position: Optional[str], box_w: int, box_h: int, img_w: int, img_h: int, taken: Sequence[Rect]
) -> Point:
    """希望の場所から順に試し、``taken`` と重ならない所（無ければ重なりが一番小さい所）を返す。"""
    best: Optional[Tuple[int, Point]] = None
    for pos in (position, *_FALLBACK_POSITIONS):
        x, y = resolve_box_position(pos, box_w, box_h, img_w, img_h)
        rect = (x, y, x + box_w, y + box_h)
        cost = sum(_overlap(rect, t) for t in taken)
        if cost == 0:
            return (x, y)
        if best is None or cost < best[0]:
            best = (cost, (x, y))
    assert best is not None
    return best[1]


# --------------------------------------------------------------------------- #
# Element drawing (onto an RGBA overlay)
# 各関数は描いた範囲を返す。後から描くものがそこを避ける。
# --------------------------------------------------------------------------- #
def _text_size(draw, text: str, font) -> Tuple[int, int]:
    try:
        l, t, r, b = draw.textbbox((0, 0), text, font=font)
        return (r - l, b - t)
    except Exception:
        return (len(text) * 8, 14)


def _draw_step_number(draw, el: Dict, img_w: int, img_h: int, taken: Sequence[Rect]) -> Optional[Rect]:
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
    return (cx - radius, cy - radius, cx + radius, cy + radius)


def _draw_text_box(
    draw, el: Dict, img_w: int, img_h: int, taken: Sequence[Rect], font_px: int, default_position: str, label: bool
) -> Optional[Rect]:
    text = str(el.get("text", "") or "")
    if not text:
        return None
    font = _load_font(font_px)
    color = _as_rgb(el.get("color"), RED)
    max_w = img_w - 30 - 2 * CALLOUT_PADDING
    lines = wrap_text(text, max_w, lambda s: _text_size(draw, s, font)[0])

    sizes = [_text_size(draw, ln or " ", font) for ln in lines]
    line_h = max((h for _, h in sizes), default=font_px) + 6
    box_w = max((w for w, _ in sizes), default=0) + 2 * CALLOUT_PADDING
    box_h = line_h * len(lines) + 2 * CALLOUT_PADDING

    x, y = place_box(el.get("position") or default_position, box_w, box_h, img_w, img_h, taken)
    draw.rectangle(
        [x, y, x + box_w, y + box_h],
        fill=WHITE + (CALLOUT_BOX_ALPHA,),
        outline=color + (255,),
        width=CALLOUT_BORDER,
    )
    # 「★」で始まる札は、折り返した2行目からも同じ色にする
    emphasize = label or "★" in text
    ty = y + CALLOUT_PADDING
    for ln in lines:
        draw.text((x + CALLOUT_PADDING, ty), ln, font=font, fill=(color if emphasize else DARK_GRAY) + (255,))
        ty += line_h
    return (x, y, x + box_w, y + box_h)


def _draw_callout(draw, el: Dict, img_w: int, img_h: int, taken: Sequence[Rect]) -> Optional[Rect]:
    return _draw_text_box(draw, el, img_w, img_h, taken, CALLOUT_FONT_PX, "top_right", False)


def _draw_label(draw, el: Dict, img_w: int, img_h: int, taken: Sequence[Rect]) -> Optional[Rect]:
    return _draw_text_box(draw, el, img_w, img_h, taken, LABEL_FONT_PX, "top_center", True)


def _target_box(el: Dict, img_w: int, img_h: int) -> Optional[Rect]:
    """写真で確かめた対象の範囲（locate の答え）。無ければ None。"""
    try:
        x1, y1, x2, y2 = (int(v) for v in el["box"])
    except (KeyError, TypeError, ValueError):
        return None
    x1, x2 = max(0, x1), min(img_w, x2)
    y1, y2 = max(0, y1), min(img_h, y2)
    return (x1, y1, x2, y2) if x2 > x1 and y2 > y1 else None


def arrow_for_box(box: Rect, img_w: int, img_h: int) -> Tuple[Point, str]:
    """対象の縁を指す矢印の先と向き。矢印の軸が画像に収まる側から指す。"""
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    if y1 >= ARROW_LENGTH:
        return (cx, y1), "down"
    if img_h - y2 >= ARROW_LENGTH:
        return (cx, y2), "up"
    if x1 >= ARROW_LENGTH:
        return (x1, cy), "right"
    return (cx, max(ARROW_LENGTH, cy)), "down"


def _draw_arrow(draw, el: Dict, img_w: int, img_h: int, taken: Sequence[Rect]) -> Optional[Rect]:
    color = _as_rgb(el.get("color"), RED)
    box = _target_box(el, img_w, img_h)
    if box is not None:
        (ax, ay), direction = arrow_for_box(box, img_w, img_h)
    else:
        direction = (el.get("direction") or "down").strip()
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
    return (
        min(start[0], end[0]) - hd // 2, min(start[1], end[1]),
        max(start[0], end[0]) + hd // 2, max(start[1], end[1]),
    )


def _draw_highlight_circle(draw, el: Dict, img_w: int, img_h: int, taken: Sequence[Rect]) -> Optional[Rect]:
    color = _as_rgb(el.get("color"), RED)
    box = _target_box(el, img_w, img_h)
    if box is not None:
        # 四角の範囲がだ円の中に収まるように、少し大きく囲む
        px = max(10, (box[2] - box[0]) // 5)
        py = max(10, (box[3] - box[1]) // 5)
        rect = (
            max(3, box[0] - px), max(3, box[1] - py),
            min(img_w - 3, box[2] + px), min(img_h - 3, box[3] + py),
        )
    else:
        cx, cy = resolve_point(el.get("position") or "center", img_w, img_h)
        radius = min(img_w, img_h) // 4
        rect = (cx - radius, cy - radius, cx + radius, cy + radius)
    draw.ellipse(list(rect), outline=color + (255,), width=4)
    return rect


_DRAWERS = {
    "step_number": _draw_step_number,
    "callout": _draw_callout,
    "arrow": _draw_arrow,
    "highlight_circle": _draw_highlight_circle,
    "label": _draw_label,
}
_DRAW_ORDER = {"step_number": 0, "highlight_circle": 1, "arrow": 1, "callout": 2, "label": 3}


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
    # 番号と丸・矢印を先に描き、文字の枠はそれらと対象を避けて置く。
    clean = [e for e in elements or [] if isinstance(e, dict)]
    clean.sort(key=lambda e: _DRAW_ORDER.get(str(e.get("type", "")).strip(), 9))
    taken: List[Rect] = [b for b in (_target_box(e, w, h) for e in clean) if b]
    for el in clean:
        drawer = _DRAWERS.get(str(el.get("type", "")).strip())
        if drawer is None:
            continue
        try:
            rect = drawer(draw, el, w, h, taken)
            if rect is not None:
                taken.append(rect)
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
