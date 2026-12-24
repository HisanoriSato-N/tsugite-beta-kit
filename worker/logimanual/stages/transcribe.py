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


# 日本語以外と見分けるのに必要な自信。これより低いときは日本語として起こす
# （騒音だけ・声が少しだけの動画を、別の言語と取り違えないため）。
_LANGUAGE_MIN_PROB = 0.6

# 指示文に書く言語の名前（無いものはコードのまま出す）
_LANGUAGE_JA = {
    "ja": "日本語", "en": "英語", "zh": "中国語", "ko": "韓国語", "vi": "ベトナム語",
    "th": "タイ語", "id": "インドネシア語", "tl": "タガログ語", "my": "ミャンマー語",
    "ne": "ネパール語", "pt": "ポルトガル語", "es": "スペイン語", "fr": "フランス語",
    "de": "ドイツ語", "nl": "オランダ語", "it": "イタリア語", "ru": "ロシア語",
}


def language_label(code: Optional[str]) -> str:
    return _LANGUAGE_JA.get(code or "ja", code or "ja")


def spoken_language(segments: Optional[List[Dict]]) -> str:
    """文字起こしに使った言語のコード（分からなければ ja）。"""
    for s in segments or []:
        if isinstance(s, dict) and s.get("language"):
            return str(s["language"])
    return "ja"


def transcribe(
    audio_or_video_path: str,
    model_name: Optional[str] = None,
    language: Optional[str] = None,
) -> List[Dict]:
    """Transcribe a media file, returning ordered segments.

    faster-whisper decodes audio directly from the container, so a separate
    ffmpeg audio-extraction step is not required.

    ``language`` が ``auto``（既定。WHISPER_LANGUAGE で変えられる）なら、話している
    言語を見分けてから起こす。
    """
    model = _get_model(model_name or settings.whisper_model)
    wanted = (language or settings.whisper_language or "auto").strip().lower()
    opts = {"vad_filter": True, "beam_size": 5}
    if wanted == "auto":
        segments, info = model.transcribe(
            audio_or_video_path, language=None,
            language_detection_segments=4, language_detection_threshold=0.8, **opts,
        )
        used = getattr(info, "language", None) or "ja"
        prob = float(getattr(info, "language_probability", 0.0) or 0.0)
        if used != "ja" and prob < _LANGUAGE_MIN_PROB:
            used = "ja"
            segments, info = model.transcribe(audio_or_video_path, language="ja", **opts)
    else:
        used = wanted
        segments, info = model.transcribe(audio_or_video_path, language=wanted, **opts)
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
        out.append({"start": start, "end": end, "text": text, "language": used})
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
