"""続き（オフライン・検索の記録・翻訳20言語＋読み上げ・画像だけの PDF・小さな直し）の api の試験。

小さな直し:
- 確認画面で「要確認」を外す・付け直す（直す権限のある同じ会社の人だけ）
- すでに配っている共有 URL（会社なし・公開のマニュアル）は今までどおり誰でも開ける
"""
from __future__ import annotations

# ログイン必須化：この試験はログインなし・会社の登録から自分で組み立てる（conftest の既定ログインを使わない）
ANON_CLIENT = True

import uuid

from tests.test_platform import _add_member, _signup
from tests.test_qa_and_documents import _doc_manual, _me_tenant, doc_queue  # noqa: F401  （fixture）

LEGACY_SHARED_ID = uuid.UUID("5a3e0b1c-0000-4000-8000-0000000051d0")


# --------------------------------------------------------------------------
# 「要確認」を外す
# --------------------------------------------------------------------------
def test_reviewer_can_clear_and_restore_review_mark(client):
    ha, _ = _signup(client)
    mid, sid = _doc_manual(client, uuid.UUID(_me_tenant(client, ha)))
    step = sid["車輪を確かめる"]
    r = client.patch(f"/api/manuals/{mid}/source/steps/{step}", headers=ha, json={"needs_review": False})
    assert r.status_code == 200, r.text
    assert r.json()["needs_review"] is False and r.json()["reviewed_by"] == "山田"
    marks = {x["step_id"]: x for x in client.get(f"/api/manuals/{mid}/source", headers=ha).json()["steps"]}
    assert marks[step]["needs_review"] is False and marks[step]["reviewed_by"] == "山田"
    assert marks[step]["pages"] == [1]  # ほかの印は消えない
    r = client.patch(f"/api/manuals/{mid}/source/steps/{step}", headers=ha, json={"needs_review": True})
    assert r.json()["needs_review"] is True and r.json()["reviewed_by"] is None


def test_review_mark_is_closed_to_other_companies_viewers_and_unknown_steps(client):
    ha, _ = _signup(client, company="A社")
    hb, _ = _signup(client, company="B社")
    mid, sid = _doc_manual(client, uuid.UUID(_me_tenant(client, ha)), status="published")
    step = sid["車輪を確かめる"]
    url = f"/api/manuals/{mid}/source/steps/{step}"
    assert client.patch(url, headers=hb, json={"needs_review": False}).status_code == 404
    viewer = _add_member(client, ha, "viewer")
    assert client.patch(url, headers=viewer, json={"needs_review": False}).status_code == 403
    assert client.patch(url, json={"needs_review": False}).status_code == 401
    r = client.patch(f"/api/manuals/{mid}/source/steps/{uuid.uuid4()}", headers=ha, json={"needs_review": False})
    assert r.status_code == 404
    marks = {x["step_id"]: x for x in client.get(f"/api/manuals/{mid}/source", headers=ha).json()["steps"]}
    assert marks[step]["needs_review"] is True  # 断られた操作では変わらない


# --------------------------------------------------------------------------
# すでに配っている共有 URL
# --------------------------------------------------------------------------
def _legacy_shared_manual(client):
    """ログインの仕組みより前に作って配った形（会社なし・公開・ジョブの入力なし）。ID も本物と同じ。"""
    from app.db import Job, Manual, ManualSection, ManualStep, Video

    with client.SessionLocal() as db:
        video = Video(filename="w.mp4", storage_key="videos/x/source.mp4", status="uploaded")
        db.add(video)
        db.flush()
        job = Job(video_id=video.id, status="done", progress_pct=100, meta_json=None)
        db.add(job)
        db.flush()
        m = Manual(id=LEGACY_SHARED_ID, job_id=job.id, title="昔の共有マニュアル")
        db.add(m)
        db.flush()
        sec = ManualSection(manual_id=m.id, order_idx=0, kind="steps", title="作業手順")
        db.add(sec)
        db.flush()
        db.add(ManualStep(section_id=sec.id, order_idx=0, step_no="1", title="箱を置く", timestamp_sec=1.0))
        db.commit()
    return str(LEGACY_SHARED_ID)


