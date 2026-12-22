"""W9: 段3 棚並べ替え提案の精度のテスト。設計書 §11。

- 現配置を出荷明細の棚番（location_code）から自動で作る（最頻値・同数は棚コード昇順）。
- 品目の容積（品目マスタ）を COI に反映し、危険物区分を棚と照合する。
- 移動コスト・効果日数・秒/距離・頻度の基準・期間を API で指定できる。
"""
from __future__ import annotations

import pytest

from app.engines import slotting as se

from tests.helpers import _import_wms_sample, _make_center


def _loc(code, io, hazard=frozenset()):
    return se.SlotLocation(id=code, code=code, io_distance=io, hazard=hazard)


def _r(code, loc=None, qty=1.0, date="2026-07-16", name=None):
    return {"item_code": code, "item_name": name, "qty": qty, "location_code": loc,
            "ship_date": date}


# --------------------------------------------------------------------------
# engine
# --------------------------------------------------------------------------
def test_derive_current_uses_most_frequent_location_and_ties_by_code():
    locs = [_loc("A-01", 1), _loc("B-01", 5), _loc("Z-99", 10)]
    recs = (
        [_r("X", "Z-99")] * 3 + [_r("X", "A-01")]          # 最頻は Z-99
        + [_r("Y", "B-01"), _r("Y", "A-01")]                # 同数 → コード昇順で A-01
        + [_r("W", "Q-77")]                                 # 棚マスタにない棚番
        + [_r("V", None), _r("V", "  ")]                    # 棚番なし
        + [_r(None, "A-01")]                                # 商品コードなしは数えない
    )
    cp = se.derive_current_placement(recs, locs)
    assert cp.current == {"X": 10.0, "Y": 1.0}
    assert cp.location_by_item == {"X": "Z-99", "Y": "A-01"}
    assert cp.matched == 2
    assert cp.unmatched == [{"item_code": "W", "location_code": "Q-77"}]
    assert cp.missing == 1


def test_derive_current_strips_spaces_of_location_code():
    cp = se.derive_current_placement([_r("X", " A-01 ")], [_loc("A-01", 3)])
    assert cp.current == {"X": 3.0}


def test_item_frequencies_lines_vs_qty_change_order():
    # P は1行で大量（まとめ出荷）、Q は少量を何度も。
    recs = [_r("P", qty=100, name="品P")] + [_r("Q", qty=2, name="品Q") for _ in range(5)]
    by_qty = se.item_frequencies(recs, basis="qty")
    by_lines = se.item_frequencies(recs, basis="lines")
    assert by_qty == {"P": (100.0, "品P"), "Q": (10.0, "品Q")}
    assert by_lines == {"P": (1.0, "品P"), "Q": (5.0, "品Q")}
    locs = [_loc("近", 1), _loc("遠", 10)]

    def nearest(freqs):
        items = [se.SlotItem(code=c, frequency=f) for c, (f, _n) in freqs.items()]
        placements, _ = se.assign(items, locs)
        return min(placements, key=lambda p: p["io_distance"])["item_code"]

    assert nearest(by_qty) == "P"
    assert nearest(by_lines) == "Q"


def test_large_volume_raises_coi_and_is_placed_later():
    locs = [_loc("近", 1), _loc("遠", 10)]
    # TP-BH7-08 で仕様を変えた: 棚の容量はスロット数で数えるので、容積で頻度の順を逆にしない。
    # 容積（COI）は同じ頻度の品目どうしの順番にだけ効く。
    big = se.SlotItem("BIG", frequency=100, volume=50.0)
    small = se.SlotItem("SMALL", frequency=10, volume=1.0)
    assert se.coi(big.volume, big.frequency) == 0.5 > se.coi(small.volume, small.frequency) == 0.1
    placements, _ = se.assign([big, small], locs)
    assert {p["item_code"]: p["io_distance"] for p in placements} == {"BIG": 1, "SMALL": 10}
    # 同じ頻度なら容積の大きい品目を後回し
    placements, _ = se.assign([se.SlotItem("BIG", frequency=10, volume=50.0), small], locs)
    assert {p["item_code"]: p["io_distance"] for p in placements} == {"SMALL": 1, "BIG": 10}


