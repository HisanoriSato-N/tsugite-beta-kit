"""物流ABC 見積もりエンジン（標準時間・原価・見積もり）の純粋ユニットテスト。

app.engines は DB/設定に依存しないため、fixture 無しで直接検証する。
"""
from __future__ import annotations

import math

from app.engines import cost as cost_engine
from app.engines import quote as quote_engine
from app.engines import standard_time as st


# --------------------------------------------------------------------------
# ② standard time
# --------------------------------------------------------------------------
def test_allowance_by_strain():
    assert st.allowance_for_strain("light") == 0.16
    assert st.allowance_for_strain("normal") == 0.20
    assert st.allowance_for_strain("heavy") == 0.28
    assert st.allowance_for_strain("cold") == 0.30
    # 未知値は normal 相当
    assert st.allowance_for_strain("???") == 0.20
    assert st.DEFAULT_ALLOWANCE_PCT == 0.20


def test_standard_time_formula():
    assert st.standard_time(100.0, 0.20) == 120.0
    assert st.standard_time(0.0, 0.20) == 0.0
    # 負値はクランプ
    assert st.standard_time(-5, 0.2) == 0.0


def test_target_time_separate_from_std():
    # 改善目標は正味＋最小α（余裕込み標準時間より短い）
    assert st.target_time(100.0) == 105.0
    assert st.target_time(100.0) < st.standard_time(100.0, 0.20)


def test_observe_low_variation_sufficient():
    obs = st.observe([10.0, 10.0, 10.0, 10.0])
    assert obs is not None
    assert obs.net_sec == 10.0
    assert obs.cv == 0.0
    assert obs.sample_n == 4
    assert obs.sufficient is True  # 変動ゼロなら少数で十分


def test_observe_rating_applied():
    obs = st.observe([10.0, 10.0], rating=1.25)
    assert obs is not None
    assert obs.net_sec == 12.5  # 正味 = 平均 × レイティング


def test_observe_high_variation_needs_more_samples():
    obs = st.observe([5.0, 15.0, 8.0, 20.0])  # ばらつき大
    assert obs is not None
    assert obs.cv > 0.3
    # n=(z·s/(a·x̄))^2 は大きくなり、4サンプルでは不足
    assert obs.required_n > obs.sample_n
    assert obs.sufficient is False


def test_observe_empty_returns_none():
    assert st.observe([]) is None
    assert st.observe([0, -1]) is None


# --------------------------------------------------------------------------
# ③ full cost
# --------------------------------------------------------------------------
def test_charge_rate_no_pools_is_direct_rate():
    cr = cost_engine.charge_rate(1200, [])
    assert cr.overhead_ratio == 0.0
    assert cr.full_rate_jpy == 1200.0


def test_charge_rate_loads_indirect_on_labor():
    pools = [
        {"kind": "labor", "amount_jpy": 100000},
        {"kind": "space", "amount_jpy": 50000},
        {"kind": "overhead", "amount_jpy": 30000},
    ]
    cr = cost_engine.charge_rate(1000, pools)
    assert cr.labor_pool_jpy == 100000
    assert cr.indirect_pool_jpy == 80000
    assert cr.overhead_ratio == 0.8
    assert cr.full_rate_jpy == 1800.0  # 1000 × (1+0.8)


def test_charge_rate_without_labor_pool_cannot_allocate():
    cr = cost_engine.charge_rate(1000, [{"kind": "space", "amount_jpy": 50000}])
    assert cr.overhead_ratio == 0.0
    assert cr.full_rate_jpy == 1000.0


def test_activity_unit_cost():
    # 1時間分の作業（3600秒）→ そのまま時間単価 + 資材費
    assert cost_engine.activity_unit_cost(3600, 1800, 10) == 1810.0
    # 120秒 → 1800 × 120/3600 = 60
    assert cost_engine.activity_unit_cost(120, 1800, 0) == 60.0


# --------------------------------------------------------------------------
# ① quote
# --------------------------------------------------------------------------
def test_expand_sheet_maps_pack_mix_and_options():
    sheet = {
        "pack_mix": {"pallet": 0.1, "case": 0.5, "piece": 0.4},
        "split_unit": 5,
        "wrap": True,
        "insert_count": 3,
        "inspect": "all",
        "pack": True,
    }
    specs = {s.code: s.occurrences for s in quote_engine.expand_sheet(sheet)}
    assert specs["PICK-PALLET"] == 0.1
    assert specs["PICK-CASE"] == 0.5
    assert specs["PICK-PIECE"] == 0.4
    assert specs["SPLIT"] == 1.0
    assert specs["WRAP"] == 1.0
    assert specs["INSERT"] == 3.0
    assert specs["INSPECT"] == 1.0
    assert specs["PACK"] == 1.0


