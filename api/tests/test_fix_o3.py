"""修正 O3: 対策前に inf で保存された見積・作業・棚があると一覧が 500 になる（TEST_PLAN §28）。

O1・TP-BH6-07・TP-BH7-12 で新しく inf・NaN が入ることは止めたが、それより前に保存された行は
DB に残る。応答の JSON は inf・NaN を表せないため、読み出すたびに 500 になっていた。
直し方: 読み出しで null にし、``non_finite``・``non_finite_fields``・``non_finite_warning`` を付ける。
DB の値は自動では直さない（正しい値は人が決める）。

テストでは API を通さず DB に直接 inf・-inf を入れて再現する。SQLite は NOT NULL 列の NaN を
NULL として扱い入れられないため、NaN は O3-07 でスキーマに直接渡して確かめる。
"""
from __future__ import annotations

import math
import uuid

import pytest

from tests.helpers import _make_center

INF = float("inf")
_WARN_HEAD = "数値の異常："


def _get(client, url):
    r = client.get(url)
    assert r.status_code == 200, r.text
    return r.json()


def _insert_activity(client, cid, **vals):
    from app.db import Activity

    base = {"name": "壊れた作業", "net_sec": 10.0, "std_sec": 12.0, "allowance_pct": 0.2,
            "material_cost_jpy": 0.0}
    base.update(vals)
    with client.SessionLocal() as db:
        a = Activity(center_id=uuid.UUID(cid), **base)
        db.add(a)
        db.commit()
        return str(a.id)


def _insert_location(client, cid, code, **vals):
    from app.db import Location

    with client.SessionLocal() as db:
        loc = Location(center_id=uuid.UUID(cid), code=code, **{"io_distance": 1.0, **vals})
        db.add(loc)
        db.commit()
        return str(loc.id)


def _insert_quote(client, cid, *, total=INF, cost_ratio=INF, line_amount=INF):
    from app.db import Quote, QuoteLine

    with client.SessionLocal() as db:
        q = Quote(center_id=uuid.UUID(cid), customer="壊れた見積", per_unit_cost_jpy=10.0,
                  per_unit_price_jpy=12.0, total_jpy=total, margin_pct=0.1, cost_ratio=cost_ratio,
                  monthly_qty=100.0, sheet_json={"sga_pct": 0.1}, missing_codes=[])
        q.lines.append(QuoteLine(label="ケースピッキング", code="PICK-CASE", line_no=1,
                                 occurrences=1.0, unit_rate_jpy=5.0, planned_sec=10.0,
                                 amount_jpy=line_amount))
        db.add(q)
        db.commit()
        return str(q.id)


def _raw(client, model, row_id, col):
    from app import db as dbm

    with client.SessionLocal() as db:
        return getattr(db.get(getattr(dbm, model), uuid.UUID(row_id)), col)


# O3-01: 作業。inf・-inf が残っていても一覧は 200。その項目は null、警告が付く。ふつうの行はそのまま
@pytest.mark.parametrize("field", ["net_sec", "std_sec", "allowance_pct", "material_cost_jpy"])
@pytest.mark.parametrize("bad", [INF, -INF])
def test_o3_01_activity_list_with_non_finite_is_200(client, field, bad):
    cid = _make_center(client)
    ok = client.post(f"/api/ops/centers/{cid}/activities",
                     json={"name": "ふつう", "code": "PACK", "net_sec": 10}).json()
    aid = _insert_activity(client, cid, code="PICK-CASE", **{field: bad})
    acts = {a["id"]: a for a in _get(client, f"/api/ops/centers/{cid}/activities")}
    a = acts[aid]
    assert a[field] is None
    assert a["non_finite"] is True and a["non_finite_fields"] == [field]
    w = a["non_finite_warning"]
    assert w.startswith(_WARN_HEAD) and "この作業" in w and "［編集］" in w
    if field == "allowance_pct":
        assert a["allowance_warning"] is None
    for k in ("net_sec", "std_sec", "allowance_pct", "material_cost_jpy"):
        if k != field:
            assert math.isfinite(a[k])
    o = acts[ok["id"]]
    assert o["non_finite"] is False and o["non_finite_fields"] == [] and o["non_finite_warning"] is None
    # 自動では直さない（DB の値は残る）
    assert _raw(client, "Activity", aid, field) == bad


