"""検索の記録。

- 横断検索（GET /manuals?q=）の言葉を、ログイン中の会社の人の分だけ記録する（search_logs）。
  打つたびに検索が走るので、同じ人が60秒以内に続けて打った「前の言葉を伸ばした／縮めた」検索は
  1件にまとめる（「て」「てー」「てーぷ」を3件にしない）。
- 管理者の画面用に、よく探された言葉・見つからなかった言葉・AI への質問の「見当たりません」をまとめる。
  どれも会社ごとに分ける（ほかの会社の記録は数にも入れない）。
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import AppUser, QaLog, SearchLog

log = logging.getLogger("logimanual.api.insights")

MERGE_WINDOW_SEC = 60
MAX_QUERY_CHARS = 200
TOP_N = 20
MAX_ROWS = 5000  # 集計に読む行の上限（会社ごと・期間内）


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _related(a: str, b: str) -> bool:
    """続けて打った検索か（前の言葉を伸ばした・縮めた・同じ）。"""
    return a.startswith(b) or b.startswith(a)


def record_search(db: Session, user: AppUser | None, query: str | None, normalized: str,
                  result_count: int) -> None:
    """横断検索の言葉を記録する。会社の無い人・空の検索は記録しない。失敗しても検索は止めない。"""
    if user is None or not getattr(user, "tenant_id", None):
        return
    q = (query or "").strip()[:MAX_QUERY_CHARS]
    norm = (normalized or "").strip()[:MAX_QUERY_CHARS]
    if not q or not norm:
        return
    try:
        last = db.execute(
            select(SearchLog)
            .where(SearchLog.tenant_id == user.tenant_id, SearchLog.user_id == user.id)
            .order_by(SearchLog.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        now = _now()
        if (
            last is not None
            and (now - (_aware(last.created_at) or now)).total_seconds() <= MERGE_WINDOW_SEC
            and _related(norm, last.normalized)
        ):
            last.query, last.normalized, last.result_count, last.created_at = q, norm, int(result_count), now
        else:
            db.add(SearchLog(tenant_id=user.tenant_id, user_id=user.id, query=q, normalized=norm,
                             result_count=int(result_count), created_at=now))
        db.commit()
    except Exception:  # noqa: BLE001 - 記録の失敗で検索を止めない
        db.rollback()
        log.warning("search log write failed", exc_info=True)


def _group(rows: list[tuple[str, str, int | None, datetime | None]]) -> list[dict[str, Any]]:
    """(表示の言葉, 正規化した言葉, 件数, 時刻) を正規化した言葉ごとにまとめる。新しい順の表示の言葉を代表にする。"""
    g: dict[str, dict[str, Any]] = defaultdict(lambda: {"count": 0, "zero": 0, "last_at": None, "query": ""})
    for shown, norm, results, at in rows:
        e = g[norm]
        e["count"] += 1
        if results == 0:
            e["zero"] += 1
        at = _aware(at)
        if e["last_at"] is None or (at and at > e["last_at"]):
            e["last_at"], e["query"] = at, shown
            e["last_results"] = results
    return [{"normalized": k, **v} for k, v in g.items()]


def build_insights(db: Session, tenant_id, days: int = 30) -> dict[str, Any]:
    since = _now() - timedelta(days=days)
    srows = db.execute(
        select(SearchLog.query, SearchLog.normalized, SearchLog.result_count, SearchLog.created_at)
        .where(SearchLog.tenant_id == tenant_id, SearchLog.created_at >= since)
        .order_by(SearchLog.created_at.desc())
        .limit(MAX_ROWS)
    ).all()
    groups = _group([tuple(r) for r in srows])
    top = sorted(groups, key=lambda e: (-e["count"], e["normalized"]))[:TOP_N]
    # 見つからなかった言葉：いちばん新しい検索で0件だったもの（その後マニュアルができたら外れる）
    zero = [e for e in groups if e.get("last_results") == 0]
    zero = sorted(zero, key=lambda e: (-e["count"], e["normalized"]))[:TOP_N]

    from .qa import query_terms

    qrows = db.execute(
        select(QaLog.question, QaLog.created_at)
        .where(QaLog.tenant_id == tenant_id, QaLog.created_at >= since, QaLog.mode == "not_found")
        .order_by(QaLog.created_at.desc())
        .limit(MAX_ROWS)
    ).all()
    qa_groups = _group([(q, " ".join(query_terms(q)) or q.strip(), 0, at) for q, at in qrows])
    qa_not_found = sorted(qa_groups, key=lambda e: (-e["count"], e["normalized"]))[:TOP_N]

    def out(e: dict[str, Any]) -> dict[str, Any]:
        return {"query": e["query"], "count": e["count"], "zero_count": e["zero"],
                "last_at": e["last_at"].isoformat() if e["last_at"] else None}

    total = len(srows)
    zero_total = sum(1 for r in srows if r[2] == 0)
    return {
        "days": days,
        "search_total": total,
        "search_zero_total": zero_total,
        "qa_not_found_total": len(qrows),
        "top_queries": [out(e) for e in top],
        "zero_result_queries": [out(e) for e in zero],
        "qa_not_found": [out(e) for e in qa_not_found],
    }
