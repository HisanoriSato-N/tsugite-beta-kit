-- LogiManual migration 017 — 「AIに質問」と「文書からマニュアル」
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等・追加のみ）:
--   psql "$DATABASE_URL" -f db/migrations/017_qa_and_documents.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。
-- ※ api の起動時に自動で当たる（何度流しても同じ結果になる）。
--
-- 既存のマニュアルは source_kind = 'video' のまま。既存の行・列には触れない。

-- AIに質問の記録（質問・答え・出典・見つからなかったか）。後で「検索の記録」に使う
CREATE TABLE IF NOT EXISTS qa_logs (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id          UUID REFERENCES app_users(id) ON DELETE SET NULL,
    question         TEXT NOT NULL,
    answer           TEXT,
    citations        JSONB,
    found            BOOLEAN NOT NULL DEFAULT FALSE,
    mode             TEXT NOT NULL DEFAULT 'ai'
                     CHECK (mode IN ('ai','search_only','not_found','error')),
    candidate_count  INTEGER NOT NULL DEFAULT 0,
    model            TEXT,
    input_tokens     INTEGER,
    output_tokens    INTEGER,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_qa_logs_tenant ON qa_logs(tenant_id, created_at);

-- 会社ごとの1日の質問数の上限（NULL = 既定値。api の QA_DAILY_LIMIT）
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS qa_daily_limit INTEGER;

-- 文書から作ったマニュアルの印と、元の文書の情報（ページ画像・手順ごとの元のページ）
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS source_kind TEXT NOT NULL DEFAULT 'video' CHECK (source_kind IN ('video','document'));
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS source_meta JSONB;