# O3-02: 作業。名前だけの更新でも 200 で同じ警告。正しい値を入れ直すと警告が消える
def test_o3_02_activity_patch_and_fix(client):
    cid = _make_center(client)
    aid = _insert_activity(client, cid, net_sec=INF, std_sec=INF)
    r = client.patch(f"/api/ops/activities/{aid}", json={"name": "壊れた作業2"})
    assert r.status_code == 200, r.text
    assert r.json()["non_finite"] is True and r.json()["non_finite_fields"] == ["net_sec", "std_sec"]
    assert "正味時間・標準時間" in r.json()["non_finite_warning"]
    r = client.patch(f"/api/ops/activities/{aid}", json={"net_sec": 10})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["non_finite"] is False and body["non_finite_warning"] is None
    assert body["net_sec"] == 10 and math.isfinite(body["std_sec"])


# O3-03: 作業。時間単価（費目ありでも）は 200。壊れた作業の行は null と警告
def test_o3_03_charge_rate_with_non_finite_activity_is_200(client):
    cid = _make_center(client)
    client.post(f"/api/ops/centers/{cid}/activities", json={"name": "ふつう", "code": "PACK", "net_sec": 10})
    aid = _insert_activity(client, cid, code="PICK-CASE", std_sec=-INF)
    r = client.post(f"/api/ops/centers/{cid}/cost-pools",
                    json={"kind": "space", "name": "倉庫賃料", "amount_jpy": 100000, "alloc_basis": "time"})
    assert r.status_code == 201, r.text
    body = _get(client, f"/api/ops/centers/{cid}/charge-rate")
    row = next(x for x in body["per_activity"] if x["activity_id"] == aid)
    assert row["non_finite"] is True and row["std_sec"] is None
    assert row["non_finite_warning"].startswith(_WARN_HEAD)


# O3-04: 見積。一覧・1件の取得は 200。壊れた項目は null、明細は lines[0].amount_jpy で知らせる
def test_o3_04_quote_list_and_get_with_non_finite_is_200(client):
    cid = _make_center(client)
    qid = _insert_quote(client, cid)
    good = _insert_quote(client, cid, total=1200.0, cost_ratio=0.05, line_amount=500.0)
    rows = {q["id"]: q for q in _get(client, f"/api/ops/centers/{cid}/quotes")}
    q = rows[qid]
    assert q["total_jpy"] is None and q["cost_ratio"] is None
    assert q["cost_ratio_ok"] is None and q["cost_ratio_band"] is None
    assert q["work_cost_per_unit_jpy"] is None
    assert q["lines"][0]["amount_jpy"] is None and q["lines"][0]["non_finite"] is True
    assert q["non_finite"] is True
    assert set(q["non_finite_fields"]) == {"total_jpy", "work_cost_per_unit_jpy", "cost_ratio",
                                           "lines[0].amount_jpy"}
    w = q["non_finite_warning"]
    assert w.startswith(_WARN_HEAD) and "この見積" in w and "月間総額" in w and "明細の金額" in w
    assert "作り直して" in w
    assert q["per_unit_cost_jpy"] == 10.0  # 壊れていない項目はそのまま
    g = rows[good]
    assert g["non_finite"] is False and g["non_finite_warning"] is None and g["total_jpy"] == 1200.0
    one = _get(client, f"/api/ops/quotes/{qid}")
    assert one["non_finite"] is True and one["total_jpy"] is None
    assert _raw(client, "Quote", qid, "total_jpy") == INF


