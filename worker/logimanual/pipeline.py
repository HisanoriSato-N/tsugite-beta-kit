"""End-to-end pipeline orchestration: run_pipeline(job_id).

Stages 1–8, persisting rows (manuals/sections/steps/frames/annotations/glossary)
and updating jobs.status / progress_pct / stage_detail at each stage.

Stage → jobs.status mapping (CONVENTIONS.md):
    queued → extracting → transcribing → structuring → annotating
           → verifying → rendering → done | failed
"""
from __future__ import annotations

import base64
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from .config import settings
from . import db
from . import errors
from . import storage as storagemod
from .tenant_meta import apply_job_tenant
from .stages import probe as probe_stage
from .stages import keyframes as kf_stage
from .stages import transcribe as transcribe_stage
from .stages import structure as structure_stage
from .stages import quiz as quiz_stage
from .stages import analysis as analysis_stage
from .stages import gaps as gaps_stage
from .stages import review as review_stage
from . import gemini_client
from .claude_call import model_label
from .stages import locate as locate_stage
from .stages import ocr as ocr_stage
from .stages import annotate as annotate_stage
from .stages import semantic_annotate as semantic_stage
from .stages import verify as verify_stage
from .render import render as render_stage

log = logging.getLogger("logimanual.pipeline")

# Bump this whenever worker behavior changes. It is surfaced in jobs.stage_detail
# so you can confirm — without Railway log access — which worker build is
# actually processing a job (e.g. after a redeploy).
PIPELINE_VERSION = "2026.12-gemini-draft"


# --------------------------------------------------------------------------- #
# Job status helpers
# --------------------------------------------------------------------------- #
def _set_status(session, job, status: str, pct: int, detail: str) -> None:
    job.status = status
    job.progress_pct = pct
    job.stage_detail = detail
    session.add(job)
    session.commit()
    log.info("job %s -> %s (%d%%) %s", job.id, status, pct, detail)


def _png_bytes_for_frame(storage, key: str) -> bytes:
    return storage.get_bytes(key)


def _persist_captions_best_effort(storage, manual_id: str, segments) -> None:
    """Save captions.json from the transcription segments. Never raises.

    Keeps only well-formed segments ({start, end, text}); mirrors the rendering
    convention that bonus artifacts must not fail the job.
    """
    import json

    try:
        clean: List[Dict] = []
        for s in segments or []:
            if not isinstance(s, dict):
                continue
            text = (s.get("text") or "").strip()
            if not text:
                continue
            try:
                start = float(s.get("start") or 0.0)
                end = float(s.get("end") or 0.0)
            except (TypeError, ValueError):
                continue
            clean.append({"start": start, "end": end, "text": text})
        payload = json.dumps({"segments": clean}, ensure_ascii=False).encode("utf-8")
        storage.save_bytes(
            storagemod.output_captions_key(manual_id),
            payload,
            content_type="application/json",
        )
    except Exception:  # noqa: BLE001 - captions are a bonus artifact
        log.warning("failed to persist captions for manual %s", manual_id, exc_info=True)


def _persist_gaps_best_effort(storage, manual_id: str, structured, step_records, ai_label=None):
    """抜けていそうな工程を gaps.json に残す。無くても空で残す。失敗しても作成は止めない。"""
    import json

    try:
        steps = [{"step_no": r["step"].step_no, "title": r["step"].title} for r in step_records]
        gaps = gaps_stage.build_gaps(getattr(structured, "missing_steps", None), steps)
        if ai_label:
            gaps["ai_label"] = ai_label
        storage.save_bytes(
            storagemod.output_gaps_key(manual_id),
            json.dumps(gaps, ensure_ascii=False).encode("utf-8"),
            content_type="application/json",
        )
        return gaps
    except Exception:  # noqa: BLE001 - 付属データ
        log.warning("failed to persist gaps for manual %s", manual_id, exc_info=True)
        return None


