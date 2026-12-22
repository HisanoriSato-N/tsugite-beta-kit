"""W4: 見積内訳書・履歴・再取得の欠落修正・入力検証のテスト。"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from app.engines import quote as quote_engine


# --------------------------------------------------------------------------
# engine
# --------------------------------------------------------------------------
@pytest.mark.parametrize("ratio,band", [
    (0.0299, "low"), (0.03, "ok"), (0.0575, "ok"), (0.08, "ok"), (0.0801, "high"),
    (None, None), (0.0, "low"),
])
def test_cost_ratio_band_boundaries(ratio, band):
    assert quote_engine.cost_ratio_band(ratio) == band
    ok = quote_engine.is_cost_ratio_ok(ratio)
    assert ok is (None if band is None else band == "ok")


def test_cost_ratio_message_covers_all_bands():
    for band in ("low", "ok", "high", None):
        assert quote_engine.cost_ratio_message(band)
    assert "未入力" in quote_engine.cost_ratio_message(None)


@pytest.mark.parametrize("mix,ok", [
    ({"pallet": 0.1, "case": 0.6, "piece": 0.3}, True),
    ({"case": 0.995}, True),
    ({"case": 1.01}, True),
    ({"case": 0.99}, True),
    ({"case": 0.985}, False),
    ({"case": 0.85}, False),
    ({"case": 1.02}, False),
    ({}, False),
])
def test_validate_pack_mix_boundaries(mix, ok):
    err = quote_engine.validate_pack_mix(mix)
    assert (err is None) is ok
    if not ok:
        assert "100%" in err


def test_validate_pack_mix_message_shows_current_total():
    assert "今は 85%" in quote_engine.validate_pack_mix({"case": 0.5, "piece": 0.35})


def test_build_document_hand_calc():
    lines = [
        {"code": "PICK-CASE", "label": "ケース", "occurrences": 1.0, "unit_rate_jpy": 10.0,
         "planned_sec": 20.0, "amount_jpy": 10.0},
        {"code": "INSERT", "label": "封入", "occurrences": 2.0, "unit_rate_jpy": 5.0,
         "planned_sec": 20.0, "amount_jpy": 10.0},
    ]
    doc = quote_engine.build_document({
        "monthly_qty": 100, "storage_units": 2, "storage_unit_price_jpy": 1000,
        "shipping_jpy_per_unit": 30, "sga_pct": 0.1, "margin_pct": 0.2,
        "cargo_value_per_unit_jpy": 1000,
    }, lines)
    assert doc["work_cost_per_unit_jpy"] == 20.0
    assert doc["monthly_storage_jpy"] == 2000.0
    assert doc["storage_per_unit_jpy"] == 20.0
    assert doc["monthly_shipping_jpy"] == 3000.0
    assert doc["per_unit_cost_jpy"] == 70.0
    assert doc["sga_amount_per_unit_jpy"] == 7.0
    assert doc["margin_amount_per_unit_jpy"] == 14.0
    assert doc["per_unit_price_jpy"] == 91.0
    assert doc["total_jpy"] == 9100.0
    assert doc["cost_ratio"] == 0.091 and doc["cost_ratio_band"] == "high"
    ins = doc["lines"][1]
    assert ins.line_no == 2 and ins.std_sec == 10.0
    assert ins.monthly_occurrences == 200.0 and ins.monthly_amount_jpy == 1000.0


def test_build_document_zero_qty_and_zero_occurrences():
    doc = quote_engine.build_document(
        {"monthly_qty": 0, "storage_units": 5, "storage_unit_price_jpy": 100},
        [{"label": "x", "occurrences": 0, "planned_sec": 0, "amount_jpy": 0}],
    )
    assert doc["storage_per_unit_jpy"] == 0.0
    assert doc["lines"][0].std_sec == 0.0
    assert doc["cost_ratio"] is None and doc["cost_ratio_band"] is None


# --------------------------------------------------------------------------
# api
# --------------------------------------------------------------------------
def _setup_center(client) -> str:
    r = client.post("/api/ops/centers", json={"name": "W4センター（架空）", "hourly_rate_jpy": 1000})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    # フルコスト時間単価 1800 円/時
    for kind, amt in [("labor", 100000), ("overhead", 80000)]:
        client.post(f"/api/ops/centers/{cid}/cost-pools",
                    json={"kind": kind, "name": kind, "amount_jpy": amt})
    # PICK-CASE 20秒=10円、WRAP 80秒=40円、PACK 120秒=60円
    for name, code, sec in [("ケースピッキング", "PICK-CASE", 20),
                            ("ラッピング", "WRAP", 80), ("梱包", "PACK", 120)]:
        r = client.post(f"/api/ops/centers/{cid}/activities",
                        json={"name": name, "code": code, "std_sec": sec})
        assert r.status_code == 201, r.text
    return cid


_BODY = {
    "customer": "西村商店（架空）",
    "pack_mix": {"case": 1.0},
    "wrap": True, "pack": True, "inspect": "all",   # INSPECT は未登録 → missing
    "monthly_qty": 1000,
    "storage_units": 10, "storage_unit_price_jpy": 5000,
    "shipping_jpy_per_unit": 300,
    "sga_pct": 0.10, "margin_pct": 0.15,
    "cargo_value_per_unit_jpy": 10000,
}


def test_refetch_keeps_codes_order_missing_and_band(client):
    cid = _setup_center(client)
    r = client.post(f"/api/ops/centers/{cid}/quotes", json=_BODY)
    assert r.status_code == 201, r.text
    q = r.json()
    assert [l["code"] for l in q["lines"]] == ["PICK-CASE", "WRAP", "PACK"]
    assert q["missing_codes"] == ["INSPECT"]
    assert q["per_unit_price_jpy"] == 575.0 and q["cost_ratio_band"] == "ok"

    got = client.get(f"/api/ops/quotes/{q['id']}").json()
    for key in ("lines", "missing_codes", "cost_ratio", "cost_ratio_ok", "cost_ratio_band",
                "per_unit_cost_jpy", "per_unit_price_jpy", "total_jpy",
                "work_cost_per_unit_jpy", "storage_per_unit_jpy", "shipping_per_unit_jpy"):
        assert got[key] == q[key], key
    listed = client.get(f"/api/ops/centers/{cid}/quotes").json()
    assert listed[0]["lines"] == q["lines"] and listed[0]["missing_codes"] == ["INSPECT"]


def test_band_high_and_none(client):
    cid = _setup_center(client)
    high = client.post(f"/api/ops/centers/{cid}/quotes",
                       json={**_BODY, "cargo_value_per_unit_jpy": 2000}).json()
    assert high["cost_ratio_band"] == "high" and high["cost_ratio_ok"] is False
    none = client.post(f"/api/ops/centers/{cid}/quotes",
                       json={**_BODY, "cargo_value_per_unit_jpy": None}).json()
    assert none["cost_ratio_band"] is None and none["cost_ratio_ok"] is None
    assert client.get(f"/api/ops/quotes/{high['id']}").json()["cost_ratio_band"] == "high"


def test_legacy_rows_without_code_are_backfilled(client):
    """W4 以前の行（code・line_no・missing_codes が NULL）でも code を逆引きする。"""
    cid = _setup_center(client)
    from app.db import Activity, Quote, QuoteLine

    with client.SessionLocal() as db:
        pack = db.query(Activity).filter(Activity.center_id == uuid.UUID(cid),
                                         Activity.code == "PACK").one()
        q = Quote(center_id=uuid.UUID(cid), customer="旧データ", sheet_json={"sga_pct": 0.1},
                  per_unit_cost_jpy=100.0, per_unit_price_jpy=110.0, total_jpy=11000.0,
                  margin_pct=0.0, cost_ratio=None, monthly_qty=100.0)
        q.lines.append(QuoteLine(activity_id=pack.id, label="梱包（現場名）", occurrences=1.0,
                                 unit_rate_jpy=60.0, planned_sec=120.0, amount_jpy=60.0))
        q.lines.append(QuoteLine(activity_id=None, label="ラッピング", occurrences=1.0,
                                 unit_rate_jpy=40.0, planned_sec=80.0, amount_jpy=40.0))
        q.lines.append(QuoteLine(activity_id=None, label="自由作業", occurrences=1.0,
                                 unit_rate_jpy=0.0, planned_sec=0.0, amount_jpy=0.0))
        db.add(q)
        db.commit()
        qid = str(q.id)
    got = client.get(f"/api/ops/quotes/{qid}").json()
    codes = {l["label"]: l["code"] for l in got["lines"]}
    assert codes == {"梱包（現場名）": "PACK", "ラッピング": "WRAP", "自由作業": None}
    assert got["missing_codes"] == []
    doc = client.get(f"/api/ops/quotes/{qid}/document")
    assert doc.status_code == 200, doc.text
    assert doc.json()["cost_ratio_band"] is None


@pytest.mark.parametrize("patch,status,needle", [
    ({"pack_mix": {"case": 0.85}}, 400, "今は 85%"),
    ({"pack_mix": {"case": 0.5, "piece": 0.495}}, 201, None),
    ({"pack_mix": {}}, 400, "100%"),
    ({"monthly_qty": 0}, 400, "月の出荷数"),
    ({"sga_pct": 1.5}, 422, None),
    ({"margin_pct": 1.01}, 422, None),
    ({"split_unit": 1001}, 422, None),
    ({"insert_count": 51}, 422, None),
    ({"pack_mix": {"case": 1.2}}, 422, None),
])
def test_quote_input_validation(client, patch, status, needle):
    cid = _setup_center(client)
    r = client.post(f"/api/ops/centers/{cid}/quotes", json={**_BODY, **patch})
    assert r.status_code == status, r.text
    if needle:
        assert needle in r.json()["detail"]


def test_get_missing_quote_is_404_japanese(client):
    r = client.get(f"/api/ops/quotes/{uuid.uuid4()}")
    assert r.status_code == 404 and r.json()["detail"] == "見積もりが見つかりません"
    r = client.get(f"/api/ops/quotes/{uuid.uuid4()}/document")
    assert r.status_code == 404 and r.json()["detail"] == "見積もりが見つかりません"


def test_delete_is_idempotent_and_cascades_lines(client):
    cid = _setup_center(client)
    qid = client.post(f"/api/ops/centers/{cid}/quotes", json=_BODY).json()["id"]
    assert client.delete(f"/api/ops/quotes/{qid}").status_code == 204
    assert client.delete(f"/api/ops/quotes/{qid}").status_code == 204
    assert client.get(f"/api/ops/quotes/{qid}").status_code == 404
    assert client.get(f"/api/ops/centers/{cid}/quotes").json() == []
    with client.engine.connect() as conn:
        n = conn.execute(text("SELECT COUNT(*) FROM quote_lines")).scalar_one()
    assert n == 0


def test_document_numbers_match_hand_calc(client):
    cid = _setup_center(client)
    q = client.post(f"/api/ops/centers/{cid}/quotes",
                    json={**_BODY, "split_unit": 5}).json()
    r = client.get(f"/api/ops/quotes/{q['id']}/document")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["quote_no"].startswith("Q-") and d["quote_no"].endswith(q["id"].replace("-", "")[:6].upper())
    assert d["center_name"] == "W4センター（架空）" and d["customer"] == "西村商店（架空）"
    # 作業: ケース 10 + 小分け(未登録) + ラッピング 40 + 梱包 60 = 110円/個
    assert [l["code"] for l in d["lines"]] == ["PICK-CASE", "WRAP", "PACK"]
    case = d["lines"][0]
    assert case == {
        "line_no": 1, "code": "PICK-CASE", "label": "ケースピッキング",
        "occurrences_per_unit": 1.0, "std_sec": 20.0, "unit_rate_jpy": 10.0,
        "amount_per_unit_jpy": 10.0, "monthly_occurrences": 1000.0, "monthly_amount_jpy": 10000.0,
    }
    assert d["work_cost_per_unit_jpy"] == 110.0
    assert d["monthly_storage_jpy"] == 50000.0 and d["storage_per_unit_jpy"] == 50.0
    assert d["shipping_per_unit_jpy"] == 300.0 and d["monthly_shipping_jpy"] == 300000.0
    assert d["per_unit_cost_jpy"] == 460.0
    assert d["sga_amount_per_unit_jpy"] == 46.0 and d["margin_amount_per_unit_jpy"] == 69.0
    assert d["per_unit_price_jpy"] == 575.0 == q["per_unit_price_jpy"]
    assert d["total_jpy"] == 575000.0 == q["total_jpy"]
    assert d["cost_ratio"] == 0.0575 and d["cost_ratio_band"] == "ok"
    assert "目安" in d["cost_ratio_message"]
    assert d["conditions"]["case"] == 1.0 and d["conditions"]["wrap"] is True
    assert d["conditions"]["inspect"] == "all" and d["conditions"]["split_unit"] == 5
    notes = " ".join(d["notes"])
    assert "SPLIT" in notes and "INSPECT" in notes and "小分けは1個につき1回" in notes
    assert d["quote"]["missing_codes"] == ["SPLIT", "INSPECT"]


def test_document_is_stable_after_master_change(client):
    """作成後に標準時間を変えても、内訳書は作成時の単価のまま（監査で再現できる）。"""
    cid = _setup_center(client)
    q = client.post(f"/api/ops/centers/{cid}/quotes", json=_BODY).json()
    before = client.get(f"/api/ops/quotes/{q['id']}/document").json()
    acts = client.get(f"/api/ops/centers/{cid}/activities").json()
    pack = next(a for a in acts if a["code"] == "PACK")
    r = client.patch(f"/api/ops/activities/{pack['id']}", json={"std_sec": 999})
    assert r.status_code == 200, r.text
    after = client.get(f"/api/ops/quotes/{q['id']}/document").json()
    assert after["lines"] == before["lines"] and after["total_jpy"] == before["total_jpy"]
