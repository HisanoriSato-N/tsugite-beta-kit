"""ログイン必須化の試験。

- 入口の漏れを防ぐ：app.routes を全部たどり、「ログインなしで呼べる入口」が許可リスト
  PUBLIC_ROUTES と完全に一致するか。新しい入口でログインの判定を忘れると、ここで落ちる。
- 許可リストにない入口は、ログインなしで呼ぶと必ず 401（日本語の「ログインしてください」）。
- 会社の分離：別の会社の人は、ジョブ・アップロード・プロジェクト・マニュアルを見る・触ることができない。
- 配布済みの共有マニュアル（会社なし・公開）は、ログインなしで画面・動画・QR・字幕・クイズ・
  書き出し・オフライン保存・訳し終わった言語が開ける。まだ訳していない言語は AI を呼ばずに断る。
- 会社を登録しただけの別の会社の管理者は、会社なしのマニュアルを直す・引き取る・AI で訳すことができない。
- 受講者リンクは、ログインなしで最後（テスト・修了証）まで使える。
"""
from __future__ import annotations

# この試験はログインなし・会社の登録から自分で組み立てる（conftest の既定ログインを使わない）
ANON_CLIENT = True

import json
import re
import uuid

from fastapi.routing import APIRoute

from tests.helpers import _put_quiz
from tests.test_platform import _add_member, _make_manual, _org, _org_video, _signup

# 配布済みの共有 URL と同じ形（会社なし・公開）のマニュアルの id
SHARED_ID = uuid.UUID("5a3e0b1c-0000-4000-8000-0000000051d0")

# ログインなしで呼べる入口（これ以外は全部ログインが要る）。足すときは、理由をここに書く。
PUBLIC_ROUTES = {
    # 動いているかの確認（Railway のヘルスチェック）
    ("GET", "/healthz"),
    # ローカル保存のときだけ使う、動画・画像の配信（鍵の付いた URL で配る）
    ("GET", "/api/media/{key:path}"),
    # ログイン・会社の登録・ログアウト
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/signup"),
    ("POST", "/api/auth/logout"),
    # 運用者が会社なしのマニュアルを会社に引き取る（ADMIN_TOKEN のヘッダーが要る。未設定なら 404）
    ("POST", "/api/admin/claim-legacy"),
    # 同じく、会社なしの古いセンター・受講者を会社に引き取る（ADMIN_TOKEN が要る。未設定なら 404）
    ("POST", "/api/admin/claim-ops-legacy"),
    # 配布済みの共有 URL（/manuals/{id}）が使う入口。読める範囲は can_read_manual が決める
    ("GET", "/api/manuals/{manual_id}"),
    ("GET", "/api/manuals/{manual_id}/video"),
    ("GET", "/api/manuals/{manual_id}/captions"),
    ("GET", "/api/manuals/{manual_id}/quiz"),
    ("GET", "/api/manuals/{manual_id}/analysis"),
    # 抜けていそうな工程の知らせ。読める範囲は can_read_manual が決める。AI は呼ばない
    ("GET", "/api/manuals/{manual_id}/gaps"),
    ("GET", "/api/manuals/{manual_id}/export"),
    ("GET", "/api/manuals/{manual_id}/offline/{part}"),
    ("GET", "/api/manuals/{manual_id}/qr.png"),
    # 訳し終わった言語は誰でも見られる。まだ訳していない言語は、同じ会社の人だけが AI で作れる
    ("GET", "/api/manuals/{manual_id}/translate"),
    # 受講者リンク /learn/{割当ID} と修了証が使う入口（割当 ID を知っている人だけ）
    ("GET", "/api/learning/assignments/{assignment_id}"),
    ("GET", "/api/learning/assignments/{assignment_id}/quiz"),
    ("POST", "/api/learning/assignments/{assignment_id}/quiz"),
    ("POST", "/api/learning/assignments/{assignment_id}/view"),
    ("GET", "/api/learning/assignments/{assignment_id}/certificate"),
}


def _needs_login(dependant) -> bool:
    from app.auth import require_user

    for d in dependant.dependencies:
        if d.call is require_user or _needs_login(d):
            return True
    return False


def _api_routes():
    from app.main import app

    for r in app.routes:
        if isinstance(r, APIRoute):
            for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                yield m, r.path, r


