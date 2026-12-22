"""W5: 段2 フルコストの費目別配賦（engine・API）のテスト。設計書 §7。"""
from __future__ import annotations

import uuid

import pytest

from app.engines import cost


def _act(key, std_sec, *, volume=None, material=0.0, **drivers):
    return cost.ActivityDriver(key=key, code=key, name=key, std_sec=std_sec,
                               material_cost_jpy=material, monthly_volume=volume, drivers=drivers)


# --------------------------------------------------------------------------
# engine
# --------------------------------------------------------------------------
@pytest.mark.parametrize("hourly,pools", [
    (1000, [{"kind": "labor", "amount_jpy": 100000}, {"kind": "space", "amount_jpy": 50000},
            {"kind": "overhead", "amount_jpy": 30000}]),
    (1234, [{"kind": "labor", "amount_jpy": 3_600_000}, {"kind": "space", "amount_jpy": 900_000},
            {"kind": "equipment", "amount_jpy": 250_000}, {"kind": "material", "amount_jpy": 120_000},
            {"kind": "overhead", "amount_jpy": 400_000}]),
    (1200, []),
    (1500, [{"kind": "space", "amount_jpy": 10000}]),  # 労務費なし
])
def test_all_time_matches_existing_charge_rate(hourly, pools):
    """全費目が作業時間基準なら、既存 charge_rate / activity_unit_cost と完全一致（回帰）。"""
    acts = [_act("A", 20.0, volume=1000, material=3.0), _act("B", 37.5), _act("C", 0.0)]
    al = cost.allocate(hourly, [dict(p, alloc_basis="time", name=p["kind"]) for p in pools], acts)
    cr = cost.charge_rate(hourly, pools)
    assert al.time_rate_jpy == cr.full_rate_jpy
    assert al.time_overhead_ratio == cr.overhead_ratio
    for a in acts:
        assert al.per_activity[a.key]["unit_cost_jpy"] == cost.activity_unit_cost(
            a.std_sec, cr.full_rate_jpy, a.material_cost_jpy)
        assert al.per_activity[a.key]["surcharge_jpy"] == 0
    assert al.notes == []


def test_area_allocation_hand_calc():
    """2作業 100㎡/300㎡、地代 月40万、処理回数 1,000/3,000 → 上乗せ 100円/100円。"""
    pools = [
        {"id": "L", "kind": "labor", "name": "人件費", "amount_jpy": 100000, "alloc_basis": "time"},
        {"id": "S", "kind": "space", "name": "地代家賃", "amount_jpy": 400000, "alloc_basis": "area"},
    ]
    acts = [_act("A", 36.0, volume=1000, area_m2=100), _act("B", 72.0, volume=3000, area_m2=300)]
    al = cost.allocate(1000, pools, acts)
    assert al.time_overhead_ratio == 0 and al.time_rate_jpy == 1000.0
    space = next(p for p in al.pools if p.pool_id == "S")
    assert space.method == "driver" and space.note is None
    by = {s["key"]: s for s in space.shares}
    assert by["A"]["share"] == 0.25 and by["A"]["monthly_jpy"] == 100000
    assert by["A"]["per_occurrence_jpy"] == 100.0 and by["B"]["per_occurrence_jpy"] == 100.0
    # 単価 = 時間分（36秒×1000円/時=10円）＋上乗せ100円
    assert al.per_activity["A"]["time_cost_jpy"] == 10.0
    assert al.per_activity["A"]["unit_cost_jpy"] == 110.0
    assert al.per_activity["B"]["unit_cost_jpy"] == 120.0
    # 直接振り分けた額の合計は月額に戻る
    assert sum(s["monthly_jpy"] for s in space.shares) == 400000


