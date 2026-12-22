"""バグ報告 第14回（TP-BH14）の再現テスト。docs/TEST_PLAN.md §36。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目はすべて架空。
外部 API（Anthropic・Google）は呼ばない。画面側（01・03・05・08）は web/tests/bughunt_r14.test.mjs。
"""
from __future__ import annotations

import time
import uuid
from datetime import date

import pytest

from app.engines import dashboard as de
from app.engines import slotting as se
from app.engines import wms

from tests.helpers import _make_center


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)


def _upload(client, cid, csv: str, *, name="s.csv"):
    r = client.post(
        f"/api/ops/centers/{cid}/wms-imports",
        files={"file": (name, csv.encode("utf-8"), "text/csv")},
    )
    return r


def _act(client, cid, **vals) -> str:
    from app.db import Activity

    base = {"name": "作業", "code": "PICK-PIECE", "net_sec": 5.0, "std_sec": 6.0,
            "allowance_pct": 0.2, "material_cost_jpy": 0.0}
    base.update(vals)
    with client.SessionLocal() as db:
        a = Activity(center_id=uuid.UUID(cid), **base)
        db.add(a)
        db.commit()
        return str(a.id)


_CSV = (
    "出荷日,商品コード,数量,荷姿\n"
    "2026-10-01,A,10,CS\n"
    "2026-10-01,B,30,PC\n"
    "2026-10-02,A,12,CS\n"
    "2026-10-02,B,20,PC\n"
)


def _dash(client, cid):
    r = client.get(f"/api/ops/centers/{cid}/dashboard")
    assert r.status_code == 200, r.text
    return r.json()


# --------------------------------------------------------------------------
# TP-BH14-02: 標準時間の登録・時給の変更が、取込済みのダッシュボードに反映されない
# --------------------------------------------------------------------------
def test_tp_bh14_02_dashboard_uses_current_activities(client):
    cid = _make_center(client)
    assert _upload(client, cid, _CSV).status_code == 201
    before = _dash(client, cid)
    assert before["total_cost_jpy"] == 0
    # 作業が未登録のことをダッシュボードでも知らせる
    assert any("PICK-CASE" in w and "未登録" in w for w in before["warnings"]), before["warnings"]
    _act(client, cid, code="PICK-CASE", std_sec=20.0, net_sec=16.0, name="ケース")
    after = _dash(client, cid)
    assert after["total_cost_jpy"] > 0 and after["total_hours"] > 0
    # 先に作業を登録して取り込んだセンターと同じ値になる
    cid2 = _make_center(client, name="比較")
    _act(client, cid2, code="PICK-CASE", std_sec=20.0, net_sec=16.0, name="ケース")
    assert _upload(client, cid2, _CSV).status_code == 201
    ref = _dash(client, cid2)
    assert after["total_cost_jpy"] == ref["total_cost_jpy"]
    assert after["total_hours"] == ref["total_hours"]
    assert [d["cost_jpy"] for d in after["days"]] == [d["cost_jpy"] for d in ref["days"]]
    assert not any("PICK-CASE" in w and "未登録" in w for w in after["warnings"])


def test_tp_bh14_02b_dashboard_follows_hourly_rate(client):
    cid = _make_center(client, rate=1200)
    _act(client, cid, code="PICK-CASE", std_sec=20.0, net_sec=16.0, name="ケース")
    _act(client, cid, code="PICK-PIECE", std_sec=6.0, net_sec=5.0, name="バラ")
    assert _upload(client, cid, _CSV).status_code == 201
    c1 = _dash(client, cid)["total_cost_jpy"]
    r = client.patch(f"/api/ops/centers/{cid}", json={"hourly_rate_jpy": 2400})
    assert r.status_code == 200, r.text
    c2 = _dash(client, cid)["total_cost_jpy"]
    assert c2 > c1
    cid2 = _make_center(client, name="比較", rate=2400)
    _act(client, cid2, code="PICK-CASE", std_sec=20.0, net_sec=16.0, name="ケース")
    _act(client, cid2, code="PICK-PIECE", std_sec=6.0, net_sec=5.0, name="バラ")
    assert _upload(client, cid2, _CSV).status_code == 201
    assert c2 == _dash(client, cid2)["total_cost_jpy"]


