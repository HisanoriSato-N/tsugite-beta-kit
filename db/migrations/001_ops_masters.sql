-- LogiManual migration 001 — 物流ABC 見積もりエンジン マスタ（P0）
--
-- db/schema.sql は Postgres の初回 init 時にしか適用されないため、既に稼働中の
-- 本番/ステージング DB には この冪等スクリプトを手動で1回適用する:
--
--   psql "$DATABASE_URL" -f db/migrations/001_ops_masters.sql
--
-- すべて CREATE ... IF NOT EXISTS なので再実行しても安全。db/schema.sql の
-- 対応ブロックと1:1で一致させること（片方だけ変更しない）。

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

CREATE TABLE IF NOT EXISTS centers (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            TEXT NOT NULL,
    hourly_rate_jpy INTEGER NOT NULL DEFAULT 1200,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS activities (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id         UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    code              TEXT,
    name              TEXT NOT NULL,
    uom               TEXT NOT NULL DEFAULT 'オーダー',
    strain            TEXT NOT NULL DEFAULT 'normal'
                      CHECK (strain IN ('light','normal','heavy','cold')),
    net_sec           DOUBLE PRECISION NOT NULL DEFAULT 0,
    allowance_pct     DOUBLE PRECISION NOT NULL DEFAULT 0.20,
    std_sec           DOUBLE PRECISION NOT NULL DEFAULT 0,
    material_cost_jpy DOUBLE PRECISION NOT NULL DEFAULT 0,
    source_manual_id  UUID REFERENCES manuals(id) ON DELETE SET NULL,
    sample_n          INTEGER,
    cv                DOUBLE PRECISION,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_activities_center ON activities(center_id);

CREATE TABLE IF NOT EXISTS cost_pools (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id   UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL
                CHECK (kind IN ('labor','space','equipment','material','overhead')),
    name        TEXT NOT NULL,
    amount_jpy  DOUBLE PRECISION NOT NULL DEFAULT 0,
    period      TEXT,
    alloc_basis TEXT NOT NULL DEFAULT 'time'
                CHECK (alloc_basis IN ('time','area','runtime','usage','headcount','revenue')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_cost_pools_center ON cost_pools(center_id);

CREATE TABLE IF NOT EXISTS quotes (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id          UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    customer           TEXT,
    sheet_json         JSONB,
    per_unit_cost_jpy  DOUBLE PRECISION,
    per_unit_price_jpy DOUBLE PRECISION,
    total_jpy          DOUBLE PRECISION,
    margin_pct         DOUBLE PRECISION,
    cost_ratio         DOUBLE PRECISION,
    monthly_qty        DOUBLE PRECISION,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_quotes_center ON quotes(center_id);

CREATE TABLE IF NOT EXISTS quote_lines (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    quote_id      UUID NOT NULL REFERENCES quotes(id) ON DELETE CASCADE,
    activity_id   UUID REFERENCES activities(id) ON DELETE SET NULL,
    label         TEXT NOT NULL,
    occurrences   DOUBLE PRECISION NOT NULL DEFAULT 0,
    unit_rate_jpy DOUBLE PRECISION NOT NULL DEFAULT 0,
    planned_sec   DOUBLE PRECISION NOT NULL DEFAULT 0,
    amount_jpy    DOUBLE PRECISION NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_quote_lines_quote ON quote_lines(quote_id);