# O3-05: 見積。内訳書は 500 にせず 409（日本語の理由）。消すことはできる
def test_o3_05_quote_document_is_409_and_delete_works(client):
    cid = _make_center(client)
    qid = _insert_quote(client, cid, total=1200.0, cost_ratio=None, line_amount=-INF)
    r = client.get(f"/api/ops/quotes/{qid}/document")
    assert r.status_code == 409, r.text
    assert r.json()["detail"].startswith(_WARN_HEAD) and "作り直して" in r.json()["detail"]
    assert client.delete(f"/api/ops/quotes/{qid}").status_code == 204
    assert _get(client, f"/api/ops/centers/{cid}/quotes") == []


# O3-06: 棚。一覧・配置図は 200。壊れた項目は null と警告。値を入れ直すと消える
def test_o3_06_location_list_and_floor_with_non_finite_is_200(client):
    cid = _make_center(client)
    lid = _insert_location(client, cid, "A-01", io_distance=INF, x=-INF, y=1.0)
    ok = _insert_location(client, cid, "A-02", io_distance=3.0)
    rows = {x["id"]: x for x in _get(client, f"/api/ops/centers/{cid}/locations")}
    loc = rows[lid]
    assert loc["io_distance"] is None and loc["x"] is None and loc["y"] == 1.0
    assert loc["non_finite"] is True and loc["non_finite_fields"] == ["io_distance", "x"]
    w = loc["non_finite_warning"]
    assert w.startswith(_WARN_HEAD) and "この棚" in w and "出入口からの距離" in w
    assert rows[ok]["non_finite"] is False and rows[ok]["io_distance"] == 3.0
    floor = _get(client, f"/api/ops/centers/{cid}/floor")
    assert {x["id"]: x["non_finite"] for x in floor["locations"]} == {lid: True, ok: False}
    r = client.patch(f"/api/ops/locations/{lid}", json={"io_distance": 5})
    assert r.status_code == 200, r.text
    assert r.json()["io_distance"] == 5 and r.json()["non_finite_fields"] == ["x"]
    assert _raw(client, "Location", lid, "x") == -INF  # 自動では直さない


# O3-07: スキーマ単体。NaN・入れ子（振り分けの数値・実測）も null にする。応答の作り直しでも項目名が残る
def test_o3_07_schema_scrubs_nan_and_nested():
    from datetime import datetime, timezone

    from app.schemas import ActivityOut, QuoteLineOut, QuoteOut

    now = datetime.now(timezone.utc)
    a = ActivityOut.model_validate({
        "id": uuid.uuid4(), "center_id": uuid.uuid4(), "name": "x", "uom": "個", "strain": "normal",
        "net_sec": float("nan"), "allowance_pct": 0.2, "std_sec": 12.0, "material_cost_jpy": 0.0,
        "driver_json": {"area_m2": INF}, "observations_json": [1.0, float("nan")], "cv": -INF,
        "created_at": now,
    })
    assert a.net_sec is None and a.drivers is None and a.observations is None and a.cv is None
    assert a.non_finite_fields == ["net_sec", "cv", "drivers", "observations"]
    again = ActivityOut.model_validate(a.model_dump())
    assert again.non_finite_fields == a.non_finite_fields and again.non_finite_warning == a.non_finite_warning
    line = QuoteLineOut(label="x", occurrences=1.0, unit_rate_jpy=float("nan"), planned_sec=1.0,
                        amount_jpy=1.0)
    q = QuoteOut(center_id=uuid.uuid4(), per_unit_cost_jpy=1.0, per_unit_price_jpy=1.0,
                 total_jpy=1.0, monthly_qty=1.0, margin_pct=0.0, sga_pct=0.0,
                 work_cost_per_unit_jpy=1.0, storage_per_unit_jpy=0.0, shipping_per_unit_jpy=0.0,
                 lines=[line])
    assert q.non_finite_fields == ["lines[0].unit_rate_jpy"] and "明細の単価" in q.non_finite_warning
    # JSON にできる（以前は ValueError で 500）
    assert "NaN" not in q.model_dump_json() and "Infinity" not in a.model_dump_json()