def test_mixed_time_and_driver_pools():
    pools = [
        {"kind": "labor", "name": "人件費", "amount_jpy": 100000, "alloc_basis": "time"},
        {"kind": "overhead", "name": "本社", "amount_jpy": 50000, "alloc_basis": "time"},
        {"kind": "equipment", "name": "フォーク", "amount_jpy": 20000, "alloc_basis": "runtime"},
    ]
    acts = [_act("P", 60.0, volume=200, runtime_h=10), _act("Q", 60.0, volume=500)]
    al = cost.allocate(1200, pools, acts)
    assert al.time_overhead_ratio == 0.5 and al.time_rate_jpy == 1800.0
    assert al.per_activity["P"]["surcharge_jpy"] == 100.0  # 2万 ÷ 200回
    assert al.per_activity["P"]["unit_cost_jpy"] == 130.0  # 30 + 100
    assert al.per_activity["Q"]["unit_cost_jpy"] == 30.0
    time_pool = next(p for p in al.pools if p.method == "time")
    q_share = next(s for s in time_pool.shares if s["key"] == "Q")
    assert q_share["per_occurrence_jpy"] == 10.0  # 60秒×1200円/時×5万÷10万
    assert al.indirect_monthly_jpy == 70000


def test_no_driver_values_falls_back_to_time_with_note():
    pools = [
        {"kind": "labor", "name": "人件費", "amount_jpy": 100000, "alloc_basis": "time"},
        {"kind": "space", "name": "地代家賃", "amount_jpy": 80000, "alloc_basis": "area"},
    ]
    acts = [_act("A", 36.0, volume=1000), _act("B", 36.0, volume=1000)]
    al = cost.allocate(1000, pools, acts)
    space = next(p for p in al.pools if p.kind == "space")
    assert space.method == "fallback_time"
    assert al.notes == ["『地代家賃』は棚の面積が未入力のため、作業時間で配賦しました"]
    cr = cost.charge_rate(1000, pools)
    assert al.time_rate_jpy == cr.full_rate_jpy == 1800.0
    assert al.per_activity["A"]["unit_cost_jpy"] == cost.activity_unit_cost(36.0, 1800.0)


def test_driver_without_volume_falls_back_to_time():
    pools = [
        {"kind": "labor", "name": "人件費", "amount_jpy": 100000, "alloc_basis": "time"},
        {"kind": "material", "name": "梱包資材", "amount_jpy": 10000, "alloc_basis": "usage"},
    ]
    acts = [_act("PACK", 30.0, volume=None, usage=100), _act("WRAP", 30.0, volume=50, usage=10)]
    al = cost.allocate(1000, pools, acts)
    mat = next(p for p in al.pools if p.kind == "material")
    assert mat.method == "fallback_time"
    assert "月の処理回数" in mat.note and "PACK" in mat.note
    assert al.time_overhead_ratio == 0.1
    assert all(v["surcharge_jpy"] == 0 for v in al.per_activity.values())


def test_zero_labor_keeps_time_surcharge_zero():
    pools = [{"kind": "overhead", "name": "本社", "amount_jpy": 50000, "alloc_basis": "time"},
             {"kind": "space", "name": "地代", "amount_jpy": 10000, "alloc_basis": "area"}]
    acts = [_act("A", 3600.0, volume=100, area_m2=5)]
    al = cost.allocate(1000, pools, acts)
    assert al.time_overhead_ratio == 0 and al.time_rate_jpy == 1000.0
    assert al.per_activity["A"]["unit_cost_jpy"] == 1100.0  # 1時間分1000円＋地代 1万÷100回


