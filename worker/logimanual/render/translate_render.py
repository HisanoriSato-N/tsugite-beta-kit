"""Render a translated manual export (MD/HTML/PDF) for a target language.

Design: the API owns translation (text -> text, cached at
``translations/{lang}.json``) and this module owns rendering (text ->
MD/HTML/PDF, cached at ``translations/{lang}/manual.{ext}``). We merge the
translated *text* over the DB's *structure* (kind / is_critical /
timestamp_sec / frame images / glossary order) so a translation never has to
carry structural fields, and reuse the same templates as the ja render — only
the language of the strings differs.

Frame images keep their original (Japanese) baked-in annotation labels; the
visual markers (numbers, arrows, circles) are language-independent, and the
readable body/steps/tables/glossary are fully translated. Re-annotating frames
per language is out of scope here.
"""
from __future__ import annotations

import json
import logging
from typing import Dict, List, Optional

from ..config import settings
from .. import db
from .. import storage as storagemod
from . import render as render_stage
from .i18n import labels_for

log = logging.getLogger("logimanual.translate_render")

_EXTS = ("md", "html", "pdf")


def _index_translation_sections(translation: Dict) -> List[Dict]:
    return [s for s in (translation.get("sections") or []) if isinstance(s, dict)]


def build_translated_inputs(
    manual,
    translation: Dict,
    analysis: Optional[Dict],
    storage,
    labels: Dict,
) -> render_stage.RenderInputs:
    """Merge translated text over DB structure into RenderInputs.

    ``manual`` is a DB Manual (with sections/steps/frames/glossary loaded).
    ``translation`` is the parsed translations/{lang}.json. Sections and steps
    are matched positionally (the translation preserves order/count by
    contract); any field the translation omits falls back to the original.
    """
    tr_sections = _index_translation_sections(translation)

    sections_out: List[Dict] = []
    db_sections = sorted(manual.sections, key=lambda s: s.order_idx)
    for s_idx, section in enumerate(db_sections):
        tr_sec = tr_sections[s_idx] if s_idx < len(tr_sections) else {}
        tr_steps = [x for x in (tr_sec.get("steps") or []) if isinstance(x, dict)]

        steps_out = []
        db_steps = sorted(section.steps, key=lambda s: s.order_idx)
        for st_idx, step in enumerate(db_steps):
            tr_st = tr_steps[st_idx] if st_idx < len(tr_steps) else {}
            frame_url = None
            for fr in step.frames:
                key = fr.storage_key_annotated or fr.storage_key_raw
                if key:
                    frame_url = _data_uri(storage, key)
                    break
            steps_out.append(
                {
                    "step_no": step.step_no,
                    "title": tr_st.get("title") or step.title,
                    "description_md": tr_st.get("description_md") or step.description_md,
                    "timestamp_sec": step.timestamp_sec,
                    "youtube_url": step.youtube_url,
                    "is_critical": bool(step.is_critical),
                    "safety_warning": tr_st.get("safety_warning") or step.safety_warning,
                    "op_box_md": tr_st.get("op_box_md") or step.op_box_md,
                    "frame_url": frame_url,
                }
            )
        sections_out.append(
            {
                "kind": section.kind,
                "title": tr_sec.get("title") or section.title,
                "body_md": tr_sec.get("body_md") if tr_sec.get("body_md") is not None else section.body_md,
                "steps": steps_out,
            }
        )

    # Glossary: match positionally against the translation's glossary.
    tr_glossary = [g for g in (translation.get("glossary") or []) if isinstance(g, dict)]
    glossary_out = []
    for g_idx, g in enumerate(manual.glossary):
        tr_g = tr_glossary[g_idx] if g_idx < len(tr_glossary) else {}
        glossary_out.append(
            {
                "term": tr_g.get("term") or g.term,
                "definition": tr_g.get("definition") or g.definition,
            }
        )

    merged_analysis = _merge_analysis(analysis, translation.get("analysis"))

    return render_stage.RenderInputs(
        manual={
            "title": translation.get("title") or manual.title,
            "doc_number": manual.doc_number,
            "manual_type": manual.manual_type,
            "language": translation.get("lang") or manual.language,
            "version": manual.version,
        },
        sections=sections_out,
        glossary=glossary_out,
        analysis=merged_analysis,
        labels=labels,
    )


