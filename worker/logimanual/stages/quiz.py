"""Quiz generation — derive a short comprehension quiz from a structured manual.

Uses the SAME forced tool-use pattern as structure.py (a single ``emit_quiz``
tool whose ``input_schema`` constrains the output). The quiz is a *bonus*
artifact: callers in the pipeline wrap this best-effort and never let a quiz
failure affect the job.

Returns a plain dict matching the frozen contract::

    {"questions": [
        {"question": str, "choices": [str, str, str, str?],
         "answer_index": int, "explanation": str}, ...]}
"""
from __future__ import annotations

import json
from typing import Dict, List, Optional

from ..config import settings

try:  # anthropic is a hard dep at runtime but guard for import-time safety
    import anthropic  # type: ignore

    _HAVE_ANTHROPIC = True
except Exception:  # pragma: no cover
    anthropic = None  # type: ignore
    _HAVE_ANTHROPIC = False


_QUIZ_INSTRUCTION = """\
あなたは物流現場の作業手順書（マニュアル）の理解度を確認するクイズ作成者です。
与えられたマニュアルの手順・急所・安全注意から、作業者の理解度を測る選択式クイズを作成します。

# ルール
- 3〜6問の多肢選択式（各問4択を推奨、最低3択）。
- 各問は正解を1つだけ持ち、answer_index は0始まりの正解インデックス。
- 安全注意（safety_warning）や急所（is_critical）を優先して出題する。
- 設問・選択肢・解説はすべて日本語で簡潔に。
- 解説（explanation）は正解の理由を1〜2文で述べる。
- マニュアル本文から答えられる内容のみを出題し、創作しない。
"""


def _quiz_schema() -> Dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "questions": {
                "type": "array",
                "minItems": 3,
                "maxItems": 6,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "question": {"type": "string"},
                        "choices": {
                            "type": "array",
                            "items": {"type": "string"},
                            "minItems": 3,
                            "maxItems": 4,
                        },
                        "answer_index": {"type": "integer", "minimum": 0},
                        "explanation": {"type": "string"},
                    },
                    "required": ["question", "choices", "answer_index", "explanation"],
                },
            }
        },
        "required": ["questions"],
    }


def _sections_from(structured_manual_or_sections) -> List[Dict]:
    """Accept either a StructuredManual-like object or a raw sections list."""
    obj = structured_manual_or_sections
    if isinstance(obj, list):
        return obj
    sections = getattr(obj, "sections", None)
    if isinstance(sections, list):
        return sections
    return []


def _summarize_manual(structured_manual_or_sections) -> str:
    """Flatten the manual into a compact text the LLM can quiz against."""
    obj = structured_manual_or_sections
    title = getattr(obj, "title", None) or "作業マニュアル"
    lines: List[str] = [f"# タイトル: {title}"]
    for sec in _sections_from(obj):
        if not isinstance(sec, dict):
            continue
        sec_title = sec.get("title") or ""
        kind = sec.get("kind") or ""
        lines.append(f"\n## セクション: {sec_title} ({kind})")
        body = sec.get("body_md")
        if body:
            lines.append(str(body))
        for st in sec.get("steps") or []:
            if not isinstance(st, dict):
                continue
            no = st.get("step_no") or ""
            st_title = st.get("title") or ""
            desc = st.get("description_md") or st.get("description") or ""
            lines.append(f"- 手順{no}: {st_title} — {desc}")
            sw = st.get("safety_warning")
            if sw:
                lines.append(f"  ⚠安全注意: {sw}")
            if st.get("is_critical"):
                lines.append("  ★急所★")
    return "\n".join(lines)


def _extract_tool_input(response, tool_name: str) -> Optional[Dict]:
    """Pull the forced tool_use block's input (mirrors structure._extract_tool_input)."""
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


def _well_formed_questions(data: Optional[Dict]) -> List[Dict]:
    """Keep only structurally valid questions (defensive against LLM drift)."""
    if not isinstance(data, dict):
        return []
    out: List[Dict] = []
    for q in data.get("questions") or []:
        if not isinstance(q, dict):
            continue
        question = q.get("question")
        choices = q.get("choices")
        answer_index = q.get("answer_index")
        explanation = q.get("explanation") or ""
        if not isinstance(question, str) or not question.strip():
            continue
        if not isinstance(choices, list) or len(choices) < 2:
            continue
        choices = [str(c) for c in choices if isinstance(c, (str, int, float))]
        if len(choices) < 2:
            continue
        if not isinstance(answer_index, int) or not (0 <= answer_index < len(choices)):
            continue
        out.append(
            {
                "question": question,
                "choices": choices,
                "answer_index": answer_index,
                "explanation": str(explanation),
            }
        )
    return out


def generate_quiz(
    structured_manual_or_sections,
    client: Optional["anthropic.Anthropic"] = None,
    model: Optional[str] = None,
) -> Dict:
    """Generate a comprehension quiz dict from a manual.

    ``client`` may be injected (tests/mocks). Returns ``{"questions": [...]}``;
    on any problem (no client, malformed output) returns an empty-questions dict
    rather than raising — but the caller should still wrap this best-effort.
    """
    if client is None:
        if not _HAVE_ANTHROPIC:
            return {"questions": []}
        client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    model = model or settings.anthropic_model

    emit_tool = {
        "name": "emit_quiz",
        "description": "マニュアルの理解度確認クイズを出力する",
        "input_schema": _quiz_schema(),
    }
    summary = _summarize_manual(structured_manual_or_sections)
    response = client.messages.create(
        model=model,
        max_tokens=4096,
        system=_QUIZ_INSTRUCTION,
        tools=[emit_tool],
        tool_choice={"type": "tool", "name": "emit_quiz"},
        messages=[
            {
                "role": "user",
                "content": (
                    "以下のマニュアル内容から理解度確認クイズを作成してください。\n\n"
                    + summary
                ),
            }
        ],
    )
    data = _extract_tool_input(response, tool_name="emit_quiz")
    return {"questions": _well_formed_questions(data)}
