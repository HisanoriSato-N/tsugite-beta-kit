"""対話で直す（箇所を選んで頼む）— 第1版（設計は docs/CHAT_EDIT_DESIGN.md）。

流れ：
  1. 手順カードを選んで「ここをこう直して」と頼む（POST /manuals/{id}/edit-proposals）
     - mode=ai   : AI が変更案を作る（ANTHROPIC_API_KEY が無ければ 503）
     - mode=manual: 人が書いた直しをそのまま変更案にする（AI を使わない）
  2. 変更案は before / after の差分で返す。本体はまだ変えない
  3. 人が「反映」を押す（POST /edit-proposals/{pid}/apply）
     → 直す前の中身を版として残し、版を1つ上げ、PDF・MD・HTML を作り直す
  4. 元に戻すは /manuals/{id}/revisions/{rev}/restore（library.py）

AI は本体を直接書き換えない。反映は必ず人の操作。対話の記録（誰が・どの版で・何を頼み・
どう直したか）は edit_proposals と manual_revisions に残る。
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import platform_core as pc
from ..auth import optional_user
from ..config import settings
from ..db import AppUser, EditProposal, ManualStep, get_db
from .library import load_editable, load_readable

log = logging.getLogger("logimanual.api.chat_edit")

router = APIRouter(tags=["chat-edit"])

EDITABLE_STEP_FIELDS = ("title", "description_md", "safety_warning", "op_box_md", "is_critical")
FIELD_LABEL_JA = {
    "title": "手順の題名",
    "description_md": "説明",
    "safety_warning": "注意書き（⚠）",
    "op_box_md": "操作",
    "is_critical": "急所（★）",
}
MAX_INSTRUCTION = 1000


class ProposalIn(BaseModel):
    target_kind: Literal["step"] = "step"
    target_id: uuid.UUID
    instruction: str = Field(min_length=1, max_length=MAX_INSTRUCTION)
    mode: Literal["ai", "manual"] = "ai"
    # mode=manual のとき、直したあとの値（変える欄だけ）
    after: Optional[Dict[str, Any]] = None


class FieldDiff(BaseModel):
    field: str
    label: str
    before: Any = None
    after: Any = None


class ProposalOut(BaseModel):
    id: uuid.UUID
    manual_id: uuid.UUID
    target_kind: str
    target_id: Optional[uuid.UUID] = None
    target_label: Optional[str] = None
    instruction: str
    explanation: Optional[str] = None
    diffs: List[FieldDiff]
    base_revision: int
    status: str
    applied_revision: Optional[int] = None
    source: str
    stale: bool = False  # 提案の後で本体が直された（反映すると上書きになる）
    created_at: datetime


def _step_values(step: ManualStep) -> dict:
    return {f: getattr(step, f) for f in EDITABLE_STEP_FIELDS}


def _clean_after(after: Dict[str, Any] | None, before: dict) -> dict:
    out: dict = {}
    for f, v in (after or {}).items():
        if f not in EDITABLE_STEP_FIELDS:
            continue
        if f == "is_critical":
            v = bool(v)
        elif v is not None:
            v = str(v).strip()
            if f == "title" and not v:
                continue
            if f != "title" and v == "":
                v = None
        if v != before.get(f):
            out[f] = v
    return out


def _out(p: EditProposal, current_revision: int, step: ManualStep | None = None) -> ProposalOut:
    before = p.before_json or {}
    after = p.after_json or {}
    return ProposalOut(
        id=p.id,
        manual_id=p.manual_id,
        target_kind=p.target_kind,
        target_id=p.target_id,
        target_label=(f"手順 {step.step_no or ''} {step.title}".strip() if step is not None else None),
        instruction=p.instruction,
        explanation=p.explanation,
        diffs=[
            FieldDiff(field=f, label=FIELD_LABEL_JA.get(f, f), before=before.get(f), after=after[f])
            for f in after
        ],
        base_revision=p.base_revision,
        status=p.status,
        applied_revision=p.applied_revision,
        source=p.source,
        stale=p.status == "proposed" and p.base_revision != current_revision,
        created_at=p.created_at,
    )


# --------------------------------------------------------------------------
# AI で変更案を作る
# --------------------------------------------------------------------------
_EMIT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "直したあとの手順の題名（変えないなら元のまま）"},
        "description_md": {"type": "string", "description": "直したあとの説明（Markdown）"},
        "safety_warning": {"type": "string", "description": "直したあとの注意書き。無しにするなら空文字"},
        "op_box_md": {"type": "string", "description": "直したあとの操作（❶ … → ❷ …）"},
        "is_critical": {"type": "boolean", "description": "急所（★）か"},
        "explanation": {"type": "string", "description": "何をどう直したかを日本語で1〜2文"},
    },
    "required": ["title", "description_md", "explanation"],
}


def chat_edit_model() -> str:
    return os.getenv("CHAT_EDIT_MODEL", "") or settings.ANTHROPIC_MODEL


def ai_propose_step(manual_title: str, step: dict, context: dict, instruction: str) -> dict:
    """AI に1つの手順の変更案を作らせる。失敗したら RuntimeError（呼び出し側で 503）。"""
    if not settings.ANTHROPIC_API_KEY:
        raise RuntimeError("AI の直し（ANTHROPIC_API_KEY）が設定されていません。手で直す欄をお使いください")
    try:
        import anthropic  # lazy import
    except Exception as exc:  # pragma: no cover
        raise RuntimeError("anthropic SDK がありません") from exc

    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
    system = (
        "あなたは現場（製造・物流・建設・食品・清掃・保守など）の作業マニュアルの編集者です。"
        "利用者が選んだ1つの手順だけを、利用者の頼みどおりに直します。"
        "頼まれていない欄は元の文のまま返します。事実（数値・道具名・順番）を勝手に作りません。"
        "読み手は新人や日本語が母語でない作業者です。短く、やさしい言葉にします。"
        "マーカー記号（❶❷❸・★・⚠）はそのまま残します。"
    )
    payload = {
        "manual_title": manual_title,
        "selected_step": step,
        "previous_step_title": context.get("prev"),
        "next_step_title": context.get("next"),
        "instruction": instruction,
    }
    try:
        resp = client.messages.create(
            model=chat_edit_model(),
            max_tokens=2048,
            system=system,
            tools=[{"name": "emit_step_edit", "description": "直したあとの手順", "input_schema": _EMIT_SCHEMA}],
            tool_choice={"type": "tool", "name": "emit_step_edit"},
            messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
        )
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"AI の呼び出しに失敗しました: {exc}") from exc
    for block in getattr(resp, "content", []) or []:
        if getattr(block, "type", None) == "tool_use":
            inp = getattr(block, "input", None)
            if isinstance(inp, dict):
                return inp
    raise RuntimeError("AI から使える答えが返りませんでした")


def _neighbors(step: ManualStep) -> dict:
    steps = sorted(step.section.steps, key=lambda s: s.order_idx) if step.section else []
    idx = next((i for i, s in enumerate(steps) if s.id == step.id), -1)
    return {
        "prev": steps[idx - 1].title if idx > 0 else None,
        "next": steps[idx + 1].title if 0 <= idx < len(steps) - 1 else None,
    }


# --------------------------------------------------------------------------
# エンドポイント
# --------------------------------------------------------------------------
@router.post("/manuals/{manual_id}/edit-proposals", response_model=ProposalOut, status_code=201)
def create_proposal(
    manual_id: uuid.UUID,
    body: ProposalIn,
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(optional_user),
) -> ProposalOut:
    manual = load_editable(db, manual_id, user)
    step = db.get(ManualStep, body.target_id)
    if step is None or step.section is None or step.section.manual_id != manual.id:
        raise HTTPException(status_code=404, detail="step not found")
    before = _step_values(step)

    if body.mode == "manual":
        after = _clean_after(body.after, before)
        explanation = "手で直した案"
        source = "manual"
    else:
        try:
            raw = ai_propose_step(manual.title, before, _neighbors(step), body.instruction.strip())
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        explanation = pc.clean_text(raw.pop("explanation", None), 400)
        after = _clean_after(raw, before)
        source = "ai"
    if not after:
        raise HTTPException(status_code=422, detail="変わるところがありません。頼み方を変えてもう一度お試しください")

    p = EditProposal(
        manual_id=manual.id,
        target_kind="step",
        target_id=step.id,
        instruction=body.instruction.strip(),
        before_json={f: before[f] for f in after},
        after_json=after,
        explanation=explanation,
        base_revision=manual.revision,
        status="proposed",
        source=source,
        created_by=user.id if user is not None else None,
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return _out(p, manual.revision, step)


@router.get("/manuals/{manual_id}/edit-proposals", response_model=List[ProposalOut])
def list_proposals(
    manual_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(optional_user),
) -> List[ProposalOut]:
    manual = load_readable(db, manual_id, user)
    rows = db.execute(
        select(EditProposal)
        .where(EditProposal.manual_id == manual.id)
        .order_by(EditProposal.created_at.desc())
        .limit(100)
    ).scalars().all()
    return [_out(p, manual.revision, db.get(ManualStep, p.target_id) if p.target_id else None) for p in rows]


def _load_proposal(db: Session, proposal_id: uuid.UUID) -> EditProposal:
    p = db.get(EditProposal, proposal_id)
    if p is None:
        raise HTTPException(status_code=404, detail="proposal not found")
    return p


@router.post("/edit-proposals/{proposal_id}/apply", response_model=ProposalOut)
def apply_proposal(
    proposal_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(optional_user),
) -> ProposalOut:
    """変更案を本体に反映する（人の操作）。直す前の中身を版として残し、版を1つ上げる。"""
    p = _load_proposal(db, proposal_id)
    manual = load_editable(db, p.manual_id, user)
    if p.status != "proposed":
        raise HTTPException(status_code=409, detail="この案はもう反映または見送り済みです")
    step = db.get(ManualStep, p.target_id) if p.target_id else None
    if step is None:
        raise HTTPException(status_code=404, detail="直す手順が見つかりません（消された可能性があります）")
    full = db.execute(pc.full_manual_stmt(manual.id)).scalar_one()
    label = f"手順 {step.step_no or ''}「{step.title}」".strip()
    who = "AI の案" if p.source == "ai" else "手での直し"
    pc.record_revision(db, full, user, f"{label}を直す（{who}：{p.instruction[:80]}）")
    for f, v in (p.after_json or {}).items():
        if f in EDITABLE_STEP_FIELDS:
            setattr(step, f, v)
    new_rev = pc.bump_revision(db, full)
    p.status = "applied"
    p.applied_revision = new_rev
    db.commit()
    pc.enqueue_rerender(full.id)
    db.refresh(p)
    return _out(p, new_rev, step)


@router.post("/edit-proposals/{proposal_id}/reject", response_model=ProposalOut)
def reject_proposal(
    proposal_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(optional_user),
) -> ProposalOut:
    p = _load_proposal(db, proposal_id)
    manual = load_editable(db, p.manual_id, user)
    if p.status != "proposed":
        raise HTTPException(status_code=409, detail="この案はもう反映または見送り済みです")
    p.status = "rejected"
    db.commit()
    db.refresh(p)
    return _out(p, manual.revision, db.get(ManualStep, p.target_id) if p.target_id else None)