def test_expand_sheet_sample_inspect_and_no_pack():
    specs = {s.code: s.occurrences for s in quote_engine.expand_sheet(
        {"pack_mix": {"piece": 1.0}, "inspect": "sample", "pack": False}
    )}
    assert specs["INSPECT"] == 0.1
    assert "PACK" not in specs


def test_compute_quote_end_to_end():
    lines = [
        quote_engine.PricedLine("PACK", "梱包", occurrences=1.0, unit_rate_jpy=60.0, std_sec=120.0),
        quote_engine.PricedLine("WRAP", "ラッピング", occurrences=1.0, unit_rate_jpy=40.0, std_sec=80.0),
    ]
    r = quote_engine.compute_quote(
        lines,
        monthly_qty=1000,
        storage_units=10,
        storage_unit_price_jpy=5000,     # 月 50,000 → /1000 = 50/個
        shipping_jpy_per_unit=300,
        sga_pct=0.10,
        margin_pct=0.15,
        cargo_value_per_unit_jpy=10000,
    )
    assert r.work_cost_per_unit_jpy == 100.0            # 60 + 40
    assert r.storage_per_unit_jpy == 50.0
    assert r.shipping_per_unit_jpy == 300.0
    assert r.per_unit_cost_jpy == 450.0                 # 100 + 50 + 300
    assert r.per_unit_price_jpy == 562.5                # ×1.25
    assert r.total_jpy == 562500.0
    assert math.isclose(r.cost_ratio, 0.0563, abs_tol=1e-4)  # 562.5/10000、4桁丸め
    assert r.cost_ratio_ok is True                      # 3〜8% バンド内
    assert r.lines[0].planned_sec == 120.0


def test_compute_quote_cost_ratio_out_of_band_flagged():
    lines = [quote_engine.PricedLine("PACK", "梱包", 1.0, 1000.0, 100.0)]
    r = quote_engine.compute_quote(
        lines, monthly_qty=100, margin_pct=0.0, cargo_value_per_unit_jpy=1000
    )
    # 1000/1000 = 100% ≫ 8% → バンド外
    assert r.cost_ratio_ok is False


def test_compute_quote_zero_qty_safe():
    r = quote_engine.compute_quote([], monthly_qty=0, storage_units=10, storage_unit_price_jpy=5000)
    assert r.storage_per_unit_jpy == 0.0
    assert r.total_jpy == 0.0


# --------------------------------------------------------------------------
# ④ WMS 柔軟取込エンジン
# --------------------------------------------------------------------------
from app.engines import wms as wms_engine  # noqa: E402


def test_parse_delimited_utf8_csv():
    data = "伝票,出荷日,数量\nD1,20260716,10\nD2,20260716,5\n".encode("utf-8")
    headers, rows, enc, delim = wms_engine.parse_delimited(data)
    assert headers == ["伝票", "出荷日", "数量"]
    assert delim == ","
    assert rows[0]["数量"] == "10"
    assert len(rows) == 2


def test_parse_delimited_cp932_and_tab():
    data = "商品\t数量\nお茶\t3\n".encode("cp932")
    headers, rows, enc, delim = wms_engine.parse_delimited(data)
    assert headers == ["商品", "数量"]
    assert delim == "\t"
    assert enc == "cp932"
    assert rows[0]["商品"] == "お茶"


def test_heuristic_mapping_japanese_headers():
    headers = ["伝票番号", "出荷日", "店舗コード", "商品コード", "商品名", "数量", "荷姿", "備考"]
    m = wms_engine.heuristic_mapping(headers)
    assert m["order_no"] == "伝票番号"
    assert m["ship_date"] == "出荷日"
    assert m["item_code"] == "商品コード"
    assert m["item_name"] == "商品名"
    assert m["qty"] == "数量"
    assert m["uom"] == "荷姿"
    assert m["remarks"] == "備考"


def test_heuristic_mapping_english_headers():
    m = wms_engine.heuristic_mapping(["order_id", "SKU", "Qty", "location"])
    assert m["order_no"] == "order_id"
    assert m["item_code"] == "SKU"
    assert m["qty"] == "Qty"
    assert m["location_code"] == "location"


