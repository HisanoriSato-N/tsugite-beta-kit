-- LogiManual migration 014 — W9 段3 棚並べ替え提案の精度（品目マスタ：容積・危険物区分）
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/014_item_master.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。
-- unit_volume: 1出荷単位の保管容積（㎥ でも相対値でもよい）。COI（容積 ÷ 頻度）の分子。
--   未登録（NULL）の品目は 1.0 として扱う。容積は置く順番にだけ効く（棚の容量は capacity）。
-- hazard_flags: 品目が要する区分（カンマ区切り。例 "flammable"）。棚の hazard_flags と照合する。

CREATE TABLE IF NOT EXISTS item_masters (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id     UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    item_code     TEXT NOT NULL,
    item_name     TEXT,
    unit_volume   DOUBLE PRECISION,
    hazard_flags  TEXT,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (center_id, item_code)
);
CREATE INDEX IF NOT EXISTS idx_item_masters_center ON item_masters(center_id);