def test_tp_bh14_02c_duplicate_imports_still_excluded(client):
    cid = _make_center(client)
    _act(client, cid, code="PICK-CASE", std_sec=20.0, net_sec=16.0, name="ケース")
    assert _upload(client, cid, _CSV).status_code == 201
    one = _dash(client, cid)
    r = client.post(
        f"/api/ops/centers/{cid}/wms-imports", params={"allow_duplicate": "true"},
        files={"file": ("s.csv", _CSV.encode("utf-8"), "text/csv")},
    )
    assert r.status_code == 201, r.text
    two = _dash(client, cid)
    assert two["total_qty"] == one["total_qty"]
    assert two["total_cost_jpy"] == one["total_cost_jpy"]
    assert two["excluded_duplicate_imports"] == 1


# --------------------------------------------------------------------------
# TP-BH14-04: 9999-12-31 などの塊を1日として平均・σに入れ、本当の外れ日が出ない
# --------------------------------------------------------------------------
def _days_with_far_future():
    days = []
    for i in range(1, 11):
        days.append({"date": f"2026-10-{i:02d}", "qty": 1000.0, "sec": 36000.0,
                     "cost": 16000.0 if i == 10 else 10000.0})
    return days


def test_tp_bh14_04_implausible_date_not_in_stats():
    base = de.build_dashboard(_days_with_far_future(), today=date(2026, 10, 26))
    assert base["anomaly_days"] == ["2026-10-10"]
    for far in ("9999-12-31", "1900-01-01"):
        days = _days_with_far_future() + [
            {"date": far, "qty": 20000.0, "sec": 720000.0, "cost": 600000.0}]
        d = de.build_dashboard(days, today=date(2026, 10, 26))
        assert d["anomaly_days"] == ["2026-10-10"], (far, d["anomaly_days"])
        assert d["undated_days"] == 1
        assert d["stats"]["cost_per_unit_jpy"] == base["stats"]["cost_per_unit_jpy"]
        # 合計には入れる
        assert d["total_cost_jpy"] == base["total_cost_jpy"] + 600000
        row = next(x for x in d["days"] if x["date"] == far)
        assert row["anomaly"] is False and row["anomalies"] == []


def test_tp_bh14_04b_api_warns_implausible_dates(client):
    cid = _make_center(client)
    _act(client, cid, code="PICK-PIECE", std_sec=6.0, net_sec=5.0, name="バラ")
    csv = "出荷日,商品コード,数量\n2026-10-01,A,5\n2026-10-02,A,6\n9999/12/31,A,500\n"
    assert _upload(client, cid, csv).status_code == 201
    d = _dash(client, cid)
    assert d["undated_days"] == 1
    assert any("9999-12-31" in w for w in d["warnings"]), d["warnings"]
    # 普通の日付だけなら知らせない
    cid2 = _make_center(client, name="普通")
    assert _upload(client, cid2, "出荷日,商品コード,数量\n2026-10-01,A,5\n").status_code == 201
    assert not any("ありえない" in w for w in _dash(client, cid2)["warnings"])


# --------------------------------------------------------------------------
# TP-BH14-06: 棚の capacity（置ける品目数）に上限がなく、棚最適化・ヒートマップが止まる
# --------------------------------------------------------------------------
@pytest.mark.parametrize("cap", [1001, 3_000_000, 2_000_000_000, 2_147_483_648])
def test_tp_bh14_06_capacity_upper_bound(client, cap):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/locations", json={"code": "A", "capacity": cap})
    assert r.status_code == 422, r.text
    ok = client.post(f"/api/ops/centers/{cid}/locations", json={"code": "B", "capacity": 1000})
    assert ok.status_code == 201, ok.text
    p = client.patch(f"/api/ops/locations/{ok.json()['id']}", json={"capacity": cap})
    assert p.status_code == 422, p.text


