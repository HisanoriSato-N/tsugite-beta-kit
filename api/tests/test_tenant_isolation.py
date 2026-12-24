"""会社の分離：B 社の人は A 社のものに何も触れない・何も見えない。

- app.routes を全部たどる。ログインなしの入口（PUBLIC_ROUTES）のほかは、全部 ROUTE_SPECS に
  「B 社の人が、A 社の ID でどう呼ぶか」と「何が返るべきか」を書く。入口を足して書き忘れると
  test_every_route_has_a_spec が落ちる（会社の判定を忘れた入口を見逃さないため）。
- 期待するもの
  - 404 … A 社の ID をパス・本文・絞り込みに入れたとき（センターの下の削除も、センターが無いので 404。前から同じ）。
  - 204 … ID で直接消す削除だけは冪等（無い ID でも 204）。他社の ID も「無いもの」と同じに扱い、中身は消さない
    （他社の ID だけ 404 にすると、ID が本当にあることが分かってしまうため）。
  - 一覧・集計・作成 … 2xx で、応答に A 社の ID・名前（「A秘密」）が1つも出ない。
- 最後に、A 社の人で読んだ中身が、B 社が呼ぶ前と1文字も変わっていないことを確かめる。
"""
from __future__ import annotations

import json
import uuid

from fastapi.routing import APIRoute
from sqlalchemy import func, select

from tests.helpers import _put_quiz
from tests.test_login_required import PUBLIC_ROUTES
from tests.test_qa_and_documents import _zip_bytes
from tests.test_platform import _add_member, _make_manual, _org, _org_video

ANON_CLIENT = True

MARK = "A秘密"

# 種類：404 / 204（消さない）/ list（2xx・A 社の値なし）
N, D, L = "404", "204", "list"


def _csv(text: str) -> dict:
    return {"files": {"file": ("a.csv", text.encode("utf-8"), "text/csv")}}


