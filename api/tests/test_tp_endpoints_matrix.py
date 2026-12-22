"""テストプラン TP-EP（全エンドポイントの 404・冪等 DELETE・不正 ID・カスケード）。docs/TEST_PLAN.md §5。

ops・forecast・learning の全ルートについて、
- 存在しないセンター／親の ID → 404 と日本語の detail
- 形の誤った UUID → 422
- DELETE は対象が無くても 204（冪等）、2回目も 204
- サンプル投入後の全 GET が 200（E2E の網羅）
を確かめる。外部 API は呼ばない。
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from tests.helpers import _make_center, _make_manual_with_video

NC = "00000000-0000-0000-0000-000000000000"


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)


def _has_japanese(s) -> bool:
    return isinstance(s, str) and any("぀" <= ch <= "ヿ" or "一" <= ch <= "鿿" for ch in s)


CSV = ("伝票番号,出荷日,商品コード,商品名,数量\nD1,2026-07-16,J1,お茶,3\n").encode("utf-8")

# (メソッド, パス, 本文 or files)。{c} は存在しないセンター ID。
CENTER_SCOPED = [
    ("get", "/api/ops/centers/{c}", None),
    ("patch", "/api/ops/centers/{c}", {"name": "x"}),
    ("get", "/api/ops/centers/{c}/activities", None),
    ("post", "/api/ops/centers/{c}/activities", {"name": "x", "std_sec": 10}),
    ("get", "/api/ops/centers/{c}/cost-pools", None),
    ("post", "/api/ops/centers/{c}/cost-pools", {"kind": "labor", "name": "x", "amount_jpy": 1}),
    ("get", "/api/ops/centers/{c}/charge-rate", None),
    ("post", "/api/ops/centers/{c}/quotes", {"pack_mix": {"case": 1.0}, "monthly_qty": 10}),
    ("get", "/api/ops/centers/{c}/quotes", None),
    ("post", "/api/ops/centers/{c}/wms-imports", "FILE"),
    ("get", "/api/ops/centers/{c}/wms-imports", None),
    ("get", "/api/ops/centers/{c}/locations", None),
    ("post", "/api/ops/centers/{c}/locations", {"code": "A-1", "io_distance": 1}),
    ("post", "/api/ops/centers/{c}/slotting", {}),
    ("get", "/api/ops/centers/{c}/floor", None),
    ("put", "/api/ops/centers/{c}/floor", {"io": {"x": 0, "y": 0}, "locations": []}),
    ("get", "/api/ops/centers/{c}/heatmap", None),
    ("get", "/api/ops/centers/{c}/dashboard", None),
    ("get", "/api/ops/centers/{c}/revenue", None),
    ("put", "/api/ops/centers/{c}/revenue", {"rows": [{"date": "2026-07-16", "amount_jpy": 1}]}),
    ("post", "/api/ops/centers/{c}/revenue/upload", "FILE"),
    ("get", "/api/ops/centers/{c}/readiness", None),
    ("get", "/api/ops/centers/{c}/abc", None),
    ("get", "/api/ops/centers/{c}/items", None),
    ("put", "/api/ops/centers/{c}/items", {"rows": [{"item_code": "J1", "unit_volume": 1}]}),
    ("post", "/api/ops/centers/{c}/items/upload", "FILE"),
    ("get", "/api/forecast/centers/{c}/items", None),
    ("put", "/api/forecast/centers/{c}/items/J1", {}),
    ("post", "/api/forecast/centers/{c}/inventory", "FILE"),
    ("get", "/api/forecast/centers/{c}/inventory", None),
    ("get", "/api/forecast/centers/{c}/promos", None),
    ("post", "/api/forecast/centers/{c}/promos", {"week_start": "2026-07-13"}),
    ("post", "/api/forecast/centers/{c}/run", {}),
    ("get", "/api/forecast/centers/{c}/items/J1/detail", None),
    ("get", "/api/forecast/centers/{c}/report", None),
]

CHILD_SCOPED = [
    ("patch", "/api/ops/activities/{x}", {"std_sec": 5}),
    ("post", "/api/ops/activities/{x}/observations", {"samples_sec": [10]}),
    ("patch", "/api/ops/cost-pools/{x}", {"amount_jpy": 1}),
    ("get", "/api/ops/quotes/{x}", None),
    ("get", "/api/ops/quotes/{x}/document", None),
    ("get", "/api/ops/wms-imports/{x}", None),
    ("patch", "/api/ops/locations/{x}", {"capacity": 2}),
    ("patch", "/api/learning/learners/{x}", {"name": "x"}),
    ("get", "/api/learning/assignments/{x}", None),
    ("get", "/api/learning/assignments/{x}/quiz", None),
    ("post", "/api/learning/assignments/{x}/view", None),
    ("post", "/api/learning/assignments/{x}/quiz", {"answers": [0]}),
    ("get", "/api/learning/assignments/{x}/certificate", None),
    ("post", "/api/learning/assignments", {"manual_id": NC, "all_active": True}),
    ("get", f"/api/learning/progress?manual_id={NC}", None),
]

DELETES = [
    "/api/ops/centers/{x}",
    "/api/ops/activities/{x}",
    "/api/ops/cost-pools/{x}",
    "/api/ops/locations/{x}",
    "/api/ops/quotes/{x}",
    "/api/ops/wms-imports/{x}",
    "/api/forecast/promos/{x}",
    "/api/learning/learners/{x}",
    "/api/learning/assignments/{x}",
]


def _call(client, method, path, body):
    if body == "FILE":
        return client.post(path, files={"file": ("x.csv", CSV, "text/csv")})
    if body is None:
        return getattr(client, method)(path)
    return getattr(client, method)(path, json=body)


@pytest.mark.parametrize("method, path, body", CENTER_SCOPED,
                         ids=[f"{m.upper()} {p}" for m, p, _ in CENTER_SCOPED])
def test_tp_ep_01_unknown_center_is_404_japanese(client, method, path, body):
    r = _call(client, method, path.format(c=NC), body)
    assert r.status_code == 404, r.text
    assert _has_japanese(r.json()["detail"]), r.json()


@pytest.mark.parametrize("method, path, body", CHILD_SCOPED,
                         ids=[f"{m.upper()} {p}" for m, p, _ in CHILD_SCOPED])
def test_tp_ep_02_unknown_child_id_is_404_japanese(client, method, path, body):
    r = _call(client, method, path.format(x=uuid.uuid4()), body)
    assert r.status_code == 404, r.text
    assert _has_japanese(r.json()["detail"]), r.json()


@pytest.mark.parametrize("path", DELETES)
def test_tp_ep_03_delete_unknown_is_204_idempotent(client, path):
    p = path.format(x=uuid.uuid4())
    assert client.delete(p).status_code == 204
    assert client.delete(p).status_code == 204


@pytest.mark.parametrize("path", [
    "/api/ops/centers/not-a-uuid",
    "/api/ops/quotes/123/document",
    "/api/forecast/centers/xyz/items",
    "/api/learning/assignments/abc",
])
def test_tp_ep_04_malformed_uuid_is_422(client, path):
    assert client.get(path).status_code == 422


def test_tp_ep_05_center_scoped_deletes_idempotent_with_existing_center(client):
    cid = _make_center(client)
    for p in (f"/api/forecast/centers/{cid}/items/NOPE", f"/api/ops/centers/{cid}/items/NOPE",
              f"/api/ops/centers/{cid}/revenue/2026-07-16"):
        assert client.delete(p).status_code == 204, p
        assert client.delete(p).status_code == 204, p
    assert client.delete(f"/api/ops/centers/{cid}/revenue?date_from=2026-01-01").status_code == 204
    assert client.delete(f"/api/ops/centers/{cid}/revenue").status_code == 400
    assert client.delete(f"/api/ops/centers/{cid}/revenue/2026-13-01").status_code == 400


def test_tp_ep_06_center_scoped_deletes_unknown_center(client):
    """センターが無いときの DELETE（品目マスタは 404・設計書 §11 実装メモ）。"""
    assert client.delete(f"/api/ops/centers/{NC}/items/J1").status_code == 404


# --------------------------------------------------------------------------
# TP-EP-07: 子リソースの削除とカスケード（API 経由）
# --------------------------------------------------------------------------
def _count(client, sql):
    with client.engine.connect() as conn:
        return conn.execute(text(sql)).scalar_one()


def test_tp_ep_07_child_deletes_remove_rows(client):
    cid = _make_center(client)
    aid = client.post(f"/api/ops/centers/{cid}/activities",
                      json={"name": "梱包", "code": "PACK", "std_sec": 30}).json()["id"]
    pid = client.post(f"/api/ops/centers/{cid}/cost-pools",
                      json={"kind": "labor", "name": "人件費", "amount_jpy": 100000}).json()["id"]
    lid = client.post(f"/api/ops/centers/{cid}/locations",
                      json={"code": "A-01", "io_distance": 3}).json()["id"]
    assert client.delete(f"/api/ops/activities/{aid}").status_code == 204
    assert client.delete(f"/api/ops/cost-pools/{pid}").status_code == 204
    assert client.delete(f"/api/ops/locations/{lid}").status_code == 204
    assert client.get(f"/api/ops/centers/{cid}/activities").json() == []
    assert client.get(f"/api/ops/centers/{cid}/cost-pools").json() == []
    assert client.get(f"/api/ops/centers/{cid}/locations").json() == []
    # センター自体は残る
    assert client.get(f"/api/ops/centers/{cid}").status_code == 200


def test_tp_ep_08_assignment_delete_cascades_attempts_and_reminders(client):
    mid, _ = _make_manual_with_video(client)
    lid = client.post("/api/learning/learners", json={"name": "受講者（架空）"}).json()["id"]
    aid = client.post("/api/learning/assignments",
                      json={"manual_id": str(mid), "learner_ids": [lid]}).json()["assignment_ids"][0]
    client.post(f"/api/learning/assignments/{aid}/view")
    client.post("/api/learning/reminders/draft", json={"style": "line"})
    assert client.delete(f"/api/learning/assignments/{aid}").status_code == 204
    assert _count(client, "SELECT COUNT(*) FROM learning_attempts") == 0
    assert _count(client, "SELECT COUNT(*) FROM learning_reminders") == 0
    # 受講者は残る
    assert len(client.get("/api/learning/learners").json()) == 1


# --------------------------------------------------------------------------
# TP-EP-09: サンプル投入後、全 GET が 200（E2E の網羅）
# --------------------------------------------------------------------------
def test_tp_ep_09_all_get_endpoints_200_after_demo_seed(client):
    r = client.post("/api/ops/demo-seed", json={})
    assert r.status_code == 201, r.text
    cid = r.json()["center"]["id"]
    q = client.post(f"/api/ops/centers/{cid}/quotes",
                    json={"pack_mix": {"case": 1.0}, "monthly_qty": 1000}).json()
    imp = client.get(f"/api/ops/centers/{cid}/wms-imports").json()[0]
    gets = [
        "/api/ops/centers", f"/api/ops/centers/{cid}", f"/api/ops/centers/{cid}/activities",
        f"/api/ops/centers/{cid}/cost-pools", f"/api/ops/centers/{cid}/charge-rate",
        f"/api/ops/centers/{cid}/quotes", f"/api/ops/quotes/{q['id']}",
        f"/api/ops/quotes/{q['id']}/document", f"/api/ops/centers/{cid}/wms-imports",
        f"/api/ops/wms-imports/{imp['id']}", f"/api/ops/centers/{cid}/locations",
        f"/api/ops/centers/{cid}/floor", f"/api/ops/centers/{cid}/heatmap",
        f"/api/ops/centers/{cid}/heatmap?mode=current", f"/api/ops/centers/{cid}/dashboard",
        f"/api/ops/centers/{cid}/revenue", f"/api/ops/centers/{cid}/readiness",
        f"/api/ops/centers/{cid}/abc", f"/api/ops/centers/{cid}/abc?basis=lines",
        f"/api/ops/centers/{cid}/items", f"/api/forecast/centers/{cid}/items",
        f"/api/forecast/centers/{cid}/inventory", f"/api/forecast/centers/{cid}/promos",
        f"/api/forecast/centers/{cid}/items/A-101/detail", f"/api/forecast/centers/{cid}/report",
        "/api/learning/manual-options", "/api/learning/learners", "/api/learning/teams",
        "/api/learning/assignments", "/api/learning/summary", "/api/learning/pending",
        "/api/learning/reminders",
    ]
    for p in gets:
        r = client.get(p)
        assert r.status_code == 200, (p, r.status_code, r.text[:200])
    posts = [
        (f"/api/ops/centers/{cid}/slotting", {}),
        (f"/api/forecast/centers/{cid}/run", {}),
        ("/api/ops/route-optimize", {"stops": [{"name": "デポ", "lat": 35.0, "lng": 139.0},
                                               {"name": "店A", "lat": 35.01, "lng": 139.01}]}),
    ]
    for p, body in posts:
        r = client.post(p, json=body)
        assert r.status_code == 200, (p, r.status_code, r.text[:200])
