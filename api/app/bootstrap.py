"""起動時の冪等マイグレーション。

db/schema.sql は Postgres の初回 init 時にしか適用されないため、既に稼働中の
本番/ステージング DB に新テーブル（物流ABC 見積もり・WMS・スロッティング）が
存在しない。ここで ``CREATE TABLE IF NOT EXISTS`` 相当の DDL を起動時に冪等実行し、
デプロイだけで新機能が使えるようにする（手動 psql 不要）。

安全策:
- PostgreSQL 以外（SQLite テスト等）ではスキップ（PG専用構文を投げない）。
- 文ごとに try/except。1文の失敗が起動を止めない。
- すべて IF NOT EXISTS。既存テーブル/インデックスには一切触れない。

正本は db/migrations/001〜014_*.sql。両者を必ず一致させること。
"""
from __future__ import annotations

import logging

from sqlalchemy import text

from .db import engine

log = logging.getLogger("logimanual.api.bootstrap")

# db/migrations/001_ops_masters.sql 〜 014_item_master.sql と一致。
_DDL = r"""
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

CREATE TABLE IF NOT EXISTS centers (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            TEXT NOT NULL,
    hourly_rate_jpy INTEGER NOT NULL DEFAULT 1200,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS activities (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id         UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    code              TEXT,
    name              TEXT NOT NULL,
    uom               TEXT NOT NULL DEFAULT 'オーダー',
    strain            TEXT NOT NULL DEFAULT 'normal'
                      CHECK (strain IN ('light','normal','heavy','cold')),
    net_sec           DOUBLE PRECISION NOT NULL DEFAULT 0,
    allowance_pct     DOUBLE PRECISION NOT NULL DEFAULT 0.20,
    std_sec           DOUBLE PRECISION NOT NULL DEFAULT 0,
    material_cost_jpy DOUBLE PRECISION NOT NULL DEFAULT 0,
    source_manual_id  UUID REFERENCES manuals(id) ON DELETE SET NULL,
    sample_n          INTEGER,
    cv                DOUBLE PRECISION,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_activities_center ON activities(center_id);

CREATE TABLE IF NOT EXISTS cost_pools (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id   UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL
                CHECK (kind IN ('labor','space','equipment','material','overhead')),
    name        TEXT NOT NULL,
    amount_jpy  DOUBLE PRECISION NOT NULL DEFAULT 0,
    period      TEXT,
    alloc_basis TEXT NOT NULL DEFAULT 'time'
                CHECK (alloc_basis IN ('time','area','runtime','usage','headcount','revenue')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_cost_pools_center ON cost_pools(center_id);

CREATE TABLE IF NOT EXISTS quotes (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id          UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    customer           TEXT,
    sheet_json         JSONB,
    per_unit_cost_jpy  DOUBLE PRECISION,
    per_unit_price_jpy DOUBLE PRECISION,
    total_jpy          DOUBLE PRECISION,
    margin_pct         DOUBLE PRECISION,
    cost_ratio         DOUBLE PRECISION,
    monthly_qty        DOUBLE PRECISION,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_quotes_center ON quotes(center_id);

CREATE TABLE IF NOT EXISTS quote_lines (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    quote_id      UUID NOT NULL REFERENCES quotes(id) ON DELETE CASCADE,
    activity_id   UUID REFERENCES activities(id) ON DELETE SET NULL,
    label         TEXT NOT NULL,
    occurrences   DOUBLE PRECISION NOT NULL DEFAULT 0,
    unit_rate_jpy DOUBLE PRECISION NOT NULL DEFAULT 0,
    planned_sec   DOUBLE PRECISION NOT NULL DEFAULT 0,
    amount_jpy    DOUBLE PRECISION NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_quote_lines_quote ON quote_lines(quote_id);

CREATE TABLE IF NOT EXISTS wms_imports (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id    UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    filename     TEXT,
    encoding     TEXT,
    delimiter    TEXT,
    row_count    INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'done',
    mapped_by    TEXT,
    mapping_json JSONB,
    summary_json JSONB,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_wms_imports_center ON wms_imports(center_id);

CREATE TABLE IF NOT EXISTS shipments (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    import_id    UUID NOT NULL REFERENCES wms_imports(id) ON DELETE CASCADE,
    center_id    UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    ship_date    TEXT,
    order_no     TEXT,
    store_code   TEXT,
    carrier_code TEXT
);
CREATE INDEX IF NOT EXISTS idx_shipments_import ON shipments(import_id);

CREATE TABLE IF NOT EXISTS shipment_lines (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    shipment_id   UUID NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
    item_code     TEXT,
    item_name     TEXT,
    qty           DOUBLE PRECISION NOT NULL DEFAULT 0,
    uom           TEXT,
    wrap_flag     BOOLEAN NOT NULL DEFAULT FALSE,
    insert_count  INTEGER NOT NULL DEFAULT 0,
    split_unit    INTEGER NOT NULL DEFAULT 0,
    location_code TEXT,
    worker_code   TEXT,
    lot           TEXT,
    expiry        TEXT
);
CREATE INDEX IF NOT EXISTS idx_shipment_lines_shipment ON shipment_lines(shipment_id);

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
    x            DOUBLE PRECISION,
    y            DOUBLE PRECISION,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_locations_center ON locations(center_id);

ALTER TABLE centers   ADD COLUMN IF NOT EXISTS layout_json JSONB;
ALTER TABLE locations ADD COLUMN IF NOT EXISTS x DOUBLE PRECISION;
ALTER TABLE locations ADD COLUMN IF NOT EXISTS y DOUBLE PRECISION;

CREATE TABLE IF NOT EXISTS daily_revenues (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id  UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    date       TEXT NOT NULL,
    amount_jpy DOUBLE PRECISION NOT NULL DEFAULT 0,
    UNIQUE (center_id, date)
);
CREATE INDEX IF NOT EXISTS idx_daily_revenues_center ON daily_revenues(center_id);

ALTER TABLE centers ADD COLUMN IF NOT EXISTS demo_seed_version TEXT;

ALTER TABLE quote_lines ADD COLUMN IF NOT EXISTS code TEXT;
ALTER TABLE quote_lines ADD COLUMN IF NOT EXISTS line_no INTEGER;
ALTER TABLE quotes ADD COLUMN IF NOT EXISTS missing_codes JSONB;

CREATE TABLE IF NOT EXISTS forecast_item_params (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id       UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    item_code       TEXT NOT NULL,
    item_name       TEXT,
    on_hand         DOUBLE PRECISION,
    on_order_json   JSONB,
    lead_time_weeks INTEGER NOT NULL DEFAULT 2,
    lot_size        DOUBLE PRECISION NOT NULL DEFAULT 1,
    unit_price_jpy  DOUBLE PRECISION,
    sec_per_unit    DOUBLE PRECISION,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (center_id, item_code)
);
CREATE INDEX IF NOT EXISTS idx_forecast_item_params_center ON forecast_item_params(center_id);

CREATE TABLE IF NOT EXISTS inventory_snapshots (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id  UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    item_code  TEXT NOT NULL,
    date       TEXT NOT NULL,
    on_hand    DOUBLE PRECISION NOT NULL DEFAULT 0,
    stockout   BOOLEAN NOT NULL DEFAULT FALSE,
    source     TEXT,
    UNIQUE (center_id, item_code, date)
);
CREATE INDEX IF NOT EXISTS idx_inventory_snapshots_center ON inventory_snapshots(center_id);

CREATE TABLE IF NOT EXISTS promo_events (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id   UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    item_code   TEXT,
    week_start  TEXT NOT NULL,
    intensity   DOUBLE PRECISION NOT NULL DEFAULT 100,
    note        TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_promo_events_center ON promo_events(center_id);

CREATE TABLE IF NOT EXISTS learners (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name        TEXT NOT NULL,
    team        TEXT,
    code        TEXT,
    email       TEXT,
    active      BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_learners_code ON learners(code);
CREATE INDEX IF NOT EXISTS idx_learners_team ON learners(team);

CREATE TABLE IF NOT EXISTS learning_assignments (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    manual_id       UUID NOT NULL REFERENCES manuals(id) ON DELETE CASCADE,
    learner_id      UUID NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    due_date        TEXT,
    assigned_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    viewed_at       TIMESTAMPTZ,
    completed_at    TIMESTAMPTZ,
    best_score      INTEGER,
    best_total      INTEGER,
    certificate_no  TEXT,
    UNIQUE (manual_id, learner_id)
);
CREATE INDEX IF NOT EXISTS idx_learning_assignments_manual ON learning_assignments(manual_id);
CREATE INDEX IF NOT EXISTS idx_learning_assignments_learner ON learning_assignments(learner_id);

CREATE TABLE IF NOT EXISTS learning_attempts (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    assignment_id  UUID NOT NULL REFERENCES learning_assignments(id) ON DELETE CASCADE,
    kind           TEXT NOT NULL CHECK (kind IN ('view','quiz')),
    score          INTEGER,
    total          INTEGER,
    passed         BOOLEAN,
    answers_json   JSONB,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_learning_attempts_assignment ON learning_attempts(assignment_id);

CREATE TABLE IF NOT EXISTS learning_reminders (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    assignment_id  UUID NOT NULL REFERENCES learning_assignments(id) ON DELETE CASCADE,
    style          TEXT NOT NULL DEFAULT 'line' CHECK (style IN ('line','mail')),
    message        TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT '未接続(skip)',
    created_on     TEXT NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (assignment_id, created_on, style)
);
CREATE INDEX IF NOT EXISTS idx_learning_reminders_assignment ON learning_reminders(assignment_id);

ALTER TABLE activities ADD COLUMN IF NOT EXISTS driver_json JSONB;

ALTER TABLE activities ADD COLUMN IF NOT EXISTS observations_json JSONB;
ALTER TABLE activities ADD COLUMN IF NOT EXISTS rating DOUBLE PRECISION;
ALTER TABLE activities ADD COLUMN IF NOT EXISTS required_n INTEGER;
ALTER TABLE activities ADD COLUMN IF NOT EXISTS observed_at TIMESTAMPTZ;

ALTER TABLE wms_imports ADD COLUMN IF NOT EXISTS file_sha256 TEXT;
CREATE INDEX IF NOT EXISTS idx_wms_imports_sha ON wms_imports(center_id, file_sha256);

CREATE INDEX IF NOT EXISTS idx_shipments_center_date ON shipments(center_id, ship_date);
CREATE INDEX IF NOT EXISTS idx_shipment_lines_item ON shipment_lines(item_code);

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

ALTER TABLE quote_lines ADD COLUMN IF NOT EXISTS std_sec DOUBLE PRECISION;
"""


def run_startup_migrations() -> None:
    """PostgreSQL 稼働時のみ、新機能テーブルを冪等作成する。失敗しても起動は止めない。"""
    if engine.dialect.name != "postgresql":
        log.info("bootstrap: non-postgres dialect (%s); skipping DDL", engine.dialect.name)
        return
    statements = [s.strip() for s in _DDL.split(";") if s.strip()]
    applied = 0
    # 文ごとに独立トランザクション: 1文が失敗しても（Postgresはエラーで
    # トランザクションが中断するため）後続を巻き添えにしない。
    for stmt in statements:
        try:
            with engine.begin() as conn:
                conn.execute(text(stmt))
            applied += 1
        except Exception:  # noqa: BLE001 - IF NOT EXISTS so failures are non-fatal
            log.warning("bootstrap: statement failed (continuing)", exc_info=True)
    log.info("bootstrap: applied %d/%d DDL statements", applied, len(statements))