def _review_draft(structured, transcript, frames, draft_client, anthropic_client) -> Optional[str]:
    """Gemini が下書きしたときだけ、Claude が点検する。戻り値は作った AI の表示名（Claude だけなら None）。

    点検が動かなくても作成は止めない。代わりに、点検できていないことを抜けの知らせの枠に出す。
    """
    if "emit_manual" not in getattr(draft_client, "wrote", ()):
        return None
    drafted = f"{draft_client.model}（下書き）"
    try:
        fixed = review_stage.review_manual(structured, transcript, frames, anthropic_client)
        log.info("review: %d 件直しました", fixed)
        return f"{drafted}・{model_label(settings.anthropic_model)}（点検）"
    except Exception:  # noqa: BLE001 - 点検できないことは画面に出す
        log.warning("最後の点検ができませんでした", exc_info=True)
        structured.missing_steps = [dict(review_stage.NOT_REVIEWED), *structured.missing_steps]
        return f"{drafted}・点検なし"


def _persist_quiz_best_effort(storage, anthropic_client, manual_id: str, structured) -> None:
    """Generate + save quiz.json from the structured manual. Never raises."""
    import json

    if anthropic_client is None:
        return
    try:
        quiz = quiz_stage.generate_quiz(structured, client=anthropic_client, model=settings.anthropic_model)
        if not quiz.get("questions"):
            return
        payload = json.dumps(quiz, ensure_ascii=False).encode("utf-8")
        storage.save_bytes(
            storagemod.output_quiz_key(manual_id),
            payload,
            content_type="application/json",
        )
    except Exception:  # noqa: BLE001 - quiz is a bonus artifact
        log.warning("failed to generate/persist quiz for manual %s", manual_id, exc_info=True)


def _persist_analysis_best_effort(
    storage, anthropic_client, manual_id: str, structured, step_records, video
):
    """Build + save work_analysis.json. Never raises; returns the dict or None.

    The timing part is deterministic (video timestamps); the 時短 suggestions
    need the LLM and degrade to an empty list without one. Mirrors the
    captions/quiz convention: bonus artifacts must not fail the job.
    """
    import json

    try:
        steps = []
        for rec in step_records or []:
            st = rec.get("step")
            if st is None:
                continue
            steps.append(
                {
                    "step_no": st.step_no,
                    "title": st.title,
                    "timestamp_sec": st.timestamp_sec,
                    "is_critical": bool(st.is_critical),
                }
            )
        analysis = analysis_stage.build_analysis(
            steps,
            getattr(video, "duration_sec", None),
            structured=structured,
            client=anthropic_client,
            model=settings.anthropic_model,
            hourly_rate_jpy=settings.hourly_rate_jpy,
        )
        if not analysis or not analysis.get("steps"):
            return None
        storage.save_bytes(
            storagemod.output_analysis_key(manual_id),
            json.dumps(analysis, ensure_ascii=False).encode("utf-8"),
            content_type="application/json",
        )
        return analysis
    except Exception:  # noqa: BLE001 - analysis is a bonus artifact
        log.warning("failed to build/persist work analysis for manual %s", manual_id, exc_info=True)
        return None


# --------------------------------------------------------------------------- #
# Main entrypoint
# --------------------------------------------------------------------------- #
def run_pipeline(job_id: str) -> str:
    """Run the full pipeline for a job. Returns the created manual_id.

    Raises on fatal error after marking jobs.status='failed'.
    """
    storage = storagemod.get_storage()
    anthropic_client = None
    if structure_stage._HAVE_ANTHROPIC:  # shared client for structure+verify
        import anthropic  # type: ignore

        anthropic_client = anthropic.Anthropic(api_key=settings.anthropic_api_key)

    with db.session_scope() as session:
        job = session.get(db.Job, job_id)
        if job is None:
            raise ValueError(f"job {job_id} not found")
        video = session.get(db.Video, job.video_id)
        if video is None:
            raise ValueError(f"video for job {job_id} not found")

        # The stage that was running == the last committed job.status before the
        # failure (each stage commits its status at entry). Capture it now while
        # the in-memory instance is still valid.
        failed_stage = getattr(job, "status", None)
        video_id = str(getattr(video, "id", "")) or None
        try:
            return _run(session, storage, anthropic_client, job, video)
        except Exception as exc:  # noqa: BLE001 - record and re-raise
            log.exception("pipeline failed for job %s", job_id)
            # Roll back any partial/dirty state from the failed stage so the
            # status='failed' write commits cleanly and the job never gets
            # stuck in a non-terminal status. Re-fetch the job in case the
            # rollback expired/detached the in-memory instance.
            try:
                session.rollback()
            except Exception:  # pragma: no cover - defensive
                pass

            # Prefer the freshly-committed status (the running stage) over the
            # pre-run snapshot in case a later stage advanced it.
            try:
                refetched = session.get(db.Job, job_id)
            except Exception:  # pragma: no cover - defensive
                refetched = None
            stage = (refetched.status if refetched is not None else None) or failed_stage

            # Build + persist a full failure report (best-effort; never masks
            # the original error).
            hint = errors.friendly_hint(stage, exc)
            try:
                report = errors.build_report(
                    job_id,
                    stage,
                    exc,
                    video_id=video_id,
                    context={"stage": stage, "worker_version": PIPELINE_VERSION},
                )
                storage.save_bytes(
                    storagemod.error_report_key(job_id),
                    report.encode("utf-8"),
                    content_type="text/plain; charset=utf-8",
                )
            except Exception:  # pragma: no cover - reporting must not raise
                log.exception("failed to write error report for job %s", job_id)

            try:
                job = refetched or session.get(db.Job, job_id) or job
                job.status = "failed"
                job.error = errors.concise_error(stage, exc, hint)
                session.add(job)
                session.commit()
            except Exception:  # pragma: no cover - last-resort terminal write
                log.exception("failed to mark job %s as failed", job_id)
                try:
                    session.rollback()
                except Exception:
                    pass
            raise


