"""テスト共通の土台（W11）。

- ``client``: インメモリ SQLite ＋ 一時ストレージ ＋ RQ スタブの TestClient。
- SQLite は既定で外部キーを無視するため、接続ごとに ``PRAGMA foreign_keys=ON`` を
  実行して本番 Postgres と同じく FK（ON DELETE CASCADE / SET NULL）を効かせる。
  これで「本番では消えるが SQLite テストでは残る」カスケード漏れを検出できる。
- ``StaticPool`` なので接続は1本。リスナーは ``create_all`` の前に登録する。
"""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# client を使わないテスト（スキーマ整合など）が app.db を import しても
# psycopg2 を要求しないよう、未設定なら SQLite を既定にする（本番値は上書きしない）。
os.environ.setdefault("DATABASE_URL", "sqlite://")


def make_test_engine():
    """FK 強制つきのインメモリ SQLite エンジンを作る（スキーマは ORM から作成）。"""
    from app.db import Base

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _record):  # noqa: ANN001
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    return engine


def _login_by_default(c, TestingSession):
    """ログイン必須化の前に書かれた試験のため、既定で「試験の会社」の管理者としてログインする。

    - client の既定のヘッダーに、その管理者のトークンを付ける（試験の中で headers= を渡せば上書きできる）。
    - 試験が直接 DB に入れるマニュアル・ジョブ・プロジェクト・センター・受講者は、その会社のものとして入れる
      （導入前の「会社なし」のマニュアルは誰も直せなくなったため。会社なしの扱いそのものは
      ANON_CLIENT = True の試験ファイル＝test_login_required.py などで確かめる）。
    戻り値は後片付けの関数。
    """
    from app.auth import hash_password, issue_session
    from app.db import AppUser, Center, Job, Learner, Manual, Project, Tenant
    from app.ownership import project_name_for, tenant_of_project

    with TestingSession() as db:
        t = Tenant(name="試験の会社")
        db.add(t)
        db.flush()
        u = AppUser(tenant_id=t.id, email="tester@example.com", display_name="試験 太郎",
                    role="admin", password_hash=hash_password("password123"))
        db.add(u)
        db.commit()
        token = issue_session(db, u)
        tid = t.id
    c.headers["Authorization"] = f"Bearer {token}"
    c.default_tenant_id = tid  # type: ignore[attr-defined]
    c.default_token = token  # type: ignore[attr-defined]

    def _manual(mapper, conn, target):  # noqa: ANN001
        if target.tenant_id is None:
            target.tenant_id = tid

    def _job(mapper, conn, target):  # noqa: ANN001
        meta = dict(target.meta_json or {})
        if not meta.get("tenant_id"):
            meta["tenant_id"] = str(tid)
            target.meta_json = meta

    def _project(mapper, conn, target):  # noqa: ANN001
        if tenant_of_project(target) is None:
            target.name = project_name_for(tid, target.name or "")

    # センター・受講者（作業単価・予測・教育）も会社ごとに分けた（migration 019）ため、
    # 試験が直接 DB に入れるものは「試験の会社」のものとして入れる。
    hooks = [(Manual, _manual), (Job, _job), (Project, _project), (Center, _manual), (Learner, _manual)]
    for cls, fn in hooks:
        event.listen(cls, "before_insert", fn)

    def undo():
        for cls, fn in hooks:
            event.remove(cls, "before_insert", fn)

    return undo


@pytest.fixture()
def client(tmp_path, monkeypatch, request):
    # Point storage at a temp dir before importing app modules that read settings.
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir()
    # SQLite avoids importing the psycopg2 dialect when app.db builds its engine.
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("UPLOAD_TMP_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024))

    # Reset cached settings / singletons.
    from app import config, storage as storage_mod

    config.get_settings.cache_clear()
    config.settings = config.get_settings()
    storage_mod._backend = None
    storage_mod._staging = None
    # config.settings is read at import in submodules; refresh the references.
    storage_mod.settings = config.settings

    from app import db as db_mod
    from app.db import get_db

    # In-memory SQLite shared across connections (FK enforced, see make_test_engine).
    engine = make_test_engine()
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    # The SSE endpoint uses SessionLocal directly; repoint it too.
    db_mod.SessionLocal = TestingSession

    # Stub the queue so create_job never reaches Redis. Capture enqueues.
    enqueued: list[str] = []
    import app.routers.jobs as jobs_router

    def fake_enqueue(job_id: str) -> str:
        enqueued.append(job_id)
        return job_id

    monkeypatch.setattr(jobs_router, "enqueue_pipeline", fake_enqueue)

    from app.main import app

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    c = TestClient(app)
    c.enqueued = enqueued  # type: ignore[attr-defined]
    c.SessionLocal = TestingSession  # type: ignore[attr-defined]
    c.storage_dir = storage_dir  # type: ignore[attr-defined]
    c.engine = engine  # type: ignore[attr-defined]
    undo = None
    if not getattr(request.module, "ANON_CLIENT", False):
        undo = _login_by_default(c, TestingSession)
    try:
        yield c
    finally:
        if undo is not None:
            undo()
        app.dependency_overrides.clear()
