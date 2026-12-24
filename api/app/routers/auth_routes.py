"""ログイン・会社の登録・メンバー管理。"""
from __future__ import annotations

import hmac
import os
import uuid
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import (
    ROLE_LABEL_JA,
    _bearer,
    hash_password,
    issue_session,
    require_role,
    require_user,
    revoke_session,
    verify_password,
)
from .. import local_mode
from ..db import AppUser, Center, Learner, Manual, Tenant, get_db

router = APIRouter(prefix="/auth", tags=["auth"])
admin_router = APIRouter(prefix="/admin", tags=["admin"])

Role = Literal["admin", "editor", "reviewer", "viewer"]


class SignupIn(BaseModel):
    company_name: str = Field(min_length=1, max_length=120)
    display_name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=8, max_length=200)


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)


class MeOut(BaseModel):
    user_id: uuid.UUID
    display_name: str
    email: str
    role: str
    role_label: str
    tenant_id: uuid.UUID
    tenant_name: str
    local_mode: bool = False  # 手元モード（TSUGITE_LOCAL_MODE=1）で動いているか


class SessionOut(BaseModel):
    token: str
    me: MeOut


class MemberIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=3, max_length=200)
    role: Role = "viewer"
    password: str = Field(min_length=8, max_length=200)


class MemberPatch(BaseModel):
    role: Optional[Role] = None
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=80)


def _email(value: str) -> str:
    e = value.strip().lower()
    if "@" not in e or e.startswith("@") or e.endswith("@"):
        raise HTTPException(status_code=422, detail="メールアドレスの形が正しくありません")
    return e


def _me(db: Session, u: AppUser) -> MeOut:
    t = db.get(Tenant, u.tenant_id)
    return MeOut(
        user_id=u.id, display_name=u.display_name, email=u.email, role=u.role,
        role_label=ROLE_LABEL_JA.get(u.role, u.role), tenant_id=u.tenant_id,
        tenant_name=t.name if t else "", local_mode=local_mode.enabled(),
    )


def _not_in_local_mode() -> None:
    """手元モードでは、ログイン・会社の登録・メンバーの管理は無い（このパソコンの人だけ）。"""
    if local_mode.enabled():
        raise HTTPException(status_code=404, detail="手元モードでは、ログイン・会社の登録・メンバーの管理はありません")


def _signup_allowed() -> bool:
    return os.getenv("ALLOW_SIGNUP", "true").strip().lower() not in ("0", "false", "no", "off")


@router.post("/signup", response_model=SessionOut, status_code=201)
def signup(body: SignupIn, db: Session = Depends(get_db)) -> SessionOut:
    """会社を作り、最初の人を管理者にする。"""
    _not_in_local_mode()
    if not _signup_allowed():
        raise HTTPException(status_code=403, detail="新しい会社の登録は受け付けていません")
    email = _email(body.email)
    if db.execute(select(AppUser).where(AppUser.email == email)).scalars().first():
        raise HTTPException(status_code=409, detail="このメールアドレスは登録済みです")
    tenant = Tenant(name=body.company_name.strip())
    db.add(tenant)
    db.flush()
    user = AppUser(
        tenant_id=tenant.id, email=email, display_name=body.display_name.strip(),
        role="admin", password_hash=hash_password(body.password),
    )
    db.add(user)
    db.commit()
    token = issue_session(db, user)
    return SessionOut(token=token, me=_me(db, user))


@router.post("/login", response_model=SessionOut)
def login(body: LoginIn, db: Session = Depends(get_db)) -> SessionOut:
    _not_in_local_mode()
    email = body.email.strip().lower()
    user = db.execute(select(AppUser).where(AppUser.email == email)).scalars().first()
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="メールアドレスかパスワードが違います")
    token = issue_session(db, user)
    return SessionOut(token=token, me=_me(db, user))


@router.post("/logout", status_code=204, response_class=Response)
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    token = _bearer(request)
    if token:
        revoke_session(db, token)
    return Response(status_code=204)


@router.get("/me", response_model=MeOut)
def me(db: Session = Depends(get_db), user: AppUser = Depends(require_user)) -> MeOut:
    return _me(db, user)


@router.get("/members", response_model=List[MeOut])
def list_members(
    db: Session = Depends(get_db), user: AppUser = Depends(require_role("admin"))
) -> List[MeOut]:
    rows = db.execute(
        select(AppUser).where(AppUser.tenant_id == user.tenant_id).order_by(AppUser.created_at)
    ).scalars().all()
    return [_me(db, u) for u in rows]


@router.post("/members", response_model=MeOut, status_code=201)
def add_member(
    body: MemberIn, db: Session = Depends(get_db), user: AppUser = Depends(require_role("admin"))
) -> MeOut:
    """管理者が同じ会社の人を足す（仮のパスワードを本人に渡す。メールは送らない）。"""
    _not_in_local_mode()
    email = _email(body.email)
    if db.execute(select(AppUser).where(AppUser.email == email)).scalars().first():
        raise HTTPException(status_code=409, detail="このメールアドレスは登録済みです")
    u = AppUser(
        tenant_id=user.tenant_id, email=email, display_name=body.display_name.strip(),
        role=body.role, password_hash=hash_password(body.password),
    )
    db.add(u)
    db.commit()
    return _me(db, u)


