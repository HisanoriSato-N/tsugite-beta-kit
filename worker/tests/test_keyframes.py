"""Unit tests for sharpness selection (pure helpers; cv2 optional)."""
import numpy as np
import pytest

from logimanual.stages.keyframes import (
    sharpness,
    pick_sharpest,
    grid_timestamps,
    _subsample,
)


def _flat(value=128, size=64):
    return np.full((size, size), value, dtype=np.uint8)


def _checkerboard(size=64, block=4):
    img = np.zeros((size, size), dtype=np.uint8)
    for i in range(size):
        for j in range(size):
            if ((i // block) + (j // block)) % 2 == 0:
                img[i, j] = 255
    return img


def test_sharpness_flat_is_zero():
    assert sharpness(_flat()) == pytest.approx(0.0, abs=1e-6)


def test_sharpness_textured_greater_than_flat():
    assert sharpness(_checkerboard()) > sharpness(_flat())


def test_sharpness_accepts_color_image():
    color = np.stack([_checkerboard()] * 3, axis=-1)
    assert sharpness(color) > 0.0


def test_pick_sharpest_returns_textured_index():
    frames = [_flat(), _checkerboard(), _flat(value=200)]
    assert pick_sharpest(frames) == 1


def test_pick_sharpest_single_frame():
    assert pick_sharpest([_checkerboard()]) == 0


def test_pick_sharpest_empty_raises():
    with pytest.raises(ValueError):
        pick_sharpest([])


def test_grid_timestamps_within_duration():
    ts = grid_timestamps(100.0, every_sec=20.0)
    assert ts
    assert all(0 < t < 100.0 for t in ts)
    assert ts == sorted(ts)


def test_grid_timestamps_zero_duration():
    assert grid_timestamps(0.0) == []


# --------------------------------------------------------------------------- #
# Long-video robustness: grid cap + candidate subsample
# --------------------------------------------------------------------------- #
def test_grid_timestamps_capped_for_long_video():
    # 1-hour video at the default 20s spacing would be ~180 points; the cap
    # coarsens the spacing so the count never exceeds max_points.
    ts = grid_timestamps(3600.0, every_sec=20.0)
    assert len(ts) <= 150
    assert ts == sorted(ts)
    assert all(0 < t < 3600.0 for t in ts)


def test_subsample_caps_and_keeps_endpoints():
    vals = [float(i) for i in range(500)]
    out = _subsample(vals, 80)
    assert len(out) <= 80
    assert out[0] == 0.0  # first kept
    assert out[-1] == 499.0  # last kept
    assert out == sorted(out)


def test_subsample_passthrough_when_under_cap():
    vals = [1.0, 2.0, 3.0]
    assert _subsample(vals, 80) == vals
