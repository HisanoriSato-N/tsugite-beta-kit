-- LogiManual migration 008 — W2 段4 需要予測
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/008_forecast.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。
-- forecast_item_params: 品目ごとの在庫・入荷予定・リードタイム・発注単位・単価・作業秒。
-- inventory_snapshots: 在庫CSVの取込値（日付×品目）。在庫0または欠品フラグの週は学習から外す。
-- promo_events: 販促（過去=実績、未来=予定）。item_code NULL は全品目。

CREATE TABLE IF NOT EXISTS forecast_item_params (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id       UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    item_code       TEXT NOT NULL,
    item_name       TEXT,
    on_hand         DOUBLE PRECISION,
    on_order_json   JSONB,
    lead_time_weeks INTEGER NOT NULL DEFAULT 2,
    lot_size        DOUBLE PRECISION NOT NULL DEFAULT 1,
    unit_price_jpy  DOUBLE PRECISION,
    sec_per_unit    DOUBLE PRECISION,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (center_id, item_code)
);
CREATE INDEX IF NOT EXISTS idx_forecast_item_params_center ON forecast_item_params(center_id);

CREATE TABLE IF NOT EXISTS inventory_snapshots (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id  UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    item_code  TEXT NOT NULL,
    date       TEXT NOT NULL,
    on_hand    DOUBLE PRECISION NOT NULL DEFAULT 0,
    stockout   BOOLEAN NOT NULL DEFAULT FALSE,
    source     TEXT,
    UNIQUE (center_id, item_code, date)
);
CREATE INDEX IF NOT EXISTS idx_inventory_snapshots_center ON inventory_snapshots(center_id);

CREATE TABLE IF NOT EXISTS promo_events (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id   UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    item_code   TEXT,
    week_start  TEXT NOT NULL,
    intensity   DOUBLE PRECISION NOT NULL DEFAULT 100,
    note        TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_promo_events_center ON promo_events(center_id);
