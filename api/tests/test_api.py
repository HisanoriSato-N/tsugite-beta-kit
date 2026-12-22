"""API tests with TestClient.

Uses an in-memory SQLite database (cross-dialect ORM via SQLAlchemy ``Uuid``),
a temp local storage dir, and a stubbed RQ enqueue so Redis is never touched.
The schema is created from the ORM metadata (it mirrors db/schema.sql).
The ``client`` fixture lives in conftest.py; shared builders live in helpers.py.
"""
from __future__ import annotations

import uuid

from tests.helpers import (
    _import_wms_sample,
    _make_center,
    _make_manual_with_timed_steps,
    _make_manual_with_video,
)


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_upload_init_creates_video_and_project(client):
    r = client.post(
        "/api/uploads/init",
        json={"filename": "work.mp4", "size_bytes": 1234},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["upload_id"].startswith("up_")
    assert uuid.UUID(body["video_id"])  # valid uuid


def test_upload_init_rejects_oversized(client):
    r = client.post(
        "/api/uploads/init",
        json={"filename": "huge.mp4", "size_bytes": 999 * 1024 * 1024},
    )
    assert r.status_code == 413


def test_full_upload_then_job_enqueues(client):
    # init
    r = client.post("/api/uploads/init", json={"filename": "demo.mp4", "size_bytes": 11})
    assert r.status_code == 200, r.text
    upload_id = r.json()["upload_id"]
    video_id = r.json()["video_id"]

    # chunk (raw body)
    r = client.put(
        f"/api/uploads/{upload_id}/chunk",
        params={"index": 0},
        content=b"hello world",
    )
    assert r.status_code == 200, r.text
    assert r.json()["received_bytes"] == 11

    # complete
    r = client.post(f"/api/uploads/{upload_id}/complete")
    assert r.status_code == 200, r.text
    assert r.json()["video_id"] == video_id

    # job creation enqueues by string name
    r = client.post("/api/jobs", json={"video_id": video_id, "manual_type": "auto"})
    assert r.status_code == 201, r.text
    job_id = r.json()["job_id"]
    assert client.enqueued == [job_id]

    # job status readable
    r = client.get(f"/api/jobs/{job_id}")
    assert r.status_code == 200
    assert r.json()["status"] == "queued"


def test_job_create_rejects_unuploaded_video(client):
    r = client.post("/api/uploads/init", json={"filename": "x.mp4", "size_bytes": 5})
    video_id = r.json()["video_id"]
    # video is still status='uploading' -> job creation 409s
    r = client.post("/api/jobs", json={"video_id": video_id, "manual_type": "auto"})
    assert r.status_code == 409
    assert client.enqueued == []


def test_projects_crud(client):
    r = client.post("/api/projects", json={"name": "倉庫A"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    r = client.get("/api/projects")
    assert r.status_code == 200
    assert any(p["id"] == pid for p in r.json())


def test_manual_not_found(client):
    r = client.get(f"/api/manuals/{uuid.uuid4()}")
    assert r.status_code == 404


def test_manual_video_returns_playback_info(client):
    manual_id, _ = _make_manual_with_video(client)
    r = client.get(f"/api/manuals/{manual_id}/video")
    assert r.status_code == 200, r.text
    body = r.json()
    # Local backend returns the relative media proxy path as-is.
    assert body["url"] == "/api/media/videos/v1/source.mp4"
    assert body["content_type"] == "video/mp4"
    assert body["duration_sec"] == 12.5
    assert body["width"] == 1920
    assert body["height"] == 1080


def test_manual_video_404_when_missing(client):
    r = client.get(f"/api/manuals/{uuid.uuid4()}/video")
    assert r.status_code == 404


def test_manual_qr_png_when_web_base_url_set(client, monkeypatch):
    from app import config
    from app.routers import manuals as manuals_router

    monkeypatch.setattr(config.settings, "WEB_BASE_URL", "https://manuals.example.com/")
    monkeypatch.setattr(manuals_router.settings, "WEB_BASE_URL", "https://manuals.example.com/")

    manual_id, _ = _make_manual_with_video(client)
    r = client.get(f"/api/manuals/{manual_id}/qr.png")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "image/png"
    assert "max-age=3600" in r.headers.get("cache-control", "")
    # PNG magic number.
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_manual_qr_404_when_web_base_url_unset(client, monkeypatch):
    from app import config
    from app.routers import manuals as manuals_router

    monkeypatch.setattr(config.settings, "WEB_BASE_URL", "")
    monkeypatch.setattr(manuals_router.settings, "WEB_BASE_URL", "")

    manual_id, _ = _make_manual_with_video(client)
    r = client.get(f"/api/manuals/{manual_id}/qr.png")
    assert r.status_code == 404


def test_manual_qr_png_uses_origin_param_without_env(client, monkeypatch):
    """The web viewer passes ?origin=, so the QR works with WEB_BASE_URL unset."""
    from app import config
    from app.routers import manuals as manuals_router

    monkeypatch.setattr(config.settings, "WEB_BASE_URL", "")
    monkeypatch.setattr(manuals_router.settings, "WEB_BASE_URL", "")

    manual_id, _ = _make_manual_with_video(client)
    r = client.get(
        f"/api/manuals/{manual_id}/qr.png",
        params={"origin": "https://manual.example.com"},
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"

    # A non-http(s) origin is rejected (falls through to 404 when nothing else set).
    bad = client.get(
        f"/api/manuals/{manual_id}/qr.png", params={"origin": "javascript:alert(1)"}
    )
    assert bad.status_code == 404


def test_manual_qr_png_falls_back_to_referer(client, monkeypatch):
    from app import config
    from app.routers import manuals as manuals_router

    monkeypatch.setattr(config.settings, "WEB_BASE_URL", "")
    monkeypatch.setattr(manuals_router.settings, "WEB_BASE_URL", "")

    manual_id, _ = _make_manual_with_video(client)
    r = client.get(
        f"/api/manuals/{manual_id}/qr.png",
        headers={"Referer": "https://manual.example.com/manuals/abc"},
    )
    assert r.status_code == 200, r.text
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_media_range_returns_206(client):
    # Write a small object into the local storage dir via the storage backend.
    from app import storage as storage_mod

    storage = storage_mod.get_storage()
    data = bytes(range(256)) * 4  # 1024 bytes, deterministic
    key = "videos/v1/source.mp4"
    storage.save_bytes(key, data)

    # Ranged request: bytes 10-19 (10 bytes).
    r = client.get(f"/api/media/{key}", headers={"Range": "bytes=10-19"})
    assert r.status_code == 206, r.text
    assert r.headers["content-range"] == f"bytes 10-19/{len(data)}"
    assert r.headers["content-length"] == "10"
    assert r.headers["accept-ranges"] == "bytes"
    assert r.content == data[10:20]


def test_media_full_response_has_accept_ranges(client):
    from app import storage as storage_mod

    storage = storage_mod.get_storage()
    data = b"abcdefghij" * 5  # 50 bytes
    key = "videos/v2/source.mp4"
    storage.save_bytes(key, data)

    r = client.get(f"/api/media/{key}")
    assert r.status_code == 200
    assert r.headers["accept-ranges"] == "bytes"
    assert r.headers["content-length"] == str(len(data))
    assert r.content == data


def _make_failed_job(client, *, error="[rendering] ValueError: boom"):
    from app.db import Job, Video

    with client.SessionLocal() as db:
        video = Video(filename="w.mp4", storage_key="videos/vE/source.mp4", status="uploaded")
        db.add(video)
        db.flush()
        job = Job(video_id=video.id, status="failed", progress_pct=90, error=error)
        db.add(job)
        db.flush()
        job_id = job.id
        db.commit()
    return job_id


def test_job_error_returns_summary_and_report(client):
    from app import storage as storage_mod
    from app.storage import error_report_key

    job_id = _make_failed_job(client)
    storage = storage_mod.get_storage()
    report = "================ 失敗レポート ================\n失敗ステージ: rendering\nTraceback ...\n"
    storage.save_bytes(error_report_key(str(job_id)), report.encode("utf-8"))

    r = client.get(f"/api/jobs/{job_id}/error")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "failed"
    assert body["error"] == "[rendering] ValueError: boom"
    assert "失敗ステージ: rendering" in body["report"]


def test_job_error_report_null_when_absent(client):
    job_id = _make_failed_job(client, error="[structuring] RuntimeError: x")
    r = client.get(f"/api/jobs/{job_id}/error")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["error"] == "[structuring] RuntimeError: x"
    assert body["report"] is None


def test_job_error_404_for_unknown_job(client):
    r = client.get(f"/api/jobs/{uuid.uuid4()}/error")
    assert r.status_code == 404


def test_pdf_export_uses_stable_key(client):
    """PDF export must resolve the stable outputs/{id}/manual.pdf key (the dated
    key previously broke export on S3/R2)."""
    from app import storage as storage_mod
    from app.storage import output_key

    manual_id, _ = _make_manual_with_video(client)
    storage = storage_mod.get_storage()
    storage.save_bytes(output_key(str(manual_id), "manual.pdf"), b"%PDF-1.4 fake")

    r = client.get(f"/api/manuals/{manual_id}/export?format=pdf")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/pdf")
    assert r.content == b"%PDF-1.4 fake"


def test_pdf_export_404_when_absent(client):
    manual_id, _ = _make_manual_with_video(client)
    r = client.get(f"/api/manuals/{manual_id}/export?format=pdf")
    assert r.status_code == 404


def test_media_unsatisfiable_range_returns_416(client):
    from app import storage as storage_mod

    storage = storage_mod.get_storage()
    data = b"x" * 100
    key = "videos/v416/source.mp4"
    storage.save_bytes(key, data)

    r = client.get(f"/api/media/{key}", headers={"Range": "bytes=10000-20000"})
    assert r.status_code == 416, r.text
    assert r.headers["content-range"] == f"bytes */{len(data)}"


def _make_manual_with_sections(client):
    """Create a Manual with one section + step + glossary; return manual_id."""
    from app.db import GlossaryTerm, Job, Manual, ManualSection, ManualStep, Video

    with client.SessionLocal() as db:
        video = Video(filename="w.mp4", storage_key="videos/vT/source.mp4", status="uploaded")
        db.add(video)
        db.flush()
        job = Job(video_id=video.id, status="done", progress_pct=100)
        db.add(job)
        db.flush()
        manual = Manual(job_id=job.id, title="フォークリフト点検")
        db.add(manual)
        db.flush()
        section = ManualSection(manual_id=manual.id, order_idx=0, kind="steps", title="始業前点検", body_md="本文")
        db.add(section)
        db.flush()
        step = ManualStep(
            section_id=section.id,
            order_idx=0,
            step_no="1",
            title="タイヤ確認",
            description_md="空気圧を確認",
            op_box_md="操作: ❶確認",
            safety_warning="⚠ 走行前に必ず確認",
            is_critical=True,
        )
        db.add(step)
        db.add(GlossaryTerm(manual_id=manual.id, term="急所", definition="重要な作業点"))
        db.flush()
        manual_id = manual.id
        db.commit()
    return manual_id


def test_captions_empty_when_artifact_absent(client):
    manual_id, _ = _make_manual_with_video(client)
    r = client.get(f"/api/manuals/{manual_id}/captions")
    assert r.status_code == 200, r.text
    assert r.json() == {"segments": []}


def test_captions_returns_stored_content(client):
    from app import storage as storage_mod
    from app.storage import output_captions_key

    manual_id, _ = _make_manual_with_video(client)
    storage = storage_mod.get_storage()
    import json as _json

    payload = {"segments": [{"start": 0.0, "end": 1.5, "text": "こんにちは"}]}
    storage.save_bytes(output_captions_key(str(manual_id)), _json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    r = client.get(f"/api/manuals/{manual_id}/captions")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["segments"][0]["text"] == "こんにちは"
    assert body["segments"][0]["start"] == 0.0
    assert body["segments"][0]["end"] == 1.5


def test_quiz_empty_when_artifact_absent(client):
    manual_id, _ = _make_manual_with_video(client)
    r = client.get(f"/api/manuals/{manual_id}/quiz")
    assert r.status_code == 200, r.text
    assert r.json() == {"questions": []}


def test_quiz_returns_stored_content(client):
    from app import storage as storage_mod
    from app.storage import output_quiz_key
    import json as _json

    manual_id, _ = _make_manual_with_video(client)
    storage = storage_mod.get_storage()
    payload = {
        "questions": [
            {"question": "始業前の確認は?", "choices": ["タイヤ", "ライト"], "answer_index": 0, "explanation": "タイヤ確認が必要"}
        ]
    }
    storage.save_bytes(output_quiz_key(str(manual_id)), _json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    r = client.get(f"/api/manuals/{manual_id}/quiz")
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["questions"]) == 1
    assert body["questions"][0]["answer_index"] == 0


def test_translate_rejects_unknown_lang(client):
    manual_id, _ = _make_manual_with_video(client)
    r = client.get(f"/api/manuals/{manual_id}/translate", params={"lang": "xx"})
    assert r.status_code == 400


def test_translate_404_when_manual_missing(client):
    r = client.get(f"/api/manuals/{uuid.uuid4()}/translate", params={"lang": "en"})
    assert r.status_code == 404


def test_translate_ja_passthrough_without_anthropic(client):
    """ja passthrough returns the original strings and needs no Anthropic call."""
    manual_id = _make_manual_with_sections(client)
    r = client.get(f"/api/manuals/{manual_id}/translate", params={"lang": "ja"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["lang"] == "ja"
    assert body["title"] == "フォークリフト点検"
    assert body["sections"][0]["title"] == "始業前点検"
    assert body["sections"][0]["steps"][0]["title"] == "タイヤ確認"
    assert body["sections"][0]["steps"][0]["safety_warning"] == "⚠ 走行前に必ず確認"
    assert body["glossary"][0]["term"] == "急所"


def test_translate_cache_through_returns_stored_artifact(client):
    """A pre-existing translation artifact is served without any LLM call."""
    from app import storage as storage_mod
    from app.storage import output_translation_key
    import json as _json

    manual_id = _make_manual_with_sections(client)
    storage = storage_mod.get_storage()
    artifact = {
        "lang": "en",
        "title": "Forklift inspection",
        "sections": [
            {"title": "Pre-shift check", "body_md": "body", "steps": [
                {"step_no": "1", "title": "Check tires", "description_md": "Check pressure",
                 "op_box_md": None, "safety_warning": "Always check before driving"}
            ]}
        ],
        "glossary": [{"term": "key point", "definition": "an important step"}],
    }
    storage.save_bytes(
        output_translation_key(str(manual_id), "en"),
        _json.dumps(artifact, ensure_ascii=False).encode("utf-8"),
    )

    r = client.get(f"/api/manuals/{manual_id}/translate", params={"lang": "en"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["lang"] == "en"
    assert body["title"] == "Forklift inspection"
    assert body["sections"][0]["steps"][0]["title"] == "Check tires"


def test_translate_503_when_anthropic_unavailable(client, monkeypatch):
    """Non-ja lang with no cache + no anthropic -> 503 (not 500)."""
    from app.routers import manuals as manuals_router

    monkeypatch.setattr(manuals_router, "_HAVE_ANTHROPIC", False)
    manual_id = _make_manual_with_sections(client)
    r = client.get(f"/api/manuals/{manual_id}/translate", params={"lang": "en"})
    assert r.status_code == 503, r.text


def test_upload_init_preserves_zero_size(client):
    r = client.post(
        "/api/uploads/init",
        json={"filename": "empty.mp4", "size_bytes": 0},
    )
    assert r.status_code == 200, r.text
    video_id = r.json()["video_id"]

    from app.db import Video

    with client.SessionLocal() as db:
        video = db.get(Video, uuid.UUID(video_id))
        assert video is not None
        assert video.size_bytes == 0  # not None


# --------------------------------------------------------------------------
# Work analysis (/manuals/{id}/analysis)
# --------------------------------------------------------------------------


def test_analysis_404_when_manual_missing(client):
    r = client.get(f"/api/manuals/{uuid.uuid4()}/analysis")
    assert r.status_code == 404


def test_analysis_cache_through_returns_stored_artifact(client):
    """A pipeline-persisted work_analysis.json is served without touching the DB rows."""
    from app import storage as storage_mod
    from app.storage import output_analysis_key
    import json as _json

    manual_id, _ = _make_manual_with_video(client)
    artifact = {
        "version": 1,
        "total_cycle_sec": 94.5,
        "hourly_rate_jpy": 1500,
        "total_cost_jpy": 39,
        "steps": [{
            "step_no": "1", "title": "箱を置く", "start_sec": 1.0,
            "duration_sec": 94.5, "share_pct": 100.0, "cost_jpy": 39,
            "is_critical": False, "is_bottleneck": False,
        }],
        "suggestions": [{
            "target_step_no": "1", "category": "simplify", "category_ja": "簡単にする（S）",
            "title": "定位置化", "proposal": "道具を手前に置く",
            "expected_savings_sec": 10.0, "difficulty": "low", "difficulty_ja": "すぐできる",
            "rationale": "移動が減る", "caution": None,
        }],
        "expected_savings_sec_total": 10.0,
        "expected_cycle_after_sec": 84.5,
        "expected_savings_cost_jpy": 4,
        "generated_by": "test-model",
    }
    storage_mod.get_storage().save_bytes(
        output_analysis_key(str(manual_id)),
        _json.dumps(artifact, ensure_ascii=False).encode("utf-8"),
    )

    r = client.get(f"/api/manuals/{manual_id}/analysis")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["hourly_rate_jpy"] == 1500
    assert body["steps"][0]["duration_sec"] == 94.5
    assert body["suggestions"][0]["category_ja"] == "簡単にする（S）"


def test_analysis_on_demand_deterministic_without_anthropic(client, monkeypatch):
    """No artifact + no LLM -> timing from DB timestamps, empty suggestions, cached."""
    from app import storage as storage_mod
    from app.routers import manuals as manuals_router
    from app.storage import output_analysis_key

    monkeypatch.setattr(manuals_router, "_HAVE_ANTHROPIC", False)
    manual_id = _make_manual_with_timed_steps(client, duration_sec=30.0)

    r = client.get(f"/api/manuals/{manual_id}/analysis")
    assert r.status_code == 200, r.text
    body = r.json()
    by_no = {s["step_no"]: s for s in body["steps"]}
    assert by_no["1"]["duration_sec"] == 9.0    # 10.0 - 1.0
    assert by_no["2"]["duration_sec"] == 5.0    # 15.0 - 10.0
    assert by_no["3"]["duration_sec"] == 15.0   # 30.0 - 15.0 (video end)
    assert by_no["3"]["is_bottleneck"] is True  # 15s >= 1.25x avg(9.67s)
    assert body["total_cycle_sec"] == 29.0
    assert body["suggestions"] == [] and body["generated_by"] is None
    assert body["total_cost_jpy"] is not None

    # The on-demand result is cached as the artifact for subsequent requests.
    assert storage_mod.get_storage().exists(output_analysis_key(str(manual_id)))


# --------------------------------------------------------------------------
# Translated export (/manuals/{id}/export?lang=...)
# --------------------------------------------------------------------------
def test_export_ja_still_serves_original_pdf(client):
    from app import storage as storage_mod
    from app.storage import output_key

    manual_id, _ = _make_manual_with_video(client)
    storage_mod.get_storage().save_bytes(output_key(str(manual_id), "manual.pdf"), b"%PDF-JA")

    r = client.get(f"/api/manuals/{manual_id}/export", params={"format": "pdf"})
    assert r.status_code == 200
    assert r.content == b"%PDF-JA"


def test_export_translated_serves_cached_artifact(client):
    from app import storage as storage_mod
    from app.storage import output_translated_render_key

    manual_id, _ = _make_manual_with_video(client)
    storage_mod.get_storage().save_bytes(
        output_translated_render_key(str(manual_id), "en", "pdf"), b"%PDF-EN"
    )

    r = client.get(f"/api/manuals/{manual_id}/export", params={"format": "pdf", "lang": "en"})
    assert r.status_code == 200
    assert r.content == b"%PDF-EN"


def test_export_translated_rejects_unknown_lang(client):
    manual_id, _ = _make_manual_with_video(client)
    r = client.get(f"/api/manuals/{manual_id}/export", params={"format": "pdf", "lang": "xx"})
    assert r.status_code == 400


def test_export_translated_202_when_translation_cached_but_render_missing(client, monkeypatch):
    """Cached translation exists, render artifact absent -> enqueue + 202."""
    from app import storage as storage_mod
    from app.storage import output_translation_key
    from app.routers import manuals as manuals_router
    import json as _json

    manual_id = _make_manual_with_sections(client)
    # Pre-seed the translation JSON so no LLM call is needed.
    storage_mod.get_storage().save_bytes(
        output_translation_key(str(manual_id), "en"),
        _json.dumps({"lang": "en", "title": "T", "sections": [], "glossary": []}).encode("utf-8"),
    )
    enqueued = []
    monkeypatch.setattr(
        manuals_router, "enqueue_translated_render",
        lambda mid, lang: enqueued.append((mid, lang)) or "tr:job",
    )

    r = client.get(f"/api/manuals/{manual_id}/export", params={"format": "pdf", "lang": "en"})
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "generating" and body["lang"] == "en" and body["format"] == "pdf"
    assert enqueued == [(str(manual_id), "en")]


def test_export_translated_503_when_translation_needs_llm_but_unavailable(client, monkeypatch):
    """No cached translation + no LLM -> 503 (never a 500)."""
    from app.routers import manuals as manuals_router

    monkeypatch.setattr(manuals_router, "_HAVE_ANTHROPIC", False)
    manual_id = _make_manual_with_sections(client)
    r = client.get(f"/api/manuals/{manual_id}/export", params={"format": "html", "lang": "vi"})
    assert r.status_code == 503, r.text


def test_translation_payload_includes_labels_source():
    """The translator is asked to translate the static UI label set."""
    from app.routers.manuals import _LABEL_SOURCE_JA, _analysis_translatable

    assert _LABEL_SOURCE_JA["op_label"] == "操作:"
    assert "{model}" in _LABEL_SOURCE_JA["disclaimer_body"]
    assert "{rate}" in _LABEL_SOURCE_JA["analysis_note"]
    # analysis extraction keeps only translatable text
    a = {"steps": [{"step_no": "1", "title": "置く", "duration_sec": 9.0}],
         "suggestions": [{"title": "治具", "proposal": "使う", "category_ja": "標準化",
                          "difficulty_ja": "すぐ", "rationale": "", "caution": None,
                          "expected_effect": None, "kind": "quality"}]}
    out = _analysis_translatable(a)
    assert out["steps"] == [{"title": "置く"}]
    assert out["suggestions"][0]["title"] == "治具"
    assert "duration_sec" not in out["steps"][0]  # numbers excluded
    assert _analysis_translatable(None) is None
    assert _analysis_translatable({"steps": []}) is None


# ==========================================================================
# 物流ABC 見積もりエンジン（/api/ops/*）
# ==========================================================================


def test_center_crud(client):
    cid = _make_center(client, name="千葉TC", rate=1400)
    r = client.get(f"/api/ops/centers/{cid}")
    assert r.status_code == 200
    assert r.json()["name"] == "千葉TC"
    assert r.json()["hourly_rate_jpy"] == 1400
    assert any(c["id"] == cid for c in client.get("/api/ops/centers").json())
    assert client.get(f"/api/ops/centers/{uuid.uuid4()}").status_code == 404


def test_activity_std_time_derived_from_net_and_strain(client):
    cid = _make_center(client)
    # net 100s, strain normal → allowance 0.20 → std 120
    r = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "梱包", "code": "PACK", "net_sec": 100, "strain": "normal"})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["allowance_pct"] == 0.20
    assert a["std_sec"] == 120.0
    # heavy strain → allowance 0.28
    r2 = client.post(f"/api/ops/centers/{cid}/activities",
                     json={"name": "積替", "code": "PICK-PALLET", "net_sec": 100, "strain": "heavy"})
    assert r2.json()["allowance_pct"] == 0.28
    assert r2.json()["std_sec"] == 128.0
    lst = client.get(f"/api/ops/centers/{cid}/activities").json()
    assert len(lst) == 2


def test_activity_patch_recomputes_std(client):
    cid = _make_center(client)
    aid = client.post(f"/api/ops/centers/{cid}/activities",
                      json={"name": "検品", "net_sec": 50, "strain": "normal"}).json()["id"]
    r = client.patch(f"/api/ops/activities/{aid}", json={"net_sec": 200})
    assert r.status_code == 200
    assert r.json()["std_sec"] == 240.0  # 200 × 1.20


def test_charge_rate_loads_indirect_on_labor(client):
    cid = _make_center(client, rate=1000)
    for kind, amt in [("labor", 100000), ("space", 50000), ("overhead", 30000)]:
        client.post(f"/api/ops/centers/{cid}/cost-pools",
                    json={"kind": kind, "name": kind, "amount_jpy": amt})
    r = client.get(f"/api/ops/centers/{cid}/charge-rate")
    assert r.status_code == 200
    body = r.json()
    assert body["overhead_ratio"] == 0.8
    assert body["full_rate_jpy"] == 1800.0


def test_quote_end_to_end(client):
    cid = _make_center(client, rate=1000)
    # フルコスト時間単価 1800 円/時 になるよう費目を設定
    for kind, amt in [("labor", 100000), ("overhead", 80000)]:
        client.post(f"/api/ops/centers/{cid}/cost-pools",
                    json={"kind": kind, "name": kind, "amount_jpy": amt})
    # 120秒の PACK → 1800×120/3600 = 60円/回、80秒の WRAP → 40円/回
    client.post(f"/api/ops/centers/{cid}/activities",
                json={"name": "梱包", "code": "PACK", "std_sec": 120})
    client.post(f"/api/ops/centers/{cid}/activities",
                json={"name": "ラッピング", "code": "WRAP", "std_sec": 80})
    r = client.post(f"/api/ops/centers/{cid}/quotes", json={
        "customer": "西村商店",
        "pack_mix": {"piece": 1.0},   # PICK-PIECE は未登録 → missing に入る
        "wrap": True,
        "pack": True,
        "monthly_qty": 1000,
        "storage_units": 10, "storage_unit_price_jpy": 5000,
        "shipping_jpy_per_unit": 300,
        "sga_pct": 0.10, "margin_pct": 0.15,
        "cargo_value_per_unit_jpy": 10000,
    })
    assert r.status_code == 201, r.text
    q = r.json()
    # PACK 60 + WRAP 40 = 100（PICK-PIECE は未登録なので除外）
    assert q["work_cost_per_unit_jpy"] == 100.0
    assert q["storage_per_unit_jpy"] == 50.0
    assert q["shipping_per_unit_jpy"] == 300.0
    assert q["per_unit_cost_jpy"] == 450.0
    assert q["per_unit_price_jpy"] == 562.5
    assert q["total_jpy"] == 562500.0
    assert q["cost_ratio_ok"] is True
    assert "PICK-PIECE" in q["missing_codes"]
    labels = {l["label"] for l in q["lines"]}
    assert labels == {"梱包", "ラッピング"}
    # 永続化された見積もりを取得（派生内訳が再構成される）
    got = client.get(f"/api/ops/quotes/{q['id']}")
    assert got.status_code == 200
    assert got.json()["per_unit_price_jpy"] == 562.5
    assert got.json()["work_cost_per_unit_jpy"] == 100.0
    assert len(client.get(f"/api/ops/centers/{cid}/quotes").json()) == 1


def test_seed_activity_from_manual(client):
    cid = _make_center(client)
    manual_id = _make_manual_with_timed_steps(client, duration_sec=30.0)
    r = client.post(f"/api/ops/centers/{cid}/activities/from-manual/{manual_id}")
    assert r.status_code == 201, r.text
    a = r.json()
    # net = 動画長30 − 最初の開始1.0 = 29、std = 29×1.20 = 34.8
    assert a["net_sec"] == 29.0
    assert a["std_sec"] == 34.8
    assert a["source_manual_id"] == str(manual_id)
    assert a["name"] == "包装作業"


def test_seed_from_manual_404(client):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/activities/from-manual/{uuid.uuid4()}")
    assert r.status_code == 404


# --------------------------------------------------------------------------
# ④ WMS連携（AI柔軟マッピング）/api/ops/*/wms-imports
# --------------------------------------------------------------------------
def test_wms_import_heuristic_mapping_and_workload(client):
    import app.routers.ops as ops_router
    monkeypatch_have = getattr(ops_router, "_HAVE_ANTHROPIC", False)
    ops_router._HAVE_ANTHROPIC = False  # ヒューリスティック経路を明示
    try:
        cid = _make_center(client)
        # PACK を標準時間120sで登録（workload に反映される）
        client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "梱包", "code": "PACK", "std_sec": 120})
        csv = (
            "伝票番号,出荷日,商品コード,商品名,数量,荷姿,備考\n"
            "D001,20260716,J1,お茶,10,ケース,ラッピング\n"
            "D001,20260716,J2,水,24,バラ,チラシ2枚封入\n"
            "D002,20260716,J1,お茶,2,パレット,\n"
        ).encode("utf-8")
        r = client.post(f"/api/ops/centers/{cid}/wms-imports",
                        files={"file": ("ship.csv", csv, "text/csv")})
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["mapped_by"] == "heuristic"
        assert body["mapping"]["qty"] == "数量"
        assert body["mapping"]["uom"] == "荷姿"
        assert body["mapping"]["item_code"] == "商品コード"
        assert body["row_count"] == 3
        # PACK が全数量(10+24+2=36)回 → 120×36 = 4320秒
        s = body["summary"]
        assert s["total_sec"] == 4320.0
        assert "PICK-CASE" in s["missing_codes"]     # PICK-CASE 等は未登録→除外
        # ABC: J2(24) が J1(12) より上位
        codes = [row["item_code"] for row in body["abc"]]
        assert codes[0] == "J2"
        assert len(body["preview"]) == 3
        assert body["preview"][0]["uom"] == "CS"
        assert body["preview"][0]["wrap_flag"] is True
        # 取得・一覧
        got = client.get(f"/api/ops/wms-imports/{body['id']}")
        assert got.status_code == 200
        assert got.json()["row_count"] == 3
        assert len(client.get(f"/api/ops/centers/{cid}/wms-imports").json()) == 1
    finally:
        ops_router._HAVE_ANTHROPIC = monkeypatch_have


def test_wms_import_rejects_unparseable(client):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/wms-imports",
                    files={"file": ("empty.csv", b"", "text/csv")})
    assert r.status_code == 400


# --------------------------------------------------------------------------
# ⑤ スロッティング最適化 /api/ops/*/slotting
# --------------------------------------------------------------------------


def test_location_crud_and_slotting(client):
    cid = _make_center(client)
    # 近い棚(io=1) と 遠い棚(io=10)
    l1 = client.post(f"/api/ops/centers/{cid}/locations",
                     json={"code": "A-01", "io_distance": 1}).json()
    client.post(f"/api/ops/centers/{cid}/locations",
                json={"code": "Z-99", "io_distance": 10})
    assert len(client.get(f"/api/ops/centers/{cid}/locations").json()) == 2

    # 出荷実績を投入（J2=24 が J1=12 より高頻度）
    _import_wms_sample(client, cid)

    r = client.post(f"/api/ops/centers/{cid}/slotting", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    place = {p["item_code"]: p for p in body["placements"]}
    assert place["J2"]["io_distance"] == 1     # 高頻度 J2 を出荷口近くへ
    assert place["J1"]["io_distance"] == 10
    # 最適 24×1+12×10=144、素朴(コード順) 12×1+24×10=252
    assert body["travel_optimized"] == 144.0
    assert body["travel_baseline"] == 252.0
    assert body["reduction_pct"] == round((252 - 144) / 252, 4)


def test_slotting_requires_locations(client):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/slotting", json={})
    assert r.status_code == 400


def test_slotting_requires_shipment_data(client):
    cid = _make_center(client)
    client.post(f"/api/ops/centers/{cid}/locations", json={"code": "A-01", "io_distance": 1})
    r = client.post(f"/api/ops/centers/{cid}/slotting", json={})
    assert r.status_code == 400


def test_center_delete_cascades(client):
    cid = _make_center(client)
    client.post(f"/api/ops/centers/{cid}/activities", json={"name": "梱包", "code": "PACK", "std_sec": 120})
    client.post(f"/api/ops/centers/{cid}/locations", json={"code": "A-01", "io_distance": 1})
    assert client.delete(f"/api/ops/centers/{cid}").status_code == 204
    assert client.get(f"/api/ops/centers/{cid}").status_code == 404
    # 配下も消える（親センター404なので活動一覧も404）
    assert client.get(f"/api/ops/centers/{cid}/activities").status_code == 404


# --------------------------------------------------------------------------
# ⑤フロア / ⑦ヒートマップ / ⑧ルート / ⑨ダッシュボード
# --------------------------------------------------------------------------
def test_floor_layout_recomputes_io_distance(client):
    cid = _make_center(client)
    l1 = client.post(f"/api/ops/centers/{cid}/locations", json={"code": "A-01"}).json()
    r = client.put(f"/api/ops/centers/{cid}/floor", json={
        "io_x": 0, "io_y": 0,
        "locations": [{"id": l1["id"], "x": 3, "y": 4}],
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["io_x"] == 0 and body["io_y"] == 0
    loc = [x for x in body["locations"] if x["id"] == l1["id"]][0]
    assert loc["x"] == 3 and loc["y"] == 4
    assert loc["io_distance"] == 5.0   # hypot(3,4)
    # 取得でも同じ
    got = client.get(f"/api/ops/centers/{cid}/floor").json()
    assert got["io_x"] == 0


def test_heatmap_returns_location_frequency(client):
    cid = _make_center(client)
    client.post(f"/api/ops/centers/{cid}/locations", json={"code": "A-01", "io_distance": 1})
    client.post(f"/api/ops/centers/{cid}/locations", json={"code": "Z-99", "io_distance": 10})
    _import_wms_sample(client, cid)  # J2=24, J1=12
    r = client.get(f"/api/ops/centers/{cid}/heatmap")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["max_frequency"] == 24.0
    assert len(body["cells"]) == 2


def test_route_optimize_endpoint(client):
    r = client.post("/api/ops/route-optimize", json={
        "stops": [
            {"name": "デポ", "lat": 35.0, "lng": 139.0},
            {"name": "A", "lat": 35.1, "lng": 139.1},
            {"name": "B", "lat": 35.2, "lng": 139.0},
        ],
        "vehicles": 1, "speed_kmph": 30,
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["stop_count"] == 2
    assert body["total_distance_km"] > 0
    assert body["routes"][0]["stops"][0]["name"] == "デポ"


def test_dashboard_aggregates_wms(client):
    cid = _make_center(client)
    client.post(f"/api/ops/centers/{cid}/activities", json={"name": "梱包", "code": "PACK", "std_sec": 120})
    _import_wms_sample(client, cid)
    r = client.get(f"/api/ops/centers/{cid}/dashboard")
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["days"]) == 1
    assert body["days"][0]["date"] == "2026-07-16"
    assert body["days"][0]["qty"] == 36.0   # 10+24+2


def test_route_distance_source_haversine_without_key(client):
    r = client.post("/api/ops/route-optimize", json={
        "stops": [{"name": "D", "lat": 35.0, "lng": 139.0}, {"name": "A", "lat": 35.1, "lng": 139.1}],
    })
    assert r.status_code == 200
    assert r.json()["distance_source"] == "haversine"


def test_revenue_put_and_cost_ratio(client):
    cid = _make_center(client)
    client.post(f"/api/ops/centers/{cid}/activities", json={"name": "梱包", "code": "PACK", "std_sec": 120})
    _import_wms_sample(client, cid)  # 2026-07-16, qty 36, cost = 120*36/3600*1200 = 1440
    put = client.put(f"/api/ops/centers/{cid}/revenue", json={"rows": [{"date": "2026-07-16", "amount_jpy": 4000}]})
    assert put.status_code == 200
    assert put.json()[0]["amount_jpy"] == 4000
    r = client.get(f"/api/ops/centers/{cid}/dashboard")
    day = r.json()["days"][0]
    assert day["revenue_jpy"] == 4000
    assert day["cost_ratio"] == round(1440 / 4000, 4)   # 0.36
    assert r.json()["avg_cost_ratio"] == 0.36
    # upsert（同日を更新）
    client.put(f"/api/ops/centers/{cid}/revenue", json={"rows": [{"date": "2026-07-16", "amount_jpy": 8000}]})
    assert len(client.get(f"/api/ops/centers/{cid}/revenue").json()) == 1