# (方法, パス) → (種類, 呼び方を返す関数)。関数は A 社の ID（ids）と B 社の ID（mine）を受け取る。
ROUTE_SPECS: dict = {
    # --- 自分の会社のこと（A 社の ID を受け取らない） ---
    ("GET", "/api/auth/me"): (L, lambda i, m: {}),
    ("GET", "/api/auth/members"): (L, lambda i, m: {}),
    ("POST", "/api/auth/members"): (L, lambda i, m: {"json": {
        "display_name": "B の人", "email": f"{uuid.uuid4().hex[:8]}@example.com",
        "role": "viewer", "password": "password-123"}}),
    ("PATCH", "/api/auth/members/{user_id}"): (N, lambda i, m: {"json": {"display_name": "乗っ取り"}}),
    # --- プロジェクト・アップロード・ジョブ ---
    ("GET", "/api/projects"): (L, lambda i, m: {}),
    ("POST", "/api/projects"): (L, lambda i, m: {"json": {"name": "B の現場"}}),
    ("POST", "/api/uploads/init"): (N, lambda i, m: {"json": {
        "filename": "b.mp4", "size_bytes": 10, "project_id": i["project_id"]}}),
    ("GET", "/api/uploads/{upload_id}/part-url"): (N, lambda i, m: {
        "params": {"s3_upload_id": "x", "part_number": 1}}),
    ("PUT", "/api/uploads/{upload_id}/chunk"): (N, lambda i, m: {"params": {"index": 0}, "content": b"x"}),
    ("POST", "/api/uploads/{upload_id}/complete"): (N, lambda i, m: {}),
    ("POST", "/api/jobs"): (N, lambda i, m: {"json": {"video_id": i["video_id"]}}),
    ("GET", "/api/jobs/{job_id}"): (N, lambda i, m: {}),
    ("GET", "/api/jobs/{job_id}/error"): (N, lambda i, m: {}),
    ("GET", "/api/jobs/{job_id}/events"): (N, lambda i, m: {}),
    ("POST", "/api/jobs/{job_id}/retry"): (N, lambda i, m: {}),
    ("POST", "/api/documents/import"): (L, lambda i, m: {"files": {"file": ("b.pptx", _zip_bytes())}}),
    # --- マニュアル（A 社の下書き） ---
    ("GET", "/api/manuals"): (L, lambda i, m: {}),
    ("GET", "/api/manuals/facets"): (L, lambda i, m: {}),
    ("GET", "/api/manuals/{manual_id}/checks"): (N, lambda i, m: {}),
    ("PUT", "/api/manuals/{manual_id}/checks"): (N, lambda i, m: {"json": {
        "step_id": i["step_id"], "checked": True}}),
    ("GET", "/api/manuals/{manual_id}/edit-proposals"): (N, lambda i, m: {}),
    ("POST", "/api/manuals/{manual_id}/edit-proposals"): (N, lambda i, m: {"json": {
        "target_id": i["step_id"], "instruction": "書き換える"}}),
    ("PATCH", "/api/manuals/{manual_id}/meta"): (N, lambda i, m: {"json": {"title": "乗っ取り"}}),
    ("GET", "/api/manuals/{manual_id}/progress"): (N, lambda i, m: {}),
    ("GET", "/api/manuals/{manual_id}/revisions"): (N, lambda i, m: {}),
    ("POST", "/api/manuals/{manual_id}/revisions/{revision}/restore"): (N, lambda i, m: {}),
    ("GET", "/api/manuals/{manual_id}/source"): (N, lambda i, m: {}),
    ("PATCH", "/api/manuals/{manual_id}/source/steps/{step_id}"): (N, lambda i, m: {"json": {
        "needs_review": True}}),
    ("POST", "/api/manuals/{manual_id}/status"): (N, lambda i, m: {"json": {"status": "published"}}),
    ("PATCH", "/api/manuals/{manual_id}/gaps/{gap_id}"): (N, lambda i, m: {"json": {"resolved": True}}),
    ("PATCH", "/api/manuals/{manual_id}/steps/{step_id}"): (N, lambda i, m: {"json": {"title": "乗っ取り"}}),
    ("POST", "/api/edit-proposals/{proposal_id}/apply"): (N, lambda i, m: {}),
    ("POST", "/api/edit-proposals/{proposal_id}/reject"): (N, lambda i, m: {}),
    # --- AI に質問・検索の記録 ---
    ("POST", "/api/qa/ask"): (L, lambda i, m: {"json": {"question": "箱を置く手順は？"}}),
    ("GET", "/api/qa/logs"): (L, lambda i, m: {}),
    ("GET", "/api/qa/usage"): (L, lambda i, m: {}),
    ("GET", "/api/insights/search"): (L, lambda i, m: {}),
    # --- 作業単価（ops） ---
    ("GET", "/api/ops/centers"): (L, lambda i, m: {}),
    ("POST", "/api/ops/centers"): (L, lambda i, m: {"json": {"name": "B のセンター"}}),
    ("POST", "/api/ops/demo-seed"): (L, lambda i, m: {"json": {"reset": True}}),
    ("POST", "/api/ops/route-optimize"): (L, lambda i, m: {"json": {"stops": [
        {"name": "倉庫", "lat": 35.0, "lng": 135.0}, {"name": "届け先", "lat": 35.01, "lng": 135.01}]}}),
    ("GET", "/api/ops/centers/{center_id}"): (N, lambda i, m: {}),
    ("PATCH", "/api/ops/centers/{center_id}"): (N, lambda i, m: {"json": {"name": "乗っ取り"}}),
    ("DELETE", "/api/ops/centers/{center_id}"): (D, lambda i, m: {}),
    ("GET", "/api/ops/centers/{center_id}/abc"): (N, lambda i, m: {}),
    ("GET", "/api/ops/centers/{center_id}/activities"): (N, lambda i, m: {}),
    ("POST", "/api/ops/centers/{center_id}/activities"): (N, lambda i, m: {"json": {"name": "乗っ取り"}}),
    ("POST", "/api/ops/centers/{center_id}/activities/from-manual/{manual_id}"): (N, lambda i, m: {}),
    ("GET", "/api/ops/centers/{center_id}/charge-rate"): (N, lambda i, m: {}),
    ("GET", "/api/ops/centers/{center_id}/cost-pools"): (N, lambda i, m: {}),
    ("POST", "/api/ops/centers/{center_id}/cost-pools"): (N, lambda i, m: {"json": {
        "kind": "labor", "name": "乗っ取り", "amount_jpy": 1}}),
    ("GET", "/api/ops/centers/{center_id}/dashboard"): (N, lambda i, m: {}),
    ("GET", "/api/ops/centers/{center_id}/floor"): (N, lambda i, m: {}),
    ("PUT", "/api/ops/centers/{center_id}/floor"): (N, lambda i, m: {"json": {
        "locations": [{"id": i["location_id"], "x": 1, "y": 1}]}}),
    ("GET", "/api/ops/centers/{center_id}/heatmap"): (N, lambda i, m: {}),
    ("GET", "/api/ops/centers/{center_id}/items"): (N, lambda i, m: {}),
    ("PUT", "/api/ops/centers/{center_id}/items"): (N, lambda i, m: {"json": {"rows": []}}),
    ("POST", "/api/ops/centers/{center_id}/items/upload"): (N, lambda i, m: _csv("item_code\nX1\n")),
    ("DELETE", "/api/ops/centers/{center_id}/items/{item_code:path}"): (N, lambda i, m: {}),
    ("GET", "/api/ops/centers/{center_id}/locations"): (N, lambda i, m: {}),
    ("POST", "/api/ops/centers/{center_id}/locations"): (N, lambda i, m: {"json": {"code": "Z-99"}}),
    ("GET", "/api/ops/centers/{center_id}/quotes"): (N, lambda i, m: {}),
    ("POST", "/api/ops/centers/{center_id}/quotes"): (N, lambda i, m: {"json": {}}),
    ("GET", "/api/ops/centers/{center_id}/readiness"): (N, lambda i, m: {}),
    ("GET", "/api/ops/centers/{center_id}/revenue"): (N, lambda i, m: {}),
    ("PUT", "/api/ops/centers/{center_id}/revenue"): (N, lambda i, m: {"json": {"rows": []}}),
    ("DELETE", "/api/ops/centers/{center_id}/revenue"): (N, lambda i, m: {"params": {
        "date_from": "2000-01-01", "date_to": "2100-01-01"}}),
    ("POST", "/api/ops/centers/{center_id}/revenue/upload"): (N, lambda i, m: _csv("date,amount\n2026-01-01,1\n")),
    ("DELETE", "/api/ops/centers/{center_id}/revenue/{day}"): (N, lambda i, m: {}),
    ("POST", "/api/ops/centers/{center_id}/slotting"): (N, lambda i, m: {"json": {}}),
    ("GET", "/api/ops/centers/{center_id}/wms-imports"): (N, lambda i, m: {}),
    ("POST", "/api/ops/centers/{center_id}/wms-imports"): (N, lambda i, m: _csv("order_id,item_code,qty\n1,X,1\n")),
    ("PATCH", "/api/ops/activities/{activity_id}"): (N, lambda i, m: {"json": {"name": "乗っ取り"}}),
    ("DELETE", "/api/ops/activities/{activity_id}"): (D, lambda i, m: {}),
    ("POST", "/api/ops/activities/{activity_id}/observations"): (N, lambda i, m: {"json": {
        "samples_sec": [1.0, 2.0, 3.0]}}),
    ("PATCH", "/api/ops/cost-pools/{pool_id}"): (N, lambda i, m: {"json": {"name": "乗っ取り"}}),
    ("DELETE", "/api/ops/cost-pools/{pool_id}"): (D, lambda i, m: {}),
    ("PATCH", "/api/ops/locations/{location_id}"): (N, lambda i, m: {"json": {"code": "乗っ取り"}}),
    ("DELETE", "/api/ops/locations/{location_id}"): (D, lambda i, m: {}),
    ("GET", "/api/ops/quotes/{quote_id}"): (N, lambda i, m: {}),
    ("DELETE", "/api/ops/quotes/{quote_id}"): (D, lambda i, m: {}),
    ("GET", "/api/ops/quotes/{quote_id}/document"): (N, lambda i, m: {}),
    ("GET", "/api/ops/wms-imports/{import_id}"): (N, lambda i, m: {}),
    ("DELETE", "/api/ops/wms-imports/{import_id}"): (D, lambda i, m: {}),
    # --- 予測（forecast） ---
    ("GET", "/api/forecast/centers/{center_id}/inventory"): (N, lambda i, m: {}),
    ("POST", "/api/forecast/centers/{center_id}/inventory"): (N, lambda i, m: _csv(
        "item_code,date,on_hand\nX,2026-01-01,1\n")),
    ("GET", "/api/forecast/centers/{center_id}/items"): (N, lambda i, m: {}),
    ("PUT", "/api/forecast/centers/{center_id}/items/{item_code:path}"): (N, lambda i, m: {"json": {"on_hand": 1}}),
    ("DELETE", "/api/forecast/centers/{center_id}/items/{item_code:path}"): (D, lambda i, m: {}),
    ("GET", "/api/forecast/centers/{center_id}/items/{item_code:path}/detail"): (N, lambda i, m: {}),
    ("GET", "/api/forecast/centers/{center_id}/promos"): (N, lambda i, m: {}),
    ("POST", "/api/forecast/centers/{center_id}/promos"): (N, lambda i, m: {"json": {
        "week_start": "2026-01-05"}}),
    ("GET", "/api/forecast/centers/{center_id}/report"): (N, lambda i, m: {}),
    ("POST", "/api/forecast/centers/{center_id}/run"): (N, lambda i, m: {"json": {}}),
    ("DELETE", "/api/forecast/promos/{promo_id}"): (D, lambda i, m: {}),
    # --- 教育（learning） ---
    ("GET", "/api/learning/manual-options"): (L, lambda i, m: {}),
    ("GET", "/api/learning/learners"): (L, lambda i, m: {}),
    ("POST", "/api/learning/learners"): (L, lambda i, m: {"json": {"name": "B の人", "code": "E001"}}),
    ("POST", "/api/learning/learners/import"): (L, lambda i, m: _csv("name,team,code\nB の人2,B班,E002\n")),
    ("PATCH", "/api/learning/learners/{learner_id}"): (N, lambda i, m: {"json": {"name": "乗っ取り"}}),
    ("DELETE", "/api/learning/learners/{learner_id}"): (D, lambda i, m: {}),
    ("GET", "/api/learning/teams"): (L, lambda i, m: {}),
    ("GET", "/api/learning/assignments"): (L, lambda i, m: {}),
    ("POST", "/api/learning/assignments"): (N, lambda i, m: {"json": {
        "manual_id": i["manual_pub"], "all_active": True}}),
    ("DELETE", "/api/learning/assignments/{assignment_id}"): (D, lambda i, m: {}),
    ("GET", "/api/learning/progress"): (N, lambda i, m: {"params": {"manual_id": i["manual_pub"]}}),
    ("GET", "/api/learning/summary"): (L, lambda i, m: {}),
    ("GET", "/api/learning/pending"): (L, lambda i, m: {}),
    ("POST", "/api/learning/reminders/draft"): (L, lambda i, m: {"json": {}}),
    ("GET", "/api/learning/reminders"): (L, lambda i, m: {}),
}

