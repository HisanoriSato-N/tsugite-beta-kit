"""Stage 1a: probe a video file with ffprobe -> duration/width/height/fps."""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from typing import Optional


@dataclass
class VideoInfo:
    duration_sec: Optional[float]
    width: Optional[int]
    height: Optional[int]
    fps: Optional[float]


def _parse_fps(rate: str) -> Optional[float]:
    """ffprobe returns r_frame_rate like '30000/1001'."""
    if not rate:
        return None
    try:
        if "/" in rate:
            num, den = rate.split("/", 1)
            den_f = float(den)
            return float(num) / den_f if den_f else None
        return float(rate)
    except (ValueError, ZeroDivisionError):
        return None


def probe(path: str) -> VideoInfo:
    """Run ffprobe on a local file path and return a VideoInfo."""
    cmd = [
        "ffprobe",
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        path,
    ]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(out.stdout or "{}")

    fmt = data.get("format", {})
    duration = None
    try:
        duration = float(fmt.get("duration")) if fmt.get("duration") else None
    except (TypeError, ValueError):
        duration = None

    width = height = fps = None
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "video":
            width = stream.get("width")
            height = stream.get("height")
            fps = _parse_fps(stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "")
            if duration is None and stream.get("duration"):
                try:
                    duration = float(stream["duration"])
                except (TypeError, ValueError):
                    pass
            break

    return VideoInfo(duration_sec=duration, width=width, height=height, fps=fps)
