-- LogiManual migration 004 — ⑤ フロアマップ座標・I/O点
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/004_floor_map.sql
-- api は起動時にも同等の ALTER を冪等実行する（app/bootstrap.py）。

ALTER TABLE centers   ADD COLUMN IF NOT EXISTS layout_json JSONB;
ALTER TABLE locations ADD COLUMN IF NOT EXISTS x DOUBLE PRECISION;
ALTER TABLE locations ADD COLUMN IF NOT EXISTS y DOUBLE PRECISION;