# 本文・絞り込みに A 社の ID を入れる呼び方（パスに ID が無い入口も、ここで 404 を確かめる）
BODY_ID_CALLS = [
    ("GET", "/api/learning/assignments", lambda i, m: {"params": {"manual_id": i["manual_pub"]}}),
    ("GET", "/api/learning/summary", lambda i, m: {"params": {"manual_id": i["manual_pub"]}}),
    ("GET", "/api/learning/pending", lambda i, m: {"params": {"manual_id": i["manual_pub"]}}),
    ("POST", "/api/learning/reminders/draft", lambda i, m: {"json": {"manual_id": i["manual_pub"]}}),
    ("GET", "/api/learning/reminders", lambda i, m: {"params": {"assignment_id": i["assignment_id"]}}),
    ("POST", "/api/ops/centers/{center_id}/activities",
     lambda i, m: {"path": {"center_id": m["center_id"]},
                   "json": {"name": "B の作業", "source_manual_id": i["manual_pub"]}}),
    ("POST", "/api/ops/centers/{center_id}/activities/from-manual/{manual_id}",
     lambda i, m: {"path": {"center_id": m["center_id"], "manual_id": i["manual_pub"]}}),
]


def _non_public_routes(app):
    out = set()
    for r in app.routes:
        if isinstance(r, APIRoute):
            for meth in r.methods:
                if (meth, r.path) not in PUBLIC_ROUTES:
                    out.add((meth, r.path))
    return out


