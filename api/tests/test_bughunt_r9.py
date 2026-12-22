"""バグ報告 第9回（TP-BH9）の再現テスト。docs/TEST_PLAN.md §31。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目はすべて架空。
外部 API（Anthropic・Google）は呼ばない。画面側（03・05）は web/tests/bughunt_r9.test.mjs。
"""
from __future__ import annotations

import math
import uuid
from collections import defaultdict
from datetime import date, timedelta

import pytest

from app.engines import demo
from app.engines import forecast as fe
from app.engines import slotting as se
from app.engines import wms

from tests.helpers import _make_center

TODAY = date(2026, 10, 26)
INF = float("inf")


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router
    from app.engines import ship_dates

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)
    monkeypatch.setattr(ship_dates, "today_jst", lambda: TODAY)


def _seed(client) -> str:
    r = client.post("/api/ops/demo-seed", json={})
    assert r.status_code in (200, 201), r.text
    return r.json()["center"]["id"]


def _upload(client, cid, csv: str, *, name="s.csv"):
    return client.post(
        f"/api/ops/centers/{cid}/wms-imports",
        files={"file": (name, csv.encode("utf-8"), "text/csv")},
    )


def _ok(client, url):
    r = client.get(url)
    assert r.status_code == 200, (url, r.text[:300])
    return r.json()


_MAP = {"order_no": "伝票番号", "ship_date": "出荷日", "item_code": "商品コード",
        "item_name": "商品名", "qty": "数量"}


def _rec(qty: str) -> dict:
    return {"伝票番号": "D1", "出荷日": "20260716", "商品コード": "J1", "商品名": "お茶", "数量": qty}


# --------------------------------------------------------------------------
# TP-BH9-01: サンプルの今の置き方で、1品目しか置けない C-02 に E-515 と G-733 が入っている
# --------------------------------------------------------------------------
def test_tp_bh9_01_demo_current_placement_fits_capacity_and_type():
    ds = demo.build_demo_dataset()
    locs = {l["code"]: l for l in ds.locations}
    by_loc: dict[str, list] = defaultdict(list)
    for it in ds.items:
        by_loc[it["current_location"]].append(it["code"])
    for code, members in by_loc.items():
        assert len(members) <= locs[code]["capacity"], (code, members)
    # 荷姿に合う種類の棚に置く（TP-BH4-01 と同じ対応）
    for it in ds.items:
        loc = locs[it["current_location"]]
        assert se.UOM_TO_STORAGE[it["uom"]] == loc["storage_type"], (it["code"], it["uom"], loc["code"])
    cur = {it["code"]: it["current_location"] for it in ds.items}
    assert cur["E-515"] == "C-02" and cur["C-310"] == "C-06"   # 設計書 §3 の M1 メモどおり
    assert cur["G-733"] != "C-02"
    # 出荷明細の棚番も同じ（今の置き方は明細の最頻値から作るため）
    rec_locs = defaultdict(set)
    for r in ds.shipment_records:
        rec_locs[r["item_code"]].add(r["location_code"])
    assert all(v == {cur[k]} for k, v in rec_locs.items())


def test_tp_bh9_01b_heatmap_current_has_one_item_per_shelf(client):
    cid = _seed(client)
    ds = demo.build_demo_dataset()
    qty = defaultdict(float)
    for r in ds.shipment_records:
        qty[r["item_code"]] += float(r["qty"] or 0)
    hm = _ok(client, f"/api/ops/centers/{cid}/heatmap?mode=current")
    cells = {c["code"]: c for c in hm["cells"]}
    assert cells["C-02"]["frequency"] == pytest.approx(max(0.0, qty["E-515"]))
    g_loc = next(it["current_location"] for it in ds.items if it["code"] == "G-733")
    assert cells[g_loc]["frequency"] == pytest.approx(max(0.0, qty["G-733"]))


# --------------------------------------------------------------------------
# TP-BH9-02: 要点「早いものは ◯/◯ の週」が、いちばん早い欠品週でなく欠品のおそれの品目を出す
# --------------------------------------------------------------------------
def _flat(code: str, n: int = 30, q: float = 10.0) -> fe.ItemSeries:
    weeks = [date(2026, 1, 12) + timedelta(weeks=i) for i in range(n)]
    return fe.ItemSeries(item_code=code, item_name=code, uom="CS", weeks=weeks, qty=[q] * n,
                         stockout=[False] * n)


