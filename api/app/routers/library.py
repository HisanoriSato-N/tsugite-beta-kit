"""マニュアル一覧・横断検索・フォルダ/タグ・状態と版・確認チェック。

既存の manuals ルーター（/{manual_id} 系）より先に登録すること（/facets などの固定パスを
UUID の受け口に取られないため）。
"""
from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from datetime import datetime
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import insights
from .. import platform_core as pc
from ..auth import (
    can_edit_manual,
    can_read_manual,
    require_role,
    require_user,
    visible_manual_filter,
)
from ..db import AppUser, Manual, ManualRevision, ManualSection, ManualStep, StepCheck, get_db
from ..text_norm import normalize, tokens

router = APIRouter(prefix="/manuals", tags=["library"])


# --------------------------------------------------------------------------
# 型
# --------------------------------------------------------------------------
class SearchHit(BaseModel):
    kind: Optional[str] = None
    text: str
    step_id: Optional[str] = None
    step_no: Optional[str] = None
    t: Optional[float] = None


class ManualSummary(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    status_label: str
    revision: int
    version: str
    folder_site: Optional[str] = None
    folder_process: Optional[str] = None
    tags: List[str] = []
    worker_name: Optional[str] = None
    step_count: int = 0
    critical_count: int = 0
    created_at: datetime
    updated_at: Optional[datetime] = None
    thumbnail_url: Optional[str] = None
    # video（動画から作成）/ document（文書から作成）
    source_kind: str = "video"
    hits: List[SearchHit] = []


class ManualListOut(BaseModel):
    items: List[ManualSummary]
    total: int
    query: Optional[str] = None
    normalized_query: Optional[str] = None


class FolderNode(BaseModel):
    site: str
    count: int
    processes: List[dict]


class FacetsOut(BaseModel):
    folders: List[FolderNode]
    tags: List[dict]
    workers: List[dict]
    statuses: List[dict]


class ManualMetaPatch(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    folder_site: Optional[str] = Field(default=None, max_length=120)
    folder_process: Optional[str] = Field(default=None, max_length=120)
    tags: Optional[List[str]] = None
    worker_name: Optional[str] = Field(default=None, max_length=120)


class StatusChange(BaseModel):
    status: Literal["draft", "reviewed", "published"]
    note: Optional[str] = Field(default=None, max_length=500)


class RevisionOut(BaseModel):
    revision: int
    note: Optional[str] = None
    author_name: Optional[str] = None
    created_at: datetime


class ChecksPut(BaseModel):
    step_id: uuid.UUID
    checked: bool


# --------------------------------------------------------------------------
# 共通
# --------------------------------------------------------------------------
def load_readable(db: Session, manual_id: uuid.UUID, user: AppUser | None) -> Manual:
    manual = db.get(Manual, manual_id)
    if manual is None:
        raise HTTPException(status_code=404, detail="manual not found")
    pc.adopt_job_meta(db, manual)
    if not can_read_manual(manual, user):
        raise HTTPException(status_code=404, detail="manual not found")
    return manual


def load_editable(db: Session, manual_id: uuid.UUID, user: AppUser | None) -> Manual:
    manual = load_readable(db, manual_id, user)
    if not can_edit_manual(manual, user):
        raise HTTPException(status_code=403, detail="このマニュアルを直す権限がありません")
    return manual


def _thumbnail(manual: Manual) -> str | None:
    from ..storage import get_storage

    storage = get_storage()
    for s in sorted(manual.sections, key=lambda x: x.order_idx):
        for st in sorted(s.steps, key=lambda x: x.order_idx):
            for fr in st.frames:
                key = fr.storage_key_annotated or fr.storage_key_raw
                if key:
                    try:
                        return storage.url(key)
                    except Exception:  # noqa: BLE001
                        return None
    return None


def _summary(manual: Manual, hits: list[dict] | None = None) -> ManualSummary:
    steps = [st for s in manual.sections for st in s.steps]
    return ManualSummary(
        id=manual.id,
        title=manual.title,
        status=manual.status,
        status_label=pc.STATUS_LABEL_JA.get(manual.status, manual.status),
        revision=manual.revision or 1,
        version=manual.version,
        folder_site=manual.folder_site,
        folder_process=manual.folder_process,
        tags=list(manual.tags or []),
        worker_name=manual.worker_name,
        step_count=len(steps),
        critical_count=sum(1 for st in steps if st.is_critical),
        created_at=manual.created_at,
        updated_at=manual.updated_at,
        thumbnail_url=_thumbnail(manual),
        source_kind=manual.source_kind or "video",
        hits=[SearchHit(**h) for h in (hits or [])],
    )


def _visible(db: Session, user: AppUser | None) -> list[Manual]:
    rows = db.execute(
        select(Manual)
        .where(visible_manual_filter(user))
        .order_by(Manual.created_at.desc())
        .options(
            selectinload(Manual.sections)
            .selectinload(ManualSection.steps)
            .selectinload(ManualStep.frames)
        )
    ).scalars().all()
    for m in rows:
        if not m.meta_adopted:
            pc.adopt_job_meta(db, m)
    # 引き継ぎで会社が入ったもの（ログインなしの一覧から外れる）を除いて返す
    return [m for m in rows if can_read_manual(m, user) and _in_scope(m, user)]


def _in_scope(m: Manual, user: AppUser | None) -> bool:
    if user is None:
        return m.tenant_id is None
    return m.tenant_id == user.tenant_id


# --------------------------------------------------------------------------
# 一覧・横断検索
# --------------------------------------------------------------------------
@router.get("", response_model=ManualListOut)
def list_manuals(
    q: Optional[str] = Query(default=None, max_length=200),
    site: Optional[str] = Query(default=None, max_length=120),
    process: Optional[str] = Query(default=None, max_length=120),
    tag: Optional[List[str]] = Query(default=None),
    worker: Optional[str] = Query(default=None, max_length=120),
    status: Optional[Literal["draft", "reviewed", "published"]] = None,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_user),
) -> ManualListOut:
    """マニュアル一覧。q があれば横断検索（題名・手順の題名と説明・注意書き・操作・字幕・用語集）。

    表記ゆれ（全角/半角・ひらがな/カタカナ・大文字/小文字）は正規化してから比べる。
    site="（未分類）" でフォルダ未設定のものを絞り込める。
    """
    qt = tokens(q)
    want_tags = {normalize(t) for t in (tag or []) if t and t.strip()}
    items: list[ManualSummary] = []
    for m in _visible(db, user):
        if site is not None:
            if site == "（未分類）":
                if m.folder_site:
                    continue
            elif normalize(m.folder_site) != normalize(site):
                continue
        if process is not None and normalize(m.folder_process) != normalize(process):
            continue
        if want_tags and not want_tags.issubset({normalize(t) for t in (m.tags or [])}):
            continue
        if worker is not None and normalize(m.worker_name) != normalize(worker):
            continue
        if status is not None and m.status != status:
            continue
        hits: list[dict] = []
        if qt:
            doc = pc.ensure_search_index(db, m)
            ok, hits = pc.search_hits(doc, qt)
            if not ok:
                continue
        items.append(_summary(m, hits))
    total = len(items)
    if qt:  # 検索の記録（ログイン中の会社の人の分だけ。管理者の「検索の記録」画面で使う）
        insights.record_search(db, user, q, " ".join(qt), total)
    return ManualListOut(
        items=items[:limit], total=total, query=q, normalized_query=" ".join(qt) or None
    )


@router.get("/facets", response_model=FacetsOut)
def manual_facets(
    db: Session = Depends(get_db), user: AppUser = Depends(require_user)
) -> FacetsOut:
    """フォルダ（現場→工程）・タグ・作業者・状態ごとの件数。"""
    folders: dict[str, Counter] = defaultdict(Counter)
    site_count: Counter = Counter()
    tag_count: Counter = Counter()
    worker_count: Counter = Counter()
    status_count: Counter = Counter()
    for m in _visible(db, user):
        site = m.folder_site or "（未分類）"
        site_count[site] += 1
        if m.folder_process:
            folders[site][m.folder_process] += 1
        for t in m.tags or []:
            tag_count[t] += 1
        if m.worker_name:
            worker_count[m.worker_name] += 1
        status_count[m.status] += 1
    nodes = [
        FolderNode(
            site=s,
            count=c,
            processes=[{"name": p, "count": n} for p, n in sorted(folders[s].items())],
        )
        for s, c in sorted(site_count.items(), key=lambda x: (x[0] == "（未分類）", x[0]))
    ]
    return FacetsOut(
        folders=nodes,
        tags=[{"name": t, "count": n} for t, n in tag_count.most_common()],
        workers=[{"name": w, "count": n} for w, n in worker_count.most_common()],
        statuses=[
            {"status": s, "label": pc.STATUS_LABEL_JA[s], "count": status_count.get(s, 0)}
            for s in pc.STATUSES
        ],
    )


# --------------------------------------------------------------------------
# フォルダ・タグ・題名・作業者の変更
# --------------------------------------------------------------------------
@router.patch("/{manual_id}/meta", response_model=ManualSummary)
def patch_manual_meta(
    manual_id: uuid.UUID,
    body: ManualMetaPatch,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_user),
) -> ManualSummary:
    manual = load_editable(db, manual_id, user)
    data = body.model_dump(exclude_unset=True)
    full = db.execute(pc.full_manual_stmt(manual.id)).scalar_one()
    pc.record_revision(db, full, user, "題名・フォルダ・タグの変更")
    if "title" in data and data["title"]:
        full.title = pc.clean_text(data["title"], 200) or full.title
    for key in ("folder_site", "folder_process", "worker_name"):
        if key in data:
            setattr(full, key, pc.clean_text(data[key]))
    if "tags" in data:
        full.tags = pc.clean_tags(data["tags"])
    pc.bump_revision(db, full)
    db.commit()
    if "title" in data:
        pc.enqueue_rerender(full.id)
    db.refresh(full)
    return _summary(full)


