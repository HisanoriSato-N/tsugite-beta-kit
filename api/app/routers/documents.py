"""文書（PDF・Word・Excel・PowerPoint）からマニュアルを作る — 受け付けと確認画面の API。

流れ:
  1. POST /documents/import  ファイルを受け取り、すぐ分かる問題（形式・大きさ・壊れ・パスワード）を断る
     → 文書を保存し、ジョブを作って worker（logimanual.tasks.import_document）に積む
  2. 進み具合は今の /jobs/{id}（と /jobs/{id}/events）で見る
  3. 完成したマニュアルは今の manuals と同じ形（一覧・検索・版・対話で直す・公開）。
     会社のマニュアルは「下書き」から始まる（今のアップロードと同じ）
  4. GET /manuals/{id}/source  元の文書のページ（PDF はページの画像）と、手順ごとの元のページ・要確認の印
"""
from __future__ import annotations

import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from .. import platform_core as pc
from ..auth import require_role
from ..db import AppUser, Job, Video, get_db
from ..queue import enqueue_document_import
from ..storage import get_storage
from .library import load_editable, load_readable

from sqlalchemy.orm import Session

router = APIRouter(tags=["documents"])

DOC_FORMATS = {
    "pdf": "PDF",
    "docx": "Word",
    "xlsx": "Excel",
    "pptx": "PowerPoint",
}
OLD_FORMATS = {"doc": "Word", "xls": "Excel", "ppt": "PowerPoint"}
DEFAULT_MAX_DOC_BYTES = 30 * 1024 * 1024  # 30MB

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # 古い Office・パスワード付きの Office
ZIP_MAGIC = b"PK\x03\x04"


def max_doc_bytes() -> int:
    import os

    try:
        return int(os.getenv("MAX_DOC_BYTES", str(DEFAULT_MAX_DOC_BYTES)))
    except ValueError:
        return DEFAULT_MAX_DOC_BYTES


def document_key(video_id: str, ext: str) -> str:
    return f"documents/{video_id}/source.{ext}"


class ImportOut(BaseModel):
    job_id: uuid.UUID
    format: str
    filename: str


def check_document(filename: str, data: bytes) -> str:
    """すぐ分かる問題を、分かる言葉で断る。問題が無ければ拡張子（pdf など）を返す。"""
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "").lower()
    if ext in OLD_FORMATS:
        raise HTTPException(
            status_code=415,
            detail=(f"古い形式の{OLD_FORMATS[ext]}（.{ext}）は読めません。"
                    f"{OLD_FORMATS[ext]}で開き、「名前を付けて保存」で .{ext}x の形にしてからお試しください。"),
        )
    if ext not in DOC_FORMATS:
        raise HTTPException(
            status_code=415,
            detail="読めるのは PDF・Word（.docx）・Excel（.xlsx）・PowerPoint（.pptx）です。",
        )
    if not data:
        raise HTTPException(status_code=422, detail="ファイルが空です。")
    limit = max_doc_bytes()
    if len(data) > limit:
        raise HTTPException(
            status_code=413,
            detail=f"ファイルが大きすぎます（上限 {limit // (1024 * 1024)}MB）。ページを分けてからお試しください。",
        )
    if ext == "pdf":
        if not data.lstrip()[:5].startswith(b"%PDF"):
            raise HTTPException(status_code=422, detail="PDF として読めません。ファイルが壊れていないか確かめてください。")
        # 細かい確かめ（パスワード・ページ数・文字の有無）は worker で行う
    else:
        if data[:8] == OLE_MAGIC:
            raise HTTPException(
                status_code=422,
                detail="パスワードが付いているか、古い形式のファイルです。パスワードを外して保存し直してからお試しください。",
            )
        if data[:4] != ZIP_MAGIC:
            raise HTTPException(
                status_code=422,
                detail=f"{DOC_FORMATS[ext]}のファイルとして読めません。ファイルが壊れていないか確かめてください。",
            )
    return ext