def _run(session, storage, anthropic_client, job, video) -> str:
    job_id = str(job.id)

    # ---- Stage 1: extracting (probe + keyframes) ----
    # Surface the worker build version so the running image is verifiable from
    # the progress screen alone (no Railway log access needed).
    _set_status(session, job, "extracting", 5, f"動画を解析中 (worker {PIPELINE_VERSION})")

    # Pull the source video to a local path for ffmpeg/whisper.
    src_key = video.storage_key
    local_video = _localize(storage, src_key)
    # Remove the localized temp copy (S3/R2 only) once the job ends, so a
    # long-lived worker doesn't accumulate multi-GB temp files across jobs.
    is_temp_video = not isinstance(storage, storagemod.LocalStorage)
    try:
        return _run_stages(session, storage, anthropic_client, job, video, local_video)
    finally:
        if is_temp_video:
            try:
                os.remove(local_video)
            except OSError:
                pass


def _run_stages(session, storage, anthropic_client, job, video, local_video) -> str:
    job_id = str(job.id)

    info = probe_stage.probe(local_video)
    video.duration_sec = info.duration_sec
    video.width = info.width
    video.height = info.height
    video.fps = info.fps
    session.add(video)
    session.commit()

    # Motion-aware sampling: measure the video's activity curve once
    # (deterministic, tiny decode) so fast work gets a denser frame supply and
    # frames land where the action is. Empty profile -> uniform-grid fallback.
    motion = kf_stage.motion_profile(local_video, duration_sec=info.duration_sec)
    tempo = kf_stage.tempo_multiplier(motion)
    keyframes = kf_stage.extract_keyframes(
        local_video, info.duration_sec, tempo=tempo, motion=motion
    )
    _set_status(
        session, job, "extracting", 20,
        f"キーフレーム {len(keyframes)} 件抽出（動作テンポ x{tempo}）",
    )

    # ---- Stage 2: transcribing ----
    _set_status(session, job, "transcribing", 30, "音声を文字起こし中")
    try:
        segments = transcribe_stage.transcribe(local_video)
    except Exception as exc:  # transcription is best-effort
        log.warning("transcription failed (%s); continuing without transcript", exc)
        segments = []
    transcript = transcribe_stage.transcript_text(segments)

    # ---- Stage 3: structuring ----
    _set_status(session, job, "structuring", 45, "手順を構造化中（LLM）")
    frame_refs = [
        structure_stage.FrameRef(timestamp_sec=k.timestamp_sec, png_bytes=_encode_png(k.image))
        for k in keyframes
    ]
    draft_client = gemini_client.draft_client(anthropic_client)
    structured = structure_stage.structure_manual(
        transcript, frame_refs, client=draft_client,
        duration_sec=info.duration_sec, tempo=tempo,
        language=transcribe_stage.spoken_language(segments),
    )
    ai_label = _review_draft(structured, transcript, frame_refs, draft_client, anthropic_client)

    manual = db.Manual(
        job_id=job.id,
        title=structured.title,
        doc_number=structured.doc_number,
        manual_type=structured.manual_type,
    )
    session.add(manual)
    session.flush()  # assign manual.id
    manual_id = str(manual.id)
    # 会社のジョブなら、行を作ったその場で会社・下書きを入れる（下の commit で同時に見える）。
    # 会社の情報が無いジョブ（昔の共有 URL のもの）は今までどおり何も変えない。
    apply_job_tenant(session, job, manual.id)

    # Persist glossary (skip malformed/None entries defensively)
    for g in structured.glossary or []:
        if not isinstance(g, dict):
            continue
        session.add(
            db.GlossaryTerm(manual_id=manual.id, term=g.get("term", ""), definition=g.get("definition", ""))
        )

    # Persist sections/steps/frames; collect step objects for annotation.
    step_records: List[Dict] = []
    for s_idx, sec in enumerate(structured.sections or []):
        if not isinstance(sec, dict):
            continue
        section = db.ManualSection(
            manual_id=manual.id,
            order_idx=s_idx,
            kind=sec.get("kind"),
            title=sec.get("title", ""),
            body_md=sec.get("body_md"),
        )
        session.add(section)
        session.flush()
        # NOTE: dict.get("steps", []) returns None when the LLM emits
        # "steps": null for non-step sections (overview/safety/glossary), which
        # would crash enumerate(). Use "or []" and skip non-dict step entries.
        for st_idx, st in enumerate(sec.get("steps") or []):
            if not isinstance(st, dict):
                continue
            step = db.ManualStep(
                section_id=section.id,
                order_idx=st_idx,
                step_no=st.get("step_no"),
                title=st.get("title", ""),
                # domain structure_instruction.md uses "description_md"; the
                # inline fallback schema uses "description". Accept either.
                description_md=st.get("description_md") or st.get("description"),
                timestamp_sec=st.get("timestamp_sec"),
                is_critical=bool(st.get("is_critical")),
                safety_warning=st.get("safety_warning"),
                # domain prompt uses "op_box_md"; inline uses "op_box".
                op_box_md=st.get("op_box_md") or st.get("op_box"),
            )
            session.add(step)
            session.flush()
            step_records.append(
                {
                    "step": step,
                    "targets": _normalize_targets(st.get("annotation_targets")),
                    "annotations": st.get("annotations") or [],
                    "is_critical": bool(st.get("is_critical")),
                }
            )
    session.commit()

    # Persist transcription captions as a storage artifact (best-effort). The
    # manual_id only exists after structuring, so we persist here using the
    # already-captured `segments`. A failure here must never fail the job.
    _persist_captions_best_effort(storage, manual_id, segments)

    gaps = _persist_gaps_best_effort(storage, manual_id, structured, step_records, ai_label)

    # ---- Stage 4 & 5: annotating (OCR coordinates + circle markers) ----
    _set_status(session, job, "annotating", 60, "注釈（赤丸番号）を描画中")
    _annotate_steps(
        session, storage, job_id, keyframes, step_records, local_video,
        client=draft_client, duration_sec=info.duration_sec,
    )
    session.commit()

    # ---- Stage 6: verifying ----
    _set_status(session, job, "verifying", 80, "注釈を視覚検証中")
    log_lines = _verify_steps(session, storage, anthropic_client, step_records)
    if log_lines:
        storage.save_bytes(
            storagemod.output_verification_log_key(manual_id),
            ("\n".join(log_lines) + "\n").encode("utf-8"),
            content_type="text/plain",
        )

    # ---- Work analysis (time/cost + AI 時短提案) — bonus artifact ----
    # Runs BEFORE rendering so the PDF/MD exports include the analysis section.
    # Best-effort like captions/quiz: a failure here must never fail the job.
    _set_status(session, job, "verifying", 85, "作業時間・時短改善を分析中")
    analysis = _persist_analysis_best_effort(
        storage, draft_client, manual_id, structured, step_records, video
    )

    # ---- Stage 7/8: rendering ----
    # The manual itself lives in the DB and is fully viewable on the web
    # (GET /manuals/{id}) regardless of the MD/HTML/PDF export artifacts. So
    # rendering is a *bonus* — a render failure must never fail the whole job
    # and leave the user with nothing. Persist what we can, log the rest, and
    # always reach 'done'.
    _set_status(session, job, "rendering", 90, "マニュアルを生成中（MD/HTML/PDF）")
    job = _render_best_effort(session, storage, job, manual, manual_id, analysis, gaps)

    # Auto-generate a comprehension quiz artifact (best-effort, like rendering).
    _persist_quiz_best_effort(storage, draft_client, manual_id, structured)

    _set_status(session, job, "done", 100, "完了")
    return manual_id


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _localize(storage, key: str) -> str:
    """Return a local filesystem path for a storage key (download if S3)."""
    if isinstance(storage, storagemod.LocalStorage):
        return storage.local_path(key)
    suffix = Path(key).suffix or ".mp4"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    tmp.close()
    # Stream to disk (no full-object buffering) so multi-GB sources don't OOM.
    # If the download raises (missing object / network drop), remove the
    # just-created temp file before propagating so it doesn't leak — _localize
    # is called before the caller's try/finally cleanup is in scope.
    try:
        storage.download_file(key, tmp.name)
    except Exception:
        try:
            os.remove(tmp.name)
        except OSError:
            pass
        raise
    return tmp.name


