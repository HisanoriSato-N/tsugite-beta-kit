"""手元モード（TSUGITE_LOCAL_MODE=1）：1台のパソコンの中だけで、ログインなしで全部の機能を使う。

- オンのとき：ログインなしの入口（PUBLIC_ROUTES）のほかの全入口が 401・403 にならない（app.routes を全部たどる）。
- オフのとき：今までどおり 401（既存の試験は全部オフのまま流れる）。
- 公開用の設定（S3・R2、Railway・Vercel の環境変数、localhost 以外の WEB_BASE_URL・CORS）では起動しない。
- Host は localhost・127.0.0.1・::1・api だけ。変更はほかのサイトの Origin から受けない。
- v0.2 のデータ（会社なし・登録した会社のもの。会社が2つ以上でも）は、全部「このパソコン」にまとめて一覧に出て直せる。
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.routing import APIRoute

from app import local_mode
from tests.test_login_required import PUBLIC_ROUTES
from tests.test_platform import _make_manual, _org, _signup
from tests.test_tenant_isolation import ROUTE_SPECS, _fill

ANON_CLIENT = True


@pytest.fixture
def local(client, monkeypatch):
    monkeypatch.setenv("TSUGITE_LOCAL_MODE", "1")
    client.base_url = "http://localhost:8000"
    return client


def _fake_ids() -> dict:
    u = lambda: str(uuid.uuid4())  # noqa: E731
    return {k: u() for k in (
        "tenant_id", "user_id", "manual_id", "manual_pub", "step_id", "proposal_id", "job_id", "project_id",
        "upload_id", "video_id", "center_id", "quote_id", "promo_id", "learner_id", "assignment_id",
        "activity_id", "pool_id", "location_id", "import_id")} | {
        "revision": 1, "ops_item": "X1", "fc_item": "X1", "day": "2026-01-01"}


def test_off_by_default_and_off_keeps_401(client, monkeypatch):
    monkeypatch.delenv("TSUGITE_LOCAL_MODE", raising=False)
    assert local_mode.enabled() is False
    assert client.get("/api/ops/centers").status_code == 401
    assert client.get("/api/manuals").status_code == 401
    for v in ("0", "", "false", "off"):
        monkeypatch.setenv("TSUGITE_LOCAL_MODE", v)
        assert local_mode.enabled() is False
        assert client.get("/api/learning/learners").status_code == 401
    # オフのときは Host を見ない（今までどおり）
    assert client.get("/healthz", headers={"Host": "evil.example"}).status_code == 200


def test_every_non_public_route_works_without_login(local, monkeypatch):
    """手元モードでは、ログインなしでも 401・403 にならない（入口を足して手元モードで閉じると落ちる）。"""
    import app.routers.documents as documents

    monkeypatch.setattr(documents, "enqueue_document_import", lambda jid: jid)
    ids = _fake_ids()
    seen = set()
    bad = []
    for r in local.app.routes:
        if not isinstance(r, APIRoute):
            continue
        for meth in r.methods:
            if (meth, r.path) in PUBLIC_ROUTES:
                continue
            seen.add((meth, r.path))
            _kind, build = ROUTE_SPECS[(meth, r.path)]
            kw = dict(build(ids, {"center_id": ids["center_id"]}))
            kw.pop("path", None)
            res = local.request(meth, _fill(r.path, ids), **kw)
            if res.status_code in (401, 403) or res.status_code >= 500:
                bad.append((meth, r.path, res.status_code, res.text[:120]))
    assert seen, "入口が1つもたどれていない"
    assert not bad, bad


def test_full_flow_without_login(local, monkeypatch):
    """作る（見本・センター・受講者・割り当て）・一覧・直す・公開・QR まで、ログインなしで続けて使える。"""
    from app import config
    from app.routers import manuals as manuals_router

    # キットの .env と同じ（QR に入る URL は手元の画面）
    monkeypatch.setattr(config.settings, "WEB_BASE_URL", "http://localhost:3000")
    monkeypatch.setattr(manuals_router.settings, "WEB_BASE_URL", "http://localhost:3000")
    me = local.get("/api/auth/me").json()
    assert me["local_mode"] is True and me["role"] == "admin" and me["tenant_name"] == "このパソコン"
    mid = _make_manual(local, title="手元の下書き", tenant_id=local_mode.LOCAL_TENANT_ID, status="draft")
    assert mid in [m["id"] for m in local.get("/api/manuals").json()["items"]]
    assert local.patch(f"/api/manuals/{mid}/meta", json={"title": "手元で直した"}).status_code == 200
    assert local.post(f"/api/manuals/{mid}/status", json={"status": "published"}).status_code == 200
    assert local.get(f"/api/manuals/{mid}/qr.png").status_code == 200
    assert local.get(f"/api/manuals/{mid}").json()["can_edit"] is True
    cid = local.post("/api/ops/demo-seed", json={}).json()["center"]["id"]
    assert local.get(f"/api/ops/centers/{cid}/charge-rate").status_code == 200
    lid = local.post("/api/learning/learners", json={"name": "手元の人", "code": "E001"}).json()["id"]
    r = local.post("/api/learning/assignments", json={"manual_id": mid, "learner_ids": [lid]})
    assert r.status_code in (200, 201), r.text
    assert len(local.get("/api/learning/assignments").json()) == 1
    assert local.get("/api/learning/summary").status_code == 200


def test_login_signup_and_members_are_off_in_local_mode(local):
    body = {"company_name": "x", "display_name": "x", "email": "a@example.com", "password": "password-123"}
    assert local.post("/api/auth/signup", json=body).status_code == 404
    assert local.post("/api/auth/login", json={"email": local_mode.LOCAL_USER_EMAIL, "password": "x"}).status_code == 404
    assert local.post("/api/auth/members", json={
        "display_name": "x", "email": "b@example.com", "password": "password-123"}).status_code == 404
    assert local.patch(f"/api/auth/members/{local_mode.LOCAL_USER_ID}", json={"role": "viewer"}).status_code == 404
    # このパソコンの人にはパスワードが無い（オフにしてもログインには使えない）
    from app.auth import verify_password

    with local.SessionLocal() as db:
        from app.db import AppUser

        u = db.get(AppUser, local_mode.LOCAL_USER_ID)
        assert u is not None and not verify_password("", u.password_hash)


@pytest.mark.parametrize("env, word", [
    ({"STORAGE_BACKEND": "s3"}, "STORAGE_BACKEND=s3"),
    ({"STORAGE_BACKEND": "r2"}, "STORAGE_BACKEND=r2"),
    ({"RAILWAY_ENVIRONMENT": "production"}, "Railway"),
    ({"VERCEL": "1"}, "Vercel"),
    ({"WEB_BASE_URL": "https://tsugite.example.com"}, "WEB_BASE_URL"),
    ({"CORS_ALLOW_ORIGINS": "http://localhost:3000,https://evil.example"}, "CORS_ALLOW_ORIGINS"),
    ({"CORS_ALLOW_ORIGINS": "*"}, "CORS_ALLOW_ORIGINS"),
])
def test_refuses_to_start_with_public_settings(env, word):
    base = {"TSUGITE_LOCAL_MODE": "1", "STORAGE_BACKEND": "local", "WEB_BASE_URL": "http://localhost:3000",
            "CORS_ALLOW_ORIGINS": "http://localhost:3000,http://127.0.0.1:3000"}
    local_mode.check_safe_or_raise(base)  # 手元の設定なら起動してよい
    with pytest.raises(local_mode.UnsafeLocalModeError) as e:
        local_mode.check_safe_or_raise(base | env)
    assert word in str(e.value) and "起動を止めました" in str(e.value)


def test_startup_refuses_before_touching_db(monkeypatch):
    """main の起動処理が、公開用の設定で止まる（uvicorn は起動に失敗する）。"""
    import app.main as main

    monkeypatch.setenv("TSUGITE_LOCAL_MODE", "1")
    monkeypatch.setenv("STORAGE_BACKEND", "r2")
    called = []
    import app.bootstrap as bootstrap

    monkeypatch.setattr(bootstrap, "run_startup_migrations", lambda: called.append(1))
    with pytest.raises(local_mode.UnsafeLocalModeError):
        main._startup_migrations()
    assert called == []


@pytest.mark.parametrize("host, ok", [
    ("localhost:8000", True), ("127.0.0.1:8000", True), ("[::1]:8000", True), ("api:8000", True),
    ("localhost", True), ("evil.example", False), ("192.168.0.10:8000", False), ("localhost.evil.example", False),
])
def test_host_is_checked(local, host, ok):
    r = local.get("/api/ops/centers", headers={"Host": host})
    assert (r.status_code == 200) is ok, (host, r.status_code, r.text)
    if not ok:
        assert r.status_code == 400 and "このパソコン" in r.json()["detail"]


@pytest.mark.parametrize("origin, ok", [
    ("http://localhost:3000", True), ("http://127.0.0.1:3000", True), (None, True),
    ("https://evil.example", False), ("http://localhost.evil.example", False), ("null", False),
])
def test_origin_is_checked_on_changes(local, origin, ok):
    h = {"Origin": origin} if origin else {}
    r = local.post("/api/ops/centers", json={"name": "手元"}, headers=h)
    assert (r.status_code == 201) is ok, (origin, r.status_code, r.text)
    if not ok:
        assert r.status_code == 403
    # 読むだけなら Origin は見ない
    assert local.get("/api/ops/centers", headers=h).status_code == 200


def test_cross_site_without_origin_is_refused(local):
    r = local.post("/api/ops/centers", json={"name": "x"}, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403


def test_v02_data_all_companies_are_gathered_and_editable(client, monkeypatch):
    """v0.2 のキットで作ったデータ：会社なし・登録した会社（2つ）のマニュアル・センター・受講者が、
    手元モードでは全部一覧に出て直せる。社員番号が重なる人は「-2」を付けて残す。何度まとめても同じ。"""
    from app.db import Center, Learner

    h1, t1 = _org(client, company="登録した会社1")
    h2, t2 = _org(client, company="登録した会社2")
    m0 = _make_manual(client, title="会社なしの下書き", tenant_id=None, status="draft")
    m1 = _make_manual(client, title="会社1の下書き", tenant_id=t1, status="draft")
    m2 = _make_manual(client, title="会社2の公開", tenant_id=t2, status="published")
    with client.SessionLocal() as db:
        db.add_all([Center(name="会社なしのセンター"), Center(name="会社1のセンター", tenant_id=t1),
                    Learner(name="会社1の人", code="E001", tenant_id=t1),
                    Learner(name="会社2の人", code="E001", tenant_id=t2), Learner(name="会社なしの人")])
        db.commit()
    del h1, h2

    monkeypatch.setenv("TSUGITE_LOCAL_MODE", "1")
    client.base_url = "http://localhost:8000"
    with client.SessionLocal() as db:
        out = local_mode.gather_into_local(db)
    assert out["manuals"] == 3 and out["centers"] == 2 and out["learners"] == 3 and out["renamed_codes"] == 1
    ids = [m["id"] for m in client.get("/api/manuals").json()["items"]]
    assert {m0, m1, m2} <= set(ids)
    for mid in (m0, m1, m2):
        assert client.patch(f"/api/manuals/{mid}/meta", json={"tags": ["手元"]}).status_code == 200
        assert client.get(f"/api/manuals/{mid}").json()["can_edit"] is True
    assert {c["name"] for c in client.get("/api/ops/centers").json()} == {"会社なしのセンター", "会社1のセンター"}
    codes = sorted(x["code"] or "" for x in client.get("/api/learning/learners").json())
    assert codes == ["", "E001", "E001-2"]
    # 2回目は何も動かさない
    with client.SessionLocal() as db:
        again = local_mode.gather_into_local(db)
    assert all(v == 0 for v in again.values()), again


def test_shared_and_learner_links_still_work(local):
    """手元モードでも、共有 URL と受講者リンクはそのまま開ける。"""
    mid = _make_manual(local, title="共有", tenant_id=None, status="published")
    assert local.get(f"/api/manuals/{mid}").status_code == 200
    with local.SessionLocal() as db:
        local_mode.gather_into_local(db)
    lid = local.post("/api/learning/learners", json={"name": "受講者"}).json()["id"]
    local.post("/api/learning/assignments", json={"manual_id": mid, "learner_ids": [lid]})
    aid = local.get("/api/learning/assignments").json()[0]["id"]
    assert local.get(f"/api/learning/assignments/{aid}").status_code == 200
    assert local.post(f"/api/learning/assignments/{aid}/view").status_code == 200


def test_signup_still_works_when_off(client, monkeypatch):
    monkeypatch.delenv("TSUGITE_LOCAL_MODE", raising=False)
    h, me = _signup(client, company="オフの会社")
    assert me.get("local_mode") is False
    assert client.get("/api/ops/centers", headers=h).status_code == 200
