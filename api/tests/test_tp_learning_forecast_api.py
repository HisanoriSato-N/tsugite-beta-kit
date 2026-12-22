"""テストプラン TP-LM（受講管理の一連の流れ・異常系）と TP-FA（需要予測 API の残り）。

docs/TEST_PLAN.md §8・§9。外部送信はしない（催促は文面だけ、status は「未接続(skip)」）。
「今日」は learning._today を固定する。数値・氏名はすべて架空。
"""
from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from tests.helpers import _make_center, _make_manual_with_timed_steps, _make_manual_with_video, _put_quiz

TODAY = date(2026, 10, 25)


@pytest.fixture()
def lc(client, monkeypatch):
    import app.routers.learning as learning_router

    monkeypatch.setattr(learning_router, "_today", lambda: TODAY)
    return client


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)


def _learner(c, name, team=None, code=None, active=True):
    r = c.post("/api/learning/learners", json={"name": name, "team": team, "code": code})
    assert r.status_code == 201, r.text
    lid = r.json()["id"]
    if not active:
        assert c.patch(f"/api/learning/learners/{lid}", json={"active": False}).status_code == 200
    return lid


def _count(c, table):
    with c.engine.connect() as conn:
        return conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()


# --------------------------------------------------------------------------
# TP-LM-01: 割当 → 閲覧 → クイズ → 修了 → 催促 → 班別集計（一連の流れ）
# --------------------------------------------------------------------------
def test_tp_lm_01_full_flow_numbers(lc):
    mid = _make_manual_with_timed_steps(lc)
    _put_quiz(lc, mid)
    team_a = [_learner(lc, f"A{i}", team="1班") for i in range(3)]
    team_b = [_learner(lc, f"B{i}", team="2班") for i in range(2)]
    _learner(lc, "休止中", team="1班", active=False)

    # 割当（班ごと）。休止中の人は班の割当から外れる
    r = lc.post("/api/learning/assignments", json={"manual_id": str(mid), "team": "1班",
                                                     "due_date": "2026-10-31"})
    assert r.status_code == 201 and r.json()["created"] == 3
    r = lc.post("/api/learning/assignments", json={"manual_id": str(mid), "team": "2班",
                                                     "due_date": "2026-10-20"})
    assert r.json()["created"] == 2
    # 全員にもう一度 → 全部 already（冪等）
    r = lc.post("/api/learning/assignments", json={"manual_id": str(mid), "all_active": True})
    assert r.json()["created"] == 0 and r.json()["already"] == 5

    rows = {x["learner_name"]: x["id"] for x in lc.get(f"/api/learning/progress?manual_id={mid}").json()}
    assert set(rows) == {"A0", "A1", "A2", "B0", "B1"}

    # 閲覧 → クイズ
    for n in ("A0", "A1"):
        assert lc.post(f"/api/learning/assignments/{rows[n]}/view").json()["status"] == "in_progress"
    # 2班は期限（10/20）を過ぎているので、閲覧しても「期限切れ」のまま
    assert lc.post(f"/api/learning/assignments/{rows['B0']}/view").json()["status"] == "overdue"
    assert lc.post(f"/api/learning/assignments/{rows['A0']}/quiz", json={"answers": [0] * 5}).json()["passed"]
    assert lc.post(f"/api/learning/assignments/{rows['A1']}/quiz",
                   json={"answers": [0, 0, 0, 0, 1]}).json()["passed"]          # 4/5 = 80%
    assert not lc.post(f"/api/learning/assignments/{rows['B0']}/quiz",
                       json={"answers": [0, 0, 0, 1, 1]}).json()["passed"]      # 3/5

    # 修了証は修了者だけ
    for n, ok in [("A0", 200), ("A1", 200), ("A2", 400), ("B0", 400), ("B1", 400)]:
        assert lc.get(f"/api/learning/assignments/{rows[n]}/certificate").status_code == ok, n

    # 班別集計
    s = {x["team"]: x for x in lc.get(f"/api/learning/summary?manual_id={mid}").json()}
    assert s["1班"]["assigned"] == 3 and s["1班"]["completed"] == 2
    assert s["1班"]["completion_rate"] == pytest.approx(2 / 3, abs=0.01)
    assert s["1班"]["avg_score"] == pytest.approx(90.0)                       # (100+80)/2
    assert s["2班"]["completed"] == 0 and s["2班"]["overdue"] == 2
    assert s["2班"]["avg_score"] == pytest.approx(60.0)

    # 催促: 未修了3人（A2・B0・B1）。期限切れだけなら 2班の2人
    d = lc.post("/api/learning/reminders/draft", json={"manual_id": str(mid), "style": "line"}).json()
    assert sorted(x["learner_name"] for x in d["drafts"]) == ["A2", "B0", "B1"]
    assert all(x["status"] == "未接続(skip)" for x in d["drafts"])
    d = lc.post("/api/learning/reminders/draft",
                json={"manual_id": str(mid), "style": "mail", "overdue_only": True}).json()
    assert sorted(x["learner_name"] for x in d["drafts"]) == ["B0", "B1"]
    # チーム絞り込み
    d = lc.post("/api/learning/reminders/draft",
                json={"manual_id": str(mid), "style": "mail", "team": "1班"}).json()
    assert [x["learner_name"] for x in d["drafts"]] == ["A2"]
    assert _count(lc, "learning_reminders") == 6


