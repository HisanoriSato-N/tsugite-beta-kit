-- LogiManual migration 011 — W6 段2 標準時間マスタの完成（実測から標準時間を作る）
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/011_activity_observations.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。
-- observations_json: 実測の秒の配列（例 [21, 19.5, 22, 20]）。旧行は NULL（＝実測なし）。
-- rating: レイティング係数（1.0 = 普通の速さ）。required_n: 95%信頼・相対精度 a で必要な観測数。

ALTER TABLE activities ADD COLUMN IF NOT EXISTS observations_json JSONB;
ALTER TABLE activities ADD COLUMN IF NOT EXISTS rating DOUBLE PRECISION;
ALTER TABLE activities ADD COLUMN IF NOT EXISTS required_n INTEGER;
ALTER TABLE activities ADD COLUMN IF NOT EXISTS observed_at TIMESTAMPTZ;