# --------------------------------------------------------------------------
# 入口の漏れを防ぐ
# --------------------------------------------------------------------------
def test_public_routes_match_allowlist_exactly():
    public = {(m, p) for m, p, r in _api_routes() if not _needs_login(r.dependant)}
    assert public - PUBLIC_ROUTES == set(), f"ログインの判定が無い入口があります: {sorted(public - PUBLIC_ROUTES)}"
    assert PUBLIC_ROUTES - public == set(), f"許可リストにあるのに無い（またはログインが要る）入口: {sorted(PUBLIC_ROUTES - public)}"


def test_every_other_route_is_401_without_login(client):
    """許可リストにない入口を、ログインなしで1本ずつ呼ぶ → 全部 401（日本語）。"""
    checked = 0
    for m, path, _r in _api_routes():
        if (m, path) in PUBLIC_ROUTES:
            continue
        url = re.sub(r"\{[^}]+\}", lambda _: str(uuid.uuid4()), path)
        r = client.request(m, url, json={})
        assert r.status_code == 401, (m, path, r.status_code, r.text[:200])
        assert r.json()["detail"] == "ログインしてください", (m, path)
        checked += 1
    assert checked >= 100  # 入口の数が大きく減っていない（全部たどれている）


def test_named_entrances_are_401_without_login(client):
    """依頼に名前の出た入口を、本物の id でも確かめる（作成・再実行・一覧・編集・管理）。"""
    h, tid = _org(client)
    vid = _org_video(client, tid)
    up = client.post("/api/uploads/init", headers=h,
                     json={"filename": "a.mp4", "size_bytes": 10, "content_type": "video/mp4"})
    assert up.status_code in (200, 201), up.text
    upload_id = up.json()["upload_id"]
    m = _make_manual(client, tenant_id=tid)
    calls = [
        ("POST", "/api/uploads/init", {"filename": "a.mp4", "size_bytes": 10, "content_type": "video/mp4"}),
        ("GET", f"/api/uploads/{upload_id}/part-url?part_number=1&s3_upload_id=x", None),
        ("PUT", f"/api/uploads/{upload_id}/chunk?index=0", None),
        ("POST", f"/api/uploads/{upload_id}/complete", {}),
        ("POST", "/api/jobs", {"video_id": vid}),
        ("GET", "/api/manuals", None),
        ("GET", "/api/manuals/facets", None),
        ("GET", "/api/projects", None),
        ("POST", "/api/projects", {"name": "x"}),
        ("GET", "/api/learning/manual-options", None),
        ("PATCH", f"/api/manuals/{m}/meta", {"title": "x"}),
        ("GET", f"/api/manuals/{m}/revisions", None),
        ("POST", f"/api/manuals/{m}/revisions/1/restore", None),
        ("POST", f"/api/manuals/{m}/status", {"status": "draft"}),
        ("POST", f"/api/manuals/{m}/edit-proposals", {"instruction": "x"}),
        ("GET", "/api/ops/centers", None),
        ("POST", "/api/ops/demo-seed", None),
        ("GET", f"/api/forecast/centers/{uuid.uuid4()}/items", None),
        ("GET", "/api/learning/learners", None),
        ("POST", "/api/learning/assignments", {"manual_id": m}),
        ("GET", "/api/learning/progress", None),
    ]
    for method, url, body in calls:
        r = client.request(method, url, json=body)
        assert r.status_code == 401, (method, url, r.status_code, r.text[:200])


# --------------------------------------------------------------------------
# 会社の分離：ジョブ・アップロード・プロジェクト
# --------------------------------------------------------------------------
def _init_upload(client, h, **extra):
    return client.post("/api/uploads/init", headers=h, json={
        "filename": "a.mp4", "size_bytes": 4, "content_type": "video/mp4", **extra})


