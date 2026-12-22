-- LogiManual migration 013 — W8 段3 ABC 分析のセンター横断化（索引のみ）
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/013_abc_index.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。
-- センターの全取込を出荷日の期間で読む（GET /abc・需要予測・棚最適化）ための索引。
-- テーブル・列は変えない。

CREATE INDEX IF NOT EXISTS idx_shipments_center_date ON shipments(center_id, ship_date);
CREATE INDEX IF NOT EXISTS idx_shipment_lines_item ON shipment_lines(item_code);
