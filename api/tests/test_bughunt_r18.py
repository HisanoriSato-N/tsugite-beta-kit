"""バグ報告 第18回（TP-BH18）の再現テスト。docs/TEST_PLAN.md §40。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目はすべて架空。
外部 API（Anthropic・Google）は呼ばない。画面側（01・04）は web/tests/bughunt_r18.test.mjs。
"""
from __future__ import annotations

import copy
import itertools
import random
from datetime import date

from app.engines import dashboard as dash
from app.engines import forecast as fe
from app.engines import slotting as s
from app.engines import wms


def _items(recs):
    st = s.item_storage_types(recs)
    freq = s.item_frequencies(recs, basis="lines")
    return [s.SlotItem(code=c, frequency=f, storage_type=st.get(c)) for c, (f, _) in freq.items()]


# --------------------------------------------------------------------------
# TP-BH18-02: 素朴配置が最適配置より少ない品目しか置かず、得になる提案に「歩く量が増えます」
# --------------------------------------------------------------------------
def test_tp_bh18_02_naive_places_same_items_no_false_warning():
    recs = ([{"item_code": "A", "qty": 1, "uom": "PL"}]
            + [{"item_code": "B", "qty": 1, "uom": "CS"}] * 10
            + [{"item_code": "C", "qty": 1, "uom": "CS"}] * 9)
    locs = [s.SlotLocation("1", "L1", 1, "case", 1), s.SlotLocation("2", "L2", 2, "case", 1),
            s.SlotLocation("3", "L3", 10, "piece", 1)]
    p = s.build_proposal(_items(recs), locs)
    assert len(p["placements"]) == 3
    assert p["travel_optimized"] == 38.0
    assert p["travel_naive"] == 38.0   # C も入れて同じ組で比べる
    assert p["warnings"] == []
    assert p["reduction_pct"] == 0.0


def test_tp_bh18_02b_random_naive_places_all_placed_items():
    """ランダムな棚・品目で、素朴配置は最適配置で置けた品目をすべて置く。"""
    rnd = random.Random(2)
    for _ in range(3000):
        locs = [
            s.SlotLocation(id=str(j), code=f"L{j}", io_distance=rnd.choice([1, 2, 3, 5, 8]),
                           storage_type=rnd.choice(["case", "piece"]), capacity=rnd.randint(1, 2),
                           hazard=rnd.choice([frozenset(), frozenset(), frozenset({"f"}), frozenset({"f", "c"})]))
            for j in range(rnd.randint(1, 6))
        ]
        items = [
            s.SlotItem(code=f"I{i}", frequency=rnd.choice([0, 1, 5, 10, 50]),
                       hazard=rnd.choice([frozenset(), frozenset(), frozenset({"f"}), frozenset({"c"})]),
                       storage_type=rnd.choice([None, "case", "piece"]))
            for i in range(rnd.randint(1, 8))
        ]
        p = s.build_proposal(copy.deepcopy(items), locs)
        placed = {x["item_code"] for x in p["placements"]}
        base = s.baseline_assign([it for it in items if it.code in placed], locs)
        assert len(base) == len(placed)


# --------------------------------------------------------------------------
# TP-BH18-03: 種類を問わない品目が、種類つき品目の唯一の棚を先に取る
# --------------------------------------------------------------------------
def test_tp_bh18_03_untyped_item_yields_only_case_slot():
    recs = [{"item_code": "A", "qty": 1, "uom": "PL"}] * 100 + [{"item_code": "B", "qty": 1, "uom": "CS"}]
    locs = [s.SlotLocation("1", "L1", 1, "case", 1), s.SlotLocation("2", "L2", 5, "piece", 1)]
    p = s.build_proposal(_items(recs), locs)
    assert sorted((x["item_code"], x["location_code"]) for x in p["placements"]) == [("A", "L2"), ("B", "L1")]
    assert p["unplaced"] == []


def _max_placeable(items, locs):
    slots = s._slots(locs, limit=len(items))
    best = 0
    # 小さい例だけ: 品目ごとに「置かない」か空きスロットの1つ、の全通り
    for choice in itertools.product(range(-1, len(slots)), repeat=len(items)):
        used = [c for c in choice if c >= 0]
        if len(used) != len(set(used)):
            continue
        if all(c < 0 or s._compatible(it, slots[c]) for it, c in zip(items, choice)):
            best = max(best, len(used))
    return best