# --------------------------------------------------------------------------
# 状態（下書き → 確認済み → 公開）
# --------------------------------------------------------------------------
@router.post("/{manual_id}/status", response_model=ManualSummary)
def change_status(
    manual_id: uuid.UUID,
    body: StatusChange,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_user),
) -> ManualSummary:
    """状態を変える。確認済み・公開にできるのは確認する人（と管理者）。

    会社の無いマニュアル（導入前のもの）は状態を変えられない（共有URLを守るため）。
    先に管理者が会社に引き取る（/api/admin/claim-legacy）。
    """
    manual = load_readable(db, manual_id, user)
    if manual.tenant_id is None or manual.tenant_id != user.tenant_id:
        raise HTTPException(status_code=403, detail="会社のマニュアルだけ状態を変えられます")
    if body.status in ("reviewed", "published") and user.role not in ("admin", "reviewer"):
        raise HTTPException(status_code=403, detail="確認済み・公開にできるのは確認する人だけです")
    if body.status == "draft" and user.role not in ("admin", "reviewer", "editor"):
        raise HTTPException(status_code=403, detail="下書きに戻せるのは作る人・確認する人だけです")
    full = db.execute(pc.full_manual_stmt(manual.id)).scalar_one()
    before = pc.STATUS_LABEL_JA.get(full.status, full.status)
    after = pc.STATUS_LABEL_JA[body.status]
    note = f"状態：{before} → {after}" + (f"（{body.note}）" if body.note else "")
    pc.record_revision(db, full, user, note)
    full.status = body.status
    if body.status in ("reviewed", "published"):
        full.reviewed_revision = full.revision + 1
    pc.bump_revision(db, full)
    db.commit()
    db.refresh(full)
    return _summary(full)


