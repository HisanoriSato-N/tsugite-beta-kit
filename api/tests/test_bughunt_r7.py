"""バグ報告 第7回（TP-BH7）の再現テスト。docs/TEST_PLAN.md §20。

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
from app.engines import standard_time as st

from tests.helpers import _make_center

TODAY = date(2026, 10, 26)


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router
    from app.engines import ship_dates

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)
    monkeypatch.setattr(ship_dates, "today_jst", lambda: TODAY)


# --------------------------------------------------------------------------
# TP-BH7-06・10: 見積内訳書の「1個あたり見積単価 × 月の出荷数」が「月の総額」と合わない
# --------------------------------------------------------------------------
def _doc(rate, qty, sga, margin, *, occ=1.0, storage_units=0.0, storage_price=0.0, shipping=0.0):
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
    return res, qe.build_document(fields, lines)


def test_tp_bh7_10_shown_total_is_shown_price_times_qty():
    res, doc = _doc(10.2345, 10_000, 0.10, 0.10)
    # 修正 O4: 見積の総額も同じ規則（銭までの単価 × 数量）になり、122,814 → 122,800 で内訳書と一致。注記は不要
    assert res.per_unit_price_jpy == 12.2814 and res.total_jpy == 122_800
    s = doc["shown"]
    assert s["price"] == 12.28
    assert s["total"] == 122_800 == round(s["price"] * 10_000) == doc["total_jpy"]
    assert not any("表示した1個あたり見積単価" in n for n in doc["rounding_notes"])


def test_tp_bh7_06_shown_total_matches_for_many_quotes():
    rnd = random.Random(7)
    for _ in range(3000):
        qty = rnd.choice([1, 7, 100, 30_000, 123_457, 1_000_000])
        _res, doc = _doc(round(rnd.uniform(0.1, 300), 4), qty, rnd.choice([0, 0.1, 0.123]),
                         rnd.choice([0, 0.15, 0.2]), occ=rnd.choice([0.5, 1.0, 3.0]),
                         storage_units=rnd.choice([0, 10]), storage_price=rnd.choice([0, 5000.5]),
                         shipping=rnd.choice([0, 1000.0, 12.345]))
        s = doc["shown"]
        # 修正 O4: 円未満は四捨五入（Python の round は偶数への丸めなので共通の関数で確かめる）
        assert s["total"] == qe.monthly_total_jpy(s["price"], qty) == doc["total_jpy"], (s, qty)


def test_tp_bh7_06b_no_note_when_totals_already_agree():
    _res, doc = _doc(10.0, 1000, 0.10, 0.10)
    assert doc["shown"]["total"] == doc["total_jpy"] == 12_000
    assert not any("表示した1個あたり見積単価" in n for n in doc["rounding_notes"])


# --------------------------------------------------------------------------
# TP-BH7-07・13: 実測が1回だけでも「必要な観測数は1回・十分」と判定される
# --------------------------------------------------------------------------
def test_tp_bh7_07_single_observation_is_not_sufficient():
    o = st.observe([30.0])
    assert o.sample_n == 1 and o.required_n >= 2 and o.sufficient is False
    w = st.observation_warnings(o, 0.20)
    assert any("あと" in x for x in w)
    # 2回目以降は今までどおり式で判定する（ばらつきが大きいと足りない）
    assert st.observe([30.0, 90.0]).sufficient is False
    two = st.observe([30.0, 30.0])
    assert two.sufficient is True and two.required_n == 2


def test_tp_bh7_13_api_single_observation_warns(client):
    cid = _make_center(client)
    a = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "検品", "code": "INSPECT", "net_sec": 10}).json()
    r = client.post(f"/api/ops/activities/{a['id']}/observations",
                    json={"samples_sec": [20], "apply": False})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["sample_n"] == 1 and d["required_n"] >= 2 and d["sufficient"] is False
    assert any("あと" in w for w in d["warnings"])


# --------------------------------------------------------------------------
# TP-BH7-08: 容積を入れると「提案の置き方」が今より歩く量を増やす（削減率は0%に丸まる）
# --------------------------------------------------------------------------
def _sloc(code, io, cap=1):
    return se.SlotLocation(id=code, code=code, io_distance=io, capacity=cap)


def test_tp_bh7_08_volume_does_not_make_proposal_worse_than_current():
    locs = [_sloc("NEAR", 1), _sloc("FAR", 10)]
    items = [se.SlotItem("A", frequency=100, volume=1000), se.SlotItem("B", frequency=10, volume=1)]
    p = se.build_proposal(items, locs, current={"A": 1, "B": 10}, compare_with_current=True)
    assert p["travel_baseline"] == 200
    assert p["travel_optimized"] <= p["travel_baseline"]
    by = {x["item_code"]: x["location_code"] for x in p["placements"]}
    assert by == {"A": "NEAR", "B": "FAR"}
    assert p["recommended_moves"] == []


def test_tp_bh7_08b_volume_only_breaks_ties_of_same_frequency():
    locs = [_sloc("NEAR", 1), _sloc("FAR", 10)]
    items = [se.SlotItem("BIG", frequency=50, volume=0.5), se.SlotItem("SMALL", frequency=50, volume=0.02)]
    placements, _ = se.assign(items, locs)
    assert {x["item_code"]: x["location_code"] for x in placements} == {"SMALL": "NEAR", "BIG": "FAR"}
    # 登録済み（0.02）と未登録（1.0）が混ざっても、よく出る品目が近く
    items = [se.SlotItem("REG", frequency=5, volume=0.02), se.SlotItem("UNREG", frequency=80)]
    placements, _ = se.assign(items, locs)
    assert {x["item_code"]: x["location_code"] for x in placements}["UNREG"] == "NEAR"


def test_tp_bh7_08c_worse_proposal_is_reported(monkeypatch):
    locs = [_sloc("NEAR", 1), _sloc("FAR", 10)]

    def bad_assign(items, locations):
        by = {i.code: i for i in items}
        return ([
            {"item_code": "A", "item_name": None, "rank": "A", "frequency": by["A"].frequency,
             "location_id": "FAR", "location_code": "FAR", "io_distance": 10, "storage_type": "case"},
            {"item_code": "B", "item_name": None, "rank": "C", "frequency": by["B"].frequency,
             "location_id": "NEAR", "location_code": "NEAR", "io_distance": 1, "storage_type": "case"},
        ], [])

    monkeypatch.setattr(se, "assign", bad_assign)
    items = [se.SlotItem("A", frequency=100), se.SlotItem("B", frequency=10)]
    p = se.build_proposal(items, locs, current={"A": 1, "B": 10}, compare_with_current=True)
    assert p["travel_optimized"] > p["travel_baseline"]
    assert p["reduction_pct"] == 0.0
    assert any("歩く量が増えます" in w for w in p["warnings"])


# --------------------------------------------------------------------------
# TP-BH7-09: 移し替えの推奨に、ほかの品目がいる棚への移し替えが出る（どかす品目の損を引かない）
# --------------------------------------------------------------------------
def test_tp_bh7_09_swap_is_judged_as_a_pair():
    locs = [_sloc("NEAR", 1), _sloc("FAR", 10)]
    items = [se.SlotItem("A", frequency=10), se.SlotItem("B", frequency=100)]
    p = se.build_proposal(items, locs, current={"A": 1, "B": 10}, compare_with_current=True,
                          hourly_rate_jpy=3600, move_cost_jpy=300, horizon_days=30)
    rec = {m["item_code"]: m for m in p["recommended_moves"]}
    # B だけでなく、どかす A も同じ組で出す。組の得 = 27,000 − 2,700 − 600 = 23,700円
    assert set(rec) == {"A", "B"}
    assert rec["B"]["group_net_benefit_jpy"] == 23_700 == rec["A"]["group_net_benefit_jpy"]
    assert rec["B"]["group_size"] == 2
    assert rec["B"]["blocked"] is False


def test_tp_bh7_09b_move_into_slot_held_by_staying_item_is_not_recommended():
    locs = [_sloc("NEAR", 1), _sloc("FAR", 10)]
    # C は今 NEAR にいるが出荷がない（提案に入らない＝動かない）。B は NEAR に入れない
    items = [se.SlotItem("B", frequency=100)]
    p = se.build_proposal(items, locs, current={"B": 10, "C": 1}, compare_with_current=True,
                          hourly_rate_jpy=3600, move_cost_jpy=300, horizon_days=30)
    mv = {m["item_code"]: m for m in p["moves"]}
    assert mv["B"]["blocked"] is True and mv["B"]["recommend"] is False
    assert p["recommended_moves"] == []


def test_tp_bh7_09c_move_into_free_slot_is_unchanged():
    locs = [_sloc("NEAR", 1), _sloc("FAR", 10), _sloc("FAR2", 10)]
    items = [se.SlotItem("B", frequency=100), se.SlotItem("A", frequency=10)]
    p = se.build_proposal(items, locs, current={"B": 10, "A": 10}, compare_with_current=True,
                          hourly_rate_jpy=3600, move_cost_jpy=300, horizon_days=30)
    rec = {m["item_code"]: m for m in p["recommended_moves"]}
    assert set(rec) == {"B"}
    assert rec["B"]["net_benefit_jpy"] == 26_700 == rec["B"]["group_net_benefit_jpy"]
    assert rec["B"]["group_size"] == 1


def test_tp_bh7_09d_api_returns_group_fields(client):
    cid = _make_center(client, rate=3600)
    for code, io in (("NEAR", 1), ("FAR", 10)):
        assert client.post(f"/api/ops/centers/{cid}/locations",
                           json={"code": code, "io_distance": io}).status_code == 201
    r = client.post(f"/api/ops/centers/{cid}/slotting",
                    json={"current": {"A": 1, "B": 10}, "move_cost_jpy": 300})
    assert r.status_code == 400  # 出荷がない
    from tests.test_bughunt_r5 import _upload_wms

    csv = "伝票番号,出荷日,商品コード,数量\n" + "".join(
        f"D{i},2026-07-01,B,10\n" for i in range(10)) + "E1,2026-07-01,A,10\n"
    assert _upload_wms(client, cid, csv).status_code == 201
    r = client.post(f"/api/ops/centers/{cid}/slotting",
                    json={"current": {"A": 1, "B": 10}, "move_cost_jpy": 300})
    assert r.status_code == 200, r.text
    rec = {m["item_code"]: m for m in r.json()["recommended_moves"]}
    assert set(rec) == {"A", "B"} and rec["A"]["group_size"] == 2


# --------------------------------------------------------------------------
# TP-BH7-11: 作業の正味秒・資材費に Infinity を送ると保存され、作業一覧と時間単価が毎回 500
# --------------------------------------------------------------------------
@pytest.mark.parametrize("raw", [
    '{"name":"x","code":"PICK-CASE","net_sec":1e309}',
    '{"name":"x","code":"PICK-CASE","std_sec":1e309}',
    '{"name":"x","code":"PICK-CASE","material_cost_jpy":1e309}',
    '{"name":"x","code":"PICK-CASE","net_sec":NaN}',
    '{"name":"x","code":"PICK-CASE","net_sec":1e300}',
    '{"name":"x","code":"PICK-CASE","material_cost_jpy":1e300}',
])
def test_tp_bh7_11_activity_rejects_non_finite_and_huge(client, raw):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/activities", content=raw,
                    headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    assert client.get(f"/api/ops/centers/{cid}/activities").status_code == 200
    assert client.get(f"/api/ops/centers/{cid}/charge-rate").status_code == 200


@pytest.mark.parametrize("raw", [
    '{"material_cost_jpy":1e309}', '{"net_sec":1e309}', '{"std_sec":Infinity}', '{"net_sec":1e300}',
])
def test_tp_bh7_11b_activity_patch_rejects_non_finite_and_huge(client, raw):
    cid = _make_center(client)
    a = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "x", "code": "PICK-CASE", "net_sec": 10}).json()
    r = client.patch(f"/api/ops/activities/{a['id']}", content=raw,
                     headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    g = client.get(f"/api/ops/centers/{cid}/activities")
    assert g.status_code == 200 and g.json()[0]["net_sec"] == 10
    assert client.get(f"/api/ops/centers/{cid}/charge-rate").status_code == 200


def test_tp_bh7_11c_activity_upper_limits_are_saved(client):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "x", "code": "PICK-CASE", "net_sec": 86_400,
                          "material_cost_jpy": 1e9})
    assert r.status_code == 201, r.text
    assert client.get(f"/api/ops/centers/{cid}/activities").status_code == 200
    assert client.get(f"/api/ops/centers/{cid}/charge-rate").status_code == 200


# --------------------------------------------------------------------------
# TP-BH7-12: フロアの大きな座標・棚の I/O 距離 Infinity で棚一覧・フロアが 500
# --------------------------------------------------------------------------
def _loc_api(client, cid, code="A1", **kw):
    r = client.post(f"/api/ops/centers/{cid}/locations", json={"code": code, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_tp_bh7_12_floor_rejects_huge_coordinates(client):
    cid = _make_center(client)
    loc = _loc_api(client, cid)
    for body in (
        {"io_x": -1e308, "io_y": 0, "locations": [{"id": loc["id"], "x": 1e308, "y": 1e308}]},
        {"io_x": 0, "io_y": 0, "locations": [{"id": loc["id"], "x": 1e300, "y": 0}]},
    ):
        r = client.put(f"/api/ops/centers/{cid}/floor", json=body)
        assert r.status_code == 422, r.text
    raw = '{"io_x":0,"io_y":0,"locations":[{"id":"%s","x":Infinity,"y":0}]}' % loc["id"]
    r = client.put(f"/api/ops/centers/{cid}/floor", content=raw,
                   headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    assert client.get(f"/api/ops/centers/{cid}/locations").status_code == 200
    assert client.get(f"/api/ops/centers/{cid}/floor").status_code == 200


def test_tp_bh7_12b_location_io_distance_must_be_finite(client):
    cid = _make_center(client)
    for raw in ('{"code":"A2","io_distance":1e309}', '{"code":"A2","io_distance":1e300}'):
        r = client.post(f"/api/ops/centers/{cid}/locations", content=raw,
                        headers={"content-type": "application/json"})
        assert r.status_code == 422, r.text
    loc = _loc_api(client, cid, "A3", io_distance=5)
    r = client.patch(f"/api/ops/locations/{loc['id']}", content='{"io_distance":1e309}',
                     headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    g = client.get(f"/api/ops/centers/{cid}/locations")
    assert g.status_code == 200 and g.json()[0]["io_distance"] == 5


def test_tp_bh7_12c_floor_within_limits_is_saved(client):
    cid = _make_center(client)
    loc = _loc_api(client, cid)
    r = client.put(f"/api/ops/centers/{cid}/floor",
                   json={"io_x": 0, "io_y": 0, "locations": [{"id": loc["id"], "x": 30, "y": 40}]})
    assert r.status_code == 200, r.text
    g = client.get(f"/api/ops/centers/{cid}/locations").json()
    assert g[0]["io_distance"] == 50


# --------------------------------------------------------------------------
# TP-BH7-15: 在庫 CSV の「欠品数」の列を欠品フラグとして読む
# --------------------------------------------------------------------------
def test_tp_bh7_15_count_column_is_not_stockout_flag():
    m = fe.map_inventory_columns(["日付", "商品コード", "欠品数", "在庫数"])
    assert m["stockout"] is None and m["on_hand"] == "在庫数"
    rows = [{"日付": "2026-10-01", "商品コード": "X", "欠品数": "1", "在庫数": "100"},
            {"日付": "2026-10-02", "商品コード": "X", "欠品数": "3", "在庫数": "0"}]
    good, skipped = fe.normalize_inventory_rows(rows, m, today=TODAY)
    assert skipped == []
    by = {g["date"]: g for g in good}
    assert by["2026-10-01"]["stockout"] is False and by["2026-10-01"]["on_hand"] == 100
    for h in ("欠品数量", "欠品個数"):
        assert fe.map_inventory_columns(["日付", "商品コード", h, "在庫数"])["stockout"] is None


def test_tp_bh7_15b_flag_columns_still_map():
    for h in ("欠品フラグ", "欠品", "欠品有無", "stockout"):
        m = fe.map_inventory_columns(["日付", "商品コード", h, "在庫数"])
        assert m["stockout"] == h, h


def test_tp_bh7_06c_api_document_total_matches_shown_price(client):
    """報告の例（サンプルセンター・月30,000個）を API で作り、内訳書の総額 = 表示の単価 × 数量。"""
    r = client.post("/api/ops/demo-seed")
    assert r.status_code in (200, 201), r.text
    cid = r.json()["center"]["id"]
    body = {"pack_mix": {"case": 0.5, "piece": 0.5}, "split_unit": 5, "wrap": True, "insert_count": 1,
            "inspect": "sample", "pack": True, "monthly_qty": 30_000, "storage_units": 10,
            "storage_unit_price_jpy": 5_000, "sga_pct": 0.10, "margin_pct": 0.15,
            "cargo_value_per_unit_jpy": 1_000}
    q = client.post(f"/api/ops/centers/{cid}/quotes", json=body)
    assert q.status_code == 201, q.text
    d = client.get(f"/api/ops/quotes/{q.json()['id']}/document")
    assert d.status_code == 200, d.text
    doc = d.json()
    s = doc["shown"]
    assert s["total"] == round(s["price"] * 30_000)
    # 修正 O4: 見積の総額も同じ規則になり、内訳書の total_jpy・見積の応答と一致する
    assert doc["total_jpy"] == s["total"] == q.json()["total_jpy"]
