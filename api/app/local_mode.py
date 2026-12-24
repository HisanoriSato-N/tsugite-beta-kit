"""手元モード：1台のパソコンの中だけで、ログインなしで使う。

環境変数 ``TSUGITE_LOCAL_MODE=1`` のときだけ動く（既定はオフ。オフのときは何も変わらない）。

- 起動時に「このパソコン」の会社と管理者を1人ずつ用意する（パスワードは作らない。ログインはできない）。
- すべての要求を、その管理者として扱う（トークンは見ない）。
- このパソコンにある会社のデータ（会社なし・登録した会社のもの、どちらも）は、起動のたびに
  「このパソコン」の会社にまとめる。会社が2つ以上あっても、全部まとめて1つの一覧に出し、直せる
  （同じパソコンを使う人は誰でも全部を見られる・直せる。キットの説明書にも書く）。
- 公開用の設定（S3・R2 の保存先、Railway・Vercel の環境変数、localhost 以外の WEB_BASE_URL・CORS）
  を見つけたら、起動を断る（理由を日本語で出す）。
- Host は localhost・127.0.0.1・::1・compose の中の名前（api）だけを受ける。
  変える要求（POST・PUT・PATCH・DELETE）は Origin を確かめ、ほかのサイトからの要求を断る。
"""
from __future__ import annotations

import logging
import os
import uuid
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

# 「このパソコン」の会社と管理者の id（どのパソコンでも同じ。外に出ないので固定でよい）
LOCAL_TENANT_ID = uuid.UUID("7e5a1c00-0000-4000-8000-00000000c0de")
LOCAL_USER_ID = uuid.UUID("7e5a1c00-0000-4000-8000-0000000a11ce")
LOCAL_TENANT_NAME = "このパソコン"
LOCAL_USER_NAME = "このパソコンの人"
LOCAL_USER_EMAIL = "local@tsugite.invalid"
# PBKDF2 の形にならない値。verify_password は必ず False を返す（このパソコンの人ではログインできない）
_NO_PASSWORD = "local-mode-no-password"

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
COMPOSE_HOSTS = frozenset({"api"})
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def enabled() -> bool:
    return os.getenv("TSUGITE_LOCAL_MODE", "").strip().lower() in ("1", "true", "yes", "on")


# --------------------------------------------------------------------------
# 公開用の設定なら起動しない
# --------------------------------------------------------------------------
def _host_of(url: str) -> str:
    try:
        return (urlsplit(url.strip()).hostname or "").lower()
    except ValueError:
        return ""


def unsafe_reasons(environ: dict | None = None) -> list[str]:
    """手元モードで動かしてはいけない設定の理由（日本語）。空なら起動してよい。"""
    env = os.environ if environ is None else environ
    reasons: list[str] = []
    backend = (env.get("STORAGE_BACKEND") or "local").strip().lower()
    if backend in ("s3", "r2"):
        reasons.append(f"保存先がクラウド（STORAGE_BACKEND={backend}）になっています。手元モードでは local にしてください。")
    cloud = sorted(k for k in env if k.startswith("RAILWAY_") or k.startswith("VERCEL"))
    if cloud:
        reasons.append(
            "公開用のサーバー（Railway・Vercel）の環境変数があります（" + "・".join(cloud[:5])
            + ("ほか" if len(cloud) > 5 else "") + "）。手元モードはインターネットに公開する所では使えません。"
        )
    web = (env.get("WEB_BASE_URL") or "").strip()
    if web and _host_of(web) not in LOCAL_HOSTS:
        reasons.append(f"WEB_BASE_URL が localhost・127.0.0.1 ではありません（{web}）。")
    for origin in [o.strip() for o in (env.get("CORS_ALLOW_ORIGINS") or "").split(",") if o.strip()]:
        if origin == "*" or _host_of(origin) not in LOCAL_HOSTS:
            reasons.append(f"CORS_ALLOW_ORIGINS に localhost・127.0.0.1 以外があります（{origin}）。")
    return reasons


class UnsafeLocalModeError(RuntimeError):
    pass


def check_safe_or_raise(environ: dict | None = None) -> None:
    reasons = unsafe_reasons(environ)
    if reasons:
        raise UnsafeLocalModeError(
            "手元モード（TSUGITE_LOCAL_MODE=1）は、ログインなしで誰でも全部を使えるため、"
            "このパソコンの中だけで動かします。次の設定があるので起動を止めました：\n- "
            + "\n- ".join(reasons)
            + "\n公開して使うときは TSUGITE_LOCAL_MODE を消してください（ログインが要る形で動きます）。"
        )


