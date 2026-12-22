-- LogiManual migration 006 — W1 サンプルデータ（架空センター）の目印
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/006_demo_seed.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。
-- NULL = 通常のセンター。値あり = 「サンプルデータを入れて試す」で作ったセンター（中身の版）。

ALTER TABLE centers ADD COLUMN IF NOT EXISTS demo_seed_version TEXT;