# --------------------------------------------------------------------------
# TP-LM-02〜08: 異常系
# --------------------------------------------------------------------------
def test_tp_lm_02_assign_errors(lc):
    mid, _ = _make_manual_with_video(lc)
    r = lc.post("/api/learning/assignments", json={"manual_id": str(mid)})
    assert r.status_code == 400 and r.json()["detail"] == "割り当てる人を選んでください"
    r = lc.post("/api/learning/assignments", json={"manual_id": str(mid), "team": "存在しない班"})
    assert r.status_code == 400
    r = lc.post("/api/learning/assignments", json={"manual_id": str(mid), "learner_ids": [str(uuid.uuid4())]})
    assert r.status_code == 404 and "名簿" in r.json()["detail"]
    r = lc.post("/api/learning/assignments", json={"manual_id": str(uuid.uuid4()), "all_active": True})
    assert r.status_code == 404 and "マニュアル" in r.json()["detail"]
    assert lc.post("/api/learning/assignments", json={"manual_id": "x"}).status_code == 422


def test_tp_lm_03_inactive_person_can_be_assigned_directly(lc):
    mid, _ = _make_manual_with_video(lc)
    lid = _learner(lc, "休止", active=False)
    r = lc.post("/api/learning/assignments", json={"manual_id": str(mid), "all_active": True})
    assert r.status_code == 400
    r = lc.post("/api/learning/assignments", json={"manual_id": str(mid), "learner_ids": [lid]})
    assert r.status_code == 201 and r.json()["created"] == 1
    # 休止の人は未修了一覧・催促の対象外
    assert lc.get("/api/learning/pending").json() == []


def test_tp_lm_04_quiz_answer_out_of_range_and_wrong_length(lc):
    mid = _make_manual_with_timed_steps(lc)
    _put_quiz(lc, mid)
    lid = _learner(lc, "回答者")
    aid = lc.post("/api/learning/assignments",
                  json={"manual_id": str(mid), "learner_ids": [lid]}).json()["assignment_ids"][0]
    for answers in ([0, 0, 0, 0], [0] * 6, [0, 0, 0, 0, -1]):
        r = lc.post(f"/api/learning/assignments/{aid}/quiz", json={"answers": answers})
        assert r.status_code == 400, (answers, r.text)
    assert lc.post(f"/api/learning/assignments/{aid}/quiz", json={}).status_code == 422
    assert lc.post(f"/api/learning/assignments/{aid}/quiz", json={"answers": ["a"] * 5}).status_code == 422
    assert _count(lc, "learning_attempts") == 0


def test_tp_lm_04b_quiz_choice_index_beyond_choices_is_400(lc):
    """選択肢が3つの設問に 9 番を送る → 存在しない選択肢なので 400（記録しない）。"""
    mid = _make_manual_with_timed_steps(lc)
    _put_quiz(lc, mid)
    lid = _learner(lc, "回答者2")
    aid = lc.post("/api/learning/assignments",
                  json={"manual_id": str(mid), "learner_ids": [lid]}).json()["assignment_ids"][0]
    r = lc.post(f"/api/learning/assignments/{aid}/quiz", json={"answers": [0, 0, 0, 0, 9]})
    assert r.status_code == 400, r.text
    assert _count(lc, "learning_attempts") == 0


