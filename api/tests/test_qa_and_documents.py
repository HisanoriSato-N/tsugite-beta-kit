"""「AIに質問（出典つき）」と「文書からマニュアル」の api の試験。

AI に質問:
- 会社 A の質問に、会社 B のマニュアルが候補にも出典にも出ない（公開中でも）
- 下書きのマニュアルは答えに使わない
- 候補が無ければ AI を呼ばずに「マニュアルに見当たりません」
- AI が候補に無い出典を挙げた・出典なしで答えた → 作り話として捨て「見当たりません」
- 出典にはマニュアル名・手順番号・秒・飛び先の URL
- AI の設定が無いときは、近い手順だけを出す
- 会社ごとの1日の上限・記録の表・記録を見られる人
文書からマニュアル:
- 形式・大きさ・壊れ・パスワードを分かる言葉で断る。受け付けたら worker に積む
- 文書から作ったマニュアルの印・動画を返さない・確認画面（元のページ）・他社は見られない
- 手順に、あとで撮った動画の URL と秒を結び付けられる
"""
from __future__ import annotations

# ログイン必須化：この試験はログインなし・会社の登録から自分で組み立てる（conftest の既定ログインを使わない）
ANON_CLIENT = True

import io
import uuid
import zipfile

import pytest

from app import qa
from tests.test_platform import _add_member, _make_manual, _signup


@pytest.fixture()
def fake_ai():
    calls: list[tuple[str, list]] = []
    state = {"result": None}

    def fn(question, candidates):
        calls.append((question, candidates))
        r = state["result"]
        if callable(r):
            r = r(question, candidates)
        return r

    qa.set_answer_fn(fn)
    yield calls, state
    qa.set_answer_fn(None)


def _me_tenant(client, h):
    return client.get("/api/auth/me", headers=h).json()["tenant_id"]


SEALER_STEPS = [
    ("1", "シーラーを温める", "シーラーの温度を180度にして5分待つ", None, 3.0, False),
    ("2", "袋を挟む", "袋の口をまっすぐ挟んで2秒押さえる", "熱い板に触らない", 12.0, True),
]


# --------------------------------------------------------------------------
# 質問の言葉の分け方
# --------------------------------------------------------------------------
def test_query_terms_drop_particles_and_normalize_kana():
    assert qa.query_terms("シーラーの温度は？") == ["しーらー", "温度"]
    assert qa.query_terms("ﾃｰﾌﾟはどこに貼りますか") == ["てーぷ", "貼"]
    assert qa.query_terms("？？") == []


