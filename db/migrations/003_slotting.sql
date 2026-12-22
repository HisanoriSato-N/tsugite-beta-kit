-- LogiManual migration 003 — ⑤ ロケーション最適化（スロッティング）
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/003_slotting.sql
-- api は起動時にも db/migrations/*.sql 相当の DDL を冪等実行する（app/bootstrap.py）。

CREATE TABLE IF NOT EXISTS locations (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id    UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    code         TEXT NOT NULL,
    zone         TEXT,
    aisle        TEXT,
    bay          TEXT,
    level        INTEGER,
    position     INTEGER,
    storage_type TEXT NOT NULL DEFAULT 'case'
                 CHECK (storage_type IN ('pallet','case','piece')),
    io_distance  DOUBLE PRECISION NOT NULL DEFAULT 0,
    capacity     INTEGER NOT NULL DEFAULT 1,
    hazard_flags TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_locations_center ON locations(center_id);
