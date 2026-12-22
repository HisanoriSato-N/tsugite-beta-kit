"""バグ報告 第11回（TP-BH11）の再現テスト。docs/TEST_PLAN.md §33。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目はすべて架空。
外部 API（Anthropic・Google）は呼ばない。画面側（02・04・07）は web/tests/bughunt_r11.test.mjs。
"""
from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import event

from app.engines import cost as ce
from app.engines import slotting as se
from app.engines import wms
from app.engines.quote import monthly_total_jpy

from tests.helpers import _make_center, _make_manual_with_timed_steps, _put_quiz

TODAY = date(2026, 10, 26)


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router
    from app.engines import ship_dates

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)
    monkeypatch.setattr(ship_dates, "today_jst", lambda: TODAY)


def _upload(client, cid, csv: str, *, name="s.csv"):
    r = client.post(
        f"/api/ops/centers/{cid}/wms-imports",
        files={"file": (name, csv.encode("utf-8"), "text/csv")},
    )
    assert r.status_code == 201, r.text
    return r.json()


# --------------------------------------------------------------------------
# TP-BH11-01: 確認テストに答えるだけで（不合格でも）「読み終えた」記録が付く
# --------------------------------------------------------------------------
def test_tp_bh11_01_quiz_answer_does_not_mark_viewed(client):
    mid = _make_manual_with_timed_steps(client)
    _put_quiz(client, mid)
    lid = client.post("/api/learning/learners", json={"name": "回答だけ", "team": "A班"}).json()["id"]
    aid = client.post("/api/learning/assignments",
                      json={"manual_id": str(mid), "learner_ids": [lid]}).json()["assignment_ids"][0]
    assert client.get(f"/api/learning/assignments/{aid}").json()["viewed_at"] is None

    r = client.post(f"/api/learning/assignments/{aid}/quiz", json={"answers": [1, 1, 1, 1, 1]})
    assert r.status_code == 200, r.text
    assert r.json()["score"] == 0 and r.json()["passed"] is False

    v = client.get(f"/api/learning/assignments/{aid}").json()
    assert v["viewed_at"] is None
    # 答えたので「受講中」（未着手ではない）
    assert v["status"] == "in_progress"
    row = next(x for x in client.get("/api/learning/progress", params={"manual_id": str(mid)}).json()
               if x["id"] == aid)
    assert row["viewed_at"] is None and row["status"] == "in_progress"

    # 合格しても、読み終えた記録は付かない（修了はする）
    r = client.post(f"/api/learning/assignments/{aid}/quiz", json={"answers": [0, 0, 0, 0, 0]}).json()
    assert r["passed"] is True and r["completed"] is True
    assert client.get(f"/api/learning/assignments/{aid}").json()["viewed_at"] is None

    # ［読み終えた］を押したときだけ記録する
    v = client.post(f"/api/learning/assignments/{aid}/view").json()
    assert v["viewed_at"] is not None and v["status"] == "completed"


# --------------------------------------------------------------------------
# TP-BH11-03: 内訳書の作業ごとの月の金額が「表示の1個あたり金額 × 月の出荷数」と合わない
# --------------------------------------------------------------------------
@pytest.fixture()
def demo_center(client):
    r = client.post("/api/ops/demo-seed")
    assert r.status_code in (200, 201), r.text
    return r.json()["center"]["id"]


def _sen_times(pu: float, qty: float) -> Decimal:
    return Decimal(str(pu)) * Decimal(str(qty))