def test_every_route_has_a_spec(client):
    """入口を足したら、会社の分離の確かめ方をここに書く（書き忘れると落ちる）。"""
    routes = _non_public_routes(client.app)
    missing = sorted(routes - set(ROUTE_SPECS))
    stale = sorted(set(ROUTE_SPECS) - routes)
    assert not missing, f"会社の分離の確かめ方が書かれていない入口: {missing}"
    assert not stale, f"もう無い入口: {stale}"


# --------------------------------------------------------------------------
# A 社のデータを一通り作る
# --------------------------------------------------------------------------
def _make_company_a(client):
    from app.db import (
        Activity, CostPool, DailyRevenue, EditProposal, ForecastItemParams, ItemMaster, Job,
        Location, ManualRevision, ManualSection, ManualStep, PromoEvent, Project, Video, WmsImport,
    )

    ha, tid = _org(client, company=f"{MARK}の会社")
    member_h = _add_member(client, ha, "editor", name=f"{MARK}の人")
    del member_h
    me_members = client.get("/api/auth/members", headers=ha).json()
    user_id = [x for x in me_members if x["display_name"] == f"{MARK}の人"][0]["user_id"]

    steps = [("1", "箱を置く", f"台の中央に箱を置く {MARK}手順", None, 1.0, False)]
    mid_d = _make_manual(client, title=f"{MARK}の下書き", tenant_id=tid, status="draft", steps=steps)
    mid_p = _make_manual(client, title=f"{MARK}の公開", tenant_id=tid, status="published", steps=steps)
    _put_quiz(client, mid_p)

    r = client.post("/api/ops/demo-seed", headers=ha, json={})
    assert r.status_code == 201, r.text
    cid = r.json()["center"]["id"]
    assert client.patch(f"/api/ops/centers/{cid}", headers=ha, json={"name": f"{MARK}センター"}).status_code == 200
    r = client.post(f"/api/ops/centers/{cid}/quotes", headers=ha, json={"customer": f"{MARK}のお客", "monthly_qty": 1000, "pack_mix": {"case": 1.0}})
    assert r.status_code in (200, 201), r.text
    quote_id = r.json()["id"]
    r = client.post(f"/api/forecast/centers/{cid}/promos", headers=ha,
                    json={"week_start": "2026-01-05", "note": f"{MARK}販促"})
    assert r.status_code in (200, 201), r.text
    promo_id = r.json()["id"]

    r = client.post("/api/learning/learners", headers=ha, json={"name": f"{MARK}受講者", "code": "E001"})
    assert r.status_code == 201, r.text
    learner_id = r.json()["id"]
    r = client.post("/api/learning/assignments", headers=ha, json={"manual_id": mid_p, "learner_ids": [learner_id]})
    assert r.status_code in (200, 201), r.text
    with client.SessionLocal() as db:
        from app.db import LearningAssignment
        assignment_id = str(db.execute(select(LearningAssignment.id).where(
            LearningAssignment.learner_id == uuid.UUID(learner_id))).scalar_one())
    assert client.post("/api/learning/reminders/draft", headers=ha, json={}).status_code == 200

    r = client.post("/api/projects", headers=ha, json={"name": f"{MARK}の現場"})
    assert r.status_code in (200, 201), r.text
    project_id = r.json()["id"]
    r = client.post("/api/uploads/init", headers=ha,
                    json={"filename": "a.mp4", "size_bytes": 10, "project_id": project_id})
    assert r.status_code in (200, 201), r.text
    upload_id = r.json()["upload_id"]
    video_id = _org_video(client, tid)

    cu = uuid.UUID(cid)
    with client.SessionLocal() as db:
        job = Job(video_id=uuid.UUID(video_id), status="failed", progress_pct=10,
                  error=f"{MARK}の失敗", meta_json={"tenant_id": str(tid)})
        db.add(job)
        step_id = db.execute(select(ManualStep.id).join(ManualSection).where(
            ManualSection.manual_id == uuid.UUID(mid_d))).scalar_one()
        db.add(ManualRevision(manual_id=uuid.UUID(mid_d), revision=1, snapshot_json={"title": MARK}))
        prop = EditProposal(manual_id=uuid.UUID(mid_d), target_kind="step", target_id=step_id,
                            instruction=MARK, before_json={}, after_json={"title": MARK}, base_revision=1)
        db.add(prop)
        db.commit()
        ids = {
            "tenant_id": str(tid), "user_id": user_id,
            "manual_id": mid_d, "manual_pub": mid_p, "step_id": str(step_id), "revision": 1,
            "proposal_id": str(prop.id), "job_id": str(job.id), "project_id": project_id,
            "upload_id": upload_id, "video_id": video_id,
            "center_id": cid, "quote_id": quote_id, "promo_id": promo_id,
            "learner_id": learner_id, "assignment_id": assignment_id,
            "activity_id": str(db.execute(select(Activity.id).where(Activity.center_id == cu).limit(1)).scalar_one()),
            "pool_id": str(db.execute(select(CostPool.id).where(CostPool.center_id == cu).limit(1)).scalar_one()),
            "location_id": str(db.execute(select(Location.id).where(Location.center_id == cu).limit(1)).scalar_one()),
            "import_id": str(db.execute(select(WmsImport.id).where(WmsImport.center_id == cu).limit(1)).scalar_one()),
            "ops_item": db.execute(select(ItemMaster.item_code).where(ItemMaster.center_id == cu).limit(1)).scalar_one(),
            "fc_item": db.execute(select(ForecastItemParams.item_code).where(
                ForecastItemParams.center_id == cu).limit(1)).scalar_one(),
            "day": db.execute(select(DailyRevenue.date).where(DailyRevenue.center_id == cu).limit(1)).scalar_one(),
        }
        del Project, Video
    return ha, ids


