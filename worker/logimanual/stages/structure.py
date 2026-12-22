"""Stage 3: structuring — turn transcript + frame thumbnails into a manual JSON.

Uses the Anthropic Messages API (model from env) with the transcript as text and
frame thumbnails as base64 image blocks. Returns a manual dict whose shape maps
1:1 onto manual_sections / manual_steps / annotations columns.

Prompts/templates load from /home/user/logi-management/domain via
``from domain.loader import ...`` when available, with a safe inline fallback.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..config import settings

try:  # anthropic is a hard dep at runtime but guard for import-time safety
    import anthropic  # type: ignore

    _HAVE_ANTHROPIC = True
except Exception:  # pragma: no cover
    anthropic = None  # type: ignore
    _HAVE_ANTHROPIC = False


# --------------------------------------------------------------------------- #
# Prompt loading (domain pack with inline fallback)
# --------------------------------------------------------------------------- #
_INLINE_STRUCTURE_INSTRUCTION = """\
あなたは物流現場の作業手順書（マニュアル）作成の専門家です。
作業動画の文字起こしと代表フレーム画像をもとに、完全図解マニュアルの構造化JSONを生成します。

# 判定: manual_type
- 画面操作（PC/タブレットのソフト操作が主）なら "screen"
- 現場作業（フォークリフト・梱包・検品など身体作業が主）なら "fieldwork"

# 出力スキーマ（JSONのみ。前後に説明文を付けない）
{
  "title": "マニュアルのタイトル",
  "manual_type": "screen | fieldwork",
  "doc_number": "任意の文書番号 or null",
  "sections": [
    {
      "kind": "safety|overview|tools|environment|keypoints|steps|ng|quality|troubleshooting|glossary",
      "title": "セクション見出し",
      "body_md": "セクション本文(Markdown) or null",
      "steps": [
        {
          "step_no": "1",
          "title": "ステップ見出し",
          "description": "❶ 画面[位置]の『[要素名]』を[操作]します の形式",
          "timestamp_sec": 12.3,
          "is_critical": false,
          "safety_warning": "危険時のみ本文 / それ以外は null",
          "op_box": "操作: ❶ … → ❷ …",
          "annotation_targets": ["『顧問先一覧』", "確定ボタン"],
          "annotations": [
            {"type": "step_number", "number": "1", "position": "top_left"},
            {"type": "callout", "text": "★急所★ 確定ボタンを押す", "position": "top_right"},
            {"type": "arrow", "direction": "down", "position": "center"}
          ]
        }
      ]
    }
  ],
  "glossary": [ {"term": "用語", "definition": "定義"} ]
}

# ルール
- fieldwork は必ず先頭に kind="safety" セクションを置く。
- 急所(★)となる重要ステップは is_critical=true。
- 危険を伴うステップは safety_warning に「⚠危険」本文を入れる。
- annotation_targets は画像内で丸番号を打つ対象（OCRで座標照合する文字列/要素名）。
- timestamp_sec は与えたフレームの timestamp から最も近いものを使う。

# 意味的注釈（annotations）
各ステップには、ピクセル座標を一切使わない **意味的（semantic）注釈** 配列 annotations を付ける。
描画器（レンダラ）が position ラベルからピクセル位置を計算する。**座標を直接書いてはならない。**
- 各ステップに必ず step_number 要素を 1 つ（number=step_no, position="top_left"）含める。
- 主要な指示を callout 要素 1 つで表す。is_critical のステップは text の先頭に「★急所★」を付ける。
- 操作対象を指す補助として、有用なら arrow（direction: up|down|right）または highlight_circle を 1 つ付ける。
- 要素タイプ: step_number / callout / arrow / highlight_circle / label。
- position は意味ラベルのみ: top_left, top_right, top_center, bottom_left, bottom_right,
  bottom_center, center, center_left, center_right, top_left_callout, center_top,
  center_bottom, top_center_arrow。
