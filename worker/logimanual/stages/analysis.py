"""Work analysis — per-step time/cost from video timestamps + AI 時短 suggestions.

Two layers, deliberately separated:

  1. **Deterministic timing** (:func:`compute_step_times`): each step's duration
     is measured from the video itself — step N runs from its ``timestamp_sec``
     to the next step's, and the last step to the end of the video. No LLM.
  2. **AI kaizen suggestions** (:func:`generate_suggestions`): the structured
     manual + measured durations go to the LLM through TWO industry-universal
     lenses in one call — speed (ECRS) and quality (poka-yoke / standardize /
     inspection / 5S / skill) — using the SAME forced tool-use pattern as
     quiz.py. The frameworks are deliberately industry-neutral so the engine
     works for any blue-collar work (製造・物流・建設・調理・清掃・保全…).
     Suggestions must never compromise safety, and claimed speed savings are
     clamped to the step's measured time.

Both are *bonus* artifacts: callers in the pipeline wrap this best-effort and
never let an analysis failure affect the job.

Artifact contract (``outputs/{manual_id}/work_analysis.json``)::

    {"version": 1,
     "total_cycle_sec": 95.5, "hourly_rate_jpy": 1200, "total_cost_jpy": 32,
     "steps": [{"step_no","title","start_sec","duration_sec","share_pct",
                "cost_jpy","is_critical","is_bottleneck"}],
     "suggestions": [{"target_step_no","category","category_ja","title",
                      "proposal","expected_savings_sec","difficulty",
                      "difficulty_ja","rationale","caution"}],
     "expected_savings_sec_total": 25.0,
     "expected_cycle_after_sec": 70.5,
     "expected_savings_cost_jpy": 8,
     "generated_by": "model-id or null"}
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

from ..claude_call import create_message, model_label
from ..config import settings
from .quiz import _extract_tool_input, _summarize_manual

try:  # anthropic is a hard dep at runtime but guard for import-time safety
    import anthropic  # type: ignore

    _HAVE_ANTHROPIC = True
except Exception:  # pragma: no cover
    anthropic = None  # type: ignore
    _HAVE_ANTHROPIC = False

log = logging.getLogger("logimanual.analysis")


# Suggestion kinds: speed (ECRS 時短) and quality (QC 品質アップ). Both
# frameworks are industry-universal IE/QC methods, so the same engine covers
# any blue-collar work (製造・物流・建設・調理・清掃・設備保全…).
_KIND_JA = {"speed": "時短", "quality": "品質"}

# speed: ECRS categories.
_SPEED_CATEGORY_JA = {
    "eliminate": "なくす（E）",
    "combine": "まとめる（C）",
    "rearrange": "順序を変える（R）",
    "simplify": "簡単にする（S）",
}
# quality: mistake-proofing / standardization / inspection / 5S / skill.
_QUALITY_CATEGORY_JA = {
    "poka_yoke": "ポカヨケ（ミス防止）",
    "standardize": "標準化・定位置化",
    "inspection": "確認・検査の強化",
    "environment": "作業環境・5S",
    "skill": "教育・習熟支援",
}
# Backward-compat view (old artifacts/tests refer to the flat map).
_CATEGORY_JA = {**_SPEED_CATEGORY_JA, **_QUALITY_CATEGORY_JA}
_DIFFICULTY_JA = {
    "low": "すぐできる",
    "medium": "準備が必要",
    "high": "投資が必要",
}


# --------------------------------------------------------------------------- #
# Deterministic timing
# --------------------------------------------------------------------------- #
def compute_step_times(
    steps: List[Dict], video_duration_sec: Optional[float]
) -> List[Dict]:
    """Measure each step's duration from the video timeline.

    ``steps``: [{step_no, title, timestamp_sec, is_critical}] in manual order.
    Duration of step N = next timed step's start - N's start; the last timed
    step runs to the end of the video (when the duration is known). Steps
    without a usable timestamp are kept (so the table stays complete) but get
    ``duration_sec: None`` and are excluded from shares/bottleneck.
    """
    out: List[Dict] = []
    timed: List[Dict] = []
    for st in steps or []:
        if not isinstance(st, dict):
            continue
        ts = st.get("timestamp_sec")
        row = {
            "step_no": str(st.get("step_no") or ""),
            "title": str(st.get("title") or ""),
            "start_sec": float(ts) if isinstance(ts, (int, float)) else None,
            "duration_sec": None,
            "share_pct": None,
            "is_critical": bool(st.get("is_critical")),
            "is_bottleneck": False,
        }
        out.append(row)
        if row["start_sec"] is not None:
            timed.append(row)

    timed.sort(key=lambda r: r["start_sec"])
    for i, row in enumerate(timed):
        if i + 1 < len(timed):
            row["duration_sec"] = round(max(0.0, timed[i + 1]["start_sec"] - row["start_sec"]), 1)
        elif isinstance(video_duration_sec, (int, float)) and video_duration_sec > 0:
            row["duration_sec"] = round(max(0.0, float(video_duration_sec) - row["start_sec"]), 1)

    known = [r for r in timed if r["duration_sec"] is not None]
    total = sum(r["duration_sec"] for r in known)
    if total > 0:
        for r in known:
            r["share_pct"] = round(100.0 * r["duration_sec"] / total, 1)
        longest = max(r["duration_sec"] for r in known)
        avg = total / len(known)
        # Flag the longest step(s) as bottleneck only when they meaningfully
        # stand out (>= 1.25x average) — with near-uniform durations (e.g. a
        # fixed sampling grid) a "bottleneck" label would be noise.
        if len(known) >= 2 and longest >= 1.25 * avg:
            for r in known:
                r["is_bottleneck"] = r["duration_sec"] >= longest
    return out


# --------------------------------------------------------------------------- #
# AI kaizen suggestions (forced tool-use)
# --------------------------------------------------------------------------- #
_KAIZEN_INSTRUCTION = """\
あなたは現場作業（製造・物流・倉庫・建設・調理・清掃・設備保全など、あらゆるブルーカラーワーク）の
IE（生産技術）と品質管理（QC）の改善専門家です。
作業マニュアルと各手順の実測時間（動画から計測）をもとに、2種類の改善提案を作成します。

