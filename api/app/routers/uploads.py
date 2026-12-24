"""Chunked / resumable upload endpoints.

Flow:
  1. POST /api/uploads/init      -> creates videos row (status='uploading'),
                                    creates a project if none supplied,
                                    returns {upload_id, video_id}.
  2. PUT  /api/uploads/{id}/chunk?index=  -> stages a raw-body chunk part.
  3. POST /api/uploads/{id}/complete       -> assembles parts into the source
                                    object at videos/{video_id}/source.<ext>,
                                    records size, sets status='uploaded'.

The upload_id encodes the video_id so chunk/complete need no extra lookup
table: ``upload_id = "up_" + video_id_hex``. Parts are staged on the local
filesystem keyed by upload_id and streamed into storage on completion, so
multi-GB sources never sit fully in memory.

ログイン必須化：4つの入口とも、ログインした作る人（と管理者）だけ。
アップロードは始めた会社の人だけが続けられる（会社の判定はサーバー側。ownership.py）。
"""
from __future__ import annotations

import os
import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from .. import ownership
from ..auth import require_role
from ..config import settings
from ..db import AppUser, Project, Video, get_db
from ..schemas import (
    ChunkResponse,
    PresignPartResponse,
    UploadCompleteRequest,
    UploadCompleteResponse,
    UploadInitRequest,
    UploadInitResponse,
)
from ..storage import get_staging, get_storage, video_source_key

router = APIRouter(prefix="/uploads", tags=["uploads"])

_UPLOAD_PREFIX = "up_"


def _upload_id_for(video_id: uuid.UUID) -> str:
    return f"{_UPLOAD_PREFIX}{video_id.hex}"


def _video_id_from_upload(upload_id: str) -> uuid.UUID:
    if not upload_id.startswith(_UPLOAD_PREFIX):
        raise HTTPException(status_code=400, detail="Malformed upload_id")
    try:
        return uuid.UUID(hex=upload_id[len(_UPLOAD_PREFIX):])
    except ValueError:
        raise HTTPException(status_code=400, detail="Malformed upload_id")


def _owned_video(db: Session, upload_id: str, user: AppUser) -> Video:
    """upload_id の動画を、同じ会社のものだけ返す（他社・会社の印の無いものは 404）。"""
    video = db.get(Video, _video_id_from_upload(upload_id))
    if video is None or not ownership.same_tenant(ownership.tenant_of_video(db, video), user):
        raise HTTPException(status_code=404, detail="upload not found")
    return video


def _ext_of(filename: str) -> str:
    return (os.path.splitext(filename)[1] or ".mp4").lstrip(".").lower()


@router.post("/init", response_model=UploadInitResponse)
def init_upload(
    body: UploadInitRequest,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role("editor")),
) -> UploadInitResponse:
    if body.size_bytes > settings.MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds MAX_UPLOAD_BYTES ({settings.MAX_UPLOAD_BYTES})",
        )

    # Resolve or create a project.
    if body.project_id is not None:
        project = db.get(Project, body.project_id)
        # 自分の会社のプロジェクトだけ使える（他社・会社の印の無いものは 404）
        if project is None or not ownership.same_tenant(ownership.tenant_of_project(project), user):
            raise HTTPException(status_code=404, detail="project not found")
    else:
        project = Project(name=ownership.project_name_for(user.tenant_id, body.filename))
        db.add(project)
        db.flush()  # populate project.id

    video = Video(
        project_id=project.id,
        filename=body.filename,
        # Placeholder; finalized at complete once the extension is fixed.
        storage_key="",
        # Use the declared size as-is (the validator guarantees ge=0); a plain
        # `or None` would silently drop a legitimate 0.
        size_bytes=body.size_bytes,
        status="uploading",
    )
    db.add(video)
    db.flush()

    # Record the intended source key now (deterministic from video id + ext).
    video.storage_key = video_source_key(str(video.id), _ext_of(body.filename))
    db.commit()

    # S3/R2: start a multipart upload so the browser can PUT parts directly to
    # object storage via presigned URLs (the API never proxies the body).
    if settings.STORAGE_BACKEND == "s3":
        storage = get_storage()
        s3_upload_id = storage.create_multipart(video.storage_key)
        return UploadInitResponse(
            upload_id=_upload_id_for(video.id),
            video_id=video.id,
            mode="s3_multipart",
            s3_upload_id=s3_upload_id,
            storage_key=video.storage_key,
            part_size=settings.UPLOAD_PART_BYTES,
        )

    return UploadInitResponse(upload_id=_upload_id_for(video.id), video_id=video.id)


