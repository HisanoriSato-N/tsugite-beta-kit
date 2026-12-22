-- LogiManual migration 005 — ⑨ 日次売上/請求（原価率算出）
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/005_revenue.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。

CREATE TABLE IF NOT EXISTS daily_revenues (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id  UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    date       TEXT NOT NULL,
    amount_jpy DOUBLE PRECISION NOT NULL DEFAULT 0,
    UNIQUE (center_id, date)
);
CREATE INDEX IF NOT EXISTS idx_daily_revenues_center ON daily_revenues(center_id);
