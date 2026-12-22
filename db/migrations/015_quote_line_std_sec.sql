-- LogiManual migration 015 — 見積明細の「1回の標準時間」（TP-BH20-04）
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/015_quote_line_std_sec.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。
-- std_sec: 見積を作ったときに使った作業の標準時間（秒）。内訳書の「1回の標準時間」に出す。
--   旧行は NULL（内訳書は従来どおり planned_sec ÷ occurrences で出す）。

ALTER TABLE quote_lines ADD COLUMN IF NOT EXISTS std_sec DOUBLE PRECISION;
