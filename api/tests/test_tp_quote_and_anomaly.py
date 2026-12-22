"""テストプラン TP-QT（見積内訳書の合計一致）と TP-AN（異常検知 ±2σ の境界）。docs/TEST_PLAN.md §6・§7。

TP-QT: 条件の組み合わせを変えて見積を作り、内訳書の
  Σ明細の1個あたり金額 = 作業原価、Σ明細の月額 = 作業原価×月の出荷数、
  原価 = 作業 + 保管 + 配送、見積単価 = 原価 + 販管費 + 利益、総額 = 単価×月の出荷数
が1円未満の誤差で一致し、見積の応答（QuoteOut）とも一致することを確かめる。
TP-AN: ちょうど 2σ は外れにしない（> で判定）、2σ をわずかに超えると外れ、を作った系列で確かめる。
数値はすべて架空。
"""
from __future__ import annotations

import itertools

import pytest

from app.engines import dashboard as dash
from app.engines import quote as quote_engine

from tests.helpers import _make_center


# --------------------------------------------------------------------------
# TP-QT: 見積内訳書の合計一致
# --------------------------------------------------------------------------
def _center_with_master(client) -> str:
    cid = _make_center(client, name="見積テスト（架空）", rate=1100)
    for kind, amt, basis in [("labor", 300000, "time"), ("overhead", 90000, "time"),
                             ("space", 60000, "time")]:
        r = client.post(f"/api/ops/centers/{cid}/cost-pools",
                        json={"kind": kind, "name": kind, "amount_jpy": amt, "alloc_basis": basis})
        assert r.status_code == 201, r.text
    for code, sec in [("PICK-PALLET", 90), ("PICK-CASE", 20), ("PICK-PIECE", 8), ("SPLIT", 15),
                      ("WRAP", 45), ("INSERT", 6), ("INSPECT", 5), ("PACK", 30)]:
        r = client.post(f"/api/ops/centers/{cid}/activities",
                        json={"name": code, "code": code, "std_sec": sec, "material_cost_jpy": 3})
        assert r.status_code == 201, r.text
    return cid


MIXES = [{"case": 1.0}, {"pallet": 0.2, "case": 0.5, "piece": 0.3}, {"piece": 1.0},
         {"pallet": 0.333, "case": 0.333, "piece": 0.334}]
OPTIONS = list(itertools.product([False, True], [0, 3], ["none", "sample", "all"], [0, 5]))


@pytest.mark.parametrize("mix", MIXES, ids=["case", "mixed", "piece", "thirds"])
@pytest.mark.parametrize("wrap, insert, inspect, split", OPTIONS[::3])
def test_tp_qt_01_document_totals_match(client, mix, wrap, insert, inspect, split):
    cid = _center_with_master(client)
    body = {"customer": "架空商店", "pack_mix": mix, "wrap": wrap, "insert_count": insert,
            "inspect": inspect, "split_unit": split, "pack": True, "monthly_qty": 3333,
            "storage_units": 7, "storage_unit_price_jpy": 4321, "shipping_jpy_per_unit": 123.45,
            "sga_pct": 0.12, "margin_pct": 0.08, "cargo_value_per_unit_jpy": 8000}
    r = client.post(f"/api/ops/centers/{cid}/quotes", json=body)
    assert r.status_code == 201, r.text
    q = r.json()
    d = client.get(f"/api/ops/quotes/{q['id']}/document").json()
    qty = 3333
    lines = d["lines"]
    assert [l["line_no"] for l in lines] == list(range(1, len(lines) + 1))
    assert sum(l["amount_per_unit_jpy"] for l in lines) == pytest.approx(d["work_cost_per_unit_jpy"], abs=0.01)
    assert sum(l["monthly_amount_jpy"] for l in lines) == pytest.approx(d["work_cost_per_unit_jpy"] * qty, abs=1.0)
    for l in lines:
        assert l["amount_per_unit_jpy"] == pytest.approx(l["occurrences_per_unit"] * l["unit_rate_jpy"], abs=0.01)
        assert l["monthly_occurrences"] == pytest.approx(l["occurrences_per_unit"] * qty, abs=0.01)
    assert d["monthly_storage_jpy"] == pytest.approx(7 * 4321)
    assert d["storage_per_unit_jpy"] == pytest.approx(7 * 4321 / qty, abs=1e-3)
    assert d["monthly_shipping_jpy"] == pytest.approx(123.45 * qty, abs=0.01)
    cost = d["work_cost_per_unit_jpy"] + d["storage_per_unit_jpy"] + d["shipping_per_unit_jpy"]
    assert d["per_unit_cost_jpy"] == pytest.approx(cost, abs=0.01)
    assert d["sga_amount_per_unit_jpy"] == pytest.approx(d["per_unit_cost_jpy"] * 0.12, abs=0.01)
    assert d["margin_amount_per_unit_jpy"] == pytest.approx(d["per_unit_cost_jpy"] * 0.08, abs=0.01)
    price = d["per_unit_cost_jpy"] + d["sga_amount_per_unit_jpy"] + d["margin_amount_per_unit_jpy"]
    assert d["per_unit_price_jpy"] == pytest.approx(price, abs=0.01)
    # 修正 O4: 月の総額 = 見積単価を銭まで四捨五入 × 数量、円未満を四捨五入
    assert d["total_jpy"] == quote_engine.monthly_total_jpy(d["per_unit_price_jpy"], qty) == d["shown"]["total"]
    # 見積の応答・再取得と1円もずれない
    assert d["per_unit_price_jpy"] == q["per_unit_price_jpy"] and d["total_jpy"] == q["total_jpy"]
    got = client.get(f"/api/ops/quotes/{q['id']}").json()
    assert got["total_jpy"] == q["total_jpy"] and got["lines"] == q["lines"]
    assert d["cost_ratio"] == pytest.approx(d["per_unit_price_jpy"] / 8000, abs=1e-4)
    assert d["cost_ratio_band"] == quote_engine.cost_ratio_band(d["cost_ratio"])


