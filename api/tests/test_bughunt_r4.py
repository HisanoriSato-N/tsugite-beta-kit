"""バグ報告 第4回（TP-BH4）の再現テスト。docs/TEST_PLAN.md §17。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・人名はすべて架空。
外部 API（Anthropic・Google）は呼ばない（WMS の列対応はキーワード一致）。
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.engines import dashboard as de
from app.engines import slotting as se

from tests.helpers import _make_center, _make_manual_with_video


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)


def _upload_wms(client, cid, csv: str, *, name="s.csv"):
    return client.post(
        f"/api/ops/centers/{cid}/wms-imports",
        files={"file": (name, csv.encode("utf-8"), "text/csv")},
    )


# --------------------------------------------------------------------------
# TP-BH4-01: 棚の種類（パレット／ケース／バラ）を棚最適化が使わない
# --------------------------------------------------------------------------
def test_tp_bh4_01_demo_places_items_on_matching_storage_type(client):
    r = client.post("/api/ops/demo-seed")
    assert r.status_code == 201, r.text
    cid = r.json()["center"]["id"]
    s = client.post(f"/api/ops/centers/{cid}/slotting", json={})
    assert s.status_code == 200, s.text
    body = s.json()
    locs = {l["code"]: l["storage_type"] for l in client.get(f"/api/ops/centers/{cid}/locations").json()}
    got = {p["item_code"]: p["location_code"] for p in body["placements"]}
    assert got["I-951"] == "P-01"                         # 保存水（荷姿 PL）はパレット棚
    assert locs[got["F-620"]] == "piece"                  # 荷姿 PC はバラ棚
    # M1（ops5）: C-310・E-515 もバラ（PC）出荷になった
    want = {"I-951": "pallet", "F-620": "piece", "C-310": "piece", "E-515": "piece"}
    for code, loc in got.items():
        assert locs[loc] == want.get(code, "case"), (code, loc)
    assert body["unplaced"] == []
    assert not [m for m in body["recommended_moves"] if m["item_code"] == "I-951"]


def test_tp_bh4_01b_unplaced_when_matching_shelves_are_full():
    items = [
        se.SlotItem(code="P1", frequency=10.0, storage_type="pallet"),
        se.SlotItem(code="P2", frequency=5.0, storage_type="pallet"),
        se.SlotItem(code="C1", frequency=1.0, storage_type="case"),
    ]
    locs = [
        se.SlotLocation(id="1", code="C-01", io_distance=1.0, storage_type="case"),
        se.SlotLocation(id="2", code="C-02", io_distance=2.0, storage_type="case"),
        se.SlotLocation(id="3", code="P-01", io_distance=9.0, storage_type="pallet"),
    ]
    out = se.build_proposal(items, locs)
    got = {p["item_code"]: p["location_code"] for p in out["placements"]}
    assert got == {"P1": "P-01", "C1": "C-01"}
    assert out["unplaced"] == [{"item_code": "P2", "item_name": None, "rank": "C", "storage_type": "pallet",
                                "reason": "置ける棚が足りません"}]  # reason は TP-BH15-11 で追加


def test_tp_bh4_01c_no_shelf_of_that_type_means_no_constraint():
    # 棚がすべてケース（既定）で、荷姿の列が無い WMS（全行 PC）でも止まらない
    items = [se.SlotItem(code="A", frequency=3.0, storage_type="piece"),
             se.SlotItem(code="B", frequency=1.0, storage_type="piece")]
    locs = [se.SlotLocation(id="1", code="A-01", io_distance=1.0),
            se.SlotLocation(id="2", code="A-02", io_distance=2.0)]
    out = se.build_proposal(items, locs)
    assert {p["item_code"]: p["location_code"] for p in out["placements"]} == {"A": "A-01", "B": "A-02"}
    assert out["unplaced"] == []


def test_tp_bh4_01d_item_storage_types_uses_most_common_uom():
    recs = [
        {"item_code": "X", "uom": "PL", "qty": 1}, {"item_code": "X", "uom": "PL", "qty": 1},
        {"item_code": "X", "uom": "CS", "qty": 1},
        {"item_code": "Y", "uom": "BL", "qty": 2},
        {"item_code": "Z", "uom": "PC", "qty": 1}, {"item_code": "Z", "uom": "PL", "qty": -1},
    ]
    assert se.item_storage_types(recs) == {"X": "pallet", "Y": "case", "Z": "piece"}


# --------------------------------------------------------------------------
# TP-BH4-04: 出荷数量の合計がマイナスの品目で、削減率が100%を超える
# --------------------------------------------------------------------------
def _neg_records():
    recs = []
    recs += [{"item_code": "A", "qty": 10} for _ in range(5)]
    recs += [{"item_code": "B", "qty": 5} for _ in range(5)]
    recs += [{"item_code": "0Z", "qty": -20} for _ in range(3)]
    return recs


def _neg_locs():
    return [se.SlotLocation(id=str(i), code=f"L{i}", io_distance=d) for i, d in enumerate((1.0, 5.0, 10.0))]


def test_tp_bh4_04_negative_qty_does_not_push_reduction_over_100pct():
    freqs = se.item_frequencies(_neg_records(), basis="qty")
    assert freqs["0Z"][0] == 0.0                  # 合計が負なら0
    assert freqs["A"][0] == 50.0 and freqs["B"][0] == 25.0
    items = [se.SlotItem(code=c, frequency=f) for c, (f, _n) in freqs.items()]
    out = se.build_proposal(items, _neg_locs(), current={"A": 10.0, "B": 5.0, "0Z": 1.0})
    assert 0.0 <= out["reduction_pct"] <= 1.0
    assert out["travel_optimized"] >= 0 and out["travel_naive"] >= 0
    # 近い棚へ移す案は損得が正（負の頻度で逆転しない）
    a = next(m for m in out["moves"] if m["item_code"] == "A")
    assert a["saved_sec"] > 0


def test_tp_bh4_04b_lines_counts_only_positive_rows():
    recs = _neg_records() + [{"item_code": "A", "qty": 0}]
    freqs = se.item_frequencies(recs, basis="lines")
    assert freqs["A"][0] == 5.0 and freqs["B"][0] == 5.0 and freqs["0Z"][0] == 0.0


def test_tp_bh4_04c_reduction_pct_is_capped():
    assert se.reduction_pct(440.0, -425.0) == 1.0


# --------------------------------------------------------------------------
# TP-BH4-05: 期間「全部」で '(日付なし)' が平均・σに入り、本当の外れ日が出ない
# --------------------------------------------------------------------------
def _dash_rows():
    start = date(2026, 9, 1)
    rows = []
    for i in range(20):
        cost = 10000.0 if i % 2 == 0 else 10200.0       # 100円/個・102円/個
        rows.append({"date": (start + timedelta(days=i)).isoformat(), "qty": 100.0, "sec": 3600.0, "cost": cost})
    rows.append({"date": (start + timedelta(days=20)).isoformat(), "qty": 100.0, "sec": 3600.0, "cost": 11000.0})
    rows.append({"date": "(日付なし)", "qty": 5.0, "sec": 60.0, "cost": 3000.0})   # 600円/個
    return rows


def test_tp_bh4_05_undated_row_is_not_in_sigma_stats():
    rows = _dash_rows()
    daily = de.filter_days(rows, None, None)            # 画面の「全部」
    out = de.build_dashboard(daily)
    st = out["stats"]["cost_per_unit_jpy"]
    assert st["n"] == 21
    assert "2026-09-21" in out["anomaly_days"]          # 110円/個の日は外れ
    assert "(日付なし)" not in out["anomaly_days"]
    assert out["undated_days"] == 1
    assert out["total_qty"] == 2105.0                   # 合計には入れる


def test_tp_bh4_05b_dashboard_api_reports_undated_days(client):
    cid = _make_center(client)
    lines = ["伝票番号,出荷日,商品コード,数量,荷姿"]
    for i in range(10):
        lines.append(f"D{i},2026-09-{i + 1:02d},A1,10,ケース")
    lines.append("D99,,A1,5,ケース")
    assert _upload_wms(client, cid, "\n".join(lines) + "\n").status_code == 201
    body = client.get(f"/api/ops/centers/{cid}/dashboard").json()
    assert "(日付なし)" not in body["anomaly_days"]
    assert body["undated_days"] == (1 if any(d["date"] == "(日付なし)" for d in body["days"]) else 0)


# --------------------------------------------------------------------------
# TP-BH4-06: 出荷日 9999/12/31 の行が1行あるだけで需要予測が 500
# --------------------------------------------------------------------------
def _forecast_csv(extra: str) -> str:
    lines = ["出荷日,商品コード,数量,荷姿"]
    d = date(2025, 1, 6)
    while d <= date(2025, 8, 29):
        if d.weekday() < 5:
            for k, q in (("SKU0", 10), ("SKU1", 20), ("SKU2", 5)):
                lines.append(f"{d.strftime('%Y/%m/%d')},{k},{q + d.day % 3},CS")
        d += timedelta(days=1)
    lines.append(extra)
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("bad", ["9999/12/31", "2062/10/05"])
def test_tp_bh4_06_far_future_ship_date_is_skipped(client, monkeypatch, bad):
    import app.routers.forecast as forecast_router

    monkeypatch.setattr(forecast_router, "_today", lambda: date(2025, 9, 1))
    cid = _make_center(client)
    assert _upload_wms(client, cid, _forecast_csv(f"{bad},SKU0,1,OX")).status_code == 201
    run = client.post(f"/api/forecast/centers/{cid}/run", json={})
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["as_of_week"] == "2025-09-01"
    assert any("先の日付" in w for w in body["warnings"])
    assert all(it["next4_qty"] > 0 for it in body["items"])
    assert client.get(f"/api/forecast/centers/{cid}/report").status_code == 200
    assert client.get(f"/api/forecast/centers/{cid}/items/SKU1/detail").status_code == 200


def test_tp_bh4_06b_near_future_rows_are_kept():
    from app.engines import forecast as fe

    recs = [{"ship_date": "2025-09-10"}, {"ship_date": "2025-09-20"}, {"ship_date": "bad"}]
    kept, dropped, ex = fe.drop_future_rows(recs, today=date(2025, 9, 1))
    assert [r["ship_date"] for r in kept] == ["2025-09-10", "bad"]   # 14日先までは残す
    assert (dropped, ex) == (1, "2025-09-20")


# --------------------------------------------------------------------------
# TP-BH4-07: CSV では容積 1,000,000 超を登録できるのに、画面の保存（PUT）は 422
# --------------------------------------------------------------------------
def test_tp_bh4_07_large_volume_from_csv_can_be_saved_again(client):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/items/upload",
                    files={"file": ("m.csv", "商品コード,容積,危険物区分\nPAL1,1815000,\n".encode(), "text/csv")})
    assert r.status_code == 201, r.text
    put = client.put(f"/api/ops/centers/{cid}/items", json={"rows": [
        {"item_code": "PAL1", "unit_volume": 1815000, "hazard_flags": "flammable"},
    ]})
    assert put.status_code == 200, put.text
    row = next(x for x in put.json() if x["item_code"] == "PAL1")
    assert row["unit_volume"] == 1815000 and row["hazard_flags"] == "flammable"


def test_tp_bh4_07b_same_upper_limit_for_csv_and_put(client):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/items/upload",
                    files={"file": ("m.csv", "商品コード,容積\nBIG,2000000000\n".encode(), "text/csv")})
    assert r.status_code == 201, r.text
    assert r.json()["upserted"] == 0
    assert r.json()["skipped_rows"][0]["reason"].startswith("容積が大きすぎます")
    put = client.put(f"/api/ops/centers/{cid}/items",
                     json={"rows": [{"item_code": "BIG", "unit_volume": 2000000000}]})
    assert put.status_code == 422


# --------------------------------------------------------------------------
# TP-BH4-08: 同じ日に名前・URL を変えても、催促文面が古いまま返る
# --------------------------------------------------------------------------
def test_tp_bh4_08_reminder_regenerated_when_name_or_link_changes(client):
    mid, _ = _make_manual_with_video(client)
    lid = client.post("/api/learning/learners", json={"name": "山田太朗（架空）"}).json()["id"]
    a = client.post("/api/learning/assignments", json={"manual_id": str(mid), "learner_ids": [lid]})
    assert a.status_code == 201, a.text
    first = client.post("/api/learning/reminders/draft", json={
        "manual_id": str(mid), "style": "line", "base_url": "https://preview.example.com"}).json()
    assert "山田太朗" in first["drafts"][0]["message"]
    assert client.patch(f"/api/learning/learners/{lid}", json={"name": "山田太郎（架空）"}).status_code == 200
    again = client.post("/api/learning/reminders/draft", json={
        "manual_id": str(mid), "style": "line", "base_url": "https://app.example.com"}).json()
    d = again["drafts"][0]
    assert d["learner_name"] == "山田太郎（架空）"
    assert "山田太郎" in d["message"] and "山田太朗" not in d["message"]
    assert "https://app.example.com/learn/" in d["message"] and "preview.example.com" not in d["message"]
    assert d["reused"] is False and (again["created"], again["skipped_same_day"]) == (1, 0)
    listed = client.get("/api/learning/reminders").json()
    assert len(listed) == 1 and listed[0]["message"] == d["message"]   # 1日1行のまま、新しい文面
    # 何も変えなければ使い回す
    third = client.post("/api/learning/reminders/draft", json={
        "manual_id": str(mid), "style": "line", "base_url": "https://app.example.com"}).json()
    assert third["drafts"][0]["reused"] is True and third["skipped_same_day"] == 1


# --------------------------------------------------------------------------
# TP-BH4-03（API 側の補助）: teams?include_inactive=true は休止中の人だけの班も出す
# --------------------------------------------------------------------------
def test_tp_bh4_03_teams_can_include_inactive(client):
    ids = [client.post("/api/learning/learners", json={"name": f"B{i}（架空）", "team": "B班"}).json()["id"]
           for i in range(2)]
    for i in ids:
        assert client.patch(f"/api/learning/learners/{i}", json={"active": False}).status_code == 200
    assert [t["label"] for t in client.get("/api/learning/teams").json()] == []
    t = client.get("/api/learning/teams", params={"include_inactive": True}).json()
    assert [(x["label"], x["learners"]) for x in t] == [("B班", 2)]