def test_period_conversion_and_notes():
    assert cost.monthly_amount(1_200_000, "annual") == pytest.approx(100_000)
    assert cost.monthly_amount(1_200_000, "年額") == pytest.approx(100_000)
    assert cost.monthly_amount(10_000, "daily") == 220_000
    assert cost.monthly_amount(10_000, "日", working_days=20) == 200_000
    assert cost.monthly_amount(12_000, "weekly") == pytest.approx(52_000)
    assert cost.monthly_amount(5_000, None) == 5_000
    assert cost.monthly_amount(5_000, "quarterly") == 5_000
    assert cost.period_known("monthly") and not cost.period_known("quarterly")
    pools = [
        {"kind": "labor", "name": "人件費", "amount_jpy": 1_200_000, "period": "annual"},
        {"kind": "overhead", "name": "本社", "amount_jpy": 50_000, "period": "monthly"},
        {"kind": "space", "name": "倉庫", "amount_jpy": 10_000, "period": "四半期"},
    ]
    al = cost.allocate(1000, pools, [])
    assert al.labor_monthly_jpy == 100_000
    assert al.time_overhead_ratio == 0.6  # (5万 + 1万) ÷ 10万
    assert al.notes == ["『倉庫』の期間「四半期」が読めないため、月額とみなしました"]


def test_unknown_kind_is_ignored_like_charge_rate():
    pools = [{"kind": "labor", "name": "人", "amount_jpy": 100}, {"kind": "tax", "name": "税", "amount_jpy": 999}]
    al = cost.allocate(1000, pools, [])
    assert [p.kind for p in al.pools] == ["labor"] and al.time_rate_jpy == 1000.0