# A 社の人で読み、B 社が呼んだ後に変わっていないことを比べる入口
def _snapshot(client, ha, i):
    c = i["center_id"]
    paths = [
        f"/api/ops/centers/{c}", f"/api/ops/centers/{c}/activities", f"/api/ops/centers/{c}/cost-pools",
        f"/api/ops/centers/{c}/locations", f"/api/ops/centers/{c}/quotes", f"/api/ops/centers/{c}/items",
        f"/api/ops/centers/{c}/revenue", f"/api/ops/centers/{c}/wms-imports", f"/api/ops/centers/{c}/floor",
        f"/api/ops/quotes/{i['quote_id']}", f"/api/ops/wms-imports/{i['import_id']}",
        f"/api/forecast/centers/{c}/items", f"/api/forecast/centers/{c}/promos",
        f"/api/forecast/centers/{c}/inventory",
        "/api/ops/centers", "/api/learning/learners", "/api/learning/assignments",
        "/api/learning/reminders", "/api/learning/teams",
        f"/api/manuals/{i['manual_id']}", f"/api/manuals/{i['manual_id']}/edit-proposals",
        f"/api/manuals/{i['manual_id']}/revisions", f"/api/jobs/{i['job_id']}",
        "/api/projects", "/api/auth/members",
    ]
    out = {}
    for p in paths:
        r = client.get(p, headers=ha)
        assert r.status_code == 200, (p, r.status_code, r.text[:200])
        out[p] = r.json()
    return out


