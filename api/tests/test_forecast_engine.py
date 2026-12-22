"""需要予測エンジン（W2・engines/forecast.py, engines/jp_holidays.py）の単体テスト。

作った系列（数値はすべて架空）で、分類・前処理・手法選択・区間・在庫判定・縮退・決定論を確かめる。
JS 版（mock/engine.js）との突き合わせは tests/fixtures/forecast_js_reference.json の固定値と比べる。
"""
from __future__ import annotations

import json
import math
import random
import time
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.engines import demo
from app.engines import forecast as fe
from app.engines.jp_holidays import holiday_flags, holiday_label

START = date(2024, 1, 1)  # 月曜


def _series(qty, *, code="X-1", stockout=None, promo=None, future_promo=None, start=START):
    weeks = [start + timedelta(weeks=i) for i in range(len(qty))]
    return fe.ItemSeries(
        item_code=code, item_name=code, uom="CS", weeks=weeks, qty=[float(q) for q in qty],
        promo=list(promo or []), stockout=list(stockout or []),
        future_promo=list(future_promo or []),
    )


def _clean_of(values):
    return fe.CleanResult(values=[float(v) for v in values], mask=[False] * len(values),
                          reasons=[""] * len(values), capped=0, stockout_weeks=0)


def _demo_series():
    ds = demo.build_demo_dataset()
    _, series = fe.weekly_series(ds.shipment_records)
    so: dict = {}
    promos = []
    for r in ds.weekly_demand:
        if r["stockout"]:
            so.setdefault(r["item_code"], []).append(date.fromisoformat(r["week_start"]))
        if r["ad"]:
            promos.append((r["item_code"], date.fromisoformat(r["week_start"]), r["ad"]))
    return fe.attach_signals(series, horizon=13, stockout_dates=so, promos=promos)


# --------------------------------------------------------------------------
# 祝日
# --------------------------------------------------------------------------
def test_holiday_weeks():
    assert holiday_flags(date(2025, 12, 29))["ny"] == 1
    assert holiday_flags(date(2026, 5, 4))["gw"] == 1
    assert holiday_flags(date(2026, 8, 10))["obon"] == 1
    assert holiday_flags(date(2026, 6, 1)) == {"ny": 0, "gw": 0, "obon": 0}
    # 週の途中から入る（12/22 は月曜でなくても、その7日間に入れば1）
    assert holiday_flags(date(2025, 12, 15))["ny"] == 0
    assert holiday_flags(date(2025, 12, 16))["ny"] == 1
    assert holiday_label(date(2026, 5, 4)) == "GW"
    assert holiday_label(date(2026, 6, 1)) == ""


# --------------------------------------------------------------------------
# 週次集計
# --------------------------------------------------------------------------
def test_weekly_series_fills_gaps_and_picks_major_uom():
    recs = [
        {"ship_date": "2026-01-05", "item_code": "A", "item_name": "あ", "qty": 3, "uom": "CS"},
        {"ship_date": "2026-01-07", "item_code": "A", "qty": 2, "uom": "CS"},
        {"ship_date": "2026-01-20", "item_code": "A", "qty": 1, "uom": "PC"},
        {"ship_date": "2026-01-26", "item_code": "B", "qty": 5, "uom": "PL"},
        {"ship_date": "(日付なし)", "item_code": "A", "qty": 99, "uom": "CS"},
        {"ship_date": "2026-01-05", "item_code": "", "qty": 99, "uom": "CS"},
    ]
    weeks, s = fe.weekly_series(recs)
    assert weeks == [date(2026, 1, 5), date(2026, 1, 12), date(2026, 1, 19), date(2026, 1, 26)]
    assert s["A"].qty == [5.0, 0.0, 1.0, 0.0]
    assert s["A"].uom == "CS" and s["A"].item_name == "あ"
    assert s["B"].qty == [0.0, 0.0, 0.0, 5.0] and s["B"].uom == "PL"
    weeks2, s2 = fe.weekly_series(recs, date_from=date(2026, 1, 12))
    assert weeks2[0] == date(2026, 1, 19) and "A" in s2
    assert fe.weekly_series([]) == ([], {})