# --------------------------------------------------------------------------
# Host・Origin の確かめ（手元モードのときだけ。middleware から呼ぶ）
# --------------------------------------------------------------------------
def _hostname_of_host_header(host: str) -> str:
    h = (host or "").strip().lower()
    if h.startswith("["):  # [::1]:8000
        return h[1:].split("]", 1)[0]
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def request_refusal(method: str, headers) -> str | None:  # noqa: ANN001 - starlette Headers
    """断るときは理由（日本語）を返す。受けるときは None。"""
    host = _hostname_of_host_header(headers.get("host", ""))
    if host not in LOCAL_HOSTS and host not in COMPOSE_HOSTS:
        return "手元モードでは、このパソコン（localhost・127.0.0.1）からの接続だけを受けます。"
    if method.upper() in _UNSAFE_METHODS:
        origin = (headers.get("origin") or "").strip()
        if origin:
            if origin == "null" or _host_of(origin) not in LOCAL_HOSTS:
                return "手元モードでは、ほかのサイトからの変更を受けません。"
        elif (headers.get("sec-fetch-site") or "").lower() == "cross-site":
            return "手元モードでは、ほかのサイトからの変更を受けません。"
    return None


# --------------------------------------------------------------------------
# 「このパソコン」の会社と管理者・データのまとめ
# --------------------------------------------------------------------------
def ensure_owner(db: Session):
    """「このパソコン」の会社と管理者を用意して、その管理者を返す（何度呼んでも同じ）。"""
    from .db import AppUser, Tenant

    if db.get(Tenant, LOCAL_TENANT_ID) is None:
        db.add(Tenant(id=LOCAL_TENANT_ID, name=LOCAL_TENANT_NAME))
        db.flush()
    user = db.get(AppUser, LOCAL_USER_ID)
    if user is None:
        user = AppUser(id=LOCAL_USER_ID, tenant_id=LOCAL_TENANT_ID, email=LOCAL_USER_EMAIL,
                       display_name=LOCAL_USER_NAME, role="admin", password_hash=_NO_PASSWORD)
        db.add(user)
        db.commit()
    elif user.role != "admin" or user.tenant_id != LOCAL_TENANT_ID:
        user.role, user.tenant_id = "admin", LOCAL_TENANT_ID
        db.commit()
    return user


def gather_into_local(db: Session) -> dict[str, int]:
    """このパソコンにある会社のデータを、全部「このパソコン」の会社にまとめる（何度流しても同じ）。

    v0.2 のキットで作ったマニュアル（会社なし・登録した会社のもの）も、手元モードでは全部一覧に出て直せる。
    社員番号が重なる受講者は、後から来た人の番号の後ろに「-2」などを付けて重ならないようにする。
    """
    from .db import Center, Job, Learner, Manual, Project, QaLog, SearchLog
    from .ownership import display_name, project_name_for, tenant_of_job, tenant_of_project

    ensure_owner(db)
    tid = LOCAL_TENANT_ID
    out = {"manuals": 0, "centers": 0, "learners": 0, "projects": 0, "jobs": 0, "logs": 0, "renamed_codes": 0}
    for m in db.execute(select(Manual).where((Manual.tenant_id.is_(None)) | (Manual.tenant_id != tid))).scalars():
        m.tenant_id = tid
        m.meta_adopted = True
        out["manuals"] += 1
    for c in db.execute(select(Center).where((Center.tenant_id.is_(None)) | (Center.tenant_id != tid))).scalars():
        c.tenant_id = tid
        out["centers"] += 1
    taken = set(db.execute(select(Learner.code).where(Learner.tenant_id == tid, Learner.code.is_not(None))).scalars())
    for lr in db.execute(select(Learner).where((Learner.tenant_id.is_(None)) | (Learner.tenant_id != tid))
                         .order_by(Learner.created_at, Learner.id)).scalars():
        if lr.code is not None:
            code, n = lr.code, 2
            while code in taken:
                code = f"{lr.code}-{n}"
                n += 1
            if code != lr.code:
                log.info("local mode: learner code %s -> %s", lr.code, code)
                lr.code = code
                out["renamed_codes"] += 1
            taken.add(code)
        lr.tenant_id = tid
        out["learners"] += 1
    for p in db.execute(select(Project)).scalars():
        if tenant_of_project(p) != tid:
            p.name = project_name_for(tid, display_name(p))
            out["projects"] += 1
    for j in db.execute(select(Job)).scalars():
        if tenant_of_job(j) != tid:
            meta = dict(j.meta_json or {})
            meta["tenant_id"] = str(tid)
            j.meta_json = meta
            out["jobs"] += 1
    for model in (QaLog, SearchLog):
        for row in db.execute(select(model).where((model.tenant_id.is_(None)) | (model.tenant_id != tid))).scalars():
            row.tenant_id = tid
            out["logs"] += 1
    db.commit()
    return out


def local_user(db: Session):
    """要求ごとの「このパソコンの人」。まだ居なければ用意する。"""
    from .db import AppUser

    user = db.get(AppUser, LOCAL_USER_ID)
    if user is None or user.role != "admin":
        user = ensure_owner(db)
    return user


def on_startup() -> None:
    """起動時（main.py）。公開用の設定なら止め、このパソコンの会社を用意してデータをまとめる。"""
    if not enabled():
        return
    check_safe_or_raise()
    from .db import SessionLocal

    with SessionLocal() as db:
        out = gather_into_local(db)
    log.warning("手元モード（TSUGITE_LOCAL_MODE=1）で動いています。ログインなしで、このパソコンの中だけで使えます。%s", out)