def test_normalize_uom():
    assert wms_engine.normalize_uom("ケース") == "CS"
    assert wms_engine.normalize_uom("バラ") == "PC"
    assert wms_engine.normalize_uom("パレット") == "PL"
    assert wms_engine.normalize_uom("ボール") == "BL"
    assert wms_engine.normalize_uom("") == "PC"


def test_parse_date():
    assert wms_engine.parse_date("20260716") == "2026-07-16"
    assert wms_engine.parse_date("2026/07/06") == "2026-07-06"
    assert wms_engine.parse_date("") is None


def test_derive_flags():
    wrap, ins, split = wms_engine.derive_flags("ラッピングしてチラシ3枚封入")
    assert wrap is True and ins == 3 and split == 0
    wrap, ins, split = wms_engine.derive_flags("5個で1に小分け")
    assert split == 5
    wrap, ins, split = wms_engine.derive_flags("")
    assert wrap is False and ins == 0 and split == 0


def test_normalize_llm_mapping_rejects_unknown_headers():
    raw = {"columns": {"order_no": "伝票", "qty": "存在しない列", "bogus": "x"}}
    m = wms_engine.normalize_llm_mapping(raw, ["伝票", "数量"])
    assert m["order_no"] == "伝票"
    assert m["qty"] is None       # 実在しないヘッダは無視
    assert "bogus" not in m


def test_apply_mapping_normalizes_rows():
    rows = [
        {"伝票": "D1", "数量": "10", "荷姿": "ケース", "備考": "ラッピング"},
        {"伝票": "D2", "数量": "5", "荷姿": "バラ", "備考": "チラシ2枚封入"},
    ]
    mapping = wms_engine.heuristic_mapping(["伝票", "数量", "荷姿", "備考"])
    recs = wms_engine.apply_mapping(rows, mapping)
    assert recs[0]["qty"] == 10.0 and recs[0]["uom"] == "CS" and recs[0]["wrap_flag"] is True
    assert recs[1]["uom"] == "PC" and recs[1]["insert_count"] == 2


def test_compute_abc_ranks_by_qty():
    # 累積が綺麗に 70 / 90 / 100% になる構成。
    recs = [
        {"item_code": "A", "item_name": "高回転", "qty": 700},
        {"item_code": "B", "item_name": "中", "qty": 200},
        {"item_code": "C", "item_name": "死に筋", "qty": 100},
    ]
    abc = wms_engine.compute_abc(recs)
    ranks = {r["item_code"]: r["rank"] for r in abc}
    assert ranks["A"] == "A"       # 累積70% → A
    assert ranks["B"] == "B"       # 累積90% → B
    assert ranks["C"] == "C"       # 累積100% → C
    assert abc[0]["item_code"] == "A"


def test_compute_workload_sums_std_time_and_cost():
    recs = [
        {"item_code": "A", "qty": 10, "uom": "CS", "wrap_flag": False,
         "insert_count": 0, "split_unit": 0, "ship_date": "2026-07-16"},
    ]
    acts = {"PACK": {"std_sec": 120, "material_cost_jpy": 0, "name": "梱包"}}
    s = wms_engine.compute_workload(recs, acts, full_rate_jpy=3600)
    # PACK が qty=10 回 → 120*10 = 1200 秒、3600円/時 → 1200/3600*3600 = 1200円
    assert s["total_sec"] == 1200.0
    assert s["total_cost_jpy"] == 1200.0
    assert "PICK-CASE" in s["missing_codes"]      # PICK-CASE 未登録
    assert s["by_date"][0]["date"] == "2026-07-16"


# --------------------------------------------------------------------------
# ⑤ スロッティング最適化
# --------------------------------------------------------------------------
from app.engines import slotting as slot_engine  # noqa: E402


def test_coi_and_rank():
    assert slot_engine.coi(1.0, 100) == 0.01
    assert slot_engine.coi(1.0, 0) == float("inf")
    items = [
        slot_engine.SlotItem("A", frequency=700),
        slot_engine.SlotItem("B", frequency=200),
        slot_engine.SlotItem("C", frequency=100),
    ]
    slot_engine.rank_items(items)
    ranks = {i.code: i.rank for i in items}
    assert ranks == {"A": "A", "B": "B", "C": "C"}   # 累積 70/90/100


def test_assign_places_high_frequency_near_io():
    locs = [
        slot_engine.SlotLocation("l1", "近", io_distance=1),
        slot_engine.SlotLocation("l2", "遠", io_distance=10),
    ]
    items = [
        slot_engine.SlotItem("A", frequency=1),     # 低頻度
        slot_engine.SlotItem("Z", frequency=100),   # 高頻度
    ]
    placements, unplaced = slot_engine.assign(items, locs)
    by_item = {p["item_code"]: p for p in placements}
    assert by_item["Z"]["io_distance"] == 1   # 高頻度は近くへ
    assert by_item["A"]["io_distance"] == 10
    assert unplaced == []