def _fill(path: str, i: dict, override: dict | None = None) -> str:
    vals = {
        "{user_id}": i["user_id"], "{manual_id}": i["manual_id"], "{step_id}": i["step_id"],
        "{revision}": str(i["revision"]), "{proposal_id}": i["proposal_id"], "{job_id}": i["job_id"],
        "{upload_id}": i["upload_id"], "{center_id}": i["center_id"], "{quote_id}": i["quote_id"],
        "{promo_id}": i["promo_id"], "{learner_id}": i["learner_id"],
        "{assignment_id}": i["assignment_id"], "{activity_id}": i["activity_id"],
        "{pool_id}": i["pool_id"], "{location_id}": i["location_id"], "{import_id}": i["import_id"],
        "{day}": i["day"], "{gap_id}": "1",
        "{item_code:path}": i["fc_item"] if path.startswith("/api/forecast") else i["ops_item"],
    }
    for k, v in (override or {}).items():
        vals["{" + k + "}"] = v
    for k, v in vals.items():
        path = path.replace(k, v)
    assert "{" not in path, path
    return path


def _markers(i: dict) -> list[str]:
    keys = ("tenant_id", "user_id", "manual_id", "manual_pub", "step_id", "proposal_id", "job_id",
            "project_id", "upload_id", "video_id", "center_id", "quote_id", "promo_id", "learner_id",
            "assignment_id", "activity_id", "pool_id", "location_id", "import_id")
    return [MARK] + [str(i[k]) for k in keys]


def _call(client, h, meth, path, kw):
    kw = dict(kw)
    kw.pop("path", None)
    return client.request(meth, path, headers=h, **kw)


