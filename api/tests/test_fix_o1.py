"""修正 O1: 数値の入力に Infinity・NaN が入らないようにする（TEST_PLAN §26）。

Python の json は ``Infinity``・``-Infinity``・``NaN`` を読み、クエリの ``inf`` も float になる。
``Field(ge=0)`` や ``gt=0`` だけでは +inf を通すので、保存・計算の途中で 500 になる。
O1-01〜03 は作業の作成・更新（TP-BH7-11 の取りこぼしがないか）、O1-04〜05 は配送ルート、
O1-06 は QR の時刻、O1-07・08 はすべての入力スキーマ・クエリを機械的に点検する。
"""
from __future__ import annotations

import math
import typing
import uuid
from typing import Annotated

import pytest
from fastapi.routing import APIRoute
from pydantic import BaseModel, TypeAdapter, ValidationError

from tests.helpers import _make_center

_BAD_JSON = ["Infinity", "-Infinity", "NaN", "1e309", "-1e309"]
_ACTIVITY_FIELDS = ["net_sec", "std_sec", "material_cost_jpy", "allowance_pct"]


def _post_raw(client, url, raw):
    return client.post(url, content=raw, headers={"content-type": "application/json"})


# O1-01: 作業の作成。4項目 × 5通りすべて 422、一覧と時間単価は 200 のまま
@pytest.mark.parametrize("field", _ACTIVITY_FIELDS)
@pytest.mark.parametrize("bad", _BAD_JSON)
def test_o1_01_activity_create_rejects_non_finite(client, field, bad):
    cid = _make_center(client)
    raw = '{"name":"x","code":"PICK-CASE","%s":%s}' % (field, bad)
    r = _post_raw(client, f"/api/ops/centers/{cid}/activities", raw)
    assert r.status_code == 422, r.text
    assert client.get(f"/api/ops/centers/{cid}/activities").json() == []
    assert client.get(f"/api/ops/centers/{cid}/charge-rate").status_code == 200


# O1-02: 作業の更新。4項目 × 5通りすべて 422、元の値のまま
@pytest.mark.parametrize("field", _ACTIVITY_FIELDS)
@pytest.mark.parametrize("bad", _BAD_JSON)
def test_o1_02_activity_patch_rejects_non_finite(client, field, bad):
    cid = _make_center(client)
    a = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "x", "code": "PICK-CASE", "net_sec": 10,
                          "material_cost_jpy": 5}).json()
    r = client.patch(f"/api/ops/activities/{a['id']}", content='{"%s":%s}' % (field, bad),
                     headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    g = client.get(f"/api/ops/centers/{cid}/activities")
    assert g.status_code == 200
    row = g.json()[0]
    assert row["net_sec"] == 10 and row["material_cost_jpy"] == 5
    assert all(math.isfinite(row[k]) for k in ("net_sec", "std_sec", "allowance_pct"))
    assert client.get(f"/api/ops/centers/{cid}/charge-rate").status_code == 200


# O1-03: 作業の作成で、ふつうの値は今までどおり保存できる
def test_o1_03_activity_finite_values_still_saved(client):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "x", "code": "PICK-CASE", "net_sec": 12.5,
                          "material_cost_jpy": 3.2})
    assert r.status_code == 201, r.text
    assert r.json()["net_sec"] == 12.5


_STOPS = [{"name": "D", "lat": 35.0, "lng": 139.0}, {"name": "A", "lat": 35.1, "lng": 139.1}]


# O1-04: 配送ルートの速さ・1か所の作業時間に Infinity・NaN・大きすぎる値は 422
@pytest.mark.parametrize("field,bad", [
    ("speed_kmph", "Infinity"), ("speed_kmph", "NaN"), ("speed_kmph", "1e309"),
    ("speed_kmph", "1e300"),
    ("service_min_per_stop", "Infinity"), ("service_min_per_stop", "NaN"),
    ("service_min_per_stop", "1e309"), ("service_min_per_stop", "1e308"),
])
def test_o1_04_route_rejects_non_finite_and_huge(client, field, bad):
    import json
    raw = '{"stops":%s,"%s":%s}' % (json.dumps(_STOPS), field, bad)
    r = _post_raw(client, "/api/ops/route-optimize", raw)
    assert r.status_code == 422, r.text