@router.get("/{upload_id}/part-url", response_model=PresignPartResponse)
def presign_part(
    upload_id: str,
    s3_upload_id: str = Query(...),
    part_number: int = Query(..., ge=1),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role("editor")),
) -> PresignPartResponse:
    video = _owned_video(db, upload_id, user)
    if video.status != "uploading":
        raise HTTPException(
            status_code=409, detail=f"upload not in progress (status={video.status})"
        )

    # Derive the key server-side from the video row (never trust the client).
    key = video.storage_key or video_source_key(str(video.id), _ext_of(video.filename))
    storage = get_storage()
    url = storage.presign_part(key, s3_upload_id, part_number)
    return PresignPartResponse(part_number=part_number, url=url)


@router.put("/{upload_id}/chunk", response_model=ChunkResponse)
async def put_chunk(
    upload_id: str,
    request: Request,
    index: int = Query(..., ge=0),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role("editor")),
) -> ChunkResponse:
    video = _owned_video(db, upload_id, user)
    if video.status != "uploading":
        raise HTTPException(status_code=409, detail=f"upload not in progress (status={video.status})")

    staging = get_staging()

    # Read the raw request body for this chunk.
    data = await request.body()

    # Enforce the overall cap as parts accumulate.
    projected = staging.total_size(upload_id) + len(data)
    if projected > settings.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Upload exceeds MAX_UPLOAD_BYTES")

    received = staging.write_chunk(upload_id, index, data)
    return ChunkResponse(
        upload_id=upload_id,
        index=index,
        received_bytes=received,
        total_received_bytes=staging.total_size(upload_id),
    )


@router.post("/{upload_id}/complete", response_model=UploadCompleteResponse)
def complete_upload(
    upload_id: str,
    body: UploadCompleteRequest | None = Body(default=None),
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role("editor")),
) -> UploadCompleteResponse:
    video = _owned_video(db, upload_id, user)

    key = video.storage_key or video_source_key(str(video.id), _ext_of(video.filename))
    storage = get_storage()

    # S3/R2 multipart: parts were PUT directly to object storage by the browser.
    # Finalize the multipart upload, then read the object size via head_object.
    if settings.STORAGE_BACKEND == "s3" and body is not None and body.parts:
        if not body.s3_upload_id:
            raise HTTPException(status_code=400, detail="s3_upload_id required")
        s3_parts = [
            {"PartNumber": p.part_number, "ETag": p.etag} for p in body.parts
        ]
        storage.complete_multipart(key, body.s3_upload_id, s3_parts)
        size = storage.size(key)
        if size > settings.MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Upload exceeds MAX_UPLOAD_BYTES")
        video.storage_key = key
        video.size_bytes = size
        video.status = "uploaded"
        db.commit()
        return UploadCompleteResponse(video_id=video.id)

    # Local staged-chunk assembly (default flow, unchanged).
    staging = get_staging()
    parts = staging.list_parts(upload_id)
    if not parts:
        raise HTTPException(status_code=400, detail="no chunks received")

    total = staging.total_size(upload_id)
    if total > settings.MAX_UPLOAD_BYTES:
        staging.cleanup(upload_id)
        raise HTTPException(status_code=413, detail="Upload exceeds MAX_UPLOAD_BYTES")

    written = storage.save_stream(key, staging.iter_parts(upload_id))

    staging.cleanup(upload_id)

    video.storage_key = key
    video.size_bytes = written
    video.status = "uploaded"
    db.commit()

    return UploadCompleteResponse(video_id=video.id)
