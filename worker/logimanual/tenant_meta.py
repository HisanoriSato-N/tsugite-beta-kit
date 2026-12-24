"""ジョブの入力（会社・フォルダ・タグ）を、worker がマニュアルを作った時点で書き込む。

api は「マニュアルを初めて読んだとき」にもジョブの meta を写す（platform_core.adopt_job_meta）。
ただ、それまでの間はマニュアルが「会社なし・公開」＝誰でも見られる状態になる。
会社のジョブから作ったものは、worker がマニュアルの行を作ったその場で会社・下書きを入れて、隙間をなくす。

会社の情報が無いジョブ（ログインなしで作った昔のもの）は何も変えない。
すでに配っている共有 URL・QR（会社なし・公開）は今までどおり開ける。
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Dict

from sqlalchemy import text


def job_meta(session, job) -> Dict[str, Any]:
    """ジョブの入力（形式・題名など）。worker の ORM は meta_json を持たないので SQL で読む。"""
    dialect = session.get_bind().dialect.name
    jid = str(job.id) if dialect == "postgresql" else job.id.hex
    sql = "SELECT meta_json FROM jobs WHERE id = CAST(:id AS UUID)" if dialect == "postgresql" else \
        "SELECT meta_json FROM jobs WHERE id = :id"
    try:
        raw = session.execute(text(sql), {"id": jid}).scalar()
    except Exception:  # noqa: BLE001 - 列が無い古い DB でも動く
        session.rollback()
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def apply_job_tenant(session, job, manual_id) -> bool:
    """会社のジョブなら、マニュアルに会社・下書き・フォルダ・タグ・作業者を入れる。入れたら True。

    commit はしない（呼び出し側の commit に乗せて、マニュアルの行と同時に見えるようにする）。
    """
    jm = job_meta(session, job)
    tid = jm.get("tenant_id")
    if not tid:
        return False
    pg = session.get_bind().dialect.name == "postgresql"
    try:
        tid_val = str(uuid.UUID(str(tid))) if pg else uuid.UUID(str(tid)).hex
    except ValueError:
        return False
    mid_uuid = manual_id if isinstance(manual_id, uuid.UUID) else uuid.UUID(str(manual_id))
    mid = str(mid_uuid) if pg else mid_uuid.hex
    cast_json = "CAST(:tg AS JSONB)" if pg else ":tg"
    where = "WHERE id = CAST(:id AS UUID)" if pg else "WHERE id = :id"
    tags = [str(t)[:40] for t in (jm.get("tags") or []) if str(t).strip()][:30]
    session.execute(
        text(
            "UPDATE manuals SET tenant_id = " + ("CAST(:t AS UUID)" if pg else ":t") +
            ", status = 'draft', folder_site = :fs, folder_process = :fp, worker_name = :wn, "
            f"tags = {cast_json} {where}"
        ),
        {"t": tid_val, "fs": (jm.get("folder_site") or None), "fp": (jm.get("folder_process") or None),
         "wn": (jm.get("worker_name") or None), "tg": json.dumps(tags, ensure_ascii=False), "id": mid},
    )
    return True