@pytest.mark.parametrize("field", ["level", "position"])
def test_tp_bh14_06b_level_position_fit_integer(client, field):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/locations", json={"code": "A", field: 3_000_000_000})
    assert r.status_code == 422, r.text
    r = client.post(f"/api/ops/centers/{cid}/locations", json={"code": "B", field: 3})
    assert r.status_code == 201, r.text


def test_tp_bh14_06c_engine_caps_slots_by_item_count():
    locs = [se.SlotLocation(id="L1", code="A", io_distance=1.0, capacity=2_000_000_000),
            se.SlotLocation(id="L2", code="B", io_distance=2.0, capacity=1)]
    items = [se.SlotItem(code="X", frequency=5.0), se.SlotItem(code="Y", frequency=3.0)]
    t0 = time.monotonic()
    placements, unplaced = se.assign(items, locs)
    base = se.baseline_assign(items, locs)
    assert time.monotonic() - t0 < 1.0
    assert unplaced == []
    assert {p["location_code"] for p in placements} == {"A"}
    assert len(base) == 2


def test_tp_bh14_06d_saved_huge_capacity_does_not_hang(client):
    """対策前に保存された大きな capacity でも、棚最適化・ヒートマップはすぐ返る。"""
    from app.db import Location

    cid = _make_center(client)
    with client.SessionLocal() as db:
        db.add(Location(center_id=uuid.UUID(cid), code="A", io_distance=1.0,
                        storage_type="case", capacity=2_000_000_000))
        db.commit()
    assert _upload(client, cid, "出荷日,商品コード,数量\n2026-10-01,X,5\n2026-10-01,Y,3\n").status_code == 201
    t0 = time.monotonic()
    s = client.post(f"/api/ops/centers/{cid}/slotting", json={})
    h = client.get(f"/api/ops/centers/{cid}/heatmap")
    assert time.monotonic() - t0 < 3.0
    assert s.status_code in (200, 201), s.text
    assert h.status_code == 200, h.text


# --------------------------------------------------------------------------
# TP-BH14-07: 備考の大きな封入点数・小分け単位で取込が 500
# --------------------------------------------------------------------------
@pytest.mark.parametrize("remark,reason", [
    ("チラシ同梱 99999999999999999999枚", "封入"),
    ("チラシ同梱 3000000000枚", "封入"),
    ("チラシ同梱 " + "9" * 400 + "枚", "封入"),
    ("チラシ同梱 51枚", "封入"),
    ("小分け 3000000000個で1", "小分け"),
    ("小分け 1=1001", "小分け"),
    ("小分け 1=" + "9" * 5000, "小分け"),
], ids=["insert-20digits", "insert-3e9", "insert-400digits", "insert-51",
        "split-3e9", "split-1001", "split-5000digits"])
def test_tp_bh14_07_big_remark_numbers_are_skipped(client, remark, reason):
    cid = _make_center(client)
    _act(client, cid, code="INSERT", std_sec=3.0, net_sec=2.5, name="封入")
    _act(client, cid, code="SPLIT", std_sec=3.0, net_sec=2.5, name="小分け")
    csv = f"出荷日,商品コード,数量,備考\n2026-10-01,X1,5,{remark}\n2026-10-01,X2,4,\n"
    r = _upload(client, cid, csv)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["row_count"] == 1
    assert body["skipped_count"] == 1
    sk = body["skipped"][0]
    assert sk["line"] == 2 and reason in sk["reason"], sk


def test_tp_bh14_07b_limits_inclusive():
    assert wms.derive_flags("チラシ同梱 50枚")[1] == 50
    assert wms.derive_flags("小分け 1=1000")[2] == 1000
    recs = wms.apply_mapping(
        [{"q": "5", "c": "X", "r": "チラシ同梱 50枚 小分け 1=1000"}],
        {"qty": "q", "item_code": "c", "remarks": "r"},
    )
    assert recs[0]["insert_count"] == 50 and recs[0]["split_unit"] == 1000
