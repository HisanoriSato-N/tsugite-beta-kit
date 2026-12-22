"""テストプラン TP-EG（各エンジンの 0件・1件・極端値）。docs/TEST_PLAN.md §2。

需要予測以外のエンジン（ABC・ダッシュボード・棚最適化・配送ルート・標準時間・原価・見積・受講）
について、空入力・1件・極端値で例外を出さず、決まった値を返すことを確かめる。数値はすべて架空。
"""
from __future__ import annotations

import math
from datetime import date

import pytest

from app.engines import cost as cost_engine
from app.engines import dashboard as dash
from app.engines import learning as le
from app.engines import quote as quote_engine
from app.engines import route as route_engine
from app.engines import slotting as slot_engine
from app.engines import standard_time as st
from app.engines import wms as wms_engine


# ---------------- ABC ----------------
def test_tp_eg_01_abc_center_empty():
    out = wms_engine.compute_abc_center([])
    assert out["rows"] == [] and out["item_count"] == 0 and out["pareto"] == []


def test_tp_eg_02_abc_center_single_record_and_extreme():
    out = wms_engine.compute_abc_center([{"item_code": "A", "qty": 1e12}])
    assert out["item_count"] == 1 and out["rows"][0]["rank"] == "A"
    assert out["rows"][0]["cum_share"] == 1.0
    out = wms_engine.compute_abc_center([{"item_code": "A", "qty": 1e12}, {"item_code": "B", "qty": 1e-6}])
    assert [r["rank"] for r in out["rows"]] == ["A", "C"]


def test_tp_eg_03_abc_center_negative_qty_not_counted_as_lines():
    out = wms_engine.compute_abc_center([{"item_code": "A", "qty": 5}, {"item_code": "A", "qty": -2}],
                                        basis="lines")
    assert out["rows"][0]["lines"] == 1 and out["rows"][0]["qty"] == 3


# ---------------- ダッシュボード ----------------
def test_tp_eg_04_dashboard_empty_and_single_day():
    out = dash.build_dashboard([])
    assert out["days"] == [] and out["anomaly_days"] == [] and out["total_qty"] == 0
    one = dash.build_dashboard([{"date": "2026-07-01", "qty": 0, "sec": 0, "cost": 0}])
    assert one["days"][0]["productivity"] == 0 and one["days"][0]["cost_per_unit_jpy"] == 0
    assert dash.merge_daily([]) == {}


def test_tp_eg_05_dashboard_extreme_values_finite():
    days = [{"date": f"2026-07-{i:02d}", "qty": 100, "sec": 3600, "cost": 1000} for i in range(1, 20)]
    days.append({"date": "2026-07-25", "qty": 1, "sec": 3600, "cost": 1e9})
    out = dash.build_dashboard(days)
    assert out["anomaly_days"] == ["2026-07-25"]
    assert all(math.isfinite(a["z"]) for d in out["days"] for a in d["anomalies"] if a["z"] is not None)


# ---------------- 棚最適化 ----------------
def test_tp_eg_06_slotting_no_items_or_no_locations():
    placements, unplaced = slot_engine.assign([], [slot_engine.SlotLocation("l1", "A", io_distance=1)])
    assert placements == [] and unplaced == []
    items = [slot_engine.SlotItem("A", frequency=10)]
    placements, unplaced = slot_engine.assign(items, [])
    assert placements == [] and [u.code for u in unplaced] == ["A"]


def test_tp_eg_07_slotting_more_items_than_slots():
    locs = [slot_engine.SlotLocation("l1", "A", io_distance=1)]
    items = [slot_engine.SlotItem("X", frequency=100), slot_engine.SlotItem("Y", frequency=1)]
    placements, unplaced = slot_engine.assign(items, locs)
    assert [p["item_code"] for p in placements] == ["X"] and len(unplaced) == 1


def test_tp_eg_08_slotting_zero_frequency_items_coi_inf_placed_last():
    assert slot_engine.coi(1.0, 0) == math.inf
    locs = [slot_engine.SlotLocation("l1", "近", io_distance=1), slot_engine.SlotLocation("l2", "遠", io_distance=9)]
    items = [slot_engine.SlotItem("Z", frequency=0), slot_engine.SlotItem("H", frequency=5)]
    placements, _ = slot_engine.assign(items, locs)
    by = {p["item_code"]: p["io_distance"] for p in placements}
    assert by == {"H": 1, "Z": 9}


