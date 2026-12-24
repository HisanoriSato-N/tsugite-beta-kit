"""文書からマニュアルを作る worker の仕事。RQ の入口は logimanual.tasks.import_document。

段（jobs.status は今の動画と同じ値を使う。新しい値は足さない）:
  extracting  10〜40%  文書を読む（ページごとに進み具合を出す）
  structuring 45%      手順に分ける（AI。使えなければ決まりで）
  annotating  65%      写真・図を手順に付けて保存する
  rendering   90%      PDF・Markdown・HTML を作る（今の書き出しの仕組み）
  done        100%

作ったマニュアルは今の manuals と同じ形。会社・題名・フォルダ・タグは、api が読むときに
ジョブの meta_json から引き継ぐ（今のアップロードと同じ。会社のマニュアルは「下書き」から）。
文書から作った印（source_kind='document'）と元の文書の情報（source_meta）は、
動画の流れの ORM を変えないよう、ここだけで UPDATE する。
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import uuid
from typing import Any, Dict, Optional

from sqlalchemy import text

from .. import db
from .. import storage as storagemod
from ..config import settings
from ..tenant_meta import apply_job_tenant, job_meta  # noqa: F401  （job_meta は試験からも使う）
from .extract import Doc, DocImportError, extract
from .structure import structure

log = logging.getLogger("logimanual.docimport")

IMPORT_VERSION = "2026.12-doc-import-1"


def image_key(video_id: str, image_id: str) -> str:
    return f"documents/{video_id}/images/{image_id}.png"


def page_key(video_id: str, page_no: int) -> str:
    return f"documents/{video_id}/pages/{page_no}.png"


def _set(session, job, status: str, pct: int, detail: str) -> None:
    job.status = status
    job.progress_pct = pct
    job.stage_detail = detail
    session.add(job)
    session.commit()


def doc_model() -> str:
    return os.getenv("DOC_IMPORT_MODEL", "") or settings.anthropic_model


def _client():
    if not settings.anthropic_api_key:
        return None
    try:
        import anthropic  # type: ignore

        return anthropic.Anthropic(api_key=settings.anthropic_api_key)
    except Exception:  # noqa: BLE001
        log.warning("anthropic client unavailable", exc_info=True)
        return None


def mark_ocr_review(plan: Dict[str, Any], doc: Doc) -> int:
    """画像から読み取ったページ（OCR）から作った手順は、AI の確からしさに関係なく必ず「要確認」にする。"""
    if not doc.ocr_pages:
        return 0
    n = 0
    for sec in plan.get("sections") or []:
        for st in sec.get("steps") or []:
            pages = [p for p in (st.get("pages") or []) if p in doc.ocr_pages]
            if not pages:
                continue
            lows = sum(doc.ocr_pages[p]["low"] for p in pages)
            msg = (f"画像から読み取った文字です（{'・'.join(str(p) for p in pages)} ページ）。"
                   + (f"読み取りに自信の無い所が {lows} か所あります。" if lows else "")
                   + "読み違いが無いか確かめてください。")
            st["needs_review"] = True
            st["note"] = (f"{st['note']} / {msg}" if st.get("note") else msg)
            n += 1
    return n


def persist(session, storage, job, video, doc: Doc, plan: Dict[str, Any]) -> str:
    """手順・画像・用語を DB に書き、元の文書の情報を付ける。manual_id を返す。"""
    vid = str(video.id)
    images = {im.id: im for im in doc.images}
    pages_meta = []
    for p in doc.pages:
        key = None
        if p.image:
            key = page_key(vid, p.no)
            storage.save_bytes(key, p.image, content_type="image/png")
        pages_meta.append({"no": p.no, "label": p.label, "image_key": key, "text": p.text[:6000]})

    manual = db.Manual(job_id=job.id, title=plan["title"], manual_type="fieldwork", language="ja")
    session.add(manual)
    session.flush()
    steps_meta: Dict[str, Any] = {}
    n = 0
    for s_idx, sec in enumerate(plan["sections"]):
        section = db.ManualSection(manual_id=manual.id, order_idx=s_idx,
                                   kind="steps" if sec["steps"] else "overview", title=sec["title"],
                                   body_md=sec.get("body") or None)
        session.add(section)
        session.flush()
        for st_idx, st in enumerate(sec["steps"]):
            n += 1
            step = db.ManualStep(
                section_id=section.id, order_idx=st_idx, step_no=str(n), title=st["title"],
                description_md=st["description"] or None, is_critical=st["is_critical"],
                safety_warning=st["safety_warning"] or None, op_box_md=st["op_box"] or None,
                timestamp_sec=None,
            )
            session.add(step)
            session.flush()
            for iid in st["image_ids"]:
                im = images.get(iid)
                if im is None:
                    continue
                key = image_key(vid, iid)
                storage.save_bytes(key, im.data, content_type="image/png")
                session.add(db.Frame(step_id=step.id, timestamp_sec=0.0, storage_key_raw=key,
                                     width=im.width, height=im.height))
            steps_meta[str(step.id)] = {
                "pages": st["pages"], "needs_review": st["needs_review"], "note": st["note"] or None,
                "images": st["image_ids"],
            }
    for g in plan.get("glossary") or []:
        session.add(db.GlossaryTerm(manual_id=manual.id, term=g["term"], definition=g["definition"]))
    session.flush()

    warnings = list(doc.warnings) + list(plan.get("warnings") or [])
    if plan.get("unused_images"):
        warnings.append(f"手順に付けなかった画像が {len(plan['unused_images'])} 枚あります（ロゴなど）。")
    source_meta = {
        "filename": doc.filename, "format": doc.format, "page_count": len(doc.pages),
        "structured_by": plan.get("structured_by"), "model": plan.get("model"),
        "usage": plan.get("usage"), "pages": pages_meta, "steps": steps_meta,
        "unused_images": plan.get("unused_images") or [], "warnings": warnings,
        "ocr": {str(k): v for k, v in (doc.ocr_pages or {}).items()} or None,
        "version": IMPORT_VERSION,
    }
    payload = json.dumps(source_meta, ensure_ascii=False)
    pg = session.get_bind().dialect.name == "postgresql"
    mid = str(manual.id) if pg else manual.id.hex
    cast_json = (lambda p: f"CAST(:{p} AS JSONB)") if pg else (lambda p: f":{p}")
    where = "WHERE id = CAST(:id AS UUID)" if pg else "WHERE id = :id"
    session.execute(text(f"UPDATE manuals SET source_kind = 'document', source_meta = {cast_json('m')} {where}"),
                    {"m": payload, "id": mid})
    # 会社のジョブから作ったものは、ここで会社・下書き・フォルダ・タグまで入れる（tenant_meta 参照）
    apply_job_tenant(session, job, manual.id)
    session.commit()
    return str(manual.id)


def run_import(session, storage, job, video, client=None, model: Optional[str] = None) -> str:
    meta = job_meta(session, job)
    fmt = (meta.get("format") or video.filename.rsplit(".", 1)[-1]).lower()
    _set(session, job, "extracting", 10, f"文書を読んでいます（{video.filename}）")
    with tempfile.TemporaryDirectory(prefix="docimport-") as tmp:
        local = os.path.join(tmp, f"source.{fmt}")
        storage.download_file(video.storage_key, local)

        def progress(i: int, n: int) -> None:
            pct = 10 + int(30 * i / max(n, 1))
            if pct != job.progress_pct:
                _set(session, job, "extracting", pct, f"文書を読んでいます（{i}/{n}）")

        # 画像だけのページは、費用0円の OCR で文字を読み取る（画面の「画像だけのページも読み取る」。既定は読む）
        doc = extract(local, fmt, video.filename, progress, ocr=meta.get("ocr", True) is not False)
    _set(session, job, "structuring", 45,
         f"手順に分けています（{len(doc.pages)} ページ・画像 {len(doc.images)} 枚）")
    plan = structure(doc, client=client, model=model, title_hint=meta.get("title"))
    plan["model"] = model if plan.get("structured_by") == "ai" else None
    mark_ocr_review(plan, doc)
    _set(session, job, "annotating", 65, "写真・図を手順に付けています")
    manual_id = persist(session, storage, job, video, doc, plan)
    _set(session, job, "rendering", 90, "PDF・HTML を作っています")
    try:
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload

        from ..pipeline import _render_best_effort

        manual = session.execute(
            select(db.Manual).where(db.Manual.id == manual_id).options(
                selectinload(db.Manual.sections).selectinload(db.ManualSection.steps)
                .selectinload(db.ManualStep.frames),
                selectinload(db.Manual.glossary),
            )
        ).scalar_one()
        job = _render_best_effort(session, storage, job, manual, manual_id) or job
    except Exception:  # noqa: BLE001 - 書き出しは無くても画面で見られる
        log.warning("render after import failed for %s", manual_id, exc_info=True)
        session.rollback()
        job = session.get(db.Job, job.id) or job
    steps = sum(len(s["steps"]) for s in plan["sections"])
    review = sum(1 for s in plan["sections"] for st in s["steps"] if st["needs_review"])
    by = "AI" if plan.get("structured_by") == "ai" else "決まり（AI なし）"
    _set(session, job, "done", 100,
         f"できました：手順 {steps} 個（要確認 {review}）・{by}で切り出し。元の文書と並べて確かめてください")
    return manual_id


def import_document(job_id: str) -> str:
    import uuid

    job_id = uuid.UUID(str(job_id))
    storage = storagemod.get_storage()
    client = _client()
    model = doc_model() if client is not None else None
    with db.session_scope() as session:
        job = session.get(db.Job, job_id)
        if job is None:
            raise ValueError(f"job {job_id} not found")
        video = session.get(db.Video, job.video_id)
        if video is None:
            raise ValueError(f"document for job {job_id} not found")
        try:
            return run_import(session, storage, job, video, client=client, model=model)
        except Exception as exc:  # noqa: BLE001 - 失敗を記録して返す
            try:
                session.rollback()
            except Exception:  # pragma: no cover
                pass
            job = session.get(db.Job, job_id) or job
            job.status = "failed"
            if isinstance(exc, DocImportError):
                job.error = exc.message
            else:
                log.exception("document import failed for job %s", job_id)
                job.error = f"文書から作れませんでした（{type(exc).__name__}）。時間をおいてやり直すか、担当者にお知らせください。"
            session.add(job)
            session.commit()
            if isinstance(exc, DocImportError):
                return ""
            raise