def test_other_company_gets_404_and_sees_nothing(client, monkeypatch):
    import app.routers.documents as documents

    monkeypatch.setattr(documents, "enqueue_document_import", lambda jid: jid)
    ha, i = _make_company_a(client)
    before = _snapshot(client, ha, i)

    hb, me_b = _org(client, company="B社")
    mine = {"center_id": client.post("/api/ops/centers", headers=hb, json={"name": "B の拠点"}).json()["id"]}
    marks = _markers(i)

    problems = []
    for key in ROUTE_SPECS:
        kind, build = ROUTE_SPECS[key]
        meth, raw = key
        kw = build(i, mine)
        r = _call(client, hb, meth, _fill(raw, i), kw)
        body = r.text
        if kind == N and r.status_code != 404:
            problems.append((meth, raw, "404 のはず", r.status_code, body[:160]))
        elif kind == D and r.status_code != 204:
            problems.append((meth, raw, "204 のはず", r.status_code, body[:160]))
        elif kind == L:
            if not (200 <= r.status_code < 300):
                problems.append((meth, raw, "2xx のはず", r.status_code, body[:160]))
            leaked = [m for m in marks if m in body]
            if leaked:
                problems.append((meth, raw, "A 社の値が出た", leaked, body[:160]))
        if kind != L and any(m in body for m in marks if m != MARK):
            problems.append((meth, raw, "エラーの文に A 社の ID", r.status_code, body[:160]))

    for meth, raw, build in BODY_ID_CALLS:
        kw = build(i, mine)
        r = _call(client, hb, meth, _fill(raw, i, kw.get("path")), kw)
        if r.status_code != 404:
            problems.append((meth, raw, "本文・絞り込みの A 社の ID で 404 のはず", r.status_code, r.text[:160]))

    assert not problems, json.dumps(problems, ensure_ascii=False, indent=1)
    # A 社の中身は1文字も変わっていない（削除の 204 も、何も消していない）
    after = _snapshot(client, ha, i)
    for p in before:
        assert after[p] == before[p], f"B 社の呼び出しで A 社の中身が変わった: {p}"
    del me_b


def test_body_ids_of_other_company_are_rejected_on_own_center(client):
    """自分のセンターに、他社のマニュアルを元にした作業を作れない。他社の受講者に割り当てられない。"""
    ha, i = _make_company_a(client)
    hb, tid_b = _org(client, company="B社")
    cb = client.post("/api/ops/centers", headers=hb, json={"name": "B の拠点"}).json()["id"]
    assert client.post(f"/api/ops/centers/{cb}/activities", headers=hb, json={
        "name": "x", "source_manual_id": i["manual_pub"]}).status_code == 404
    assert client.post(f"/api/ops/centers/{cb}/activities/from-manual/{i['manual_pub']}",
                       headers=hb).status_code == 404
    # B 社のマニュアルに、A 社の受講者を入れようとしても入らない
    from app.db import LearningAssignment
    mb = _make_manual(client, title="B の公開", tenant_id=tid_b, status="published")
    r = client.post("/api/learning/assignments", headers=hb, json={"manual_id": mb, "learner_ids": [i["learner_id"]]})
    assert r.status_code in (200, 201, 400, 404), r.text
    with client.SessionLocal() as db:
        n = db.execute(select(func.count()).select_from(LearningAssignment).where(
            LearningAssignment.learner_id == uuid.UUID(i["learner_id"]))).scalar_one()
    assert n == 1  # A 社が入れた1件のまま
    # 班・在籍中の全員でも、A 社の人は入らない
    for body in ({"manual_id": mb, "all_active": True}, {"manual_id": mb, "team": None}):
        client.post("/api/learning/assignments", headers=hb, json=body)
    with client.SessionLocal() as db:
        n = db.execute(select(func.count()).select_from(LearningAssignment).where(
            LearningAssignment.manual_id == uuid.UUID(mb))).scalar_one()
    assert n == 0


def test_learner_code_may_repeat_across_companies(client):
    """社員番号は会社の中で一意。他社が同じ番号を使っても、重複のエラーで他社の存在が漏れない。"""
    ha, _ = _org(client, company="A社")
    hb, _ = _org(client, company="B社")
    assert client.post("/api/learning/learners", headers=ha, json={"name": "a", "code": "E001"}).status_code == 201
    assert client.post("/api/learning/learners", headers=hb, json={"name": "b", "code": "E001"}).status_code == 201
    # 同じ会社の中ではこれまでどおり重複は断る
    assert client.post("/api/learning/learners", headers=hb, json={"name": "b2", "code": "E001"}).status_code == 409
    r = client.post("/api/learning/learners/import", headers=hb, **_csv("name,team,code\nb3,,E001\n"))
    assert r.status_code == 200, r.text
    assert [x["code"] for x in client.get("/api/learning/learners", headers=ha).json()] == ["E001"]