def test_attach_signals_stockout_and_promo():
    weeks, s = fe.weekly_series([
        {"ship_date": "2026-01-05", "item_code": "A", "qty": 1},
        {"ship_date": "2026-01-19", "item_code": "A", "qty": 1},
    ])
    out = fe.attach_signals(
        s, horizon=4,
        stockout_dates={"A": [date(2026, 1, 14)]},          # 水曜 → 1/12 の週
        promos=[("A", date(2026, 1, 5), 100), (None, date(2026, 1, 7), 50),
                ("A", date(2026, 2, 2), 80), ("Z", date(2026, 1, 5), 999),
                ("A", date(2030, 1, 7), 10)],
    )
    a = out["A"]
    assert a.stockout == [False, True, False]
    assert a.promo == [150.0, 0.0, 0.0]
    assert a.future_promo == [0.0, 80.0, 0.0, 0.0]          # 1/26 の翌週=2/2 は2週目
    assert s["A"].stockout == [False, False, False]          # 元は変えない


# --------------------------------------------------------------------------
# 分類
# --------------------------------------------------------------------------
def test_classify_four_quadrants():
    smooth = fe.classify(_clean_of([100, 102, 98, 101, 99, 100] * 5))
    erratic = fe.classify(_clean_of([10, 200, 15, 180, 5, 220] * 5))
    intermittent = fe.classify(_clean_of([0, 0, 10, 0, 0, 11, 0, 0, 9] * 4))
    lumpy = fe.classify(_clean_of([0, 0, 1, 0, 0, 80, 0, 0, 5] * 4))
    assert smooth.type == "smooth" and smooth.adi == 1.0
    assert erratic.type == "erratic"
    assert intermittent.type == "intermittent" and intermittent.adi == 3.0
    assert lumpy.type == "lumpy"


def test_classify_boundaries_go_to_upper_side():
    # ADI = 33 / 25 = 1.32 ちょうど → intermittent（smooth ではない）
    c = fe.classify(_clean_of([10.0] * 25 + [0.0] * 8))
    assert c.adi == pytest.approx(1.32) and c.adi >= fe.ADI_CUT
    assert c.type == "intermittent"
    # CV² = 49 / 10² = 0.49 ちょうど → erratic（smooth ではない）
    c = fe.classify(_clean_of([3.0, 10.0, 17.0]))
    assert c.cv2 == pytest.approx(0.49) and c.cv2 >= fe.CV2_CUT
    assert c.type == "erratic"
    # 出荷ゼロだけ → ADI は無限大（intermittent 扱い）
    z = fe.classify(_clean_of([0.0] * 10))
    assert math.isinf(z.adi) and z.type == "intermittent"


# --------------------------------------------------------------------------
# 前処理
# --------------------------------------------------------------------------
def test_pre_launch_weeks_are_masked():
    c = fe.clean(_series([0, 0, 0, 50, 60, 55]))
    assert c.mask[:3] == [True, True, True] and c.reasons[0] == "発売前"
    assert c.values[:3] == [None, None, None]
    assert c.mask[3:] == [False, False, False]


def test_stockout_mask_keeps_moving_average_near_true_mean():
    qty = [100.0] * 30
    so = [False] * 30
    for i in (24, 26, 28):
        qty[i] = 20.0      # 欠品で出荷が需要の2割に落ちた週
        so[i] = True
    masked = fe.clean(_series(qty, stockout=so))
    unmasked = fe.clean(_series(qty))
    assert masked.stockout_weeks == 3 and masked.reasons[24] == "欠品"
    ctx = {"live": 30, "type": "smooth"}
    weeks = [START + timedelta(weeks=i) for i in range(40)]
    f_mask = fe.fit_ma8(masked.values, masked.mask, weeks, [0.0] * 40, 30, ctx)(1, None)
    f_raw = fe.fit_ma8(unmasked.values, unmasked.mask, weeks, [0.0] * 40, 30, ctx)(1, None)
    assert f_mask == pytest.approx(100.0)
    assert f_raw < f_mask
    assert abs(f_mask - 100.0) <= abs(f_raw - 100.0)