def test_current_travel_numeric_example():
    cur = {"X": 10.0, "Y": 1.0}
    freq = {"X": 50.0, "Y": 5.0, "W": 1.0}
    assert se.current_travel(cur, freq) == 505.0                       # 50×10 + 5×1（W は数えない）
    assert se.current_travel(cur, freq, fallback={"W": 5.0}) == 510.0  # W は提案どおりとみなす


def test_build_proposal_compares_with_current_when_asked():
    locs = [_loc("l1", 1), _loc("l2", 10)]
    items = [se.SlotItem("A", frequency=1), se.SlotItem("Z", frequency=100)]
    cur = {"Z": 10, "A": 1}
    naive = se.build_proposal(items, locs, current=cur)
    assert naive["baseline_source"] == "naive" and naive["travel_baseline"] == 1001.0
    assert naive["travel_current"] == 1001.0   # 現配置 Z×10 + A×1
    items = [se.SlotItem("A", frequency=1), se.SlotItem("Z", frequency=100)]
    prop = se.build_proposal(items, locs, current=cur, compare_with_current=True)
    assert prop["baseline_source"] == "current"
    assert prop["travel_baseline"] == 1001.0 and prop["travel_naive"] == 1001.0
    assert prop["travel_optimized"] == 110.0
    # 現配置がない → 素朴配置のまま
    items = [se.SlotItem("A", frequency=1), se.SlotItem("Z", frequency=100)]
    none = se.build_proposal(items, locs, compare_with_current=True)
    assert none["baseline_source"] == "naive" and none["travel_current"] is None


def test_reslotting_uses_frequency_per_day():
    placements = [{"item_code": "Z", "frequency": 700, "io_distance": 1, "location_code": "近"}]
    one = se.reslotting_moves(placements, {"Z": 10}, hourly_rate_jpy=1200, move_cost_jpy=0,
                              horizon_days=30, period_days=1)
    seven = se.reslotting_moves(placements, {"Z": 10}, hourly_rate_jpy=1200, move_cost_jpy=0,
                                horizon_days=30, period_days=7)
    # 700回/7日 = 100回/日 × 9 × 30日 = 27000秒 → 9000円
    assert seven[0]["saved_sec"] == 27000.0 and seven[0]["saved_cost_jpy"] == 9000.0
    assert one[0]["saved_sec"] == 7 * 27000.0


def test_period_days_of():
    recs = [_r("X", date="2026-07-01"), _r("X", date="2026-07-07"), _r("X", date="(日付なし)")]
    assert se.period_days_of(recs) == 7
    # 日数は「指定した期間 ∩ 実際に出荷がある期間」（TP-BH6-06 で仕様を変更。以前は指定の端をそのまま使った）
    assert se.period_days_of(recs, "2026-07-03", "2026-07-30") == 5
    assert se.period_days_of(recs, None, "2026-07-10") == 7
    assert se.period_days_of(recs, "2026-06-01", "2026-06-30") == 1   # 重なりなし
    assert se.period_days_of([]) == 1


def test_parse_flags():
    assert se.parse_flags(None) == frozenset()
    assert se.parse_flags(" flammable, cold ,") == frozenset({"flammable", "cold"})
    assert se.parse_flags("flammable、ｃｏｌｄ") == frozenset({"flammable", "cold"})


def test_item_master_csv_mapping_and_rows():
    headers = ["商品コード", "商品名", "容積(㎥)", "危険物区分"]
    m = se.map_item_master_columns(headers)
    assert m == {"item_code": "商品コード", "item_name": "商品名",
                 "unit_volume": "容積(㎥)", "hazard_flags": "危険物区分"}
    rows = [
        {"商品コード": "A1", "商品名": "お茶", "容積(㎥)": "0.02", "危険物区分": ""},
        {"商品コード": "", "商品名": "名なし", "容積(㎥)": "1", "危険物区分": ""},
        {"商品コード": "B2", "商品名": "", "容積(㎥)": "abc", "危険物区分": ""},
        {"商品コード": "C3", "商品名": "", "容積(㎥)": "0", "危険物区分": ""},
        {"商品コード": "D4", "商品名": "灯油", "容積(㎥)": "", "危険物区分": "flammable"},
        {"商品コード": "A1", "商品名": "お茶（新）", "容積(㎥)": "１,２", "危険物区分": ""},
    ]
    good, skipped = se.parse_item_master_rows(rows, m)
    assert good == [
        {"item_code": "A1", "item_name": "お茶（新）", "unit_volume": 12.0, "hazard_flags": None},
        {"item_code": "D4", "item_name": "灯油", "unit_volume": None, "hazard_flags": "flammable"},
    ]
    assert [s["line"] for s in skipped] == [3, 4, 5]
    assert se.map_item_master_columns(["SKU", "volume"])["item_code"] == "SKU"
    assert se.map_item_master_columns(["品名", "数量"])["item_code"] is None


