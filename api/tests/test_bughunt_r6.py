"""バグ報告 第6回（TP-BH6）の再現テスト。docs/TEST_PLAN.md §19。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目はすべて架空。
外部 API（Anthropic・Google）は呼ばない。
"""
from __future__ import annotations

import random
from datetime import date

import pytest

from app.engines import forecast as fe
from app.engines import quote as qe
from app.engines import slotting as se

from tests.helpers import _make_center

TODAY = date(2026, 10, 26)


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router
    from app.engines import ship_dates

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)
    monkeypatch.setattr(ship_dates, "today_jst", lambda: TODAY)


# --------------------------------------------------------------------------
# TP-BH6-03: 見積内訳書で入れていない費目（配送費0・保管なし）に ±0.01 円が出る
# --------------------------------------------------------------------------
def _doc(rate, occ, qty, storage_units, storage_price, shipping, sga, margin):
    line = qe.PricedLine(code="PACK", label="包装", occurrences=occ, unit_rate_jpy=rate)
    res = qe.compute_quote([line], monthly_qty=qty, storage_units=storage_units,
                           storage_unit_price_jpy=storage_price, shipping_jpy_per_unit=shipping,
                           sga_pct=sga, margin_pct=margin)
    fields = {
        "monthly_qty": qty, "storage_units": storage_units, "storage_unit_price_jpy": storage_price,
        "shipping_jpy_per_unit": shipping, "sga_pct": sga, "margin_pct": margin,
        "per_unit_cost_jpy": res.per_unit_cost_jpy, "per_unit_price_jpy": res.per_unit_price_jpy,
        "total_jpy": res.total_jpy,
    }
    lines = [{"code": "PACK", "label": "包装", "occurrences": occ, "unit_rate_jpy": rate,
              "planned_sec": 0, "amount_jpy": line.amount_jpy}]
    return qe.build_document(fields, lines)["shown"]


def test_tp_bh6_03_zero_shipping_is_not_minus_one_sen():
    s = _doc(10.015, 1.0, 100, 10, 1000.5, 0, 0.10, 0.10)
    assert s["shipping"] == 0.0
    # 修正 O4: 銭の表示を四捨五入にそろえ、作業 10.015 → 10.02・原価 110.065 → 110.07。保管は 100.05（実額どおり）
    assert s["storage"] == 100.05
    assert round(s["work"] + s["storage"] + s["shipping"], 2) == s["cost"]


def test_tp_bh6_03b_no_storage_is_not_plus_one_sen():
    s = _doc(10.155, 3.0, 7, 0, 0, 12.5, 0.0, 0.15)
    assert s["storage"] == 0.0
    assert s["sga"] == 0.0
    assert round(s["work"] + s["storage"] + s["shipping"], 2) == s["cost"]


def test_tp_bh6_03c_random_zero_rows_stay_zero_and_nothing_negative():
    rng = random.Random(6)
    bad = []
    for _ in range(20000):
        rate = round(rng.uniform(1, 30), 3)
        occ = rng.choice([1.0, 2.0, 3.0, 0.5])
        qty = rng.randint(1, 500)
        su = rng.choice([0, 0, rng.randint(1, 50)])
        sp = rng.choice([0, round(rng.uniform(100, 3000), 2)]) if su else 0
        sh = rng.choice([0, 0, round(rng.uniform(1, 50), 2)])
        sga = rng.choice([0.0, 0.05, 0.1, 0.125])
        mg = rng.choice([0.0, 0.1, 0.15, 0.075])
        s = _doc(rate, occ, qty, su, sp, sh, sga, mg)
        vals = [s["storage"], s["shipping"], s["sga"], s["margin"]]
        if any(v < 0 for v in vals):
            bad.append(("neg", s))
        if (su * sp == 0 and s["storage"] != 0) or (sh == 0 and s["shipping"] != 0) \
                or (sga == 0 and s["sga"] != 0) or (mg == 0 and s["margin"] != 0):
            bad.append(("zero", s))
    assert bad == []


def test_tp_bh6_03d_allocate_rounded_never_touches_zero_rows():
    assert qe.allocate_rounded([100.05, 0.0], 100.04, 2) == [100.04, 0.0]
    assert qe.allocate_rounded([0.0, 12.5], 12.51, 2) == [0.0, 12.51]
    # 値0の行しかないときは、引いてマイナスにしない
    assert qe.allocate_rounded([0.0, 0.0], -0.01, 2) == [0.0, 0.0]


