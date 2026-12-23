"""ログイン・会社の登録・メンバー管理。"""
from __future__ import annotations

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
from ..db import AppUser, Manual, Tenant, get_db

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
        tenant_name=t.name if t else "",
    )


def _signup_allowed() -> bool:
    return os.getenv("ALLOW_SIGNUP", "true").strip().lower() not in ("0", "false", "no", "off")


@router.post("/signup", response_model=SessionOut, status_code=201)
def signup(body: SignupIn, db: Session = Depends(get_db)) -> SessionOut:
    """会社を作り、最初の人を管理者にする。"""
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
    expected = os.getenv("ADMIN_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=404, detail="Not Found")
    if not x_admin_token or x_admin_token != expected:
        raise HTTPException(status_code=403, detail="forbidden")
    if db.get(Tenant, body.tenant_id) is None:
        raise HTTPException(status_code=404, detail="tenant not found")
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