def test_tp_eg_09_reduction_pct_zero_baseline():
    assert slot_engine.reduction_pct(0, 0) == 0
    assert math.isfinite(slot_engine.reduction_pct(0, 5))


def test_tp_eg_10_derive_current_placement_empty():
    cur = slot_engine.derive_current_placement([], [])
    assert cur.matched == 0 and cur.missing == 0 and cur.unmatched == []


# ---------------- 配送ルート ----------------
def test_tp_eg_11_route_only_depot_and_one_stop():
    r = route_engine.optimize([route_engine.Stop("D", 35.0, 139.0)], depot_index=0, vehicles=1, speed_kmph=30)
    assert r["stop_count"] == 0 and r["total_distance_km"] == 0
    r = route_engine.optimize([route_engine.Stop("D", 35.0, 139.0), route_engine.Stop("A", 35.0, 139.0)],
                              depot_index=0, vehicles=3, speed_kmph=30)
    assert r["stop_count"] == 1 and r["total_distance_km"] == 0     # 同じ地点


def test_tp_eg_12_route_more_vehicles_than_stops():
    stops = [route_engine.Stop("D", 35.0, 139.0), route_engine.Stop("A", 35.1, 139.0),
             route_engine.Stop("B", 35.2, 139.0)]
    r = route_engine.optimize(stops, depot_index=0, vehicles=5, speed_kmph=30)
    visited = [s["name"] for rt in r["routes"] for s in rt["stops"] if s["name"] != "D"]
    assert sorted(visited) == ["A", "B"]


# ---------------- 標準時間・原価 ----------------
def test_tp_eg_13_observe_single_and_extreme():
    o = st.observe([20.0])
    assert o.cv == 0 and o.required_n == 2 and o.sufficient is False  # 1回では判定できない（TP-BH7-07）
    o = st.observe([1e-3, 1e6])
    assert math.isfinite(o.net_sec) and o.required_n > 1
    assert st.observe([]) is None


@pytest.mark.parametrize("pct, warn", [(0.0, True), (0.16, False), (0.3, False), (1.0, True)])
def test_tp_eg_14_allowance_extremes(pct, warn):
    assert (st.allowance_warning(pct) is not None) is warn


def test_tp_eg_15_charge_rate_empty_pools_and_zero_rate():
    cr = cost_engine.charge_rate(0, [])
    assert cr.full_rate_jpy == 0
    alloc = cost_engine.allocate(1200, [], [])
    assert alloc.per_activity == {} and alloc.time_rate_jpy == 1200


def test_tp_eg_16_monthly_amount_unknown_and_daily():
    assert cost_engine.monthly_amount(1000, "daily") == 22000
    assert cost_engine.monthly_amount(1000, "謎") == 1000
    assert cost_engine.monthly_amount(1_200_000, "annual") == pytest.approx(100_000)


# ---------------- 見積 ----------------
def test_tp_eg_17_cost_ratio_band_extremes():
    assert quote_engine.cost_ratio_band(0.0) == "low"
    assert quote_engine.cost_ratio_band(10.0) == "high"
    assert quote_engine.cost_ratio_band(None) is None


def test_tp_eg_18_validate_pack_mix_empty_and_extreme():
    assert quote_engine.validate_pack_mix({}) is not None
    assert quote_engine.validate_pack_mix({"case": 1.0}) is None
    assert quote_engine.validate_pack_mix({"case": 3.0}) is not None


# ---------------- 受講 ----------------
def test_tp_eg_19_grade_single_question_and_summary_one_row():
    q = [{"question": "q", "choices": ["a", "b"], "answer_index": 1, "explanation": ""}]
    assert le.grade(q, [1]).passed is True and le.grade(q, [0]).passed is False
    rows = [{"team": None, "completed_at": None, "viewed_at": None, "due_date": None,
             "best_score": None, "best_total": None}]
    s = le.summarize_by_team(rows, today=date(2026, 10, 25))
    assert s[0]["team"] == "（班なし）" and s[0]["completion_rate"] == 0
