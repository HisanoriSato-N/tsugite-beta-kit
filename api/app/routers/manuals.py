"""Manual read (nested JSON), step editing, and artifact export."""
from __future__ import annotations

import io
import json
import logging
import mimetypes
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..claude_call import create_message, model_label
from .. import platform_core as pc
from ..auth import (
    can_edit_manual,
    can_read_manual,
    can_use_ai_for_manual,
    optional_user,
    require_user,
)
from ..config import settings
from ..db import AppUser, Job, Manual, ManualSection, ManualStep, Video, get_db
from ..languages import TRANSLATE_ALLOWLIST, language_name
from ..queue import enqueue_translated_render
from ..schemas import (
    AnalysisOut,
    AnnotationOut,
    CaptionsOut,
    FrameOut,
    GapPatch,
    GapsOut,
    GlossaryTermOut,
    ManualOut,
    ManualVideoOut,
    QuizOut,
    SectionOut,
    StepOut,
    StepPatch,
    TranslationOut,
)
from ..storage import (
    get_storage,
    output_analysis_key,
    output_captions_key,
    output_gaps_key,
    output_key,
    output_quiz_key,
    output_translated_render_key,
    output_translation_key,
)

log = logging.getLogger("logimanual.api.manuals")

router = APIRouter(prefix="/manuals", tags=["manuals"])

# Languages the translate endpoint accepts. "ja" is the source language and is
# served as a passthrough of the original strings (no LLM call).
# 日本語＋20言語（app/languages.py。web/lib/languages.ts と同じ）
_TRANSLATE_ALLOWLIST = TRANSLATE_ALLOWLIST

# Lazy-import guard so the test suite imports this module without the anthropic
# SDK installed; the import happens inside _translate_manual.
try:  # pragma: no cover - import-time probe only
    import anthropic as _anthropic_probe  # type: ignore  # noqa: F401

    _HAVE_ANTHROPIC = True
except Exception:  # pragma: no cover
    _HAVE_ANTHROPIC = False


def _guard_read(db: Session, manual_id: uuid.UUID, user: AppUser | None) -> Manual:
    """マニュアルを読めるか確かめる。読めないときは存在も知らせず 404。"""
    manual = db.get(Manual, manual_id)
    if manual is None:
        raise HTTPException(status_code=404, detail="manual not found")
    pc.adopt_job_meta(db, manual)
    if not can_read_manual(manual, user):
        raise HTTPException(status_code=404, detail="manual not found")
    return manual


def _serialize_manual(manual: Manual, user: AppUser | None = None) -> ManualOut:
    storage = get_storage()
    sections_out: list[SectionOut] = []
    for section in sorted(manual.sections, key=lambda s: s.order_idx):
        steps_out: list[StepOut] = []
        for step in sorted(section.steps, key=lambda s: s.order_idx):
            frames_out: list[FrameOut] = []
            for frame in step.frames:
                fo = FrameOut.model_validate(frame)
                fo.raw_url = storage.url(frame.storage_key_raw) if frame.storage_key_raw else None
                fo.annotated_url = (
                    storage.url(frame.storage_key_annotated)
                    if frame.storage_key_annotated
                    else None
                )
                fo.annotations = [AnnotationOut.model_validate(a) for a in frame.annotations]
                frames_out.append(fo)
            so = StepOut.model_validate(step)
            so.frames = frames_out
            steps_out.append(so)
        sec = SectionOut.model_validate(section)
        sec.steps = steps_out
        sections_out.append(sec)

    out = ManualOut.model_validate(manual)
    out.sections = sections_out
    out.glossary = [GlossaryTermOut.model_validate(g) for g in manual.glossary_terms]
    out.status_label = pc.STATUS_LABEL_JA.get(manual.status, manual.status)
    out.tags = list(manual.tags or [])
    out.has_tenant = manual.tenant_id is not None
    out.can_edit = can_edit_manual(manual, user)
    return out


@router.get("/{manual_id}", response_model=ManualOut)
def get_manual(
    manual_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(optional_user),
) -> ManualOut:
    _guard_read(db, manual_id, user)
    stmt = (
        select(Manual)
        .where(Manual.id == manual_id)
        .options(
            selectinload(Manual.sections)
            .selectinload(ManualSection.steps)
            .selectinload(ManualStep.frames),
            selectinload(Manual.glossary_terms),
        )
    )
    manual = db.execute(stmt).scalar_one_or_none()
    if manual is None:
        raise HTTPException(status_code=404, detail="manual not found")
    return _serialize_manual(manual, user)


@router.get("/{manual_id}/offline/{part}")
def offline_file(
    manual_id: uuid.UUID,
    part: str,
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(optional_user),
):
    """端末に保存する（オフライン再生）ための、そのマニュアルの動画・画像そのもの。

    part は "video"、または "frame-<画像の id>"（注釈つきがあればそれ、無ければ元の画像）。
    読める人だけ（会社の分離はふつうの閲覧と同じ）。保存場所が直接の取り出しを許していなくても、
    ここを通せば画面（ブラウザ）が中身を受け取れる。このマニュアルに属さないものは出さない。
    """
    from fastapi.responses import StreamingResponse

    from ..db import Frame

    manual = _guard_read(db, manual_id, user)
    storage = get_storage()
    if part == "video":
        if (manual.source_kind or "video") == "document":
            raise HTTPException(status_code=404, detail="このマニュアルには動画がありません（文書から作成）")
        job = db.get(Job, manual.job_id)
        video = db.get(Video, job.video_id) if job is not None else None
        if video is None or not storage.exists(video.storage_key):
            raise HTTPException(status_code=404, detail="動画が見つかりません")
        key = video.storage_key
        media = mimetypes.guess_type(video.filename or "")[0] or mimetypes.guess_type(key)[0] or "video/mp4"
    elif part.startswith("frame-"):
        try:
            fid = uuid.UUID(part[len("frame-"):])
        except ValueError:
            raise HTTPException(status_code=404, detail="画像が見つかりません") from None
        frame = db.execute(
            select(Frame)
            .join(ManualStep, Frame.step_id == ManualStep.id)
            .join(ManualSection, ManualStep.section_id == ManualSection.id)
            .where(Frame.id == fid, ManualSection.manual_id == manual.id)
        ).scalar_one_or_none()
        if frame is None:
            raise HTTPException(status_code=404, detail="画像が見つかりません")
        key = frame.storage_key_annotated or frame.storage_key_raw
        if not key or not storage.exists(key):
            raise HTTPException(status_code=404, detail="画像が見つかりません")
        media = mimetypes.guess_type(key)[0] or "image/png"
    else:
        raise HTTPException(status_code=404, detail="not found")

    size = storage.size(key)
    fh = storage.open(key)

    def _iter():
        try:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                yield chunk
        finally:
            fh.close()

    return StreamingResponse(_iter(), media_type=media, headers={
        "Content-Length": str(size), "Cache-Control": "private, no-store",
    })


