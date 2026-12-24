"""Job creation, status, and SSE progress endpoints.

ログイン必須化：作成・やり直しは作る人（と管理者）だけ。状態・エラー・進み具合は
ジョブを作った会社の人だけ（他社・会社の無いジョブは 404）。進み具合（EventSource）は
ヘッダーを付けられないので、?access_token= で受ける（auth._bearer が GET に限り読む）。
"""
from __future__ import annotations

import asyncio
import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from sse_starlette.sse import EventSourceResponse

from .. import platform_core as pc
from .. import ownership
from ..auth import require_role, require_user
from .. import db as db_mod
from ..db import AppUser, Job, Manual, Video, get_db
from ..queue import enqueue_pipeline
from ..schemas import JobCreate, JobCreateResponse, JobErrorOut, JobOut
from ..storage import error_report_key, get_storage

router = APIRouter(prefix="/jobs", tags=["jobs"])

# Terminal job states.
_TERMINAL = {"done", "failed"}


def _owned_job(db, job_id: uuid.UUID, user: AppUser) -> Job:
    job = db.get(Job, job_id)
    if job is None or not ownership.same_tenant(ownership.tenant_of_job(job), user):
        raise HTTPException(status_code=404, detail="job not found")
    return job


def _manual_id_for(db, job_id) -> "uuid.UUID | None":
    """Resolve the manual created for a job (manuals.job_id), if any."""
    m = db.query(Manual).filter(Manual.job_id == job_id).first()
    return m.id if m is not None else None


@router.post("", response_model=JobCreateResponse, status_code=201)
def create_job(
    body: JobCreate,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role("editor")),
) -> JobCreateResponse:
    video = db.get(Video, body.video_id)
    # 自分の会社がアップロードした動画だけ（他社・会社の印の無い動画は 404）
    if video is None or not ownership.same_tenant(ownership.tenant_of_video(db, video), user):
        raise HTTPException(status_code=404, detail="video not found")
    if video.status != "uploaded":
        raise HTTPException(
            status_code=409,
            detail=f"video not ready (status={video.status}); upload must be complete",
        )

    # 題名・フォルダ・タグ・作業者と、ログインしていれば会社を残す（完成時に引き継ぐ）
    meta = {
        "title": pc.clean_text(body.title, 200),
        "folder_site": pc.clean_text(body.folder_site),
        "folder_process": pc.clean_text(body.folder_process),
        "tags": pc.clean_tags(body.tags or []),
        "worker_name": pc.clean_text(body.worker_name),
        "tenant_id": str(user.tenant_id),
        "created_by": str(user.id),
    }
    meta = {k: v for k, v in meta.items() if v}
    job = Job(video_id=video.id, status="queued", progress_pct=0, meta_json=meta or None)
    db.add(job)
    db.commit()
    db.refresh(job)

    # Enqueue by dotted string name — never import worker code.
    # If the queue (Redis) is unreachable, mark the job failed immediately so it
    # never gets stuck in 'queued' with no worker to pick it up, and signal the
    # client to retry (503) rather than silently succeeding.
    try:
        enqueue_pipeline(str(job.id))
    except Exception as exc:  # noqa: BLE001
        job.status = "failed"
        job.error = f"ジョブの登録に失敗しました（キュー接続不可）: {exc}"[:2000]
        db.add(job)
        db.commit()
        raise HTTPException(status_code=503, detail="queue unavailable; please retry")

    return JobCreateResponse(job_id=job.id)


@router.post("/{job_id}/retry", response_model=JobCreateResponse)
def retry_job(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role("editor")),
) -> JobCreateResponse:
    """失敗したジョブを同じ動画・同じ入力でやり直す（新しいジョブを作る。）。

    同じ会社のジョブだけ（会社の無い古いジョブはやり直せない：会社なし・公開のマニュアルが増えないように）。
    """
    old = _owned_job(db, job_id, user)
    if old.status != "failed":
        raise HTTPException(status_code=409, detail="やり直せるのは失敗したジョブだけです")
    job = Job(video_id=old.video_id, status="queued", progress_pct=0, meta_json=old.meta_json)
    db.add(job)
    db.commit()
    db.refresh(job)
    try:
        if (old.meta_json or {}).get("kind") == "document":
            from .documents import enqueue_document_import

            enqueue_document_import(str(job.id))
        else:
            enqueue_pipeline(str(job.id))
    except Exception as exc:  # noqa: BLE001
        job.status = "failed"
        job.error = f"ジョブの登録に失敗しました（キュー接続不可）: {exc}"[:2000]
        db.commit()
        raise HTTPException(status_code=503, detail="queue unavailable; please retry")
    return JobCreateResponse(job_id=job.id)


@router.get("/{job_id}", response_model=JobOut)
def get_job(
    job_id: uuid.UUID, db: Session = Depends(get_db), user: AppUser = Depends(require_user)
) -> JobOut:
    job = _owned_job(db, job_id, user)
    out = JobOut.model_validate(job)
    out.manual_id = _manual_id_for(db, job.id)
    return out


@router.get("/{job_id}/error", response_model=JobErrorOut)
def get_job_error(
    job_id: uuid.UUID, db: Session = Depends(get_db), user: AppUser = Depends(require_user)
) -> JobErrorOut:
    """Return the failure summary + full diagnostic report for a job.

    ``error`` is the concise one-liner (also on JobOut). ``report`` is the full
    copyable text the worker wrote to storage on failure (stage, traceback,
    context), or null if none exists.
    """
    job = _owned_job(db, job_id, user)
    report = None
    try:
        storage = get_storage()
        key = error_report_key(str(job_id))
        if storage.exists(key):
            with storage.open(key) as fh:
                report = fh.read().decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - report is best-effort; never 500 here
        report = None

    return JobErrorOut(job_id=job.id, status=job.status, error=job.error, report=report)


@router.get("/{job_id}/events")
async def job_events(job_id: uuid.UUID, request: Request, user: AppUser = Depends(require_user)):
    """Server-Sent Events stream of job progress.

    Polls the jobs row and emits an event whenever status/progress/stage_detail
    changes. Closes the stream once the job reaches a terminal state. Uses its
    own short-lived sessions so it never holds a connection across polls.
    """
    with db_mod.SessionLocal() as db:  # 流し始める前に、同じ会社のジョブかを確かめる（他社は 404）
        _owned_job(db, job_id, user)

    async def event_generator():
        last_signature = None
        while True:
            if await request.is_disconnected():
                break

            with db_mod.SessionLocal() as db:
                job = db.get(Job, job_id)
                if job is None:
                    yield {"event": "error", "data": json.dumps({"detail": "job not found"})}
                    break

                # Resolve manual_id once the manual exists so the web can
                # navigate on completion (manuals.job_id == job.id).
                manual_id = _manual_id_for(db, job.id)
                payload = {
                    "id": str(job.id),
                    "status": job.status,
                    "progress_pct": job.progress_pct,
                    "stage_detail": job.stage_detail,
                    "error": job.error,
                    "manual_id": str(manual_id) if manual_id else None,
                }
                signature = (job.status, job.progress_pct, job.stage_detail, str(manual_id))
                status = job.status

            if signature != last_signature:
                last_signature = signature
                yield {"event": "progress", "data": json.dumps(payload, ensure_ascii=False)}

            if status in _TERMINAL:
                yield {"event": "done", "data": json.dumps(payload, ensure_ascii=False)}
                break

            await asyncio.sleep(1.0)

    return EventSourceResponse(event_generator())
