"""M1: サンプルのバラピッキング単価が非現実的（1回 ¥65.63）になる不具合の再現テスト。

docs/TEST_PLAN.md §22。直す前は失敗し、直した後に通る形で書く。数値はすべて架空。
外部 API（Anthropic・Google）は呼ばない。

原因: サンプルの荷姿別出荷量でバラ（PC）が F-620 だけ（月約18回）。面積で振り分ける地代家賃の
2%（¥1,125/月）を18回で割るため、標準時間 9.28秒（時間分 ¥3.44）に ¥62 の上乗せが付いていた。
"""
from __future__ import annotations

from datetime import date

import pytest

from app.engines import cost as cost_engine
from app.engines import demo
from app.engines import wms as wms_engine

TODAY = date(2026, 10, 26)
LOW_MSG = "基準の回数が少ないため単価が高く出ています"
MAX_RATIO = 3.0  # 標準時間ベース（時間分）の何倍まで許すか

# 画面（web/app/ops/page.tsx の QuotePanel）の既定値
WEB_DEFAULT_QUOTE = {
    "customer": None,
    "pack_mix": {"pallet": 0, "case": 0.5, "piece": 0.5},
    "split_unit": 0, "wrap": False, "insert_count": 0, "inspect": "none", "pack": True,
    "monthly_qty": 30000, "storage_units": 0, "storage_unit_price_jpy": 5000,
    "shipping_jpy_per_unit": 0, "sga_pct": 0.1, "margin_pct": 0.15,
    "cargo_value_per_unit_jpy": None,
}
# スモーク（§13）の見積（全作業を使う）
FULL_QUOTE = {
    "customer": "サンプル商事（架空）",
    "pack_mix": {"pallet": 0.1, "case": 0.6, "piece": 0.3},
    "split_unit": 5, "wrap": True, "insert_count": 1, "inspect": "sample",
    "pack": True, "monthly_qty": 20000,
}


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router
    from app.engines import ship_dates

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)
    monkeypatch.setattr(ship_dates, "today_jst", lambda: TODAY)


def _demo_volumes() -> dict:
    ds = demo.build_demo_dataset()
    plain = {a["code"]: a for a in ds.activities}
    rate = cost_engine.charge_rate(demo.DEMO_HOURLY_RATE_JPY, ds.cost_pools)
    return cost_engine.monthly_volumes(
        wms_engine.compute_workload(ds.shipment_records, plain, rate.full_rate_jpy), today=TODAY)


def _seed(client) -> str:
    r = client.post("/api/ops/demo-seed", json={})
    assert r.status_code in (200, 201), r.text
    return r.json()["center"]["id"]


# --------------------------------------------------------------------------
# 1. サンプルの荷姿別出荷量: バラもケース並みに出る
# --------------------------------------------------------------------------
def test_m1_demo_piece_volume_is_realistic():
    vols = _demo_volumes()
    piece = vols.get("PICK-PIECE") or 0.0
    case = vols.get("PICK-CASE") or 0.0
    assert piece >= cost_engine.LOW_VOLUME_THRESHOLD * 10, vols  # 月1,000回以上
    assert piece >= case * 0.3, vols                              # ケースの3割以上
    assert case >= piece * 0.3, vols                              # ケースも減らしすぎない


# --------------------------------------------------------------------------
# 2. サンプル投入後の見積: 各作業の単価が標準時間ベースの数倍以内
# --------------------------------------------------------------------------
@pytest.mark.parametrize("body", [WEB_DEFAULT_QUOTE, FULL_QUOTE], ids=["web_default", "full"])
def test_m1_demo_quote_unit_rates_within_multiple_of_std_time(client, body):
    cid = _seed(client)
    rate = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    full_rate = rate["full_rate_jpy"]
    std = {a["code"]: a["std_sec"] for a in client.get(f"/api/ops/centers/{cid}/activities").json()}
    r = client.post(f"/api/ops/centers/{cid}/quotes", json=body)
    assert r.status_code == 201, r.text
    q = r.json()
    assert q["lines"] and q["missing_codes"] == []
    for ln in q["lines"]:
        base = std[ln["code"]] / 3600.0 * full_rate
        assert ln["unit_rate_jpy"] <= base * MAX_RATIO, (ln["code"], ln["unit_rate_jpy"], base)
    piece = next(ln for ln in q["lines"] if ln["code"] == "PICK-PIECE")
    assert piece["unit_rate_jpy"] < 10.0, piece  # 直す前は 65.63
    # サンプルでは注記は出ない（基準の回数は十分）
    assert not any(LOW_MSG in n for n in q["notes"])
    assert not any(LOW_MSG in n for n in rate["notes"])