def _merge_analysis(analysis: Optional[Dict], tr_analysis: Optional[Dict]) -> Optional[Dict]:
    """Overlay translated analysis strings onto the numeric analysis dict.

    Numbers (durations, costs, savings) stay as-is; only user-visible text
    (step titles, suggestion fields, category/difficulty labels) is replaced
    when the translation provides it — otherwise the ja text is kept.
    """
    if not isinstance(analysis, dict) or not analysis.get("steps"):
        return analysis
    if not isinstance(tr_analysis, dict):
        return analysis

    out = dict(analysis)
    tr_steps = [x for x in (tr_analysis.get("steps") or []) if isinstance(x, dict)]
    new_steps = []
    for i, s in enumerate(out.get("steps") or []):
        s2 = dict(s)
        if i < len(tr_steps) and tr_steps[i].get("title"):
            s2["title"] = tr_steps[i]["title"]
        new_steps.append(s2)
    out["steps"] = new_steps

    tr_sgs = [x for x in (tr_analysis.get("suggestions") or []) if isinstance(x, dict)]
    new_sgs = []
    for i, sg in enumerate(out.get("suggestions") or []):
        sg2 = dict(sg)
        if i < len(tr_sgs):
            t = tr_sgs[i]
            for key in ("title", "proposal", "rationale", "caution",
                        "expected_effect", "category_ja", "difficulty_ja"):
                if isinstance(t.get(key), str) and t[key].strip():
                    sg2[key] = t[key]
        new_sgs.append(sg2)
    out["suggestions"] = new_sgs
    return out


def _data_uri(storage, key: str) -> str:
    import base64

    try:
        raw = storage.get_bytes(key)
        b64 = base64.standard_b64encode(raw).decode("ascii")
        return f"data:image/png;base64,{b64}"
    except Exception:  # noqa: BLE001 - defensive; never crash a translated render
        return storage.url(key)


def render_translated(manual_id: str, lang: str) -> Dict[str, str]:
    """Render + persist md/html/pdf for ``lang``. Returns saved storage keys.

    Requires ``translations/{lang}.json`` to already exist (the API produces it
    before enqueuing). Never raises for a PDF failure — MD/HTML still persist.
    """
    storage = storagemod.get_storage()

    translation = _read_json(storage, storagemod.output_translation_key(manual_id, lang))
    if translation is None:
        raise RuntimeError(f"translation artifact missing for manual={manual_id} lang={lang}")
    analysis = _read_json(storage, storagemod.output_analysis_key(manual_id))
    labels = labels_for(translation.get("labels"))

    with db.session_scope() as session:
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload

        stmt = (
            select(db.Manual)
            .where(db.Manual.id == manual_id)
            .options(
                selectinload(db.Manual.sections)
                .selectinload(db.ManualSection.steps)
                .selectinload(db.ManualStep.frames),
                selectinload(db.Manual.glossary),
            )
        )
        manual = session.execute(stmt).scalar_one_or_none()
        if manual is None:
            raise RuntimeError(f"manual {manual_id} not found")

        inputs = build_translated_inputs(manual, translation, analysis, storage, labels)
        inputs.ai_label = (_read_json(storage, storagemod.output_gaps_key(manual_id)) or {}).get("ai_label")

    md = render_stage.render_markdown(inputs)
    html = render_stage.render_html(inputs)

    out: Dict[str, str] = {}
    md_key = storagemod.output_translated_render_key(manual_id, lang, "md")
    html_key = storagemod.output_translated_render_key(manual_id, lang, "html")
    storage.save_bytes(md_key, md.encode("utf-8"), content_type="text/markdown")
    storage.save_bytes(html_key, html.encode("utf-8"), content_type="text/html")
    out["md"] = md_key
    out["html"] = html_key

    try:
        pdf = render_stage.render_pdf(html)
        pdf_key = storagemod.output_translated_render_key(manual_id, lang, "pdf")
        storage.save_bytes(pdf_key, pdf, content_type="application/pdf")
        out["pdf"] = pdf_key
    except Exception as exc:  # noqa: BLE001 - PDF non-critical; MD/HTML suffice
        log.warning("translated PDF render failed for %s/%s (%s)", manual_id, lang, exc)

    return out


def _read_json(storage, key: str) -> Optional[Dict]:
    try:
        # worker の保存の部品にあるのは get_bytes だけ（exists / open は api 側にしか無い）
        data = json.loads(storage.get_bytes(key).decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        log.warning("failed to read %s", key, exc_info=True)
        return None