def test_tp_bh11_03_document_monthly_line_is_shown_unit_times_qty(client, demo_center):
    body = {"pack_mix": {"case": 0.5, "piece": 0.5}, "monthly_qty": 30_000}
    q = client.post(f"/api/ops/centers/{demo_center}/quotes", json=body)
    assert q.status_code == 201, q.text
    doc = client.get(f"/api/ops/quotes/{q.json()['id']}/document").json()
    shown = doc["shown"]
    assert shown["lines"], doc
    for s in shown["lines"]:
        # 整数の出荷数なら、表示の1個あたり金額（銭）× 月の出荷数 がそのまま月の金額
        assert Decimal(str(s["monthly_amount_jpy"])) == _sen_times(s["amount_per_unit_jpy"], 30_000), s
    total = sum(Decimal(str(s["monthly_amount_jpy"])) for s in shown["lines"])
    assert total == _sen_times(shown["work"], 30_000)
    assert Decimal(str(doc["monthly_work_jpy"])) == total


@pytest.mark.parametrize("body", [
    {"pack_mix": {"case": 0.3, "piece": 0.7}, "wrap": True, "insert_count": 2, "monthly_qty": 12_345},
    {"pack_mix": {"piece": 1.0}, "monthly_qty": 777.5, "inspect": "all"},
    {"pack_mix": {"case": 1.0}, "monthly_qty": 987_654, "split_unit": 5},
])
def test_tp_bh11_03b_document_monthly_lines_follow_shown_units(client, demo_center, body):
    q = client.post(f"/api/ops/centers/{demo_center}/quotes", json=body)
    assert q.status_code == 201, q.text
    doc = client.get(f"/api/ops/quotes/{q.json()['id']}/document").json()
    qty = body["monthly_qty"]
    shown = doc["shown"]
    for s in shown["lines"]:
        assert abs(Decimal(str(s["monthly_amount_jpy"])) - _sen_times(s["amount_per_unit_jpy"], qty)) < 1, s
    total = sum(s["monthly_amount_jpy"] for s in shown["lines"])
    assert total == doc["monthly_work_jpy"] == monthly_total_jpy(shown["work"], qty)


# --------------------------------------------------------------------------
# TP-BH11-04: 標準時間を直接入れた作業で、名前だけ直すと標準時間が 0 秒になる
# --------------------------------------------------------------------------
def test_tp_bh11_04_patch_same_values_keeps_direct_std(client):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"code": "PACK", "name": "梱包", "uom": "個", "std_sec": 30})
    assert r.status_code == 201, r.text
    a = r.json()
    assert (a["net_sec"], a["std_sec"]) == (0.0, 30.0)
    # 画面が送るのと同じ形（net_sec・allowance_pct は今の値のまま）
    p = client.patch(f"/api/ops/activities/{a['id']}",
                     json={"name": "梱包2", "code": "PACK", "uom": "個", "net_sec": 0,
                           "allowance_pct": a["allowance_pct"], "material_cost_jpy": 0})
    assert p.status_code == 200, p.text
    assert p.json()["name"] == "梱包2" and p.json()["std_sec"] == 30.0
    # 同じ強度を送っても変わらない
    p = client.patch(f"/api/ops/activities/{a['id']}", json={"strain": a["strain"]})
    assert p.json()["std_sec"] == 30.0
    # 正味時間を変えたら出し直す
    p = client.patch(f"/api/ops/activities/{a['id']}", json={"net_sec": 10})
    assert p.json()["std_sec"] == pytest.approx(12.0)
    # 余裕率を変えたら出し直す
    p = client.patch(f"/api/ops/activities/{a['id']}", json={"allowance_pct": 0.3})
    assert p.json()["std_sec"] == pytest.approx(13.0)


# --------------------------------------------------------------------------
# TP-BH11-05: 月の処理回数を暦日（30.4日）で月数にするため、短い取込で回数が約4割多い
# --------------------------------------------------------------------------
def _wl(days: list[str], occ: float) -> dict:
    return {"by_date": [{"date": d} for d in days], "by_activity": [{"code": "PICK", "occurrences": occ}]}


WEEKDAY_MONTH = 30.4 * 5 / 7   # 平日だけ動く現場の1か月の稼働日数（≒21.7日）


