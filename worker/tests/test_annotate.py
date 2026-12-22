"""Unit tests for marker_center geometry (pure; no PIL required)."""
import pytest

from logimanual.stages.annotate import (
    marker_center,
    MARKER_OFFSET,
    MARKER_RADIUS,
)

IMG_W, IMG_H = 1920, 1080


def test_marker_center_default_top_left_offset():
    # A bbox comfortably inside the frame: center = top-left + (-20, -20).
    bbox = (500, 400, 600, 440)
    cx, cy = marker_center(bbox, IMG_W, IMG_H)
    assert cx == 500 - MARKER_OFFSET
    assert cy == 400 - MARKER_OFFSET


def test_marker_center_falls_back_to_top_right_near_left_edge():
    # bbox at the very top-left; default offset would clip off-screen.
    bbox = (5, 5, 80, 40)
    cx, cy = marker_center(bbox, IMG_W, IMG_H)
    # Fallback uses x2 + offset (top-right).
    assert cx == 80 + MARKER_OFFSET
    assert cy == MARKER_RADIUS  # clamped to keep the circle on-screen


def test_marker_center_stays_on_screen():
    bbox = (IMG_W - 10, IMG_H - 10, IMG_W - 2, IMG_H - 2)
    cx, cy = marker_center(bbox, IMG_W, IMG_H)
    assert MARKER_RADIUS <= cx <= IMG_W - MARKER_RADIUS
    assert MARKER_RADIUS <= cy <= IMG_H - MARKER_RADIUS


def test_marker_center_top_edge_triggers_fallback():
    # y near top so default cy would clip; bbox not near left edge.
    bbox = (900, 2, 980, 30)
    cx, cy = marker_center(bbox, IMG_W, IMG_H)
    assert cy == MARKER_RADIUS  # clamped after fallback
    assert cx == 980 + MARKER_OFFSET


def test_marker_center_returns_ints():
    cx, cy = marker_center((300, 300, 360, 330), IMG_W, IMG_H)
    assert isinstance(cx, int) and isinstance(cy, int)
