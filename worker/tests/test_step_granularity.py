"""Dynamic step granularity (P1) — frame supply density + LLM step-count guidance.

Covers:
  - target_frame_count scales with video length (≈5s/frame, bounds 10..80).
  - candidate_timestamps uses the dynamic grid (95.5s -> ~19 grid points, not
    the old fixed-20s 4 points).
  - _granularity_instruction derives a ±40% target band from the duration
    (95.5s -> 目安16個) and is injected into the LLM system prompt by
    structure_manual (single path) and per-segment (segmented path).
"""
import base64

import logimanual.stages.keyframes as K
import logimanual.stages.structure as S
from logimanual.stages.structure import FrameRef, structure_manual


# --------------------------------------------------------------------------- #
# keyframe supply density
# --------------------------------------------------------------------------- #
def test_target_frame_count_scales_and_clamps():
    assert K.target_frame_count(None) == 10
    assert K.target_frame_count(0) == 10
    assert K.target_frame_count(30.0) == 10       # clamped low
    assert K.target_frame_count(95.5) == 19       # ≈5s/frame
    assert K.target_frame_count(600.0) == 80      # clamped high (120 -> 80)
    assert K.target_frame_count(3600.0) == 80


def test_dynamic_grid_density_for_reference_video(monkeypatch):
    # No scene cuts -> pure grid. 95.5s must yield ~19 points (old fixed-20s
    # grid produced only 4 and capped every manual at ~5 steps).
    monkeypatch.setattr(K, "detect_scene_timestamps", lambda path, threshold=0.3: [])
    ts = K.candidate_timestamps("dummy.mp4", 95.5)
    grid = [t for t in ts if t != 1.0]
    assert 15 <= len(grid) <= 22, f"expected ~19 grid points, got {len(grid)}"
    # Spacing ≈ 5s, everything within the video.
    assert all(0 <= t <= 95.5 for t in ts)


def test_explicit_every_sec_still_honoured(monkeypatch):
    monkeypatch.setattr(K, "detect_scene_timestamps", lambda path, threshold=0.3: [])
    ts = K.candidate_timestamps("dummy.mp4", 100.0, every_sec=20.0)
    grid = [t for t in ts if t != 1.0]
    assert len(grid) <= 6  # legacy coarse grid when explicitly requested


# --------------------------------------------------------------------------- #
# granularity instruction
# --------------------------------------------------------------------------- #
def test_granularity_instruction_reference_video():
    text = S._granularity_instruction(95.5)
    assert "約96秒" in text
    assert "目安16個" in text          # 95.5 / 6 ≈ 16
    assert "10〜22個" in text          # ±40%
    assert "1ステップ=1動作" in text
    assert "フレーム" in text          # anti-anchoring clause


def test_granularity_instruction_bounds_and_empty():
    assert S._granularity_instruction(None) == ""
    assert S._granularity_instruction(0) == ""
    assert "目安5個" in S._granularity_instruction(10.0)     # clamped low
    assert "目安60個" in S._granularity_instruction(3600.0)  # clamped high


# --------------------------------------------------------------------------- #
# wiring into structure_manual
# --------------------------------------------------------------------------- #
class _Block:
    def __init__(self, type=None, name=None, input=None):
        self.type = type
        self.name = name
        self.input = input


class _CapturingClient:
    """Returns a minimal manual and records every messages.create call."""

    def __init__(self):
        self.calls = []
        outer = self

        class _Messages:
            def create(self, **kwargs):
                outer.calls.append(kwargs)
                payload = {
                    "title": "M", "manual_type": "fieldwork", "doc_number": None,
                    "sections": [], "glossary": [],
                }
                return type("R", (), {
                    "content": [_Block(type="tool_use", name="emit_manual", input=payload)],
                    "stop_reason": "tool_use",
                })()

        self.messages = _Messages()


def _frames(n, spread_sec=90.0):
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
    )
    return [
        FrameRef(timestamp_sec=round(spread_sec * i / max(1, n - 1), 1), png_bytes=png)
        for i in range(n)
    ]


def test_single_path_injects_granularity(monkeypatch):
    monkeypatch.setattr(S, "_HAVE_ANTHROPIC", True)
    client = _CapturingClient()
    structure_manual("short", _frames(5), client=client, model="m", duration_sec=95.5)
    assert len(client.calls) == 1
    system = client.calls[0]["system"]
    assert "ステップ粒度" in system and "目安16個" in system


def test_single_path_without_duration_has_no_granularity(monkeypatch):
    monkeypatch.setattr(S, "_HAVE_ANTHROPIC", True)
    client = _CapturingClient()
    structure_manual("short", _frames(5), client=client, model="m")
    assert "ステップ粒度" not in client.calls[0]["system"]