# --------------------------------------------------------------------------
# 3. エンジン: 基準の回数が少ない（月100回未満）作業へ直接振り分けたら注記
# --------------------------------------------------------------------------
def _drivers(vol_piece: float):
    return [
        cost_engine.ActivityDriver(key="c", code="PICK-CASE", name="ケースピッキング", std_sec=24.0,
                                   monthly_volume=9000.0, drivers={"area_m2": 490.0}),
        cost_engine.ActivityDriver(key="p", code="PICK-PIECE", name="バラピッキング", std_sec=9.28,
                                   monthly_volume=vol_piece, drivers={"area_m2": 10.0}),
    ]


POOLS = [
    {"kind": "labor", "name": "人件費", "amount_jpy": 225_000.0, "alloc_basis": "time"},
    {"kind": "space", "name": "地代家賃", "amount_jpy": 56_250.0, "alloc_basis": "area"},
]


def test_m1_engine_low_volume_note():
    al = cost_engine.allocate(1200, POOLS, _drivers(18.0))
    p = al.per_activity["p"]
    assert p["surcharge_jpy"] == pytest.approx(1125.0 / 18.0, rel=1e-3)  # 再現: 1回 ¥62.5
    assert p["low_volume"] is True
    assert al.per_activity["c"]["low_volume"] is False
    hits = [n for n in al.notes if LOW_MSG in n]
    assert len(hits) == 1 and "バラピッキング" in hits[0] and "18" in hits[0], al.notes


def test_m1_engine_no_note_at_or_above_threshold():
    al = cost_engine.allocate(1200, POOLS, _drivers(float(cost_engine.LOW_VOLUME_THRESHOLD)))
    assert al.per_activity["p"]["low_volume"] is False
    assert not any(LOW_MSG in n for n in al.notes)


def test_m1_engine_no_note_when_time_allocated():
    """作業時間で配賦する費目だけなら、回数が少なくても単価は上がらないので注記しない。"""
    pools = [POOLS[0], {"kind": "overhead", "name": "本社管理費", "amount_jpy": 25_000.0,
                        "alloc_basis": "time"}]
    al = cost_engine.allocate(1200, pools, _drivers(18.0))
    assert al.per_activity["p"]["low_volume"] is False
    assert not any(LOW_MSG in n for n in al.notes)


# --------------------------------------------------------------------------
# 4. API: 回数が少ないと、見積の応答と配賦の内訳に注記が出る
# --------------------------------------------------------------------------
def test_m1_api_quote_and_charge_rate_show_low_volume_note(client):
    cid = _seed(client)
    acts = client.get(f"/api/ops/centers/{cid}/activities").json()
    piece = next(a for a in acts if a["code"] == "PICK-PIECE")
    r = client.patch(f"/api/ops/activities/{piece['id']}",
                     json={"drivers": {"area_m2": 10.0, "headcount": 0.05, "monthly_volume": 18}})
    assert r.status_code == 200, r.text

    rate = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    assert any(LOW_MSG in n and "バラピッキング" in n for n in rate["notes"]), rate["notes"]
    row = next(x for x in rate["per_activity"] if x["code"] == "PICK-PIECE")
    assert row["low_volume"] is True

    q = client.post(f"/api/ops/centers/{cid}/quotes", json=WEB_DEFAULT_QUOTE).json()
    assert any(LOW_MSG in n and "バラピッキング" in n for n in q["notes"]), q

    # 見積に使わない作業の注記は見積には出さない（バラなし）
    q2 = client.post(f"/api/ops/centers/{cid}/quotes", json={
        "pack_mix": {"case": 1.0}, "monthly_qty": 100}).json()
    assert not any(LOW_MSG in n for n in q2["notes"]), q2