def _encode_png(image) -> bytes:
    import cv2  # type: ignore

    ok, buf = cv2.imencode(".png", image)
    if not ok:
        raise RuntimeError("failed to encode frame to PNG")
    return buf.tobytes()


def _data_uri(storage, key: str) -> str:
    """Read an image from storage and return a base64 ``data:`` URI.

    Falls back to ``storage.url(key)`` if the bytes can't be read, so rendering
    never hard-fails on a missing object.
    """
    try:
        raw = storage.get_bytes(key)
        b64 = base64.standard_b64encode(raw).decode("ascii")
        return f"data:image/png;base64,{b64}"
    except Exception:  # pragma: no cover - defensive
        return storage.url(key)


def _normalize_targets(raw) -> List[Dict]:
    """Normalize annotation_targets to ``[{"label": str, "kind": str}, ...]``.

    Handles both schema shapes:
      - domain structure_instruction.md: list of objects
        ``{"marker_no", "target_label", "kind"}``
      - inline fallback schema: list of plain strings (kind defaults to "marker")
    """
    out: List[Dict] = []
    for item in raw or []:
        if isinstance(item, dict):
            label = item.get("target_label") or item.get("label") or ""
            kind = item.get("kind") or "marker"
        else:
            label = str(item)
            kind = "marker"
        if label:
            out.append({"label": label, "kind": kind})
    return out