def test_tp_lm_05_learner_patch_404_and_validation(lc):
    assert lc.patch(f"/api/learning/learners/{uuid.uuid4()}", json={"team": "x"}).status_code == 404
    lid = _learner(lc, "名簿の人", code="E9")
    assert lc.patch(f"/api/learning/learners/{lid}", json={"name": ""}).status_code in (400, 422)
    assert lc.patch(f"/api/learning/learners/{lid}", json={"email": "not-mail"}).status_code == 422
    assert lc.delete(f"/api/learning/learners/{lid}").status_code == 204
    assert lc.delete(f"/api/learning/learners/{lid}").status_code == 204
    # 消した社員番号はまた使える
    assert lc.post("/api/learning/learners", json={"name": "再登録", "code": "E9"}).status_code == 201


def test_tp_lm_06_csv_reimport_updates_by_code_and_skips_same_name_team(lc):
    csv1 = "氏名,班,社員番号\n山田,1班,E1\n佐藤,2班,\n".encode("utf-8")
    r = lc.post("/api/learning/learners/import", files={"file": ("a.csv", csv1, "text/csv")}).json()
    assert (r["created"], r["updated"]) == (2, 0)
    csv2 = "氏名,班,社員番号\n山田 太郎,3班,E1\n佐藤,2班,\n".encode("utf-8")
    r = lc.post("/api/learning/learners/import", files={"file": ("b.csv", csv2, "text/csv")}).json()
    assert r["updated"] == 1 and r["created"] == 0 and len(r["skipped"]) == 1
    people = {x["name"]: x["team"] for x in lc.get("/api/learning/learners").json()}
    assert people == {"山田 太郎": "3班", "佐藤": "2班"}


def test_tp_lm_07_csv_duplicate_code_inside_file_and_bad_email(lc):
    csv = "氏名,社員番号,メール\nA,E1,a@example.test\nB,E1,\nC,E3,bad-mail\n,E4,\n".encode("utf-8")
    r = lc.post("/api/learning/learners/import", files={"file": ("c.csv", csv, "text/csv")}).json()
    assert r["created"] == 1 and len(r["skipped"]) == 3


def test_tp_lm_08_teams_and_learner_filters(lc):
    _learner(lc, "a", team="1班")
    _learner(lc, "b", team="1班")
    _learner(lc, "c", team="2班")
    _learner(lc, "d", team="2班", active=False)
    teams = {t["team"]: t["learners"] for t in lc.get("/api/learning/teams").json()}
    assert teams["1班"] == 2 and teams["2班"] == 1
    assert len(lc.get("/api/learning/learners?team=2班").json()) == 2
    assert len(lc.get("/api/learning/learners?active=false").json()) == 1


def test_tp_lm_09_due_date_format(lc):
    mid, _ = _make_manual_with_video(lc)
    lid = _learner(lc, "期限")
    r = lc.post("/api/learning/assignments",
                json={"manual_id": str(mid), "learner_ids": [lid], "due_date": "2026/10/31"})
    assert r.status_code in (400, 422)


# --------------------------------------------------------------------------
# TP-FA: 需要予測 API の残り
# --------------------------------------------------------------------------
def _weekly_csv(weeks=30, start=date(2026, 1, 5)) -> bytes:
    lines = ["伝票番号,出荷日,商品コード,商品名,数量,荷姿"]
    for t in range(weeks):
        ymd = (start + timedelta(weeks=t)).strftime("%Y%m%d")
        lines.append(f"D{t:03d},{ymd},A1,缶コーヒー（架空）,100,ケース")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _center(client, weeks=30):
    cid = _make_center(client, name="予測（架空）")
    r = client.post(f"/api/ops/centers/{cid}/wms-imports",
                    files={"file": ("s.csv", _weekly_csv(weeks), "text/csv")})
    assert r.status_code == 201, r.text
    return cid


def test_tp_fa_01_constant_item_numbers_through_api(client):
    """毎週100の品目: 移動平均8週・予測100・σ0・安全在庫0・発注点200（LT2）。"""
    cid = _center(client)
    r = client.put(f"/api/forecast/centers/{cid}/items/A1",
                   json={"on_hand": 250, "lead_time_weeks": 2, "lot_size": 50})
    assert r.status_code == 200, r.text
    run = client.post(f"/api/forecast/centers/{cid}/run", json={}).json()
    a1 = run["items"][0]
    assert a1["method"] == "ma8" and a1["wape"] == 0.0
    assert a1["next4_qty"] == 400 and a1["safety_stock"] == 0 and a1["reorder_point"] == 200
    # 250→150→50→−50: 予測3週目（index 2）に欠品 < LT+2 → 欠品のおそれ。発注量 ⌈(200+200−250)/50⌉×50 = 150
    assert a1["status"] == "danger" and a1["order_qty"] == 150
    assert run["as_of_week"] == "2026-08-03" and a1["stockout_week"] == "2026-08-17"
    assert run["status_counts"]["danger"] == 1


