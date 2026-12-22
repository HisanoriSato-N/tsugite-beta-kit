"""Unit tests for the semantic annotation renderer.

Pure geometry resolvers are tested without PIL; the render smoke test is
skipped when Pillow is unavailable.
"""
import io

import pytest

from logimanual.stages.semantic_annotate import (
    resolve_box_position,
    resolve_point,
    _as_rgb,
    _HAVE_PIL,
    RED,
)

IMG_W, IMG_H = 800, 600


# --------------------------------------------------------------------------- #
# Pure resolvers (no PIL)
# --------------------------------------------------------------------------- #
def test_resolve_point_center():
    assert resolve_point("center", IMG_W, IMG_H) == (400, 300)


def test_resolve_point_top_left():
    assert resolve_point("top_left", IMG_W, IMG_H) == (50, 50)


def test_resolve_point_corners():
    assert resolve_point("top_right", IMG_W, IMG_H) == (IMG_W - 50, 50)
    assert resolve_point("bottom_left", IMG_W, IMG_H) == (50, IMG_H - 50)
    assert resolve_point("bottom_right", IMG_W, IMG_H) == (IMG_W - 50, IMG_H - 50)


def test_resolve_point_reference_anchors():
    assert resolve_point("center_top", IMG_W, IMG_H) == (400, IMG_H // 3)
    assert resolve_point("center_bottom", IMG_W, IMG_H) == (400, (2 * IMG_H) // 3)
    assert resolve_point("top_center_arrow", IMG_W, IMG_H) == (400, IMG_H // 4)
    assert resolve_point("top_left_callout", IMG_W, IMG_H) == (100, 15)


def test_resolve_point_unknown_falls_back_to_center():
    assert resolve_point("nonsense", IMG_W, IMG_H) == (400, 300)
    assert resolve_point(None, IMG_W, IMG_H) == (400, 300)


def test_resolve_box_position_top_left():
    assert resolve_box_position("top_left", 100, 40, IMG_W, IMG_H) == (15, 15)


def test_resolve_box_position_center():
    x, y = resolve_box_position("center", 100, 40, IMG_W, IMG_H)
    assert x == (IMG_W - 100) // 2
    assert y == (IMG_H - 40) // 2


def test_resolve_box_position_top_right_on_screen():
    bw, bh = 120, 50
    x, y = resolve_box_position("top_right", bw, bh, IMG_W, IMG_H)
    assert x + bw <= IMG_W
    assert y >= 0


def test_resolve_box_position_clamped_when_box_too_wide():
    # A box wider than the image clamps x to 0.
    x, y = resolve_box_position("top_right", IMG_W + 200, 40, IMG_W, IMG_H)
    assert x == 0


def test_resolve_box_position_unknown_falls_back_to_top_left():
    assert resolve_box_position("???", 50, 50, IMG_W, IMG_H) == (15, 15)


def test_as_rgb_variants():
    assert _as_rgb([1, 2, 3]) == (1, 2, 3)
    assert _as_rgb((4, 5, 6)) == (4, 5, 6)
    assert _as_rgb(None) == RED
    assert _as_rgb("bad") == RED
    assert _as_rgb([1, 2]) == RED  # too short -> default


# --------------------------------------------------------------------------- #
# Render smoke test (requires PIL)
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(not _HAVE_PIL, reason="Pillow not installed")
def test_render_semantic_smoke():
    from PIL import Image

    from logimanual.stages.semantic_annotate import render_semantic

    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (180, 180, 180)).save(buf, format="PNG")
    src = buf.getvalue()

    elements = [
        {"type": "step_number", "number": "1", "position": "top_left"},
        {"type": "callout", "text": "★急所★ 確認", "position": "top_right"},
        {"type": "arrow", "direction": "down", "position": "center"},
    ]
    out = render_semantic(src, elements)
    assert isinstance(out, bytes) and len(out) > 0
    assert out != src  # something was drawn
    # output is a valid PNG of the same size
    img = Image.open(io.BytesIO(out))
    assert img.size == (640, 480)


@pytest.mark.skipif(not _HAVE_PIL, reason="Pillow not installed")
def test_render_semantic_skips_unknown_types():
    from PIL import Image

    from logimanual.stages.semantic_annotate import render_semantic

    buf = io.BytesIO()
    Image.new("RGB", (320, 240), (200, 200, 200)).save(buf, format="PNG")
    src = buf.getvalue()

    # Unknown type + a valid one: should not raise, should still render.
    out = render_semantic(src, [{"type": "frobnicate"}, {"type": "step_number", "number": "2"}])
    assert isinstance(out, bytes) and len(out) > 0
