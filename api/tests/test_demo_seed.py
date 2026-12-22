"""W1: サンプル投入（POST /api/ops/demo-seed）と準備状況（GET /readiness）のテスト。

- エンジン: 決定論（2回呼んで完全一致）、104週×10品目、欠品週・まとめ出荷・間欠品を含む。
- API: 1回目 201・2回目 200 で全テーブルの行数が同じ。reset=true で作り直しても同じ件数。
  投入後にダッシュボード・棚最適化・ヒートマップ・見積・準備状況が空でない。
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import text

from tests.helpers import _make_center
from tests.test_cascade import _counts


# --------------------------------------------------------------------------
# エンジン
# --------------------------------------------------------------------------
def test_build_demo_dataset_is_deterministic():
    from app.engines import demo

    a = demo.build_demo_dataset()
    b = demo.build_demo_dataset()
    assert a == b
    c = demo.build_demo_dataset(seed=1)
    assert c.shipment_records != a.shipment_records


def test_demo_dataset_shape_has_seasonality_stockouts_and_intermittent():
    from app.engines import demo

    ds = demo.build_demo_dataset()
    assert len(ds.activities) == 8
    assert {a["code"] for a in ds.activities} >= {"PICK-CASE", "WRAP", "PACK", "INSPECT"}
    assert all(a["std_sec"] > a["net_sec"] for a in ds.activities)
    assert len(ds.cost_pools) == 5
    assert len(ds.locations) == 24
    assert sum(1 for loc in ds.locations if loc["hazard_flags"] == "flammable") == 1
    assert len(ds.items) == 10

    # 104週 × 10品目
    assert len(ds.weekly_demand) == demo.DEMO_WEEKS * 10
    weeks = {w["week_start"] for w in ds.weekly_demand}
    assert len(weeks) == demo.DEMO_WEEKS
    assert all(date.fromisoformat(w).weekday() == 0 for w in weeks)  # 週の始まりは月曜

    stockouts = [w for w in ds.weekly_demand if w["stockout"]]
    assert len(stockouts) >= 5
    bulk = [w for w in ds.weekly_demand if w["bulk"]]
    assert len(bulk) == 2 and all(w["item_code"] == "I-951" for w in bulk)
    # 間欠品（F-620・G-733）は出荷ゼロの週がある
    for code in ("F-620", "G-733"):
        zero = [w for w in ds.weekly_demand
                if w["item_code"] == code and w["qty"] == 0 and not w["pre_launch"]]
        assert len(zero) >= 20, code
    # 新商品（H-840）は発売前は0
    pre = [w for w in ds.weekly_demand if w["item_code"] == "H-840" and w["pre_launch"]]
    assert len(pre) == 84
    # 季節性: 鍋つゆ（冬に山）は冬の週が夏の週より多い
    nabe = {w["week_start"]: w["qty"] for w in ds.weekly_demand if w["item_code"] == "B-205"}
    winter = [q for d, q in nabe.items() if date.fromisoformat(d).month in (12, 1)]
    summer = [q for d, q in nabe.items() if date.fromisoformat(d).month in (7, 8)]
    assert sum(winter) / len(winter) > 2 * sum(summer) / len(summer)

    recs = ds.shipment_records
    assert len(recs) >= 5000
    assert all(date.fromisoformat(r["ship_date"]).weekday() < 5 for r in recs)
    assert {r["store_code"] for r in recs} == set(demo.STORES)
    assert all(r["order_no"] == f"S{r['ship_date'].replace('-', '')}-{r['store_code']}"
               for r in recs[:200])
    gift = [r for r in recs if r["item_code"] == "D-402"]
    assert gift and all(r["wrap_flag"] and r["insert_count"] == 1 for r in gift)
    assert {r["uom"] for r in recs if r["item_code"] == "I-951"} == {"PL"}
    assert {r["uom"] for r in recs if r["item_code"] == "F-620"} == {"PC"}
    # 現配置はわざと非効率（多い品が遠い B 区画）
    assert next(r for r in recs if r["item_code"] == "A-101")["location_code"].startswith("B-")

    assert len(ds.revenue_rows) == demo.DEMO_WEEKS * 5
    assert len(ds.anomaly_dates["low_revenue"]) == 2
    assert len(ds.anomaly_dates["low_shipment"]) == 1


def test_demo_dataset_planted_outliers_are_detected_by_dashboard_engine():
    """仕込んだ外れ日（売上を落とした2日・出荷を落とした1日）が異常として出る。"""
    from app.engines import cost, dashboard, demo, wms

    ds = demo.build_demo_dataset()
    rate = cost.charge_rate(demo.DEMO_HOURLY_RATE_JPY, ds.cost_pools)
    wl = wms.compute_workload(
        ds.shipment_records, {a["code"]: a for a in ds.activities}, rate.full_rate_jpy
    )
    assert wl["missing_codes"] == []
    rev = {r["date"]: r["amount_jpy"] for r in ds.revenue_rows}
    board = dashboard.build_dashboard(wl["by_date"], revenue_by_date=rev)
    by_date = {d["date"]: d for d in board["days"]}
    assert 0.55 < board["avg_cost_ratio"] < 0.70
    for d in ds.anomaly_dates["low_revenue"]:
        assert "原価率" in (by_date[d]["anomaly_reason"] or ""), d
    low = ds.anomaly_dates["low_shipment"][0]
    assert "生産性" in (by_date[low]["anomaly_reason"] or "")
    # 生産性が一番低い日が仕込んだ日
    assert min(board["days"], key=lambda d: d["productivity"])["date"] == low


def test_build_demo_dataset_rejects_zero_weeks():
    import pytest

    from app.engines import demo

    with pytest.raises(ValueError):
        demo.build_demo_dataset(weeks=0)
    small = demo.build_demo_dataset(weeks=2)
    assert len(small.revenue_rows) == 10


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------
def _table_counts(client) -> dict[str, int]:
    tables = ["centers", "activities", "cost_pools", "locations", "wms_imports",
              "shipments", "shipment_lines", "daily_revenues", "quotes"]
    with client.engine.connect() as conn:
        return {t: conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar_one() for t in tables}


def test_demo_seed_creates_then_is_idempotent(client):
    r = client.post("/api/ops/demo-seed", json={})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["created"] is True
    assert body["seed_version"]
    center = body["center"]
    assert center["is_demo"] is True
    assert center["demo_seed_version"] == body["seed_version"]
    assert center["name"].endswith("（架空）")
    counts = body["counts"]
    assert counts["activities"] == 8
    assert counts["cost_pools"] == 5
    assert counts["locations"] == 24
    assert counts["wms_imports"] == 1
    assert counts["shipment_lines"] >= 5000
    assert counts["ship_weeks"] == 104
    assert counts["revenue_days"] == 520
    first = _table_counts(client)

    r2 = client.post("/api/ops/demo-seed", json={"reset": False})
    assert r2.status_code == 200, r2.text
    assert r2.json()["created"] is False
    assert r2.json()["center"]["id"] == center["id"]
    assert r2.json()["counts"] == counts
    assert _table_counts(client) == first

    # 本文なしでも同じ（既存を返す）
    r3 = client.post("/api/ops/demo-seed")
    assert r3.status_code == 200, r3.text
    assert _table_counts(client) == first


def test_demo_seed_fills_missing_parts_only(client):
    cid = client.post("/api/ops/demo-seed", json={}).json()["center"]["id"]
    first = _table_counts(client)
    acts = client.get(f"/api/ops/centers/{cid}/activities").json()
    pools = client.get(f"/api/ops/centers/{cid}/cost-pools").json()
    assert client.delete(f"/api/ops/activities/{acts[0]['id']}").status_code == 204
    assert client.delete(f"/api/ops/cost-pools/{pools[0]['id']}").status_code == 204
    assert _table_counts(client)["activities"] == first["activities"] - 1

    r = client.post("/api/ops/demo-seed", json={})
    assert r.status_code == 200
    assert _table_counts(client) == first


def test_demo_seed_reset_recreates_with_same_counts(client):
    first = client.post("/api/ops/demo-seed", json={}).json()
    before = _table_counts(client)
    r = client.post("/api/ops/demo-seed", json={"reset": True})
    assert r.status_code == 201, r.text
    again = r.json()
    assert again["created"] is True
    assert again["center"]["id"] != first["center"]["id"]
    assert again["counts"] == first["counts"]
    assert _table_counts(client) == before
    # 古いサンプルセンターの子は残っていない
    assert not any(_counts(client, first["center"]["id"]).values())


def test_demo_seed_does_not_touch_normal_centers(client):
    own = _make_center(client, name="自社センター")
    r = client.post("/api/ops/demo-seed", json={})
    assert r.status_code == 201
    centers = client.get("/api/ops/centers").json()
    assert {c["id"] for c in centers} == {own, r.json()["center"]["id"]}
    mine = next(c for c in centers if c["id"] == own)
    assert mine["is_demo"] is False and mine["demo_seed_version"] is None
    assert client.get(f"/api/ops/centers/{own}/readiness").json()["shipment_lines"] == 0
    client.post("/api/ops/demo-seed", json={"reset": True})
    assert any(c["id"] == own for c in client.get("/api/ops/centers").json())


def test_readiness_empty_center_and_404(client):
    cid = _make_center(client)
    r = client.get(f"/api/ops/centers/{cid}/readiness")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["is_demo"] is False
    for k in ("activities", "cost_pools", "locations", "quotes", "wms_imports",
              "shipment_lines", "ship_days", "ship_weeks", "revenue_days"):
        assert body[k] == 0, k
    assert body["first_ship_date"] is None and body["last_ship_date"] is None

    r = client.get("/api/ops/centers/00000000-0000-0000-0000-000000000000/readiness")
    assert r.status_code == 404
    assert "センター" in r.json()["detail"]


def test_demo_seed_feeds_existing_ops_features(client):
    body = client.post("/api/ops/demo-seed", json={}).json()
    cid = body["center"]["id"]

    rd = client.get(f"/api/ops/centers/{cid}/readiness").json()
    assert rd["is_demo"] is True
    assert rd["shipment_lines"] >= 5000 and rd["ship_weeks"] == 104
    assert rd["first_ship_date"] == "2024-10-21"
    assert rd["revenue_days"] == 520

    imp = client.get(f"/api/ops/centers/{cid}/wms-imports").json()
    assert len(imp) == 1 and imp[0]["mapped_by"] == "sample"
    assert imp[0]["summary"]["missing_codes"] == []
    assert imp[0]["abc"][0]["rank"] == "A"

    dash = client.get(f"/api/ops/centers/{cid}/dashboard").json()
    assert len(dash["days"]) == 520
    assert dash["avg_cost_ratio"] is not None and dash["anomaly_days"]

    rate = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    assert rate["full_rate_jpy"] > rate["labor_rate_jpy"]

    r = client.post(f"/api/ops/centers/{cid}/quotes", json={
        "customer": "サンプル商事（架空）",
        "pack_mix": {"pallet": 0.1, "case": 0.6, "piece": 0.3},
        "wrap": True, "insert_count": 1, "inspect": "sample", "pack": True,
        "monthly_qty": 10000,
    })
    assert r.status_code == 201, r.text
    assert r.json()["missing_codes"] == [] and r.json()["total_jpy"] > 0

    locs = {loc["code"]: loc["io_distance"]
            for loc in client.get(f"/api/ops/centers/{cid}/locations").json()}
    from app.engines import demo

    current = {it["code"]: locs[it["current_location"]] for it in demo.build_demo_dataset().items}
    slot = client.post(f"/api/ops/centers/{cid}/slotting", json={"current": current})
    assert slot.status_code == 200, slot.text
    assert slot.json()["item_count"] == 10
    assert slot.json()["recommended_moves"]

    heat = client.get(f"/api/ops/centers/{cid}/heatmap").json()
    assert len(heat["cells"]) == 24 and heat["max_frequency"] > 0
    floor = client.get(f"/api/ops/centers/{cid}/floor").json()
    assert (floor["io_x"], floor["io_y"]) == (40.0, 380.0)
    assert all(loc["x"] is not None for loc in floor["locations"])

    assert client.get(f"/api/ops/centers/{cid}/readiness").json()["quotes"] == 1