def test_demo_seed_is_per_company(client):
    """見本は自分の会社の中に作り、reset で消すのも自分の会社の分だけ。"""
    ha, _ = _org(client, company="A社")
    hb, _ = _org(client, company="B社")
    ca = client.post("/api/ops/demo-seed", headers=ha, json={}).json()["center"]["id"]
    r = client.post("/api/ops/demo-seed", headers=hb, json={})
    assert r.status_code == 201, r.text  # A 社の見本を「既存」と見なさない
    cb = r.json()["center"]["id"]
    assert cb != ca
    assert client.post("/api/ops/demo-seed", headers=hb, json={"reset": True}).status_code == 201
    assert client.get(f"/api/ops/centers/{ca}", headers=ha).status_code == 200  # A 社の見本は残る
    assert [c["id"] for c in client.get("/api/ops/centers", headers=ha).json()] == [ca]


def test_companyless_rows_are_hidden_and_claimed_only_with_admin_token(client, monkeypatch):
    """会社の無い古いセンター・受講者は誰にも見えない。運用者の ADMIN_TOKEN で会社に引き取る。"""
    from app.db import Center, Learner

    ha, me = _org(client, company="A社")
    with client.SessionLocal() as db:
        c = Center(name=f"{MARK}古いセンター")
        lr = Learner(name=f"{MARK}古い人", code="E001")
        lr2 = Learner(name=f"{MARK}古い人2", code="E002")
        db.add_all([c, lr, lr2])
        db.commit()
        cid, lid, lid2 = str(c.id), str(lr.id), str(lr2.id)
    assert MARK not in client.get("/api/ops/centers", headers=ha).text
    assert MARK not in client.get("/api/learning/learners", headers=ha).text
    assert client.get(f"/api/ops/centers/{cid}", headers=ha).status_code == 404
    assert client.patch(f"/api/learning/learners/{lid}", headers=ha, json={"name": "x"}).status_code == 404
    # A 社に同じ社員番号の人がいれば、その人は移さずに知らせる
    assert client.post("/api/learning/learners", headers=ha, json={"name": "今の人", "code": "E002"}).status_code == 201

    body = {"tenant_id": str(me)}
    assert client.post("/api/admin/claim-ops-legacy", headers=ha, json=body).status_code == 404  # 未設定なら入口ごと無い
    monkeypatch.setenv("ADMIN_TOKEN", "operator-only")
    assert client.post("/api/admin/claim-ops-legacy", headers=ha, json=body).status_code == 403  # 会社の管理者では動かない
    assert client.post("/api/admin/claim-ops-legacy", headers={"X-Admin-Token": "wrong"}, json=body).status_code == 403
    r = client.post("/api/admin/claim-ops-legacy", headers={"X-Admin-Token": "operator-only"}, json=body)
    assert r.status_code == 200, r.text
    assert r.json() == {"claimed_centers": 1, "claimed_learners": 1, "skipped_learner_ids": [lid2]}
    assert client.get(f"/api/ops/centers/{cid}", headers=ha).status_code == 200
    assert lid in [x["id"] for x in client.get("/api/learning/learners", headers=ha).json()]
    # 2回目は何も移さない（会社のある行には触れない）
    r = client.post("/api/admin/claim-ops-legacy", headers={"X-Admin-Token": "operator-only"}, json=body)
    assert r.json()["claimed_centers"] == 0 and r.json()["claimed_learners"] == 0


def test_learner_link_still_opens_without_login(client):
    """受講者リンク /learn/{割当ID} と修了証は、今までどおりログインなしで開ける（会社の分離の後も）。"""
    ha, i = _make_company_a(client)
    aid = i["assignment_id"]
    assert client.get(f"/api/learning/assignments/{aid}").status_code == 200
    qs = client.get(f"/api/learning/assignments/{aid}/quiz").json()["questions"]
    assert client.post(f"/api/learning/assignments/{aid}/view").status_code == 200
    r = client.post(f"/api/learning/assignments/{aid}/quiz", json={"answers": [0] * len(qs)})
    assert r.status_code == 200, r.text
    del ha