# --------------------------------------------------------------------------
# api
# --------------------------------------------------------------------------
# X: 出荷が多いのに遠い Z-99、Y: 少ないのに近い A-01、W: 棚マスタにない棚番、V: 棚番なし
_CSV_LOC = (
    "伝票番号,出荷日,商品コード,商品名,数量,棚番\n"
    "D1,20260716,X,品X,10,Z-99\n"
    "D2,20260716,X,品X,10,Z-99\n"
    "D3,20260716,X,品X,10,Z-99\n"
    "D4,20260716,X,品X,10,Z-99\n"
    "D5,20260716,X,品X,10,A-02\n"
    "D6,20260716,Y,品Y,5,A-01\n"
    "D7,20260716,W,品W,1,Q-77\n"
    "D8,20260716,V,品V,1,\n"
).encode("utf-8")


def _setup(client):
    cid = _make_center(client)
    for code, io in [("A-01", 1), ("A-02", 2), ("B-01", 5), ("Z-99", 10)]:
        r = client.post(f"/api/ops/centers/{cid}/locations", json={"code": code, "io_distance": io})
        assert r.status_code == 201, r.text
    r = client.post(f"/api/ops/centers/{cid}/wms-imports",
                    files={"file": ("loc.csv", _CSV_LOC, "text/csv")})
    assert r.status_code == 201, r.text
    assert r.json()["mapping"]["location_code"] == "棚番"
    return cid


def test_slotting_auto_current_from_wms(client):
    cid = _setup(client)
    r = client.post(f"/api/ops/centers/{cid}/slotting", json={})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["current_source"] == "wms"
    assert b["current_matched"] == 2 and b["current_missing"] == 1
    assert b["current_unmatched"] == [{"item_code": "W", "location_code": "Q-77"}]
    assert b["current_unmatched_count"] == 1
    assert b["baseline_source"] == "current"
    # 出荷数: X50 Y5 W1 V1。提案 X→1 Y→2 W→5 V→10 = 50+10+5+10 = 75
    assert b["travel_optimized"] == 75.0
    # 現配置: X50×10 + Y5×1、W・V は提案どおり（5・10）= 500+5+5+10 = 520
    assert b["travel_current"] == 520.0 and b["travel_baseline"] == 520.0
    assert b["travel_naive"] == 303.0   # コード順 V,W,X,Y → 1,2,5,10
    assert b["reduction_pct"] == round((520 - 75) / 520, 4)
    assert b["period_days"] == 1 and b["params"]["period_days"] == 1
    rec = {m["item_code"]: m for m in b["recommended_moves"]}
    # X: 50回/日 × 9 × 1秒 × 30日のうち稼働日（平日の1日分だけなので 30×5/7 日。TP-BH11-06 で変更）
    #    = 9642.86秒 → 3214.29円 − 300円 = 2914.29円（以前は暦日 30日で 4200円）
    assert b["params"]["period_work_days"] == 1 and b["params"]["work_days_per_week"] == 5
    assert rec["X"]["net_benefit_jpy"] == 2914.29 and rec["X"]["to_location"] == "A-01"
    # Y は近い棚から遠くなる（単独では損）が、X を A-01 に入れるには Y をどかす必要がある。
    # 組（X と Y）の得で推奨する（TP-BH7-09）
    assert rec["Y"]["net_benefit_jpy"] < 0 and rec["Y"]["group_size"] == 2
    # 組の合計は丸める前の値から出すので、表示した2行の和と1銭ずれることがある
    assert rec["X"]["group_net_benefit_jpy"] == pytest.approx(2914.29 + rec["Y"]["net_benefit_jpy"], abs=0.011)
    assert b["volume_source"] == "default" and b["volume_items"] == 0
    assert b["params"]["frequency_basis"] == "qty"


