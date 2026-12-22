"""W6: 段2 標準時間マスタの完成（実測→標準時間・余裕率の注意・センター PATCH）のテスト。設計書 §8。"""
from __future__ import annotations

import uuid

import pytest

from app.engines import standard_time as st


# --------------------------------------------------------------------------
# engine
# --------------------------------------------------------------------------
@pytest.mark.parametrize("pct,warn", [
    (0.1599, True), (0.16, False), (0.20, False), (0.30, False), (0.3001, True),
    (0.0, True), (1.0, True),
])
def test_allowance_warning_boundaries(pct, warn):
    msg = st.allowance_warning(pct)
    assert (msg is not None) is warn
    if msg:
        assert "16〜30%" in msg


def test_allowance_warning_wording():
    assert "低め" in st.allowance_warning(0.12)
    assert "12%" in st.allowance_warning(0.12)
    assert "高め" in st.allowance_warning(0.35)


def test_observation_warnings_include_shortfall():
    obs = st.observe([10, 20])
    assert obs is not None and not obs.sufficient
    ws = st.observation_warnings(obs, 0.20)
    assert len(ws) == 1 and f"あと {obs.required_n - obs.sample_n} 回" in ws[0]
    assert st.observation_warnings(st.observe([20, 20, 20]), 0.20) == []


# --------------------------------------------------------------------------
# API helpers
# --------------------------------------------------------------------------
def _center(client, rate=1200):
    r = client.post("/api/ops/centers", json={"name": "W6 センター", "hourly_rate_jpy": rate})
    assert r.status_code == 201
    return r.json()["id"]


def _activity(client, cid, **kw):
    body = {"name": "検品", "code": "INSPECT", "net_sec": 10, "strain": "normal", **kw}
    r = client.post(f"/api/ops/centers/{cid}/activities", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _observe(client, aid, **body):
    return client.post(f"/api/ops/activities/{aid}/observations", json=body)


# --------------------------------------------------------------------------
# POST /activities/{aid}/observations
# --------------------------------------------------------------------------
def test_single_observation_cv_zero_required_one(client):
    # TP-BH7-07・13 で仕様を変えた: 1回だけではばらつきが分からないので「十分」にしない（必要数は2回）
    a = _activity(client, _center(client))
    r = _observe(client, a["id"], samples_sec=[20])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["sample_n"] == 1 and d["required_n"] == 2 and d["cv"] == 0
    assert d["sufficient"] is False
    assert d["net_sec"] == 20 and d["allowance_pct"] == 0.2 and d["std_sec"] == 24
    assert len(d["warnings"]) == 1 and "あと 1 回以上" in d["warnings"][0]


def test_two_observations_and_shortfall_warning(client):
    a = _activity(client, _center(client))
    d = _observe(client, a["id"], samples_sec=[18, 22], apply=False).json()
    assert d["sample_n"] == 2 and d["mean_sec"] == 20
    assert d["cv"] > 0 and d["required_n"] > 2 and d["sufficient"] is False
    assert any("あと" in w for w in d["warnings"])


def test_same_values_cv_zero(client):
    a = _activity(client, _center(client))
    d = _observe(client, a["id"], samples_sec=[15, 15, 15, 15]).json()
    assert d["cv"] == 0 and d["required_n"] == 2 and d["sufficient"] is True  # 下限2回（TP-BH7-07）


def test_rating_scales_net(client):
    a = _activity(client, _center(client))
    d = _observe(client, a["id"], samples_sec=[20, 20], rating=1.1, apply=False).json()
    assert d["net_sec"] == 22 and d["mean_sec"] == 20


@pytest.mark.parametrize("samples", [[], [0], [-1, 10], [10, 0]])
def test_invalid_samples_422(client, samples):
    a = _activity(client, _center(client))
    assert _observe(client, a["id"], samples_sec=samples).status_code == 422


@pytest.mark.parametrize("extra", [{"allowance_pct": 1.2}, {"rating": 2.0}, {"rel_precision": 0}])
def test_out_of_range_params_422(client, extra):
    a = _activity(client, _center(client))
    assert _observe(client, a["id"], samples_sec=[10], **extra).status_code == 422


def test_apply_false_does_not_change_db(client):
    cid = _center(client)
    a = _activity(client, cid)
    d = _observe(client, a["id"], samples_sec=[30, 31, 29], apply=False).json()
    assert d["activity"] is None and d["net_sec"] == 30
    rows = client.get(f"/api/ops/centers/{cid}/activities").json()
    assert rows[0]["net_sec"] == 10 and rows[0]["sample_n"] is None
    assert rows[0]["observations"] is None and rows[0]["observed_at"] is None


def test_apply_true_saves_values(client):
    cid = _center(client)
    a = _activity(client, cid)
    d = _observe(client, a["id"], samples_sec=[21, 19.5, 22, 20], rating=1.0).json()
    act = d["activity"]
    assert act is not None
    assert act["net_sec"] == d["net_sec"] and act["std_sec"] == d["std_sec"]
    assert act["sample_n"] == 4 and act["cv"] == d["cv"] and act["required_n"] == d["required_n"]
    assert act["rating"] == 1.0 and act["observations"] == [21, 19.5, 22, 20]
    assert act["observed_at"] is not None
    rows = client.get(f"/api/ops/centers/{cid}/activities").json()
    assert rows[0]["sample_n"] == 4 and rows[0]["std_sec"] == d["std_sec"]


def test_allowance_from_strain_when_omitted(client):
    a = _activity(client, _center(client), strain="cold")
    d = _observe(client, a["id"], samples_sec=[10]).json()
    assert d["allowance_pct"] == 0.3 and d["std_sec"] == 13


@pytest.mark.parametrize("pct,word", [(0.12, "低め"), (0.35, "高め")])
def test_allowance_out_of_range_warns_but_saves(client, pct, word):
    a = _activity(client, _center(client))
    d = _observe(client, a["id"], samples_sec=[10], allowance_pct=pct).json()
    assert any(word in w for w in d["warnings"])
    assert d["activity"]["allowance_pct"] == pct
    assert d["activity"]["allowance_warning"] is not None


def test_observation_404(client):
    r = _observe(client, str(uuid.uuid4()), samples_sec=[10])
    assert r.status_code == 404 and "作業が見つかりません" in r.json()["detail"]


# --------------------------------------------------------------------------
# allowance_pct の検証（作成・PATCH）
# --------------------------------------------------------------------------
def test_activity_allowance_over_100_is_422(client):
    cid = _center(client)
    r = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "x", "net_sec": 10, "allowance_pct": 1.2})
    assert r.status_code == 422
    a = _activity(client, cid)
    assert client.patch(f"/api/ops/activities/{a['id']}",
                        json={"allowance_pct": 1.5}).status_code == 422


