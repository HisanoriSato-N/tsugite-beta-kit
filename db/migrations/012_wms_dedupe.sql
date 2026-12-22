-- LogiManual migration 012 — W7 段2 重複取込対策（同じ WMS ファイルを二重に数えない）
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/012_wms_dedupe.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。
-- file_sha256: 取り込んだファイルのバイト列の SHA-256（16進）。旧行は NULL（＝判定しない）。
-- UNIQUE にはしない（既存データに重複があり得るため）。重複を承知で取り込んだ行は
-- status='duplicate' で残し、集計から外す（status に CHECK はないので列の変更は不要）。

ALTER TABLE wms_imports ADD COLUMN IF NOT EXISTS file_sha256 TEXT;
CREATE INDEX IF NOT EXISTS idx_wms_imports_sha ON wms_imports(center_id, file_sha256);