@router.get("/{manual_id}/video", response_model=ManualVideoOut)
def get_manual_video(
    manual_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(optional_user),
) -> ManualVideoOut:
    """Source-video playback info for the web viewer (URL + dimensions/duration)."""
    manual = _guard_read(db, manual_id, user)
    # 文書から作ったマニュアルには動画が無い（元の文書を動画として返さない）
    if (manual.source_kind or "video") == "document":
        raise HTTPException(status_code=404, detail="このマニュアルには動画がありません（文書から作成）")

    job = db.get(Job, manual.job_id)
    video = db.get(Video, job.video_id) if job is not None else None
    if video is None:
        raise HTTPException(status_code=404, detail="source video not found for manual")

    storage = get_storage()
    url = storage.url(video.storage_key)

    # Guess content type from the filename first, then the storage key.
    content_type = (
        mimetypes.guess_type(video.filename or "")[0]
        or mimetypes.guess_type(video.storage_key or "")[0]
        or "video/mp4"
    )

    return ManualVideoOut(
        url=url,
        content_type=content_type,
        duration_sec=video.duration_sec,
        width=video.width,
        height=video.height,
    )


def _origin_from(value: str | None) -> str:
    """Return ``scheme://netloc`` from a URL/origin string, or '' if not http(s)."""
    if not value:
        return ""
    from urllib.parse import urlparse

    p = urlparse(value)
    if p.scheme in ("http", "https") and p.netloc:
        return f"{p.scheme}://{p.netloc}"
    return ""


@router.get("/{manual_id}/qr.png")
def get_manual_qr(
    manual_id: uuid.UUID,
    request: Request,
    origin: str | None = Query(default=None),
    # O1: 有限で 1日（86400秒）まで。inf だと int(t) で 500、極端に大きいと QR の URL が長くなりすぎる
    t: float | None = Query(default=None, ge=0, le=86400, allow_inf_nan=False),
) -> Response:
    """PNG QR code encoding the hosted web manual URL.

    When ``t`` (seconds) is given, the URL is anchored to that timestamp
    (``?t=<sec>``) so a laminated per-step QR jumps straight to that moment
    in the video (⑩ 時間指定QR).

    Origin resolution order (so the QR works with zero server config):
      1. explicit ``?origin=`` query param (the web viewer passes its own
         ``window.location.origin``) — validated to http(s),
      2. the ``WEB_BASE_URL`` env var (used by server-side/PDF rendering),
      3. the request ``Referer``/``Origin`` header (the embedding page).
    """
    # Server-configured origin wins when set, so a client-supplied ?origin=
    # cannot make the trusted API emit a QR pointing at an arbitrary host. The
    # client origin / Referer are only used as a zero-config fallback when
    # WEB_BASE_URL is unset.
    base = (
        settings.WEB_BASE_URL.rstrip("/")
        or _origin_from(origin)
        or _origin_from(request.headers.get("referer"))
        or _origin_from(request.headers.get("origin"))
    )
    if not base:
        raise HTTPException(status_code=404, detail="web origin not configured (WEB_BASE_URL unset)")

    target_url = f"{base}/manuals/{manual_id}"
    if t is not None:
        target_url += f"?t={int(t)}"

    import qrcode  # local import so the suite can run without it installed

    img = qrcode.make(target_url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.patch("/{manual_id}/steps/{step_id}", response_model=StepOut)
def patch_step(
    manual_id: uuid.UUID,
    step_id: uuid.UUID,
    body: StepPatch,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_user),
) -> StepOut:
    manual = _guard_read(db, manual_id, user)
    if not can_edit_manual(manual, user):
        raise HTTPException(status_code=403, detail="このマニュアルを直す権限がありません")
    step = db.get(ManualStep, step_id)
    if step is None:
        raise HTTPException(status_code=404, detail="step not found")

    # Ensure the step actually belongs to this manual.
    if step.section is None or step.section.manual_id != manual_id:
        raise HTTPException(status_code=404, detail="step does not belong to manual")

    data = body.model_dump(exclude_unset=True)
    # セクションをまたぐ並べ替え。移る先は同じマニュアルのセクションだけ
    new_section_id = data.pop("section_id", None)
    if new_section_id is not None:
        target = db.get(ManualSection, new_section_id)
        if target is None or target.manual_id != manual_id:
            raise HTTPException(status_code=422, detail="section does not belong to manual")
    changed = {
        f: v for f, v in data.items() if getattr(step, f) != v
    }
    moves = new_section_id is not None and new_section_id != step.section_id
    if changed or moves:
        # 直す前の中身を版として残し、版を1つ上げ、PDF・MD・HTML を作り直す
        full = db.execute(pc.full_manual_stmt(manual_id)).scalar_one()
        only_order = set(changed) <= {"order_idx"}
        note = "手順の並べ替え" if only_order else f"手順「{step.title}」を編集"
        pc.record_revision(db, full, user, note)
        for field, value in changed.items():
            setattr(step, field, value)
        if moves:
            step.section_id = new_section_id
        pc.bump_revision(db, full)
        db.commit()
        pc.enqueue_rerender(manual_id)
    db.refresh(step)

    out = StepOut.model_validate(step)
    storage = get_storage()
    frames_out: list[FrameOut] = []
    for frame in step.frames:
        fo = FrameOut.model_validate(frame)
        fo.raw_url = storage.url(frame.storage_key_raw) if frame.storage_key_raw else None
        fo.annotated_url = (
            storage.url(frame.storage_key_annotated) if frame.storage_key_annotated else None
        )
        fo.annotations = [AnnotationOut.model_validate(a) for a in frame.annotations]
        frames_out.append(fo)
    out.frames = frames_out
    return out