def test_slotting_without_location_code_keeps_previous_values(client):
    cid = _make_center(client)
    client.post(f"/api/ops/centers/{cid}/locations", json={"code": "A-01", "io_distance": 1})
    client.post(f"/api/ops/centers/{cid}/locations", json={"code": "Z-99", "io_distance": 10})
    _import_wms_sample(client, cid)
    b = client.post(f"/api/ops/centers/{cid}/slotting", json={}).json()
    assert b["current_source"] == "none" and b["baseline_source"] == "naive"
    assert b["current_missing"] == 2 and b["travel_current"] is None
    assert b["travel_baseline"] == 252.0 and b["travel_optimized"] == 144.0
    assert b["moves"] == []


def test_slotting_request_current_has_priority(client):
    cid = _setup(client)
    b = client.post(f"/api/ops/centers/{cid}/slotting",
                    json={"current": {"X": 1, "Y": 10}}).json()
    assert b["current_source"] == "request" and b["current_matched"] == 2
    assert b["current_unmatched"] == []
    # X はもう一番近い → 推奨なし
    assert all(m["item_code"] != "X" for m in b["recommended_moves"])
    off = client.post(f"/api/ops/centers/{cid}/slotting", json={"auto_current": False}).json()
    assert off["current_source"] == "none" and off["baseline_source"] == "naive"


def test_move_cost_is_monotonic_and_zero_seconds_means_no_moves(client):
    cid = _setup(client)
    counts = []
    for cost in [0, 1000, 4000, 4500, 100000]:
        b = client.post(f"/api/ops/centers/{cid}/slotting", json={"move_cost_jpy": cost}).json()
        counts.append(len(b["recommended_moves"]))
    assert counts == sorted(counts, reverse=True) and counts[0] >= 1 and counts[-1] == 0
    b = client.post(f"/api/ops/centers/{cid}/slotting", json={"sec_per_distance": 0}).json()
    assert b["recommended_moves"] == []
    # 効果日数を延ばすと便益が増える
    short = client.post(f"/api/ops/centers/{cid}/slotting", json={"horizon_days": 1}).json()
    long = client.post(f"/api/ops/centers/{cid}/slotting", json={"horizon_days": 365}).json()
    assert len(long["recommended_moves"]) >= len(short["recommended_moves"])


def test_slotting_basis_period_and_validation(client):
    cid = _setup(client)
    lines = client.post(f"/api/ops/centers/{cid}/slotting",
                        json={"frequency_basis": "lines"}).json()
    freq = {p["item_code"]: p["frequency"] for p in lines["placements"]}
    assert freq == {"X": 5.0, "Y": 1.0, "W": 1.0, "V": 1.0}
    r = client.post(f"/api/ops/centers/{cid}/slotting",
                    json={"date_from": "2026-07-01", "date_to": "2026-07-31"})
    # 出荷は1日だけなので、期間を7月いっぱいにしても集計日数は1日（TP-BH6-06）
    assert r.status_code == 200 and r.json()["period_days"] == 1
    r = client.post(f"/api/ops/centers/{cid}/slotting", json={"date_from": "2026-08-01"})
    assert r.status_code == 400 and "期間" in r.json()["detail"]
    r = client.post(f"/api/ops/centers/{cid}/slotting", json={"date_from": "2026/07/01"})
    assert r.status_code == 400 and "2026-10-25" in r.json()["detail"]
    r = client.post(f"/api/ops/centers/{cid}/slotting",
                    json={"date_from": "2026-07-31", "date_to": "2026-07-01"})
    assert r.status_code == 400
    for bad in [{"sec_per_distance": 61}, {"horizon_days": 0}, {"horizon_days": 366},
                {"move_cost_jpy": -1}, {"frequency_basis": "weight"}]:
        assert client.post(f"/api/ops/centers/{cid}/slotting", json=bad).status_code == 422, bad