@pytest.mark.parametrize("mix, status", [
    ({"case": 0.98}, 400), ({"case": 0.99}, 201), ({"case": 0.51, "piece": 0.5}, 201), ({"case": 1.0}, 201), ({"case": 1.01}, 422),
    ({"case": 0.5, "piece": 0.52}, 400), ({}, 400),
])
def test_tp_qt_02_pack_mix_tolerance(client, mix, status):
    cid = _center_with_master(client)
    r = client.post(f"/api/ops/centers/{cid}/quotes", json={"pack_mix": mix, "monthly_qty": 10})
    assert r.status_code == status, r.text
    if status == 400:
        assert "100%" in r.json()["detail"]


@pytest.mark.parametrize("field, value", [
    ("sga_pct", 1.01), ("margin_pct", -0.1), ("split_unit", 1001), ("insert_count", 51),
    ("monthly_qty", -1), ("inspect", "some"), ("customer", "x" * 201),
])
def test_tp_qt_03_out_of_range_is_422(client, field, value):
    cid = _center_with_master(client)
    r = client.post(f"/api/ops/centers/{cid}/quotes",
                    json={"pack_mix": {"case": 1.0}, "monthly_qty": 10, field: value})
    assert r.status_code == 422


def test_tp_qt_04_no_activities_all_codes_missing_but_totals_hold(client):
    cid = _make_center(client)
    q = client.post(f"/api/ops/centers/{cid}/quotes",
                    json={"pack_mix": {"case": 1.0}, "monthly_qty": 100, "wrap": True,
                          "shipping_jpy_per_unit": 50}).json()
    d = client.get(f"/api/ops/quotes/{q['id']}/document").json()
    assert "PICK-CASE" in q["missing_codes"] and "WRAP" in q["missing_codes"]
    assert d["work_cost_per_unit_jpy"] == 0 and d["per_unit_cost_jpy"] == 50
    assert d["cost_ratio_band"] is None and "未入力" in d["cost_ratio_message"]


def test_tp_qt_05_build_document_engine_sum_consistency():
    lines = [{"code": "A", "label": "A", "occurrences": 1.0, "unit_rate_jpy": 12.3456, "planned_sec": 20,
              "amount_jpy": 12.3456},
             {"code": "B", "label": "B", "occurrences": 0.3, "unit_rate_jpy": 40.0, "planned_sec": 13.5,
              "amount_jpy": 12.0}]
    d = quote_engine.build_document({"monthly_qty": 777, "storage_units": 3, "storage_unit_price_jpy": 1000,
                                     "shipping_jpy_per_unit": 10, "sga_pct": 0.1, "margin_pct": 0.1}, lines)
    assert d["work_cost_per_unit_jpy"] == pytest.approx(24.3456)
    assert d["per_unit_cost_jpy"] == pytest.approx(24.3456 + 3000 / 777 + 10, abs=1e-3)
    assert d["total_jpy"] == quote_engine.monthly_total_jpy(d["per_unit_price_jpy"], 777)  # 修正 O4


# --------------------------------------------------------------------------
# TP-AN: 異常検知 ±2σ の境界
# --------------------------------------------------------------------------
def _days_with_cpu(values):
    """単位原価 = cost/qty。qty=100 で cost = 値×100。生産性は全日同じ（σ=0）。"""
    return [{"date": f"2026-07-{i + 1:02d}", "qty": 100, "sec": 3600, "cost": v * 100}
            for i, v in enumerate(values)]


def _symmetric(n_zero_days: int, d: float = 2.0, base: float = 10.0):
    """base が n 日、base+d と base−d が1日ずつ。外れ側の z = √((n+1)/2)。"""
    return [base] * n_zero_days + [base + d, base - d]


def test_tp_an_01_exactly_two_sigma_is_not_anomaly():
    # 7日 + 2日 → 標本σ = d·√(2/8) = 1.0、z = 2.0 ちょうど
    out = dash.build_dashboard(_days_with_cpu(_symmetric(7)), k_sigma=2.0)
    st = out["stats"]["cost_per_unit_jpy"]
    assert (st["mean"], st["sd"], st["upper"], st["lower"]) == (10.0, 1.0, 12.0, 8.0)
    assert out["anomaly_days"] == []
    assert all(day["anomalies"] == [] for day in out["days"])


