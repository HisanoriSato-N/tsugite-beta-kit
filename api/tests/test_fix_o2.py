"""修正 O2: 同じセンター内で同じ作業コードの作業を作れてしまう（TEST_PLAN §27）。

見積（ops_shared.cost_context の by_code）と需要予測の作業秒は、同じコードが複数あると
先に作った作業だけを使う。作成（POST）は重複を確かめずに保存していたため、あとから足した
作業は一度も使われなかった（更新 PATCH は TP-BH8-01 で 409 済み）。
O2-01〜04 は作成、O2-05 は更新、O2-06〜07 は既存 DB の重複（自動では直さず一覧で知らせる）。
"""
from __future__ import annotations

import uuid

from tests.helpers import _make_center


def _acts(client, cid):
    r = client.get(f"/api/ops/centers/{cid}/activities")
    assert r.status_code == 200, r.text
    return r.json()


def _post(client, cid, **body):
    return client.post(f"/api/ops/centers/{cid}/activities", json={"name": "x", **body})


def _insert_raw(client, cid, code, name):
    """API を通さず直接入れる（O2 より前に作られた重複の再現）。

    作成日時は 1 分あとにする。SQLite の既定の作成日時は秒までなので、同じ秒に作ると
    「先に作った作業」が ID の並びで決まり、テストがときどき落ちていた（O3 で見つけた）。
    """
    from datetime import datetime, timedelta, timezone

    from app.db import Activity

    with client.SessionLocal() as db:
        a = Activity(center_id=uuid.UUID(cid), code=code, name=name, net_sec=10.0, std_sec=12.0,
                     created_at=datetime.now(timezone.utc) + timedelta(minutes=1))
        db.add(a)
        db.commit()
        return str(a.id)


# O2-01: 同じコードの作成は 409（日本語）。先の作業の名前を返し、増えない
def test_o2_01_create_duplicate_code_is_409(client):
    cid = _make_center(client)
    r1 = _post(client, cid, code="PICK-CASE", name="ケースピッキング", net_sec=10)
    assert r1.status_code == 201, r1.text
    r2 = _post(client, cid, code="PICK-CASE", name="包装作業", net_sec=20)
    assert r2.status_code == 409, r2.text
    detail = r2.json()["detail"]
    assert "PICK-CASE" in detail and "『ケースピッキング』" in detail
    assert "別のコード" in detail
    acts = _acts(client, cid)
    assert [a["name"] for a in acts] == ["ケースピッキング"]


# O2-02: 前後の空白は取ってから比べる（" PICK-CASE " も重複）。空白だけはコードなし
def test_o2_02_create_trims_code(client):
    cid = _make_center(client)
    assert _post(client, cid, code="PICK-CASE").status_code == 201
    assert _post(client, cid, code="  PICK-CASE ").status_code == 409
    r = _post(client, cid, code="  PACK ")
    assert r.status_code == 201 and r.json()["code"] == "PACK"
    r = _post(client, cid, code="   ")
    assert r.status_code == 201 and r.json()["code"] is None


# O2-03: コードなしは何件でも作れる。別のセンターなら同じコードでよい
def test_o2_03_no_code_and_other_center_are_allowed(client):
    cid = _make_center(client)
    other = _make_center(client)
    assert _post(client, cid, name="a").status_code == 201
    assert _post(client, cid, name="b").status_code == 201
    assert _post(client, cid, code=None, name="c").status_code == 201
    assert _post(client, cid, code="PICK-CASE").status_code == 201
    assert _post(client, other, code="PICK-CASE").status_code == 201
    assert len(_acts(client, cid)) == 4 and len(_acts(client, other)) == 1


# O2-04: 消したコードはもう一度使える
def test_o2_04_code_reusable_after_delete(client):
    cid = _make_center(client)
    a = _post(client, cid, code="PICK-CASE").json()
    assert client.delete(f"/api/ops/activities/{a['id']}").status_code == 204
    assert _post(client, cid, code="PICK-CASE").status_code == 201


# O2-05: 更新でほかの作業のコードに変えるのは 409。自分のコードのままの更新は通る
def test_o2_05_patch_to_used_code_is_409(client):
    cid = _make_center(client)
    a = _post(client, cid, code="PICK-CASE", name="ケースピッキング").json()
    b = _post(client, cid, code="PACK", name="梱包").json()
    r = client.patch(f"/api/ops/activities/{b['id']}", json={"code": " PICK-CASE "})
    assert r.status_code == 409, r.text
    assert "PICK-CASE" in r.json()["detail"] and "『ケースピッキング』" in r.json()["detail"]
    assert {x["id"]: x["code"] for x in _acts(client, cid)} == {a["id"]: "PICK-CASE", b["id"]: "PACK"}
    r = client.patch(f"/api/ops/activities/{a['id']}", json={"code": "PICK-CASE", "net_sec": 30})
    assert r.status_code == 200 and r.json()["net_sec"] == 30


# O2-06: 既存 DB の重複は自動で直さず、一覧で「コード重複」を返す（両方の行に）
def test_o2_06_existing_duplicates_are_flagged_not_fixed(client):
    cid = _make_center(client)
    first = _post(client, cid, code="PICK-CASE", name="ケースピッキング").json()
    second = _insert_raw(client, cid, "PICK-CASE", "包装作業")
    solo = _post(client, cid, code="PACK", name="梱包").json()
    nocode = _post(client, cid, name="コードなし").json()
    acts = {a["id"]: a for a in _acts(client, cid)}
    # 自動修正しない: コードはどちらも残る
    assert acts[first["id"]]["code"] == "PICK-CASE" and acts[second]["code"] == "PICK-CASE"
    for i in (first["id"], second):
        assert acts[i]["code_duplicate"] is True
        w = acts[i]["code_warning"]
        assert w.startswith("コード重複")
        assert "『ケースピッキング』" in w and "『包装作業』" in w
        assert "見積に使うのは先に作った『ケースピッキング』だけ" in w
    for i in (solo["id"], nocode["id"]):
        assert acts[i]["code_duplicate"] is False and acts[i]["code_warning"] is None
    # 作成・更新の応答でも同じ警告を返す（コードを外すと消える）
    r = client.patch(f"/api/ops/activities/{second}", json={"name": "包装作業2"})
    assert r.status_code == 200 and r.json()["code_duplicate"] is True
    r = client.patch(f"/api/ops/activities/{second}", json={"code": None})
    assert r.status_code == 200 and r.json()["code_duplicate"] is False
    acts = {a["id"]: a for a in _acts(client, cid)}
    assert acts[first["id"]]["code_duplicate"] is False and acts[first["id"]]["code_warning"] is None


# O2-07: 重複が残っていても一覧・見積・時間単価は 200（自動修正しない・止めない）
def test_o2_07_existing_duplicates_do_not_break_other_endpoints(client):
    cid = _make_center(client)
    _post(client, cid, code="PICK-CASE", name="ケースピッキング", net_sec=10)
    _insert_raw(client, cid, "PICK-CASE", "包装作業")
    assert client.get(f"/api/ops/centers/{cid}/charge-rate").status_code == 200
    assert len(_acts(client, cid)) == 2
    # 重複の片方を別コードに直すのは通る
    second = next(a for a in _acts(client, cid) if a["name"] == "包装作業")
    r = client.patch(f"/api/ops/activities/{second['id']}", json={"code": "PACK"})
    assert r.status_code == 200 and r.json()["code_duplicate"] is False