- color は任意（[r,g,b] の 3 整数、未指定は赤）。
"""


def _load_instruction() -> str:
    try:
        from domain.loader import load_prompt  # type: ignore

        text = load_prompt("structure_instruction")
        if text:
            return text
    except Exception:
        pass
    return _INLINE_STRUCTURE_INSTRUCTION


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #
@dataclass
class FrameRef:
    """A candidate frame passed to the LLM as a thumbnail."""

    timestamp_sec: float
    png_bytes: bytes


def _sanitize_list_of_dicts(raw) -> List[Dict]:
    """Coerce ``raw`` to a list of dicts, dropping any non-dict / None entries."""
    if not isinstance(raw, list):
        return []
    return [x for x in raw if isinstance(x, dict)]


def _sanitize_sections(raw) -> List[Dict]:
    """Normalize the LLM ``sections`` payload so nothing downstream can iterate None.

    Belt-and-suspenders: even if the model emits ``sections: null``, a section
    whose ``steps`` is null, or a step whose ``annotations`` /
    ``annotation_targets`` is null, every list field ends up as a real list so
    the persistence/annotation loops never hit ``'NoneType' object is not
    iterable``. Non-dict sections/steps are dropped.
    """
    sections: List[Dict] = []
    for sec in _sanitize_list_of_dicts(raw):
        steps = sec.get("steps")
        clean_steps: List[Dict] = []
        for st in steps if isinstance(steps, list) else []:
            if not isinstance(st, dict):
                continue
            if not isinstance(st.get("annotations"), list):
                st["annotations"] = []
            if not isinstance(st.get("annotation_targets"), list):
                st["annotation_targets"] = []
            clean_steps.append(st)
        sec["steps"] = clean_steps
        sections.append(sec)
    return sections


@dataclass
class StructuredManual:
    title: str
    manual_type: str
    doc_number: Optional[str]
    sections: List[Dict]
    glossary: List[Dict] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: Dict) -> "StructuredManual":
        if not isinstance(d, dict):
            d = {}
        mt = d.get("manual_type", "fieldwork")
        if mt not in ("screen", "fieldwork"):
            mt = "fieldwork"
        return cls(
            title=d.get("title") or "作業マニュアル",
            manual_type=mt,
            doc_number=d.get("doc_number"),
            sections=_sanitize_sections(d.get("sections")),
            glossary=_sanitize_list_of_dicts(d.get("glossary")),
        )


# --------------------------------------------------------------------------- #
# LLM call
# --------------------------------------------------------------------------- #
# LLM サムネイルの長辺上限（px）。トークン量とメモリを抑えるため survey フレームは
# ここまで縮小してから base64 化する（注釈付きの本番フレームは原寸のまま）。
_THUMB_MAX_EDGE = 1024


def _downscale_png(png_bytes: bytes, max_edge: int = _THUMB_MAX_EDGE) -> bytes:
    """Downscale a PNG so its long edge is <= ``max_edge`` px (LLM thumbnail).

    Uses PIL when available, else cv2; degrades gracefully to the original
    bytes if neither is present or anything fails (never crashes structuring).
    """
    try:  # PIL preferred — cheap, no BGR/RGB ambiguity for PNG round-trip.
        import io

        from PIL import Image  # type: ignore

        img = Image.open(io.BytesIO(png_bytes))
        w, h = img.size
        long_edge = max(w, h)
        if long_edge <= max_edge:
            return png_bytes
        scale = max_edge / float(long_edge)
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        pass
    try:  # cv2 fallback
        import cv2  # type: ignore
        import numpy as np  # type: ignore

        arr = cv2.imdecode(np.frombuffer(png_bytes, np.uint8), cv2.IMREAD_COLOR)
        if arr is None:
            return png_bytes
        h, w = arr.shape[:2]
        long_edge = max(w, h)
        if long_edge <= max_edge:
            return png_bytes
        scale = max_edge / float(long_edge)
        arr = cv2.resize(arr, (max(1, int(w * scale)), max(1, int(h * scale))))
        ok, out = cv2.imencode(".png", arr)
        return out.tobytes() if ok else png_bytes
    except Exception:
        return png_bytes


def _build_content(transcript: str, frames: List[FrameRef]) -> List[Dict]:
    content: List[Dict] = []
    # Image blocks first (vision), each preceded by a timestamp label.
    for fr in frames:
        # Downscale the survey thumbnail before base64 (smaller tokens/memory).
        b64 = base64.standard_b64encode(_downscale_png(fr.png_bytes)).decode("utf-8")
        content.append({"type": "text", "text": f"[frame @ {fr.timestamp_sec:.1f}s]"})
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": b64,
                },
            }
        )
    content.append(
        {
            "type": "text",
            "text": (
                "上記の代表フレームと以下の文字起こしから、完全図解マニュアルの"
                "構造化JSONを生成してください。\n\n# 文字起こし\n" + (transcript or "(なし)")
            ),
        }
    )
    return content


def _manual_schema() -> Dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "title": {"type": "string"},
            "manual_type": {"type": "string", "enum": ["screen", "fieldwork"]},
            "doc_number": {"type": ["string", "null"]},
            "sections": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "kind": {"type": "string"},
                        "title": {"type": "string"},
                        "body_md": {"type": ["string", "null"]},
                        "steps": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "properties": {
                                    "step_no": {"type": "string"},
                                    "title": {"type": "string"},
                                    "description": {"type": "string"},
                                    "timestamp_sec": {"type": ["number", "null"]},
                                    "is_critical": {"type": "boolean"},
                                    "safety_warning": {"type": ["string", "null"]},
                                    "op_box": {"type": ["string", "null"]},
                                    "annotation_targets": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                    },
                                    "annotations": {
                                        "type": "array",
                                        "items": {
                                            "type": "object",
                                            "additionalProperties": False,
                                            "properties": {
                                                "type": {
                                                    "type": "string",
                                                    "enum": [
                                                        "step_number",
                                                        "callout",
                                                        "arrow",
                                                        "highlight_circle",
                                                        "label",
                                                    ],
                                                },
                                                "text": {"type": "string"},
                                                "number": {"type": "string"},
                                                "position": {"type": "string"},
                                                "direction": {"type": "string"},
                                                "color": {
                                                    "type": "array",
                                                    "items": {"type": "integer"},
                                                    "minItems": 3,
                                                    "maxItems": 3,
                                                },
                                            },
                                            "required": ["type"],
                                        },
                                    },
                                },
                                "required": [
                                    "step_no",
                                    "title",
                                    "description",
                                    "timestamp_sec",
                                    "is_critical",
                                    "safety_warning",
                                    "op_box",
                                    "annotation_targets",
                                ],
                            },
                        },
                    },
                    "required": ["kind", "title", "body_md", "steps"],
                },
            },
            "glossary": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "term": {"type": "string"},
                        "definition": {"type": "string"},
                    },
                    "required": ["term", "definition"],
                },
            },
        },
        "required": ["title", "manual_type", "doc_number", "sections", "glossary"],
    }


# 長尺判定のしきい値。これを超えると分割構造化（segmented）に切り替える。
_SEGMENT_TRANSCRIPT_CHARS = 6000
# ダイナミック密度化（≈5秒/枚 × テンポ係数≤2.5）で短い高速作業動画でも
# 40枚超を供給するようになったため、旧値12のままだと分割経路に落ちて文脈が
# 細切れになる。ダウンスケール済みサムネイル36枚 ≈ 入力5万トークン程度で
# 単一呼び出しの安全圏内。分割時も1コールあたりの供給を24枚に引き上げる。
_SEGMENT_MAX_FRAMES = 36
_SEGMENT_FRAMES_PER_CALL = 24


def _granularity_instruction(
    duration_sec: Optional[float], tempo: float = 1.0
) -> str:
    """Target-step-count guidance derived from video length AND work tempo.

    Without this the LLM anchors 1 frame = 1 step and the manual's granularity
    is dictated by the sampling grid instead of the work itself（旧: 95秒動画
    が5ステップ）. 約6秒/ステップ（Manus基準の実測密度）を基準に、動作が
    速い動画（tempo>1、keyframes.tempo_multiplier由来）は3秒/ステップまで
    密度を上げる。±40%の幅で指示し、繰り返し圧縮は明示的に許可する。
    """
    if not duration_sec or duration_sec <= 0:
        return ""
    tempo = max(1.0, min(2.5, float(tempo or 1.0)))
    sec_per_step = max(3.0, min(8.0, 6.0 / tempo))
    target = int(max(5, min(60, round(float(duration_sec) / sec_per_step))))
    lo = max(3, round(target * 0.6))
    hi = round(target * 1.4)
    return (
        f"# ステップ粒度\n"
        f"この動画は約{float(duration_sec):.0f}秒です。手順（steps）は全体で"
        f"{lo}〜{hi}個（目安{target}個）に分割してください。1ステップ=1動作が原則です。\n"
        "- 供給された代表フレームの枚数に手順数を合わせてはいけません（フレームは参考画像にすぎません）。\n"
        "- 同一動作の繰り返しは「反対側も同様に折る」のように1ステップへ圧縮して構いません。\n"
        "- 各ステップの timestamp_sec は、その動作が動画内で始まる推定時刻を書いてください"
        "（フレームのタイムスタンプの間の時刻でも構いません）。"
    )


def _structure_single(
    transcript: str,
    frames: List[FrameRef],
    client: "anthropic.Anthropic",
    model: str,
    *,
    extra_instruction: str = "",
    raise_on_truncate: bool = True,
) -> Optional[StructuredManual]:
    """One Anthropic Messages call -> StructuredManual (or None when degraded).

    Force structured output via a single tool whose input_schema is the manual
    schema. This is portable across Anthropic SDK versions (unlike a top-level
    response-format / output_config param) and guarantees the model emits a
    tool_use block whose `input` is schema-validated JSON.

    With ``raise_on_truncate=False`` a max_tokens truncation returns None so a
    multi-segment job can degrade (keep the segments that succeeded) instead of
    failing wholesale.
    """
    emit_tool = {
        "name": "emit_manual",
        "description": "構造化された完全図解マニュアルを出力する",
        "input_schema": _manual_schema(),
    }
    system = _load_instruction()
    if extra_instruction:
        system = system + "\n\n" + extra_instruction
    # 32000 keeps long manuals from truncating mid-tool-input (the schema is
    # large) while staying well under the 128K output cap and the SDK's
    # non-streaming timeout guard, so this remains a safe non-streaming call.
    response = client.messages.create(
        model=model,
        max_tokens=32000,
        system=system,
        tools=[emit_tool],
        tool_choice={"type": "tool", "name": "emit_manual"},
        messages=[{"role": "user", "content": _build_content(transcript, frames)}],
    )

    data = _extract_tool_input(response, tool_name="emit_manual")
    if not isinstance(data, dict):
        # stop_reason == "max_tokens" means the tool input was truncated before
        # it could be parsed as valid JSON; surface a clear, actionable error
        # rather than letting a downstream NoneType/empty-manual crash the job.
        stop_reason = getattr(response, "stop_reason", None)
        if not raise_on_truncate:
            return None
        if stop_reason == "max_tokens":
            raise RuntimeError(
                "structure stage: LLM response truncated at max_tokens before a "
                "complete manual could be produced (try a shorter video or fewer "
                "frames)"
            )
        raise RuntimeError("structure stage: LLM returned no usable manual JSON")
    return StructuredManual.from_dict(data)


def _transcript_slice(transcript: str, start_sec: float, end_sec: float) -> str:
    """Proportional transcript slice for a segment by timestamp range.

    Lines are ``[start-end] text`` (see transcribe.transcript_text). Keep lines
    whose start timestamp falls in [start_sec, end_sec). If timestamps can't be
    parsed we fall back to keeping the whole transcript (better context than
    dropping it).
    """
    out: List[str] = []
    matched_any = False
    for line in (transcript or "").splitlines():
        try:
            # "[12.3-45.6] ..." -> parse the leading start timestamp.
            ts = float(line.split("[", 1)[1].split("-", 1)[0])
            matched_any = True
        except (IndexError, ValueError):
            ts = None
        if ts is None or (start_sec <= ts < end_sec):
            out.append(line)
    if not matched_any:
        return transcript or ""
    return "\n".join(out)


def _merge_segments(parts: List[StructuredManual]) -> StructuredManual:
    """Merge per-segment manuals into one, re-sequencing global step_no.

    - Concatenate sections in segment order.
    - Re-number every step's step_no sequentially as strings "1","2",...
    - Dedupe glossary by term (first definition wins).
    - title/manual_type/doc_number come from the first non-empty segment.
    """
    title = "作業マニュアル"
    manual_type = "fieldwork"
    doc_number: Optional[str] = None
    have_meta = False

    sections: List[Dict] = []
    glossary: List[Dict] = []
    seen_terms = set()
    step_counter = 0

    for part in parts:
        if part is None:
            continue
        if not have_meta and (part.sections or part.title):
            title = part.title or title
            manual_type = part.manual_type or manual_type
            doc_number = part.doc_number
            have_meta = True
        for sec in part.sections or []:
            if not isinstance(sec, dict):
                continue
            # Re-sequence global step numbering across all segments.
            for st in sec.get("steps") or []:
                if isinstance(st, dict):
                    step_counter += 1
                    st["step_no"] = str(step_counter)
            sections.append(sec)
        for g in part.glossary or []:
            if not isinstance(g, dict):
                continue
            term = g.get("term") or ""
            if term and term in seen_terms:
                continue
            if term:
                seen_terms.add(term)
            glossary.append(g)

    return StructuredManual(
        title=title,
        manual_type=manual_type,
        doc_number=doc_number,
        sections=sections,
        glossary=glossary,
    )


def _structure_segmented(
    transcript: str,
    frames: List[FrameRef],
    client: "anthropic.Anthropic",
    model: str,
    duration_sec: Optional[float] = None,
    tempo: float = 1.0,
) -> StructuredManual:
    """Split long inputs into temporal segments, structure each, then merge.

    Frames are sliced into ~10-12-frame segments; each segment gets the
    proportional transcript slice (by timestamp range) plus a "part N of M"
    instruction. Segments that truncate are dropped (degrade); we only raise if
    EVERY segment produced nothing.
    """
    # Build temporal frame segments.
    segments: List[List[FrameRef]] = [
        frames[i : i + _SEGMENT_FRAMES_PER_CALL]
        for i in range(0, len(frames), _SEGMENT_FRAMES_PER_CALL)
    ]
    total = len(segments)
    parts: List[StructuredManual] = []
    for n, seg in enumerate(segments, start=1):
        # Transcript window covering this segment's frame timestamps.
        start_sec = seg[0].timestamp_sec if seg else 0.0
        # Up to the next segment's first frame (or +inf for the last segment).
        if n < total and segments[n]:
            end_sec = segments[n][0].timestamp_sec
        else:
            end_sec = float("inf")
        seg_transcript = _transcript_slice(transcript, start_sec, end_sec)
        extra = (
            f"# 分割指示\nこれは全{total}部のうち第{n}部です。続きの手順のみを生成し、"
            "前の部で既に説明したステップを繰り返さないでください。step_no は仮の連番で"
            "構いません（後段で全体を通し番号に振り直します）。"
        )
        # Per-segment granularity: use the segment's own time window so each
        # part is asked for a proportional number of steps (not the whole
        # video's target).
        seg_end = end_sec if end_sec != float("inf") else (duration_sec or (
            seg[-1].timestamp_sec if seg else start_sec
        ))
        seg_gran = _granularity_instruction(
            max(0.0, (seg_end or 0.0) - start_sec), tempo=tempo
        )
        if seg_gran:
            extra = extra + "\n\n" + seg_gran
        try:
            part = _structure_single(
                seg_transcript, seg, client, model,
                extra_instruction=extra, raise_on_truncate=False,
            )
        except Exception:  # noqa: BLE001 - one bad segment must not kill the job
            part = None
        if part is not None:
            parts.append(part)

    if not parts:
        raise RuntimeError(
            "structure stage: all segments failed/truncated; no usable manual JSON"
        )
    return _merge_segments(parts)


def structure_manual(
    transcript: str,
    frames: List[FrameRef],
    client: Optional["anthropic.Anthropic"] = None,
    model: Optional[str] = None,
    max_frames: int = 36,
    duration_sec: Optional[float] = None,
    tempo: float = 1.0,
) -> StructuredManual:
    """Call the Anthropic Messages API and return a StructuredManual.

    ``client`` may be injected (tests/mocks). For normal-length videos this
    makes a single call (frames capped at ``max_frames``). For LONG inputs
    (transcript > ~6000 chars OR > 12 frames) it switches to SEGMENTED
    structuring — temporal segments structured separately then merged — so a
    1-hour video doesn't truncate at max_tokens. Backward compatible: existing
    callers keep working unchanged.
    """
    if not _HAVE_ANTHROPIC:
        raise RuntimeError("anthropic SDK not installed; cannot structure manual")

    client = client or anthropic.Anthropic(api_key=settings.anthropic_api_key)
    model = model or settings.anthropic_model

    is_long = (len(transcript or "") > _SEGMENT_TRANSCRIPT_CHARS) or (
        len(frames) > _SEGMENT_MAX_FRAMES
    )
    if is_long:
        return _structure_segmented(
            transcript, frames, client, model, duration_sec=duration_sec, tempo=tempo
        )

    result = _structure_single(
        transcript,
        frames[:max_frames],
        client,
        model,
        extra_instruction=_granularity_instruction(duration_sec, tempo=tempo),
    )
    # _structure_single only returns None when raise_on_truncate=False (not here).
    assert result is not None
    return result


def _extract_tool_input(response, tool_name: str) -> Optional[Dict]:
    """Pull the forced tool_use block's input; fall back to parsing text JSON.

    Returns a dict on success or None if nothing usable was produced (e.g. the
    response was truncated at max_tokens before the tool call completed). The
    caller raises a clear error rather than letting a downstream NoneType crash.
    """
    for block in getattr(response, "content", []) or []:
        if getattr(block, "type", None) == "tool_use" and getattr(block, "name", None) == tool_name:
            inp = getattr(block, "input", None)
            if isinstance(inp, dict):
                return inp
            if isinstance(inp, str) and inp.strip():
                try:
                    return json.loads(inp)
                except json.JSONDecodeError:
                    return None
    # Fallback: some mocked clients may return a text block of JSON.
    text = next(
        (b.text for b in (getattr(response, "content", None) or []) if getattr(b, "type", None) == "text"),
        "",
    )
    if not text or not text.strip():
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None