# --------------------------------------------------------------------------
# TP-BH6-05: 需要予測の ABC で累積ちょうど70%（90%）の品目が誤差で B（C）に落ちる
# --------------------------------------------------------------------------
def _series(qtys: dict) -> dict:
    wk = [date(2026, 10, 5)]
    return {c: fe.ItemSeries(item_code=c, item_name=None, uom="PC", weeks=list(wk), qty=[float(q)])
            for c, q in qtys.items()}


def test_tp_bh6_05_exact_70pct_stays_a_whatever_common_price():
    s = _series({"P1": 73, "P2": 60, "P3": 39, "P4": 13, "P5": 3, "P6": 2})
    base = fe.abc_ranks(s)
    assert base["P2"] == "A"
    for price in (19.9, 20.0, 0.1, 3.3, 7.77, 123.45):
        assert fe.abc_ranks(s, {c: price for c in s}) == base, price


def test_tp_bh6_05b_exact_90pct_stays_b_whatever_common_price():
    # 16 + 11 = 27 は 30 のちょうど90%。単価 1.1 円だと浮動小数の誤差で 0.9 を少し超える
    s = _series({"Q1": 16, "Q2": 11, "Q3": 3})
    base = fe.abc_ranks(s)
    assert base == {"Q1": "A", "Q2": "B", "Q3": "C"}
    for k in range(1, 400):
        price = k / 10
        assert fe.abc_ranks(s, {c: price for c in s}) == base, price


# --------------------------------------------------------------------------
# TP-BH6-06: 棚最適化で期間の端を出荷データの外まで指定すると、集計日数が水増しされる
# --------------------------------------------------------------------------
SEPT = [{"ship_date": f"2026-09-{d:02d}", "item_code": "X", "qty": 1} for d in range(1, 31)]


@pytest.mark.parametrize("dfrom,dto", [
    (None, None), ("2026-01-01", None), (None, "2026-12-31"), (None, "9999-12-31"),
    ("2026-01-01", "9999-12-31"), ("2026-09-01", "2026-09-30"),
])
def test_tp_bh6_06_period_days_is_overlap_with_shipping_span(dfrom, dto):
    assert se.period_days_of(SEPT, dfrom, dto, today=TODAY) == 30


def test_tp_bh6_06b_period_days_inside_span_uses_the_window():
    # 期間が出荷の期間の内側なら、指定どおり（出荷が無い日も含めて数える）
    assert se.period_days_of(SEPT, "2026-09-11", "2026-09-20", today=TODAY) == 10
    # 絞った明細だけを渡しても、実際に出荷がある期間は span_records で決める
    part = [r for r in SEPT if "2026-09-11" <= r["ship_date"] <= "2026-09-15"]
    assert se.period_days_of(part, "2026-09-11", "2026-09-20", today=TODAY, span_records=SEPT) == 10
    # 出荷日が読めないときも、まだ来ていない日は数えない（今日 10/26 ＋14日 = 11/09 まで）
    assert se.period_days_of([], "2026-11-01", "9999-12-31", today=TODAY) == 9


def test_tp_bh6_06c_slotting_api_with_wide_period_keeps_days_and_recommendation(client):
    cid = _make_center(client)
    for i in range(10):
        r = client.post(f"/api/ops/centers/{cid}/locations",
                        json={"code": f"L{i}", "io_distance": 1 + 5 * i})
        assert r.status_code == 201, r.text
    head = "伝票番号,出荷日,店舗コード,商品コード,商品名,数量,荷姿,ロケーション\n"
    rows = []
    for d in range(1, 29):
        for k in range(10):
            rows.append(f"H{d}-{k},2026-07-{d:02d},S1,HOT,売れ筋,1,PC,L9\n")
        rows.append(f"C{d},2026-07-{d:02d},S1,COLD,定番,1,PC,L0\n")
    up = client.post(f"/api/ops/centers/{cid}/wms-imports",
                     files={"file": ("s.csv", (head + "".join(rows)).encode("utf-8"), "text/csv")})
    assert up.status_code == 201, up.text
    base = client.post(f"/api/ops/centers/{cid}/slotting", json={}).json()
    assert base["period_days"] == 28
    for body in ({"date_from": "2026-01-01"}, {"date_to": "2026-12-31"},
                 {"date_from": "2026-01-01", "date_to": "2026-12-31"}):
        s = client.post(f"/api/ops/centers/{cid}/slotting", json=body)
        assert s.status_code == 200, s.text
        got = s.json()
        assert got["period_days"] == 28, body
        assert [m["item_code"] for m in got["recommended_moves"]] == \
            [m["item_code"] for m in base["recommended_moves"]]
        assert "HOT" in [m["item_code"] for m in got["recommended_moves"]]