# --------------------------------------------------------------------------
# Captions / Quiz (read storage artifacts; empty payload when absent)
# --------------------------------------------------------------------------
def _read_json_artifact(storage, key: str) -> dict | None:
    """Read + parse a JSON storage artifact, or None if absent/unreadable."""
    try:
        if not storage.exists(key):
            return None
        fh = storage.open(key)
        try:
            raw = fh.read()
        finally:
            close = getattr(fh, "close", None)
            if close:
                close()
        data = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001 - artifacts are best-effort
        log.warning("failed to read JSON artifact %s", key, exc_info=True)
        return None


def _guard_read_soft(db: Session, manual_id: uuid.UUID, user: AppUser | None) -> None:
    """字幕・クイズは従来 manual の有無を見ずに返していた（空なら空）。

    会社の下書きなど読めないものだけ 404 にし、それ以外は従来どおり。
    """
    manual = db.get(Manual, manual_id)
    if manual is not None:
        pc.adopt_job_meta(db, manual)
        if not can_read_manual(manual, user):
            raise HTTPException(status_code=404, detail="manual not found")


@router.get("/{manual_id}/captions", response_model=CaptionsOut)
def get_manual_captions(
    manual_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(optional_user),
) -> CaptionsOut:
    """Persisted transcription captions. Returns ``{"segments": []}`` if absent."""
    _guard_read_soft(db, manual_id, user)
    storage = get_storage()
    data = _read_json_artifact(storage, output_captions_key(str(manual_id)))
    segments = (data or {}).get("segments") if isinstance(data, dict) else None
    return CaptionsOut.model_validate({"segments": segments or []})


@router.get("/{manual_id}/quiz", response_model=QuizOut)
def get_manual_quiz(
    manual_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(optional_user),
) -> QuizOut:
    """Auto-generated comprehension quiz. Returns ``{"questions": []}`` if absent."""
    _guard_read_soft(db, manual_id, user)
    storage = get_storage()
    data = _read_json_artifact(storage, output_quiz_key(str(manual_id)))
    questions = (data or {}).get("questions") if isinstance(data, dict) else None
    return QuizOut.model_validate({"questions": questions or []})


@router.get("/{manual_id}/gaps", response_model=GapsOut)
def get_manual_gaps(
    manual_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(optional_user),
) -> GapsOut:
    """抜けていそうな工程の知らせ。無い（前の版で作った）ときは空。"""
    _guard_read_soft(db, manual_id, user)
    data = _read_json_artifact(get_storage(), output_gaps_key(str(manual_id)))
    return GapsOut.model_validate({"items": (data or {}).get("items") or []})


@router.patch("/{manual_id}/gaps/{gap_id}", response_model=GapsOut)
def patch_manual_gap(
    manual_id: uuid.UUID,
    gap_id: str,
    body: GapPatch,
    db: Session = Depends(get_db),
    user: AppUser = Depends(require_user),
) -> GapsOut:
    """知らせを確認済みにする（戻すこともできる）。書き出しも作り直す。"""
    manual = _guard_read(db, manual_id, user)
    if not can_edit_manual(manual, user):
        raise HTTPException(status_code=403, detail="このマニュアルを直す権限がありません")
    storage = get_storage()
    key = output_gaps_key(str(manual_id))
    data = _read_json_artifact(storage, key) or {}
    items = data.get("items") or []
    gap = next((g for g in items if g.get("id") == gap_id), None)
    if gap is None:
        raise HTTPException(status_code=404, detail="gap not found")
    if bool(gap.get("resolved")) != body.resolved:
        gap["resolved"] = body.resolved
        storage.save_bytes(key, json.dumps(data, ensure_ascii=False).encode("utf-8"))
        pc.enqueue_rerender(manual_id)
    return GapsOut.model_validate({"items": items})


# --------------------------------------------------------------------------
# Work analysis (cache-through artifact; on-demand timing + AI 時短提案)
# --------------------------------------------------------------------------
# Mirrors the worker's stages/analysis.py contract (work_analysis.json). New
# manuals get the artifact from the pipeline; this endpoint backfills older
# manuals on demand: the timing part is deterministic (video timestamps), the
# suggestions part uses the LLM when configured and degrades to [] otherwise.
_ANALYSIS_KIND_JA = {"speed": "時短", "quality": "品質"}
_ANALYSIS_SPEED_CATEGORY_JA = {
    "eliminate": "なくす（E）",
    "combine": "まとめる（C）",
    "rearrange": "順序を変える（R）",
    "simplify": "簡単にする（S）",
}
_ANALYSIS_QUALITY_CATEGORY_JA = {
    "poka_yoke": "ポカヨケ（ミス防止）",
    "standardize": "標準化・定位置化",
    "inspection": "確認・検査の強化",
    "environment": "作業環境・5S",
    "skill": "教育・習熟支援",
}
_ANALYSIS_DIFFICULTY_JA = {"low": "すぐできる", "medium": "準備が必要", "high": "投資が必要"}


def _analysis_step_times(steps: list[dict], video_duration_sec: float | None) -> list[dict]:
    """Deterministic per-step durations (compact mirror of the worker logic)."""
    out: list[dict] = []
    timed: list[dict] = []
    for st in steps:
        ts = st.get("timestamp_sec")
        row = {
            "step_no": str(st.get("step_no") or ""),
            "title": str(st.get("title") or ""),
            "start_sec": float(ts) if isinstance(ts, (int, float)) else None,
            "duration_sec": None,
            "share_pct": None,
            "is_critical": bool(st.get("is_critical")),
            "is_bottleneck": False,
        }
        out.append(row)
        if row["start_sec"] is not None:
            timed.append(row)

    timed.sort(key=lambda r: r["start_sec"])
    for i, row in enumerate(timed):
        if i + 1 < len(timed):
            row["duration_sec"] = round(max(0.0, timed[i + 1]["start_sec"] - row["start_sec"]), 1)
        elif isinstance(video_duration_sec, (int, float)) and video_duration_sec > 0:
            row["duration_sec"] = round(max(0.0, float(video_duration_sec) - row["start_sec"]), 1)

    known = [r for r in timed if r["duration_sec"] is not None]
    total = sum(r["duration_sec"] for r in known)
    if total > 0:
        for r in known:
            r["share_pct"] = round(100.0 * r["duration_sec"] / total, 1)
        longest = max(r["duration_sec"] for r in known)
        avg = total / len(known)
        # Only flag a bottleneck that meaningfully stands out (>= 1.25x avg).
        if len(known) >= 2 and longest >= 1.25 * avg:
            for r in known:
                r["is_bottleneck"] = r["duration_sec"] >= longest
    return out