def test_item_master_volume_and_hazard_change_placement(client):
    cid = _setup(client)
    # X の容積を大きくしても、棚はスロット数で数えるので一番近い棚は出荷の多い X のまま
    # （TP-BH7-08 で仕様を変えた。容積で頻度の順を逆にすると歩く量が増えるだけ）
    r = client.put(f"/api/ops/centers/{cid}/items",
                   json={"rows": [{"item_code": "X", "unit_volume": 100}]})
    assert r.status_code == 200, r.text
    b = client.post(f"/api/ops/centers/{cid}/slotting", json={}).json()
    near = min(b["placements"], key=lambda p: p["io_distance"])
    assert near["item_code"] == "X"
    assert b["travel_optimized"] <= b["travel_baseline"]
    assert b["volume_source"] == "master" and b["volume_items"] == 1
    # 危険物区分: Y を flammable にすると、flammable 棚（B-01 に設定）にしか置けない
    loc = next(l for l in client.get(f"/api/ops/centers/{cid}/locations").json()
               if l["code"] == "B-01")
    client.patch(f"/api/ops/locations/{loc['id']}", json={"hazard_flags": "flammable"})
    client.put(f"/api/ops/centers/{cid}/items",
               json={"rows": [{"item_code": "Y", "hazard_flags": "flammable"}]})
    b = client.post(f"/api/ops/centers/{cid}/slotting", json={}).json()
    y = next(p for p in b["placements"] if p["item_code"] == "Y")
    assert y["location_code"] == "B-01"


def test_item_master_crud(client):
    cid = _setup(client)
    items = client.get(f"/api/ops/centers/{cid}/items").json()
    # 出荷実績のある4品目（未登録）。出荷回数の多い順
    assert [i["item_code"] for i in items][0] == "X"
    assert len(items) == 4 and not any(i["registered"] for i in items)
    assert next(i for i in items if i["item_code"] == "X")["lines"] == 5

    r = client.put(f"/api/ops/centers/{cid}/items", json={"rows": [
        {"item_code": "X", "unit_volume": 0.5, "hazard_flags": "cold, flammable"},
        {"item_code": "NEW", "item_name": "新品", "unit_volume": 2},
    ]})
    assert r.status_code == 200, r.text
    by = {i["item_code"]: i for i in r.json()}
    assert len(by) == 5
    assert by["X"]["registered"] and by["X"]["unit_volume"] == 0.5
    assert by["X"]["hazard_flags"] == "cold,flammable" and by["X"]["item_name"] == "品X"
    assert by["NEW"]["lines"] == 0 and by["NEW"]["registered"]
    # 上書き（容積を空に戻す）
    by = {i["item_code"]: i for i in client.put(
        f"/api/ops/centers/{cid}/items", json={"rows": [{"item_code": "X"}]}).json()}
    assert by["X"]["unit_volume"] is None and by["X"]["item_name"] == "品X"
    assert client.get(f"/api/ops/centers/{cid}/readiness").json()["item_masters"] == 2

    # 入力の誤り
    r = client.put(f"/api/ops/centers/{cid}/items",
                   json={"rows": [{"item_code": "X"}, {"item_code": "X"}]})
    assert r.status_code == 400 and "同じ商品コード" in r.json()["detail"]
    assert client.put(f"/api/ops/centers/{cid}/items",
                      json={"rows": [{"item_code": "X", "unit_volume": 0}]}).status_code == 422
    assert client.put(f"/api/ops/centers/{cid}/items",
                      json={"rows": [{"item_code": "  "}]}).status_code == 422

    # 削除（冪等）
    assert client.delete(f"/api/ops/centers/{cid}/items/NEW").status_code == 204
    assert client.delete(f"/api/ops/centers/{cid}/items/NEW").status_code == 204
    assert "NEW" not in {i["item_code"] for i in client.get(f"/api/ops/centers/{cid}/items").json()}

    missing = "00000000-0000-0000-0000-000000000000"
    assert client.get(f"/api/ops/centers/{missing}/items").status_code == 404
    assert client.put(f"/api/ops/centers/{missing}/items", json={"rows": []}).status_code == 404
    r = client.delete(f"/api/ops/centers/{missing}/items/X")
    assert r.status_code == 404 and "センター" in r.json()["detail"]


