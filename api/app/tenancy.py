"""会社ごとの分離（作業単価・予測・教育。）。

作業単価（ops）・予測（forecast）・教育（learning）の表は、会社の列を2つの表だけに持つ:

- ``centers.tenant_id`` … センターの下の表（作業・費目・見積と明細・WMS の取込と出荷・棚・売上・
  予測の品目・在庫・販促・品目マスタ）は、すべて ``center_id`` からたどる。
- ``learners.tenant_id`` … 受講の割り当て・回答・催促は ``learner_id`` からたどる（割り当てる
  マニュアルも同じ会社のものだけ）。

会社は、管理の入口に付く ``require_manager``（auth.py）がログインした人の会社を DB のセッションに
結び付ける（``bind``）。入口の関数は同じセッション（FastAPI の依存は1回の要求の中で共有される）
から ``require_tenant`` で読む。結び付いていないとき（ログインの判定を忘れた入口）は、何も見せずに
404 にする（閉じる側に倒す）。

- 他社の ID・会社の無い古い行は、存在しないのと同じ 404（他社の存在を漏らさない）。
- 一覧・集計は ``Center.tenant_id == 自分の会社`` で絞る。会社の無い古い行は誰にも見せない
  （運用者が ``POST /api/admin/claim-ops-legacy`` で会社に引き取る）。
"""
from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import Center, Learner, LearningAssignment, Manual

_KEY = "tsugite.tenant_id"

CENTER_NOT_FOUND = "センターが見つかりません。センター一覧から選び直してください。"


def bind(db: Session, tenant_id: uuid.UUID | None) -> None:
    """この要求の DB セッションに、ログインした人の会社を結び付ける。"""
    db.info[_KEY] = tenant_id


def tenant_of(db: Session) -> uuid.UUID | None:
    return db.info.get(_KEY)


def require_tenant(db: Session) -> uuid.UUID:
    """結び付いた会社。無ければ 404（ログインの判定を忘れた入口でも、何も見せない）。"""
    t = db.info.get(_KEY)
    if t is None:
        raise HTTPException(status_code=404, detail="見つかりません")
    return t


# --------------------------------------------------------------------------
# センター（作業単価・予測）
# --------------------------------------------------------------------------
def own_center(db: Session, center_id: uuid.UUID, *, lock: bool = False) -> Center:
    """自分の会社のセンター。他社・会社なし・無いものは同じ 404。"""
    tid = require_tenant(db)
    center = db.get(Center, center_id, with_for_update=lock) if lock else db.get(Center, center_id)
    if center is None or center.tenant_id != tid:
        raise HTTPException(status_code=404, detail=CENTER_NOT_FOUND)
    return center


def own_center_ids(db: Session):
    """自分の会社のセンターの id（サブクエリ）。"""
    return select(Center.id).where(Center.tenant_id == require_tenant(db))


def owned_via_center(db: Session, obj, detail: str):
    """センターの下の行（obj.center_id を持つ）が自分の会社のものか。違えば 404。"""
    if obj is None:
        raise HTTPException(status_code=404, detail=detail)
    center = db.get(Center, obj.center_id)
    if center is None or center.tenant_id != require_tenant(db):
        raise HTTPException(status_code=404, detail=detail)
    return obj


# --------------------------------------------------------------------------
# 受講者・割り当て（教育）
# --------------------------------------------------------------------------
LEARNER_NOT_FOUND = "受講者が見つかりません"
ASSIGNMENT_NOT_FOUND = "割り当てが見つかりません"


def learner_filter(db: Session):
    return Learner.tenant_id == require_tenant(db)


def own_learner_ids(db: Session):
    return select(Learner.id).where(learner_filter(db))


def own_assignment(db: Session, assignment_id: uuid.UUID) -> LearningAssignment:
    a = db.get(LearningAssignment, assignment_id)
    if a is None:
        raise HTTPException(status_code=404, detail=ASSIGNMENT_NOT_FOUND)
    learner = db.get(Learner, a.learner_id)
    if learner is None or learner.tenant_id != require_tenant(db):
        raise HTTPException(status_code=404, detail=ASSIGNMENT_NOT_FOUND)
    return a


# --------------------------------------------------------------------------
# マニュアル（作業単価の「マニュアルから作業を作る」・教育の割り当て）
# --------------------------------------------------------------------------
def own_manual(db: Session, manual_id: uuid.UUID | None, detail: str = "マニュアルが見つかりません") -> Manual:
    """自分の会社のマニュアル。共有 URL で誰でも読める公開マニュアルでも、他社・会社なしは 404。"""
    manual = db.get(Manual, manual_id) if manual_id is not None else None
    if manual is None or manual.tenant_id is None or manual.tenant_id != require_tenant(db):
        raise HTTPException(status_code=404, detail=detail)
    return manual


def in_own_center(db: Session, center_id: uuid.UUID | None) -> bool:
    """削除の入口用。自分の会社のセンターの下か（違えば「無いもの」と同じに扱い、何も消さない）。

    削除は今までどおり冪等（無い ID でも 204）。他社の ID を 404 にすると「無い」と「他社にある」が
    見分けられて存在が漏れるため、他社の ID も無い ID と同じ 204 にそろえる（中身は消えない）。
    """
    if center_id is None:
        return False
    center = db.get(Center, center_id)
    return center is not None and center.tenant_id == require_tenant(db)