def test_tp_bh9_02_headline_names_earliest_stockout():
    series = {"EARLY": _flat("EARLY"), "LATE": _flat("LATE")}
    params = {"EARLY": fe.ItemParams(on_hand=35, lead_time_weeks=1),
              "LATE": fe.ItemParams(on_hand=55, lead_time_weeks=6)}
    run = fe.run_forecast(series, params, service_level=95)
    plans = {it.item_code: it for it in run.items}
    assert plans["EARLY"].plan.status == "order" and plans["LATE"].plan.status == "danger"
    assert plans["EARLY"].plan.stockout_week_index < plans["LATE"].plan.stockout_week_index
    rep = fe.build_report(run, center_name="架空DC", client_name=None, service_level=95)
    h0 = rep["headline"][0]
    early_md = fe._md(plans["EARLY"].stockout_week)
    assert f"早いものは {early_md} の週。EARLY）" in h0, h0
    assert "うち1つは今すぐ手を打たないと間に合いません" in h0


# --------------------------------------------------------------------------
# TP-BH9-04: 同じ頻度の品目の ABC ランクが、DB から読んだ順で決まる
# --------------------------------------------------------------------------
def test_tp_bh9_04_slotting_rank_ties_by_item_code():
    freq = {"A": 40.0, "B": 20.0, "C": 20.0, "D": 20.0}
    for order in (["D", "C", "B", "A"], ["A", "B", "C", "D"], ["C", "A", "D", "B"]):
        items = [se.SlotItem(code=c, frequency=freq[c]) for c in order]
        se.rank_items(items)
        got = {i.code: i.rank for i in items}
        assert got == {"A": "A", "B": "A", "C": "B", "D": "C"}, (order, got)
    recs = [{"item_code": c, "qty": q} for c, q in freq.items()]
    abc = wms.compute_abc_center(list(reversed(recs)), basis="qty")
    assert {r["item_code"]: r["rank"] for r in abc["rows"]} == got


# --------------------------------------------------------------------------
# TP-BH9-06: 数量が有限か確かめず、inf が保存されてセンターの一覧が 500 になる
# --------------------------------------------------------------------------
def test_tp_bh9_06_apply_mapping_skips_non_finite_and_huge():
    skipped: list = []
    rows = [_rec("9" * 400), _rec("10"), _rec("2e9"), _rec("-5")]
    out = wms.apply_mapping(rows, _MAP, skipped=skipped)
    assert [r["qty"] for r in out] == [10.0, -5.0]
    assert [s["line"] for s in skipped] == [2, 4]
    assert all("数量" in s["reason"] for s in skipped)
    assert all(math.isfinite(r["qty"]) for r in out)


def test_tp_bh9_06b_api_import_with_inf_qty_keeps_lists_200(client):
    cid = _make_center(client)
    csv = ("伝票番号,出荷日,商品コード,商品名,数量\n"
           f"D001,20260716,J1,お茶,{'9' * 400}\n"
           "D002,20260716,J2,水,24\n")
    r = _upload(client, cid, csv)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["row_count"] == 1
    assert body["skipped"] and body["skipped"][0]["line"] == 2
    assert "数量" in body["skipped"][0]["reason"]
    from app.db import ShipmentLine

    with client.SessionLocal() as db:
        assert all(math.isfinite(l.qty) for l in db.query(ShipmentLine).all())
    for url in (f"/api/ops/centers/{cid}/wms-imports", f"/api/ops/centers/{cid}/abc",
                f"/api/ops/centers/{cid}/dashboard", f"/api/ops/wms-imports/{body['id']}"):
        _ok(client, url)
    lst = _ok(client, f"/api/ops/centers/{cid}/wms-imports")
    assert lst[0]["skipped"][0]["line"] == 2   # 一覧でも飛ばした行が分かる


# --------------------------------------------------------------------------
# TP-BH9-07: O3 の読み出し対策が費目と売上に入っていない
# --------------------------------------------------------------------------
def _insert_pool(client, cid, amount, name="壊れた費目", kind="space"):
    from app.db import CostPool

    with client.SessionLocal() as db:
        p = CostPool(center_id=uuid.UUID(cid), kind=kind, name=name, amount_jpy=amount,
                     period="monthly", alloc_basis="time")
        db.add(p)
        db.commit()
        return str(p.id)


def _insert_revenue(client, cid, d, amount):
    from app.db import DailyRevenue

    with client.SessionLocal() as db:
        db.add(DailyRevenue(center_id=uuid.UUID(cid), date=d, amount_jpy=amount))
        db.commit()