# --------------------------------------------------------------------------
# 会社の分離
# --------------------------------------------------------------------------
def test_company_a_never_gets_company_b_manuals(client, fake_ai):
    calls, state = fake_ai
    ha, _ = _signup(client, company="A社")
    hb, _ = _signup(client, company="B社")
    ta, tb = uuid.UUID(_me_tenant(client, ha)), uuid.UUID(_me_tenant(client, hb))
    a_id = _make_manual(client, title="A社 シーラーの使い方", tenant_id=ta, steps=SEALER_STEPS)
    b_id = _make_manual(client, title="B社 シーラーの温度", tenant_id=tb, steps=[
        ("1", "シーラーの温度を決める", "シーラーの温度は200度", None, 1.0, False)])
    state["result"] = lambda q, cands: qa.AiResult(found=True, answer="180度です。", citations=[c.cid for c in cands])

    r = client.post("/api/qa/ask", headers=ha, json={"question": "シーラーの温度は？"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["found"] is True and body["mode"] == "ai"
    cited = {c["manual_id"] for c in body["citations"] + body["related"]}
    assert cited == {a_id}
    # AI に渡した候補にも B 社のものは入っていない
    assert all(c.manual_id == a_id for c in calls[-1][1])
    assert b_id not in r.text

    # B 社から聞いても A 社のものは出ない
    r = client.post("/api/qa/ask", headers=hb, json={"question": "シーラーの温度は？"})
    assert {c["manual_id"] for c in r.json()["citations"]} == {b_id}
    assert all(c.manual_id == b_id for c in calls[-1][1])


def test_draft_and_legacy_manuals_are_not_used(client, fake_ai):
    calls, state = fake_ai
    ha, _ = _signup(client, company="A社")
    ta = uuid.UUID(_me_tenant(client, ha))
    _make_manual(client, title="下書きのシーラー", tenant_id=ta, status="draft", steps=SEALER_STEPS)
    _make_manual(client, title="会社なしのシーラー", tenant_id=None, steps=SEALER_STEPS)
    state["result"] = qa.AiResult(found=True, answer="x", citations=["C1"])
    r = client.post("/api/qa/ask", headers=ha, json={"question": "シーラーの温度"})
    assert r.json()["mode"] == "not_found"
    assert calls == []  # 候補が無いので AI は呼ばない


# --------------------------------------------------------------------------
# 作り話をしない
# --------------------------------------------------------------------------
def test_no_candidates_answers_not_found_without_calling_ai(client, fake_ai):
    calls, state = fake_ai
    ha, _ = _signup(client)
    _make_manual(client, tenant_id=uuid.UUID(_me_tenant(client, ha)), steps=SEALER_STEPS)
    state["result"] = qa.AiResult(found=True, answer="作り話", citations=["C1"])
    r = client.post("/api/qa/ask", headers=ha, json={"question": "フォークリフトの免許の更新"})
    body = r.json()
    assert body["found"] is False and body["mode"] == "not_found"
    assert body["answer"] == "マニュアルに見当たりません。"
    assert body["citations"] == []
    assert calls == []


def test_ai_citing_unknown_source_is_discarded(client, fake_ai):
    _, state = fake_ai
    ha, _ = _signup(client)
    _make_manual(client, tenant_id=uuid.UUID(_me_tenant(client, ha)), steps=SEALER_STEPS)
    state["result"] = qa.AiResult(found=True, answer="250度です（作り話）", citations=["C99"])
    body = client.post("/api/qa/ask", headers=ha, json={"question": "シーラーの温度"}).json()
    assert body["found"] is False and body["answer"] == "マニュアルに見当たりません。"
    assert "250" not in str(body)
    assert body["related"]  # 近い手順は出す（答えとしては出さない）


def test_ai_answer_without_citations_is_discarded(client, fake_ai):
    _, state = fake_ai
    ha, _ = _signup(client)
    _make_manual(client, tenant_id=uuid.UUID(_me_tenant(client, ha)), steps=SEALER_STEPS)
    state["result"] = qa.AiResult(found=True, answer="180度です", citations=[])
    body = client.post("/api/qa/ask", headers=ha, json={"question": "シーラーの温度"}).json()
    assert body["found"] is False and body["answer"] == "マニュアルに見当たりません。"


def test_ai_not_found_is_respected(client, fake_ai):
    _, state = fake_ai
    ha, _ = _signup(client)
    _make_manual(client, tenant_id=uuid.UUID(_me_tenant(client, ha)), steps=SEALER_STEPS)
    state["result"] = qa.AiResult(found=False, answer="", citations=[])
    body = client.post("/api/qa/ask", headers=ha, json={"question": "シーラーの電気代"}).json()
    assert body["found"] is False and body["mode"] == "not_found"


def test_citation_has_manual_step_second_and_link(client, fake_ai):
    calls, state = fake_ai
    ha, _ = _signup(client)
    mid = _make_manual(client, title="シーラーの使い方", tenant_id=uuid.UUID(_me_tenant(client, ha)),
                       steps=SEALER_STEPS)
    state["result"] = lambda q, cands: qa.AiResult(
        found=True, answer="180度にして5分待ちます。",
        citations=[next(c.cid for c in cands if c.step_title == "シーラーを温める")])
    body = client.post("/api/qa/ask", headers=ha, json={"question": "シーラーの温度は？"}).json()
    assert body["answer"] == "180度にして5分待ちます。"
    (c,) = body["citations"]
    assert c["manual_id"] == mid and c["manual_title"] == "シーラーの使い方"
    assert c["step_no"] == "1" and c["step_title"] == "シーラーを温める" and c["t"] == 3.0
    assert c["url"] == f"/manuals/{mid}?t=3#step-{c['step_id']}"
    # AI に渡した中身は手順の文（題名・説明・注意）
    first = calls[-1][1][0]
    assert "180度" in first.text


def test_caption_second_is_used_when_caption_matches(client, fake_ai):
    _, state = fake_ai
    ha, _ = _signup(client)
    mid = _make_manual(client, title="包装", tenant_id=uuid.UUID(_me_tenant(client, ha)), steps=SEALER_STEPS,
                       captions=[{"start": 14.5, "end": 16, "text": "ここで袋のしわを伸ばします"}])
    state["result"] = lambda q, cands: qa.AiResult(found=True, answer="しわを伸ばします。", citations=[cands[0].cid])
    body = client.post("/api/qa/ask", headers=ha, json={"question": "袋のしわ"}).json()
    c = body["citations"][0]
    assert c["step_title"] == "袋を挟む" and c["t"] == 14.5
    assert c["url"].startswith(f"/manuals/{mid}?t=14#step-")


def test_without_ai_key_returns_related_steps_only(client):
    ha, _ = _signup(client)
    _make_manual(client, tenant_id=uuid.UUID(_me_tenant(client, ha)), steps=SEALER_STEPS)
    body = client.post("/api/qa/ask", headers=ha, json={"question": "シーラーの温度"}).json()
    assert body["mode"] == "search_only" and body["answer"] is None and body["found"] is False
    assert body["related"] and "AI の答えは今は使えません" in body["message"]


def test_ai_error_falls_back_to_related(client, fake_ai):
    _, state = fake_ai
    ha, _ = _signup(client)
    _make_manual(client, tenant_id=uuid.UUID(_me_tenant(client, ha)), steps=SEALER_STEPS)

    def boom(q, c):
        raise RuntimeError("API down")

    state["result"] = boom
    body = client.post("/api/qa/ask", headers=ha, json={"question": "シーラーの温度"}).json()
    assert body["mode"] == "search_only" and body["related"]


# --------------------------------------------------------------------------
# 上限・記録・ログイン
# --------------------------------------------------------------------------
def test_login_required(client):
    assert client.post("/api/qa/ask", json={"question": "x"}).status_code == 401
    assert client.get("/api/qa/usage").status_code == 401


def test_daily_limit_per_company(client, fake_ai):
    from app.db import Tenant

    _, state = fake_ai
    ha, _ = _signup(client, company="A社")
    hb, _ = _signup(client, company="B社")
    ta = uuid.UUID(_me_tenant(client, ha))
    with client.SessionLocal() as db:
        db.get(Tenant, ta).qa_daily_limit = 2
        db.commit()
    state["result"] = qa.AiResult(found=False, answer="", citations=[])
    assert client.get("/api/qa/usage", headers=ha).json() == {"used": 0, "limit": 2, "remaining": 2}
    r1 = client.post("/api/qa/ask", headers=ha, json={"question": "一つ目"})
    r2 = client.post("/api/qa/ask", headers=ha, json={"question": "二つ目"})
    assert r1.json()["remaining"] == 1 and r2.json()["remaining"] == 0
    r3 = client.post("/api/qa/ask", headers=ha, json={"question": "三つ目"})
    assert r3.status_code == 429 and "上限（2回）" in r3.json()["detail"]
    # B 社は既定の上限で、A 社の分に数えられない
    rb = client.get("/api/qa/usage", headers=hb).json()
    assert rb["used"] == 0 and rb["limit"] == qa.DEFAULT_DAILY_LIMIT


def test_default_limit_from_env(client, monkeypatch):
    monkeypatch.setenv("QA_DAILY_LIMIT", "7")
    ha, _ = _signup(client)
    assert client.get("/api/qa/usage", headers=ha).json()["limit"] == 7


def test_questions_are_logged_and_reviewers_can_read_them(client, fake_ai):
    from app.db import QaLog

    _, state = fake_ai
    ha, _ = _signup(client)
    _make_manual(client, tenant_id=uuid.UUID(_me_tenant(client, ha)), steps=SEALER_STEPS)
    state["result"] = lambda q, cands: qa.AiResult(found=True, answer="180度", citations=[cands[0].cid],
                                                   input_tokens=900, output_tokens=40)
    client.post("/api/qa/ask", headers=ha, json={"question": "シーラーの温度"})
    client.post("/api/qa/ask", headers=ha, json={"question": "フォークリフトの免許"})
    with client.SessionLocal() as db:
        rows = db.query(QaLog).order_by(QaLog.created_at).all()
        assert [(r.question, r.found, r.mode) for r in rows] == [
            ("シーラーの温度", True, "ai"), ("フォークリフトの免許", False, "not_found")]
        assert rows[0].citations and rows[0].input_tokens == 900 and rows[0].candidate_count >= 1
        assert rows[1].candidate_count == 0 and rows[1].model is None
    logs = client.get("/api/qa/logs", headers=ha, params={"found": "false"}).json()
    assert [x["question"] for x in logs] == ["フォークリフトの免許"]
    viewer = _add_member(client, ha, "viewer")
    assert client.get("/api/qa/logs", headers=viewer).status_code == 403
    # 他社の記録は見えない
    hb, _ = _signup(client, company="B社")
    assert client.get("/api/qa/logs", headers=hb).json() == []


def test_question_length_is_limited(client):
    ha, _ = _signup(client)
    assert client.post("/api/qa/ask", headers=ha, json={"question": "あ" * 301}).status_code == 422
    assert client.post("/api/qa/ask", headers=ha, json={"question": ""}).status_code == 422


# --------------------------------------------------------------------------
# 文書の受け付け
# --------------------------------------------------------------------------
@pytest.fixture()
def doc_queue(monkeypatch):
    from app.routers import documents

    calls: list[str] = []
    monkeypatch.setattr(documents, "enqueue_document_import", lambda jid: calls.append(jid) or jid)
    return calls


def _zip_bytes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<x/>")
    return buf.getvalue()


def _post_doc(client, h, name, data, **form):
    return client.post("/api/documents/import", headers=h, files={"file": (name, data)}, data=form)


def test_import_accepts_document_and_enqueues_worker(client, doc_queue):
    from app.db import Job, Video

    ha, _ = _signup(client)
    pdf = b"%PDF-1.4\n" + b"0" * 100
    r = _post_doc(client, ha, "点検手順.pdf", pdf, title="台車の点検", folder_site="倉庫", tags="点検,台車")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["format"] == "PDF" and body["filename"] == "点検手順.pdf"
    assert doc_queue == [body["job_id"]]
    with client.SessionLocal() as db:
        job = db.get(Job, uuid.UUID(body["job_id"]))
        video = db.get(Video, job.video_id)
        assert job.status == "queued"
        assert job.meta_json["kind"] == "document" and job.meta_json["format"] == "pdf"
        assert job.meta_json["title"] == "台車の点検" and job.meta_json["tags"] == ["点検", "台車"]
        assert job.meta_json["tenant_id"] == _me_tenant(client, ha)
        assert video.storage_key.startswith("documents/") and video.storage_key.endswith("/source.pdf")
    assert (client.storage_dir / video.storage_key).read_bytes() == pdf
    # 進み具合は今のジョブの画面で見られる
    j = client.get(f"/api/jobs/{body['job_id']}", headers=ha).json()
    assert j["status"] == "queued" and j["stage_detail"] == "文書を受け付けました"


@pytest.mark.parametrize("name,data,code,words", [
    ("手順.doc", b"x" * 10, 415, "古い形式"),
    ("手順.xls", b"x" * 10, 415, ".xlsx"),
    ("手順.txt", b"x" * 10, 415, "PDF・Word"),
    ("手順.pdf", b"", 422, "空"),
    ("手順.pdf", b"not a pdf at all", 422, "壊れて"),
    ("手順.docx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 50, 422, "パスワード"),
    ("手順.xlsx", b"garbage-garbage", 422, "Excel"),
])
def test_import_refuses_with_plain_words(client, doc_queue, name, data, code, words):
    ha, _ = _signup(client)
    r = _post_doc(client, ha, name, data)
    assert r.status_code == code, r.text
    assert words in r.json()["detail"]
    assert doc_queue == []


def test_import_refuses_too_large(client, doc_queue, monkeypatch):
    monkeypatch.setenv("MAX_DOC_BYTES", str(1024))
    ha, _ = _signup(client)
    r = _post_doc(client, ha, "big.pptx", _zip_bytes() + b"0" * 2000)
    assert r.status_code == 413 and "大きすぎます" in r.json()["detail"]


def test_import_needs_maker_role(client, doc_queue):
    ha, _ = _signup(client)
    viewer = _add_member(client, ha, "viewer")
    assert _post_doc(client, viewer, "a.pptx", _zip_bytes()).status_code == 403
    assert client.post("/api/documents/import", files={"file": ("a.pptx", _zip_bytes())}).status_code == 401
    editor = _add_member(client, ha, "editor")
    assert _post_doc(client, editor, "a.pptx", _zip_bytes()).status_code == 201


def test_failed_document_job_retries_as_document(client, doc_queue):
    from app.db import Job

    ha, _ = _signup(client)
    jid = _post_doc(client, ha, "a.docx", _zip_bytes()).json()["job_id"]
    with client.SessionLocal() as db:
        db.get(Job, uuid.UUID(jid)).status = "failed"
        db.commit()
    r = client.post(f"/api/jobs/{jid}/retry", headers=ha)
    assert r.status_code == 200, r.text
    assert doc_queue == [jid, r.json()["job_id"]]
    assert client.enqueued == []  # 動画の流れには積まない


# --------------------------------------------------------------------------
# 文書から作ったマニュアル
# --------------------------------------------------------------------------
def _doc_manual(client, tenant_id, status="draft"):
    from app.db import Manual, ManualStep

    mid = _make_manual(client, title="台車の点検", tenant_id=tenant_id, status=status, steps=[
        ("1", "車輪を確かめる", "4つの車輪が回るか", "指を挟まない", None, False),
        ("2", "ブレーキを確かめる", "踏んで動かないこと", None, None, True),
    ])
    (client.storage_dir / "documents" / "v" / "pages").mkdir(parents=True, exist_ok=True)
    (client.storage_dir / "documents" / "v" / "pages" / "1.png").write_bytes(b"\x89PNG")
    with client.SessionLocal() as db:
        m = db.get(Manual, uuid.UUID(mid))
        steps = db.query(ManualStep).all()
        sid = {s.title: str(s.id) for s in steps}
        m.source_kind = "document"
        m.source_meta = {
            "filename": "点検.pdf", "format": "pdf", "structured_by": "rule",
            "pages": [{"no": 1, "label": "1 ページ", "image_key": "documents/v/pages/1.png", "text": "車輪"},
                      {"no": 2, "label": "2 ページ", "image_key": None, "text": "ブレーキ"}],
            "steps": {sid["車輪を確かめる"]: {"pages": [1], "needs_review": True, "note": "確かめて"},
                      sid["ブレーキを確かめる"]: {"pages": [2], "needs_review": False, "note": None}},
            "warnings": ["AI を使わずに切り出しました。"],
        }
        db.commit()
    return mid, sid


def test_document_manual_is_marked_and_has_no_video(client):
    ha, _ = _signup(client)
    ta = uuid.UUID(_me_tenant(client, ha))
    mid, _ = _doc_manual(client, ta)
    m = client.get(f"/api/manuals/{mid}", headers=ha).json()
    assert m["source_kind"] == "document"
    r = client.get(f"/api/manuals/{mid}/video", headers=ha)
    assert r.status_code == 404 and "文書から作成" in r.json()["detail"]
    items = client.get("/api/manuals", headers=ha).json()["items"]
    assert next(x for x in items if x["id"] == mid)["source_kind"] == "document"
    # 動画のマニュアルは今までどおり
    vid = _make_manual(client)
    assert client.get(f"/api/manuals/{vid}").json()["source_kind"] == "video"


def test_source_view_lists_pages_and_review_marks(client):
    ha, _ = _signup(client)
    mid, sid = _doc_manual(client, uuid.UUID(_me_tenant(client, ha)))
    r = client.get(f"/api/manuals/{mid}/source", headers=ha)
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["source_kind"] == "document" and s["format"] == "pdf" and s["structured_by"] == "rule"
    assert [p["no"] for p in s["pages"]] == [1, 2]
    assert s["pages"][0]["image_url"] and s["pages"][1]["image_url"] is None
    marks = {x["step_id"]: x for x in s["steps"]}
    assert marks[sid["車輪を確かめる"]]["needs_review"] is True and marks[sid["車輪を確かめる"]]["pages"] == [1]
    assert s["warnings"] == ["AI を使わずに切り出しました。"]


def test_source_view_is_closed_to_other_companies_and_viewers(client):
    ha, _ = _signup(client, company="A社")
    hb, _ = _signup(client, company="B社")
    mid, _ = _doc_manual(client, uuid.UUID(_me_tenant(client, ha)), status="published")
    assert client.get(f"/api/manuals/{mid}/source", headers=hb).status_code == 404
    viewer = _add_member(client, ha, "viewer")
    assert client.get(f"/api/manuals/{mid}/source", headers=viewer).status_code == 403
    assert client.get(f"/api/manuals/{mid}/source").status_code == 401


def test_document_manual_flows_into_qa_once_published(client, fake_ai):
    _, state = fake_ai
    ha, _ = _signup(client)
    mid, _ = _doc_manual(client, uuid.UUID(_me_tenant(client, ha)), status="published")
    state["result"] = lambda q, cands: qa.AiResult(found=True, answer="踏んで確かめます。", citations=[cands[0].cid])
    body = client.post("/api/qa/ask", headers=ha, json={"question": "ブレーキの確かめ方"}).json()
    c = body["citations"][0]
    assert c["manual_id"] == mid and c["t"] is None and c["url"] == f"/manuals/{mid}#step-{c['step_id']}"


def test_link_video_to_document_step(client, rerenders):
    ha, _ = _signup(client)
    mid, sid = _doc_manual(client, uuid.UUID(_me_tenant(client, ha)))
    step = sid["車輪を確かめる"]
    r = client.patch(f"/api/manuals/{mid}/steps/{step}", headers=ha,
                     json={"youtube_url": "https://youtu.be/abc123", "timestamp_sec": 42})
    assert r.status_code == 200, r.text
    assert r.json()["youtube_url"] == "https://youtu.be/abc123" and r.json()["timestamp_sec"] == 42
    revs = client.get(f"/api/manuals/{mid}/revisions", headers=ha).json()
    assert revs and "車輪を確かめる" in revs[0]["note"]
    bad = client.patch(f"/api/manuals/{mid}/steps/{step}", headers=ha, json={"youtube_url": "javascript:alert(1)"})
    assert bad.status_code == 422
    # 外す
    r = client.patch(f"/api/manuals/{mid}/steps/{step}", headers=ha, json={"youtube_url": "", "timestamp_sec": None})
    assert r.json()["youtube_url"] is None


@pytest.fixture()
def rerenders(monkeypatch):
    from app import platform_core as pc

    calls: list[str] = []
    monkeypatch.setattr(pc, "enqueue_rerender", lambda mid: calls.append(str(mid)) or True)
    return calls
