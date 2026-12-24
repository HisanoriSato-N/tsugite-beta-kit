"""検索の記録の画面。管理者だけ・自分の会社の分だけ。"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import insights
from ..auth import require_user
from ..db import AppUser, get_db

router = APIRouter(prefix="/insights", tags=["insights"])


class InsightRow(BaseModel):
    query: str
    count: int
    zero_count: int = 0
    last_at: Optional[str] = None


class InsightsOut(BaseModel):
    days: int
    search_total: int
    search_zero_total: int
    qa_not_found_total: int
    top_queries: List[InsightRow]
    zero_result_queries: List[InsightRow]
    qa_not_found: List[InsightRow]


def require_admin(user: AppUser = Depends(require_user)) -> AppUser:
    if user.role != "admin" or not user.tenant_id:
        raise HTTPException(status_code=403, detail="検索の記録は、会社の管理者だけが見られます")
    return user


@router.get("/search", response_model=InsightsOut)
def search_insights(
    days: int = Query(default=30, ge=1, le=365),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_admin),
) -> InsightsOut:
    """よく探された言葉・見つからなかった言葉・AI への質問の「見当たりません」（自分の会社の分だけ）。"""
    return InsightsOut.model_validate(insights.build_insights(db, user.tenant_id, days=days))