def _analysis_kaizen_schema() -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "suggestions": {
                "type": "array",
                "minItems": 4,
                "maxItems": 8,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "kind": {"type": "string", "enum": ["speed", "quality"]},
                        "target_step_no": {"type": "string"},
                        "category": {
                            "type": "string",
                            "enum": [
                                "eliminate", "combine", "rearrange", "simplify",
                                "poka_yoke", "standardize", "inspection",
                                "environment", "skill",
                            ],
                        },
                        "title": {"type": "string"},
                        "proposal": {"type": "string"},
                        "expected_savings_sec": {"type": "number", "minimum": 0},
                        "expected_effect": {"type": ["string", "null"]},
                        "difficulty": {"type": "string", "enum": ["low", "medium", "high"]},
                        "rationale": {"type": "string"},
                        "caution": {"type": ["string", "null"]},
                    },
                    "required": [
                        "kind", "target_step_no", "category", "title", "proposal",
                        "expected_savings_sec", "expected_effect", "difficulty",
                        "rationale", "caution",
                    ],
                },
            }
        },
        "required": ["suggestions"],
    }


def _analysis_generate_kaizen(manual: Manual, step_times: list[dict], total_cycle: float | None) -> list[dict]:
    """AI 時短提案 (ECRS). Returns [] when the LLM is unavailable or fails."""
    if not _HAVE_ANTHROPIC or not settings.ANTHROPIC_API_KEY:
        return []
    import anthropic  # lazy import (test suite imports without it)

    lines = [f"# マニュアル: {manual.title}", "# 実測時間（動画計測）"]
    for r in step_times:
        if r["duration_sec"] is None:
            continue
        mark = "（★急所）" if r["is_critical"] else ""
        bn = "【最長=ボトルネック】" if r["is_bottleneck"] else ""
        lines.append(f"- 手順{r['step_no']}: {r['title']}{mark} — {r['duration_sec']:.1f}秒 {bn}")
    if total_cycle:
        lines.append(f"- 合計サイクルタイム: {total_cycle:.1f}秒/個")
    for section in sorted(manual.sections, key=lambda s: s.order_idx):
        for step in sorted(section.steps, key=lambda s: s.order_idx):
            desc = step.description_md or ""
            lines.append(f"- 手順{step.step_no}: {step.title} — {desc}")

    system = (
        "あなたは現場作業（製造・物流・倉庫・建設・調理・清掃・設備保全など、あらゆる"
        "ブルーカラーワーク）のIE（生産技術）と品質管理（QC）の改善専門家です。"
        "作業マニュアルと実測時間をもとに、2種類の改善提案を作成してください。"
        "kind=speed（時短）: ECRS原則（eliminate=なくす/combine=まとめる/"
        "rearrange=順序を変える/simplify=簡単にする）で2〜4件。"
        "kind=quality（品質アップ）: poka_yoke（ミス防止の仕組み）/standardize"
        "（標準化・定位置化・見える化）/inspection（確認・検査強化）/environment"
        "（作業環境・5S）/skill（教育・習熟支援）で2〜4件。"
        "実測時間が長い手順（ボトルネック）と急所手順を優先。安全を損なう提案は禁止し、"
        "安全に関わる場合は caution に影響と対策を必ず書く。"
        "speed の expected_savings_sec は対象手順の実測時間の半分以下を目安に現実的に"
        "（quality は 0 でよい）。quality の expected_effect には"
        "「どんなミス・不良・ばらつきが減るか」を1文で必ず書く。"
        "proposal は業種を問わず新人でも実行できる具体性（道具・配置・動作・表示物レベル）で書き、"
        "対象は必ず実在する手順の step_no を指すこと。"
    )
    try:
        client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
        response = create_message(
            client,
            model=settings.ANTHROPIC_MODEL,
            max_tokens=12000,
            system=system,
            tool={
                "name": "emit_kaizen",
                "description": "作業の時短改善提案（ECRS）を出力する",
                "input_schema": _analysis_kaizen_schema(),
            },
            messages=[{"role": "user", "content": "\n".join(lines)}],
        )
    except Exception:  # noqa: BLE001 - suggestions degrade gracefully
        log.warning("kaizen generation failed for manual %s", manual.id, exc_info=True)
        return []

    data = None
    for block in getattr(response, "content", []) or []:
        if getattr(block, "type", None) == "tool_use" and getattr(block, "name", None) == "emit_kaizen":
            inp = getattr(block, "input", None)
            if isinstance(inp, dict):
                data = inp
            break
    if not isinstance(data, dict):
        return []

    dur_by_no = {r["step_no"]: r["duration_sec"] for r in step_times if r["duration_sec"] is not None}
    valid_nos = {r["step_no"] for r in step_times if r["step_no"]}
    out: list[dict] = []
    for sg in data.get("suggestions") or []:
        if not isinstance(sg, dict):
            continue
        title = sg.get("title")
        proposal = sg.get("proposal")
        if not isinstance(title, str) or not title.strip():
            continue
        if not isinstance(proposal, str) or not proposal.strip():
            continue
        category = sg.get("category")
        kind = sg.get("kind")
        if kind not in _ANALYSIS_KIND_JA:
            kind = "quality" if category in _ANALYSIS_QUALITY_CATEGORY_JA else "speed"
        cat_map = (
            _ANALYSIS_QUALITY_CATEGORY_JA if kind == "quality" else _ANALYSIS_SPEED_CATEGORY_JA
        )
        if category not in cat_map:
            category = "standardize" if kind == "quality" else "simplify"
        difficulty = sg.get("difficulty")
        if difficulty not in _ANALYSIS_DIFFICULTY_JA:
            difficulty = "medium"
        target = str(sg.get("target_step_no") or "")
        if valid_nos and target not in valid_nos:
            target = ""
        if kind == "quality":
            savings = 0.0  # quality gains stay out of the cycle-time math
        else:
            try:
                savings = max(0.0, float(sg.get("expected_savings_sec") or 0.0))
            except (TypeError, ValueError):
                savings = 0.0
            dur = dur_by_no.get(target)
            if dur is not None:
                savings = min(savings, round(dur * 0.8, 1))
        effect = sg.get("expected_effect")
        effect = str(effect).strip() if isinstance(effect, str) and effect.strip() else None
        caution = sg.get("caution")
        out.append({
            "kind": kind,
            "kind_ja": _ANALYSIS_KIND_JA[kind],
            "target_step_no": target,
            "category": category,
            "category_ja": cat_map[category],
            "title": title.strip(),
            "proposal": proposal.strip(),
            "expected_savings_sec": round(savings, 1),
            "expected_effect": effect,
            "difficulty": difficulty,
            "difficulty_ja": _ANALYSIS_DIFFICULTY_JA[difficulty],
            "rationale": str(sg.get("rationale") or "").strip(),
            "caution": str(caution).strip() if isinstance(caution, str) and caution.strip() else None,
        })
    return out


