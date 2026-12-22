"""Stage 2: transcription with faster-whisper.

Returns segments: ``[{"start": float, "end": float, "text": str}]``.
The faster-whisper import is guarded so the module imports cleanly in
environments without the model installed (tests, API typechecks).
"""
from __future__ import annotations

from typing import Dict, List, Optional

from ..config import settings

try:
    from faster_whisper import WhisperModel  # type: ignore

    _HAVE_WHISPER = True
except Exception:  # pragma: no cover
    WhisperModel = None  # type: ignore
    _HAVE_WHISPER = False

_model_cache: Dict[str, "WhisperModel"] = {}


def _get_model(model_name: str) -> "WhisperModel":
    if not _HAVE_WHISPER:
        raise RuntimeError(
            "faster-whisper is not installed; cannot transcribe. "
            "Install it or run with a stubbed transcript."
        )
    if model_name not in _model_cache:
        # int8 keeps CPU memory reasonable for multi-GB videos.
        _model_cache[model_name] = WhisperModel(model_name, device="auto", compute_type="int8")
    return _model_cache[model_name]


def transcribe(
    audio_or_video_path: str,
    model_name: Optional[str] = None,
    language: str = "ja",
) -> List[Dict]:
    """Transcribe a media file, returning ordered segments.

    faster-whisper decodes audio directly from the container, so a separate
    ffmpeg audio-extraction step is not required.
    """
    model = _get_model(model_name or settings.whisper_model)
    segments, _info = model.transcribe(
        audio_or_video_path,
        language=language,
        vad_filter=True,
        beam_size=5,
    )
    out: List[Dict] = []
    for seg in segments:
        text = (getattr(seg, "text", None) or "").strip()
        if not text:
            continue
        try:
            start = float(getattr(seg, "start", 0.0) or 0.0)
            end = float(getattr(seg, "end", 0.0) or 0.0)
        except (TypeError, ValueError):
            start = end = 0.0
        out.append({"start": start, "end": end, "text": text})
    return out


def transcript_text(segments: Optional[List[Dict]]) -> str:
    """Flatten segments into a readable, timestamped transcript for the LLM.

    Tolerates ``None`` / empty input and malformed segments (missing or
    non-numeric start/end, missing text) so a partial ASR result can never
    crash the structuring stage.
    """
    lines = []
    for s in segments or []:
        if not isinstance(s, dict):
            continue
        text = (s.get("text") or "").strip()
        if not text:
            continue
        try:
            start = float(s.get("start") or 0.0)
            end = float(s.get("end") or 0.0)
        except (TypeError, ValueError):
            start = end = 0.0
        lines.append(f"[{start:.1f}-{end:.1f}] {text}")
    return "\n".join(lines)