def test_upload_and_job_belong_to_the_company_that_made_them(client):
    ha, ta = _org(client, company="A社")
    hb, _ = _org(client, company="B社")
    r = _init_upload(client, ha)
    assert r.status_code in (200, 201), r.text
    upload_id, video_id = r.json()["upload_id"], r.json()["video_id"]
    # B社は A社のアップロードを続けられない（あることも分からない 404）
    assert client.put(f"/api/uploads/{upload_id}/chunk?index=0", headers=hb, content=b"abcd").status_code == 404
    assert client.get(f"/api/uploads/{upload_id}/part-url?part_number=1&s3_upload_id=x", headers=hb).status_code == 404
    assert client.post(f"/api/uploads/{upload_id}/complete", headers=hb, json={}).status_code == 404
    # A社は続けられる
    assert client.put(f"/api/uploads/{upload_id}/chunk?index=0", headers=ha, content=b"abcd").status_code == 200
    assert client.post(f"/api/uploads/{upload_id}/complete", headers=ha, json={}).status_code == 200
    # B社は A社の動画からジョブを作れない
    assert client.post("/api/jobs", headers=hb, json={"video_id": video_id}).status_code == 404
    r = client.post("/api/jobs", headers=ha, json={"video_id": video_id})
    assert r.status_code == 201, r.text
    job_id = r.json()["job_id"]
    # ジョブの状態・エラー・進み具合は A社だけ
    for path in ("", "/error", "/events"):
        assert client.get(f"/api/jobs/{job_id}{path}", headers=hb).status_code == 404, path
        assert client.get(f"/api/jobs/{job_id}{path}").status_code == 401, path
    assert client.get(f"/api/jobs/{job_id}", headers=ha).status_code == 200
    assert client.get(f"/api/jobs/{job_id}/error", headers=ha).status_code == 200
    from app.db import Job

    with client.SessionLocal() as db:
        meta = db.get(Job, uuid.UUID(job_id)).meta_json
    assert meta["tenant_id"] == str(ta)  # 会社はサーバーが入れる（送られた値は使わない）


def test_job_progress_stream_works_with_access_token_query(client):
    """EventSource はヘッダーを付けられないため ?access_token= で受ける（GET だけ）。"""
    from app.db import Job

    ha, ta = _org(client, company="A社")
    hb, _ = _org(client, company="B社")
    vid = uuid.UUID(_org_video(client, ta))
    with client.SessionLocal() as db:
        j = Job(video_id=vid, status="done", progress_pct=100, meta_json={"tenant_id": str(ta)})
        db.add(j)
        db.commit()
        jid = str(j.id)
    token_a = ha["Authorization"].split(" ", 1)[1]
    token_b = hb["Authorization"].split(" ", 1)[1]
    with client.stream("GET", f"/api/jobs/{jid}/events", params={"access_token": token_a}) as r:
        assert r.status_code == 200
        body = "".join(r.iter_text())
    assert '"status": "done"' in body or '"status":"done"' in body
    assert client.get(f"/api/jobs/{jid}/events", params={"access_token": token_b}).status_code == 404
    assert client.get(f"/api/jobs/{jid}/events", params={"access_token": "でたらめ"}).status_code == 401


def test_viewer_cannot_create_or_retry(client):
    ha, ta = _org(client)
    viewer = _add_member(client, ha, "viewer")
    vid = _org_video(client, ta)
    assert _init_upload(client, viewer).status_code == 403
    assert client.post("/api/jobs", headers=viewer, json={"video_id": vid}).status_code == 403
    editor = _add_member(client, ha, "editor")
    assert _init_upload(client, editor).status_code in (200, 201)
    assert client.post("/api/jobs", headers=editor, json={"video_id": vid}).status_code == 201


def test_projects_are_per_company(client):
    ha, _ = _org(client, company="A社")
    hb, _ = _org(client, company="B社")
    r = client.post("/api/projects", headers=ha, json={"name": "第1倉庫"})
    assert r.status_code == 201 and r.json()["name"] == "第1倉庫"  # 会社の印は画面に出さない
    pid = r.json()["id"]
    assert [p["name"] for p in client.get("/api/projects", headers=ha).json()] == ["第1倉庫"]
    assert client.get("/api/projects", headers=hb).json() == []
    # 他社のプロジェクトにアップロードを足せない
    assert _init_upload(client, hb, project_id=pid).status_code == 404
    assert _init_upload(client, ha, project_id=pid).status_code in (200, 201)


def test_legacy_video_and_job_without_company_cannot_be_used(client):
    """ログイン必須にする前の動画・ジョブ（会社の印なし）は、誰も使えない（会社なし・公開を増やさない）。"""
    from app.db import Job, Video

    ha, _ = _org(client)
    with client.SessionLocal() as db:
        v = Video(filename="old.mp4", storage_key="videos/old/source.mp4", status="uploaded")
        db.add(v)
        db.flush()
        j = Job(video_id=v.id, status="failed", error="x", meta_json=None)
        db.add(j)
        db.commit()
        vid, jid = str(v.id), str(j.id)
    assert client.post("/api/jobs", headers=ha, json={"video_id": vid}).status_code == 404
    assert client.post(f"/api/jobs/{jid}/retry", headers=ha).status_code == 404
    assert client.get(f"/api/jobs/{jid}", headers=ha).status_code == 404