# O1-05: 上限ちょうどは計算でき、結果はすべて有限
def test_o1_05_route_upper_limits_ok(client):
    from app.schemas import ROUTE_SERVICE_MIN_MAX, ROUTE_SPEED_KMPH_MAX
    r = client.post("/api/ops/route-optimize", json={
        "stops": _STOPS, "speed_kmph": ROUTE_SPEED_KMPH_MAX,
        "service_min_per_stop": ROUTE_SERVICE_MIN_MAX,
    })
    assert r.status_code == 200, r.text
    for v in r.json()["routes"]:
        assert all(math.isfinite(v[k]) for k in ("distance_km", "drive_min", "service_min", "time_min"))


# O1-06: QR の時刻 t に inf・nan・大きすぎる値は 422（int(inf) で 500 にしない）
@pytest.mark.parametrize("t", ["inf", "Infinity", "nan", "1e309", "1e300"])
def test_o1_06_qr_time_rejects_non_finite(client, t):
    r = client.get(f"/api/manuals/{uuid.uuid4()}/qr.png",
                   params={"t": t, "origin": "http://localhost:3000"})
    assert r.status_code == 422, r.text


# --------------------------------------------------------------------------
# O1-07・08: すべての入力を機械的に点検（新しいスキーマで同じ漏れを作らない）
# --------------------------------------------------------------------------
def _app():
    from app.main import app
    return app


def _api_routes() -> list:
    """アプリの APIRoute をすべて返す。FastAPI 0.16x は include_router した分を _IncludedRouter に
    包んで app.routes に置くため、original_router の中までたどる（0.115 ではそのまま並ぶ）。"""
    out: list = []

    def walk(routes):
        for r in routes:
            if isinstance(r, APIRoute):
                out.append(r)
            elif getattr(r, "original_router", None) is not None:
                walk(r.original_router.routes)

    walk(_app().routes)
    return out


def _body_models() -> set:
    acc: set = set()

    def walk(ann):
        if isinstance(ann, type) and issubclass(ann, BaseModel):
            if ann in acc:
                return
            acc.add(ann)
            for f in ann.model_fields.values():
                walk(f.annotation)
        for a in typing.get_args(ann):
            walk(a)

    for r in _api_routes():
        if isinstance(r, APIRoute):
            for p in r.dependant.body_params:
                walk(p.field_info.annotation)
    return acc


def _sample(ann, v):
    """ann の型に合わせて、float の位置に v を入れた値を作る（float を含まなければ None）。"""
    if ann is float:
        return v
    origin, args = typing.get_origin(ann), typing.get_args(ann)
    if origin in (list, typing.List, set, frozenset, tuple):
        inner = _sample(args[0], v) if args else None
        return None if inner is None else [inner]
    if origin in (dict, typing.Dict):
        inner = _sample(args[1], v) if len(args) == 2 else None
        return None if inner is None else {"k": inner}
    if origin is Annotated:
        return _sample(args[0], v)
    for a in args:  # Optional / Union
        s = _sample(a, v)
        if s is not None:
            return s
    return None


def _leaks(annotation, field_info) -> list:
    ta = TypeAdapter(Annotated[annotation, field_info])
    out = []
    for v in (math.inf, -math.inf, math.nan):
        sample = _sample(annotation, v)
        if sample is None:
            continue
        try:
            ta.validate_python(sample)
            out.append(v)
        except ValidationError:
            pass
    return out


def test_o1_07_every_body_float_field_rejects_inf_nan():
    checked, bad = 0, []
    for m in _body_models():
        for name, f in m.model_fields.items():
            if _sample(f.annotation, 1.0) is None:
                continue
            checked += 1
            leaked = _leaks(f.annotation, f)
            if leaked:
                bad.append(f"{m.__module__}.{m.__name__}.{name} {leaked}")
    assert checked > 20  # 点検が空振りしていない
    assert bad == [], "\n".join(sorted(bad))


def test_o1_08_every_float_query_param_rejects_inf_nan():
    checked, bad = 0, []
    for r in _api_routes():
        if not isinstance(r, APIRoute):
            continue
        for p in r.dependant.query_params:
            ann = p.field_info.annotation
            if _sample(ann, 1.0) is None:
                continue
            checked += 1
            leaked = _leaks(ann, p.field_info)
            if leaked:
                bad.append(f"{r.path} ?{p.name} {leaked}")
    assert checked >= 3
    assert bad == [], "\n".join(sorted(bad))