def test_tp_fa_02_params_delete_resets_to_default(client):
    cid = _center(client)
    client.put(f"/api/forecast/centers/{cid}/items/A1", json={"on_hand": 5, "lead_time_weeks": 4})
    assert client.delete(f"/api/forecast/centers/{cid}/items/A1").status_code == 204
    assert client.delete(f"/api/forecast/centers/{cid}/items/A1").status_code == 204
    item = next(i for i in client.get(f"/api/forecast/centers/{cid}/items").json() if i["item_code"] == "A1")
    assert item["lead_time_weeks"] == 2 and item["on_hand"] is None


@pytest.mark.parametrize("body", [
    {"on_hand": -1}, {"lead_time_weeks": 53}, {"lead_time_weeks": -1}, {"lot_size": 0},
    {"unit_price_jpy": -5}, {"on_order": [{"week_offset": 0, "qty": 1}]},
    {"on_order": [{"week_offset": 53, "qty": 1}]}, {"on_order": [{"week_offset": 1, "qty": -1}]},
])
def test_tp_fa_03_params_validation_422(client, body):
    cid = _center(client)
    assert client.put(f"/api/forecast/centers/{cid}/items/A1", json=body).status_code == 422


@pytest.mark.parametrize("body", [
    {"horizon_weeks": 3}, {"horizon_weeks": 27}, {"backtest_weeks": 3}, {"backtest_weeks": 27},
    {"max_items": 0}, {"max_items": 501}, {"service_level": 80},
])
def test_tp_fa_04_run_validation_422(client, body):
    cid = _center(client)
    assert client.post(f"/api/forecast/centers/{cid}/run", json=body).status_code == 422


@pytest.mark.parametrize("q", ["service_level=99", "service_level=abc"])
def test_tp_fa_05_detail_and_report_service_level_422(client, q):
    cid = _center(client)
    assert client.get(f"/api/forecast/centers/{cid}/items/A1/detail?{q}").status_code == 422
    assert client.get(f"/api/forecast/centers/{cid}/report?{q}").status_code == 422


def test_tp_fa_06_item_codes_filter_and_unknown_item(client):
    cid = _center(client)
    run = client.post(f"/api/forecast/centers/{cid}/run", json={"item_codes": ["A1"]}).json()
    assert [i["item_code"] for i in run["items"]] == ["A1"]
    r = client.get(f"/api/forecast/centers/{cid}/items/NOPE/detail")
    assert r.status_code == 404 and r.json()["detail"] == "この品目の出荷データがありません"


def test_tp_fa_07_report_contains_headline_and_notes(client):
    cid = _center(client)
    client.put(f"/api/forecast/centers/{cid}/items/A1", json={"on_hand": 250})
    r = client.get(f"/api/forecast/centers/{cid}/report?client_name=架空商事")
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["client_name"] == "架空商事" and len(rep["headline"]) >= 1
    assert [x["item_code"] for x in rep["risks"]] == ["A1"]
    assert len(rep["labor_plan"]) == 13 and rep["notes"]


def test_tp_fa_08_duplicate_import_not_double_counted_in_forecast(client):
    cid = _center(client)
    r = client.post(f"/api/ops/centers/{cid}/wms-imports?allow_duplicate=true",
                    files={"file": ("s.csv", _weekly_csv(), "text/csv")})
    assert r.status_code == 201
    run = client.post(f"/api/forecast/centers/{cid}/run", json={}).json()
    assert run["items"][0]["next4_qty"] == 400


def test_tp_fa_09_center_delete_cascades_forecast_tables(client):
    cid = _center(client)
    client.put(f"/api/forecast/centers/{cid}/items/A1", json={"on_hand": 1})
    client.post(f"/api/forecast/centers/{cid}/promos", json={"week_start": "2026-08-10"})
    inv = "日付,商品コード,在庫数\n2026-07-27,A1,5\n".encode("utf-8")
    client.post(f"/api/forecast/centers/{cid}/inventory", files={"file": ("i.csv", inv, "text/csv")})
    assert client.delete(f"/api/ops/centers/{cid}").status_code == 204
    for t in ("forecast_item_params", "inventory_snapshots", "promo_events"):
        assert _count(client, t) == 0, t