# --------------------------------------------------------------------------
# 会社の分離：マニュアル
# --------------------------------------------------------------------------
def test_other_company_cannot_touch_draft_or_published_manual(client):
    ha, ta = _org(client, company="A社")
    hb, _ = _org(client, company="B社")
    draft = _make_manual(client, tenant_id=ta, status="draft")
    pub = _make_manual(client, tenant_id=ta, status="published")
    steps = client.get(f"/api/manuals/{pub}", headers=ha).json()["sections"][0]["steps"]
    sid = steps[0]["id"]
    # 下書きは、ないものとして扱う（404）
    for method, path, body in (
        ("GET", "", None), ("PATCH", "/meta", {"title": "x"}), ("GET", "/revisions", None),
        ("POST", "/revisions/1/restore", None), ("POST", "/status", {"status": "draft"}),
    ):
        r = client.request(method, f"/api/manuals/{draft}{path}", headers=hb, json=body)
        assert r.status_code == 404, (path, r.status_code)
    # 公開は読めるが、直せない・版の記録や変更案は見えない
    got = client.get(f"/api/manuals/{pub}", headers=hb).json()
    assert got["can_edit"] is False
    assert client.patch(f"/api/manuals/{pub}/meta", headers=hb, json={"title": "x"}).status_code == 403
    assert client.patch(f"/api/manuals/{pub}/steps/{sid}", headers=hb, json={"title": "x"}).status_code == 403
    assert client.post(f"/api/manuals/{pub}/revisions/1/restore", headers=hb).status_code == 403
    assert client.post(f"/api/manuals/{pub}/status", headers=hb, json={"status": "draft"}).status_code == 403
    assert client.get(f"/api/manuals/{pub}/revisions", headers=hb).status_code == 404
    assert client.get(f"/api/manuals/{pub}/edit-proposals", headers=hb).status_code == 403
    assert client.post(f"/api/manuals/{pub}/edit-proposals", headers=hb, json={
        "target_id": sid, "instruction": "x", "mode": "manual", "after": {"title": "y"}}).status_code == 403
    # 他社は、まだ訳していない言語を AI で作れない（費用がかかるため）
    r = client.get(f"/api/manuals/{pub}/translate", params={"lang": "vi"}, headers=hb)
    assert r.status_code == 403 and "会社の人だけ" in r.json()["detail"]
    # 変更案を A社が作っても、B社は反映・却下できない
    p = client.post(f"/api/manuals/{pub}/edit-proposals", headers=ha, json={
        "target_id": sid, "instruction": "x", "mode": "manual", "after": {"title": "y"}}).json()
    assert client.post(f"/api/edit-proposals/{p['id']}/apply", headers=hb).status_code == 403
    assert client.post(f"/api/edit-proposals/{p['id']}/reject", headers=hb).status_code == 403
    assert client.post(f"/api/edit-proposals/{p['id']}/apply").status_code == 401


# --------------------------------------------------------------------------
# 配布済みの共有マニュアル（会社なし・公開）
# --------------------------------------------------------------------------
def _shared_manual(client):
    from app import storage as storage_mod
    from app.db import Job, Manual, ManualSection, ManualStep, Video
    from app.storage import output_captions_key, output_key, output_translation_key

    with client.SessionLocal() as db:
        video = Video(filename="w.mp4", storage_key="videos/shared/source.mp4", status="uploaded",
                      duration_sec=20.0)
        db.add(video)
        db.flush()
        job = Job(video_id=video.id, status="done", progress_pct=100, meta_json=None)
        db.add(job)
        db.flush()
        m = Manual(id=SHARED_ID, job_id=job.id, title="配布済みの手順", status="published", meta_adopted=True)
        db.add(m)
        db.flush()
        sec = ManualSection(manual_id=m.id, order_idx=0, kind="steps", title="作業手順")
        db.add(sec)
        db.flush()
        db.add(ManualStep(section_id=sec.id, order_idx=0, step_no="1", title="箱を置く", timestamp_sec=1.0))
        db.commit()
    st = storage_mod.get_storage()
    st.save_bytes("videos/shared/source.mp4", b"\x00\x00\x00\x18ftypmp42")
    st.save_bytes(output_captions_key(str(SHARED_ID)),
                  json.dumps({"segments": [{"start": 0, "end": 2, "text": "箱を置きます"}]}).encode())
    st.save_bytes(output_key(str(SHARED_ID), "manual.md"), "# 配布済みの手順\n".encode())
    st.save_bytes(output_translation_key(str(SHARED_ID), "en"), json.dumps({
        "lang": "en", "title": "Shared steps", "sections": [], "glossary": [], "source_revision": 1,
    }).encode())
    _put_quiz(client, SHARED_ID)
    return str(SHARED_ID)


