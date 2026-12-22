-- LogiManual migration 010 — W5 段2 フルコストの費目別配賦
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/010_cost_drivers.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。
-- driver_json: 費目を作業へ振り分けるための数値（すべて任意・月あたり）。旧行は NULL（＝作業時間で配賦）。
--   {"area_m2": 120, "runtime_h": 40, "usage": 500, "headcount": 2.5, "revenue_jpy": 800000, "monthly_volume": 12000}

ALTER TABLE activities ADD COLUMN IF NOT EXISTS driver_json JSONB;