def test_monthly_volumes_from_workload():
    wl = {
        "by_date": [{"date": "2026-01-01"}, {"date": "2026-01-30"}, {"date": "(日付なし)"}],
        "by_activity": [{"code": "PACK", "occurrences": 304.0}, {"code": "WRAP", "occurrences": 0}],
    }
    vol = cost.monthly_volumes(wl)
    # TP-BH11-05 で変更: 稼働日で数える。1/1（木）〜1/30（金）で土日の出荷なし → 平日 22日、
    # 月の稼働日数 30.4×5/7（以前は暦日 30日 ÷ 30.4 で 308回）
    assert vol == {"PACK": pytest.approx(304.0 / (22 / (30.4 * 5 / 7)), abs=1e-3)}
    assert cost.monthly_volumes({"by_date": [{"date": "(日付なし)"}], "by_activity": []}) == {}


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------
def _center(client, rate=1000) -> str:
    r = client.post("/api/ops/centers", json={"name": "配賦テスト", "hourly_rate_jpy": rate})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _pool(client, cid, kind, amount, basis="time", **extra) -> dict:
    r = client.post(f"/api/ops/centers/{cid}/cost-pools",
                    json={"kind": kind, "name": extra.pop("name", kind), "amount_jpy": amount,
                          "alloc_basis": basis, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_patch_cost_pool_changes_charge_rate(client):
    cid = _center(client)
    _pool(client, cid, "labor", 100000)
    sp = _pool(client, cid, "space", 50000, name="地代家賃")
    before = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    assert before["full_rate_jpy"] == 1500.0
    r = client.patch(f"/api/ops/cost-pools/{sp['id']}", json={"amount_jpy": 80000})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["amount_jpy"] == 80000 and body["name"] == "地代家賃" and body["kind"] == "space"
    after = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    assert after["full_rate_jpy"] == 1800.0 and after["overhead_ratio"] == 0.8
    # 期間を年額に → 月額 80000/12
    r = client.patch(f"/api/ops/cost-pools/{sp['id']}", json={"period": "annual", "name": "倉庫賃料"})
    assert r.json()["period"] == "annual" and r.json()["name"] == "倉庫賃料"
    rate = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    assert rate["indirect_pool_jpy"] == pytest.approx(80000 / 12, abs=0.01)
    # period を null で月額に戻す
    r = client.patch(f"/api/ops/cost-pools/{sp['id']}", json={"period": None})
    assert r.json()["period"] is None


def test_patch_cost_pool_validation_and_404(client):
    cid = _center(client)
    sp = _pool(client, cid, "space", 50000)
    r = client.patch(f"/api/ops/cost-pools/{uuid.uuid4()}", json={"amount_jpy": 1})
    assert r.status_code == 404 and "費目が見つかりません" in r.json()["detail"]
    assert client.patch(f"/api/ops/cost-pools/{sp['id']}", json={"amount_jpy": -1}).status_code == 422
    assert client.patch(f"/api/ops/cost-pools/{sp['id']}", json={"name": ""}).status_code == 422
    assert client.patch(f"/api/ops/cost-pools/{sp['id']}",
                        json={"alloc_basis": "weight"}).status_code == 422
    r = client.patch(f"/api/ops/cost-pools/{sp['id']}", json={"alloc_basis": "area"})
    assert r.status_code == 200 and r.json()["alloc_basis"] == "area"


def test_activity_drivers_roundtrip(client):
    cid = _center(client)
    r = client.post(f"/api/ops/centers/{cid}/activities", json={
        "name": "梱包", "code": "PACK", "std_sec": 36,
        "drivers": {"area_m2": 50, "monthly_volume": 1000, "usage": None},
    })
    assert r.status_code == 201, r.text
    act = r.json()
    assert act["drivers"] == {"area_m2": 50, "monthly_volume": 1000}
    r = client.patch(f"/api/ops/activities/{act['id']}", json={"drivers": {"headcount": 2}})
    assert r.json()["drivers"] == {"headcount": 2}
    r = client.patch(f"/api/ops/activities/{act['id']}", json={"name": "梱包A"})
    assert r.json()["drivers"] == {"headcount": 2}  # 省略なら変えない
    r = client.patch(f"/api/ops/activities/{act['id']}", json={"drivers": None})
    assert r.json()["drivers"] is None
    assert client.patch(f"/api/ops/activities/{act['id']}",
                        json={"drivers": {"area_m2": -1}}).status_code == 422
    plain = client.post(f"/api/ops/centers/{cid}/activities", json={"name": "検品", "std_sec": 5})
    assert plain.json()["drivers"] is None


def _quote(client, cid):
    r = client.post(f"/api/ops/centers/{cid}/quotes", json={
        "pack_mix": {"case": 1.0}, "pack": True, "monthly_qty": 1000,
    })
    assert r.status_code == 201, r.text
    return {l["code"]: l["unit_rate_jpy"] for l in r.json()["lines"]}


def test_drivers_change_quote_unit_rate(client):
    """ドライバー未入力なら従来どおり（地代も時間で配賦）。入れると作業へ直接振り分ける。"""
    cid = _center(client)
    _pool(client, cid, "labor", 100000)
    _pool(client, cid, "space", 80000, basis="area", name="地代家賃")
    case = client.post(f"/api/ops/centers/{cid}/activities",
                       json={"name": "ケース", "code": "PICK-CASE", "std_sec": 36}).json()
    pack = client.post(f"/api/ops/centers/{cid}/activities",
                       json={"name": "梱包", "code": "PACK", "std_sec": 72}).json()

    rate = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    assert rate["full_rate_jpy"] == 1800.0
    assert rate["notes"] == ["『地代家賃』は棚の面積が未入力のため、作業時間で配賦しました"]
    assert _quote(client, cid) == {"PICK-CASE": 18.0, "PACK": 36.0}  # 従来の値

    client.patch(f"/api/ops/activities/{case['id']}",
                 json={"drivers": {"area_m2": 300, "monthly_volume": 3000}})
    client.patch(f"/api/ops/activities/{pack['id']}",
                 json={"drivers": {"area_m2": 100, "monthly_volume": 1000}})
    rate = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    assert rate["notes"] == [] and rate["full_rate_jpy"] == 1000.0 and rate["time_overhead_ratio"] == 0
    space = next(a for a in rate["allocations"] if a["basis"] == "area")
    assert space["method"] == "driver" and space["basis_label"] == "面積"
    assert {s["code"]: s["per_occurrence_jpy"] for s in space["shares"]} == {"PICK-CASE": 20.0, "PACK": 20.0}
    per = {a["code"]: a for a in rate["per_activity"]}
    assert per["PICK-CASE"]["unit_cost_jpy"] == 30.0  # 10 + 20
    assert per["PACK"]["unit_cost_jpy"] == 40.0       # 20 + 20
    assert _quote(client, cid) == {"PICK-CASE": 30.0, "PACK": 40.0}


def test_volume_from_latest_wms_import(client, monkeypatch):
    """月の処理回数が未入力なら、直近の WMS 取込の実績から出す（取込にも上乗せが入る）。"""
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)
    cid = _center(client)
    _pool(client, cid, "labor", 100000)
    _pool(client, cid, "space", 30400, basis="area", name="地代家賃")
    client.post(f"/api/ops/centers/{cid}/activities",
                json={"name": "梱包", "code": "PACK", "std_sec": 36, "drivers": {"area_m2": 10}})
    client.post(f"/api/ops/centers/{cid}/activities",
                json={"name": "ケース", "code": "PICK-CASE", "std_sec": 36})
    rate = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    assert "月の処理回数" in rate["notes"][0]

    csv = "出荷日,伝票番号,商品コード,数量,単位\n" + "\n".join(
        f"2026-01-{d:02d},S{d},A-1,10,CS" for d in range(1, 31)
    )
    r = client.post(f"/api/ops/centers/{cid}/wms-imports",
                    files={"file": ("s.csv", csv.encode("utf-8"), "text/csv")})
    assert r.status_code == 201, r.text
    first_cost = r.json()["summary"]["total_cost_jpy"]
    rate = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    assert rate["notes"] == []
    per = {a["code"]: a for a in rate["per_activity"]}
    vol = per["PACK"]["monthly_volume"]
    assert vol == pytest.approx(300 / (30 / 30.4), abs=0.01)
    assert per["PACK"]["surcharge_jpy"] == pytest.approx(30400 / vol, abs=1e-3)
    # 2回目の取込は上乗せ込みの単価で集計される（1回目は時間配賦の値を保持）
    # W7: 同じ中身のファイルは 409 になるので、重複を承知で取り込む（集計からは外れる）
    r = client.post(f"/api/ops/centers/{cid}/wms-imports?allow_duplicate=true",
                    files={"file": ("s2.csv", csv.encode("utf-8"), "text/csv")})
    assert r.status_code == 201, r.text
    second = r.json()["summary"]
    assert second["total_cost_jpy"] != first_cost
    pack = next(a for a in second["by_activity"] if a["code"] == "PACK")
    assert pack["cost"] == pytest.approx(300 * per["PACK"]["unit_cost_jpy"], abs=0.05)


def test_demo_seed_allocations_match_sample_import(client):
    """サンプル: 注記なしで直接配賦され、取込の原価は engines/demo の計算と一致、原価率は約62%。"""
    from app.engines import demo

    cid = client.post("/api/ops/demo-seed", json={}).json()["center"]["id"]
    rate = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    assert rate["notes"] == []
    methods = {a["pool_name"]: a["method"] for a in rate["allocations"]}
    assert methods == {"人件費": "labor", "地代家賃": "driver", "フォークリフト": "driver",
                       "梱包資材": "driver", "本社管理費": "time"}
    acts = client.get(f"/api/ops/centers/{cid}/activities").json()
    assert next(a for a in acts if a["code"] == "PICK-PALLET")["drivers"]["runtime_h"] == 40
    ds = demo.build_demo_dataset()
    expected = demo.demo_workload(ds.shipment_records, ds.activities, ds.cost_pools)
    imp = client.get(f"/api/ops/centers/{cid}/wms-imports").json()[0]
    assert imp["summary"]["total_cost_jpy"] == pytest.approx(expected["total_cost_jpy"], rel=1e-9)
    dash = client.get(f"/api/ops/centers/{cid}/dashboard").json()
    assert 0.58 < dash["avg_cost_ratio"] < 0.66
