"""抜けていそうな工程の知らせ：読む・確認済みにする・権限。"""
import json

import pytest

from app import platform_core as pc
from app import storage as storage_mod
from tests.test_platform import _add_member, _make_manual, _org

ITEMS = [
    {"id": "1", "after_step_no": "2", "missing": "底を留める", "why": "場面が飛んでいる", "is_safety": True, "resolved": False},
    {"id": "2", "after_step_no": None, "missing": "中身を入れる", "resolved": False},
]


@pytest.fixture
def made(client, monkeypatch):
    calls = []
    monkeypatch.setattr(pc, "enqueue_rerender", lambda mid: calls.append(str(mid)))
    h, tid = _org(client)
    mid = _make_manual(client, tenant_id=tid, status="draft")
    storage_mod.get_storage().save_bytes(
        storage_mod.output_gaps_key(mid), json.dumps({"version": 1, "items": ITEMS}).encode()
    )
    return h, tid, mid, calls


def test_resolve_is_saved_and_exports_are_rebuilt_once(client, made):
    h, _tid, mid, calls = made
    url = f"/api/manuals/{mid}/gaps"
    assert [g["missing"] for g in client.get(url, headers=h).json()["items"]] == ["底を留める", "中身を入れる"]
    for _ in range(2):  # 2回押しても作り直しは1回
        r = client.patch(f"{url}/1", headers=h, json={"resolved": True})
        assert r.status_code == 200
    assert [g["resolved"] for g in client.get(url, headers=h).json()["items"]] == [True, False]
    assert calls == [mid]
    assert client.patch(f"{url}/1", headers=h, json={"resolved": False}).json()["items"][0]["resolved"] is False
    assert client.patch(f"{url}/9", headers=h, json={"resolved": True}).status_code == 404


def test_only_editors_of_the_company_can_resolve(client, made):
    h, tid, mid, calls = made
    url = f"/api/manuals/{mid}/gaps"
    published = _make_manual(client, tenant_id=tid, status="published")
    viewer = _add_member(client, h, "viewer")
    other, _ = _org(client, company="別の会社")
    # 見る人は、下書きは見えず、公開したものも直せない
    assert client.patch(f"{url}/1", headers=viewer, json={"resolved": True}).status_code == 404
    r = client.patch(f"/api/manuals/{published}/gaps/1", headers=viewer, json={"resolved": True})
    assert r.status_code == 403
    assert client.patch(f"{url}/1", headers=other, json={"resolved": True}).status_code == 404
    assert client.get(url, headers=other).status_code == 404
    assert calls == []


def test_older_manuals_have_no_notice(client):
    h, tid = _org(client)
    mid = _make_manual(client, tenant_id=tid, status="draft")
    assert client.get(f"/api/manuals/{mid}/gaps", headers=h).json() == {"items": []}