@pytest.mark.parametrize("bad", [INF, -INF])
def test_tp_bh9_07_cost_pool_with_inf_lists_200(client, bad):
    cid = _make_center(client)
    ok = client.post(f"/api/ops/centers/{cid}/cost-pools",
                     json={"kind": "labor", "name": "人件費", "amount_jpy": 1000000})
    assert ok.status_code == 201, ok.text
    pid = _insert_pool(client, cid, bad)
    pools = {p["id"]: p for p in _ok(client, f"/api/ops/centers/{cid}/cost-pools")}
    broken = pools[pid]
    assert broken["amount_jpy"] is None and broken["non_finite"] is True
    assert broken["non_finite_fields"] == ["amount_jpy"]
    assert broken["non_finite_warning"].startswith("数値の異常：")
    assert "金額" in broken["non_finite_warning"]
    good = pools[ok.json()["id"]]
    assert good["amount_jpy"] == 1000000 and good["non_finite"] is False
    # 時間単価は壊れた費目を外して計算し、注記で知らせる
    cr = _ok(client, f"/api/ops/centers/{cid}/charge-rate")
    assert all(math.isfinite(v) for v in (cr["full_rate_jpy"], cr["indirect_pool_jpy"]))
    assert cr["indirect_pool_jpy"] == 0
    assert any("壊れた費目" in n and "外し" in n for n in cr["notes"]), cr["notes"]
    # 直したら警告は消える
    r = client.patch(f"/api/ops/cost-pools/{pid}", json={"amount_jpy": 500000})
    assert r.status_code == 200, r.text
    assert r.json()["non_finite"] is False and r.json()["amount_jpy"] == 500000


@pytest.mark.parametrize("bad", [INF, -INF])
def test_tp_bh9_07b_revenue_with_inf_lists_200(client, bad):
    cid = _make_center(client)
    r = _upload(client, cid, "伝票番号,出荷日,商品コード,商品名,数量\nD001,20260716,J1,お茶,10\n")
    assert r.status_code == 201, r.text
    _insert_revenue(client, cid, "2026-07-16", bad)
    _insert_revenue(client, cid, "2026-07-17", 5000.0)
    rows = {x["date"]: x for x in _ok(client, f"/api/ops/centers/{cid}/revenue")}
    assert rows["2026-07-16"]["amount_jpy"] is None and rows["2026-07-16"]["non_finite"] is True
    assert rows["2026-07-16"]["non_finite_warning"].startswith("数値の異常：")
    assert rows["2026-07-17"]["amount_jpy"] == 5000.0 and rows["2026-07-17"]["non_finite"] is False
    dash = _ok(client, f"/api/ops/centers/{cid}/dashboard")
    assert any("2026-07-16" in w for w in dash["warnings"]), dash["warnings"]
    day = next(d for d in dash["days"] if d["date"] == "2026-07-16")
    assert day["revenue_jpy"] is None


# --------------------------------------------------------------------------
# TP-BH9-08: 数量の指数表記を読み違える（1.2E+04 → 1.204）
# --------------------------------------------------------------------------
@pytest.mark.parametrize("raw,want", [
    ("1.2E+04", 12000.0), ("1e3", 1000.0), ("1.5e-1", 0.15), ("-2E2", -200.0),
    ("1,234", 1234.0), ("12個", 12.0), ("1.2E+04個", 12000.0), ("１２", 12.0), ("", 0.0), (" 7 ", 7.0),
])
def test_tp_bh9_08_qty_exponent_is_read_as_number(raw, want):
    skipped: list = []
    out = wms.apply_mapping([_rec(raw)], _MAP, skipped=skipped)
    assert skipped == [] and out[0]["qty"] == pytest.approx(want)


@pytest.mark.parametrize("raw", ["abc", "1-2", "1.2.3", "--"])
def test_tp_bh9_08b_unreadable_qty_is_skipped_not_zero(raw):
    skipped: list = []
    out = wms.apply_mapping([_rec(raw)], _MAP, skipped=skipped)
    assert out == [] and skipped[0]["line"] == 2 and raw in skipped[0]["reason"]


# --------------------------------------------------------------------------
# TP-BH9-09: 8桁の出荷日で実在しない日（20260231）が '2026-02-31' として保存される
# --------------------------------------------------------------------------
def test_tp_bh9_09_parse_date_rejects_impossible_8digit():
    assert wms.parse_date("20260231") == "20260231"
    assert wms.parse_date("20250229") == "20250229"
    assert wms.parse_date("20260431") == "20260431"
    assert wms.parse_date("20240229") == "2024-02-29"
    assert wms.parse_date("20260228") == "2026-02-28"
    assert wms.parse_date("20260716 10:00") == "2026-07-16"
    assert wms.parse_date("2026/2/31") == "2026/2/31"   # 区切りつきと同じ扱い


def test_tp_bh9_09b_impossible_date_not_in_period(client):
    cid = _make_center(client)
    csv = ("伝票番号,出荷日,商品コード,商品名,数量\n"
           "D001,20260215,J1,お茶,100\n"
           "D002,20260231,J2,水,50\n")
    assert _upload(client, cid, csv).status_code == 201
    abc = _ok(client, f"/api/ops/centers/{cid}/abc?date_from=2026-02-01&date_to=2026-03-10")
    codes = {r["item_code"] for r in abc["rows"]}
    assert codes == {"J1"}, abc["rows"]
