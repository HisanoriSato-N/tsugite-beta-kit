-- LogiManual migration 002 — ④ WMS連携（AI柔軟マッピング）
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/002_wms.sql
-- db/schema.sql の対応ブロックと1:1で一致させること。

CREATE TABLE IF NOT EXISTS wms_imports (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id    UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    filename     TEXT,
    encoding     TEXT,
    delimiter    TEXT,
    row_count    INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'done',
    mapped_by    TEXT,
    mapping_json JSONB,
    summary_json JSONB,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_wms_imports_center ON wms_imports(center_id);

CREATE TABLE IF NOT EXISTS shipments (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    import_id    UUID NOT NULL REFERENCES wms_imports(id) ON DELETE CASCADE,
    center_id    UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    ship_date    TEXT,
    order_no     TEXT,
    store_code   TEXT,
    carrier_code TEXT
);
CREATE INDEX IF NOT EXISTS idx_shipments_import ON shipments(import_id);

CREATE TABLE IF NOT EXISTS shipment_lines (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    shipment_id   UUID NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
    item_code     TEXT,
    item_name     TEXT,
    qty           DOUBLE PRECISION NOT NULL DEFAULT 0,
    uom           TEXT,
    wrap_flag     BOOLEAN NOT NULL DEFAULT FALSE,
    insert_count  INTEGER NOT NULL DEFAULT 0,
    split_unit    INTEGER NOT NULL DEFAULT 0,
    location_code TEXT,
    worker_code   TEXT,
    lot           TEXT,
    expiry        TEXT
);
CREATE INDEX IF NOT EXISTS idx_shipment_lines_shipment ON shipment_lines(shipment_id);
