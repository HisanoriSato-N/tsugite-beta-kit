"""バグ報告 第8回（TP-BH8）の再現テスト。docs/TEST_PLAN.md §21。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目はすべて架空。
外部 API（Anthropic・Google）は呼ばない。
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import event

from app.engines import forecast as fe
from app.engines import standard_time as st

from tests.helpers import _make_center, _make_manual_with_timed_steps

TODAY = date(2026, 10, 26)


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router
    from app.engines import ship_dates

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)
    monkeypatch.setattr(ship_dates, "today_jst", lambda: TODAY)


def _seed(client) -> str:
    r = client.post("/api/ops/demo-seed", json={})
    assert r.status_code in (200, 201), r.text
    return r.json()["center"]["id"]


def _quote_lines(client, cid, code):
    q = client.post(f"/api/ops/centers/{cid}/quotes", json={
        "customer": "架空商事", "monthly_qty": 1000, "pack_mix": {"pallet": 0, "case": 1, "piece": 0}})
    assert q.status_code in (200, 201), q.text
    return [(ln["code"], ln["planned_sec"], ln["activity_id"]) for ln in q.json()["lines"]
            if ln["code"] == code]


# --------------------------------------------------------------------------
# TP-BH8-01: 使用中の作業コードを付けた作業が、見積にも WMS 原価にも使われない
# --------------------------------------------------------------------------
def test_tp_bh8_01_patch_to_used_code_is_refused(client):
    cid = _seed(client)
    acts = client.get(f"/api/ops/centers/{cid}/activities").json()
    old = next(a for a in acts if a["code"] == "PICK-CASE")
    before = _quote_lines(client, cid, "PICK-CASE")
    assert [b[2] for b in before] == [old["id"]]

    mid = _make_manual_with_timed_steps(client, duration_sec=120.0)
    a = client.post(f"/api/ops/centers/{cid}/activities/from-manual/{mid}").json()
    assert a["net_sec"] == 119.0 and a["std_sec"] == 142.8
    # 黙って重ねない: 409 で止め、どの作業が使っているかを日本語で返す
    r = client.patch(f"/api/ops/activities/{a['id']}", json={"code": "PICK-CASE"})
    assert r.status_code == 409, r.text
    assert "PICK-CASE" in r.json()["detail"] and old["name"] in r.json()["detail"]
    codes = [x["code"] for x in client.get(f"/api/ops/centers/{cid}/activities").json()]
    assert codes.count("PICK-CASE") == 1


def test_tp_bh8_01b_replace_code_moves_code_and_quote_uses_new(client):
    cid = _seed(client)
    acts = client.get(f"/api/ops/centers/{cid}/activities").json()
    old = next(a for a in acts if a["code"] == "PICK-CASE")
    mid = _make_manual_with_timed_steps(client, duration_sec=120.0)
    a = client.post(f"/api/ops/centers/{cid}/activities/from-manual/{mid}").json()
    r = client.patch(f"/api/ops/activities/{a['id']}", json={"code": "PICK-CASE", "replace_code": True})
    assert r.status_code == 200, r.text
    after = {x["id"]: x for x in client.get(f"/api/ops/centers/{cid}/activities").json()}
    assert after[a["id"]]["code"] == "PICK-CASE"
    assert after[old["id"]]["code"] is None          # 前の作業はコードなしで残る（消さない）
    assert _quote_lines(client, cid, "PICK-CASE") == [("PICK-CASE", 142.8, a["id"])]


def test_tp_bh8_01c_same_code_and_clear_code(client):
    cid = _make_center(client)
    a = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "ケース", "code": "PICK-CASE", "net_sec": 10}).json()
    # 自分のコードのまま他の項目を直すのは今までどおり
    r = client.patch(f"/api/ops/activities/{a['id']}", json={"code": "PICK-CASE", "name": "ケース2"})
    assert r.status_code == 200 and r.json()["name"] == "ケース2"
    # 編集でコードを空にしたら外れる（null を無視しない）
    r = client.patch(f"/api/ops/activities/{a['id']}", json={"code": None})
    assert r.status_code == 200 and r.json()["code"] is None
    # ほかのセンターの同じコードは関係ない
    cid2 = _make_center(client, name="別センター")
    b = client.post(f"/api/ops/centers/{cid2}/activities", json={"name": "x", "net_sec": 5}).json()
    client.post(f"/api/ops/centers/{cid}/activities", json={"name": "y", "code": "PACK", "net_sec": 5})
    assert client.patch(f"/api/ops/activities/{b['id']}", json={"code": "PACK"}).status_code == 200


# --------------------------------------------------------------------------
# TP-BH8-03: 在庫が1件もないのに「欠品のおそれは ありません」「発注を急ぐ品目はありません」
# --------------------------------------------------------------------------
def _flat_series(code="A1", n=13, q=12.0, start=date(2026, 7, 20)):
    weeks = [start + timedelta(weeks=i) for i in range(n)]
    return fe.ItemSeries(item_code=code, item_name=code, uom="PC", weeks=weeks,
                         qty=[q + (i % 5) for i in range(n)])


def test_tp_bh8_03_unknown_stock_headline_does_not_say_none(client):
    run = fe.run_forecast({"A1": _flat_series()}, {}, service_level=95)
    assert run.status_counts["unknown"] == 1
    rep = fe.build_report(run, center_name="架空DC", client_name=None, service_level=95)
    text = "\n".join(rep["headline"])
    assert "ありません" not in text
    assert rep["headline"][0].startswith("在庫が未入力の品目が1つあり、欠品・発注は判定できていません")


def test_tp_bh8_03b_partly_unknown_scopes_the_none(client):
    series = {"A1": _flat_series("A1"), "B2": _flat_series("B2")}
    run = fe.run_forecast(series, {"B2": fe.ItemParams(on_hand=100000)}, service_level=95)
    assert run.status_counts["unknown"] == 1
    rep = fe.build_report(run, center_name="架空DC", client_name=None, service_level=95)
    assert rep["headline"][0].startswith("在庫が未入力の品目が1つあり")
    # 判定できた品目についての「ありません」は、範囲を書いてから言う
    assert any("在庫が入っている品目には" in h and "ありません" in h for h in rep["headline"])


# --------------------------------------------------------------------------
# TP-BH8-04: 要点の「欠品のおそれ 4つ」と、発注表に並ぶ13週内の欠品予定（ほかに4品目）が合わない
# --------------------------------------------------------------------------
def test_tp_bh8_04_headline_counts_all_stockouts_in_horizon(client):
    cid = _seed(client)
    rep = client.get(f"/api/forecast/centers/{cid}/report?service_level=95").json()
    with_so = {it["item_code"] for it in rep["risks"] + rep["orders"] if it["stockout_week"]}
    danger = len(rep["risks"])
    assert len(with_so) > danger            # サンプルでは発注表にも欠品予定がある
    assert rep["stockout_items"] == len(with_so)
    h0 = rep["headline"][0]
    assert f"13週のうちに欠品の予定がある品目が{len(with_so)}つあります" in h0
    assert f"うち{danger}つは今すぐ手を打たないと間に合いません" in h0
    run = client.post(f"/api/forecast/centers/{cid}/run", json={}).json()
    assert run["stockout_items"] == sum(1 for i in run["items"] if i["stockout_week"])


def test_tp_bh8_04b_only_order_stockouts():
    # 欠品予定はあるがリードタイムに間に合う（danger なし）→「ありません」と言わない
    s = _flat_series("A1", n=20, q=10.0)
    run = fe.run_forecast({"A1": s}, {"A1": fe.ItemParams(on_hand=60, lead_time_weeks=1)}, service_level=95)
    it = run.items[0]
    assert it.plan.status == "order" and it.plan.stockout_week_index is not None
    rep = fe.build_report(run, center_name="架空DC", client_name=None, service_level=95)
    assert rep["headline"][0].startswith("13週のうちに欠品の予定がある品目が1つあります")
    assert "ありません" not in rep["headline"][0]


# --------------------------------------------------------------------------
# TP-BH8-05: 欠品週（出荷0）を「0の週」に数え、まとめ出荷の山が抑えられない
# --------------------------------------------------------------------------
def _bh8_05_series(stockout_qty: float):
    n = 20
    so_idx = set(range(2, 15, 2))
    qty = [10.0] * n
    for i in so_idx:
        qty[i] = stockout_qty
    qty[16] = 100.0
    weeks = [date(2026, 3, 2) + timedelta(weeks=i) for i in range(n)]
    return fe.ItemSeries(item_code="X", item_name="X", uom="PC", weeks=weeks, qty=qty,
                         stockout=[i in so_idx for i in range(n)])


def test_tp_bh8_05_stockout_weeks_do_not_count_as_zero_weeks():
    c = fe.clean(_bh8_05_series(0.0))
    assert c.capped == 1 and c.values[16] == 20.0
    # 欠品週の qty を10にした場合と同じ結果になる
    c2 = fe.clean(_bh8_05_series(10.0))
    assert (c2.capped, c2.values[16]) == (c.capped, c.values[16])
    it = fe.forecast_item(_bh8_05_series(0.0), fe.ItemParams(on_hand=100))
    assert it.method == "ma8"
    assert it.forecast[0] == pytest.approx(11.25)
    assert it.plan.order_qty == 0


def test_tp_bh8_05b_real_zero_weeks_still_sparse():
    # 欠品でない本当の0の週が3割を超える品目は、今までどおり山を抑えない
    qty = [10.0, 0.0] * 8 + [10.0, 10.0, 100.0, 10.0]
    weeks = [date(2026, 3, 2) + timedelta(weeks=i) for i in range(len(qty))]
    c = fe.clean(fe.ItemSeries(item_code="Y", item_name="Y", uom="PC", weeks=weeks, qty=qty))
    assert c.capped == 0 and c.values[18] == 100.0


# --------------------------------------------------------------------------
# TP-BH8-06: 80% 予測区間の幅が表示する週数で変わる
# --------------------------------------------------------------------------
def test_tp_bh8_06_interval_does_not_depend_on_horizon():
    qty = [115.0 if i % 3 == 0 else 93.0 for i in range(40)]
    weeks = [date(2026, 3, 30) + timedelta(weeks=i) for i in range(40)]
    s = fe.ItemSeries(item_code="Z", item_name="Z", uom="PC", weeks=weeks, qty=qty)
    a = fe.forecast_item(s, horizon=13)
    b = fe.forecast_item(s, horizon=26)
    assert a.sigma == b.sigma and a.method == b.method
    for h in range(13):
        assert a.forecast_weeks[h] == b.forecast_weeks[h]
        assert a.forecast[h] == b.forecast[h]
        assert (a.lo80[h], a.hi80[h]) == (b.lo80[h], b.hi80[h])
    # 先の週ほど幅は広がる（√(1 + h/B)）
    widths = [hi - lo for lo, hi in zip(b.lo80, b.hi80)]
    assert widths == sorted(widths)


def test_tp_bh8_06b_default_interval_unchanged():
    # 既定（H=B=13）は今までと同じ値: f ∓ 1.2816·σ·√(1 + h/13)
    qty = [115.0 if i % 3 == 0 else 93.0 for i in range(40)]
    weeks = [date(2026, 3, 30) + timedelta(weeks=i) for i in range(40)]
    it = fe.forecast_item(fe.ItemSeries(item_code="Z", item_name="Z", uom="PC", weeks=weeks, qty=qty))
    import math
    for h in (0, 6, 12):
        w = fe.Z_80 * it.sigma * math.sqrt(1 + h / 13)
        assert it.hi80[h] == pytest.approx(it.forecast[h] + w, abs=0.02)


# --------------------------------------------------------------------------
# TP-BH8-07: 相対精度を小さくすると OverflowError で 500・INTEGER に入らない必要観測数
# --------------------------------------------------------------------------
@pytest.mark.parametrize("rp", [1e-200, 1e-6, 0.0009])
def test_tp_bh8_07_tiny_rel_precision_is_422(client, rp):
    cid = _make_center(client)
    a = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "x", "code": "PICK-CASE", "net_sec": 10}).json()
    client.raise_server_exceptions = False
    r = client.post(f"/api/ops/activities/{a['id']}/observations",
                    json={"samples_sec": [10, 20, 30], "rel_precision": rp, "apply": True})
    assert r.status_code == 422, r.text
    got = client.get(f"/api/ops/centers/{cid}/activities").json()[0]
    assert got["required_n"] is None


def test_tp_bh8_07b_engine_caps_required_n():
    o = st.observe([10, 20, 30], rel_precision=1e-200)
    assert o is not None and o.required_n == st.REQUIRED_N_MAX and o.sufficient is False
    o = st.observe([10, 20, 30], rel_precision=1e-6)
    assert o.required_n == st.REQUIRED_N_MAX < 2**31 - 1
    # 下限ちょうど（0.001）は通り、計算はふつう
    o = st.observe([10, 20, 30], rel_precision=0.001)
    assert o.required_n < st.REQUIRED_N_MAX


def test_tp_bh8_07c_lower_bound_ok(client):
    cid = _make_center(client)
    a = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "x", "code": "PICK-CASE", "net_sec": 10}).json()
    r = client.post(f"/api/ops/activities/{a['id']}/observations",
                    json={"samples_sec": [10, 20, 30], "rel_precision": 0.001, "apply": True})
    assert r.status_code == 200, r.text
    assert r.json()["required_n"] == 960400


# --------------------------------------------------------------------------
# TP-BH8-08: 文字に NUL（\x00）があると、本番 Postgres では取込が 500
# --------------------------------------------------------------------------
def _like_postgres(client):
    """psycopg2 と同じく、文字の中に NUL がある値を DB に送ったら ValueError にする。"""
    engine = client.SessionLocal.kw["bind"]

    def _has_nul(v) -> bool:
        if isinstance(v, str):
            return "\x00" in v
        if isinstance(v, (list, tuple)):
            return any(_has_nul(x) for x in v)
        if isinstance(v, dict):
            return any(_has_nul(x) for x in v.values()) or any(_has_nul(k) for k in v)
        return False

    def check(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        if _has_nul(parameters):
            raise ValueError("A string literal cannot contain NUL (0x00) characters.")

    event.listen(engine, "before_cursor_execute", check)
    client.raise_server_exceptions = False
    return lambda: event.remove(engine, "before_cursor_execute", check)


def test_tp_bh8_08_learner_csv_with_nul(client):
    undo = _like_postgres(client)
    try:
        csv = "氏名,班\n山田\x00太郎,A班\x00\x00\n".encode("utf-8")
        r = client.post("/api/learning/learners/import", files={"file": ("r.csv", csv, "text/csv")})
        assert r.status_code in (200, 201), r.text
        names = [(x["name"], x["team"]) for x in client.get("/api/learning/learners").json()]
        assert names == [("山田太郎", "A班")]
        r = client.post("/api/learning/learners", json={"name": "佐藤\x00花子", "team": "B\x00班"})
        assert r.status_code == 201, r.text
        assert (r.json()["name"], r.json()["team"]) == ("佐藤花子", "B班")
    finally:
        undo()


def test_tp_bh8_08b_inventory_and_item_master_with_nul(client):
    cid = _make_center(client)
    undo = _like_postgres(client)
    try:
        inv = "在庫日,商品コード,在庫数\n2026-10-19,A1\x00\x00,10\n".encode("utf-8")
        r = client.post(f"/api/forecast/centers/{cid}/inventory", files={"file": ("i.csv", inv, "text/csv")})
        assert r.status_code == 201, r.text
        rows = client.get(f"/api/forecast/centers/{cid}/inventory").json()
        assert [x["item_code"] for x in rows] == ["A1"]
        m = "商品コード,品名,区分\nSKU1,お茶\x00,飲料\x00\n".encode("utf-8")
        r = client.post(f"/api/ops/centers/{cid}/items/upload", files={"file": ("m.csv", m, "text/csv")})
        assert r.status_code in (200, 201), r.text
        items = client.get(f"/api/ops/centers/{cid}/items").json()
        assert any(i["item_code"] == "SKU1" for i in items)
    finally:
        undo()


def test_tp_bh8_08c_json_text_with_nul_is_cleaned_before_db(client):
    undo = _like_postgres(client)
    try:
        r = client.post("/api/ops/centers", json={"name": "新\x00越谷DC", "hourly_rate_jpy": 1200})
        assert r.status_code == 201, r.text
        assert r.json()["name"] == "新越谷DC"
        cid = r.json()["id"]
        r = client.post(f"/api/ops/centers/{cid}/activities", json={"name": "ピッ\x00ク", "net_sec": 5})
        assert r.status_code == 201 and r.json()["name"] == "ピック"
    finally:
        undo()