def test_already_shared_url_still_opens_for_everyone(client):
    mid = _legacy_shared_manual(client)
    r = client.get(f"/api/manuals/{mid}")
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "昔の共有マニュアル"
    # ログインした人（どの会社でも）も開ける
    ha, _ = _signup(client)
    assert client.get(f"/api/manuals/{mid}", headers=ha).status_code == 200
    # ログイン必須化：一覧はログインが要る。会社なしのものは引き取るまで一覧に出ない
    assert client.get("/api/manuals").status_code == 401
    assert mid not in {x["id"] for x in client.get("/api/manuals", headers=ha).json()["items"]}
    # 会社なしのマニュアルは、登録しただけの会社の管理者でも直せない
    assert client.get(f"/api/manuals/{mid}", headers=ha).json()["can_edit"] is False
    # QR も今までどおり出る
    assert client.get(f"/api/manuals/{mid}/qr.png?origin=https://example.com").status_code == 200


# --------------------------------------------------------------------------
# 検索の記録
# --------------------------------------------------------------------------
def _search(client, h, q):
    r = client.get("/api/manuals", params={"q": q}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["total"]


def _logs(client):
    from app.db import SearchLog

    with client.SessionLocal() as db:
        return [(x.query, x.normalized, x.result_count) for x in db.query(SearchLog).order_by(SearchLog.created_at)]


def test_search_words_are_logged_per_company_and_typing_is_merged(client):
    from tests.test_platform import _make_manual

    ha, _ = _signup(client)
    ta = uuid.UUID(_me_tenant(client, ha))
    _make_manual(client, title="テープの貼り方", tenant_id=ta)
    for q in ("て", "てー", "テープ"):  # 打つたびに検索が走る → 1件にまとめる
        _search(client, ha, q)
    _search(client, ha, "フォークリフト")
    assert _logs(client) == [("テープ", "てーぷ", 1), ("フォークリフト", "ふぉーくりふと", 0)]
    # ログインなしの検索は 401（記録もしない）
    assert client.get("/api/manuals", params={"q": "ログインなしの検索"}).status_code == 401
    _search(client, ha, "")
    assert len(_logs(client)) == 2


def _insights(client, h, **params):
    return client.get("/api/insights/search", headers=h, params=params)


def test_admin_sees_top_words_not_found_words_and_ai_not_found(client):
    from app.db import QaLog
    from tests.test_platform import _make_manual

    ha, _ = _signup(client)
    ta = uuid.UUID(_me_tenant(client, ha))
    _make_manual(client, title="テープの貼り方", tenant_id=ta)
    for q in ("テープ", "フォークリフト", "テープ", "フォークリフト", "ﾃｰﾌﾟ"):  # 違う言葉が交互 → 5件
        _search(client, ha, q)
    with client.SessionLocal() as db:
        db.add(QaLog(tenant_id=ta, question="脚立の高さの決まりは？", mode="not_found", found=False))
        db.add(QaLog(tenant_id=ta, question="脚立の高さの決まりは", mode="not_found", found=False))
        db.add(QaLog(tenant_id=ta, question="テープの幅は？", mode="ai", found=True))  # 答えたものは出さない
        db.commit()
    r = _insights(client, ha, days=365)
    assert r.status_code == 200, r.text
    body = r.json()
    # 全角・半角は同じ言葉として数え、いちばん新しい打ち方で見せる
    assert [(x["query"], x["count"]) for x in body["top_queries"]] == [("ﾃｰﾌﾟ", 3), ("フォークリフト", 2)]
    assert body["search_total"] == 5 and body["search_zero_total"] == 2
    assert [(x["query"], x["count"], x["zero_count"]) for x in body["zero_result_queries"]] == [("フォークリフト", 2, 2)]
    assert [x["count"] for x in body["qa_not_found"]] == [2]
    assert body["qa_not_found"][0]["query"].startswith("脚立の高さの決まりは")
    assert body["qa_not_found_total"] == 2


def test_insights_are_closed_to_other_companies_and_non_admins(client):
    from app.db import QaLog

    ha, _ = _signup(client, company="A社")
    hb, _ = _signup(client, company="B社")
    ta = uuid.UUID(_me_tenant(client, ha))
    _search(client, ha, "A社だけの言葉")
    with client.SessionLocal() as db:
        db.add(QaLog(tenant_id=ta, question="A社の見当たらない質問", mode="not_found", found=False))
        db.commit()
    b = _insights(client, hb).json()  # B社の管理者には A社の記録は数にも出ない
    assert b["search_total"] == 0 and b["qa_not_found_total"] == 0
    assert b["top_queries"] == [] and b["zero_result_queries"] == [] and b["qa_not_found"] == []
    for role in ("editor", "reviewer", "viewer"):
        r = _insights(client, _add_member(client, ha, role))
        assert r.status_code == 403 and "管理者" in r.json()["detail"]
    assert _insights(client, None).status_code == 401
    a = _insights(client, ha).json()
    assert a["search_total"] == 1 and a["qa_not_found_total"] == 1


# --------------------------------------------------------------------------
# 翻訳：日本語＋20言語（選んだときだけ・その言語だけ訳す）
# --------------------------------------------------------------------------
NEW_LANGS = ["zh-tw", "tl", "ne", "my", "km", "si", "mn", "bn", "hi", "uz", "fr", "ru"]


def test_twenty_languages_are_accepted_and_named_for_the_ai():
    from app.languages import LANGUAGES, TRANSLATE_ALLOWLIST, language_name

    assert len(LANGUAGES) == 21 and "ja" in LANGUAGES
    for old in ("en", "zh", "vi", "pt", "id", "th", "ko", "es"):  # 今までの9言語はそのまま
        assert old in TRANSLATE_ALLOWLIST
    assert set(NEW_LANGS) <= TRANSLATE_ALLOWLIST
    assert language_name("tl") == "Filipino (Tagalog)" and language_name("my") == "Burmese (Myanmar)"


def test_web_and_api_have_the_same_languages():
    import re
    from pathlib import Path

    from app.languages import LANGUAGES

    ts = (Path(__file__).resolve().parents[2] / "web" / "lib" / "languages.ts").read_text(encoding="utf-8")
    codes = re.findall(r'\{ code: "([a-z-]+)"', ts)
    assert codes == list(LANGUAGES)


def test_new_language_is_translated_only_that_language_on_request(client, monkeypatch):
    from app.routers import manuals as manuals_router
    from tests.test_platform import _make_manual

    asked: list[str] = []

    def fake_translate(manual, lang, analysis=None):
        asked.append(lang)
        return {"lang": lang, "title": f"[{lang}] {manual.title}", "sections": [], "glossary": []}

    monkeypatch.setattr(manuals_router, "_translate_manual", fake_translate)
    ha, _ = _signup(client)
    tid = uuid.UUID(_me_tenant(client, ha))
    mid = _make_manual(client, title="箱の組み立て", tenant_id=tid)
    # ログイン必須化：まだ訳していない言語は、ログインなしでは AI を呼ばずに分かる言葉で断る
    r = client.get(f"/api/manuals/{mid}/translate", params={"lang": "ne"})
    assert r.status_code == 401 and "ログイン" in r.json()["detail"] and asked == []
    r = client.get(f"/api/manuals/{mid}/translate", params={"lang": "ne"}, headers=ha)
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "[ne] 箱の組み立て"
    assert asked == ["ne"]  # 選んだ1言語だけ。ほかの言語は作らない
    # 訳し終わった言語は、ログインなしでも見られる（AI を呼ばない）
    assert client.get(f"/api/manuals/{mid}/translate", params={"lang": "ne"}).status_code == 200
    assert asked == ["ne"]
    assert client.get(f"/api/manuals/{mid}/translate", params={"lang": "ar"}, headers=ha).status_code == 400


def test_translation_prompt_names_the_language(monkeypatch):
    import sys
    import types

    from app.routers import manuals as manuals_router

    seen = {}

    class _Msgs:
        def create(self, **kw):
            seen.update(kw)
            raise RuntimeError("stop here")

    fake = types.SimpleNamespace(Anthropic=lambda api_key=None: types.SimpleNamespace(messages=_Msgs()))
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    monkeypatch.setattr(manuals_router, "_HAVE_ANTHROPIC", True)
    monkeypatch.setattr(manuals_router.settings, "ANTHROPIC_API_KEY", "test-not-a-real-key")
    monkeypatch.setattr(manuals_router, "_manual_payload", lambda m: {"title": "x", "sections": [], "glossary": []})
    import pytest

    with pytest.raises(RuntimeError):
        manuals_router._translate_manual(object(), "km")
    assert "Khmer (Cambodian)" in seen["system"]
    assert "Khmer (Cambodian)" in seen["messages"][0]["content"]


# --------------------------------------------------------------------------
# 画像だけの PDF：読み取り（OCR）の選択をジョブに渡す
# --------------------------------------------------------------------------
def test_import_passes_ocr_choice_to_the_worker(client, doc_queue):
    from app.db import Job
    from tests.test_qa_and_documents import _post_doc

    ha, _ = _signup(client)
    pdf = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
    r1 = _post_doc(client, ha, "scan.pdf", pdf)  # 既定：読み取る（meta に書かない＝worker の既定 True）
    r2 = _post_doc(client, ha, "scan2.pdf", pdf, ocr="false")
    assert r1.status_code == 201 and r2.status_code == 201, (r1.text, r2.text)
    with client.SessionLocal() as db:
        m1 = db.get(Job, uuid.UUID(r1.json()["job_id"])).meta_json
        m2 = db.get(Job, uuid.UUID(r2.json()["job_id"])).meta_json
    assert "ocr" not in m1 and m2["ocr"] is False


# --------------------------------------------------------------------------
# オフライン：端末に保存するための動画・画像
# --------------------------------------------------------------------------
def _with_files(client, mid):
    from app.db import Frame, ManualSection, ManualStep

    (client.storage_dir / "videos" / "x").mkdir(parents=True, exist_ok=True)
    (client.storage_dir / "videos" / "x" / "source.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"v" * 5000)
    (client.storage_dir / "frames").mkdir(parents=True, exist_ok=True)
    with client.SessionLocal() as db:
        st = (db.query(ManualStep).join(ManualSection)
              .filter(ManualSection.manual_id == uuid.UUID(mid)).order_by(ManualStep.order_idx).first())
        key = f"frames/{uuid.uuid4().hex}.png"
        (client.storage_dir / key).write_bytes(b"\x89PNG\r\n\x1a\n" + b"p" * 100)
        f = Frame(step_id=st.id, timestamp_sec=1.0, storage_key_raw=key)
        db.add(f)
        db.commit()
        return str(f.id)


def test_offline_files_are_served_to_readers_only(client):
    from tests.test_platform import _make_manual

    ha, _ = _signup(client, company="A社")
    hb, _ = _signup(client, company="B社")
    ta = uuid.UUID(_me_tenant(client, ha))
    mid = _make_manual(client, title="A社の作業", tenant_id=ta, status="draft")
    fid = _with_files(client, mid)
    r = client.get(f"/api/manuals/{mid}/offline/video", headers=ha)
    assert r.status_code == 200 and r.content.startswith(b"\x00\x00\x00\x18ftyp")
    assert r.headers["content-type"].startswith("video/") and r.headers["cache-control"] == "private, no-store"
    r = client.get(f"/api/manuals/{mid}/offline/frame-{fid}", headers=ha)
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")
    # ほかの会社・ログインなしには出さない（下書き）
    assert client.get(f"/api/manuals/{mid}/offline/video", headers=hb).status_code == 404
    assert client.get(f"/api/manuals/{mid}/offline/video").status_code == 404
    # 別のマニュアルの画像 id・知らない名前は出さない
    other = _make_manual(client, title="公開の別マニュアル")
    assert client.get(f"/api/manuals/{other}/offline/frame-{fid}").status_code == 404
    assert client.get(f"/api/manuals/{mid}/offline/..%2F..%2Fsecret", headers=ha).status_code == 404
    assert client.get(f"/api/manuals/{mid}/offline/frame-xyz", headers=ha).status_code == 404


def test_offline_video_of_shared_manual_and_document_manual(client):
    from tests.test_platform import _make_manual

    mid = _make_manual(client, title="公開のマニュアル")  # 会社なし・公開（共有 URL）
    _with_files(client, mid)
    assert client.get(f"/api/manuals/{mid}/offline/video").status_code == 200
    ha, _ = _signup(client)
    dmid, _ = _doc_manual(client, uuid.UUID(_me_tenant(client, ha)))
    r = client.get(f"/api/manuals/{dmid}/offline/video", headers=ha)
    assert r.status_code == 404 and "文書から作成" in r.json()["detail"]