def test_tp_an_02_just_over_two_sigma_is_anomaly_high_bad_low_info():
    # 8日 + 2日 → z = √4.5 ≈ 2.12
    out = dash.build_dashboard(_days_with_cpu(_symmetric(8)), k_sigma=2.0)
    by = {d["date"]: d for d in out["days"]}
    high = by["2026-07-09"]["anomalies"][0]
    low = by["2026-07-10"]["anomalies"][0]
    assert high["direction"] == "high" and high["bad"] is True and high["z"] == pytest.approx(2.12, abs=0.01)
    assert low["direction"] == "low" and low["bad"] is False
    assert out["anomaly_days"] == ["2026-07-09"]


def test_tp_an_03_just_under_two_sigma_is_not_anomaly():
    # 6日 + 2日 → z = √3.5 ≈ 1.87
    out = dash.build_dashboard(_days_with_cpu(_symmetric(6)), k_sigma=2.0)
    assert out["anomaly_days"] == [] and all(d["anomalies"] == [] for d in out["days"])
    # 同じ系列でも k=1.5 なら外れ
    out = dash.build_dashboard(_days_with_cpu(_symmetric(6)), k_sigma=1.5)
    assert out["anomaly_days"] == ["2026-07-07"]


@pytest.mark.parametrize("k", [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 5.0])
def test_tp_an_04_every_flag_matches_z_over_k(k):
    """どの k でも「|z| > k の日だけ」に印が付く（独立に計算した z と突き合わせ）。"""
    import statistics

    vals = [10, 11, 9, 10, 12, 8, 10, 25, 10, 9, 11, 3]
    out = dash.build_dashboard(_days_with_cpu(vals), k_sigma=k)
    m, s = statistics.mean(vals), statistics.stdev(vals)
    for day, v in zip(out["days"], vals):
        flagged = any(a["metric"] == "cost_per_unit_jpy" for a in day["anomalies"])
        assert flagged == (abs(v - m) > k * s + 1e-9), (k, v)


def test_tp_an_05_productivity_two_sigma_boundary():
    # 生産性 100±… 単位原価は一定。秒を変えて生産性 = 100×3600/sec
    prods = [100.0] * 8 + [110.0, 90.0]
    days = [{"date": f"2026-07-{i + 1:02d}", "qty": 100, "sec": 3600 * 100 / p, "cost": 1000}
            for i, p in enumerate(prods)]
    out = dash.build_dashboard(days, k_sigma=2.0)
    by = {d["date"]: d for d in out["days"]}
    assert by["2026-07-10"]["anomaly"] is True     # 低い = 悪い
    assert by["2026-07-09"]["anomaly"] is False    # 高い = 良い（info）
    assert by["2026-07-09"]["anomalies"][0]["bad"] is False


def test_tp_an_06_zero_qty_day_excluded_from_stats():
    vals = _symmetric(7)
    days = _days_with_cpu(vals) + [{"date": "2026-07-31", "qty": 0, "sec": 0, "cost": 0}]
    out = dash.build_dashboard(days, k_sigma=2.0)
    assert out["stats"]["cost_per_unit_jpy"]["n"] == 9
    assert out["anomaly_days"] == []


def test_tp_an_07_cost_ratio_two_sigma_with_revenue():
    days = [{"date": f"2026-07-{i + 1:02d}", "qty": 100, "sec": 3600, "cost": 600} for i in range(10)]
    rev = {f"2026-07-{i + 1:02d}": 1000 for i in range(10)}
    rev["2026-07-09"] = 600 / 0.7     # 原価率 0.7（他は 0.6）
    rev["2026-07-10"] = 600 / 0.5     # 原価率 0.5
    out = dash.build_dashboard(days, revenue_by_date=rev, k_sigma=2.0)
    by = {d["date"]: d for d in out["days"]}
    hi = [a for a in by["2026-07-09"]["anomalies"] if a["metric"] == "cost_ratio"]
    lo = [a for a in by["2026-07-10"]["anomalies"] if a["metric"] == "cost_ratio"]
    assert hi and hi[0]["bad"] is True and lo and lo[0]["bad"] is False
    assert out["anomaly_days"] == ["2026-07-09"]


@pytest.mark.parametrize("k, status", [(0.49, 422), (0.5, 200), (5.0, 200), (5.01, 422)])
def test_tp_an_08_api_k_sigma_bounds(client, k, status):
    cid = _make_center(client)
    r = client.get(f"/api/ops/centers/{cid}/dashboard", params={"k_sigma": k})
    assert r.status_code == status, r.text


@pytest.mark.parametrize("ratio, status", [(1.0, 422), (1.01, 200), (5.0, 200), (5.1, 422)])
def test_tp_an_09_api_ratio_bounds(client, ratio, status):
    cid = _make_center(client)
    r = client.get(f"/api/ops/centers/{cid}/dashboard", params={"ratio": ratio})
    assert r.status_code == status, r.text
