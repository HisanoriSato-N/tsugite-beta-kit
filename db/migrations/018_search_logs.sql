-- LogiManual migration 018 — 「検索の記録」
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等・追加のみ）:
--   psql "$DATABASE_URL" -f db/migrations/018_search_logs.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。
-- ※ api の起動時に自動で当たる（何度流しても同じ結果になる）。
--
-- 新しい表を1つ足すだけ。既存の表・列・行には触れない。

-- 横断検索の言葉の記録（会社ごと。ログイン中の検索だけ）。管理者の「検索の記録」画面で使う
CREATE TABLE IF NOT EXISTS search_logs (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id          UUID REFERENCES app_users(id) ON DELETE SET NULL,
    query            TEXT NOT NULL,
    normalized       TEXT NOT NULL,
    result_count     INTEGER NOT NULL DEFAULT 0,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_search_logs_tenant ON search_logs(tenant_id, created_at);