def test_tp_bh11_05_monthly_volume_short_weekday_import():
    week = [f"2026-10-{d}" for d in range(19, 24)]           # 月〜金
    vol = ce.monthly_volumes(_wl(week, 500), today=TODAY)["PICK"]
    assert vol == pytest.approx(100 * WEEKDAY_MONTH, abs=0.01)  # 約2,171回（以前は 3,040回）
    one = ce.monthly_volumes(_wl(["2026-10-19"], 100), today=TODAY)["PICK"]
    assert one == pytest.approx(100 * WEEKDAY_MONTH, abs=0.01)
    # 2週間分（月〜翌週金。週末は出荷なし）も同じ
    two = [f"2026-10-{d}" for d in (12, 13, 14, 15, 16, 19, 20, 21, 22, 23)]
    assert ce.monthly_volumes(_wl(two, 1000), today=TODAY)["PICK"] == pytest.approx(100 * WEEKDAY_MONTH, abs=0.01)


def test_tp_bh11_05b_monthly_volume_every_day_import_unchanged():
    # 土日も出荷がある現場は暦日のまま（30日で 3,000回 → 3,040回）
    month = [f"2026-10-{d:02d}" for d in range(1, 31)]
    assert ce.monthly_volumes(_wl(month, 3000), today=TODAY)["PICK"] == pytest.approx(3040.0)
    # 土曜だけ動く現場（月〜土）: 1週間 600回 → 1日100回 × 30.4×6/7 日
    six = [f"2026-10-{d}" for d in range(19, 25)]
    assert ce.monthly_volumes(_wl(six, 600), today=TODAY)["PICK"] == pytest.approx(100 * 30.4 * 6 / 7, abs=0.01)


# --------------------------------------------------------------------------
# TP-BH11-06: 棚の移し替えの損得で、週末を含まない短い期間だと削減効果が多めに出る
# --------------------------------------------------------------------------
WEEK_RECS = [{"ship_date": f"2026-10-{d}", "item_code": "X", "qty": 1} for d in range(19, 24)]


def test_tp_bh11_06_period_work_days_of():
    assert se.period_days_of(WEEK_RECS, today=TODAY) == 5
    assert se.period_work_days_of(WEEK_RECS, today=TODAY) == (5, 5)
    # 期間を広く指定しても、出荷がある期間で数える（period_days_of と同じ）
    assert se.period_work_days_of(WEEK_RECS, "2026-10-01", "2026-12-31", today=TODAY) == (5, 5)
    # 月〜翌週金（12日間、うち平日10日）
    two = [{"ship_date": f"2026-10-{d}", "item_code": "X", "qty": 1} for d in (12, 23)]
    assert se.period_days_of(two, today=TODAY) == 12
    assert se.period_work_days_of(two, today=TODAY) == (10, 5)
    # 土日にも出荷がある → 暦日のまま
    every = [{"ship_date": f"2026-09-{d:02d}", "item_code": "X", "qty": 1} for d in range(1, 31)]
    assert se.period_work_days_of(every, today=TODAY) == (30, 7)
    # 読める日がない → 暦日（1日）
    assert se.period_work_days_of([], today=TODAY) == (1, 7)


def test_tp_bh11_06b_reslotting_uses_work_days():
    placements = [{"item_code": "Z", "frequency": 500, "io_distance": 1, "location_code": "近"}]
    moves = se.reslotting_moves(placements, {"Z": 10}, hourly_rate_jpy=1200, move_cost_jpy=0,
                                horizon_days=30, period_days=5, period_work_days=5, work_days_per_week=5)
    # 1日100回 × 9 × 30日のうち平日（30×5/7）
    assert moves[0]["saved_sec"] == pytest.approx(100 * 9 * 30 * 5 / 7, abs=0.1)
    every = se.reslotting_moves(placements, {"Z": 10}, hourly_rate_jpy=1200, move_cost_jpy=0,
                                horizon_days=30, period_days=5, period_work_days=5, work_days_per_week=7)
    assert every[0]["saved_sec"] == pytest.approx(27000.0)
    # 渡さなければ従来どおり（暦日）
    old = se.reslotting_moves(placements, {"Z": 10}, hourly_rate_jpy=1200, move_cost_jpy=0,
                              horizon_days=30, period_days=5)
    assert old[0]["saved_sec"] == pytest.approx(27000.0)


