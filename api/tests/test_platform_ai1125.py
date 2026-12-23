"""プラットフォーム化の試験。

一覧・横断検索（表記ゆれ）・フォルダ/タグ・アップロード時の入力の引き継ぎ・
ログインと会社の分離・役割・状態と版・編集後の作り直し・対話で直す・確認チェック・
ジョブのやり直し・既存の共有URLがログインなしで開けること。
"""
from __future__ import annotations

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
def test_list_returns_legacy_manuals_without_login(client):
    a = _make_manual(client, title="ギフト包装")
    b = _make_manual(client, title="検品の手順")
    r = client.get("/api/manuals")
    assert r.status_code == 200, r.text
    ids = {x["id"] for x in r.json()["items"]}
    assert {a, b} <= ids
    item = next(x for x in r.json()["items"] if x["id"] == a)
    assert item["step_count"] == 3 and item["critical_count"] == 1
    assert item["status_label"] == "公開"


@pytest.mark.parametrize("q", ["ﾃｰﾌﾟ", "てーぷ", "テープ"])
def test_search_hits_step_text_regardless_of_kana_width(client, q):
    hit = _make_manual(client, title="ギフト包装")
    miss = _make_manual(client, title="フォークリフト点検", steps=[
        ("1", "爪を確認", "フォークの爪を見る", None, 1.0, False)])
    r = client.get("/api/manuals", params={"q": q})
    ids = [x["id"] for x in r.json()["items"]]
    assert hit in ids and miss not in ids
    item = next(x for x in r.json()["items"] if x["id"] == hit)
    assert any("テープ" in h["text"] for h in item["hits"])
    assert any(h["step_no"] == "2" for h in item["hits"])


def test_search_covers_safety_warning_captions_and_and_semantics(client):
    m = _make_manual(client, title="梱包", captions=[
        {"start": 11.0, "end": 13.0, "text": "ここでシーラーを使います"},
    ])
    r = client.get("/api/manuals", params={"q": "かったー"})  # 注意書き
    assert m in [x["id"] for x in r.json()["items"]]
    r = client.get("/api/manuals", params={"q": "ｼｰﾗｰ"})  # 字幕（半角カナ）
    items = r.json()["items"]
    assert m in [x["id"] for x in items]
    cap = [h for h in items[0]["hits"] if h["kind"] == "caption"]
    assert cap and cap[0]["step_no"] == "2"  # 字幕の時刻 11 秒は手順2（10秒〜）
    # AND：両方の語を含むものだけ
    assert client.get("/api/manuals", params={"q": "テープ 角"}).json()["total"] == 1
    assert client.get("/api/manuals", params={"q": "テープ 存在しない語"}).json()["total"] == 0


def test_folders_tags_filters_and_facets(client):
    a = _make_manual(client, title="A", folder_site="越谷センター", folder_process="梱包",
                     tags=["作業者:佐藤", "設備:シーラー"])
    b = _make_manual(client, title="B", folder_site="越谷センター", folder_process="検品",
                     tags=["言語:vi"])
    c = _make_manual(client, title="C")
    r = client.get("/api/manuals", params={"site": "越谷センター"})
    assert {x["id"] for x in r.json()["items"]} == {a, b}
    r = client.get("/api/manuals", params={"site": "越谷センター", "process": "梱包"})
    assert [x["id"] for x in r.json()["items"]] == [a]
    r = client.get("/api/manuals", params={"tag": "設備:ｼｰﾗｰ"})  # 表記ゆれでも当たる
    assert [x["id"] for x in r.json()["items"]] == [a]
    r = client.get("/api/manuals", params={"site": "（未分類）"})
    assert [x["id"] for x in r.json()["items"]] == [c]
    f = client.get("/api/manuals/facets").json()
    site = next(n for n in f["folders"] if n["site"] == "越谷センター")
    assert site["count"] == 2 and {p["name"] for p in site["processes"]} == {"梱包", "検品"}
    assert f["folders"][-1]["site"] == "（未分類）"
    assert {t["name"] for t in f["tags"]} == {"作業者:佐藤", "設備:シーラー", "言語:vi"}