# --------------------------------------------------------------------------
# 版の記録・元に戻す
# --------------------------------------------------------------------------
@router.get("/{manual_id}/revisions", response_model=List[RevisionOut])
def list_revisions(
    manual_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_user),
) -> List[RevisionOut]:
    manual = load_readable(db, manual_id, user)
    # 版の記録（直した人の名前を含む）は同じ会社の人だけ。共有マニュアル・他社の公開マニュアルは出さない
    if manual.tenant_id is None or manual.tenant_id != user.tenant_id:
        raise HTTPException(status_code=404, detail="manual not found")
    rows = db.execute(
        select(ManualRevision)
        .where(ManualRevision.manual_id == manual.id)
        .order_by(ManualRevision.revision.desc(), ManualRevision.created_at.desc())
    ).scalars().all()
    return [
        RevisionOut(revision=r.revision, note=r.note, author_name=r.author_name, created_at=r.created_at)
        for r in rows
    ]


@router.post("/{manual_id}/revisions/{revision}/restore", response_model=ManualSummary)
def restore_revision(
    manual_id: uuid.UUID,
    revision: int,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_user),
) -> ManualSummary:
    """指定した版の中身に戻す。戻すこと自体も新しい版として残す（記録が消えない）。"""
    manual = load_editable(db, manual_id, user)
    row = db.execute(
        select(ManualRevision)
        .where(ManualRevision.manual_id == manual.id, ManualRevision.revision == revision)
        .order_by(ManualRevision.created_at.desc())
    ).scalars().first()
    if row is None:
        raise HTTPException(status_code=404, detail="その版の記録がありません")
    full = db.execute(pc.full_manual_stmt(manual.id)).scalar_one()
    pc.record_revision(db, full, user, f"第{revision}版の中身に戻す")
    pc.restore_snapshot(db, full, row.snapshot_json)
    pc.bump_revision(db, full)
    db.commit()
    pc.enqueue_rerender(full.id)
    db.refresh(full)
    return _summary(full)