def _analysis_empty_status(llm_ready: bool, ai_allowed: bool) -> str:
    """提案が空のときの理由。AI を使えない人には、サーバーの設定の話を出さない（not_allowed）。"""
    if not ai_allowed:
        return "not_allowed"
    return "empty" if llm_ready else "llm_unavailable"


def _cost_jpy(duration_sec: float | None, rate: int) -> int | None:
    if duration_sec is None:
        return None
    return int(round(duration_sec / 3600.0 * rate))


@router.get("/{manual_id}/analysis", response_model=AnalysisOut)
def get_manual_analysis(
    manual_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(optional_user),
) -> AnalysisOut:
    """Work time/cost analysis + AI 時短提案 (cache-through, like /translate).

    Serves ``outputs/{id}/work_analysis.json`` when the pipeline persisted it;
    otherwise builds it on demand from DB timestamps (deterministic) plus an
    optional LLM kaizen pass, caches the result, and returns it.
    """
    _guard_read_soft(db, manual_id, user)
    storage = get_storage()
    cache_key = output_analysis_key(str(manual_id))
    llm_ready = _HAVE_ANTHROPIC and bool(settings.ANTHROPIC_API_KEY)
    # ログイン必須化：この入口は共有ページ用に公開のまま。AI（時短・品質の提案）を
    # 呼べるのは、このマニュアルの会社の人だけ（can_use_ai_for_manual）。それ以外の人
    # （ログインなし・他社・会社の無いマニュアル）には、キャッシュ（古い版でも）か、
    # AI なしの作業時間の計算だけを返す。断らない（共有ページは今までどおり 200）。
    head = db.get(Manual, manual_id)
    ai_allowed = head is not None and can_use_ai_for_manual(head, user)
    ai_on = llm_ready and ai_allowed
    cached = _read_json_artifact(storage, cache_key)
    # Serve the cache, EXCEPT when the LLM is usable by this caller and the
    # cache is stale — no suggestions yet, or a pre-quality-lens artifact
    # (version<2). Then regenerate so the analysis self-heals once
    # ANTHROPIC_API_KEY is configured or after an engine upgrade.
    if isinstance(cached, dict) and cached.get("steps"):
        fresh = cached.get("version", 1) >= 2 and cached.get("suggestions")
        if fresh or not ai_on:
            if not cached.get("suggestions"):
                cached["suggestions_status"] = _analysis_empty_status(llm_ready, ai_allowed)
            elif not cached.get("suggestions_status"):
                cached["suggestions_status"] = "ok"
            return AnalysisOut.model_validate(cached)

    stmt = (
        select(Manual)
        .where(Manual.id == manual_id)
        .options(selectinload(Manual.sections).selectinload(ManualSection.steps))
    )
    manual = db.execute(stmt).scalar_one_or_none()
    if manual is None:
        raise HTTPException(status_code=404, detail="manual not found")

    job = db.get(Job, manual.job_id)
    video = db.get(Video, job.video_id) if job is not None else None
    duration = getattr(video, "duration_sec", None)

    steps: list[dict] = []
    for section in sorted(manual.sections, key=lambda s: s.order_idx):
        for step in sorted(section.steps, key=lambda s: s.order_idx):
            steps.append({
                "step_no": step.step_no,
                "title": step.title,
                "timestamp_sec": step.timestamp_sec,
                "is_critical": bool(step.is_critical),
            })

    rate = settings.WORK_HOURLY_RATE_JPY
    step_times = _analysis_step_times(steps, duration)
    known = [r for r in step_times if r["duration_sec"] is not None]
    total_cycle = round(sum(r["duration_sec"] for r in known), 1) if known else None
    for r in step_times:
        r["cost_jpy"] = _cost_jpy(r["duration_sec"], rate)

    suggestions = (
        _analysis_generate_kaizen(manual, step_times, total_cycle) if (known and ai_on) else []
    )
    if suggestions:
        status = "ok"
    elif not known:
        status = "llm_unavailable" if ai_allowed else "not_allowed"
    else:
        status = _analysis_empty_status(llm_ready, ai_allowed)
    # Cycle-time math counts only the speed lens (quality gains are qualitative).
    savings_total = round(
        sum(s["expected_savings_sec"] for s in suggestions if s.get("kind") != "quality"), 1
    )
    after = round(max(0.0, total_cycle - savings_total), 1) if total_cycle is not None else None

    analysis = {
        "version": 2,
        "total_cycle_sec": total_cycle,
        "hourly_rate_jpy": rate,
        "total_cost_jpy": _cost_jpy(total_cycle, rate),
        "steps": step_times,
        "suggestions": suggestions,
        "suggestions_status": status,
        "expected_savings_sec_total": savings_total,
        "expected_cycle_after_sec": after,
        "expected_savings_cost_jpy": _cost_jpy(savings_total, rate) if savings_total else None,
        "generated_by": model_label(settings.ANTHROPIC_MODEL) if suggestions else None,
    }

    # Cache the artifact (best-effort; never fail the request on a write error).
    # Skip the write when suggestions came back empty despite an available LLM
    # (transient failure, OR a caller who may not use AI) — the next request by
    # the manual's company should generate, not be pinned to the empty result.
    if analysis["suggestions"] or not llm_ready:
        try:
            storage.save_bytes(
                cache_key, json.dumps(analysis, ensure_ascii=False).encode("utf-8")
            )
        except Exception:  # noqa: BLE001
            log.warning("failed to cache work analysis %s", cache_key, exc_info=True)

    return AnalysisOut.model_validate(analysis)