def test_tp_bh11_06c_slotting_api_weekday_week(client):
    cid = _make_center(client)
    for i in range(10):
        r = client.post(f"/api/ops/centers/{cid}/locations", json={"code": f"L{i}", "io_distance": 1 + 5 * i})
        assert r.status_code == 201, r.text
    head = "伝票番号,出荷日,店舗コード,商品コード,商品名,数量,荷姿,ロケーション\n"
    rows = []
    for d in range(19, 24):  # 2026-10-19（月）〜23（金）
        for k in range(100):
            rows.append(f"H{d}-{k},2026-10-{d},S1,HOT,売れ筋,1,PC,L9\n")
        rows.append(f"C{d},2026-10-{d},S1,COLD,定番,1,PC,L0\n")
    _upload(client, cid, head + "".join(rows))
    s = client.post(f"/api/ops/centers/{cid}/slotting", json={})
    assert s.status_code == 200, s.text
    b = s.json()
    assert b["period_days"] == 5
    assert b["params"]["period_work_days"] == 5 and b["params"]["work_days_per_week"] == 5
    hot = next(m for m in b["moves"] if m["item_code"] == "HOT")
    want = 500 / 5 * (hot["from_io"] - hot["to_io"]) * 1.0 * 30 * 5 / 7   # 棚の距離は整数
    assert hot["saved_sec"] == pytest.approx(want, abs=0.1)
    assert hot["saved_sec"] < 500 / 5 * (hot["from_io"] - hot["to_io"]) * 30   # 以前の式より小さい


# --------------------------------------------------------------------------
# TP-BH11-08: 開始日だけを指定すると、日付として読めない出荷日の行が ABC・棚最適化に入る
# --------------------------------------------------------------------------
BAD_DATE_CSV = (
    "伝票番号,出荷日,商品コード,商品名,数量\n"
    "D001,20260231,J1,お茶,1000\n"
    "D003,2026/2/31,J3,麦茶,500\n"
    "D002,2026-02-10,J2,水,24\n"
)


@pytest.mark.parametrize("params", [
    {"date_from": "2026-02-01"}, {"date_to": "2026-02-28"},
    {"date_from": "2026-02-01", "date_to": "2026-02-28"},
])
def test_tp_bh11_08_abc_period_excludes_unreadable_dates(client, params):
    cid = _make_center(client)
    _upload(client, cid, BAD_DATE_CSV)
    r = client.get(f"/api/ops/centers/{cid}/abc", params=params)
    assert r.status_code == 200, r.text
    b = r.json()
    assert [x["item_code"] for x in b["rows"]] == ["J2"], b["rows"]
    assert b["first_date"] == b["last_date"] == "2026-02-10"


def test_tp_bh11_08b_abc_without_period_keeps_all_rows(client):
    cid = _make_center(client)
    _upload(client, cid, BAD_DATE_CSV)
    b = client.get(f"/api/ops/centers/{cid}/abc").json()
    assert sorted(x["item_code"] for x in b["rows"]) == ["J1", "J2", "J3"]   # 期間なしは従来どおり


def test_tp_bh11_08c_slotting_date_from_only_excludes_unreadable_dates(client):
    cid = _make_center(client)
    for i in range(3):
        client.post(f"/api/ops/centers/{cid}/locations", json={"code": f"L{i}", "io_distance": 1 + i})
    _upload(client, cid, BAD_DATE_CSV)
    s = client.post(f"/api/ops/centers/{cid}/slotting", json={"date_from": "2026-02-01"})
    assert s.status_code == 200, s.text
    codes = {p["item_code"] for p in s.json()["placements"]}
    assert codes == {"J2"}, codes


