"""編集後の作り直し。生成時と同じ _render を DB の今の中身で呼ぶ。"""
from __future__ import annotations

import json
import logging
from typing import Dict, Optional

from . import db
from . import storage as storagemod

log = logging.getLogger("logimanual.rerender")


def _read_json(storage, key: str) -> Optional[Dict]:
    """保存した JSON（作業分析など）を読む。無ければ None。

    保存の部品（LocalStorage・S3Storage）には get_bytes しか無い。前は exists・open を呼んでいて
    いつも AttributeError → None になり、作り直した PDF・MD・HTML から作業時間・コスト分析が消えていた。
    """
    try:
        raw = storage.get_bytes(key)
    except Exception:  # noqa: BLE001 - まだ作っていない（無い）ときは静かに None
        log.info("no stored json at %s", key)
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        log.warning("failed to parse %s", key, exc_info=True)
        return None
    return data if isinstance(data, dict) else None


def rerender(manual_id: str) -> Dict[str, str]:
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from .pipeline import _render

    storage = storagemod.get_storage()
    analysis = _read_json(storage, storagemod.output_analysis_key(manual_id))
    gaps = _read_json(storage, storagemod.output_gaps_key(manual_id))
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
        _render(session, storage, manual, manual_id, analysis=analysis, gaps=gaps)
    log.info("rerendered manual %s", manual_id)
    return {"manual_id": manual_id, "status": "rendered"}
