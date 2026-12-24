"""プラットフォーム化の試験。

一覧・横断検索（表記ゆれ）・フォルダ/タグ・アップロード時の入力の引き継ぎ・
ログインと会社の分離・役割・状態と版・編集後の作り直し・対話で直す・確認チェック・
ジョブのやり直し・既存の共有URLがログインなしで開けること。
"""
from __future__ import annotations

# ログイン必須化：この試験はログインなし・会社の登録から自分で組み立てる（conftest の既定ログインを使わない）
ANON_CLIENT = True

import json
import uuid

import pytest

from app.text_norm import normalize, tokens


# --------------------------------------------------------------------------
# 組み立て
# --------------------------------------------------------------------------
def _make_manual(client, *, title="箱のギフトラッピング", steps=None, tenant_id=None,
                 status="published", folder_site=None, folder_process=None, tags=None,
                 worker_name=None, captions=None, meta=None):
    from app.db import Job, Manual, ManualSection, ManualStep, Video

    steps = steps or [
        ("1", "箱を置く", "台の中央に箱を置く", None, 1.0, False),
        ("2", "テープで留める", "両面テープを短辺に貼る", "カッターの刃に注意", 10.0, True),
        ("3", "角を折る", "角を三角に折り込む", None, 20.0, False),
    ]
    with client.SessionLocal() as db:
        video = Video(filename="w.mp4", storage_key="videos/x/source.mp4", status="uploaded")
        db.add(video)
        db.flush()
        job = Job(video_id=video.id, status="done", progress_pct=100, meta_json=meta)
        db.add(job)
        db.flush()
        m = Manual(
            job_id=job.id, title=title, tenant_id=tenant_id, status=status,
            folder_site=folder_site, folder_process=folder_process, tags=tags,
            worker_name=worker_name, meta_adopted=meta is None,
        )
        db.add(m)
        db.flush()
        sec = ManualSection(manual_id=m.id, order_idx=0, kind="steps", title="作業手順")
        db.add(sec)
        db.flush()
        for i, (no, t, d, warn, ts, crit) in enumerate(steps):
            db.add(ManualStep(section_id=sec.id, order_idx=i, step_no=no, title=t,
                              description_md=d, safety_warning=warn, timestamp_sec=ts,
                              is_critical=crit))
        db.commit()
        mid = m.id
    if captions:
        p = client.storage_dir / "outputs" / str(mid)
        p.mkdir(parents=True, exist_ok=True)
        (p / "captions.json").write_text(json.dumps({"segments": captions}, ensure_ascii=False),
                                         encoding="utf-8")
    return str(mid)


def _signup(client, company="A社", email=None, name="山田"):
    email = email or f"{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/api/auth/signup", json={
        "company_name": company, "display_name": name, "email": email, "password": "password-123",
    })
    assert r.status_code == 201, r.text
    body = r.json()
    return {"Authorization": f"Bearer {body['token']}"}, body["me"]


