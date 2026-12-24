"""プラットフォーム化の共通処理。

- アップロード時に入れた題名・フォルダ・タグ・作業者・会社を、完成したマニュアルへ引き継ぐ
- 横断検索の索引（題名・手順の題名と説明・注意書き・操作・字幕・用語集）を作る
- 保存のたびに版を1つ上げ、直す前の中身を manual_revisions に残す（元に戻す・記録）
- 保存の後に PDF・Markdown・HTML の作り直しを worker に頼む
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .db import AppUser, Job, Manual, ManualRevision, ManualSection, ManualStep
from .storage import get_storage, output_captions_key
from .text_norm import normalize

log = logging.getLogger("logimanual.api.platform")

STATUSES = ("draft", "reviewed", "published")
STATUS_LABEL_JA = {"draft": "下書き", "reviewed": "確認済み", "published": "公開"}
STEP_FIELDS = (
    "title", "description_md", "is_critical", "safety_warning", "op_box_md", "youtube_url", "timestamp_sec",
)
RERENDER_TASK = "logimanual.tasks.rerender_manual"


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def full_manual_stmt(manual_id: uuid.UUID):
    return (
        select(Manual)
        .where(Manual.id == manual_id)
        .options(
            selectinload(Manual.sections)
            .selectinload(ManualSection.steps)
            .selectinload(ManualStep.frames),
            selectinload(Manual.glossary_terms),
        )
    )


# --------------------------------------------------------------------------
# タグ・フォルダの整形
# --------------------------------------------------------------------------
def clean_text(value: Any, max_len: int = 120) -> str | None:
    if value is None:
        return None
    s = " ".join(str(value).split())[:max_len]
    return s or None


def clean_tags(values: Any) -> list[str]:
    """重複・空を除き、最大30個・各40文字。順番は入れた順のまま。"""
    out: list[str] = []
    seen: set[str] = set()
    if isinstance(values, str):
        values = [v for v in values.replace("、", ",").split(",")]
    for v in values or []:
        t = clean_text(v, 40)
        if t and normalize(t) not in seen:
            seen.add(normalize(t))
            out.append(t)
        if len(out) >= 30:
            break
    return out


# --------------------------------------------------------------------------
# アップロード時のメタ情報を引き継ぐ
# --------------------------------------------------------------------------
def adopt_job_meta(db: Session, manual: Manual) -> bool:
    """manual が作られた後、ジョブに保存しておいた入力を1回だけ写す。

    worker（別イメージ）を直さずに済むよう、api 側で読むときに引き継ぐ。
    会社の入ったジョブから作られたマニュアルは「下書き」から始める。
    """
    if manual.meta_adopted:
        return False
    job = db.get(Job, manual.job_id)
    meta = (job.meta_json if job is not None else None) or {}
    if meta:
        if meta.get("title"):
            manual.title = clean_text(meta["title"], 200) or manual.title
        manual.folder_site = clean_text(meta.get("folder_site")) or manual.folder_site
        manual.folder_process = clean_text(meta.get("folder_process")) or manual.folder_process
        if meta.get("tags"):
            manual.tags = clean_tags(meta.get("tags"))
        manual.worker_name = clean_text(meta.get("worker_name")) or manual.worker_name
        tid = meta.get("tenant_id")
        if tid and manual.tenant_id is None:
            try:
                manual.tenant_id = uuid.UUID(str(tid))
                manual.status = "draft"
            except ValueError:
                pass
    manual.meta_adopted = True
    db.add(manual)
    db.commit()
    return True


# --------------------------------------------------------------------------
# 横断検索の索引
# --------------------------------------------------------------------------
def _step_label(step: ManualStep, idx: int) -> str:
    return str(step.step_no) if step.step_no else str(idx + 1)


def build_search_doc(manual: Manual, captions: list[dict] | None = None) -> list[dict]:
    """検索の対象を1件ずつの {kind, text, norm, step_id, step_no, t} に並べる。"""
    entries: list[dict] = []

    def add(kind: str, text: str | None, step: ManualStep | None = None, label: str | None = None,
            t: float | None = None) -> None:
        if not text or not str(text).strip():
            return
        entries.append({
            "kind": kind,
            "text": str(text)[:2000],
            "norm": normalize(text)[:2000],
            "step_id": str(step.id) if step is not None else None,
            "step_no": label,
            "t": t if t is not None else (step.timestamp_sec if step is not None else None),
        })

    add("title", manual.title)
    add("meta", " ".join(
        x for x in [manual.folder_site, manual.folder_process, manual.worker_name,
                    *(manual.tags or [])] if x
    ))
    timed: list[tuple[float, ManualStep, str]] = []
    for section in sorted(manual.sections, key=lambda s: s.order_idx):
        add("section", section.title)
        add("section_body", section.body_md)
        for i, step in enumerate(sorted(section.steps, key=lambda s: s.order_idx)):
            label = _step_label(step, i)
            add("step_title", step.title, step, label)
            add("step_body", step.description_md, step, label)
            add("safety", step.safety_warning, step, label)
            add("op", step.op_box_md, step, label)
            if step.timestamp_sec is not None:
                timed.append((step.timestamp_sec, step, label))
    for g in manual.glossary_terms:
        add("glossary", f"{g.term}：{g.definition}")
    timed.sort(key=lambda x: x[0])
    for seg in captions or []:
        try:
            start = float(seg.get("start") or 0)
        except (TypeError, ValueError):
            continue
        owner = None
        for t, step, label in timed:
            if t <= start + 0.001:
                owner = (step, label)
            else:
                break
        add("caption", seg.get("text"), owner[0] if owner else None,
            owner[1] if owner else None, start)
    return entries


def _read_captions(manual_id: uuid.UUID) -> list[dict]:
    try:
        storage = get_storage()
        key = output_captions_key(str(manual_id))
        if not storage.exists(key):
            return []
        fh = storage.open(key)
        try:
            raw = fh.read()
        finally:
            close = getattr(fh, "close", None)
            if close:
                close()
        data = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
        segs = data.get("segments") if isinstance(data, dict) else None
        return [s for s in (segs or []) if isinstance(s, dict)]
    except Exception:  # noqa: BLE001 - 字幕は無くても検索できる
        log.warning("captions read failed for %s", manual_id, exc_info=True)
        return []


def ensure_search_index(db: Session, manual: Manual) -> list[dict]:
    """索引が古ければ作り直して保存する（版が変わったとき・初めてのとき）。"""
    if manual.search_doc is not None and manual.search_rev == manual.revision:
        return manual.search_doc
    full = db.execute(full_manual_stmt(manual.id)).scalar_one()
    doc = build_search_doc(full, _read_captions(manual.id))
    full.search_doc = doc
    full.search_rev = full.revision
    db.add(full)
    db.commit()
    return doc


# 当たった箇所の並び順（手順の中身を先に。長い本文は最後）。web/lib/libraryFallback.ts と同じ。
HIT_PRIORITY = [
    "step_title", "step_body", "safety", "op", "caption", "glossary", "title", "meta", "section", "section_body",
]


def search_hits(doc: list[dict], query_tokens: list[str], limit: int = 3) -> tuple[bool, list[dict]]:
    """全部の語を含むか（AND。語ごとに別の場所でもよい）と、当たった箇所（手順を優先して limit 件）。"""
    if not query_tokens:
        return True, []
    found = {t: False for t in query_tokens}
    matches: list[tuple[dict, str]] = []
    for e in doc:
        norm = e.get("norm") or ""
        matched = [t for t in query_tokens if t in norm]
        if not matched:
            continue
        for t in matched:
            found[t] = True
        matches.append((e, matched[0]))

    def rank(kind: str | None) -> int:
        return HIT_PRIORITY.index(kind) if kind in HIT_PRIORITY else len(HIT_PRIORITY)

    matches.sort(key=lambda x: rank(x[0].get("kind")))
    hits = [
        {
            "kind": e.get("kind"),
            "text": _snippet(" ".join((e.get("text") or "").split()), e.get("norm") or "", tok),
            "step_id": e.get("step_id"),
            "step_no": e.get("step_no"),
            "t": e.get("t"),
        }
        for e, tok in matches[:limit]
    ]
    return all(found.values()), hits


def _snippet(text: str, norm: str, token: str, width: int = 60) -> str:
    """語の前後だけを切り出す（正規化で長さが少し変わるので位置は目安）。"""
    pos = norm.find(token)
    if pos < 0 or len(text) <= width:
        return text[:width]
    start = max(0, min(pos - width // 3, len(text) - width))
    return ("…" if start > 0 else "") + text[start:start + width] + ("…" if start + width < len(text) else "")


# --------------------------------------------------------------------------
# 版（保存のたびに1つ上げる）・元に戻す
# --------------------------------------------------------------------------
def snapshot(manual: Manual) -> dict:
    return {
        "title": manual.title,
        "folder_site": manual.folder_site,
        "folder_process": manual.folder_process,
        "tags": list(manual.tags or []),
        "worker_name": manual.worker_name,
        "sections": [
            {
                "id": str(s.id),
                "title": s.title,
                "body_md": s.body_md,
                "order_idx": s.order_idx,
                "steps": [
                    {
                        "id": str(st.id),
                        "section_id": str(st.section_id),
                        "order_idx": st.order_idx,
                        **{f: getattr(st, f) for f in STEP_FIELDS},
                    }
                    for st in sorted(s.steps, key=lambda x: x.order_idx)
                ],
            }
            for s in sorted(manual.sections, key=lambda x: x.order_idx)
        ],
        "glossary": [
            {"id": str(g.id), "term": g.term, "definition": g.definition}
            for g in manual.glossary_terms
        ],
    }


def restore_snapshot(db: Session, manual: Manual, snap: dict) -> None:
    """snapshot の中身を今の行へ書き戻す（今ある行だけ。行の追加・削除はしない）。"""
    for key in ("title", "folder_site", "folder_process", "worker_name"):
        if key in snap and (key != "title" or snap[key]):
            setattr(manual, key, snap[key])
    if "tags" in snap:
        manual.tags = list(snap.get("tags") or [])
    sections = {str(s.id): s for s in manual.sections}
    steps = {str(st.id): st for s in manual.sections for st in s.steps}
    for s in snap.get("sections") or []:
        sec = sections.get(s.get("id"))
        if sec is not None:
            sec.title = s.get("title") or sec.title
            sec.body_md = s.get("body_md")
        for st in s.get("steps") or []:
            row = steps.get(st.get("id"))
            if row is None:
                continue
            for f in STEP_FIELDS:
                if f in st:
                    if f == "title" and not st[f]:
                        continue
                    setattr(row, f, st[f])
            if st.get("order_idx") is not None:
                row.order_idx = st["order_idx"]
            sid = st.get("section_id")
            if sid and sid in sections:
                row.section_id = sections[sid].id
    glossary = {str(g.id): g for g in manual.glossary_terms}
    for g in snap.get("glossary") or []:
        row = glossary.get(g.get("id"))
        if row is not None:
            row.term = g.get("term") or row.term
            row.definition = g.get("definition") or row.definition


def record_revision(db: Session, manual: Manual, user: AppUser | None, note: str) -> ManualRevision:
    """直す前の中身を今の版番号で残す（呼んだあとで本体を直し、bump_revision を呼ぶ）。"""
    rev = ManualRevision(
        manual_id=manual.id,
        revision=manual.revision,
        snapshot_json=snapshot(manual),
        note=(note or "")[:500] or None,
        author_id=user.id if user is not None else None,
        author_name=user.display_name if user is not None else None,
    )
    db.add(rev)
    return rev


def bump_revision(db: Session, manual: Manual) -> int:
    manual.revision = (manual.revision or 1) + 1
    manual.version = f"v{manual.revision}.0"
    manual.updated_at = now_utc()
    manual.search_rev = None  # 索引は次に検索したときに作り直す
    db.add(manual)
    return manual.revision


def rerender_job_id(manual_id) -> str:
    """作り直し（PDF・MD・HTML）の RQ のジョブ id。

    「:」を入れない。RQ 2.0 は id の「:」より後ろを捨てて読む（``rq.job.parse_job_id``）ため、
    ``rr:{manual}`` だと worker が「rr」というジョブを探して見つからず、作り直しをせずに捨てていた。
    """
    return f"rr-{manual_id}"


def enqueue_rerender(manual_id: uuid.UUID) -> bool:
    """PDF・MD・HTML を今の中身で作り直す（worker）。キューに届かなくても保存は成功扱い。"""
    try:
        from .queue import get_queue

        q = get_queue()
        rq_id = rerender_job_id(manual_id)
        existing = q.fetch_job(rq_id)
        if existing is not None and existing.get_status(refresh=True) in (
            "queued", "deferred", "scheduled",
        ):
            return True
        if existing is not None:
            try:
                existing.delete()
            except Exception:  # noqa: BLE001
                pass
        q.enqueue(RERENDER_TASK, str(manual_id), job_id=rq_id, job_timeout="30m", result_ttl=3600)
        return True
    except Exception:  # noqa: BLE001 - Redis 不通でも保存は止めない
        log.warning("rerender enqueue failed for %s", manual_id, exc_info=True)
        return False