def _nearest_keyframe(keyframes, ts: Optional[float]):
    if not keyframes:
        return None
    if ts is None:
        return keyframes[0]
    return min(keyframes, key=lambda k: abs(k.timestamp_sec - ts))


def _build_elements(rec, step) -> List[Dict]:
    """Semantic element list for a step, ensuring a step_number always exists.

    Starts from the LLM-provided semantic ``annotations``; prepends a
    ``step_number`` if the LLM omitted one; appends a red ★ safety callout when
    the step carries a ``safety_warning`` (so the hazard stays visible).
    """
    elements: List[Dict] = [dict(e) for e in (rec.get("annotations") or []) if isinstance(e, dict)]

    has_step_number = any(e.get("type") == "step_number" for e in elements)
    if not has_step_number:
        elements.insert(
            0,
            {"type": "step_number", "number": str(step.step_no or ""), "position": "top_left"},
        )

    if step.safety_warning:
        elements.append(
            {
                "type": "callout",
                "text": f"★ {step.safety_warning}",
                "position": "bottom_center",
                "color": [220, 30, 30],
            }
        )
    return elements


def _step_number_element(elements: List[Dict]) -> Optional[Dict]:
    for e in elements:
        if e.get("type") == "step_number":
            return e
    return None


_POINTER_TYPES = ("arrow", "highlight_circle")
_STEP_SPAN_MAX_SEC = 12.0
_FIRST_SHOT = 0.4                       # まず動作の途中（手順の時間の4割の所）で撮る
_RETRY_BACK_SEC = (5.0, 2.0)            # 合わないときに見比べる所：AI の時刻は遅れることがあるので、少し前と
_RETRY_SHOTS = (0.1, 0.7, 0.95)         # 手順の時間の中