# --------------------------------------------------------------------------
# Translation (cache-through artifact; on-demand LLM translation)
# --------------------------------------------------------------------------
def _manual_payload(manual: Manual) -> dict:
    """Build the translation source payload from DB rows (user-visible strings)."""
    sections_out: list[dict] = []
    for section in sorted(manual.sections, key=lambda s: s.order_idx):
        steps_out = []
        for step in sorted(section.steps, key=lambda s: s.order_idx):
            steps_out.append(
                {
                    "step_no": step.step_no,
                    "title": step.title,
                    "description_md": step.description_md,
                    "op_box_md": step.op_box_md,
                    "safety_warning": step.safety_warning,
                }
            )
        sections_out.append(
            {
                "title": section.title,
                "body_md": section.body_md,
                "steps": steps_out,
            }
        )
    glossary_out = [
        {"term": g.term, "definition": g.definition} for g in manual.glossary_terms
    ]
    return {
        "lang": "ja",
        "title": manual.title,
        "sections": sections_out,
        "glossary": glossary_out,
    }


# Static UI labels (must mirror worker/logimanual/render/i18n.py LABELS_JA keys).
# Sent to the translator so exported PDF/HTML/MD chrome is in the target
# language too; the worker falls back to ja for any label the LLM omits.
_LABEL_SOURCE_JA: dict = {
    "meta_docnum": "文書番号",
    "meta_version": "版",
    "meta_created": "作成日",
    "qr_caption": "📱 スマホでウェブ版を開く",
    "qr_note": "（QRコードはPDF/ウェブ版に表示されます）",
    "disclaimer_title": "⚠️ AI生成に関する注意",
    "disclaimer_body": (
        "本マニュアルはAI（{model}）が作業動画から自動生成したものです。"
        "内容には誤りが含まれる可能性があります。実際の運用前に、必ず有識者による"
        "内容確認・修正を行ってください。安全に関わる手順は特に入念にご確認ください。"
    ),
    "ai_note_legend": (
        "〔AI補足〕の印は、動画では触れていない、AIが足した一般的な内容です。"
        "自社の決まりに合うか確かめてください。"
    ),
    "critical_prefix": "★急所★",
    "critical_tag": "★急所",
    "op_label": "操作:",
    "danger_label": "⚠危険",
    "video_text": "動画の該当箇所",
    "analysis_title": "作業時間・コスト分析",
    "analysis_note": (
        "動画から実測した1個（1サイクル）あたりの作業時間です。"
        "人件費は時給{rate}円で試算（ウェブ版では時給を変更して再計算できます）。"
    ),
    "th_step": "手順",
    "th_time": "実測時間",
    "th_share": "構成比",
    "th_cost": "人件費目安",
    "longest_tag": "🔴最長",
    "unit_sec": "秒",
    "approx": "約",
    "unit_yen": "円",
    "total_row": "合計（1個あたり）",
    "improve_title": "AIによる改善提案",
    "speed_title": "⚡ 時短の提案（ECRS）",
    "quality_title": "🎯 品質アップの提案",
    "suggestion": "提案",
    "save_arrow": "▲約",
    "target_step": "対象手順",
    "whole": "全体",
    "category": "分類",
    "difficulty": "難易度",
    "reason": "理由",
    "caution": "注意",
    "effect": "期待効果",
    "total_apply": "時短提案の全適用時",
    "per_unit": "／個",
    "reduction_suffix": "／個の削減",
    "analysis_disclaimer": (
        "※ 提案はAIによる自動生成です。安全・品質への影響を"
        "現場責任者が確認したうえで採用してください。"
    ),
    "glossary_title": "用語集",
}


def _analysis_translatable(analysis: dict | None) -> dict | None:
    """Extract only the user-visible strings from an analysis artifact.

    Returns ``{"steps":[{title}], "suggestions":[{title,proposal,rationale,
    caution,expected_effect,category_ja,difficulty_ja}]}`` in artifact order,
    or None when there is nothing to translate.
    """
    if not isinstance(analysis, dict) or not analysis.get("steps"):
        return None
    steps = [{"title": s.get("title") or ""} for s in analysis.get("steps") or []]
    sgs = []
    for sg in analysis.get("suggestions") or []:
        if not isinstance(sg, dict):
            continue
        sgs.append({
            "title": sg.get("title") or "",
            "proposal": sg.get("proposal") or "",
            "rationale": sg.get("rationale") or "",
            "caution": sg.get("caution") or "",
            "expected_effect": sg.get("expected_effect") or "",
            "category_ja": sg.get("category_ja") or "",
            "difficulty_ja": sg.get("difficulty_ja") or "",
        })
    if not steps and not sgs:
        return None
    return {"steps": steps, "suggestions": sgs}


def _translation_schema() -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "title": {"type": "string"},
            "sections": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "title": {"type": "string"},
                        "body_md": {"type": ["string", "null"]},
                        "steps": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "properties": {
                                    "step_no": {"type": ["string", "null"]},
                                    "title": {"type": "string"},
                                    "description_md": {"type": ["string", "null"]},
                                    "op_box_md": {"type": ["string", "null"]},
                                    "safety_warning": {"type": ["string", "null"]},
                                },
                                "required": ["title"],
                            },
                        },
                    },
                    "required": ["title", "steps"],
                },
            },
            "glossary": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "term": {"type": "string"},
                        "definition": {"type": "string"},
                    },
                    "required": ["term", "definition"],
                },
            },
            # Optional: translated static UI labels (for PDF/HTML/MD chrome).
            "labels": {
                "type": "object",
                "additionalProperties": {"type": "string"},
            },
            # Optional: translated work-analysis strings (numbers stay in the
            # analysis artifact; only text is translated here).
            "analysis": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "steps": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {"title": {"type": "string"}},
                        },
                    },
                    "suggestions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {
                                "title": {"type": "string"},
                                "proposal": {"type": "string"},
                                "rationale": {"type": "string"},
                                "caution": {"type": "string"},
                                "expected_effect": {"type": "string"},
                                "category_ja": {"type": "string"},
                                "difficulty_ja": {"type": "string"},
                            },
                        },
                    },
                },
            },
        },
        "required": ["title", "sections", "glossary"],
    }


