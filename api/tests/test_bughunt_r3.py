"""バグ報告 第3回（TP-BH3）の再現テスト。docs/TEST_PLAN.md §16。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・人名はすべて架空。
外部 API（Anthropic・Google）は呼ばない（WMS の列対応はキーワード一致）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from app.engines import forecast as fe
from app.engines import slotting as se
from app.engines import wms as we

from tests.helpers import _make_center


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
# TP-BH3-03: 区分なしの品目が危険物用の棚を先に使い、危険物の品目が置けなくなる
# --------------------------------------------------------------------------
def _hazard_case():
    items = [
        se.SlotItem(code="A", frequency=100.0),
        se.SlotItem(code="H", frequency=1.0, hazard=frozenset({"flammable"})),
    ]
    locs = [
        se.SlotLocation(id="1", code="HZ-01", io_distance=1.0, hazard=frozenset({"flammable"})),
        se.SlotLocation(id="2", code="N-01", io_distance=2.0),
    ]
    return items, locs


def test_tp_bh3_03_hazard_slot_is_kept_for_hazard_item():
    items, locs = _hazard_case()
    out = se.build_proposal(items, locs)
    got = {p["item_code"]: p["location_code"] for p in out["placements"]}
    assert got == {"A": "N-01", "H": "HZ-01"}
    assert out["unplaced"] == []
    # 素朴配置（コード順）も同じ2品目を置く: A→N-01（2×100）＋ H→HZ-01（1×1）＝ 201
    assert out["travel_naive"] == 201.0
    assert out["travel_optimized"] == 201.0


def test_tp_bh3_03b_hazard_slot_still_used_when_not_needed():
    # 危険物の品目がなければ、区分なしの品目は近い危険物棚を使ってよい（従来どおり）
    items = [se.SlotItem(code="A", frequency=100.0)]
    locs = [
        se.SlotLocation(id="1", code="HZ-01", io_distance=1.0, hazard=frozenset({"flammable"})),
        se.SlotLocation(id="2", code="N-01", io_distance=2.0),
    ]
    out = se.build_proposal(items, locs)
    assert out["placements"][0]["location_code"] == "HZ-01"
    # 危険物棚が2つあり、危険物の品目が1つなら、近い方を区分なしの品目が使える
    items = [
        se.SlotItem(code="A", frequency=100.0),
        se.SlotItem(code="H", frequency=1.0, hazard=frozenset({"flammable"})),
    ]
    locs.append(se.SlotLocation(id="3", code="HZ-02", io_distance=10.0, hazard=frozenset({"flammable"})))
    out = se.build_proposal(items, locs)
    got = {p["item_code"]: p["location_code"] for p in out["placements"]}
    assert got == {"A": "HZ-01", "H": "HZ-02"} and out["unplaced"] == []


def test_tp_bh3_03c_wider_hazard_slot_kept_for_item_that_needs_it():
    # 区分が少ない危険物の品目も、区分の多い棚を必要な品目に残す
    items = [
        se.SlotItem(code="F", frequency=50.0, hazard=frozenset({"flammable"})),
        se.SlotItem(code="FC", frequency=1.0, hazard=frozenset({"flammable", "corrosive"})),
    ]
    locs = [
        se.SlotLocation(id="1", code="FC-01", io_distance=1.0, hazard=frozenset({"flammable", "corrosive"})),
        se.SlotLocation(id="2", code="F-01", io_distance=2.0, hazard=frozenset({"flammable"})),
    ]
    out = se.build_proposal(items, locs)
    got = {p["item_code"]: p["location_code"] for p in out["placements"]}
    assert got == {"F": "F-01", "FC": "FC-01"} and out["unplaced"] == []


# --------------------------------------------------------------------------
# TP-BH3-04: 入荷予定の「1週後」は来週（予測の2週目）。今週の欠品を見逃さない
# --------------------------------------------------------------------------
def test_tp_bh3_04_one_week_offset_arrives_next_week():
    f = [70.0] * 13
    plan = fe.inventory_plan(f, fe.ItemParams(on_hand=10, on_order=[(1, 100)], lead_time_weeks=2),
                             z=1.6449, sigma=0.0)
    assert plan.projected[0] == -60.0          # 今週末: 10 − 70
    assert plan.projected[1] == -30.0          # 来週末: −60 ＋ 100 − 70
    assert plan.stockout_week_index == 0
    assert plan.position == 110.0              # ポジションは従来どおり手持ち＋入荷予定


def test_tp_bh3_04b_offset_equal_to_horizon_is_outside_projection():
    # 予測13週（h=0..12）。week_offset=12 は最後の週、13 は期間の外（ポジションだけ）
    f = [10.0] * 13
    p12 = fe.inventory_plan(f, fe.ItemParams(on_hand=200, on_order=[(12, 50)]), z=1.6449, sigma=0.0)
    p13 = fe.inventory_plan(f, fe.ItemParams(on_hand=200, on_order=[(13, 50)]), z=1.6449, sigma=0.0)
    assert p12.projected[11] == 80.0 and p12.projected[12] == 120.0
    assert p13.projected[12] == 70.0 and p13.position == 250.0


# --------------------------------------------------------------------------
# TP-BH3-05: 棚最適化の A/B/C も「先頭の品目は必ず A」
# --------------------------------------------------------------------------
def test_tp_bh3_05_top_item_is_always_rank_a():
    items, locs = _hazard_case()
    out = se.build_proposal(items, locs)
    ranks = {p["item_code"]: p["rank"] for p in out["placements"]}
    assert ranks["A"] == "A"
    items = [se.SlotItem(code=c, frequency=v) for c, v in (("X", 80.0), ("Y", 10.0), ("Z", 10.0))]
    se.rank_items(items)
    assert [i.rank for i in items] == ["A", "B", "C"]   # 80% → A、90% → B、100% → C
    # ABC 分析（wms._abc_assign）と同じ判定
    ordered = [{"item_code": i.code, "qty": i.frequency} for i in items]
    abc = we._abc_assign(ordered, "qty", 0.7, 0.9)
    assert [abc[i.code][0] for i in items] == [i.rank for i in items]


def test_tp_bh3_05b_slotting_api_top_item_is_a(client):
    cid = _make_center(client, name="ランク（架空）")
    rows = ["出荷日,商品コード,数量,ロケーション"]
    rows += ["2026-10-01,A,1,L1"] * 100 + ["2026-10-01,H,1,L2"]
    assert _upload_wms(client, cid, "\n".join(rows) + "\n").status_code == 201
    for code, io in (("L1", 1), ("L2", 2)):
        r = client.post(f"/api/ops/centers/{cid}/locations",
                        json={"code": code, "io_distance": io, "storage_type": "case", "capacity": 1})
        assert r.status_code == 201, r.text
    r = client.post(f"/api/ops/centers/{cid}/slotting", json={"frequency_basis": "lines"})
    assert r.status_code == 200, r.text
    ranks = {p["item_code"]: p["rank"] for p in r.json()["placements"]}
    assert ranks["A"] == "A"


# --------------------------------------------------------------------------
# TP-BH3-06: 費目の金額・振り分けの数値は有限の値だけ（Infinity は 422・保存しない）
# --------------------------------------------------------------------------
@pytest.mark.parametrize("body", [
    '{"amount_jpy": Infinity}', '{"amount_jpy": NaN}', '{"amount_jpy": 1e300}',
])
def test_tp_bh3_06_cost_pool_patch_rejects_non_finite(client, body):
    cid = _make_center(client, name="費目（架空）")
    pool = client.post(f"/api/ops/centers/{cid}/cost-pools",
                       json={"kind": "space", "name": "家賃", "amount_jpy": 100000}).json()
    r = client.patch(f"/api/ops/cost-pools/{pool['id']}", content=body,
                     headers={"Content-Type": "application/json"})
    assert r.status_code == 422, r.text
    r = client.get(f"/api/ops/centers/{cid}/cost-pools")
    assert r.status_code == 200 and r.json()[0]["amount_jpy"] == 100000
    assert client.get(f"/api/ops/centers/{cid}/charge-rate").status_code == 200


def test_tp_bh3_06b_cost_pool_create_rejects_infinity(client):
    cid = _make_center(client, name="費目（架空）")
    r = client.post(f"/api/ops/centers/{cid}/cost-pools",
                    content='{"kind": "space", "name": "家賃", "amount_jpy": Infinity}',
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    assert client.get(f"/api/ops/centers/{cid}/cost-pools").json() == []


@pytest.mark.parametrize("field", ["area_m2", "runtime_h", "usage", "headcount", "revenue_jpy", "monthly_volume"])
def test_tp_bh3_06c_activity_drivers_reject_infinity(client, field):
    cid = _make_center(client, name="作業（架空）")
    a = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "検品", "code": "INSPECT", "net_sec": 10}).json()
    r = client.patch(f"/api/ops/activities/{a['id']}",
                     content='{"drivers": {"%s": Infinity}}' % field,
                     headers={"Content-Type": "application/json"})
    assert r.status_code == 422, r.text
    r = client.get(f"/api/ops/centers/{cid}/activities")
    assert r.status_code == 200 and r.json()[0]["drivers"] in (None, {})


# --------------------------------------------------------------------------
# TP-BH3-07: 二重取込を止めたときの日付は日本時間
# --------------------------------------------------------------------------
def test_tp_bh3_07_duplicate_import_date_is_japan_date(client):
    from app.db import WmsImport

    cid = _make_center(client, name="二重取込（架空）")
    csv = "出荷日,商品コード,数量\n2026-10-20,A,10\n"
    r = _upload_wms(client, cid, csv)
    assert r.status_code == 201, r.text
    # 2026-10-26 03:15（日本時間）＝ 2026-10-25 18:15（UTC）に取り込んだ
    with client.SessionLocal() as db:
        w = db.get(WmsImport, uuid.UUID(r.json()["id"]))
        w.created_at = datetime(2026, 10, 25, 18, 15, tzinfo=timezone.utc)
        db.commit()
    r = _upload_wms(client, cid, csv)
    assert r.status_code == 409
    assert "2026-10-26 に取り込み済み" in r.json()["detail"]


# --------------------------------------------------------------------------
# TP-BH3-08: 社員番号なしで登録した人に、番号つきの名簿で番号を付ける（二重にしない）
# --------------------------------------------------------------------------
def _import(client, csv: str):
    r = client.post("/api/learning/learners/import", files={"file": ("r.csv", csv.encode("utf-8"), "text/csv")})
    assert r.status_code in (200, 201), r.text
    return r.json()


def test_tp_bh3_08_coded_roster_fills_code_of_codeless_learner(client):
    b1 = _import(client, "氏名,班\n山田太郎,1班\n佐藤花子,2班\n")
    assert b1["created"] == 2
    b2 = _import(client, "氏名,班,社員番号\n山田太郎,1班,E001\n佐藤花子,2班,E002\n")
    assert b2["created"] == 0 and b2["updated"] == 2
    people = client.get("/api/learning/learners").json()
    assert sorted((p["name"], p["code"]) for p in people) == [("佐藤花子", "E002"), ("山田太郎", "E001")]
    # もう一度同じ名簿: 番号で照合して更新のみ
    b3 = _import(client, "氏名,班,社員番号\n山田太郎,1班,E001\n佐藤花子,2班,E002\n")
    assert b3["created"] == 0 and b3["updated"] == 2
    assert len(client.get("/api/learning/learners").json()) == 2


def test_tp_bh3_08b_ambiguous_or_coded_namesake_is_new_person(client):
    # 同じ氏名・班で番号なしが2人いるときは決められないので、新しい人として追加（従来どおり）
    for _ in range(2):
        assert client.post("/api/learning/learners", json={"name": "鈴木一郎", "team": "3班"}).status_code == 201
    b = _import(client, "氏名,班,社員番号\n鈴木一郎,3班,E010\n")
    assert b["created"] == 1 and b["updated"] == 0
    # 同じ氏名・班でも、別の番号がついている人は別人
    assert client.post("/api/learning/learners",
                       json={"name": "高橋次郎", "team": "4班", "code": "E020"}).status_code == 201
    b = _import(client, "氏名,班,社員番号\n高橋次郎,4班,E021\n")
    assert b["created"] == 1 and b["updated"] == 0


# --------------------------------------------------------------------------
# TP-BH3-09: マイナス数量（返品など）で構成比が100%を超えない
# --------------------------------------------------------------------------
def test_tp_bh3_09_negative_qty_does_not_break_shares():
    recs = [
        {"item_code": "A", "qty": 100}, {"item_code": "B", "qty": 60}, {"item_code": "B", "qty": -100},
    ]
    out = we.compute_abc_center(recs, basis="qty")
    shares = {r["item_code"]: r["share"] for r in out["rows"]}
    assert shares == {"A": 1.0, "B": 0.0}
    for r in out["rows"]:
        assert 0.0 <= r["share"] <= 1.0 and 0.0 <= r["cum_share"] <= 1.0
    ys = [p["y"] for p in out["pareto"]]
    assert all(b >= a for a, b in zip(ys, ys[1:])) and max(ys) <= 1.0
    for s in out["summary"]:
        assert 0.0 <= s["share"] <= 1.0
    assert sum(s["share"] for s in out["summary"]) == pytest.approx(1.0)


def test_tp_bh3_09b_all_negative_is_all_c():
    out = we.compute_abc_center([{"item_code": "A", "qty": -5}], basis="qty")
    assert out["rows"][0]["share"] == 0.0 and out["pareto"] == []
