-- LogiManual migration 007 — W4 見積内訳書・履歴・再取得の欠落修正
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/007_quote_detail.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。
-- code: 明細の作業コード（PICK-CASE など）。旧行は NULL（取得時に作業マスタ・表示名から逆引き）。
-- line_no: 明細の並び順（1始まり）。旧行は NULL（id 順）。
-- missing_codes: 未登録で見積から外した作業コードの配列。旧行は NULL（[] として返す）。

ALTER TABLE quote_lines ADD COLUMN IF NOT EXISTS code TEXT;
ALTER TABLE quote_lines ADD COLUMN IF NOT EXISTS line_no INTEGER;
ALTER TABLE quotes ADD COLUMN IF NOT EXISTS missing_codes JSONB;