def test_build_proposal_reduction_and_reslotting():
    locs = [
        slot_engine.SlotLocation("l1", "近", io_distance=1),
        slot_engine.SlotLocation("l2", "遠", io_distance=10),
    ]
    items = [
        slot_engine.SlotItem("A", frequency=1),
        slot_engine.SlotItem("Z", frequency=100),
    ]
    prop = slot_engine.build_proposal(
        items, locs,
        current={"Z": 10, "A": 1},   # Z は今遠く、A は今近い（=非効率）
        hourly_rate_jpy=1200, sec_per_distance=1.0, move_cost_jpy=300, horizon_days=30,
    )
    assert prop["travel_optimized"] == 110.0   # 100×1 + 1×10
    assert prop["travel_baseline"] == 1001.0    # コード順: A×1 + Z×10 → 1 + 1000
    assert prop["reduction_pct"] == round((1001 - 110) / 1001, 4)
    moves = {m["item_code"]: m for m in prop["moves"]}
    # Z を遠(10)→近(1): 100×9×1×30=27000秒 → 27000/3600×1200 = 9000円、−移動費300 = 8700
    assert moves["Z"]["net_benefit_jpy"] == 8700.0
    assert moves["Z"]["recommend"] is True
    # A は遠くなる=損だが、Z を近くへ入れるには A をどかす必要がある。組（Z と A）で判定する（TP-BH7-09）
    assert moves["A"]["net_benefit_jpy"] < 0
    assert moves["A"]["recommend"] is True and moves["A"]["group_size"] == 2
    assert moves["Z"]["group_net_benefit_jpy"] == moves["A"]["group_net_benefit_jpy"] == round(
        moves["Z"]["net_benefit_jpy"] + moves["A"]["net_benefit_jpy"], 2)


def test_assign_hazard_hard_constraint():
    locs = [
        slot_engine.SlotLocation("l1", "一般", io_distance=1, hazard=frozenset()),
        slot_engine.SlotLocation("l2", "危険物可", io_distance=10, hazard=frozenset({"flammable"})),
    ]
    items = [slot_engine.SlotItem("H", frequency=100, hazard=frozenset({"flammable"}))]
    placements, unplaced = slot_engine.assign(items, locs)
    # 危険物品は一般棚(近)には置けず、危険物可の棚(遠)へ
    assert placements[0]["location_code"] == "危険物可"


def test_cooccurrence():
    orders = [["A", "B", "C"], ["A", "B"], ["A", "C"]]
    co = slot_engine.cooccurrence(orders)
    assert co[frozenset({"A", "B"})] == 2
    assert co[frozenset({"A", "C"})] == 2
    assert co[frozenset({"B", "C"})] == 1


# --------------------------------------------------------------------------
# ⑧ 配送ルート最適化
# --------------------------------------------------------------------------
from app.engines import route as route_engine  # noqa: E402


def test_haversine_km_known_distance():
    tokyo = route_engine.Stop("東京", 35.681, 139.767)
    osaka = route_engine.Stop("大阪", 34.702, 135.495)
    d = route_engine.haversine_km(tokyo, osaka)
    assert 390 < d < 420   # 東京-大阪 直線 約400km


def test_optimize_returns_depot_first_and_positive_distance():
    stops = [
        route_engine.Stop("D", 35.0, 139.0),
        route_engine.Stop("A", 35.1, 139.1),
        route_engine.Stop("B", 35.2, 139.0),
        route_engine.Stop("C", 35.1, 138.9),
    ]
    r = route_engine.optimize(stops, depot_index=0, vehicles=1, speed_kmph=30)
    assert r["stop_count"] == 3
    assert len(r["routes"]) == 1
    assert r["routes"][0]["stops"][0]["name"] == "D"   # デポ発
    assert r["total_distance_km"] > 0
    assert r["total_time_min"] > 0


def test_optimize_splits_into_vehicles():
    stops = [route_engine.Stop("D", 35.0, 139.0)] + [
        route_engine.Stop(f"S{i}", 35.0 + i * 0.05, 139.0 + i * 0.03) for i in range(1, 7)
    ]
    r = route_engine.optimize(stops, vehicles=3)
    assert r["vehicles"] == 3
    assert sum(v["stop_count"] for v in r["routes"]) == 6