def test_bulk_spike_is_capped_but_promo_spike_is_not():
    qty = [100.0, 104.0, 96.0, 101.0, 99.0, 103.0, 97.0, 100.0, 102.0, 98.0] * 3
    qty[15] = 500.0
    c = fe.clean(_series(qty))
    assert c.capped == 1 and c.reasons[15] == "まとめ出荷を抑制"
    local = sorted([qty[i] for i in range(11, 20) if i != 15])[4]
    assert c.values[15] == round(2 * local)
    promo = [0.0] * 30
    promo[15] = 150.0
    c2 = fe.clean(_series(qty, promo=promo))
    assert c2.capped == 0 and c2.values[15] == 500.0


# --------------------------------------------------------------------------
# 手法選択
# --------------------------------------------------------------------------
def test_seasonal_series_picks_seasonal_method_over_moving_average():
    qty = [round(100 + 60 * math.cos(2 * math.pi * t / 52)) for t in range(156)]
    it = fe.forecast_item(_series(qty), fe.ItemParams(on_hand=1000))
    assert it.classification.type == "smooth"
    assert it.method in {"holt_winters", "snaive", "regression"}
    by = {b["method"]: b["wape"] for b in it.backtest}
    assert by[it.method] < by["ma8"]
    assert it.backtest_available and it.wape == pytest.approx(by[it.method], abs=1e-4)
    assert [b["wape"] for b in it.backtest] == sorted(b["wape"] for b in it.backtest)


def test_intermittent_series_picks_sba_and_sba_equals_croston_times_correction():
    rng = random.Random(7)
    qty = [(rng.randint(4, 8) if rng.random() < 0.3 else 0) for _ in range(80)]
    qty[0] = 5
    it = fe.forecast_item(_series(qty), fe.ItemParams(on_hand=50))
    assert it.classification.type in {"intermittent", "lumpy"}
    assert it.method == "sba"
    # 手計算の Croston（z, p を α で平滑）× (1 − α/2)
    a = fe.SBA_ALPHA
    z = p = None
    q = 1
    for v in qty:
        if v > 0:
            if z is None:
                z, p = float(v), float(q)
            else:
                z = a * v + (1 - a) * z
                p = a * q + (1 - a) * p
            q = 1
        else:
            q += 1
    assert it.forecast[0] == pytest.approx(round((1 - a / 2) * z / p, 2), abs=0.01)
    assert len(set(it.forecast)) == 1   # 一定値


def test_intervals_bracket_point_and_widen_with_horizon():
    rng = random.Random(3)
    qty = [max(0, round(200 + rng.gauss(0, 30))) for _ in range(80)]
    it = fe.forecast_item(_series(qty), fe.ItemParams(on_hand=500))
    widths = [h - lo for lo, h in zip(it.lo80, it.hi80)]
    for lo, f, hi in zip(it.lo80, it.forecast, it.hi80):
        assert 0 <= lo <= f <= hi
    assert all(b >= a - 1e-9 for a, b in zip(widths, widths[1:]))
    assert widths[-1] > widths[0]
    assert it.sigma > 0


def test_promo_plan_raises_forecast_when_promo_effect_learned():
    qty, promo = [], []
    for t in range(80):
        ad = 100.0 if t % 9 == 4 else 0.0
        promo.append(ad)
        qty.append(100.0 + (80.0 if ad else 0.0))
    fut = [0.0] * 13
    fut[2] = 100.0
    it = fe.forecast_item(_series(qty, promo=promo, future_promo=fut), fe.ItemParams(on_hand=999))
    assert it.promo_coef > 0.3
    assert it.forecast[2] > it.forecast[1] + 30


# --------------------------------------------------------------------------
# 在庫
# --------------------------------------------------------------------------
Z95 = fe.Z_SERVICE[95]