@router.patch("/members/{user_id}", response_model=MeOut)
def patch_member(
    user_id: uuid.UUID,
    body: MemberPatch,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role("admin")),
) -> MeOut:
    _not_in_local_mode()
    u = db.get(AppUser, user_id)
    if u is None or u.tenant_id != user.tenant_id:
        raise HTTPException(status_code=404, detail="member not found")
    if body.role is not None:
        if u.id == user.id and body.role != "admin":
            raise HTTPException(status_code=409, detail="自分の管理者の役割は外せません")
        u.role = body.role
    if body.display_name is not None:
        u.display_name = body.display_name.strip()
    db.commit()
    return _me(db, u)


# --------------------------------------------------------------------------
# 導入前のマニュアル（会社なし）を会社に引き取る — 運用者だけ（ADMIN_TOKEN）
# --------------------------------------------------------------------------
def _check_admin_token(db: Session, token: Optional[str], tenant_id: uuid.UUID) -> None:
    """運用者の鍵（環境変数 ADMIN_TOKEN）を確かめる。未設定なら入口ごと無い（404）。"""
    expected = os.getenv("ADMIN_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=404, detail="Not Found")
    if not token or not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="forbidden")
    if db.get(Tenant, tenant_id) is None:
        raise HTTPException(status_code=404, detail="tenant not found")

class ClaimIn(BaseModel):
    tenant_id: uuid.UUID
    manual_ids: Optional[List[uuid.UUID]] = None  # 省略で会社なしの全部


@admin_router.post("/claim-legacy")
def claim_legacy(
    body: ClaimIn,
    db: Session = Depends(get_db),
    x_admin_token: Optional[str] = Header(default=None),
) -> dict:
    """会社なしのマニュアルを指定の会社のものにする。状態は「公開」のまま（共有URLは開け続ける）。"""
    _check_admin_token(db, x_admin_token, body.tenant_id)
    stmt = select(Manual).where(Manual.tenant_id.is_(None))
    if body.manual_ids:
        stmt = stmt.where(Manual.id.in_(body.manual_ids))
    n = 0
    for m in db.execute(stmt).scalars():
        m.tenant_id = body.tenant_id
        m.meta_adopted = True
        n += 1
    db.commit()
    return {"claimed": n}


# --------------------------------------------------------------------------
# 会社の無い作業単価・予測（センター）と教育（受講者）を会社に引き取る — 運用者だけ（ADMIN_TOKEN）
# migration 019 より前に作った行は tenant_id = NULL で、誰にも見えない（app/tenancy.py）。
# --------------------------------------------------------------------------
class ClaimOpsIn(BaseModel):
    tenant_id: uuid.UUID
    center_ids: Optional[List[uuid.UUID]] = None   # 省略で会社なしのセンターの全部
    learner_ids: Optional[List[uuid.UUID]] = None  # 省略で会社なしの受講者の全部
    centers: bool = True                            # false ならセンターは引き取らない
    learners: bool = True                           # false なら受講者は引き取らない


@admin_router.post("/claim-ops-legacy")
def claim_ops_legacy(
    body: ClaimOpsIn,
    db: Session = Depends(get_db),
    x_admin_token: Optional[str] = Header(default=None),
) -> dict:
    """会社なしのセンター（下の作業・見積・WMS・予測などごと）と受講者（割り当て・回答ごと）を、
    指定の会社のものにする。すでに会社のある行には触れない（他社の行を移せない）。"""
    _check_admin_token(db, x_admin_token, body.tenant_id)
    centers = learners = 0
    if body.centers:
        stmt = select(Center).where(Center.tenant_id.is_(None))
        if body.center_ids:
            stmt = stmt.where(Center.id.in_(body.center_ids))
        for c in db.execute(stmt).scalars():
            c.tenant_id = body.tenant_id
            centers += 1
    skipped: list[str] = []
    if body.learners:
        # 社員番号は会社の中で一意。引き取り先に同じ番号の人がいれば、その人は移さずに知らせる
        taken = set(db.execute(select(Learner.code).where(
            Learner.tenant_id == body.tenant_id, Learner.code.is_not(None))).scalars())
        stmt = select(Learner).where(Learner.tenant_id.is_(None))
        if body.learner_ids:
            stmt = stmt.where(Learner.id.in_(body.learner_ids))
        for lr in db.execute(stmt).scalars():
            if lr.code is not None and lr.code in taken:
                skipped.append(str(lr.id))
                continue
            if lr.code is not None:
                taken.add(lr.code)
            lr.tenant_id = body.tenant_id
            learners += 1
    db.commit()
    return {"claimed_centers": centers, "claimed_learners": learners,
            "skipped_learner_ids": skipped}