def test_two_opt_improves_crossed_route():
    # 交差する順路を作り、2-opt で短くなることを確認
    stops = [
        route_engine.Stop("0", 0.0, 0.0),
        route_engine.Stop("1", 0.0, 1.0),
        route_engine.Stop("2", 0.0, 0.5),
        route_engine.Stop("3", 0.0, 1.5),
    ]
    d = route_engine.distance_matrix(stops)
    bad = [0, 1, 2, 3]
    good = route_engine.two_opt(bad, d, closed=True)
    assert route_engine._route_len(good, d, closed=True) <= route_engine._route_len(bad, d, closed=True)


# --------------------------------------------------------------------------
# ⑨ 日次ダッシュボード
# --------------------------------------------------------------------------
from app.engines import dashboard as dash_engine  # noqa: E402


def test_merge_daily_sums_per_date():
    merged = dash_engine.merge_daily([
        {"date": "2026-07-16", "qty": 10, "sec": 100, "cost": 200},
        {"date": "2026-07-16", "qty": 5, "sec": 50, "cost": 100},
        {"date": "2026-07-17", "qty": 3, "sec": 30, "cost": 60},
    ])
    assert merged["2026-07-16"]["qty"] == 15
    assert merged["2026-07-16"]["cost"] == 300


def test_build_dashboard_flags_anomaly_day():
    daily = [
        {"date": "2026-07-14", "qty": 100, "sec": 3600, "cost": 1200},   # 100/h, 12円/個
        {"date": "2026-07-15", "qty": 100, "sec": 3600, "cost": 1200},
        {"date": "2026-07-16", "qty": 100, "sec": 7200, "cost": 2400},   # 50/h, 24円/個 → 異常
    ]
    # W7: 既定（±2σ・倍率判定なし）では 3日しかないので外れにならない（z≈1.15）。
    assert dash_engine.build_dashboard(daily)["anomaly_days"] == []
    # 旧版の判定（1.5σ＋1.25倍）を指定すると従来どおり外れになる。
    d = dash_engine.build_dashboard(daily, k_sigma=1.5, ratio=1.25)
    by_date = {x["date"]: x for x in d["days"]}
    assert by_date["2026-07-14"]["productivity"] == 100.0
    assert by_date["2026-07-14"]["cost_per_unit_jpy"] == 12.0
    assert by_date["2026-07-16"]["anomaly"] is True
    assert "2026-07-16" in d["anomaly_days"]
    assert by_date["2026-07-15"]["anomaly"] is False


def test_route_default_source_haversine():
    stops = [route_engine.Stop("D", 35.0, 139.0), route_engine.Stop("A", 35.1, 139.1)]
    r = route_engine.optimize(stops)
    assert r["distance_source"] == "haversine"


def test_route_uses_provided_matrix_and_source():
    stops = [route_engine.Stop("D", 0, 0), route_engine.Stop("A", 0, 0)]
    r = route_engine.optimize(
        stops, matrix=[[0.0, 5.0], [5.0, 0.0]],
        duration_matrix=[[0.0, 8.0], [8.0, 0.0]], distance_source="google",
    )
    assert r["distance_source"] == "google"
    assert r["total_distance_km"] == 10.0     # 5 + 5（往復）
    # 所要は duration_matrix を使用（8+8=16 分の走行 + サービス）
    assert r["routes"][0]["drive_min"] == 16.0


def test_dashboard_cost_ratio_from_revenue():
    daily = [{"date": "2026-07-16", "qty": 100, "sec": 3600, "cost": 1200}]
    d = dash_engine.build_dashboard(daily, revenue_by_date={"2026-07-16": 4000})
    day = d["days"][0]
    assert day["revenue_jpy"] == 4000
    assert day["cost_ratio"] == 0.3           # 1200 / 4000
    assert d["avg_cost_ratio"] == 0.3
    assert d["total_revenue_jpy"] == 4000


def test_routes_api_duration_parser():
    assert route_engine._parse_duration_sec("160s") == 160.0
    assert route_engine._parse_duration_sec(90) == 90.0
    assert route_engine._parse_duration_sec("abc") is None
    assert route_engine._parse_duration_sec(None) is None


def test_routes_api_matrix_without_key_returns_none():
    stops = [route_engine.Stop("D", 35.0, 139.0), route_engine.Stop("A", 35.1, 139.1)]
    assert route_engine.routes_api_matrix(stops, "") is None
    assert route_engine.google_distance_matrix(stops, "") is None