# --------------------------------------------------------------------------
# TP-BH11-09: 数量「▲5」「−5」（U+2212）が +5 として読まれる
# --------------------------------------------------------------------------
@pytest.mark.parametrize("raw", ["▲5", "△5", "−5", "‐5", "－5", "▲ 5", "-5"])
def test_tp_bh11_09_parse_qty_japanese_minus(raw):
    assert wms.parse_qty(raw) == (-5.0, None)


def test_tp_bh11_09b_parse_qty_minus_with_unit_and_comma():
    assert wms.parse_qty("▲1,200個") == (-1200.0, None)
    assert wms.parse_qty("−0.5") == (-0.5, None)
    assert wms.parse_qty("12") == (12.0, None)


def test_tp_bh11_09c_wms_import_return_line_not_counted_as_pick(client):
    cid = _make_center(client)
    _upload(client, cid, "伝票番号,出荷日,商品コード,商品名,数量\n"
                         "D1,2026-10-19,R1,返品,▲5\nD2,2026-10-19,R2,訂正,−5\nD3,2026-10-19,A1,茶,3\n")
    b = client.get(f"/api/ops/centers/{cid}/abc", params={"basis": "lines"}).json()
    rows = {x["item_code"]: x for x in b["rows"]}
    # 返品・訂正の行はピッキングに数えない（数量が0より大きい行だけ）、数量も差し引き（負）
    for code in ("R1", "R2"):
        if code in rows:
            assert rows[code]["lines"] == 0 and rows[code]["qty"] <= 0, rows[code]
    assert rows["A1"]["lines"] == 1 and rows["A1"]["qty"] == 3


# --------------------------------------------------------------------------
# TP-BH11-10: 作業コードに NUL があると、本番 Postgres で作業の作成・更新が 500
# --------------------------------------------------------------------------
@pytest.fixture()
def pg_like_nul(client):
    """psycopg2 と同じく、SQL の引数の文字に NUL があれば ValueError にする。"""
    def _check(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        seq = parameters if executemany else [parameters]
        for ps in seq:
            vals = ps.values() if isinstance(ps, dict) else (ps or ())
            for v in vals:
                if isinstance(v, str) and "\x00" in v:
                    raise ValueError("A string literal cannot contain NUL (0x00) characters.")

    event.listen(client.engine, "before_cursor_execute", _check)
    yield client
    event.remove(client.engine, "before_cursor_execute", _check)


def test_tp_bh11_10_create_activity_code_with_nul(pg_like_nul):
    c = pg_like_nul
    cid = _make_center(c)
    r = c.post(f"/api/ops/centers/{cid}/activities", json={"name": "x", "code": "PICK\u0000CASE"})
    assert r.status_code == 201, r.text
    assert r.json()["code"] == "PICKCASE"
    # 重複の確かめも、NUL を除いたコードで行う
    r = c.post(f"/api/ops/centers/{cid}/activities", json={"name": "y", "code": "PICK\u0000CASE\u0001 "})
    assert r.status_code == 409, r.text
    r = c.post(f"/api/ops/centers/{cid}/activities", json={"name": "z", "code": "\u0000 "})
    assert r.status_code == 201 and r.json()["code"] is None


def test_tp_bh11_10b_patch_activity_code_with_nul(pg_like_nul):
    c = pg_like_nul
    cid = _make_center(c)
    a = c.post(f"/api/ops/centers/{cid}/activities", json={"name": "a", "code": "PACK"}).json()
    b = c.post(f"/api/ops/centers/{cid}/activities", json={"name": "b", "code": "WRAP"}).json()
    r = c.patch(f"/api/ops/activities/{b['id']}", json={"code": "PA\u0000CK"})
    assert r.status_code == 409, r.text
    r = c.patch(f"/api/ops/activities/{b['id']}", json={"code": "WR\u0000AP2"})
    assert r.status_code == 200, r.text
    assert r.json()["code"] == "WRAP2"
    assert a["code"] == "PACK"