def _translate_manual(manual: Manual, lang: str, analysis: dict | None = None) -> dict:
    """Translate the manual's user-visible strings into ``lang`` via Anthropic.

    Raises RuntimeError when the SDK is unavailable / the key is unset / the
    call fails (the caller maps this to a 503). ``lang`` must already be
    validated against the allowlist.
    """
    payload = _manual_payload(manual)
    if lang == "ja":  # passthrough of the original — no LLM call.
        payload["lang"] = "ja"
        return payload

    if not _HAVE_ANTHROPIC:
        raise RuntimeError("anthropic SDK not installed; translation unavailable")
    if not settings.ANTHROPIC_API_KEY:
        raise RuntimeError("ANTHROPIC_API_KEY is not configured; translation unavailable")

    # Fold in the static UI labels and (if present) the work-analysis text so a
    # single translation call covers everything the exported PDF/HTML/MD shows.
    payload["labels"] = _LABEL_SOURCE_JA
    tr_analysis = _analysis_translatable(analysis)
    if tr_analysis is not None:
        payload["analysis"] = tr_analysis

    import anthropic  # lazy import (test suite imports without it)

    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
    emit_tool = {
        "name": "emit_translation",
        "description": "Translate the manual's user-visible strings.",
        "input_schema": _translation_schema(),
    }
    system = (
        "You are a professional technical translator for blue-collar work manuals "
        "(manufacturing, logistics, construction, food prep, cleaning, maintenance). "
        f"Translate every user-visible string into the target language "
        f"(language: {language_name(lang)}; code: {lang}). PRESERVE the document structure exactly (same "
        "number of sections, steps, glossary, label keys, and analysis entries, in "
        "the same order). In the 'labels' object translate each VALUE but keep each "
        "KEY unchanged, and keep the placeholders {model} and {rate} literally. "
        "Keep numbers, units, and marker symbols such as ❶❷❸, ★, ⚠, 🔴, ⚡, 🎯 "
        "unchanged. Use plain, simple wording suitable for new or non-native "
        "workers. Translate only natural-language text; do not add or remove items."
    )
    source_json = json.dumps(payload, ensure_ascii=False)
    try:
        response = create_message(
            client,
            model=settings.ANTHROPIC_MODEL,
            max_tokens=24000,
            system=system,
            tool=emit_tool,
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Translate the user-visible strings in this manual JSON "
                        f"into {language_name(lang)} (code '{lang}'), preserving structure:\n\n"
                        + source_json
                    ),
                }
            ],
        )
    except Exception as exc:  # noqa: BLE001 - surfaced as 503 by caller
        raise RuntimeError(f"translation call failed: {exc}") from exc

    data = None
    for block in getattr(response, "content", []) or []:
        if getattr(block, "type", None) == "tool_use" and getattr(block, "name", None) == "emit_translation":
            inp = getattr(block, "input", None)
            if isinstance(inp, dict):
                data = inp
            elif isinstance(inp, str) and inp.strip():
                try:
                    data = json.loads(inp)
                except json.JSONDecodeError:
                    data = None
            break
    if not isinstance(data, dict):
        raise RuntimeError("translation produced no usable output")

    data["lang"] = lang
    # Defensive defaults so the response model always validates.
    data.setdefault("title", payload["title"])
    data.setdefault("sections", [])
    data.setdefault("glossary", [])
    return data


def _ai_deny(manual: Manual, user: AppUser | None) -> tuple[int, str] | None:
    """まだ訳していない言語を AI で作ってよいか（ログイン必須化）。だめなら (状態, 文)。"""
    if can_use_ai_for_manual(manual, user):
        return None
    if user is None:
        return (401, "まだ訳していない言語です。ログインすると翻訳を作れます（訳し終わった言語は、ログインなしで見られます）。")
    return (403, "この言語はまだ訳されていません。翻訳を作れるのは、このマニュアルの会社の人だけです。")


def _ensure_translation(
    storage, db: Session, manual_id: uuid.UUID, lang: str, refresh: bool = False,
    deny: tuple[int, str] | None = None,
) -> dict:
    """Return the (cached or freshly produced+cached) translation dict for lang.

    Includes the translated static labels and, when a work-analysis artifact
    exists, the translated analysis text — so both the web viewer and the
    translated PDF/HTML/MD render fully. Raises HTTPException(404/503).
    """
    cache_key = output_translation_key(str(manual_id), lang)
    cached = _read_json_artifact(storage, cache_key)
    if isinstance(cached, dict) and not refresh:
        return cached
    # 訳し終わっていない（または訳し直し）→ AI の費用がかかる。使えない人には分かる言葉で断る
    if deny is not None and lang != "ja":
        raise HTTPException(status_code=deny[0], detail=deny[1])

    stmt = (
        select(Manual)
        .where(Manual.id == manual_id)
        .options(
            selectinload(Manual.sections).selectinload(ManualSection.steps),
            selectinload(Manual.glossary_terms),
        )
    )
    manual = db.execute(stmt).scalar_one_or_none()
    if manual is None:
        raise HTTPException(status_code=404, detail="manual not found")

    analysis = _read_json_artifact(storage, output_analysis_key(str(manual_id)))
    try:
        translated = _translate_manual(manual, lang, analysis)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    # どの版の日本語から訳したかを残す（直した後に「翻訳し直し」と分かるように）
    translated["source_revision"] = manual.revision or 1

    # Cache the artifact (best-effort; never fail the request on a write error).
    try:
        storage.save_bytes(
            cache_key, json.dumps(translated, ensure_ascii=False).encode("utf-8")
        )
    except Exception:  # noqa: BLE001
        log.warning("failed to cache translation %s", cache_key, exc_info=True)
    return translated


