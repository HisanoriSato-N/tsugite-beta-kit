"""W3 受講管理 API（/api/learning）のテスト。設計書 §6 のテスト観点。

外部送信はしない（催促は文面の記録だけ、status は「未接続(skip)」）。「今日」は
``learning._today`` を monkeypatch で固定する。
"""
from __future__ import annotations

import uuid
from datetime import date

import pytest
from sqlalchemy import text

from tests.helpers import _make_manual_with_timed_steps, _make_manual_with_video, _put_quiz

TODAY = date(2026, 10, 25)


@pytest.fixture()
def lc(client, monkeypatch):
    """今日を 2026-10-25 に固定した client。"""
    import app.routers.learning as learning_router

    monkeypatch.setattr(learning_router, "_today", lambda: TODAY)
    return client


def _learner(c, name, team=None, code=None, email=None):
    r = c.post("/api/learning/learners", json={"name": name, "team": team, "code": code, "email": email})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _assign(c, manual_id, **kw):
    r = c.post("/api/learning/assignments", json={"manual_id": str(manual_id), **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _count(c, table: str) -> int:
    with c.engine.connect() as conn:
        return conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()


# --------------------------------------------------------------------------
# 名簿
# --------------------------------------------------------------------------
def test_learner_crud_and_duplicate_code(lc):
    lid = _learner(lc, "山田 太郎", team="A班", code="E001", email="y@example.test")
    r = lc.post("/api/learning/learners", json={"name": "別人", "code": "E001"})
    assert r.status_code == 409 and "社員番号" in r.json()["detail"]
    assert lc.post("/api/learning/learners", json={"name": "  "}).status_code == 422
    assert lc.post("/api/learning/learners", json={"name": "x", "email": "bad"}).status_code == 422

    other = _learner(lc, "佐藤", code="E002")
    assert lc.patch(f"/api/learning/learners/{other}", json={"code": "E001"}).status_code == 409
    r = lc.patch(f"/api/learning/learners/{other}", json={"team": "B班", "active": False})
    assert r.status_code == 200 and r.json()["team"] == "B班" and r.json()["active"] is False
    r = lc.patch(f"/api/learning/learners/{lid}", json={"email": ""})
    assert r.json()["email"] is None and r.json()["code"] == "E001"
    assert lc.patch(f"/api/learning/learners/{uuid.uuid4()}", json={"name": "x"}).status_code == 404

    assert [x["name"] for x in lc.get("/api/learning/learners?active=true").json()] == ["山田 太郎"]
    assert [x["name"] for x in lc.get("/api/learning/learners?team=B班").json()] == ["佐藤"]
    teams = lc.get("/api/learning/teams").json()
    assert teams == [{"team": "A班", "label": "A班", "learners": 1}]   # 休止中の佐藤は数えない

    assert lc.delete(f"/api/learning/learners/{other}").status_code == 204
    assert lc.delete(f"/api/learning/learners/{other}").status_code == 204   # 冪等
    assert len(lc.get("/api/learning/learners").json()) == 1


def test_learner_csv_import_cp932_duplicates_and_blank_rows(lc):
    _learner(lc, "旧姓 花子", team="A班", code="E010")
    _learner(lc, "番号なし", team="C班")
    csv = (
        "氏名,班,社員番号,メール\n"
        "新姓 花子,A班,E010,h@example.test\n"     # 既存の社員番号 → 上書き
        "鈴木 一郎,B班,E011,\n"
        "\n"                                        # 空行
        ",B班,E012,\n"                              # 氏名なし
        "田中 次郎,B班,E011,\n"                     # ファイル内で重複
        "番号なし,C班,,\n"                          # 社員番号なしで同じ氏名・班
        "高橋 三郎,,,\n"
    ).encode("cp932")
    r = lc.post("/api/learning/learners/import", files={"file": ("roster.csv", csv, "text/csv")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["encoding"] == "cp932"
    assert (body["created"], body["updated"]) == (2, 1)
    reasons = [s["reason"] for s in body["skipped"]]
    assert len(reasons) == 3 and any("氏名" in s for s in reasons) and any("重複" in s for s in reasons)
    names = {x["name"]: x for x in lc.get("/api/learning/learners").json()}
    assert "新姓 花子" in names and names["新姓 花子"]["email"] == "h@example.test"
    assert names["高橋 三郎"]["team"] is None
    # もう一度取り込んでも増えない（冪等）
    r2 = lc.post("/api/learning/learners/import", files={"file": ("roster.csv", csv, "text/csv")})
    assert (r2.json()["created"], r2.json()["updated"]) == (0, 2)   # 番号なしの人は同名・同班で飛ばす
    assert len(lc.get("/api/learning/learners").json()) == len(names)


def test_learner_csv_import_without_name_column(lc):
    r = lc.post("/api/learning/learners/import",
                files={"file": ("x.csv", "商品,数量\nA,1\n".encode("utf-8"), "text/csv")})
    assert r.status_code == 400 and "氏名の列" in r.json()["detail"]


# --------------------------------------------------------------------------
# 割当
# --------------------------------------------------------------------------
def test_assign_by_person_team_all_and_idempotent(lc):
    mid, _ = _make_manual_with_video(lc)
    a1 = _learner(lc, "A1", team="A班")
    _learner(lc, "A2", team="A班")
    b1 = _learner(lc, "B1", team="B班")
    off = _learner(lc, "休止", team="A班")
    lc.patch(f"/api/learning/learners/{off}", json={"active": False})

    r = _assign(lc, mid, team="A班", due_date="2026-10-31")
    assert (r["created"], r["already"]) == (2, 0)          # 休止中は入らない
    r = _assign(lc, mid, learner_ids=[a1, b1])
    assert (r["created"], r["already"]) == (1, 1)
    r = _assign(lc, mid, all_active=True)
    assert (r["created"], r["already"]) == (0, 3)
    rows = lc.get(f"/api/learning/assignments?manual_id={mid}").json()
    assert len(rows) == 3
    a_row = next(x for x in rows if x["learner_name"] == "A1")
    assert a_row["due_date"] == "2026-10-31" and a_row["link"] == f"/learn/{a_row['id']}"
    assert a_row["status"] == "not_started" and a_row["has_quiz"] is False
    assert len(lc.get("/api/learning/assignments?team=B班").json()) == 1

    # エラー
    r = lc.post("/api/learning/assignments", json={"manual_id": str(uuid.uuid4()), "all_active": True})
    assert r.status_code == 404 and "マニュアル" in r.json()["detail"]
    r = lc.post("/api/learning/assignments", json={"manual_id": str(mid)})
    assert r.status_code == 400 and r.json()["detail"] == "割り当てる人を選んでください"
    r = lc.post("/api/learning/assignments", json={"manual_id": str(mid), "team": "存在しない班"})
    assert r.status_code == 400
    r = lc.post("/api/learning/assignments",
                json={"manual_id": str(mid), "learner_ids": [str(uuid.uuid4())]})
    assert r.status_code == 404
    r = lc.post("/api/learning/assignments",
                json={"manual_id": str(mid), "all_active": True, "due_date": "10/31"})
    assert r.status_code == 400 and "2026-10-25" in r.json()["detail"]

    # 削除（冪等）
    aid = a_row["id"]
    assert lc.delete(f"/api/learning/assignments/{aid}").status_code == 204
    assert lc.delete(f"/api/learning/assignments/{aid}").status_code == 204
    assert lc.get(f"/api/learning/assignments/{aid}").status_code == 404


def test_manual_options_shows_quiz_flag(lc):
    m1, _ = _make_manual_with_video(lc)
    m2 = _make_manual_with_timed_steps(lc)
    _put_quiz(lc, m2)
    opts = {o["id"]: o for o in lc.get("/api/learning/manual-options").json()}
    assert opts[str(m1)]["has_quiz"] is False
    assert opts[str(m2)]["has_quiz"] is True and opts[str(m2)]["question_count"] == 5
    found = lc.get("/api/learning/manual-options", params={"q": "包装"}).json()
    assert [o["id"] for o in found] == [str(m2)]


# --------------------------------------------------------------------------
# 受講者の操作
# --------------------------------------------------------------------------
def test_no_quiz_manual_completes_on_view(lc):
    mid, _ = _make_manual_with_video(lc)
    lid = _learner(lc, "山田", team="A班")
    aid = _assign(lc, mid, learner_ids=[lid])["assignment_ids"][0]

    v = lc.get(f"/api/learning/assignments/{aid}").json()
    assert v["status"] == "not_started" and v["has_quiz"] is False and "ログインなし" in v["notice"]
    assert lc.get(f"/api/learning/assignments/{aid}/certificate").status_code == 400

    r = lc.post(f"/api/learning/assignments/{aid}/view")
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["status"] == "completed" and v["certificate_no"].startswith("LM-20261025-")
    assert v["certificate_no"] == f"LM-20261025-{uuid.UUID(aid).hex[:6].upper()}"
    cert = lc.get(f"/api/learning/assignments/{aid}/certificate").json()
    assert cert["learner_name"] == "山田" and cert["completed_on"] == "2026-10-25"
    assert cert["has_quiz"] is False and cert["score"] is None

    r = lc.post(f"/api/learning/assignments/{aid}/quiz", json={"answers": []})
    assert r.status_code == 400 and "クイズがありません" in r.json()["detail"]
    # 2回目の view でも修了証番号は変わらない
    assert lc.post(f"/api/learning/assignments/{aid}/view").json()["certificate_no"] == v["certificate_no"]


def test_quiz_server_grading_hides_answers(lc):
    mid = _make_manual_with_timed_steps(lc)
    _put_quiz(lc, mid)
    lid = _learner(lc, "佐藤", team="B班")
    aid = _assign(lc, mid, learner_ids=[lid])["assignment_ids"][0]

    q = lc.get(f"/api/learning/assignments/{aid}/quiz").json()
    assert len(q["questions"]) == 5
    assert all(set(x) == {"question", "choices"} for x in q["questions"])   # 正解・解説なし

    # view だけでは修了しない（クイズあり）
    v = lc.post(f"/api/learning/assignments/{aid}/view").json()
    assert v["status"] == "in_progress" and v["certificate_no"] is None

    # 未回答・数違い
    r = lc.post(f"/api/learning/assignments/{aid}/quiz", json={"answers": [0, 0, -1, 0, 0]})
    assert r.status_code == 400 and r.json()["detail"] == "すべての問題に答えてください"
    assert lc.post(f"/api/learning/assignments/{aid}/quiz", json={"answers": [0]}).status_code == 400

    # 3/5 不合格 → 4/5 合格（80%）
    r = lc.post(f"/api/learning/assignments/{aid}/quiz", json={"answers": [0, 0, 0, 1, 1]}).json()
    assert (r["score"], r["total"], r["passed"], r["completed"]) == (3, 5, False, False)
    assert r["results"][3] == {"correct": False, "selected": 1, "answer_index": 0, "explanation": "解説4"}
    assert lc.get(f"/api/learning/assignments/{aid}/certificate").status_code == 400
    r = lc.post(f"/api/learning/assignments/{aid}/quiz", json={"answers": [0, 0, 0, 0, 2]}).json()
    assert (r["score"], r["passed"], r["completed"]) == (4, True, True)
    assert r["certificate_no"].startswith("LM-20261025-")
    # 修了後に悪い点を取っても、修了と最高点は残る
    r = lc.post(f"/api/learning/assignments/{aid}/quiz", json={"answers": [1, 1, 1, 1, 1]}).json()
    assert r["completed"] is True and (r["best_score"], r["best_total"]) == (4, 5)
    cert = lc.get(f"/api/learning/assignments/{aid}/certificate").json()
    assert (cert["score"], cert["total"], cert["has_quiz"]) == (4, 5, True)
    assert _count(lc, "learning_attempts") == 4   # view 1 + quiz 3（400 は記録しない）


def test_invalid_link(lc):
    bad = uuid.uuid4()
    for path in ("", "/quiz", "/certificate"):
        r = lc.get(f"/api/learning/assignments/{bad}{path}")
        assert r.status_code == 404 and r.json()["detail"] == "このリンクは無効です"
    assert lc.post(f"/api/learning/assignments/{bad}/view").status_code == 404
    assert lc.post(f"/api/learning/assignments/{bad}/quiz", json={"answers": [0]}).status_code == 404


# --------------------------------------------------------------------------
# 集計・催促
# --------------------------------------------------------------------------
def _setup_progress(lc):
    mid = _make_manual_with_timed_steps(lc)
    _put_quiz(lc, mid)
    ids = {n: _learner(lc, n, team=t, email=f"{n}@example.test")
           for n, t in [("A1", "A班"), ("A2", "A班"), ("B1", "B班"), ("N1", None)]}
    _assign(lc, mid, learner_ids=[ids["A1"], ids["A2"]], due_date="2026-10-20")   # 期限切れ
    _assign(lc, mid, learner_ids=[ids["B1"], ids["N1"]], due_date="2026-10-25")   # 期限ちょうど
    rows = {x["learner_name"]: x["id"] for x in lc.get(f"/api/learning/progress?manual_id={mid}").json()}
    lc.post(f"/api/learning/assignments/{rows['A1']}/quiz", json={"answers": [0] * 5})        # 合格
    lc.post(f"/api/learning/assignments/{rows['B1']}/quiz", json={"answers": [0, 0, 1, 1, 1]})  # 不合格
    return mid, ids, rows


def test_progress_summary_pending(lc):
    mid, _ids, rows = _setup_progress(lc)
    prog = {x["learner_name"]: x["status"] for x in lc.get(f"/api/learning/progress?manual_id={mid}").json()}
    assert prog == {"A1": "completed", "A2": "overdue", "B1": "in_progress", "N1": "not_started"}
    assert lc.get(f"/api/learning/progress?manual_id={uuid.uuid4()}").status_code == 404

    s = {x["team"]: x for x in lc.get(f"/api/learning/summary?manual_id={mid}").json()}
    assert list(s) == ["A班", "B班", "（班なし）"]
    assert s["A班"]["completion_rate"] == 0.5 and s["A班"]["overdue"] == 1 and s["A班"]["avg_score"] == 100.0
    assert s["B班"]["completion_rate"] == 0.0 and s["B班"]["avg_score"] == 40.0
    assert s["（班なし）"]["not_started"] == 1 and s["（班なし）"]["avg_score"] is None
    assert [x["team"] for x in lc.get("/api/learning/summary?team=（班なし）").json()] == ["（班なし）"]

    pend = lc.get(f"/api/learning/pending?manual_id={mid}").json()
    assert sorted(x["learner_name"] for x in pend) == ["A2", "B1", "N1"]
    over = lc.get(f"/api/learning/pending?manual_id={mid}&overdue_only=true").json()
    assert [x["learner_name"] for x in over] == ["A2"]
    assert len(lc.get("/api/learning/assignments?status=overdue").json()) == 1


def test_reminders_only_pending_and_same_day_skip(lc, monkeypatch):
    from app import config

    mid, _ids, rows = _setup_progress(lc)
    monkeypatch.setattr(config.settings, "WEB_BASE_URL", "https://web.example.test")
    r = lc.post("/api/learning/reminders/draft", json={"manual_id": str(mid), "style": "line"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["created"], body["skipped_same_day"]) == (3, 0) and "送信はしません" in body["notice"]
    names = sorted(d["learner_name"] for d in body["drafts"])
    assert names == ["A2", "B1", "N1"]                       # 修了した A1 は入らない
    a2 = next(d for d in body["drafts"] if d["learner_name"] == "A2")
    assert a2["status"] == "未接続(skip)" and "過ぎています" in a2["message"]
    assert f"https://web.example.test/learn/{rows['A2']}" in a2["message"]

    again = lc.post("/api/learning/reminders/draft", json={"manual_id": str(mid), "style": "line"}).json()
    assert (again["created"], again["skipped_same_day"]) == (0, 3)
    assert all(d["reused"] for d in again["drafts"])

    mail = lc.post("/api/learning/reminders/draft", json={
        "manual_id": str(mid), "style": "mail", "overdue_only": True, "base_url": "http://local.test/",
    }).json()
    assert mail["created"] == 1 and mail["drafts"][0]["message"].startswith("件名：")
    assert f"http://local.test/learn/{rows['A2']}" in mail["drafts"][0]["message"]
    assert _count(lc, "learning_reminders") == 4
    listed = lc.get(f"/api/learning/reminders?assignment_id={rows['A2']}").json()
    assert {x["style"] for x in listed} == {"line", "mail"}

    # 翌日はまた作れる
    import app.routers.learning as learning_router
    monkeypatch.setattr(learning_router, "_today", lambda: date(2026, 10, 26))
    nxt = lc.post("/api/learning/reminders/draft", json={"manual_id": str(mid), "style": "line"}).json()
    assert nxt["created"] == 3

    bad = lc.post("/api/learning/reminders/draft", json={"style": "line", "base_url": "javascript:x"})
    assert bad.status_code == 422
    assert lc.post("/api/learning/reminders/draft",
                   json={"manual_id": str(uuid.uuid4())}).status_code == 404


def test_relative_link_without_base_url(lc, monkeypatch):
    from app import config

    monkeypatch.setattr(config.settings, "WEB_BASE_URL", "")
    mid, _ = _make_manual_with_video(lc)
    lid = _learner(lc, "山田")
    aid = _assign(lc, mid, learner_ids=[lid])["assignment_ids"][0]
    d = lc.post("/api/learning/reminders/draft", json={"style": "mail"}).json()["drafts"][0]
    assert f"■ 受講ページ：/learn/{aid}" in d["message"]


# --------------------------------------------------------------------------
# 削除の連鎖（FK ON）
# --------------------------------------------------------------------------
def test_learner_delete_cascades_assignments_and_records(lc):
    mid, _ids, rows = _setup_progress(lc)
    lc.post("/api/learning/reminders/draft", json={"manual_id": str(mid)})
    before = {t: _count(lc, t) for t in ("learning_assignments", "learning_attempts", "learning_reminders")}
    assert all(before.values())

    a1 = next(x for x in lc.get("/api/learning/learners").json() if x["name"] == "A1")
    assert (a1["assigned"], a1["completed"]) == (1, 1)
    assert lc.delete(f"/api/learning/learners/{a1['id']}").status_code == 204
    assert _count(lc, "learning_assignments") == before["learning_assignments"] - 1
    assert _count(lc, "learning_attempts") == before["learning_attempts"] - 1   # A1 の quiz 1件

    a2 = next(x for x in lc.get("/api/learning/learners").json() if x["name"] == "A2")
    assert lc.delete(f"/api/learning/learners/{a2['id']}").status_code == 204
    assert _count(lc, "learning_reminders") == before["learning_reminders"] - 1

    # マニュアルを消すと割当も消える（マニュアル削除 API はまだないので生 SQL）
    with lc.engine.begin() as conn:
        conn.execute(text("DELETE FROM manuals WHERE id = :m"), {"m": uuid.UUID(str(mid)).hex})
    for t in ("learning_assignments", "learning_attempts", "learning_reminders"):
        assert _count(lc, t) == 0, t
    assert len(lc.get("/api/learning/learners").json()) == 2   # 名簿は残る


def test_quiz_with_broken_questions_is_ignored(lc):
    mid, _ = _make_manual_with_video(lc)
    _put_quiz(lc, mid, [{"question": "x", "choices": ["a"], "answer_index": 0},
                        {"question": "", "choices": ["a", "b"], "answer_index": 0},
                        {"question": "ok", "choices": ["a", "b"], "answer_index": 5}])
    lid = _learner(lc, "山田")
    aid = _assign(lc, mid, learner_ids=[lid])["assignment_ids"][0]
    assert lc.get(f"/api/learning/assignments/{aid}").json()["has_quiz"] is False
    assert lc.post(f"/api/learning/assignments/{aid}/view").json()["status"] == "completed"