def test_activity_allowance_warning_field(client):
    cid = _center(client)
    assert _activity(client, cid)["allowance_warning"] is None
    low = _activity(client, cid, code="INSPECT-LOW", allowance_pct=0.10)  # O2: 同じコードは 409
    assert "低め" in low["allowance_warning"]
    r = client.patch(f"/api/ops/activities/{low['id']}", json={"allowance_pct": 0.25})
    assert r.status_code == 200 and r.json()["allowance_warning"] is None


def test_patch_activity_404_japanese(client):
    r = client.patch(f"/api/ops/activities/{uuid.uuid4()}", json={"name": "x"})
    assert r.status_code == 404 and "作業が見つかりません" in r.json()["detail"]


# --------------------------------------------------------------------------
# PATCH /centers/{cid}
# --------------------------------------------------------------------------
def test_patch_center_name_and_rate_reflects_charge_rate(client):
    cid = _center(client, rate=1000)
    before = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    r = client.patch(f"/api/ops/centers/{cid}", json={"name": "新しい名前", "hourly_rate_jpy": 1500})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "新しい名前" and r.json()["hourly_rate_jpy"] == 1500
    after = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    assert before["hourly_rate_jpy"] == 1000 and after["hourly_rate_jpy"] == 1500
    assert after["full_rate_jpy"] > before["full_rate_jpy"]
    assert client.get(f"/api/ops/centers/{cid}").json()["name"] == "新しい名前"


def test_patch_center_partial(client):
    cid = _center(client, rate=1100)
    r = client.patch(f"/api/ops/centers/{cid}", json={"hourly_rate_jpy": 1300})
    assert r.json()["name"] == "W6 センター" and r.json()["hourly_rate_jpy"] == 1300


@pytest.mark.parametrize("body", [{"name": ""}, {"hourly_rate_jpy": -1}])
def test_patch_center_invalid_422(client, body):
    cid = _center(client)
    assert client.patch(f"/api/ops/centers/{cid}", json=body).status_code == 422


def test_patch_center_blank_name_400(client):
    cid = _center(client)
    r = client.patch(f"/api/ops/centers/{cid}", json={"name": "   "})
    assert r.status_code == 400


def test_patch_center_404(client):
    r = client.patch(f"/api/ops/centers/{uuid.uuid4()}", json={"name": "x"})
    assert r.status_code == 404 and "センターが見つかりません" in r.json()["detail"]


def test_get_and_delete_center_still_work(client):
    """同じパスの GET / DELETE（ops.py）と PATCH（ops_costing.py）が共存する。"""
    cid = _center(client)
    assert client.get(f"/api/ops/centers/{cid}").status_code == 200
    assert client.delete(f"/api/ops/centers/{cid}").status_code == 204
    assert client.delete(f"/api/ops/centers/{cid}").status_code == 204