def test_inventory_plan_hand_calculation_danger():
    f = [10.0] * 13
    p = fe.ItemParams(on_hand=15, lead_time_weeks=2, lot_size=10)
    plan = fe.inventory_plan(f, p, z=Z95, sigma=5.0)
    ss = Z95 * 5.0 * math.sqrt(2)                   # 11.63
    assert plan.safety_stock == pytest.approx(round(ss, 2))
    assert plan.reorder_point == pytest.approx(round(20 + ss, 2))
    # 発注量 = ⌈(ROP 31.63 + 見直し2週 20 − 在庫 15) ÷ 10⌉ × 10 = 40
    assert plan.order_qty == 40
    assert plan.projected[:3] == [5.0, -5.0, -15.0]
    assert plan.stockout_week_index == 1 and plan.status == "danger"
    assert plan.weeks_of_cover == pytest.approx(1.5)


def test_inventory_plan_order_excess_ok_unknown():
    f = [10.0] * 13
    # 欠品予測は5週目（index 4 = LT+2）→ danger ではなく order。発注量 ⌈6.63÷10⌉×10 = 10
    plan = fe.inventory_plan(f, fe.ItemParams(on_hand=45, lead_time_weeks=2, lot_size=10),
                             z=Z95, sigma=5.0)
    assert plan.stockout_week_index == 4 and plan.status == "order" and plan.order_qty == 10
    # 入荷予定は在庫ポジションに入る
    plan = fe.inventory_plan(f, fe.ItemParams(on_hand=45, on_order=[(3, 100)], lead_time_weeks=2,
                                              lot_size=10), z=Z95, sigma=5.0)
    assert plan.position == 145 and plan.stockout_week_index is None and plan.order_qty == 0
    plan = fe.inventory_plan(f, fe.ItemParams(on_hand=1000), z=Z95, sigma=5.0)
    assert plan.status == "excess" and plan.weeks_of_cover == 100 and plan.order_qty == 0
    plan = fe.inventory_plan(f, fe.ItemParams(on_hand=150, lead_time_weeks=2), z=Z95, sigma=5.0)
    assert plan.status == "ok" and plan.order_qty == 0
    plan = fe.inventory_plan(f, fe.ItemParams(on_hand=None), z=Z95, sigma=5.0)
    assert plan.status == "unknown" and plan.projected == [] and plan.order_qty == 0


def test_inventory_plan_rounds_up_to_lot_and_never_negative():
    f = [7.0] * 13
    plan = fe.inventory_plan(f, fe.ItemParams(on_hand=0, lead_time_weeks=1, lot_size=24),
                             z=Z95, sigma=0.0)
    assert plan.order_qty == 24          # 7 + 14 = 21 → 24
    plan = fe.inventory_plan(f, fe.ItemParams(on_hand=10_000, lot_size=24), z=Z95, sigma=0.0)
    assert plan.order_qty == 0
    # 予測0: 在庫週数は計算できない（None）。在庫があれば在庫過多、なければ問題なし
    zero = [0.0] * 13
    plan = fe.inventory_plan(zero, fe.ItemParams(on_hand=10), z=Z95, sigma=0.0)
    assert plan.weeks_of_cover is None and plan.status == "excess"
    plan = fe.inventory_plan(zero, fe.ItemParams(on_hand=0), z=Z95, sigma=0.0)
    assert plan.weeks_of_cover is None and plan.status == "ok"


# --------------------------------------------------------------------------
# 縮退・数値の安定
# --------------------------------------------------------------------------
def test_degenerate_inputs():
    with pytest.raises(fe.ForecastInputError, match="出荷データがありません"):
        fe.run_forecast({})
    with pytest.raises(fe.ForecastInputError, match="8週より短い"):
        fe.run_forecast({"A": _series([1] * 7)})
    # 13+4 週未満 → バックテストなし（移動平均8週）・確かさは要確認
    run = fe.run_forecast({"A": _series([10, 12, 11, 9, 10, 11, 10, 12, 11, 10])})
    it = run.items[0]
    assert not it.backtest_available and it.method == "ma8" and it.wape is None
    assert fe.WARN_SHORT in it.warnings and it.fva is None
    assert run.weighted_wape is None
    # 全部0 → 予測0、例外なし
    run = fe.run_forecast({"Z": _series([0] * 30)}, {"Z": fe.ItemParams(on_hand=0)})
    assert run.items[0].forecast == [0.0] * 13 and run.items[0].plan.status == "ok"
    # 出荷の合計が0なら分ける根拠がないので C（ABC 分析・棚最適化と同じ。TP-BH16-04）
    assert run.items[0].abc_rank == "C"
    # 1品目でも出荷があれば ABC は A
    run = fe.run_forecast({"Y": _series([3] * 30)}, {"Y": fe.ItemParams(on_hand=0)})
    assert run.items[0].abc_rank == "A"


