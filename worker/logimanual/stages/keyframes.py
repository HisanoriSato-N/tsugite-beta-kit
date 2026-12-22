"""Stage 1b: keyframe extraction.

Strategy:
  1. Scene detection via ffmpeg ``select='gt(scene,0.3)'`` -> candidate timestamps.
  2. Grid sampling (evenly spaced, coarsened for long videos) so long static
     videos still get coverage without exploding the candidate count.
  3. Survey pass (extract_keyframes): subsample the union to a hard cap and
     decode ONE frame per candidate — cheap representative thumbnails for the
     LLM. The expensive ±0.5s sharpest scan (extract_sharpest_at) is reserved
     for per-step best-scene selection later in the pipeline.

The pure helpers ``sharpness`` and ``pick_sharpest`` are dependency-light and
unit-tested (numpy only; cv2 optional).
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import numpy as np

try:  # cv2 is optional for the pure helpers / tests
    import cv2  # type: ignore

    _HAVE_CV2 = True
except Exception:  # pragma: no cover - exercised only without cv2
    cv2 = None  # type: ignore
    _HAVE_CV2 = False


# --------------------------------------------------------------------------- #
# Pure, unit-testable helpers
# --------------------------------------------------------------------------- #
def sharpness(img: np.ndarray) -> float:
    """Variance of the Laplacian — higher means crisper edges (less blur).

    Accepts grayscale or BGR/RGB images. cv2 is used when available, else a
    pure-numpy 4-neighbour Laplacian is applied.
    """
    arr = np.asarray(img)
    if arr.ndim == 3:
        # luminance (works for both RGB and BGR — coefficients are symmetric enough)
        arr = arr[..., :3].mean(axis=2)
    arr = arr.astype(np.float64)

    if _HAVE_CV2:
        return float(cv2.Laplacian(arr, cv2.CV_64F).var())

    # Pure-numpy discrete Laplacian (zero-padded edges).
    lap = (
        -4.0 * arr
        + np.roll(arr, 1, axis=0)
        + np.roll(arr, -1, axis=0)
        + np.roll(arr, 1, axis=1)
        + np.roll(arr, -1, axis=1)
    )
    return float(lap.var())


def pick_sharpest(frames: Sequence[np.ndarray]) -> int:
    """Return the index of the sharpest frame in ``frames``.

    Raises ValueError on empty input.
    """
    if not frames:
        raise ValueError("pick_sharpest requires at least one frame")
    scores = [sharpness(f) for f in frames]
    return int(np.argmax(scores))


# --------------------------------------------------------------------------- #
# ffmpeg-backed extraction
# --------------------------------------------------------------------------- #
@dataclass
class Keyframe:
    timestamp_sec: float
    image: np.ndarray  # BGR ndarray (H, W, 3)
    sharpness_score: float


def detect_scene_timestamps(path: str, threshold: float = 0.3) -> List[float]:
    """Run ffmpeg scene detection and parse showinfo pts_time values."""
    cmd = [
        "ffmpeg",
        "-i", path,
        "-vf", f"select='gt(scene,{threshold})',showinfo",
        "-an",
        "-f", "null",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    # showinfo writes to stderr
    times = [float(m) for m in re.findall(r"pts_time:([0-9]+\.?[0-9]*)", proc.stderr)]
    return sorted(set(times))


# 長尺動画でもグリッド点が増えすぎないよう、グリッドの総数に上限を設ける。
_MAX_GRID_POINTS = 150


# --------------------------------------------------------------------------- #
# Motion profile — the perception floor for fast work
# --------------------------------------------------------------------------- #
# A time-uniform grid caps what the LLM can SEE: two actions inside one 5s
# window collapse into whichever single frame sampled it, so fast work
# (high-speed packing, sorting, food prep) loses steps entirely. The fix is to
# sample by MOTION instead of time: measure a cheap per-second activity curve
# (tiny grayscale decode, one pass, deterministic), scale the frame budget by
# how continuously the video moves, and place frames at equal quantiles of
# cumulative motion — dense during action bursts, sparse while idle. Any
# failure degrades to the uniform grid (never fatal).
def motion_profile(
    path: str,
    duration_sec: Optional[float] = None,
    fps: Optional[float] = None,
    width: int = 64,
    height: int = 36,
) -> List[Tuple[float, float]]:
    """Per-sample motion energy ``[(timestamp_sec, energy), ...]``.

    Decodes the whole video once at a tiny grayscale resolution via ffmpeg and
    takes mean absolute inter-frame differences. ~2 samples/sec for short
    videos, 1/sec beyond 10 minutes. Best-effort: returns [] on any failure.
    """
    if fps is None:
        fps = 2.0 if not duration_sec or duration_sec <= 600 else 1.0
    cmd = [
        "ffmpeg", "-v", "error",
        "-i", path,
        "-vf", f"fps={fps},scale={width}:{height}",
        "-f", "rawvideo", "-pix_fmt", "gray",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, check=True)
        buf = proc.stdout
        frame_bytes = width * height
        n = len(buf) // frame_bytes
        if n < 3:
            return []
        arr = np.frombuffer(buf[: n * frame_bytes], np.uint8)
        arr = arr.reshape(n, height, width).astype(np.float32)
        diffs = np.abs(arr[1:] - arr[:-1]).mean(axis=(1, 2))
        return [(round((i + 1) / fps, 3), float(d)) for i, d in enumerate(diffs)]
    except Exception:  # noqa: BLE001 - motion profiling must never kill the job
        return []


def tempo_multiplier(profile: List[Tuple[float, float]]) -> float:
    """How continuously the video moves: 1.0 (slow/idle-heavy) .. 2.5 (fast).

    Fraction of samples whose energy exceeds 25% of the p90 energy — a robust
    "is something happening" ratio that needs no absolute calibration, so it
    works across cameras/lighting/industries.
    """
    if len(profile) < 5:
        return 1.0
    e = np.array([p[1] for p in profile], dtype=np.float64)
    p90 = float(np.percentile(e, 90))
    if p90 <= 1e-6:
        return 1.0
    active = float((e > 0.25 * p90).mean())
    return round(1.0 + 1.5 * active, 2)


def motion_weighted_timestamps(
    profile: List[Tuple[float, float]], count: int
) -> List[float]:
    """``count`` timestamps at equal quantiles of cumulative motion energy.

    Bursts of activity receive proportionally more frames; idle stretches
    fewer (a 15% floor keeps them from disappearing entirely, so a mostly
    static video still degrades gracefully to near-uniform sampling).
    """
    if count <= 0 or len(profile) < 2:
        return []
    ts = np.array([p[0] for p in profile], dtype=np.float64)
    e = np.array([p[1] for p in profile], dtype=np.float64)
    w = e + max(float(e.mean()), 1e-6) * 0.15
    c = np.cumsum(w)
    c = c / c[-1]
    qs = (np.arange(count) + 0.5) / count
    idx = np.searchsorted(c, qs)
    idx = np.clip(idx, 0, len(ts) - 1)
    return sorted({round(float(ts[i]), 3) for i in idx})


def target_frame_count(duration_sec: Optional[float]) -> int:
    """How many survey frames a video of this length should yield.

    Manus基準（95秒→16ステップ ≈ 6秒/ステップ）に合わせ、約5秒に1枚を
    目標とする。The LLM anchors its step count to the supplied frames, so a
    fixed 20s grid (the old behaviour) hard-capped every manual at
    ~duration/20 steps regardless of the work. Bounds: 10 (short clips still
    get enough context) .. 80 (long videos stay within the survey cap).
    """
    if not duration_sec or duration_sec <= 0:
        return 10
    return int(max(10, min(80, round(duration_sec / 5.0))))


def grid_timestamps(
    duration_sec: float, every_sec: float = 20.0, max_points: int = _MAX_GRID_POINTS
) -> List[float]:
    """Evenly spaced sampling timestamps (excludes 0 and the very end).

    For very long videos ``every_sec`` is increased adaptively so the result
    never exceeds ``max_points`` (e.g. a 1-hour video at 20s would yield ~180
    points; we coarsen the spacing instead so it stays <= max_points).
    """
    if not duration_sec or duration_sec <= 0:
        return []
    # Coarsen the spacing if the naive count would exceed the cap.
    if duration_sec / every_sec > max_points:
        every_sec = duration_sec / max_points
    n = max(1, int(duration_sec // every_sec))
    step = duration_sec / (n + 1)
    return [round(step * (i + 1), 3) for i in range(n)]


def _subsample(values: Sequence[float], cap: int) -> List[float]:
    """Evenly subsample a sorted timestamp list down to at most ``cap`` items.

    Keeps endpoints and spreads the picks uniformly (index-space linspace) so
    coverage stays representative across the whole video.
    """
    vals = list(values)
    if cap <= 0 or len(vals) <= cap:
        return vals
    idx = np.linspace(0, len(vals) - 1, cap)
    picked = sorted({int(round(i)) for i in idx})
    return [vals[i] for i in picked]


def candidate_timestamps(
    path: str,
    duration_sec: Optional[float],
    scene_threshold: float = 0.3,
    every_sec: Optional[float] = None,
) -> List[float]:
    """Union of scene-cut and grid timestamps, de-duplicated & sorted.

    ``every_sec`` None -> dynamic spacing derived from ``target_frame_count``
    (≈5s for short videos, coarser for long ones) so the survey density scales
    with the video instead of the old fixed 20s grid.
    """
    cands = set(detect_scene_timestamps(path, scene_threshold))
    if duration_sec:
        if every_sec is None:
            every_sec = max(2.0, float(duration_sec) / target_frame_count(duration_sec))
        cands.update(grid_timestamps(duration_sec, every_sec=every_sec))
    # always include an early frame
    cands.add(1.0)
    return sorted(t for t in cands if t >= 0)


def _decode_frame(path: str, ts: float) -> Optional[np.ndarray]:
    """Extract a single frame at ``ts`` (seconds) as a BGR ndarray via ffmpeg."""
    if not _HAVE_CV2:
        raise RuntimeError("cv2 is required to decode extracted frames")
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{max(ts, 0):.3f}",
            "-i", path,
            "-frames:v", "1",
            "-q:v", "2",
            tmp_path,
        ]
        subprocess.run(cmd, capture_output=True, check=False)
        if os.path.getsize(tmp_path) == 0:
            return None
        return cv2.imread(tmp_path, cv2.IMREAD_COLOR)
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def extract_sharpest_at(
    path: str,
    ts: float,
    window_sec: float = 0.5,
    samples: int = 5,
    step_sec: Optional[float] = None,
) -> Optional[Keyframe]:
    """Scan ±window around ``ts`` and return the sharpest decoded frame.

    Two sampling modes:
      - ``step_sec`` given: step ±``window_sec`` at fixed ``step_sec`` increments
        (e.g. 0.1s → 11 samples for a 0.5s window). This matches the Manus
        reference best-scene extraction.
      - ``step_sec`` None (default): ``samples`` evenly spaced points via
        ``linspace`` (back-compat with the original behaviour).
    """
    if step_sec is not None and step_sec > 0:
        n = int(round((2.0 * window_sec) / step_sec))
        offsets = [-window_sec + i * step_sec for i in range(n + 1)]
    else:
        offsets = np.linspace(-window_sec, window_sec, samples)
    frames: List[Tuple[float, np.ndarray]] = []
    for off in offsets:
        t = max(0.0, ts + float(off))
        img = _decode_frame(path, t)
        if img is not None:
            frames.append((t, img))
    if not frames:
        return None
    imgs = [f[1] for f in frames]
    best = pick_sharpest(imgs)
    t_best, img_best = frames[best]
    return Keyframe(timestamp_sec=round(t_best, 3), image=img_best, sharpness_score=sharpness(img_best))


def extract_keyframes(
    path: str,
    duration_sec: Optional[float],
    scene_threshold: float = 0.3,
    window_sec: float = 0.5,
    max_frames: int = 80,
    single_decode: bool = True,
    tempo: float = 1.0,
    motion: Optional[List[Tuple[float, float]]] = None,
) -> List[Keyframe]:
    """High-level entry: candidate timestamps -> a representative frame for each.

    Survey pass for the LLM thumbnails. To stay fast / memory-safe on long
    videos (up to ~1 hour) this:
      - caps the candidate set at ``max_frames`` by EVENLY SUBSAMPLING the
        scene-cut + grid union BEFORE any frame is decoded (we never decode
        hundreds of frames), and
      - decodes ONE frame per candidate by default (``single_decode=True``).
        The expensive ±window sharpest scan is reserved for the per-step
        best-scene selection done later via ``extract_sharpest_at``.

    Set ``single_decode=False`` to fall back to the ±``window_sec`` sharpest
    scan per candidate (legacy behaviour).

    Fast-work support: ``tempo`` (from :func:`tempo_multiplier`) scales the
    frame budget up to 2.5x, and when a ``motion`` profile is supplied the
    budgeted frames are placed at cumulative-motion quantiles instead of a
    uniform time grid — so action bursts are sampled densely and two actions
    inside a former 5s window each get their own frame. The de-dup gap also
    tightens with tempo (0.5s -> 0.2s at max) so burst placements survive.
    """
    tempo = max(1.0, min(2.5, float(tempo or 1.0)))
    budget = int(min(80, max(10, round(target_frame_count(duration_sec) * tempo))))

    if motion:
        # Motion-weighted placement + scene cuts + a guaranteed early frame.
        cands_set = set(motion_weighted_timestamps(motion, budget))
        cands_set.update(detect_scene_timestamps(path, scene_threshold))
        cands_set.add(1.0)
        cands = sorted(t for t in cands_set if t >= 0)
    else:
        every = None
        if duration_sec:
            every = max(2.0, float(duration_sec) / budget)
        cands = candidate_timestamps(path, duration_sec, scene_threshold, every_sec=every)
    # Subsample the union DOWN to the cap before decoding anything.
    cands = _subsample(cands, max_frames)

    min_gap = max(0.2, 0.5 / tempo)
    keyframes: List[Keyframe] = []
    chosen_ts: List[float] = []
    for ts in cands:
        if single_decode:
            img = _decode_frame(path, ts)
            if img is None:
                continue
            kf = Keyframe(timestamp_sec=round(ts, 3), image=img, sharpness_score=sharpness(img))
        else:
            kf = extract_sharpest_at(path, ts, window_sec=window_sec)
            if kf is None:
                continue
        if any(abs(kf.timestamp_sec - c) < min_gap for c in chosen_ts):
            continue
        chosen_ts.append(kf.timestamp_sec)
        keyframes.append(kf)
    keyframes.sort(key=lambda k: k.timestamp_sec)
    return keyframes