# --------------------------------------------------------------------------
# TP-BH6-07: 見積に大きな値・Infinity を入れると inf のまま保存され、見積履歴が 500 になる
# --------------------------------------------------------------------------
_Q = {"monthly_qty": 1000, "pack_mix": {"case": 1.0}}


@pytest.mark.parametrize("raw", [
    '{"monthly_qty":1000,"storage_units":1e200,"storage_unit_price_jpy":1e200,"pack_mix":{"case":1.0}}',
    '{"monthly_qty":Infinity,"pack_mix":{"case":1.0}}',
    '{"monthly_qty":NaN,"pack_mix":{"case":1.0}}',
    '{"monthly_qty":1000,"shipping_jpy_per_unit":1e300,"pack_mix":{"case":1.0}}',
    '{"monthly_qty":1000,"cargo_value_per_unit_jpy":Infinity,"pack_mix":{"case":1.0}}',
    '{"monthly_qty":1000,"sga_pct":NaN,"pack_mix":{"case":1.0}}',
])
def test_tp_bh6_07_quote_rejects_huge_or_non_finite_inputs(client, raw):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/quotes", content=raw,
                    headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    g = client.get(f"/api/ops/centers/{cid}/quotes")
    assert g.status_code == 200 and g.json() == []


def test_tp_bh6_07b_quote_with_upper_limits_is_finite_and_listed(client):
    cid = _make_center(client)
    body = {**_Q, "monthly_qty": 1e9, "storage_units": 1e7, "storage_unit_price_jpy": 1e9,
            "shipping_jpy_per_unit": 1e9, "cargo_value_per_unit_jpy": 1e9}
    r = client.post(f"/api/ops/centers/{cid}/quotes", json=body)
    assert r.status_code == 201, r.text
    g = client.get(f"/api/ops/centers/{cid}/quotes")
    assert g.status_code == 200 and len(g.json()) == 1


def test_tp_bh6_07c_non_finite_total_is_400_and_not_saved(client, monkeypatch):
    import dataclasses

    import app.routers.ops as ops_router

    real = ops_router.quote_engine.compute_quote

    def fake(*a, **k):
        return dataclasses.replace(real(*a, **k), total_jpy=float("inf"))

    monkeypatch.setattr(ops_router.quote_engine, "compute_quote", fake)
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/quotes", json=_Q)
    assert r.status_code == 400, r.text
    assert "大きすぎ" in r.json()["detail"]
    g = client.get(f"/api/ops/centers/{cid}/quotes")
    assert g.status_code == 200 and g.json() == []


# --------------------------------------------------------------------------
# TP-BH6-04: 荷主向けレポートが上位200品目だけで作られ、下の品目の欠品のおそれが抜ける
# --------------------------------------------------------------------------
@pytest.fixture
def _fc_today(monkeypatch):
    import app.routers.forecast as fr

    monkeypatch.setattr(fr, "_today", lambda: TODAY)


def _ship_csv(items: dict, weeks: int = 12, start: date = date(2026, 7, 6)) -> bytes:
    from datetime import timedelta

    lines = ["伝票番号,出荷日,商品コード,商品名,数量,荷姿"]
    for t in range(weeks):
        ymd = (start + timedelta(weeks=t)).strftime("%Y%m%d")
        for code, q in items.items():
            lines.append(f"D{t}-{code},{ymd},{code},品目{code}（架空）,{q},バラ")
    return ("\n".join(lines) + "\n").encode("utf-8")


def test_tp_bh6_04_report_covers_items_below_top_200(client, _fc_today):
    cid = _make_center(client, name="多品目センター")
    items = {f"T{i:03d}": 100 for i in range(200)}
    items.update({f"U{i:02d}": 1 for i in range(50)})          # 201位以下（出荷数が少ない）
    up = client.post(f"/api/ops/centers/{cid}/wms-imports",
                     files={"file": ("s.csv", _ship_csv(items), "text/csv")})
    assert up.status_code == 201, up.text
    for code in items:
        on_hand = 0 if code == "U49" else 100000
        r = client.put(f"/api/forecast/centers/{cid}/items/{code}", json={"on_hand": on_hand})
        assert r.status_code == 200, r.text
    rep = client.get(f"/api/forecast/centers/{cid}/report")
    assert rep.status_code == 200, rep.text
    body = rep.json()
    assert body["item_count"] == 250
    assert body["truncated_items"] == 0
    assert "U49" in [it["item_code"] for it in body["risks"]]
    assert "欠品のおそれがある品目はありません" not in body["headline"][0]


