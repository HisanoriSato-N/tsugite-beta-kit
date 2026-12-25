"""Stage 6: visual verification loop.

Re-check each annotated image with a vision LLM:
  - each marker is within 30px of its intended target,
  - markers do not cover the labelled text/element,
  - marker ordering matches step order.

Retry up to 3 rounds (minimum 2). Results are appended to verification_log.txt.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..claude_call import create_message
from ..config import settings

try:
    import anthropic  # type: ignore

    _HAVE_ANTHROPIC = True
except Exception:  # pragma: no cover
    anthropic = None  # type: ignore
    _HAVE_ANTHROPIC = False


_VERIFY_PROMPT = """\
あなたは図解マニュアルの品質検査官です。注釈付き画像を検査します。
判定基準（v4.1）:
1. 各赤丸マーカーが、対象（target_label）の位置から30px以内にあるか。
2. マーカーが対象の文字/要素を覆い隠していないか。
3. 番号の並び順がステップ順と一致しているか。

期待される注釈一覧（番号 / 対象）:
{expected}

次のJSONのみを返してください（説明文なし）:
{{
  "passed": true|false,
  "issues": [
    {{"marker_no": 1, "problem": "covers_text|off_target|wrong_order", "detail": "..."}}
  ]
}}
"""


@dataclass
class VerificationResult:
    passed: bool
    issues: List[Dict] = field(default_factory=list)
    rounds: int = 0

    def as_dict(self) -> Dict:
        return {"passed": self.passed, "issues": self.issues, "rounds": self.rounds}


def _expected_block(markers: List[Dict]) -> str:
    lines = [f"  {m.get('marker_no')}: {m.get('target_label')}" for m in markers]
    return "\n".join(lines) if lines else "  (なし)"


def _check_once(
    annotated_png: bytes,
    markers: List[Dict],
    client: "anthropic.Anthropic",
    model: str,
) -> VerificationResult:
    b64 = base64.standard_b64encode(annotated_png).decode("utf-8")
    prompt = _VERIFY_PROMPT.format(expected=_expected_block(markers))
    response = create_message(
        client,
        model=model,
        max_tokens=6000,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/png", "data": b64},
                    },
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    )
    text = next(
        (
            b.text
            for b in (getattr(response, "content", None) or [])
            if getattr(b, "type", None) == "text"
        ),
        "{}",
    )
    try:
        # tolerate fenced or prefixed JSON
        start = text.find("{")
        end = text.rfind("}")
        data = json.loads(text[start : end + 1]) if start >= 0 else {}
    except Exception:
        data = {}
    return VerificationResult(
        passed=bool(data.get("passed", False)),
        issues=data.get("issues", []) or [],
    )


def verify_frame(
    annotated_png: bytes,
    markers: List[Dict],
    client: Optional["anthropic.Anthropic"] = None,
    model: Optional[str] = None,
    min_rounds: Optional[int] = None,
    max_rounds: Optional[int] = None,
) -> VerificationResult:
    """Verify one annotated frame with a single vision-LLM check.

    The annotated image is fixed by the time we get here — the orchestration
    does not re-annotate between rounds — so looping ``max_rounds`` times would
    re-send the *identical* image and burn duplicate API calls (3× cost per
    failing frame) with no corrective mechanism. We therefore perform exactly
    one check. ``min_rounds`` / ``max_rounds`` are retained for API
    compatibility (and for a future re-annotation loop) but no longer cause
    redundant identical calls.
    """
    if not _HAVE_ANTHROPIC:
        raise RuntimeError("anthropic SDK not installed; cannot verify")

    client = client or anthropic.Anthropic(api_key=settings.anthropic_api_key)
    model = model or settings.anthropic_model

    result = _check_once(annotated_png, markers, client, model)
    result.rounds = 1
    return result


def append_log(log_path: str, step_no: str, result: VerificationResult) -> None:
    """Append one verification record to verification_log.txt."""
    line = json.dumps(
        {"step_no": step_no, **result.as_dict()}, ensure_ascii=False
    )
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def format_log_entry(step_no: str, result: VerificationResult) -> str:
    """Return a single verification_log.txt line (for storage-backed writes)."""
    return json.dumps({"step_no": step_no, **result.as_dict()}, ensure_ascii=False)