def _step_spans(step_records, duration_sec) -> List[Optional[float]]:
    """各手順が、次の手順まで何秒続くか（時刻の無い手順は None）。"""
    times = sorted({float(r["step"].timestamp_sec) for r in step_records if r["step"].timestamp_sec is not None})
    end = float(duration_sec) if duration_sec else None
    spans: List[Optional[float]] = []
    for r in step_records:
        ts = r["step"].timestamp_sec
        if ts is None:
            spans.append(None)
            continue
        after = next((t for t in times if t > float(ts)), end)
        span = (after - float(ts)) if after is not None else 2.0
        spans.append(min(_STEP_SPAN_MAX_SEC, max(0.0, span)))
    return spans


def _shoot(local_video, sec: float):
    try:
        return kf_stage.extract_sharpest_at(local_video, sec, window_sec=0.2, step_sec=0.1)
    except Exception as exc:  # noqa: BLE001 - best-effort
        log.warning("frame extract failed at %.1fs: %s", sec, exc)
        return None


def _choose_frame(client, step, fallback, span, local_video):
    """手順に合う写真と、対象の範囲を決める。戻り値は (写真, Location か None)。

    手順の時刻は動作の始まりなので、そのままだと前の場面が写りやすい。まず動作の途中の1枚で
    確かめ、場面が違うときだけ、その手順の時間の中と少し前の写真を並べて選び直す。
    AI に聞けなかったときは None（丸・矢印は付けない）。
    """
    def ask(frames):
        images = [(_encode_png(k.image), k.image.shape[1], k.image.shape[0]) for k in frames]
        return locate_stage.locate(images, step.title or "", step.description_md or "", client)

    first = fallback
    if span is not None:
        first = _shoot(local_video, float(step.timestamp_sec) + span * _FIRST_SHOT) or fallback
    try:
        found = ask([first])
        if found.image_no is not None or not span:
            return first, found
        start = float(step.timestamp_sec)
        times = [start - back for back in _RETRY_BACK_SEC if start >= back] + [start + span * at for at in _RETRY_SHOTS]
        others = [_shoot(local_video, t) for t in times]
        others = [k for k in others if k is not None]
        if others:
            found = ask(others)
            if found.image_no is not None:
                return others[found.image_no], found
        return first, found
    except Exception as exc:  # noqa: BLE001 - 丸が無くても手順は使える
        log.warning("locate failed for step %s: %s", step.step_no, exc)
        return first, None


def _place_pointers(elements: List[Dict], location) -> List[Dict]:
    """丸・矢印を、写真で確かめた範囲に合わせる。範囲が無ければ外す。"""
    box = location.box if location is not None else None
    out: List[Dict] = []
    pointed = False
    for e in elements:
        if e.get("type") in _POINTER_TYPES:
            if box is None or pointed:  # 確かめた対象は1つなので、丸・矢印も1つだけ
                continue
            pointed = True
            e = {**e, "box": list(box)}
        out.append(e)
    if location is not None and location.image_no is None:
        out.append(
            {"type": "callout", "text": "参考画像（この作業の場面は写っていません）",
             "position": "bottom_center", "color": [90, 90, 90]}
        )
    return out


