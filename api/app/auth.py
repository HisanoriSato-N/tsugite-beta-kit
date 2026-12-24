"""ログイン・会社（テナント）分離・役割。

- パスワードは PBKDF2-SHA256（標準ライブラリのみ。新しい依存を足さない）。
- ログインすると不透明なトークンを返し、DB にはそのハッシュだけを保存する（auth_sessions）。
  web は ``Authorization: Bearer <token>`` で送る。
- 役割：admin（管理者）/ editor（作る人）/ reviewer（確認する人）/ viewer（見る人）。

ログイン必須化：作る・一覧・直す・AI を使う入口はログインが要る。
ログインなしで使えるのは、配布済みの共有マニュアルを見る入口と、受講者リンクだけ
（一覧は api/tests/test_login_required.py の PUBLIC_ROUTES）。

マニュアルを読める条件（``can_read_manual``）:
  1. tenant_id が NULL（導入前からあるマニュアル・ログインなしで作ったもの）→ 誰でも（従来どおり）
  2. status = published（公開）→ 誰でも（共有URL・QR。URL は推測できない UUID）
  3. 同じ会社の利用者 → 読める（viewer は reviewed / published だけ）
  それ以外（他社の下書き・確認済み）は 404 を返す（存在も知らせない）。
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from . import local_mode, tenancy
from .db import AppUser, AuthSession, Manual, get_db

ROLES = ("admin", "editor", "reviewer", "viewer")
ROLE_LABEL_JA = {"admin": "管理者", "editor": "作る人", "reviewer": "確認する人", "viewer": "見る人"}
_PBKDF2_ROUNDS = 240_000
SESSION_DAYS = 14


# --------------------------------------------------------------------------
# パスワード・トークン
# --------------------------------------------------------------------------
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${_PBKDF2_ROUNDS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, rounds, salt_hex, hash_hex = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds)
        )
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:  # noqa: BLE001 - 壊れた値は不一致扱い
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    # SQLite は tz を落として返すので UTC とみなす
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def issue_session(db: Session, user: AppUser) -> str:
    token = secrets.token_urlsafe(32)
    db.add(
        AuthSession(
            user_id=user.id,
            token_hash=_token_hash(token),
            expires_at=_utcnow() + timedelta(days=SESSION_DAYS),
        )
    )
    db.commit()
    return token


def revoke_session(db: Session, token: str) -> None:
    row = db.query(AuthSession).filter(AuthSession.token_hash == _token_hash(token)).first()
    if row is not None:
        db.delete(row)
        db.commit()


def _bearer(request: Request) -> str | None:
    h = request.headers.get("authorization") or ""
    if h.lower().startswith("bearer "):
        return h[7:].strip() or None
    # <a href> や <video src> はヘッダーを付けられないため、GET に限りクエリでも受ける
    if request.method == "GET":
        return request.query_params.get("access_token") or None
    return None


def user_from_token(db: Session, token: str | None) -> AppUser | None:
    if not token:
        return None
    row = db.query(AuthSession).filter(AuthSession.token_hash == _token_hash(token)).first()
    if row is None or _aware(row.expires_at) < _utcnow():
        return None
    return db.get(AppUser, row.user_id)


# --------------------------------------------------------------------------
# FastAPI の依存
# --------------------------------------------------------------------------
def optional_user(request: Request, db: Session = Depends(get_db)) -> AppUser | None:
    # 手元モード（TSUGITE_LOCAL_MODE=1）：トークンを見ず、全部の要求を「このパソコンの人」として扱う
    if local_mode.enabled():
        return local_mode.local_user(db)
    return user_from_token(db, _bearer(request))


def require_user(user: AppUser | None = Depends(optional_user)) -> AppUser:
    if user is None:
        raise HTTPException(status_code=401, detail="ログインしてください")
    return user


def require_role(*roles: str):
    def _dep(user: AppUser = Depends(require_user)) -> AppUser:
        if user.role != "admin" and user.role not in roles:
            raise HTTPException(
                status_code=403,
                detail=f"この操作は{'・'.join(ROLE_LABEL_JA[r] for r in roles)}だけができます",
            )
        return user

    return _dep


def require_manager(
    request: Request, user: AppUser = Depends(require_user), db: Session = Depends(get_db)
) -> AppUser:
    """管理の画面（ops・forecast・learning の管理側・projects）の入口に付ける。

    読む（GET）はログインした人、変える（POST・PUT・PATCH・DELETE）は管理者と作る人だけ。
    ログインした人の会社を、この要求の DB セッションに結び付ける（app/tenancy.py。入口の関数は
    同じセッションから会社を読み、自分の会社の行だけを読む・作る・変える・消す）。
    """
    if request.method not in ("GET", "HEAD") and user.role not in ("admin", "editor"):
        raise HTTPException(status_code=403, detail="この操作は管理者・作る人だけができます")
    tenancy.bind(db, user.tenant_id)
    return user


# --------------------------------------------------------------------------
# マニュアルの見える範囲
# --------------------------------------------------------------------------
def can_read_manual(manual: Manual, user: AppUser | None) -> bool:
    if manual.tenant_id is None:
        return True
    if manual.status == "published":
        return True
    if user is None or user.tenant_id != manual.tenant_id:
        return False
    if user.role == "viewer":
        return manual.status in ("reviewed", "published")
    return True


def can_edit_manual(manual: Manual, user: AppUser | None) -> bool:
    """編集できるか。会社のマニュアルは同じ会社の admin/editor/reviewer だけ。

    ログイン必須化：ログインしていない人は、どのマニュアルも直せない。
    会社の無いマニュアル（導入前・配布済みの共有マニュアル）は、ログインしていても誰も直せない
    （会社登録は誰でもできるため、別の会社が配布済みのマニュアルを直せないようにする）。
    直したいときは、運用者が会社に引き取る（/api/admin/claim-legacy・ADMIN_TOKEN が要る）。
    """
    if user is None or manual.tenant_id is None:
        return False
    return user.tenant_id == manual.tenant_id and user.role in ("admin", "editor", "reviewer")


def can_use_ai_for_manual(manual: Manual, user: AppUser | None) -> bool:
    """AI の費用がかかる処理（まだ訳していない言語の翻訳など）を、このマニュアルに使えるか。

    同じ会社の人だけ（役割は問わない。見る人も自分の会社のマニュアルは訳せる）。
    ログインしていない人・別の会社の人・会社の無いマニュアルは使えない（訳し終わったものは見られる）。
    """
    return user is not None and manual.tenant_id is not None and user.tenant_id == manual.tenant_id


def visible_manual_filter(user: AppUser | None):
    """一覧・検索で出すマニュアルの条件（SQLAlchemy の where 句）。

    ログインしている：自分の会社のもの（viewer は確認済み・公開だけ）。
    ログインしていない：会社の無いもの（導入前のマニュアル）だけ。
    他社のものは公開中でも一覧・検索には出さない（共有URLを知っている人だけが開ける）。
    """
    if user is None:
        return Manual.tenant_id.is_(None)
    cond = Manual.tenant_id == user.tenant_id
    if user.role == "viewer":
        cond = cond & Manual.status.in_(("reviewed", "published"))
    return cond


def parse_uuid(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None