def test_item_master_csv_upload(client):
    cid = _setup(client)
    csv = (
        "商品コード,商品名,容積,危険物区分\n"
        "X,品X,0.3,\n"
        ",名なし,1,\n"
        "Y,品Y,だめ,\n"
        "Z,灯油,,flammable\n"
    ).encode("cp932")
    r = client.post(f"/api/ops/centers/{cid}/items/upload",
                    files={"file": ("items.csv", csv, "text/csv")})
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["rows_read"] == 4 and b["upserted"] == 2 and b["skipped"] == 2
    assert [s["line"] for s in b["skipped_rows"]] == [3, 4]
    by = {i["item_code"]: i for i in client.get(f"/api/ops/centers/{cid}/items").json()}
    assert by["X"]["unit_volume"] == 0.3 and by["Z"]["hazard_flags"] == "flammable"

    r = client.post(f"/api/ops/centers/{cid}/items/upload",
                    files={"file": ("bad.csv", "品名,数量\nお茶,1\n".encode(), "text/csv")})
    assert r.status_code == 400 and "商品コードの列が見つかりません" in r.json()["detail"]
    r = client.post(f"/api/ops/centers/{cid}/items/upload",
                    files={"file": ("empty.csv", b"", "text/csv")})
    assert r.status_code == 400


def test_heatmap_current_mode(client):
    cid = _setup(client)
    locs = {l["code"]: l["id"] for l in client.get(f"/api/ops/centers/{cid}/locations").json()}
    cur = client.get(f"/api/ops/centers/{cid}/heatmap", params={"mode": "current"})
    assert cur.status_code == 200, cur.text
    cur = cur.json()
    assert cur["mode"] == "current"
    by = {c["location_id"]: c for c in cur["cells"]}
    # X の今の棚。X は 50/57 ≒ 88% で、以前の rank_items は B と出していた。いちばん出る品目は
    # 必ず A（ABC 分析・需要予測と同じ規則。TP-BH3-05 で期待を B → A に変更）
    assert by[locs["Z-99"]]["frequency"] == 50.0 and by[locs["Z-99"]]["rank"] == "A"
    assert by[locs["A-01"]]["frequency"] == 5.0
    assert by[locs["B-01"]]["frequency"] == 0.0
    opt = client.get(f"/api/ops/centers/{cid}/heatmap").json()
    assert opt["mode"] == "optimized"
    assert {c["location_id"]: c for c in opt["cells"]}[locs["A-01"]]["frequency"] == 50.0
    assert client.get(f"/api/ops/centers/{cid}/heatmap",
                      params={"mode": "x"}).status_code == 422


def test_demo_seed_has_item_volumes_and_auto_current_moves(client):
    r = client.post("/api/ops/demo-seed", json={})
    assert r.status_code in (200, 201), r.text
    body = r.json()
    assert body["seed_version"] == "2026.10-ops5"
    assert body["counts"]["item_masters"] == 10
    cid = body["center"]["id"]
    b = client.post(f"/api/ops/centers/{cid}/slotting", json={}).json()
    assert b["current_source"] == "wms" and b["baseline_source"] == "current"
    assert b["current_matched"] == 10 and b["current_unmatched"] == [] and b["current_missing"] == 0
    assert b["volume_source"] == "master" and b["volume_items"] == 10
    assert b["recommended_moves"] and b["reduction_pct"] > 0
    assert b["period_days"] > 700   # 2年分
    lines = client.post(f"/api/ops/centers/{cid}/slotting",
                        json={"frequency_basis": "lines", "move_cost_jpy": 3000}).json()
    assert lines["recommended_moves"]
    heat = client.get(f"/api/ops/centers/{cid}/heatmap", params={"mode": "current"}).json()
    assert heat["max_frequency"] > 0
    # 2回目は補うだけ（品目マスタは増えない）
    again = client.post("/api/ops/demo-seed", json={}).json()
    assert again["counts"]["item_masters"] == 10