def test_shared_manual_opens_without_login_everywhere(client, monkeypatch):
    from app.routers import manuals as manuals_router

    asked: list[str] = []
    monkeypatch.setattr(manuals_router, "_translate_manual",
                        lambda m, lang, a=None: asked.append(lang) or {"lang": lang, "title": "x",
                                                                      "sections": [], "glossary": []})
    mid = _shared_manual(client)
    got = client.get(f"/api/manuals/{mid}")
    assert got.status_code == 200 and got.json()["title"] == "配布済みの手順"
    assert got.json()["can_edit"] is False  # 共有ページでは編集のボタンを出さない
    assert client.get(f"/api/manuals/{mid}/video").status_code == 200
    assert client.get(f"/api/manuals/{mid}/captions").json()["segments"][0]["text"] == "箱を置きます"
    assert len(client.get(f"/api/manuals/{mid}/quiz").json()["questions"]) == 5
    r = client.get(f"/api/manuals/{mid}/export", params={"format": "md"})
    assert r.status_code == 200 and "配布済みの手順" in r.text
    r = client.get(f"/api/manuals/{mid}/qr.png", params={"origin": "https://manuals.example.com"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert client.get(f"/api/manuals/{mid}/offline/video").status_code == 200
    # 訳し終わった言語は見られる。まだ訳していない言語は AI を呼ばずに、分かる言葉で断る
    assert client.get(f"/api/manuals/{mid}/translate", params={"lang": "en"}).json()["title"] == "Shared steps"
    r = client.get(f"/api/manuals/{mid}/translate", params={"lang": "vi"})
    assert r.status_code == 401 and "ログイン" in r.json()["detail"]
    r = client.get(f"/api/manuals/{mid}/export", params={"format": "md", "lang": "vi"})
    assert r.status_code == 401
    assert asked == []


def test_signup_only_company_cannot_edit_claim_or_spend_ai_on_shared_manual(client, monkeypatch):
    """会社を登録しただけの別の会社の管理者（ALLOW_SIGNUP は既定のまま）。"""
    from app.routers import manuals as manuals_router

    asked: list[str] = []
    monkeypatch.setattr(manuals_router, "_translate_manual",
                        lambda m, lang, a=None: asked.append(lang) or {"lang": lang, "title": "x",
                                                                      "sections": [], "glossary": []})
    mid = _shared_manual(client)
    h, me = _signup(client, company="登録しただけの会社")
    assert me["role"] == "admin"
    sid = client.get(f"/api/manuals/{mid}", headers=h).json()["sections"][0]["steps"][0]["id"]
    assert client.get(f"/api/manuals/{mid}", headers=h).json()["can_edit"] is False
    assert client.patch(f"/api/manuals/{mid}/meta", headers=h, json={"title": "乗っ取り"}).status_code == 403
    assert client.patch(f"/api/manuals/{mid}/steps/{sid}", headers=h, json={"title": "x"}).status_code == 403
    assert client.post(f"/api/manuals/{mid}/revisions/1/restore", headers=h).status_code == 403
    assert client.post(f"/api/manuals/{mid}/status", headers=h, json={"status": "draft"}).status_code == 403
    assert client.post(f"/api/manuals/{mid}/edit-proposals", headers=h, json={
        "target_id": sid, "instruction": "x"}).status_code == 403
    assert client.get(f"/api/manuals/{mid}/translate", params={"lang": "vi"}, headers=h).status_code == 403
    assert client.get(f"/api/manuals/{mid}/translate",
                      params={"lang": "en", "refresh": "true"}, headers=h).status_code == 403
    assert asked == []
    # 引き取り（claim-legacy）は運用者の ADMIN_TOKEN が要る。会社の管理者のログインでは動かない
    body = {"tenant_id": me["tenant_id"]}
    assert client.post("/api/admin/claim-legacy", headers=h, json=body).status_code == 404
    monkeypatch.setenv("ADMIN_TOKEN", "operator-secret-for-test")
    assert client.post("/api/admin/claim-legacy", headers=h, json=body).status_code == 403
    assert client.post("/api/admin/claim-legacy", headers={**h, "X-Admin-Token": "wrong"},
                       json=body).status_code == 403
    # 一覧にも出ない（引き取るまで）
    assert mid not in [x["id"] for x in client.get("/api/manuals", headers=h).json()["items"]]


def test_claimed_shared_manual_keeps_public_link_and_becomes_editable(client, monkeypatch):
    mid = _shared_manual(client)
    h, me = _signup(client, company="引き取る会社")
    monkeypatch.setenv("ADMIN_TOKEN", "operator-only")
    r = client.post("/api/admin/claim-legacy", headers={"X-Admin-Token": "operator-only"},
                    json={"tenant_id": me["tenant_id"], "manual_ids": [mid]})
    assert r.status_code == 200 and r.json()["claimed"] == 1
    assert client.get(f"/api/manuals/{mid}").status_code == 200  # 共有 URL は開いたまま
    assert client.get(f"/api/manuals/{mid}", headers=h).json()["can_edit"] is True
    assert mid in [x["id"] for x in client.get("/api/manuals", headers=h).json()["items"]]


# --------------------------------------------------------------------------
# 受講者リンク（ログインなしで最後まで）
# --------------------------------------------------------------------------
def test_learner_link_works_without_login_to_certificate(client, monkeypatch):
    import app.routers.learning as learning_router
    from datetime import date

    monkeypatch.setattr(learning_router, "_today", lambda: date(2026, 12, 24))
    h, tid = _org(client)
    mid = _make_manual(client, tenant_id=tid, status="published")
    _put_quiz(client, mid)
    lid = client.post("/api/learning/learners", headers=h, json={"name": "受講 花子"}).json()["id"]
    r = client.post("/api/learning/assignments", headers=h, json={"manual_id": mid, "learner_ids": [lid]})
    assert r.status_code == 201, r.text
    aid = r.json()["assignment_ids"][0]
    # ここからログインなし
    assert client.get(f"/api/learning/assignments/{aid}").json()["status"] == "not_started"
    assert client.post(f"/api/learning/assignments/{aid}/view").status_code == 200
    q = client.get(f"/api/learning/assignments/{aid}/quiz").json()
    assert len(q["questions"]) == 5
    r = client.post(f"/api/learning/assignments/{aid}/quiz", json={"answers": [0, 0, 0, 0, 0]})
    assert r.status_code == 200 and r.json()["passed"] is True
    cert = client.get(f"/api/learning/assignments/{aid}/certificate")
    assert cert.status_code == 200 and cert.json()["learner_name"] == "受講 花子"
    # 管理側はログインなしでは見られない
    assert client.get("/api/learning/assignments").status_code == 401
    assert client.delete(f"/api/learning/assignments/{aid}").status_code == 401


def test_manager_routes_reads_need_login_and_writes_need_editor(client):
    ha, _ = _org(client)
    viewer = _add_member(client, ha, "viewer")
    editor = _add_member(client, ha, "editor")
    assert client.get("/api/learning/learners", headers=viewer).status_code == 200
    assert client.post("/api/learning/learners", headers=viewer, json={"name": "x"}).status_code == 403
    assert client.post("/api/learning/learners", headers=editor, json={"name": "x"}).status_code == 201
    assert client.post("/api/projects", headers=viewer, json={"name": "x"}).status_code == 403
    # 見本データを入れるのは管理者だけ
    assert client.post("/api/ops/demo-seed", headers=editor).status_code == 403


def test_assignment_only_for_own_company_manual(client):
    """割り当てられるのは自分の会社のマニュアルだけ（受講者リンクから他社の下書き・会社なしが見えないように）。"""
    ha, ta = _org(client, company="A社")
    hb, tb = _org(client, company="B社")
    a_draft = _make_manual(client, tenant_id=ta, status="draft")
    shared = _make_manual(client)  # 会社なし（配布済みの共有）
    lid = client.post("/api/learning/learners", headers=hb, json={"name": "B社の人"}).json()["id"]
    for mid in (a_draft, shared):
        r = client.post("/api/learning/assignments", headers=hb, json={"manual_id": mid, "learner_ids": [lid]})
        assert r.status_code == 404, (mid, r.text)
    own = _make_manual(client, tenant_id=tb)
    r = client.post("/api/learning/assignments", headers=hb, json={"manual_id": own, "learner_ids": [lid]})
    assert r.status_code == 201, r.text


# --------------------------------------------------------------------------
# 公開の入口は AI を呼ばない（analysis の見落としの再発防止）
# --------------------------------------------------------------------------
_SUGGESTION = {
    "target_step_no": "1", "category": "simplify", "category_ja": "簡単にする（S）",
    "title": "定位置化", "proposal": "道具を手前に置く", "expected_savings_sec": 2.0,
    "difficulty": "low", "difficulty_ja": "すぐできる", "rationale": "移動が減る", "caution": None,
}


def _ai_tripwire(monkeypatch):
    """AI を使える状態（鍵あり）にしたうえで、AI と worker の AI の仕事の入口を「呼ばれたら失敗」に差し替える。

    呼ばれた入口の名前を返すリストに残し、そのうえで例外を出す（試験が必ず落ちる）。
    翻訳版の描画（render_translated_manual）は AI を使わないので、積んだ回数だけ数える。
    """
    import sys
    import types

    from app import platform_core as pc
    from app import queue as queue_mod
    from app.config import settings
    from app.routers import documents as documents_router
    from app.routers import jobs as jobs_router
    from app.routers import manuals as manuals_router

    calls: list[str] = []
    renders: list[str] = []

    def trip(name):
        def _f(*a, **k):
            calls.append(name)
            raise AssertionError(f"公開の入口から AI（{name}）が呼ばれた")
        return _f

    fake = types.ModuleType("anthropic")
    fake.Anthropic = trip("anthropic.Anthropic")
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    monkeypatch.setattr(manuals_router, "_HAVE_ANTHROPIC", True)
    for st in {id(settings): settings, id(manuals_router.settings): manuals_router.settings}.values():
        monkeypatch.setattr(st, "ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setattr(manuals_router, "_analysis_generate_kaizen", trip("時短・品質の提案"))
    monkeypatch.setattr(manuals_router, "_translate_manual", trip("翻訳"))
    for mod, name in ((queue_mod, "enqueue_pipeline"), (queue_mod, "enqueue_document_import"),
                      (jobs_router, "enqueue_pipeline"), (documents_router, "enqueue_document_import"),
                      (pc, "enqueue_rerender")):
        monkeypatch.setattr(mod, name, trip(name))
    monkeypatch.setattr(manuals_router, "enqueue_translated_render",
                        lambda mid, lang: renders.append(lang) or "tr")
    return calls, renders


def _analysis_states():
    """キャッシュ無し・古い版（version<2）・提案が空、の3通り。"""
    base = {
        "total_cycle_sec": 19.0, "hourly_rate_jpy": 1500, "total_cost_jpy": 8,
        "steps": [{"step_no": "1", "title": "箱を置く", "start_sec": 1.0, "duration_sec": 19.0,
                   "share_pct": 100.0, "cost_jpy": 8, "is_critical": False, "is_bottleneck": False}],
        "expected_savings_sec_total": 0.0, "expected_cycle_after_sec": 19.0,
        "expected_savings_cost_jpy": None, "generated_by": None,
    }
    return {
        "キャッシュ無し": None,
        "古い版": {**base, "version": 1, "suggestions": [_SUGGESTION]},
        "提案が空": {**base, "version": 2, "suggestions": [], "suggestions_status": "llm_unavailable"},
    }


def _read(st, key):
    with st.open(key) as fh:
        return fh.read()


def _hit_every_public_get(client, mid, aid, h):
    """PUBLIC_ROUTES の GET を全部たたく（AI を呼ばないことを見るため。状態の番号は問わない）。"""
    paths = [
        "/healthz", "/api/media/videos/shared/source.mp4",
        f"/api/manuals/{mid}", f"/api/manuals/{mid}/video", f"/api/manuals/{mid}/captions",
        f"/api/manuals/{mid}/quiz", f"/api/manuals/{mid}/gaps", f"/api/manuals/{mid}/analysis",
        f"/api/manuals/{mid}/export?format=md", f"/api/manuals/{mid}/export?format=pdf",
        f"/api/manuals/{mid}/export?format=html&lang=en", f"/api/manuals/{mid}/export?format=md&lang=vi",
        f"/api/manuals/{mid}/offline/video", f"/api/manuals/{mid}/offline/manual.json",
        f"/api/manuals/{mid}/qr.png?origin=https://manuals.example.com",
        f"/api/manuals/{mid}/translate?lang=en", f"/api/manuals/{mid}/translate?lang=vi",
        f"/api/learning/assignments/{aid}", f"/api/learning/assignments/{aid}/quiz",
        f"/api/learning/assignments/{aid}/certificate",
    ]
    got = {}
    for p in paths:
        r = client.get(p, headers=h)
        assert r.status_code < 500, (p, r.status_code, r.text[:200])
        got[p] = r.status_code
    # GET 以外の公開の入口のうち、受講者リンクのもの（ほかはログインそのもの・ADMIN_TOKEN）
    assert client.post(f"/api/learning/assignments/{aid}/view", headers=h).status_code < 500
    assert client.post(f"/api/learning/assignments/{aid}/quiz", headers=h,
                       json={"answers": [0, 0, 0, 0, 0]}).status_code < 500
    return got


def test_public_routes_never_call_ai_for_anon_other_company_or_companyless(client, monkeypatch):
    from app import storage as storage_mod
    from app.storage import output_analysis_key, output_translation_key

    calls, renders = _ai_tripwire(monkeypatch)
    shared = _shared_manual(client)  # 会社なし・公開
    owner_h, tid = _org(client, company="持ち主の会社")
    own = _make_manual(client, tenant_id=tid, status="published")  # 会社あり・公開
    _put_quiz(client, own)
    lid = client.post("/api/learning/learners", headers=owner_h, json={"name": "受講 太郎"}).json()["id"]
    aid = client.post("/api/learning/assignments", headers=owner_h,
                      json={"manual_id": own, "learner_ids": [lid]}).json()["assignment_ids"][0]
    st = storage_mod.get_storage()
    st.save_bytes(output_translation_key(own, "en"), json.dumps({
        "lang": "en", "title": "Own", "sections": [], "glossary": [], "source_revision": 1}).encode())
    other_h, _ = _org(client, company="別の会社")
    callers = {"ログインなし": {}, "別の会社": other_h}

    for label, state in _analysis_states().items():
        for mid in (shared, own):
            key = output_analysis_key(mid)
            if state is None:
                assert not st.exists(key)  # 最初の状態（まだ誰も開いていない）
            else:
                st.save_bytes(key, json.dumps(state, ensure_ascii=False).encode("utf-8"))
            before = _read(st, key) if st.exists(key) else None
            for who, h in callers.items():
                got = _hit_every_public_get(client, mid, aid, h)
                assert got[f"/api/manuals/{mid}"] == 200, (label, who)
                r = client.get(f"/api/manuals/{mid}/analysis", headers=h)
                assert r.status_code == 200, (label, who, r.text)
                body = r.json()
                assert body["steps"], (label, who)
                if state is not None and state["suggestions"]:
                    # 古い版でもキャッシュをそのまま返す（作り直さない）
                    assert body["suggestions"][0]["title"] == "定位置化"
                else:
                    assert body["suggestions"] == [] and body["suggestions_status"] == "not_allowed"
                # 未翻訳はログインなし 401・他社 403（AI は呼ばない）
                assert got[f"/api/manuals/{mid}/translate?lang=vi"] in (401, 403)
                # 空の結果でキャッシュを上書きしない（会社の人が後で開いたときに作れるように）
                after = _read(st, key) if st.exists(key) else None
                assert after == before, (label, who)
    assert calls == []
    assert set(renders) <= {"en"}  # 訳し終わった言語の描画だけ（AI なし）


def test_same_company_member_still_generates_analysis(client, monkeypatch):
    from app import storage as storage_mod
    from app.routers import manuals as manuals_router
    from app.storage import output_analysis_key

    _ai_tripwire(monkeypatch)
    made: list[str] = []
    monkeypatch.setattr(manuals_router, "_analysis_generate_kaizen",
                        lambda m, steps, total: made.append(str(m.id)) or [dict(_SUGGESTION)])
    h, tid = _org(client, company="自分の会社")
    viewer_h = _add_member(client, h, "viewer")
    st = storage_mod.get_storage()
    for label, state in _analysis_states().items():
        mid = _make_manual(client, tenant_id=tid, status="published")
        key = output_analysis_key(mid)
        if state is not None:
            st.save_bytes(key, json.dumps(state, ensure_ascii=False).encode("utf-8"))
        # 共有 URL をログインなしで開いても作らない
        assert client.get(f"/api/manuals/{mid}/analysis").json()["suggestions_status"] in ("not_allowed", "ok")
        assert mid not in made
        # 同じ会社の人（見る人でも）が開くと作られ、保存される
        for hh in (viewer_h,):
            body = client.get(f"/api/manuals/{mid}/analysis", headers=hh).json()
            assert body["suggestions_status"] == "ok" and body["suggestions"][0]["title"] == "定位置化", label
        assert made.count(mid) == 1, label
        saved = json.loads(_read(st, key))
        assert saved["version"] == 2 and saved["suggestions"], label
        # 2回目はキャッシュから（もう呼ばない）
        client.get(f"/api/manuals/{mid}/analysis", headers=h)
        assert made.count(mid) == 1, label