@router.get("/{manual_id}/translate", response_model=TranslationOut)
def translate_manual(
    manual_id: uuid.UUID,
    lang: str = Query(..., min_length=2, max_length=8),
    refresh: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(optional_user),
) -> TranslationOut:
    """On-demand, cache-through translation of a manual into ``lang``.

    If the artifact exists it is returned directly; otherwise the manual is
    loaded from the DB, translated via Anthropic, persisted, and returned.
    """
    if lang not in _TRANSLATE_ALLOWLIST:
        raise HTTPException(status_code=400, detail=f"unsupported language: {lang}")
    manual = _guard_read(db, manual_id, user)
    if refresh and not can_edit_manual(manual, user):
        raise HTTPException(status_code=403, detail="翻訳し直しは直す権限のある人だけができます")
    storage = get_storage()
    translated = _ensure_translation(
        storage, db, manual_id, lang, refresh=refresh, deny=_ai_deny(manual, user)
    )
    out = TranslationOut.model_validate(translated)
    out.current_revision = manual.revision or 1
    out.source_revision = int(translated.get("source_revision") or 1)
    out.stale = lang != "ja" and out.source_revision != out.current_revision
    if refresh and lang != "ja":
        # 訳し直したら、その言語の PDF・MD・HTML も作り直す
        try:
            enqueue_translated_render(str(manual_id), lang)
        except Exception:  # noqa: BLE001
            log.warning("translated re-render enqueue failed", exc_info=True)
    return out


# Export format -> (storage filename pattern, media type, download extension)
_EXPORT_MD = ("manual.md", "text/markdown; charset=utf-8", "md")
_EXPORT_HTML = ("manual.html", "text/html; charset=utf-8", "html")


_EXPORT_MEDIA = {
    "md": "text/markdown; charset=utf-8",
    "html": "text/html; charset=utf-8",
    "pdf": "application/pdf",
}


@router.get("/{manual_id}/export")
def export_manual(
    manual_id: uuid.UUID,
    format: Literal["pdf", "md", "html"] = Query("pdf"),
    lang: str = Query("ja"),
    db: Session = Depends(get_db),
    user: AppUser | None = Depends(optional_user),
):
    manual = _guard_read(db, manual_id, user)

    storage = get_storage()
    ext = format
    media_type = _EXPORT_MEDIA[format]

    # --- Translated export (lang != ja): serve the rendered translation, or
    # kick off its render and tell the client to poll. ---
    if lang != "ja":
        if lang not in _TRANSLATE_ALLOWLIST:
            raise HTTPException(status_code=400, detail=f"unsupported language: {lang}")
        key = output_translated_render_key(str(manual_id), lang, ext)
        if not storage.exists(key):
            # Ensure the translation JSON exists first (needs the LLM). This
            # raises 503 if ANTHROPIC_API_KEY is unset, or 404 if manual gone.
            _ensure_translation(storage, db, manual_id, lang, deny=_ai_deny(manual, user))
            try:
                enqueue_translated_render(str(manual_id), lang)
            except Exception as exc:  # noqa: BLE001 - queue unreachable
                raise HTTPException(status_code=503, detail="render queue unavailable; retry") from exc
            return JSONResponse(
                status_code=202,
                content={"status": "generating", "lang": lang, "format": format},
            )
        download_name = f"{_safe_title(manual.title)}_{manual.version}_{lang}.{ext}"
        return _stream_artifact(storage, key, media_type, download_name, ext)

    # --- Japanese (original) export: serve the pipeline-rendered artifact. ---
    if format == "md":
        key = output_key(str(manual_id), _EXPORT_MD[0])
    elif format == "html":
        key = output_key(str(manual_id), _EXPORT_HTML[0])
    else:  # pdf — stored at the stable key outputs/{id}/manual.pdf
        key = _find_pdf_key(storage, manual)
        # Back-compat: older manuals were stored under a dated filename. If the
        # stable key is absent, fall back to scanning (local backend only).
        if not storage.exists(key):
            legacy = _find_legacy_pdf_key(storage, manual)
            if legacy is not None:
                key = legacy

    if key is None or not storage.exists(key):
        raise HTTPException(status_code=404, detail=f"export artifact not found for format={format}")

    download_name = f"{_safe_title(manual.title)}_{manual.version}.{ext}"
    return _stream_artifact(storage, key, media_type, download_name, ext)


def _stream_artifact(storage, key: str, media_type: str, download_name: str, ext: str):

    def _iter():
        fh = storage.open(key)
        try:
            while True:
                block = fh.read(1024 * 1024)
                if not block:
                    break
                yield block
        finally:
            close = getattr(fh, "close", None)
            if close:
                close()

    return StreamingResponse(
        _iter(),
        media_type=media_type,
        headers={"Content-Disposition": _content_disposition(download_name, ext)},
    )


def _content_disposition(filename: str, ext: str) -> str:
    """Build an RFC 5987 Content-Disposition that survives non-ASCII titles.

    HTTP header values are latin-1 encoded, so a Japanese filename in a bare
    ``filename="..."`` raises UnicodeEncodeError (500). We send an ASCII
    fallback plus a UTF-8 ``filename*`` that modern browsers prefer.
    """
    from urllib.parse import quote

    ascii_fallback = f"manual_{ext}.{ext}"
    return (
        f'attachment; filename="{ascii_fallback}"; '
        f"filename*=UTF-8''{quote(filename)}"
    )


def _safe_title(title: str) -> str:
    bad = '/\\:*?"<>|'
    return "".join("_" if c in bad else c for c in title).strip() or "manual"


def _find_pdf_key(storage, manual: Manual) -> str:
    """The PDF is stored at a stable key (mirrors manual.md / manual.html).

    This works identically on the local and S3/R2 backends — no listing or
    date-guessing required (the previous dated-key scheme broke S3 export).
    """
    return output_key(str(manual.id), "manual.pdf")


def _find_legacy_pdf_key(storage, manual: Manual):
    """Locate a PDF written under the old dated filename scheme.

    Only the local backend can be scanned cheaply; on S3/R2 there is no list
    here, so legacy objects there are simply re-rendered to the stable key on
    the next run. Returns a key that exists, or None.
    """
    import os

    from ..storage import LocalStorage

    if isinstance(storage, LocalStorage):
        out_dir = storage._path(output_key(str(manual.id), ""))  # noqa: SLF001
        out_dir = os.path.dirname(out_dir.rstrip(os.sep) + os.sep)
        if os.path.isdir(out_dir):
            pdfs = sorted(
                n for n in os.listdir(out_dir)
                if n.lower().endswith(".pdf") and n != "manual.pdf"
            )
            if pdfs:
                return output_key(str(manual.id), pdfs[-1])
    return None
