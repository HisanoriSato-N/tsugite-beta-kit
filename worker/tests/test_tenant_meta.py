"""worker がマニュアルを作った時点で会社・下書きを入れる（動画の流れ・文書の流れ共通）。

- 会社のジョブ → 行を作ったその場で会社・下書き・フォルダ・タグが入る（api が読むまでの「誰でも見られる」隙間をなくす）
- 会社の情報が無いジョブ（昔の共有 URL のもの）→ 何も変えない（会社なし・公開のまま開ける）
- 動画の流れ（pipeline）でも、マニュアルの行を作った直後・最初の commit より前に呼んでいる
"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text


@pytest.fixture()
def session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from logimanual import db

    engine = create_engine("sqlite://")
    db.Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE jobs ADD COLUMN meta_json TEXT"))
        for col in ("tenant_id TEXT", "status TEXT NOT NULL DEFAULT 'published'", "folder_site TEXT",
                    "folder_process TEXT", "worker_name TEXT", "tags TEXT"):
            conn.execute(text(f"ALTER TABLE manuals ADD COLUMN {col}"))
    S = sessionmaker(bind=engine, expire_on_commit=False)
    with S() as s:
        yield s


def _job_and_manual(session, meta):
    from logimanual import db

    video = db.Video(filename="w.mp4", storage_key="videos/v/source.mp4", status="uploaded")
    session.add(video)
    session.flush()
    job = db.Job(video_id=video.id, status="structuring", progress_pct=45)
    session.add(job)
    session.flush()
    if meta is not None:
        session.execute(text("UPDATE jobs SET meta_json = :m WHERE id = :id"),
                        {"m": json.dumps(meta, ensure_ascii=False), "id": job.id.hex})
    m = db.Manual(job_id=job.id, title="箱の組み立て")
    session.add(m)
    session.flush()
    return job, m


def test_company_job_gets_company_and_draft_at_creation(session):
    from logimanual.tenant_meta import apply_job_tenant

    tid = "11111111-2222-3333-4444-555555555555"
    job, m = _job_and_manual(session, {"tenant_id": tid, "folder_site": "倉庫", "folder_process": "梱包",
                                       "worker_name": "佐々木", "tags": ["新人", " ", "梱包"]})
    assert apply_job_tenant(session, job, m.id) is True
    session.commit()
    row = session.execute(text("SELECT tenant_id, status, folder_site, folder_process, worker_name, tags "
                               "FROM manuals")).one()
    assert row[0] == uuid.UUID(tid).hex and row[1] == "draft"
    assert row[2:5] == ("倉庫", "梱包", "佐々木")
    assert json.loads(row[5]) == ["新人", "梱包"]


def test_job_without_company_keeps_old_public_behaviour(session):
    from logimanual.tenant_meta import apply_job_tenant

    for meta in (None, {}, {"title": "昔のもの"}, {"tenant_id": "uuid ではない"}):
        job, m = _job_and_manual(session, meta)
        assert apply_job_tenant(session, job, m.id) is False
    session.commit()
    rows = session.execute(text("SELECT tenant_id, status FROM manuals")).all()
    assert rows and all(r[0] is None and r[1] == "published" for r in rows)


def test_video_pipeline_writes_company_before_its_first_commit():
    src = (Path(__file__).resolve().parents[1] / "logimanual" / "pipeline.py").read_text(encoding="utf-8")
    created = src.index("manual = db.Manual(")
    call = src.index("apply_job_tenant(session, job, manual.id)", created)
    first_commit = src.index("session.commit()", created)
    assert created < call < first_commit
    assert re.search(r"^from \.tenant_meta import apply_job_tenant$", src, re.M)


def test_document_importer_uses_the_same_helper():
    src = (Path(__file__).resolve().parents[1] / "logimanual" / "docimport" / "importer.py").read_text(encoding="utf-8")
    assert "apply_job_tenant(session, job, manual.id)" in src
    assert "UPDATE manuals SET tenant_id" not in src  # 書き込み方は1か所（tenant_meta）だけ