def _annotate_steps(
    session, storage, job_id, keyframes, step_records, local_video, client=None, duration_sec=None
) -> None:
    spans = _step_spans(step_records, duration_sec)
    for rec, span in zip(step_records, spans):
        step = rec["step"]

        # ---- Per-step best-scene selection (Manus reference) ----
        kf = None
        if step.timestamp_sec is not None:
            try:
                kf = kf_stage.extract_sharpest_at(
                    local_video, float(step.timestamp_sec), window_sec=0.5, step_sec=0.1
                )
            except Exception as exc:  # noqa: BLE001 - best-effort
                log.warning("best-scene extract failed for step %s: %s", step.step_no, exc)
                kf = None
        if kf is None:
            kf = _nearest_keyframe(keyframes, step.timestamp_sec)
        if kf is None:
            continue

        semantic = rec.get("annotations") or []
        location = None
        if semantic and client is not None:
            kf, location = _choose_frame(client, step, kf, span, local_video)
            rec["location"] = location

        raw_png = _encode_png(kf.image)
        raw_key = storagemod.frame_raw_key(job_id, str(step.id))
        storage.save_bytes(raw_key, raw_png, content_type="image/png")

        h, w = kf.image.shape[:2]
        frame = db.Frame(
            step_id=step.id,
            timestamp_sec=kf.timestamp_sec,
            storage_key_raw=raw_key,
            sharpness_score=kf.sharpness_score,
            width=w,
            height=h,
        )
        session.add(frame)
        session.flush()

        if semantic:
            # ---- Semantic renderer path (reference approach) ----
            elements = _build_elements(rec, step)
            if client is not None:
                elements = _place_pointers(elements, location)
            annotated = semantic_stage.render_semantic_ndarray(kf.image, elements)

            # Persist a single 'marker' row for the step_number anchor (richness
            # of callouts/arrows lives in the annotated PNG, no new DB kinds).
            sn = _step_number_element(elements)
            if sn is not None:
                from .stages.semantic_annotate import resolve_point

                px, py = resolve_point(sn.get("position") or "top_left", w, h)
                session.add(
                    db.Annotation(
                        frame_id=frame.id,
                        marker_no=int(step.step_no) if str(step.step_no or "").isdigit() else None,
                        target_label=str(sn.get("number") or step.step_no or ""),
                        x=px,
                        y=py,
                        source="llm",
                        kind="marker",
                        verified=bool(location is not None and location.box),
                    )
                )
        else:
            # ---- OCR fallback ONLY when no semantic annotations but targets exist ----
            try:
                ocr_results = ocr_stage.run_ocr(kf.image)
            except Exception as exc:  # noqa: BLE001
                log.warning("OCR failed for step %s: %s", step.step_no, exc)
                ocr_results = []

            markers: List[annotate_stage.MarkerSpec] = []
            for i, target in enumerate(rec["targets"], start=1):
                label = target["label"]
                kind = target.get("kind", "marker")
                bbox = ocr_stage.match_target(label, ocr_results)
                source = "ocr"
                if bbox is None:
                    bbox = (w // 2 - 30, h // 2 - 15, w // 2 + 30, h // 2 + 15)
                    source = "llm"
                mc = annotate_stage.marker_center(bbox, w, h)
                if kind == "marker":
                    markers.append(annotate_stage.MarkerSpec(number=i, bbox=bbox))
                session.add(
                    db.Annotation(
                        frame_id=frame.id,
                        marker_no=i,
                        target_label=label,
                        x=mc[0],
                        y=mc[1],
                        bbox_x1=bbox[0],
                        bbox_y1=bbox[1],
                        bbox_x2=bbox[2],
                        bbox_y2=bbox[3],
                        source=source,
                        kind=kind,
                    )
                )

            dangers = []
            if step.safety_warning:
                dangers.append(annotate_stage.DangerSpec(bbox=(0, 0, w, min(60, h))))
            annotated = annotate_stage.annotate_image(raw_png, markers, dangers=dangers)

        ann_key = storagemod.frame_annotated_key(job_id, str(step.id))
        storage.save_bytes(ann_key, annotated, content_type="image/png")
        frame.storage_key_annotated = ann_key
        session.add(frame)
        # stash for verify/render
        rec["frame"] = frame
        rec["annotated_png"] = annotated


def _verify_steps(session, storage, anthropic_client, step_records) -> List[str]:
    lines: List[str] = []
    if anthropic_client is None:
        return lines
    for rec in step_records:
        frame = rec.get("frame")
        annotated = rec.get("annotated_png")
        if frame is None or annotated is None:
            continue
        if "location" in rec:  # 場所は描く前に写真で確かめてある。もう一度は聞かない
            loc = rec["location"]
            result = verify_stage.VerificationResult(
                passed=bool(loc is not None and loc.image_no is not None),
                issues=[] if loc is not None and loc.image_no is not None
                else [{"problem": "scene_not_found" if loc is not None else "locate_failed"}],
            )
            lines.append(verify_stage.format_log_entry(rec["step"].step_no or "", result))
            continue
        annotations = (
            session.query(db.Annotation).filter(db.Annotation.frame_id == frame.id).all()
        )
        markers_meta = [
            {"marker_no": a.marker_no, "target_label": a.target_label} for a in annotations
        ]
        try:
            result = verify_stage.verify_frame(annotated, markers_meta, client=anthropic_client)
        except Exception as exc:  # verification is best-effort
            log.warning("verify failed for step %s: %s", rec["step"].step_no, exc)
            continue
        if result.passed:
            for a in annotations:
                a.verified = True
                session.add(a)
        lines.append(verify_stage.format_log_entry(rec["step"].step_no or "", result))
    session.commit()
    return lines


def _render_best_effort(session, storage, job, manual, manual_id, analysis=None, gaps=None):
    """Render export artifacts (MD/HTML/PDF) without ever failing the job.

    The manual content lives in the DB and is fully viewable on the web
    (GET /manuals/{id}) regardless of these artifacts, so a render failure must
    not strand the user with a "failed" job. Persist what we can, log + record a
    diagnostic for the rest, and return a live Job instance for the caller's
    terminal 'done' write. Never raises.
    """
    job_id = str(getattr(job, "id", "") or manual.job_id)
    try:
        _render(session, storage, manual, manual_id, analysis=analysis, gaps=gaps)
        return job
    except Exception as exc:  # noqa: BLE001 - export artifacts are non-critical
        log.exception(
            "rendering failed for manual %s; manual remains viewable on the web", manual_id
        )
        # Clear any failed-query state so the terminal 'done' write commits.
        try:
            session.rollback()
        except Exception:  # pragma: no cover - defensive
            pass
        # Best-effort diagnostic so the export failure is still inspectable via
        # GET /jobs/{id}/error, even though the job itself succeeds.
        try:
            report = errors.build_report(
                job_id,
                "rendering",
                exc,
                context={"note": "export artifacts only; manual viewable on web"},
            )
            storage.save_bytes(
                storagemod.error_report_key(job_id),
                report.encode("utf-8"),
                content_type="text/plain; charset=utf-8",
            )
        except Exception:  # pragma: no cover - reporting must not raise
            pass
        # Re-fetch the job since rollback may have expired the instance.
        try:
            return session.get(db.Job, job_id) or job
        except Exception:  # pragma: no cover - defensive
            return job


def _render(session, storage, manual, manual_id, analysis=None, gaps=None) -> None:
    sections_out: List[Dict] = []
    for section in manual.sections:
        steps_out = []
        for step in section.steps:
            frame_url = None
            for fr in step.frames:
                key = fr.storage_key_annotated or fr.storage_key_raw
                if key:
                    # Embed as a data URI so the exported PDF / standalone HTML are
                    # self-contained regardless of storage backend (WeasyPrint then
                    # needs no base_url, and S3 keys don't leak into the artifact).
                    frame_url = _data_uri(storage, key)
                    break
            steps_out.append(
                {
                    "step_no": step.step_no,
                    "title": step.title,
                    "description_md": step.description_md,
                    "timestamp_sec": step.timestamp_sec,
                    "youtube_url": step.youtube_url,
                    "is_critical": step.is_critical,
                    "safety_warning": step.safety_warning,
                    "op_box_md": step.op_box_md,
                    "frame_url": frame_url,
                }
            )
        sections_out.append(
            {
                "kind": section.kind,
                "title": section.title,
                "body_md": section.body_md,
                "steps": steps_out,
            }
        )

    glossary_out = [{"term": g.term, "definition": g.definition} for g in manual.glossary]
    inputs = render_stage.RenderInputs(
        manual={
            "title": manual.title,
            "doc_number": manual.doc_number,
            "manual_type": manual.manual_type,
            "language": manual.language,
            "version": manual.version,
        },
        sections=sections_out,
        glossary=glossary_out,
        analysis=analysis,
        gaps=gaps_stage.open_items(gaps),
        ai_label=(gaps or {}).get("ai_label"),
    )
    # Pass the public web base URL so render_all generates the QR code pointing
    # at the hosted web manual ({web_base_url}/manuals/{manual_id}).
    render_stage.render_all(
        manual_id, inputs, storage=storage, web_base_url=settings.web_base_url
    )