# 提案の種類（kind）
1. speed（時短）— ECRS原則で作業時間を短縮する
   - eliminate（なくす）: その手順自体を省けないか
   - combine（まとめる）: 複数の手順を同時・一括でできないか
   - rearrange（順序を変える）: 順序や配置を変えて手待ち・持ち替えを減らせないか
   - simplify（簡単にする）: 治具・定位置化・標準化でその手順を楽にできないか
2. quality（品質アップ）— ミス・ばらつき・不良を減らす
   - poka_yoke: ミスが物理的に起きない/起きたら即気づく仕組み
   - standardize: 標準化・定位置化・見える化（限度見本・マーキング等）
   - inspection: 確認・検査ポイントの追加や強化（ダブルチェック・指差呼称等）
   - environment: 作業環境・5S・照明・動線の改善
   - skill: 教育・習熟を早める工夫（練習法・コツの言語化）

# ルール
- speed を2〜4件、quality を2〜4件（合計4〜8件）。
- 実測時間が長い手順（ボトルネック）と★急所★の手順を優先して分析する。
- **安全を損なう提案は絶対にしない**。安全に関わる手順に触れる場合は caution に影響と対策を必ず書く。
- speed の expected_savings_sec は現実的に見積もる（対象手順の実測時間の半分以下を目安。超過は不可）。
  quality の expected_savings_sec は 0 でよい。