def test_tp_bh6_04b_report_says_when_items_were_cut():
    from datetime import timedelta

    wk = [date(2026, 7, 6) + timedelta(weeks=i) for i in range(12)]
    series = {c: fe.ItemSeries(item_code=c, item_name=None, uom="PC", weeks=list(wk), qty=[float(q)] * 12)
              for c, q in (("A", 100), ("B", 50), ("C", 1))}
    run = fe.run_forecast(series, {c: fe.ItemParams(on_hand=1e6) for c in series}, max_items=2)
    assert run.truncated_items == 1
    rep = fe.build_report(run, center_name="X", client_name=None, service_level=95)
    assert rep["truncated_items"] == 1
    assert any("残りの 1 品目" in n for n in rep["notes"])
    assert "出荷数の多い 2 品目のうち" in rep["headline"][0]
    assert any("出荷数の多い 2 品目のうち" in h for h in rep["headline"] if "人員" in h)


# --------------------------------------------------------------------------
# TP-BH6-08: 在庫 CSV に先の日付（2062-10-20）の行があると、手持ち在庫がずっとその値になる
# --------------------------------------------------------------------------
def _inv(client, cid, csv: str):
    return client.post(f"/api/forecast/centers/{cid}/inventory",
                       files={"file": ("inv.csv", csv.encode("utf-8"), "text/csv")})


def test_tp_bh6_08_future_inventory_row_is_skipped_on_import(client, _fc_today):
    cid = _make_center(client)
    assert client.post(f"/api/ops/centers/{cid}/wms-imports",
                       files={"file": ("s.csv", _ship_csv({"SKU1": 10}), "text/csv")}).status_code == 201
    r = _inv(client, cid, "日付,商品コード,在庫数\n2026-10-20,SKU1,500\n2062-10-20,SKU1,0\n1900-01-01,SKU1,7\n")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["imported"] == 1 and body["skipped"] == 2
    reasons = [s["reason"] for s in body["skipped_rows"]]
    assert any("先すぎます" in x for x in reasons) and any("古すぎます" in x for x in reasons)
    assert _inv(client, cid, "日付,商品コード,在庫数\n2026-10-25,SKU1,800\n").status_code == 201
    assert client.put(f"/api/forecast/centers/{cid}/items/SKU1", json={}).status_code == 200
    it = next(i for i in client.get(f"/api/forecast/centers/{cid}/items").json() if i["item_code"] == "SKU1")
    assert it["on_hand"] == 800.0
    assert it["latest_inventory_date"] == "2026-10-25"


def test_tp_bh6_08b_already_saved_future_row_is_not_used_as_latest(client, _fc_today):
    """対策より前に保存された 2062 年の行が DB に残っていても、最新の在庫に使わない。"""
    import uuid as _uuid

    from app.db import InventorySnapshot

    cid = _make_center(client)
    assert client.post(f"/api/ops/centers/{cid}/wms-imports",
                       files={"file": ("s.csv", _ship_csv({"SKU1": 10}), "text/csv")}).status_code == 201
    assert _inv(client, cid, "日付,商品コード,在庫数\n2026-10-25,SKU1,800\n").status_code == 201
    with client.SessionLocal() as db:
        db.add(InventorySnapshot(center_id=_uuid.UUID(cid), item_code="SKU1", date="2062-10-20",
                                 on_hand=0.0, stockout=False, source="csv"))
        db.commit()
    assert client.put(f"/api/forecast/centers/{cid}/items/SKU1", json={}).status_code == 200
    it = next(i for i in client.get(f"/api/forecast/centers/{cid}/items").json() if i["item_code"] == "SKU1")
    assert it["on_hand"] == 800.0
    assert it["latest_inventory_date"] == "2026-10-25"


def test_tp_bh6_08c_normalize_inventory_rows_bounds():
    rows = [{"d": "2026-11-09", "c": "A", "q": "1"}, {"d": "2026-11-10", "c": "A", "q": "2"},
            {"d": "1990-01-01", "c": "B", "q": "3"}, {"d": "1989-12-31", "c": "B", "q": "4"}]
    good, skipped = fe.normalize_inventory_rows(
        rows, {"date": "d", "item_code": "c", "on_hand": "q", "stockout": None}, today=TODAY)
    assert sorted(g["date"] for g in good) == ["1990-01-01", "2026-11-09"]
    assert [s["row"] for s in skipped] == [3, 5]
