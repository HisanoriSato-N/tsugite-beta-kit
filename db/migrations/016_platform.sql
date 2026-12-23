-- LogiManual migration 016 — 現場のための動画マニュアルプラットフォーム化
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等・追加のみ）:
--   psql "$DATABASE_URL" -f db/migrations/016_platform.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。
-- ※api は起動のたびにこの内容を流す（追加だけ・何度流しても同じ結果）。
--
-- 既存のマニュアルは tenant_id = NULL・status = 'published' のまま残る
-- （配布済みの共有URL・手順別QRはログインなしで今までどおり開ける）。

CREATE TABLE IF NOT EXISTS tenants (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app_users (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    email          TEXT NOT NULL UNIQUE,
    display_name   TEXT NOT NULL,
    role           TEXT NOT NULL DEFAULT 'viewer'
                   CHECK (role IN ('admin','editor','reviewer','viewer')),
    password_hash  TEXT NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_app_users_tenant ON app_users(tenant_id);

CREATE TABLE IF NOT EXISTS auth_sessions (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    token_hash  TEXT NOT NULL UNIQUE,
    expires_at  TIMESTAMPTZ NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions(user_id);

ALTER TABLE manuals ADD COLUMN IF NOT EXISTS tenant_id UUID REFERENCES tenants(id) ON DELETE SET NULL;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS folder_site TEXT;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS folder_process TEXT;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS tags JSONB;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS worker_name TEXT;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'published' CHECK (status IN ('draft','reviewed','published'));
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS revision INTEGER NOT NULL DEFAULT 1;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS reviewed_revision INTEGER;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS search_doc JSONB;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS search_rev INTEGER;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS meta_adopted BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS idx_manuals_tenant ON manuals(tenant_id, created_at);

ALTER TABLE jobs ADD COLUMN IF NOT EXISTS meta_json JSONB;

CREATE TABLE IF NOT EXISTS manual_revisions (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    manual_id      UUID NOT NULL REFERENCES manuals(id) ON DELETE CASCADE,
    revision       INTEGER NOT NULL,
    snapshot_json  JSONB NOT NULL,
    note           TEXT,
    author_id      UUID REFERENCES app_users(id) ON DELETE SET NULL,
    author_name    TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_manual_revisions_manual ON manual_revisions(manual_id, revision);

CREATE TABLE IF NOT EXISTS edit_proposals (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    manual_id         UUID NOT NULL REFERENCES manuals(id) ON DELETE CASCADE,
    target_kind       TEXT NOT NULL,
    target_id         UUID,
    instruction       TEXT NOT NULL,
    before_json       JSONB NOT NULL,
    after_json        JSONB NOT NULL,
    explanation       TEXT,
    base_revision     INTEGER NOT NULL,
    status            TEXT NOT NULL DEFAULT 'proposed'
                      CHECK (status IN ('proposed','applied','rejected')),
    applied_revision  INTEGER,
    source            TEXT NOT NULL DEFAULT 'ai',
    created_by        UUID REFERENCES app_users(id) ON DELETE SET NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_edit_proposals_manual ON edit_proposals(manual_id, created_at);

CREATE TABLE IF NOT EXISTS step_checks (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    manual_id   UUID NOT NULL REFERENCES manuals(id) ON DELETE CASCADE,
    step_id     UUID NOT NULL REFERENCES manual_steps(id) ON DELETE CASCADE,
    user_id     UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    checked_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, step_id)
);
CREATE INDEX IF NOT EXISTS idx_step_checks_manual ON step_checks(manual_id, user_id);