@router.post("/documents/import", response_model=ImportOut, status_code=201)
async def import_document(
    file: UploadFile = File(...),
    title: Optional[str] = Form(default=None),
    folder_site: Optional[str] = Form(default=None),
    folder_process: Optional[str] = Form(default=None),
    tags: Optional[str] = Form(default=None),
    worker_name: Optional[str] = Form(default=None),
    ocr: bool = Form(default=True),  # 画像だけのページも文字を読み取る（費用0円の OCR。既定は読む）
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role("editor", "reviewer")),
) -> ImportOut:
    """文書を受け取り、マニュアル作りを worker に頼む（作る人・確認する人・管理者）。"""
    limit = max_doc_bytes()
    data = await file.read(limit + 1)
    filename = (file.filename or "document").replace("/", "_").replace("\\", "_")[-200:]
    ext = check_document(filename, data)

    video_id = uuid.uuid4()
    key = document_key(str(video_id), ext)
    get_storage().save_bytes(key, data)
    video = Video(id=video_id, filename=filename, storage_key=key, size_bytes=len(data), status="uploaded")
    db.add(video)
    meta = {
        "kind": "document",
        "format": ext,
        "title": pc.clean_text(title, 200),
        "folder_site": pc.clean_text(folder_site),
        "folder_process": pc.clean_text(folder_process),
        "tags": pc.clean_tags(tags or []),
        "worker_name": pc.clean_text(worker_name),
        "tenant_id": str(user.tenant_id),
        "created_by": str(user.id),
    }
    meta = {k: v for k, v in meta.items() if v}
    if not ocr:
        meta["ocr"] = False
    job = Job(video_id=video_id, status="queued", progress_pct=0,
              stage_detail="文書を受け付けました", meta_json=meta)
    db.add(job)
    db.commit()
    db.refresh(job)
    try:
        enqueue_document_import(str(job.id))
    except Exception as exc:  # noqa: BLE001
        job.status = "failed"
        job.error = f"ジョブの登録に失敗しました（キュー接続不可）: {exc}"[:2000]
        db.commit()
        raise HTTPException(status_code=503, detail="今は受け付けられません。少し待ってからお試しください。")
    return ImportOut(job_id=job.id, format=DOC_FORMATS[ext], filename=filename)


# --------------------------------------------------------------------------
# 確認画面：元のページと手順を並べる
# --------------------------------------------------------------------------
class SourcePage(BaseModel):
    no: int
    label: str
    image_url: Optional[str] = None
    text: Optional[str] = None


class SourceStep(BaseModel):
    step_id: str
    pages: List[int] = []
    needs_review: bool = False
    note: Optional[str] = None
    reviewed_by: Optional[str] = None  # 「要確認」を外した人


class SourceOut(BaseModel):
    manual_id: str
    source_kind: str
    filename: Optional[str] = None
    format: Optional[str] = None
    structured_by: Optional[str] = None  # ai / rule（AI を使わない切り出し）
    pages: List[SourcePage] = []
    steps: List[SourceStep] = []
    warnings: List[str] = []


@router.get("/manuals/{manual_id}/source", response_model=SourceOut)
def manual_source(
    manual_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(require_role("editor", "reviewer")),
) -> SourceOut:
    manual = load_readable(db, manual_id, user)
    if manual.tenant_id != user.tenant_id:
        raise HTTPException(status_code=404, detail="manual not found")
    meta = manual.source_meta or {}
    storage = get_storage()
    pages: list[SourcePage] = []
    for p in meta.get("pages") or []:
        url = None
        if p.get("image_key"):
            try:
                url = storage.url(p["image_key"])
            except Exception:  # noqa: BLE001
                url = None
        pages.append(SourcePage(no=int(p.get("no") or 0), label=str(p.get("label") or ""),
                                image_url=url, text=(p.get("text") or None)))
    steps = [
        SourceStep(step_id=str(sid), pages=[int(x) for x in (v.get("pages") or [])],
                   needs_review=bool(v.get("needs_review")), note=v.get("note"),
                   reviewed_by=v.get("reviewed_by"))
        for sid, v in (meta.get("steps") or {}).items()
    ]
    return SourceOut(
        manual_id=str(manual.id), source_kind=manual.source_kind or "video",
        filename=meta.get("filename"), format=meta.get("format"), structured_by=meta.get("structured_by"),
        pages=pages, steps=steps, warnings=[str(w) for w in meta.get("warnings") or []],
    )


# --------------------------------------------------------------------------
# 「要確認」の印を外す・付け直す（確認した人が押す）
# --------------------------------------------------------------------------
class ReviewMarkIn(BaseModel):
    needs_review: bool


@router.patch("/manuals/{manual_id}/source/steps/{step_id}", response_model=SourceStep)
def mark_source_step(
    manual_id: uuid.UUID,
    step_id: str,
    body: ReviewMarkIn,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_role("editor", "reviewer")),
) -> SourceStep:
    """手順の「要確認」を外す（確かめた）／付け直す。直す権限のある、同じ会社の人だけ。"""
    from sqlalchemy.orm.attributes import flag_modified

    manual = load_readable(db, manual_id, user)
    if manual.tenant_id != user.tenant_id:  # 他社のものは、あることも知らせない
        raise HTTPException(status_code=404, detail="manual not found")
    load_editable(db, manual_id, user)
    meta = dict(manual.source_meta or {})
    steps = dict(meta.get("steps") or {})
    if step_id not in steps:
        raise HTTPException(status_code=404, detail="この手順は文書から作ったものではありません")
    entry = dict(steps[step_id] or {})
    entry["needs_review"] = bool(body.needs_review)
    entry["reviewed_by"] = None if body.needs_review else user.display_name
    steps[step_id] = entry
    meta["steps"] = steps
    manual.source_meta = meta
    flag_modified(manual, "source_meta")
    db.commit()
    return SourceStep(step_id=step_id, pages=[int(x) for x in (entry.get("pages") or [])],
                      needs_review=entry["needs_review"], note=entry.get("note"),
                      reviewed_by=entry.get("reviewed_by"))
