"""編集後の作り直し。生成時と同じ _render を DB の今の中身で呼ぶ。"""
from __future__ import annotations

import json
import logging
from typing import Dict, Optional

from . import db
from . import storage as storagemod

log = logging.getLogger("logimanual.rerender")


def _read_json(storage, key: str) -> Optional[Dict]:
    try:
        if not storage.exists(key):
            return None
        with storage.open(key) as fh:
            data = json.loads(fh.read().decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        log.warning("failed to read %s", key, exc_info=True)
        return None


def rerender(manual_id: str) -> Dict[str, str]:
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from .pipeline import _render

    storage = storagemod.get_storage()
    analysis = _read_json(storage, storagemod.output_analysis_key(manual_id))
    with db.session_scope() as session:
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
        # 並べ替えの後でも正しい順で出すため、order_idx で並べ直す
        manual.sections.sort(key=lambda s: s.order_idx)
        for s in manual.sections:
            s.steps.sort(key=lambda st: st.order_idx)
        _render(session, storage, manual, manual_id, analysis=analysis)
    log.info("rerendered manual %s", manual_id)
    return {"manual_id": manual_id, "status": "rendered"}