def test_solve_linear_singular_matrix_returns_finite():
    x = fe.solve_linear([[1.0, 1.0], [1.0, 1.0]], [2.0, 2.0])
    assert all(math.isfinite(v) for v in x)
    x = fe.solve_linear([[0.0, 0.0], [0.0, 0.0]], [0.0, 0.0])
    assert all(math.isfinite(v) for v in x)
    # 販促が一度もない（列がすべて0）回帰でもリッジで解ける
    it = fe.forecast_item(_series([50 + (t % 5) for t in range(40)]), fe.ItemParams(on_hand=10))
    assert all(math.isfinite(v) for v in it.forecast)


def test_wape_definition():
    assert fe.wape([10, None, 10], [12, 99, 8]) == (pytest.approx(0.2), pytest.approx(0.0))
    assert fe.wape([0, 0], [0, 0]) == (0.0, 0.0)
    assert fe.wape([0, None], [1, 0]) == (1.0, 0.0)


def test_abc_ranks_by_value():
    s = {c: _series([q] * 30, code=c) for c, q in [("A", 100), ("B", 10), ("C", 1), ("D", 1)]}
    r = fe.abc_ranks(s, {"B": 50.0})   # B: 10×50=500 > A: 100×1
    assert r["B"] == "A" and r["C"] == "C"


# --------------------------------------------------------------------------
# サンプル10品目（決定論・JS 版との突き合わせ・計算時間）
# --------------------------------------------------------------------------
def test_run_is_deterministic():
    series = _demo_series()
    a = fe.run_forecast(series, {c: fe.ItemParams(on_hand=500) for c in series})
    b = fe.run_forecast(_demo_series(), {c: fe.ItemParams(on_hand=500) for c in series})
    assert [(i.item_code, i.method, i.forecast, i.plan.order_qty) for i in a.items] == \
        [(i.item_code, i.method, i.forecast, i.plan.order_qty) for i in b.items]


def test_matches_js_reference_classification_and_method():
    ref = json.loads(
        (Path(__file__).parent / "fixtures" / "forecast_js_reference.json").read_text("utf-8")
    )["items"]
    series = _demo_series()
    assert set(series) == set(ref)
    for code, s in series.items():
        it = fe.forecast_item(s, fe.ItemParams(on_hand=0))
        assert it.classification.type == ref[code]["type"], code
        assert it.method == ref[code]["method"], code
        assert it.wape == pytest.approx(ref[code]["wape"], abs=1e-3), code
        assert it.classification.cv2 == pytest.approx(ref[code]["cv2"], abs=1e-3), code