def test_segmented_path_injects_per_segment_granularity(monkeypatch):
    monkeypatch.setattr(S, "_HAVE_ANTHROPIC", True)
    client = _CapturingClient()
    # 72 frames (> _SEGMENT_MAX_FRAMES=36) -> segmented, 24/call -> 3 calls.
    structure_manual(
        "[0.0-1.0] x\n" * 10, _frames(72, spread_sec=300.0),
        client=client, model="m", duration_sec=300.0,
    )
    assert len(client.calls) == 3
    for call in client.calls:
        assert "分割指示" in call["system"]
        assert "ステップ粒度" in call["system"]


def test_short_video_with_20_frames_stays_single_call(monkeypatch):
    # New density (up to ~45 frames for a fast 95s video) must NOT flip short
    # videos into the segmented path (threshold raised 12 -> 36).
    monkeypatch.setattr(S, "_HAVE_ANTHROPIC", True)
    client = _CapturingClient()
    structure_manual("short", _frames(30), client=client, model="m", duration_sec=95.5)
    assert len(client.calls) == 1


# --------------------------------------------------------------------------- #
# motion-aware sampling (高速作業対応)
# --------------------------------------------------------------------------- #
def _profile(energies, fps=2.0):
    return [(round((i + 1) / fps, 3), float(e)) for i, e in enumerate(energies)]


def test_tempo_multiplier_bounds():
    # Constant fast motion -> near max.
    fast = _profile([10.0] * 60)
    assert K.tempo_multiplier(fast) == 2.5
    # Mostly idle with a couple of blips -> near 1.0.
    idle = _profile([0.0] * 55 + [10.0] * 5)
    assert K.tempo_multiplier(idle) <= 1.3
    # Degenerate inputs -> neutral.
    assert K.tempo_multiplier([]) == 1.0
    assert K.tempo_multiplier(_profile([0.0] * 60)) == 1.0


def test_motion_weighted_placement_concentrates_on_bursts():
    # 60s @2fps: idle except a burst at 20-30s -> most frames land in 20-30s.
    energies = [0.1] * 120
    for i in range(40, 60):  # samples 40..59 -> t=20.5..30.0s
        energies[i] = 20.0
    ts = K.motion_weighted_timestamps(_profile(energies), 20)
    in_burst = [t for t in ts if 20.0 <= t <= 30.5]
    assert len(in_burst) >= 10, f"burst got only {len(in_burst)}/20 frames"
    # Idle stretches still get some coverage (floor).
    assert any(t < 20.0 for t in ts) and any(t > 30.5 for t in ts)


def test_motion_weighted_empty_inputs():
    assert K.motion_weighted_timestamps([], 10) == []
    assert K.motion_weighted_timestamps(_profile([1.0] * 10), 0) == []


def test_extract_keyframes_uses_motion_budget(monkeypatch):
    # Fake decode so no real video/ffmpeg is needed.
    import numpy as np

    monkeypatch.setattr(K, "detect_scene_timestamps", lambda path, threshold=0.3: [])
    monkeypatch.setattr(K, "_decode_frame", lambda path, ts: np.zeros((4, 4, 3), np.uint8))
    prof = _profile([5.0] * 190)  # 95s of constant motion @2fps
    tempo = K.tempo_multiplier(prof)
    assert tempo == 2.5
    kfs = K.extract_keyframes("dummy.mp4", 95.0, tempo=tempo, motion=prof)
    # Budget 19 * 2.5 = 48 (dedup/rounding may trim slightly); far above the old 19.
    assert len(kfs) >= 40, f"expected ~45-48 frames, got {len(kfs)}"
    gaps = [b.timestamp_sec - a.timestamp_sec for a, b in zip(kfs, kfs[1:])]
    assert min(gaps) >= 0.2  # adaptive de-dup floor


def test_extract_keyframes_without_motion_falls_back_to_grid(monkeypatch):
    import numpy as np

    monkeypatch.setattr(K, "detect_scene_timestamps", lambda path, threshold=0.3: [])
    monkeypatch.setattr(K, "_decode_frame", lambda path, ts: np.zeros((4, 4, 3), np.uint8))
    kfs = K.extract_keyframes("dummy.mp4", 95.5)  # no motion, tempo 1.0
    assert 15 <= len(kfs) <= 22  # the P1 uniform dynamic grid


def test_granularity_instruction_tempo_scaling():
    # Fast work: 6s/step -> 3s/step => 95.5s -> 目安32個.
    text = S._granularity_instruction(95.5, tempo=2.5)
    assert "目安32個" in text
    # Tempo is clamped: absurd values behave like 2.5.
    assert "目安32個" in S._granularity_instruction(95.5, tempo=99)
    # Neutral tempo unchanged.
    assert "目安16個" in S._granularity_instruction(95.5, tempo=1.0)