# --------------------------------------------------------------------------
# 作業者ごとの確認チェック（習熟度）
# --------------------------------------------------------------------------
@router.get("/{manual_id}/checks", response_model=List[str])
def my_checks(
    manual_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_user),
) -> List[str]:
    manual = load_readable(db, manual_id, user)
    rows = db.execute(
        select(StepCheck.step_id).where(StepCheck.manual_id == manual.id, StepCheck.user_id == user.id)
    ).scalars().all()
    return [str(r) for r in rows]


@router.put("/{manual_id}/checks", response_model=List[str])
def put_check(
    manual_id: uuid.UUID,
    body: ChecksPut,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_user),
) -> List[str]:
    manual = load_readable(db, manual_id, user)
    step = db.get(ManualStep, body.step_id)
    if step is None or step.section is None or step.section.manual_id != manual.id:
        raise HTTPException(status_code=404, detail="step not found")
    row = db.execute(
        select(StepCheck).where(StepCheck.user_id == user.id, StepCheck.step_id == step.id)
    ).scalars().first()
    if body.checked and row is None:
        db.add(StepCheck(manual_id=manual.id, step_id=step.id, user_id=user.id))
    elif not body.checked and row is not None:
        db.delete(row)
    db.commit()
    return my_checks(manual_id, db, user)


@router.get("/{manual_id}/progress")
def team_progress(
    manual_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role("reviewer")),
) -> dict:
    """会社の作業者ごとの確認数（確認する人・管理者が見る）。"""
    manual = load_readable(db, manual_id, user)
    if manual.tenant_id != user.tenant_id:
        raise HTTPException(status_code=404, detail="manual not found")
    total = db.query(ManualStep).join(ManualSection).filter(ManualSection.manual_id == manual.id).count()
    users = db.query(AppUser).filter(AppUser.tenant_id == user.tenant_id).order_by(AppUser.display_name).all()
    counts = Counter(
        r for r in db.execute(
            select(StepCheck.user_id).where(StepCheck.manual_id == manual.id)
        ).scalars().all()
    )
    return {
        "total_steps": total,
        "members": [
            {
                "user_id": str(u.id),
                "display_name": u.display_name,
                "role": u.role,
                "checked": counts.get(u.id, 0),
                "pct": round(100 * counts.get(u.id, 0) / total) if total else 0,
            }
            for u in users
        ],
    }