def test_sample_run_under_two_seconds_and_aggregates():
    series = _demo_series()
    ds = demo.build_demo_dataset()
    params = {
        p["item_code"]: fe.ItemParams(
            on_hand=p["on_hand"],
            on_order=[(o["week_offset"], o["qty"]) for o in p["on_order_json"]],
            lead_time_weeks=p["lead_time_weeks"], lot_size=p["lot_size"],
            unit_price_jpy=p["unit_price_jpy"], sec_per_unit=p["sec_per_unit"],
        )
        for p in ds.forecast_params
    }
    sec = {c: p.sec_per_unit for c, p in params.items()}
    t0 = time.perf_counter()
    run = fe.run_forecast(series, params, sec_per_unit_by_code=sec)
    assert time.perf_counter() - t0 < 2.0
    assert len(run.items) == 10 and run.history_weeks == 104
    assert run.as_of_week == date(2026, 10, 19)
    assert sum(run.status_counts.values()) == 10 and run.status_counts["unknown"] == 0
    assert run.weekly_qty[0] == pytest.approx(sum(i.forecast[0] for i in run.items), abs=0.05)
    hours0 = sum(i.forecast[0] * i.sec_per_unit / 3600 for i in run.items)
    assert run.weekly_labor_hours[0] == pytest.approx(hours0, abs=0.05)
    assert run.weekly_person_days[0] == pytest.approx(run.weekly_labor_hours[0] / 8, abs=0.01)
    assert run.weighted_wape is not None and 0 < run.weighted_wape < 1
    assert not run.warnings or all("60秒" not in w for w in run.warnings)
    rep = fe.build_report(run, center_name="サンプル", client_name="サンプル食品（架空）",
                          service_level=95, is_demo=True)
    assert len(rep["headline"]) == 3 and rep["notes"][0].startswith("このレポートは架空")
    assert len(rep["labor_plan"]) == 13
    assert all(i.plan.status == "danger" for i in rep["risks"])


def test_default_sec_per_unit_warning():
    run = fe.run_forecast({"A": _series([10] * 20)}, {"A": fe.ItemParams(on_hand=100)})
    assert run.items[0].sec_per_unit == 60.0
    assert fe.WARN_DEFAULT_SEC in run.items[0].warnings
    assert any("60秒" in w for w in run.warnings)


def test_max_items_truncates_by_recent_volume():
    s = {c: _series([q] * 20, code=c) for c, q in [("A", 5), ("B", 50), ("C", 20)]}
    run = fe.run_forecast(s, max_items=2)
    assert [i.item_code for i in run.items] == ["B", "C"] and run.truncated_items == 1
    run = fe.run_forecast(s, item_codes=["A"])
    assert [i.item_code for i in run.items] == ["A"] and run.items[0].abc_rank == "C"


# --------------------------------------------------------------------------
# 在庫CSV
# --------------------------------------------------------------------------
def test_map_inventory_columns():
    m = fe.map_inventory_columns(["在庫日", "商品名", "商品コード", "在庫数", "欠品"])
    assert m == {"date": "在庫日", "stockout": "欠品", "item_code": "商品コード", "on_hand": "在庫数"}
    m = fe.map_inventory_columns(["date", "sku", "stock"])
    assert m["date"] == "date" and m["item_code"] == "sku" and m["on_hand"] == "stock"
    assert m["stockout"] is None
    m = fe.map_inventory_columns(["日付", "商品名", "数"])
    assert m["item_code"] is None


def test_normalize_inventory_rows():
    mapping = {"date": "日付", "item_code": "品番", "on_hand": "在庫", "stockout": "欠品"}
    rows = [
        {"日付": "2026/10/5", "品番": "A", "在庫": "1,200", "欠品": ""},
        {"日付": "2026-10-05", "品番": "A", "在庫": "900", "欠品": ""},   # 同じ日 → 後勝ち
        {"日付": "20261012", "品番": "A", "在庫": "", "欠品": "○"},       # 欠品で在庫空 → 0
        {"日付": "x", "品番": "A", "在庫": "1", "欠品": ""},
        {"日付": "2026-10-12", "品番": "", "在庫": "1", "欠品": ""},
        {"日付": "2026-10-12", "品番": "B", "在庫": "abc", "欠品": ""},
        {"日付": "2026-10-12", "品番": "C", "在庫": "0", "欠品": "true"},
    ]
    good, skipped = fe.normalize_inventory_rows(rows, mapping)
    by = {(g["item_code"], g["date"]): g for g in good}
    assert by[("A", "2026-10-05")]["on_hand"] == 900
    assert by[("A", "2026-10-12")] == {"date": "2026-10-12", "item_code": "A", "on_hand": 0.0,
                                       "stockout": True}
    assert by[("C", "2026-10-12")]["stockout"] is True
    assert [s["row"] for s in skipped] == [5, 6, 7]