def test_tp_bh18_03b_random_places_as_many_as_possible():
    """小さいランダムな例で、提案は置ける最大数の品目を置く（全通りと比べる）。"""
    rnd = random.Random(7)
    for _ in range(400):
        locs = [
            s.SlotLocation(id=str(j), code=f"L{j}", io_distance=rnd.choice([1, 2, 3, 5]),
                           storage_type=rnd.choice(["case", "piece", "pallet"]), capacity=1,
                           hazard=rnd.choice([frozenset(), frozenset({"f"})]))
            for j in range(rnd.randint(1, 4))
        ]
        items = [
            s.SlotItem(code=f"I{i}", frequency=rnd.choice([1, 5, 10, 50]),
                       hazard=rnd.choice([frozenset(), frozenset(), frozenset({"f"})]),
                       storage_type=rnd.choice([None, None, "case", "piece"]))
            for i in range(rnd.randint(1, 4))
        ]
        eff = s._effective_items(items, locs)
        p = s.build_proposal(copy.deepcopy(items), locs)
        assert len(p["placements"]) == _max_placeable(eff, locs)


# --------------------------------------------------------------------------
# TP-BH18-05: 総出荷数と差し引きの合計で丸め方が違い、無い返品 0.1 個が出る
# --------------------------------------------------------------------------
def test_tp_bh18_05_totals_use_same_rounding():
    recs = [{"ship_date": "2026-10-%02d" % k, "qty": q, "uom": "CS"} for k in (1, 2) for q in (0.5, 0.75)]
    w = wms.compute_workload(recs, {"PICK-CASE": {"std_sec": 10, "material_cost_jpy": 0}}, 1200)
    r = dash.build_dashboard(dash.filter_days(list(dash.merge_daily(w["by_date"]).values()), None, None),
                             today=date(2026, 10, 26))
    assert r["total_qty"] == r["total_picked_qty"] == 2.5


def test_tp_bh18_05b_returns_still_shown():
    days = [{"date": "2026-10-01", "qty": 1.25, "picked_qty": 2.25, "sec": 10, "cost": 1},
            {"date": "2026-10-02", "qty": 1.25, "picked_qty": 1.25, "sec": 10, "cost": 1}]
    r = dash.build_dashboard(days, today=date(2026, 10, 26))
    assert r["total_qty"] == 2.5
    assert r["total_picked_qty"] == 3.5


# --------------------------------------------------------------------------
# TP-BH18-06: 封入点数を備考の最初の「◯個/◯枚」で読む
# --------------------------------------------------------------------------
def test_tp_bh18_06_insert_count_reads_number_near_insert_keyword():
    assert wms.derive_flags("6個で1に小分け・チラシ同梱") == (False, 1, 6)
    assert wms.derive_flags("ギフト包装 化粧箱12個入り チラシ同梱") == (True, 1, 0)


def test_tp_bh18_06b_existing_insert_patterns_unchanged():
    assert wms.derive_flags("ラッピングしてチラシ3枚封入") == (True, 3, 0)
    assert wms.derive_flags("チラシ同梱 50枚")[1] == 50
    assert wms.derive_flags("同梱 2点")[1] == 2
    assert wms.derive_flags("封入物3点")[1] == 3
    assert wms.derive_flags("3枚同梱")[1] == 3
    assert wms.derive_flags("チラシ2枚とカタログ1部を同梱")[1] == 2
    assert wms.derive_flags("チラシ同梱")[1] == 1
    assert wms.derive_flags("5個で1に小分け") == (False, 0, 5)


# --------------------------------------------------------------------------
# TP-BH18-07: 在庫CSVの欠品フラグが全角・「有り」だと読めない／見当違いの理由
# --------------------------------------------------------------------------
_TODAY = date(2026, 10, 26)
_MAP = {"date": "日付", "item_code": "商品コード", "on_hand": "在庫数", "stockout": "欠品フラグ"}


def _rows(pairs):
    return [{"日付": f"2026-07-{20 + i:02d}", "商品コード": "A1", "在庫数": q, "欠品フラグ": f}
            for i, (q, f) in enumerate(pairs)]


def test_tp_bh18_07_fullwidth_and_ari_flags_are_stockout():
    good, skipped = fe.normalize_inventory_rows(
        _rows([("", "１"), ("", "ＴＲＵＥ"), ("", "有り"), ("", "1"), ("", "〇"), ("５", "１")]),
        _MAP, today=_TODAY)
    assert skipped == []
    assert len(good) == 6
    assert all(g["stockout"] for g in good)
    assert [g["on_hand"] for g in good] == [0.0, 0.0, 0.0, 0.0, 0.0, 5.0]


def test_tp_bh18_07b_unreadable_flag_reason():
    good, skipped = fe.normalize_inventory_rows(
        _rows([("", "たぶん"), ("", ""), ("abc", "1"), ("", "0")]), _MAP, today=_TODAY)
    assert good == [{"date": "2026-07-22", "item_code": "A1", "on_hand": 0.0, "stockout": True}]
    reasons = {x["row"]: x["reason"] for x in skipped}
    assert "欠品フラグ" in reasons[2] and "たぶん" in reasons[2]
    assert reasons[3] == "在庫数が数字ではありません"
    assert reasons[5] == "在庫数が数字ではありません"
