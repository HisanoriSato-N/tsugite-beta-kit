"""AIに質問（出典つき）の API。仕組みは app/qa.py。"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import qa
from ..auth import require_role, require_user
from ..db import AppUser, QaLog, get_db

router = APIRouter(prefix="/qa", tags=["qa"])


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=qa.MAX_QUESTION)


class Citation(BaseModel):
    id: str
    manual_id: str
    manual_title: str
    step_id: Optional[str] = None
    step_no: Optional[str] = None
    step_title: Optional[str] = None
    t: Optional[float] = None
    url: str


class AskOut(BaseModel):
    question: str
    mode: str  # ai / search_only / not_found
    found: bool
    answer: Optional[str] = None
    citations: List[Citation] = []
    related: List[Citation] = []
    message: Optional[str] = None
    log_id: str
    used: int
    limit: int
    remaining: int


class UsageOut(BaseModel):
    used: int
    limit: int
    remaining: int


class QaLogOut(BaseModel):
    id: str
    question: str
    answer: Optional[str] = None
    found: bool
    mode: str
    citations: list = []
    created_at: datetime


@router.get("/usage", response_model=UsageOut)
def usage(db: Session = Depends(get_db), user: AppUser = Depends(require_user)) -> UsageOut:
    used = qa.used_today(db, user.tenant_id)
    limit = qa.daily_limit(db, user.tenant_id)
    return UsageOut(used=used, limit=limit, remaining=max(0, limit - used))


@router.post("/ask", response_model=AskOut)
def ask(body: AskIn, db: Session = Depends(get_db), user: AppUser = Depends(require_user)) -> AskOut:
    """その会社の公開マニュアルだけから答える。出典の無い答えは返さない。"""
    if not body.question.strip():
        raise HTTPException(status_code=422, detail="質問を入れてください")
    limit = qa.daily_limit(db, user.tenant_id)
    used = qa.used_today(db, user.tenant_id)
    if used >= limit:
        raise HTTPException(
            status_code=429,
            detail=f"今日の質問の上限（{limit}回）に達しました。明日またお使いください。",
        )
    out = qa.ask(db, user, body.question)
    used += 1
    return AskOut(**out, used=used, limit=limit, remaining=max(0, limit - used))


@router.get("/logs", response_model=List[QaLogOut])
def logs(
    found: Optional[bool] = None,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role("reviewer")),
) -> List[QaLogOut]:
    """会社の質問の記録（新しい順）。found=false で「見つからなかった質問」だけ。"""
    stmt = select(QaLog).where(QaLog.tenant_id == user.tenant_id)
    if found is not None:
        stmt = stmt.where(QaLog.found == found)
    rows = db.execute(stmt.order_by(QaLog.created_at.desc()).limit(limit)).scalars().all()
    return [
        QaLogOut(id=str(r.id), question=r.question, answer=r.answer, found=r.found, mode=r.mode,
                 citations=list(r.citations or []), created_at=r.created_at)
        for r in rows
    ]
