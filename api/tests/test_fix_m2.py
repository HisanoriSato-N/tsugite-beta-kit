"""M2: 画面の日付・時刻が日本時間と1日ずれる不具合の再現テスト。

docs/TEST_PLAN.md §23。直す前は失敗し、直した後に通る形で書く。外部 API は呼ばない。

原因: API の日時がタイムゾーンなし（"2026-10-25T21:02:00"）で返り、画面がそれをブラウザの
ローカル時刻として読んでいた。UTC 21:02 は日本時間の翌日 6:02 なので、見積もり履歴は 10/25、
内訳書（サーバーが日本時間で決める）は 10/26 と食い違っていた。
直した後: API の日時はすべて UTC の "Z" 付き。日付の境界（日本時間 0〜9時）を確かめる。
"""
from __future__ import annotations

import inspect
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import BaseModel

from app import schemas, schemas_forecast, schemas_learning
from tests.helpers import _make_manual_with_video
from tests.test_quotes_w4 import _BODY, _setup_center

UTC = timezone.utc
JST = timezone(timedelta(hours=9))

# (UTC の日時, 日本時間の日付 YYYYMMDD)。日本時間 0:00〜8:59 は UTC では前日。
BOUNDARY = [
    (datetime(2026, 10, 25, 14, 59, 59), "20261025"),   # JST 10/25 23:59:59
    (datetime(2026, 10, 25, 15, 0, 0), "20261026"),     # JST 10/26 0:00
    (datetime(2026, 10, 25, 21, 2, 0), "20261026"),     # JST 10/26 6:02（報告の例）
    (datetime(2026, 10, 25, 23, 59, 59), "20261026"),   # JST 10/26 8:59:59
    (datetime(2026, 10, 26, 0, 0, 0), "20261026"),      # JST 10/26 9:00
]


# --------------------------------------------------------------------------
# 共通の書き出し
# --------------------------------------------------------------------------
def test_m2_utc_z_serializer_naive_aware_and_none():
    m = schemas.ProjectOut(id=uuid.uuid4(), name="x", created_at=datetime(2026, 10, 25, 21, 2))
    assert m.model_dump(mode="json")["created_at"] == "2026-10-25T21:02:00Z"   # タイムゾーンなしは UTC とみなす
    m = schemas.ProjectOut(id=uuid.uuid4(), name="x",
                           created_at=datetime(2026, 10, 26, 6, 2, tzinfo=JST))
    assert m.model_dump(mode="json")["created_at"] == "2026-10-25T21:02:00Z"   # JST も UTC に直す
    m = schemas.ProjectOut(id=uuid.uuid4(), name="x",
                           created_at=datetime(2026, 10, 25, 21, 2, 3, 456000, tzinfo=UTC))
    assert m.model_dump(mode="json")["created_at"] == "2026-10-25T21:02:03.456000Z"
    a = schemas_learning.LearnerViewOut.model_fields["viewed_at"]
    assert a.default is None   # 未記録は null のまま


def _models():
    for mod in (schemas, schemas_forecast, schemas_learning):
        for name, obj in inspect.getmembers(mod, inspect.isclass):
            if issubclass(obj, BaseModel) and obj is not BaseModel and obj.__module__ == mod.__name__:
                yield f"{mod.__name__}.{name}", obj


def _has_datetime_format(node) -> bool:
    if isinstance(node, dict):
        if node.get("format") == "date-time":
            return True
        return any(_has_datetime_format(v) for v in node.values())
    if isinstance(node, list):
        return any(_has_datetime_format(v) for v in node)
    return False


def test_m2_every_response_datetime_is_utc_z():
    """schemas の日時の項目は、すべて UTC "Z" 付きの文字列で返す（書き漏れを防ぐ）。"""
    bad = [name for name, model in _models()
           if _has_datetime_format(model.model_json_schema(mode="serialization"))]
    assert bad == []


# --------------------------------------------------------------------------
# 見積もり（履歴の日付 = 内訳書の作成日）
# --------------------------------------------------------------------------
def _set_quote_created(client, qid: str, when: datetime) -> None:
    from app.db import Quote

    with client.SessionLocal() as db:
        q = db.get(Quote, uuid.UUID(qid))
        q.created_at = when
        db.commit()


@pytest.mark.parametrize("utc_naive,jst_day", BOUNDARY)
def test_m2_quote_created_at_is_utc_z_and_matches_document_date(client, utc_naive, jst_day):
    cid = _setup_center(client)
    qid = client.post(f"/api/ops/centers/{cid}/quotes", json=_BODY).json()["id"]
    _set_quote_created(client, qid, utc_naive)   # SQLite はタイムゾーンなしで返す（UTC）

    want = utc_naive.strftime("%Y-%m-%dT%H:%M:%SZ")
    got = client.get(f"/api/ops/quotes/{qid}").json()
    assert got["created_at"] == want
    listed = client.get(f"/api/ops/centers/{cid}/quotes").json()
    assert [q["created_at"] for q in listed] == [want]

    # 画面と同じ読み方（Z 付き → 日本時間）で、内訳書の作成日と一致する
    shown = datetime.fromisoformat(got["created_at"].replace("Z", "+00:00")).astimezone(JST)
    doc = client.get(f"/api/ops/quotes/{qid}/document").json()
    assert shown.strftime("%Y/%m/%d") == doc["quote_date"]
    assert doc["quote_date"] == f"{jst_day[:4]}/{jst_day[4:6]}/{jst_day[6:]}"
    assert doc["quote_no"].startswith(f"Q-{jst_day}-")


# --------------------------------------------------------------------------
# 受講管理（進み具合の「読み終えた日時」= 修了証の修了日）
# --------------------------------------------------------------------------
@pytest.mark.parametrize("utc_naive,jst_day", BOUNDARY)
def test_m2_learning_viewed_at_is_utc_z_and_matches_certificate(client, monkeypatch, utc_naive, jst_day):
    import app.routers.learning as learning_router

    now = utc_naive.replace(tzinfo=UTC)
    monkeypatch.setattr(learning_router, "_now", lambda: now)   # _today も日本時間でここから決まる

    mid, _ = _make_manual_with_video(client)
    lid = client.post("/api/learning/learners", json={"name": "山田（架空）"}).json()["id"]
    aid = client.post("/api/learning/assignments",
                      json={"manual_id": str(mid), "learner_ids": [lid]}).json()["assignment_ids"][0]

    want = utc_naive.strftime("%Y-%m-%dT%H:%M:%SZ")
    v = client.post(f"/api/learning/assignments/{aid}/view").json()
    assert v["viewed_at"] == want and v["completed_at"] == want
    assert v["certificate_no"].startswith(f"LM-{jst_day}-")

    again = client.get(f"/api/learning/assignments/{aid}").json()   # DB から読み直した値も Z 付き
    assert again["viewed_at"] == want and again["completed_at"] == want
    rows = client.get(f"/api/learning/assignments?manual_id={mid}").json()
    row = rows[0] if isinstance(rows, list) else rows["items"][0]
    assert row["viewed_at"] == want and row["assigned_at"].endswith("Z")

    cert = client.get(f"/api/learning/assignments/{aid}/certificate").json()
    shown = datetime.fromisoformat(row["viewed_at"].replace("Z", "+00:00")).astimezone(JST)
    assert cert["completed_on"] == shown.date().isoformat()
    assert cert["completed_on"] == f"{jst_day[:4]}-{jst_day[4:6]}-{jst_day[6:]}"