- quality の expected_effect には「どんなミス・不良・ばらつきが減るか」を1文で必ず書く。
- proposal は業種を問わず現場の新人でも実行手順がわかる具体性で書く（道具・配置・動作・表示物レベル）。
- rationale には「なぜ効くのか」の根拠を1〜2文で書く。
- マニュアルにない工程を創作しない。対象は必ず実在する手順の step_no を指す。
"""


def _made_by(client, model) -> str:
    if "emit_kaizen" in getattr(client, "wrote", ()):
        return client.model
    return model_label(model or settings.anthropic_model)


def _kaizen_schema() -> Dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "suggestions": {
                "type": "array",
                "minItems": 4,
                "maxItems": 8,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "kind": {"type": "string", "enum": ["speed", "quality"]},
                        "target_step_no": {"type": "string"},
                        "category": {
                            "type": "string",
                            "enum": [
                                "eliminate", "combine", "rearrange", "simplify",
                                "poka_yoke", "standardize", "inspection",
                                "environment", "skill",
                            ],
                        },
                        "title": {"type": "string"},
                        "proposal": {"type": "string"},
                        "expected_savings_sec": {"type": "number", "minimum": 0},
                        "expected_effect": {"type": ["string", "null"]},
                        "difficulty": {"type": "string", "enum": ["low", "medium", "high"]},
                        "rationale": {"type": "string"},
                        "caution": {"type": ["string", "null"]},
                    },
                    "required": [
                        "kind",
                        "target_step_no",
                        "category",
                        "title",
                        "proposal",
                        "expected_savings_sec",
                        "expected_effect",
                        "difficulty",
                        "rationale",
                        "caution",
                    ],
                },
            }
        },
        "required": ["suggestions"],
    }


def _timing_text(step_times: List[Dict], total_cycle_sec: Optional[float]) -> str:
    lines = ["# 実測時間（動画計測）"]
    for r in step_times:
        if r.get("duration_sec") is None:
            continue
        mark = "（★急所）" if r.get("is_critical") else ""
        bn = "【最長=ボトルネック】" if r.get("is_bottleneck") else ""
        lines.append(
            f"- 手順{r['step_no']}: {r['title']}{mark} — {r['duration_sec']:.1f}秒 {bn}"
        )
    if total_cycle_sec:
        lines.append(f"- 合計サイクルタイム: {total_cycle_sec:.1f}秒/個")
    return "\n".join(lines)


def _well_formed_suggestions(
    data: Optional[Dict], step_times: List[Dict]
) -> List[Dict]:
    """Keep only structurally valid suggestions; clamp savings to reality."""
    if not isinstance(data, dict):
        return []
    dur_by_no = {
        r["step_no"]: r["duration_sec"]
        for r in step_times
        if r.get("duration_sec") is not None
    }
    valid_nos = {r["step_no"] for r in step_times if r.get("step_no")}
    out: List[Dict] = []
    for sg in data.get("suggestions") or []:
        if not isinstance(sg, dict):
            continue
        title = sg.get("title")
        proposal = sg.get("proposal")
        if not isinstance(title, str) or not title.strip():
            continue
        if not isinstance(proposal, str) or not proposal.strip():
            continue
        category = sg.get("category")
        kind = sg.get("kind")
        # kind omitted / invalid -> infer from the category family so old
        # payloads (pre-quality-lens) keep validating as speed suggestions.
        if kind not in _KIND_JA:
            kind = "quality" if category in _QUALITY_CATEGORY_JA else "speed"
        cat_map = _QUALITY_CATEGORY_JA if kind == "quality" else _SPEED_CATEGORY_JA
        if category not in cat_map:
            category = "standardize" if kind == "quality" else "simplify"
        difficulty = sg.get("difficulty")
        if difficulty not in _DIFFICULTY_JA:
            difficulty = "medium"
        target = str(sg.get("target_step_no") or "")
        if valid_nos and target not in valid_nos:
            # Unknown step reference — keep the idea but drop the bad anchor.
            target = ""
        if kind == "quality":
            # Quality gains are qualitative; keep savings out of the cycle math
            # so time totals never double-count soft estimates.
            savings = 0.0
        else:
            try:
                savings = max(0.0, float(sg.get("expected_savings_sec") or 0.0))
            except (TypeError, ValueError):
                savings = 0.0
            # A saving can never exceed the step's measured time (80% headroom).
            dur = dur_by_no.get(target)
            if dur is not None:
                savings = min(savings, round(dur * 0.8, 1))
        effect = sg.get("expected_effect")
        effect = str(effect).strip() if isinstance(effect, str) and effect.strip() else None
        caution = sg.get("caution")
        out.append(
            {
                "kind": kind,
                "kind_ja": _KIND_JA[kind],
                "target_step_no": target,
                "category": category,
                "category_ja": cat_map[category],
                "title": title.strip(),
                "proposal": proposal.strip(),
                "expected_savings_sec": round(savings, 1),
                "expected_effect": effect,
                "difficulty": difficulty,
                "difficulty_ja": _DIFFICULTY_JA[difficulty],
                "rationale": str(sg.get("rationale") or "").strip(),
                "caution": str(caution).strip() if isinstance(caution, str) and caution.strip() else None,
            }
        )
    return out


def generate_suggestions(
    structured_manual_or_sections,
    step_times: List[Dict],
    total_cycle_sec: Optional[float],
    client: Optional["anthropic.Anthropic"] = None,
    model: Optional[str] = None,
) -> List[Dict]:
    """Ask the LLM for ECRS 時短 suggestions. Returns [] on any problem."""
    if client is None:
        if not _HAVE_ANTHROPIC or not settings.anthropic_api_key:
            return []
        client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    model = model or settings.anthropic_model

    emit_tool = {
        "name": "emit_kaizen",
        "description": "作業の時短改善提案（ECRS）を出力する",
        "input_schema": _kaizen_schema(),
    }
    summary = _summarize_manual(structured_manual_or_sections)
    timing = _timing_text(step_times, total_cycle_sec)
    response = create_message(
        client,
        model=model,
        max_tokens=12000,
        system=_KAIZEN_INSTRUCTION,
        tool=emit_tool,
        messages=[
            {
                "role": "user",
                "content": (
                    "以下のマニュアルと実測時間から、時短改善提案を作成してください。\n\n"
                    + timing
                    + "\n\n"
                    + summary
                ),
            }
        ],
    )
    data = _extract_tool_input(response, tool_name="emit_kaizen")
    return _well_formed_suggestions(data, step_times)


# --------------------------------------------------------------------------- #
# Assembly
# --------------------------------------------------------------------------- #
def _cost_jpy(duration_sec: Optional[float], hourly_rate_jpy: int) -> Optional[int]:
    if duration_sec is None:
        return None
    return int(round(duration_sec / 3600.0 * hourly_rate_jpy))


def build_analysis(
    steps: List[Dict],
    video_duration_sec: Optional[float],
    structured=None,
    client: Optional["anthropic.Anthropic"] = None,
    model: Optional[str] = None,
    hourly_rate_jpy: Optional[int] = None,
    with_suggestions: bool = True,
) -> Dict:
    """Full work-analysis dict (timing always; suggestions best-effort).

    ``structured`` is the StructuredManual (or raw sections list) used as the
    LLM's context; when None or ``with_suggestions=False`` the suggestions
    list is simply empty — timing/cost still work without any LLM.
    """
    rate = int(hourly_rate_jpy or settings.hourly_rate_jpy)
    step_times = compute_step_times(steps, video_duration_sec)
    known = [r for r in step_times if r["duration_sec"] is not None]
    total_cycle = round(sum(r["duration_sec"] for r in known), 1) if known else None

    for r in step_times:
        r["cost_jpy"] = _cost_jpy(r["duration_sec"], rate)

    # suggestions_status makes an empty list explainable in the UI instead of
    # silent: ok / empty (tried, nothing usable) / llm_unavailable (no client
    # configured, or suggestions skipped).
    suggestions: List[Dict] = []
    status = "llm_unavailable"
    if with_suggestions and structured is not None and known:
        llm_ready = client is not None or (_HAVE_ANTHROPIC and bool(settings.anthropic_api_key))
        if llm_ready:
            try:
                suggestions = generate_suggestions(
                    structured, step_times, total_cycle, client=client, model=model
                )
                status = "ok" if suggestions else "empty"
            except Exception:  # noqa: BLE001 - suggestions are a bonus on a bonus
                log.warning("kaizen suggestion generation failed", exc_info=True)
                suggestions = []
                status = "empty"

    # Cycle-time math counts only the speed lens (quality gains are qualitative).
    savings_total = round(
        sum(s["expected_savings_sec"] for s in suggestions if s.get("kind") != "quality"), 1
    )
    after = None
    if total_cycle is not None:
        after = round(max(0.0, total_cycle - savings_total), 1)

    return {
        "version": 2,
        "total_cycle_sec": total_cycle,
        "hourly_rate_jpy": rate,
        "total_cost_jpy": _cost_jpy(total_cycle, rate),
        "steps": step_times,
        "suggestions": suggestions,
        "suggestions_status": status,
        "expected_savings_sec_total": savings_total,
        "expected_cycle_after_sec": after,
        "expected_savings_cost_jpy": _cost_jpy(savings_total, rate) if savings_total else None,
        "generated_by": _made_by(client, model) if suggestions else None,
    }