def test_patch_meta_updates_folder_tags_and_bumps_revision(client, rerenders):
    m = _make_manual(client)
    r = client.patch(f"/api/manuals/{m}/meta", json={
        "folder_site": " 本社 ライン1 ", "folder_process": "梱包",
        "tags": ["作業者:佐藤", "作業者:佐藤", " 設備:シーラー "], "worker_name": "佐藤",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["folder_site"] == "本社 ライン1"
    assert body["tags"] == ["作業者:佐藤", "設備:シーラー"]
    assert body["revision"] == 2
    # 検索の索引は版が上がると作り直される（作業者名でも当たる）
    assert client.get("/api/manuals", params={"q": "佐藤 ﾗｲﾝ1"}).json()["total"] == 1


# --------------------------------------------------------------------------
# アップロード時の入力 → 完成したマニュアルへ引き継ぎ
# --------------------------------------------------------------------------
def test_job_create_stores_meta_and_manual_adopts_it(client):
    from app.db import Job, Manual, Video

    with client.SessionLocal() as db:
        v = Video(filename="a.mp4", storage_key="videos/a/source.mp4", status="uploaded")
        db.add(v)
        db.commit()
        vid = str(v.id)
    r = client.post("/api/jobs", json={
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
    got = client.get(f"/api/manuals/{mid}").json()
    assert got["title"] == "シール貼り"
    assert got["folder_site"] == "第2工場" and got["folder_process"] == "仕上げ"
    assert got["tags"] == ["設備:ラベラー"] and got["worker_name"] == "田中"
    assert got["status"] == "published"  # ログインなしのアップロードは従来どおり


def test_logged_in_upload_creates_tenant_draft(client):
    from app.db import Job, Manual, Video

    h, me = _signup(client)
    with client.SessionLocal() as db:
        v = Video(filename="a.mp4", storage_key="videos/b/source.mp4", status="uploaded")
        db.add(v)
        db.commit()
        vid = str(v.id)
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
    assert mid not in [x["id"] for x in client.get("/api/manuals").json()["items"]]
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
    # B社・匿名からは一覧・検索・API のどれからも見えない
    for h in (hb, {}):
        items = client.get("/api/manuals", headers=h).json()["items"]
        assert secret not in [x["id"] for x in items]
        assert reviewed not in [x["id"] for x in items]
        assert client.get("/api/manuals", headers=h, params={"q": "秘伝"}).json()["total"] == 0
        for path in ("", "/video", "/captions", "/quiz", "/analysis", "/export?format=md",
                     "/translate?lang=ja", "/revisions", "/edit-proposals"):
            r = client.get(f"/api/manuals/{secret}{path}", headers=h)
            assert r.status_code == 404, (path, r.status_code, r.text)
        opts = client.get("/api/learning/manual-options", headers=h).json()
        assert secret not in [o["id"] for o in opts]
        assert client.patch(f"/api/manuals/{secret}/meta", headers=h,
                            json={"title": "乗っ取り"}).status_code == 404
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
    assert m not in [x["id"] for x in client.get("/api/manuals").json()["items"]]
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
    assert m not in [x["id"] for x in client.get("/api/manuals").json()["items"]]


# --------------------------------------------------------------------------
# 編集 → 版が上がる・作り直し・元に戻す・セクションをまたぐ並べ替え
# --------------------------------------------------------------------------
def _steps(client, mid, h=None):
    got = client.get(f"/api/manuals/{mid}", headers=h or {}).json()
    return got, [st for s in got["sections"] for st in s["steps"]]


def test_patch_step_bumps_revision_rerenders_and_restore(client, rerenders):
    m = _make_manual(client)
    got, steps = _steps(client, m)
    sid = steps[1]["id"]
    r = client.patch(f"/api/manuals/{m}/steps/{sid}", json={"title": "テープでしっかり留める"})
    assert r.status_code == 200, r.text
    got, _ = _steps(client, m)
    assert got["revision"] == 2 and got["version"] == "v2.0"
    assert rerenders == [m]
    # 同じ値で保存しても版は上がらない
    client.patch(f"/api/manuals/{m}/steps/{sid}", json={"title": "テープでしっかり留める"})
    assert _steps(client, m)[0]["revision"] == 2
    # 元に戻す（第1版）→ 版は 3 に上がり、中身は元どおり
    r = client.post(f"/api/manuals/{m}/revisions/1/restore")
    assert r.status_code == 200 and r.json()["revision"] == 3
    got, steps = _steps(client, m)
    assert steps[1]["title"] == "テープで留める"


def test_reorder_across_sections_moves_section_id(client, rerenders):
    from app.db import ManualSection

    m = _make_manual(client)
    with client.SessionLocal() as db:
        s2 = ManualSection(manual_id=uuid.UUID(m), order_idx=1, kind="steps", title="仕上げ")
        db.add(s2)
        db.commit()
        s2id = str(s2.id)
    _, steps = _steps(client, m)
    r = client.patch(f"/api/manuals/{m}/steps/{steps[2]['id']}", json={"section_id": s2id, "order_idx": 0})
    assert r.status_code == 200, r.text
    got, _ = _steps(client, m)
    sec2 = next(s for s in got["sections"] if s["id"] == s2id)
    assert [st["title"] for st in sec2["steps"]] == ["角を折る"]
    other = _make_manual(client)
    other_sec = client.get(f"/api/manuals/{other}").json()["sections"][0]["id"]
    r = client.patch(f"/api/manuals/{m}/steps/{steps[0]['id']}", json={"section_id": other_sec})
    assert r.status_code == 422


def test_translation_marked_stale_after_edit(client, rerenders):
    m = _make_manual(client)
    cache = client.storage_dir / "outputs" / m / "translations"
    cache.mkdir(parents=True)
    (cache / "vi.json").write_text(json.dumps({
        "lang": "vi", "title": "Gói quà", "sections": [], "glossary": [], "source_revision": 1,
    }), encoding="utf-8")
    r = client.get(f"/api/manuals/{m}/translate", params={"lang": "vi"})
    assert r.status_code == 200, r.text
    assert r.json()["stale"] is False
    _, steps = _steps(client, m)
    client.patch(f"/api/manuals/{m}/steps/{steps[0]['id']}", json={"title": "箱を台に置く"})
    r = client.get(f"/api/manuals/{m}/translate", params={"lang": "vi"})
    assert r.json()["stale"] is True and r.json()["current_revision"] == 2


# --------------------------------------------------------------------------
# 対話で直す（箇所を選んで頼む → 差分 → 反映 → 版を上げる → 元に戻す）
# --------------------------------------------------------------------------
def test_chat_edit_manual_mode_diff_apply_and_undo(client, rerenders):
    m = _make_manual(client)
    _, steps = _steps(client, m)
    sid = steps[1]["id"]
    r = client.post(f"/api/manuals/{m}/edit-proposals", json={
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
    assert _steps(client, m)[1][1]["safety_warning"] == "カッターの刃に注意"
    r = client.post(f"/api/edit-proposals/{p['id']}/apply")
    assert r.status_code == 200 and r.json()["applied_revision"] == 2
    got, steps = _steps(client, m)
    assert steps[1]["safety_warning"] == "カッターは刃を出したまま置かない"
    assert got["revision"] == 2 and rerenders == [m]
    assert client.post(f"/api/edit-proposals/{p['id']}/apply").status_code == 409
    revs = client.get(f"/api/manuals/{m}/revisions").json()
    assert "注意書きをやさしく" in revs[0]["note"]
    # 元に戻す
    client.post(f"/api/manuals/{m}/revisions/1/restore")
    assert _steps(client, m)[1][1]["safety_warning"] == "カッターの刃に注意"


def test_chat_edit_ai_mode_without_key_is_503_and_no_change(client):
    m = _make_manual(client)
    _, steps = _steps(client, m)
    r = client.post(f"/api/manuals/{m}/edit-proposals", json={
        "target_id": steps[0]["id"], "instruction": "もっと短く"})
    assert r.status_code == 503
    assert client.get(f"/api/manuals/{m}/edit-proposals").json() == []


def test_chat_edit_ai_mode_with_stubbed_model(client, monkeypatch, rerenders):
    from app.routers import chat_edit

    seen = {}

    def fake(title, step, ctx, instruction):
        seen.update(step=step, ctx=ctx, instruction=instruction)
        return {"title": step["title"], "description_md": "箱を台のまん中に置きます。",
                "explanation": "説明を短くしました"}

    monkeypatch.setattr(chat_edit, "ai_propose_step", fake)
    m = _make_manual(client)
    _, steps = _steps(client, m)
    r = client.post(f"/api/manuals/{m}/edit-proposals", json={
        "target_id": steps[0]["id"], "instruction": "やさしい日本語に"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert [d["field"] for d in p["diffs"]] == ["description_md"]  # 題名は変わっていない
    assert p["explanation"] == "説明を短くしました" and p["source"] == "ai"
    assert seen["ctx"] == {"prev": None, "next": "テープで留める"}
    assert client.post(f"/api/edit-proposals/{p['id']}/reject").json()["status"] == "rejected"
    assert _steps(client, m)[0]["revision"] == 1


def test_chat_edit_stale_flag_when_manual_changed_after_proposal(client, rerenders):
    m = _make_manual(client)
    _, steps = _steps(client, m)
    p = client.post(f"/api/manuals/{m}/edit-proposals", json={
        "target_id": steps[0]["id"], "instruction": "x", "mode": "manual",
        "after": {"title": "箱を置く（中央）"}}).json()
    client.patch(f"/api/manuals/{m}/steps/{steps[2]['id']}", json={"title": "角を折り込む"})
    lst = client.get(f"/api/manuals/{m}/edit-proposals").json()
    assert lst[0]["id"] == p["id"] and lst[0]["stale"] is True


def test_chat_edit_requires_edit_permission_on_tenant_manual(client):
    ha, me = _signup(client)
    viewer = _add_member(client, ha, "viewer")
    m = _make_manual(client, tenant_id=uuid.UUID(me["tenant_id"]), status="published")
    _, steps = _steps(client, m, ha)
    body = {"target_id": steps[0]["id"], "instruction": "x", "mode": "manual", "after": {"title": "y"}}
    assert client.post(f"/api/manuals/{m}/edit-proposals", json=body).status_code == 403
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
    from app.db import Job, Video

    with client.SessionLocal() as db:
        v = Video(filename="a.mp4", storage_key="videos/r/source.mp4", status="uploaded")
        db.add(v)
        db.flush()
        j = Job(video_id=v.id, status="failed", error="x", meta_json={"title": "やり直し"})
        ok = Job(video_id=v.id, status="done")
        db.add_all([j, ok])
        db.commit()
        jid, okid = str(j.id), str(ok.id)
    r = client.post(f"/api/jobs/{jid}/retry")
    assert r.status_code == 200, r.text
    new_id = r.json()["job_id"]
    assert new_id != jid and new_id in client.enqueued
    with client.SessionLocal() as db:
        assert db.get(Job, uuid.UUID(new_id)).meta_json == {"title": "やり直し"}
    assert client.post(f"/api/jobs/{okid}/retry").status_code == 409