def _add_member(client, admin_h, role, name="鈴木"):
    email = f"{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/api/auth/members", headers=admin_h, json={
        "display_name": name, "email": email, "role": role, "password": "password-123",
    })
    assert r.status_code == 201, r.text
    r = client.post("/api/auth/login", json={"email": email, "password": "password-123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _org(client, company="A社"):
    """会社を登録して、その管理者のヘッダーと会社の id を返す（ログイン必須化 ）。"""
    h, me = _signup(client, company=company)
    return h, uuid.UUID(me["tenant_id"])


def _org_video(client, tid, filename="a.mp4", key="videos/a/source.mp4"):
    """その会社がアップロードした動画（会社の印つきのプロジェクトに入れる）。"""
    from app.db import Project, Video
    from app.ownership import project_name_for

    with client.SessionLocal() as db:
        p = Project(name=project_name_for(tid, filename))
        db.add(p)
        db.flush()
        v = Video(project_id=p.id, filename=filename, storage_key=key, status="uploaded")
        db.add(v)
        db.commit()
        return str(v.id)


@pytest.fixture()
def rerenders(monkeypatch):
    from app import platform_core as pc

    calls: list[str] = []
    monkeypatch.setattr(pc, "enqueue_rerender", lambda mid: calls.append(str(mid)) or True)
    return calls


# --------------------------------------------------------------------------
# 正規化
# --------------------------------------------------------------------------
@pytest.mark.parametrize("variant", ["ﾃｰﾌﾟ", "てーぷ", "テープ", "テ－プ", "ﾃ-ﾌﾟ"])
def test_normalize_kana_and_width_variants_match(variant):
    assert normalize(variant) == normalize("テープ") == "てーぷ"


def test_normalize_alnum_width_and_case():
    assert normalize("ＴＡＰＥ　１０ｍｍ") == "tape 10mm"
    assert tokens("  テープ　 カッター ") == ["てーぷ", "かったー"]


# --------------------------------------------------------------------------
# 一覧・横断検索・フォルダ/タグ
# --------------------------------------------------------------------------
def test_list_requires_login_and_shows_own_company(client):
    h, tid = _org(client)
    a = _make_manual(client, title="ギフト包装", tenant_id=tid)
    b = _make_manual(client, title="検品の手順", tenant_id=tid)
    legacy = _make_manual(client, title="導入前の共有マニュアル")
    # ログイン必須化：ログインなしの一覧は 401（分かる言葉で）
    r = client.get("/api/manuals")
    assert r.status_code == 401 and r.json()["detail"] == "ログインしてください"
    r = client.get("/api/manuals", headers=h)
    assert r.status_code == 200, r.text
    ids = {x["id"] for x in r.json()["items"]}
    assert {a, b} <= ids and legacy not in ids  # 会社なしは引き取るまで誰の一覧にも出ない
    item = next(x for x in r.json()["items"] if x["id"] == a)
    assert item["step_count"] == 3 and item["critical_count"] == 1
    assert item["status_label"] == "公開"


@pytest.mark.parametrize("q", ["ﾃｰﾌﾟ", "てーぷ", "テープ"])
def test_search_hits_step_text_regardless_of_kana_width(client, q):
    h, tid = _org(client)
    hit = _make_manual(client, title="ギフト包装", tenant_id=tid)
    miss = _make_manual(client, title="フォークリフト点検", tenant_id=tid, steps=[
        ("1", "爪を確認", "フォークの爪を見る", None, 1.0, False)])
    r = client.get("/api/manuals", params={"q": q}, headers=h)
    ids = [x["id"] for x in r.json()["items"]]
    assert hit in ids and miss not in ids
    item = next(x for x in r.json()["items"] if x["id"] == hit)
    assert any("テープ" in h["text"] for h in item["hits"])
    assert any(h["step_no"] == "2" for h in item["hits"])


def test_search_covers_safety_warning_captions_and_and_semantics(client):
    h, tid = _org(client)
    m = _make_manual(client, title="梱包", tenant_id=tid, captions=[
        {"start": 11.0, "end": 13.0, "text": "ここでシーラーを使います"},
    ])
    r = client.get("/api/manuals", params={"q": "かったー"}, headers=h)  # 注意書き
    assert m in [x["id"] for x in r.json()["items"]]
    r = client.get("/api/manuals", params={"q": "ｼｰﾗｰ"}, headers=h)  # 字幕（半角カナ）
    items = r.json()["items"]
    assert m in [x["id"] for x in items]
    cap = [h for h in items[0]["hits"] if h["kind"] == "caption"]
    assert cap and cap[0]["step_no"] == "2"  # 字幕の時刻 11 秒は手順2（10秒〜）
    # AND：両方の語を含むものだけ
    assert client.get("/api/manuals", params={"q": "テープ 角"}, headers=h).json()["total"] == 1
    assert client.get("/api/manuals", params={"q": "テープ 存在しない語"}, headers=h).json()["total"] == 0


def test_folders_tags_filters_and_facets(client):
    h, tid = _org(client)
    a = _make_manual(client, title="A", folder_site="越谷センター", folder_process="梱包",
                     tags=["作業者:佐藤", "設備:シーラー"], tenant_id=tid)
    b = _make_manual(client, title="B", folder_site="越谷センター", folder_process="検品",
                     tags=["言語:vi"], tenant_id=tid)
    c = _make_manual(client, title="C", tenant_id=tid)
    r = client.get("/api/manuals", params={"site": "越谷センター"}, headers=h)
    assert {x["id"] for x in r.json()["items"]} == {a, b}
    r = client.get("/api/manuals", params={"site": "越谷センター", "process": "梱包"}, headers=h)
    assert [x["id"] for x in r.json()["items"]] == [a]
    r = client.get("/api/manuals", params={"tag": "設備:ｼｰﾗｰ"}, headers=h)  # 表記ゆれでも当たる
    assert [x["id"] for x in r.json()["items"]] == [a]
    r = client.get("/api/manuals", params={"site": "（未分類）"}, headers=h)
    assert [x["id"] for x in r.json()["items"]] == [c]
    assert client.get("/api/manuals/facets").status_code == 401
    f = client.get("/api/manuals/facets", headers=h).json()
    site = next(n for n in f["folders"] if n["site"] == "越谷センター")
    assert site["count"] == 2 and {p["name"] for p in site["processes"]} == {"梱包", "検品"}
    assert f["folders"][-1]["site"] == "（未分類）"
    assert {t["name"] for t in f["tags"]} == {"作業者:佐藤", "設備:シーラー", "言語:vi"}


def test_patch_meta_updates_folder_tags_and_bumps_revision(client, rerenders):
    h, tid = _org(client)
    m = _make_manual(client, tenant_id=tid)
    assert client.patch(f"/api/manuals/{m}/meta", json={"title": "x"}).status_code == 401
    r = client.patch(f"/api/manuals/{m}/meta", headers=h, json={
        "folder_site": " 本社 ライン1 ", "folder_process": "梱包",
        "tags": ["作業者:佐藤", "作業者:佐藤", " 設備:シーラー "], "worker_name": "佐藤",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["folder_site"] == "本社 ライン1"
    assert body["tags"] == ["作業者:佐藤", "設備:シーラー"]
    assert body["revision"] == 2
    # 検索の索引は版が上がると作り直される（作業者名でも当たる）
    assert client.get("/api/manuals", params={"q": "佐藤 ﾗｲﾝ1"}, headers=h).json()["total"] == 1


# --------------------------------------------------------------------------
# アップロード時の入力 → 完成したマニュアルへ引き継ぎ
# --------------------------------------------------------------------------
def test_job_create_stores_meta_and_manual_adopts_it(client):
    from app.db import Job, Manual

    h, tid = _org(client)
    vid = _org_video(client, tid)
    r = client.post("/api/jobs", headers=h, json={
        "video_id": vid, "title": "シール貼り", "folder_site": "第2工場",
        "folder_process": "仕上げ", "tags": ["設備:ラベラー"], "worker_name": "田中",
    })
    assert r.status_code == 201, r.text
    job_id = r.json()["job_id"]
    with client.SessionLocal() as db:
        job = db.get(Job, uuid.UUID(job_id))
        assert job.meta_json["folder_site"] == "第2工場"
        m = Manual(job_id=job.id, title="AIが付けた題名")  # worker が作る行と同じ
        db.add(m)
        db.commit()
        mid = str(m.id)
    got = client.get(f"/api/manuals/{mid}", headers=h).json()
    assert got["title"] == "シール貼り"
    assert got["folder_site"] == "第2工場" and got["folder_process"] == "仕上げ"
    assert got["tags"] == ["設備:ラベラー"] and got["worker_name"] == "田中"
    # ログイン必須化：作ったマニュアルは必ず会社の下書きになる（会社なし・公開は増えない）
    assert got["status"] == "draft" and got["has_tenant"] is True


def test_logged_in_upload_creates_tenant_draft(client):
    from app.db import Manual

    h, tid = _org(client)
    vid = _org_video(client, tid, key="videos/b/source.mp4")
    job_id = client.post("/api/jobs", headers=h, json={"video_id": vid}).json()["job_id"]
    with client.SessionLocal() as db:
        m = Manual(job_id=uuid.UUID(job_id), title="新しい手順")
        db.add(m)
        db.commit()
        mid = str(m.id)
    # 匿名では見えない（下書き）
    assert client.get(f"/api/manuals/{mid}").status_code == 404
    got = client.get(f"/api/manuals/{mid}", headers=h).json()
    assert got["status"] == "draft" and got["has_tenant"] is True and got["can_edit"] is True
    assert client.get("/api/manuals").status_code == 401
    assert mid in [x["id"] for x in client.get("/api/manuals", headers=h).json()["items"]]


# --------------------------------------------------------------------------
# ログイン・会社の分離・役割
# --------------------------------------------------------------------------
def test_signup_login_me_logout(client):
    h, me = _signup(client, company="テスト物流", name="管理 太郎")
    assert me["role"] == "admin" and me["tenant_name"] == "テスト物流"
    assert client.get("/api/auth/me", headers=h).status_code == 200
    assert client.get("/api/auth/me").status_code == 401
    bad = client.post("/api/auth/login", json={"email": me["email"], "password": "wrong-pass"})
    assert bad.status_code == 401
    assert client.post("/api/auth/logout", headers=h).status_code == 204
    assert client.get("/api/auth/me", headers=h).status_code == 401


def test_duplicate_email_rejected(client):
    _signup(client, email="dup@example.com")
    r = client.post("/api/auth/signup", json={
        "company_name": "B", "display_name": "B", "email": "DUP@example.com", "password": "password-123"})
    assert r.status_code == 409


def test_tenant_isolation_list_search_api(client):
    ha, me_a = _signup(client, company="A社")
    hb, me_b = _signup(client, company="B社")
    secret = _make_manual(client, title="A社の秘伝テープ貼り", tenant_id=uuid.UUID(me_a["tenant_id"]),
                          status="draft")
    reviewed = _make_manual(client, title="A社の確認済み", tenant_id=uuid.UUID(me_a["tenant_id"]),
                            status="reviewed")
    # A社からは見える
    assert secret in [x["id"] for x in client.get("/api/manuals", headers=ha).json()["items"]]
    assert client.get(f"/api/manuals/{secret}", headers=ha).status_code == 200
    # B社からは一覧・検索・API のどれからも見えない
    items = client.get("/api/manuals", headers=hb).json()["items"]
    assert secret not in [x["id"] for x in items]
    assert reviewed not in [x["id"] for x in items]
    assert client.get("/api/manuals", headers=hb, params={"q": "秘伝"}).json()["total"] == 0
    for h in (hb, {}):
        for path in ("", "/video", "/captions", "/quiz", "/analysis", "/export?format=md",
                     "/translate?lang=ja"):
            r = client.get(f"/api/manuals/{secret}{path}", headers=h)
            assert r.status_code == 404, (path, r.status_code, r.text)
    for path in ("/revisions", "/edit-proposals"):
        assert client.get(f"/api/manuals/{secret}{path}", headers=hb).status_code == 404, path
        assert client.get(f"/api/manuals/{secret}{path}").status_code == 401, path
    opts = client.get("/api/learning/manual-options", headers=hb).json()
    assert secret not in [o["id"] for o in opts]
    assert client.patch(f"/api/manuals/{secret}/meta", headers=hb,
                        json={"title": "乗っ取り"}).status_code == 404
    # ログインなしは一覧・検索・選択肢・変更とも 401
    assert client.get("/api/manuals", params={"q": "秘伝"}).status_code == 401
    assert client.get("/api/learning/manual-options").status_code == 401
    assert client.patch(f"/api/manuals/{secret}/meta", json={"title": "乗っ取り"}).status_code == 401
    facets_b = client.get("/api/manuals/facets", headers=hb).json()
    assert sum(n["count"] for n in facets_b["folders"]) == 0


def test_viewer_sees_only_reviewed_and_published(client):
    ha, me = _signup(client)
    viewer = _add_member(client, ha, "viewer")
    tid = uuid.UUID(me["tenant_id"])
    d = _make_manual(client, title="下書き", tenant_id=tid, status="draft")
    r = _make_manual(client, title="確認済み", tenant_id=tid, status="reviewed")
    ids = [x["id"] for x in client.get("/api/manuals", headers=viewer).json()["items"]]
    assert r in ids and d not in ids
    assert client.get(f"/api/manuals/{d}", headers=viewer).status_code == 404
    got = client.get(f"/api/manuals/{r}", headers=viewer).json()
    assert got["can_edit"] is False
    assert client.patch(f"/api/manuals/{r}/meta", headers=viewer, json={"title": "x"}).status_code == 403


def test_status_workflow_and_role_rules(client, rerenders):
    ha, me = _signup(client)
    editor = _add_member(client, ha, "editor")
    reviewer = _add_member(client, ha, "reviewer")
    m = _make_manual(client, tenant_id=uuid.UUID(me["tenant_id"]), status="draft")
    r = client.post(f"/api/manuals/{m}/status", headers=editor, json={"status": "reviewed"})
    assert r.status_code == 403
    r = client.post(f"/api/manuals/{m}/status", headers=reviewer, json={"status": "reviewed"})
    assert r.status_code == 200 and r.json()["status"] == "reviewed" and r.json()["revision"] == 2
    r = client.post(f"/api/manuals/{m}/status", headers=reviewer, json={"status": "published"})
    assert r.json()["status"] == "published"
    # 公開になったら匿名でも共有URLで開ける（一覧には出さない）
    assert client.get(f"/api/manuals/{m}").status_code == 200
    assert client.get("/api/manuals").status_code == 401
    revs = client.get(f"/api/manuals/{m}/revisions", headers=reviewer).json()
    assert [x["revision"] for x in revs] == [2, 1]
    assert "確認済み → 公開" in revs[0]["note"]
    # 導入前（会社なし）のマニュアルは状態を変えられない（共有URLを守る）
    legacy = _make_manual(client)
    assert client.post(f"/api/manuals/{legacy}/status", headers=reviewer,
                       json={"status": "draft"}).status_code == 403


def test_member_management_admin_only(client):
    ha, _ = _signup(client)
    editor = _add_member(client, ha, "editor")
    assert client.get("/api/auth/members", headers=editor).status_code == 403
    members = client.get("/api/auth/members", headers=ha).json()
    assert {m["role"] for m in members} == {"admin", "editor"}


# --------------------------------------------------------------------------
# 既存の共有URL・QR はログインなしで今までどおり
# --------------------------------------------------------------------------
def test_legacy_share_url_and_qr_open_without_login(client):
    m = _make_manual(client)
    assert client.get(f"/api/manuals/{m}").status_code == 200
    assert client.get(f"/api/manuals/{m}/captions").status_code == 200
    assert client.get(f"/api/manuals/{m}/quiz").status_code == 200
    r = client.get(f"/api/manuals/{m}/qr.png", params={"origin": "https://example.com", "t": 10})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"


def test_claim_legacy_requires_admin_token_and_keeps_public_link(client, monkeypatch):
    ha, me = _signup(client)
    m = _make_manual(client)
    assert client.post("/api/admin/claim-legacy", json={"tenant_id": me["tenant_id"]}).status_code == 404
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    assert client.post("/api/admin/claim-legacy", json={"tenant_id": me["tenant_id"]},
                       headers={"X-Admin-Token": "nope"}).status_code == 403
    r = client.post("/api/admin/claim-legacy", json={"tenant_id": me["tenant_id"]},
                    headers={"X-Admin-Token": "s3cret"})
    assert r.json()["claimed"] == 1
    assert client.get(f"/api/manuals/{m}").status_code == 200  # 公開のまま
    assert m in [x["id"] for x in client.get("/api/manuals", headers=ha).json()["items"]]
    assert client.get("/api/manuals").status_code == 401


# --------------------------------------------------------------------------
# 編集 → 版が上がる・作り直し・元に戻す・セクションをまたぐ並べ替え
# --------------------------------------------------------------------------
def _steps(client, mid, h=None):
    got = client.get(f"/api/manuals/{mid}", headers=h or {}).json()
    return got, [st for s in got["sections"] for st in s["steps"]]


def test_patch_step_bumps_revision_rerenders_and_restore(client, rerenders):
    h, tid = _org(client)
    m = _make_manual(client, tenant_id=tid)
    got, steps = _steps(client, m, h)
    sid = steps[1]["id"]
    assert client.patch(f"/api/manuals/{m}/steps/{sid}", json={"title": "x"}).status_code == 401
    r = client.patch(f"/api/manuals/{m}/steps/{sid}", headers=h, json={"title": "テープでしっかり留める"})
    assert r.status_code == 200, r.text
    got, _ = _steps(client, m, h)
    assert got["revision"] == 2 and got["version"] == "v2.0"
    assert rerenders == [m]
    # 同じ値で保存しても版は上がらない
    client.patch(f"/api/manuals/{m}/steps/{sid}", headers=h, json={"title": "テープでしっかり留める"})
    assert _steps(client, m, h)[0]["revision"] == 2
    # 元に戻す（第1版）→ 版は 3 に上がり、中身は元どおり（ログインなしは 401）
    assert client.post(f"/api/manuals/{m}/revisions/1/restore").status_code == 401
    r = client.post(f"/api/manuals/{m}/revisions/1/restore", headers=h)
    assert r.status_code == 200 and r.json()["revision"] == 3
    got, steps = _steps(client, m, h)
    assert steps[1]["title"] == "テープで留める"


def test_reorder_across_sections_moves_section_id(client, rerenders):
    from app.db import ManualSection

    h, tid = _org(client)
    m = _make_manual(client, tenant_id=tid)
    with client.SessionLocal() as db:
        s2 = ManualSection(manual_id=uuid.UUID(m), order_idx=1, kind="steps", title="仕上げ")
        db.add(s2)
        db.commit()
        s2id = str(s2.id)
    _, steps = _steps(client, m, h)
    r = client.patch(f"/api/manuals/{m}/steps/{steps[2]['id']}", headers=h,
                     json={"section_id": s2id, "order_idx": 0})
    assert r.status_code == 200, r.text
    got, _ = _steps(client, m, h)
    sec2 = next(s for s in got["sections"] if s["id"] == s2id)
    assert [st["title"] for st in sec2["steps"]] == ["角を折る"]
    other = _make_manual(client, tenant_id=tid)
    other_sec = client.get(f"/api/manuals/{other}", headers=h).json()["sections"][0]["id"]
    r = client.patch(f"/api/manuals/{m}/steps/{steps[0]['id']}", headers=h, json={"section_id": other_sec})
    assert r.status_code == 422


def test_translation_marked_stale_after_edit(client, rerenders):
    h, tid = _org(client)
    m = _make_manual(client, tenant_id=tid)
    cache = client.storage_dir / "outputs" / m / "translations"
    cache.mkdir(parents=True)
    (cache / "vi.json").write_text(json.dumps({
        "lang": "vi", "title": "Gói quà", "sections": [], "glossary": [], "source_revision": 1,
    }), encoding="utf-8")
    r = client.get(f"/api/manuals/{m}/translate", params={"lang": "vi"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["stale"] is False
    _, steps = _steps(client, m, h)
    client.patch(f"/api/manuals/{m}/steps/{steps[0]['id']}", headers=h, json={"title": "箱を台に置く"})
    r = client.get(f"/api/manuals/{m}/translate", params={"lang": "vi"}, headers=h)
    assert r.json()["stale"] is True and r.json()["current_revision"] == 2


# --------------------------------------------------------------------------
# 対話で直す（箇所を選んで頼む → 差分 → 反映 → 版を上げる → 元に戻す）
# --------------------------------------------------------------------------
def test_chat_edit_manual_mode_diff_apply_and_undo(client, rerenders):
    h, tid = _org(client)
    m = _make_manual(client, tenant_id=tid)
    _, steps = _steps(client, m, h)
    sid = steps[1]["id"]
    r = client.post(f"/api/manuals/{m}/edit-proposals", headers=h, json={
        "target_id": sid, "instruction": "注意書きをやさしく", "mode": "manual",
        "after": {"safety_warning": "カッターは刃を出したまま置かない"},
    })
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["status"] == "proposed" and p["base_revision"] == 1
    assert p["diffs"] == [{"field": "safety_warning", "label": "注意書き（⚠）",
                           "before": "カッターの刃に注意",
                           "after": "カッターは刃を出したまま置かない"}]
    # まだ本体は変わらない
    assert _steps(client, m, h)[1][1]["safety_warning"] == "カッターの刃に注意"
    r = client.post(f"/api/edit-proposals/{p['id']}/apply", headers=h)
    assert r.status_code == 200 and r.json()["applied_revision"] == 2
    got, steps = _steps(client, m, h)
    assert steps[1]["safety_warning"] == "カッターは刃を出したまま置かない"
    assert got["revision"] == 2 and rerenders == [m]
    assert client.post(f"/api/edit-proposals/{p['id']}/apply", headers=h).status_code == 409
    revs = client.get(f"/api/manuals/{m}/revisions", headers=h).json()
    assert "注意書きをやさしく" in revs[0]["note"]
    # 元に戻す
    client.post(f"/api/manuals/{m}/revisions/1/restore", headers=h)
    assert _steps(client, m, h)[1][1]["safety_warning"] == "カッターの刃に注意"


def test_chat_edit_ai_mode_without_key_is_503_and_no_change(client):
    h, tid = _org(client)
    m = _make_manual(client, tenant_id=tid)
    _, steps = _steps(client, m, h)
    r = client.post(f"/api/manuals/{m}/edit-proposals", headers=h, json={
        "target_id": steps[0]["id"], "instruction": "もっと短く"})
    assert r.status_code == 503
    assert client.get(f"/api/manuals/{m}/edit-proposals", headers=h).json() == []


def test_chat_edit_ai_mode_with_stubbed_model(client, monkeypatch, rerenders):
    from app.routers import chat_edit

    seen = {}

    def fake(title, step, ctx, instruction):
        seen.update(step=step, ctx=ctx, instruction=instruction)
        return {"title": step["title"], "description_md": "箱を台のまん中に置きます。",
                "explanation": "説明を短くしました"}

    monkeypatch.setattr(chat_edit, "ai_propose_step", fake)
    h, tid = _org(client)
    m = _make_manual(client, tenant_id=tid)
    _, steps = _steps(client, m, h)
    r = client.post(f"/api/manuals/{m}/edit-proposals", headers=h, json={
        "target_id": steps[0]["id"], "instruction": "やさしい日本語に"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert [d["field"] for d in p["diffs"]] == ["description_md"]  # 題名は変わっていない
    assert p["explanation"] == "説明を短くしました" and p["source"] == "ai"
    assert seen["ctx"] == {"prev": None, "next": "テープで留める"}
    assert client.post(f"/api/edit-proposals/{p['id']}/reject", headers=h).json()["status"] == "rejected"
    assert _steps(client, m, h)[0]["revision"] == 1


def test_chat_edit_stale_flag_when_manual_changed_after_proposal(client, rerenders):
    h, tid = _org(client)
    m = _make_manual(client, tenant_id=tid)
    _, steps = _steps(client, m, h)
    p = client.post(f"/api/manuals/{m}/edit-proposals", headers=h, json={
        "target_id": steps[0]["id"], "instruction": "x", "mode": "manual",
        "after": {"title": "箱を置く（中央）"}}).json()
    client.patch(f"/api/manuals/{m}/steps/{steps[2]['id']}", headers=h, json={"title": "角を折り込む"})
    lst = client.get(f"/api/manuals/{m}/edit-proposals", headers=h).json()
    assert lst[0]["id"] == p["id"] and lst[0]["stale"] is True


def test_chat_edit_requires_edit_permission_on_tenant_manual(client):
    ha, me = _signup(client)
    viewer = _add_member(client, ha, "viewer")
    m = _make_manual(client, tenant_id=uuid.UUID(me["tenant_id"]), status="published")
    _, steps = _steps(client, m, ha)
    body = {"target_id": steps[0]["id"], "instruction": "x", "mode": "manual", "after": {"title": "y"}}
    assert client.post(f"/api/manuals/{m}/edit-proposals", json=body).status_code == 401
    hb, _ = _signup(client, company="別の会社")
    assert client.post(f"/api/manuals/{m}/edit-proposals", headers=hb, json=body).status_code == 403  # 公開なので読めるが、直せない
    assert client.post(f"/api/manuals/{m}/edit-proposals", headers=viewer, json=body).status_code == 403
    assert client.post(f"/api/manuals/{m}/edit-proposals", headers=ha, json=body).status_code == 201


# --------------------------------------------------------------------------
# 作業者ごとの確認チェック（習熟度）
# --------------------------------------------------------------------------
def test_step_checks_saved_per_user_and_team_progress(client):
    ha, me = _signup(client)
    worker = _add_member(client, ha, "viewer", name="実習生A")
    m = _make_manual(client, tenant_id=uuid.UUID(me["tenant_id"]), status="published")
    _, steps = _steps(client, m, ha)
    assert client.get(f"/api/manuals/{m}/checks").status_code == 401
    r = client.put(f"/api/manuals/{m}/checks", headers=worker,
                   json={"step_id": steps[0]["id"], "checked": True})
    assert r.json() == [steps[0]["id"]]
    client.put(f"/api/manuals/{m}/checks", headers=worker, json={"step_id": steps[1]["id"], "checked": True})
    client.put(f"/api/manuals/{m}/checks", headers=worker, json={"step_id": steps[1]["id"], "checked": False})
    assert client.get(f"/api/manuals/{m}/checks", headers=worker).json() == [steps[0]["id"]]
    assert client.get(f"/api/manuals/{m}/progress", headers=worker).status_code == 403
    prog = client.get(f"/api/manuals/{m}/progress", headers=ha).json()
    a = next(x for x in prog["members"] if x["display_name"] == "実習生A")
    assert prog["total_steps"] == 3 and a["checked"] == 1 and a["pct"] == 33


# --------------------------------------------------------------------------
# ジョブのやり直し
# --------------------------------------------------------------------------
def test_retry_failed_job_creates_new_job_with_same_meta(client):
    from app.db import Job

    h, tid = _org(client)
    hb, _ = _org(client, company="別の会社")
    vid = uuid.UUID(_org_video(client, tid, key="videos/r/source.mp4"))
    meta = {"title": "やり直し", "tenant_id": str(tid)}
    with client.SessionLocal() as db:
        j = Job(video_id=vid, status="failed", error="x", meta_json=meta)
        ok = Job(video_id=vid, status="done", meta_json={"tenant_id": str(tid)})
        legacy = Job(video_id=vid, status="failed", error="x", meta_json={"title": "会社なし"})
        db.add_all([j, ok, legacy])
        db.commit()
        jid, okid, legacy_id = str(j.id), str(ok.id), str(legacy.id)
    assert client.post(f"/api/jobs/{jid}/retry").status_code == 401  # ログインなし
    assert client.post(f"/api/jobs/{jid}/retry", headers=hb).status_code == 404  # 別の会社
    assert client.post(f"/api/jobs/{legacy_id}/retry", headers=h).status_code == 404  # 会社なしの古いジョブ
    r = client.post(f"/api/jobs/{jid}/retry", headers=h)
    assert r.status_code == 200, r.text
    new_id = r.json()["job_id"]
    assert new_id != jid and new_id in client.enqueued
    with client.SessionLocal() as db:
        assert db.get(Job, uuid.UUID(new_id)).meta_json == meta
    assert client.post(f"/api/jobs/{okid}/retry", headers=h).status_code == 409
