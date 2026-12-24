-- LogiManual canonical schema (PostgreSQL 16)
-- 動画 → ジョブ → マニュアル → セクション → ステップ → フレーム → 注釈 の階層

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- ---------- projects ----------
CREATE TABLE IF NOT EXISTS projects (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------- videos ----------
CREATE TABLE IF NOT EXISTS videos (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id   UUID REFERENCES projects(id) ON DELETE CASCADE,
    filename     TEXT NOT NULL,
    storage_key  TEXT NOT NULL,            -- videos/{id}/source.mp4
    size_bytes   BIGINT,
    duration_sec DOUBLE PRECISION,
    width        INTEGER,
    height       INTEGER,
    fps          DOUBLE PRECISION,
    status       TEXT NOT NULL DEFAULT 'uploading'
                 CHECK (status IN ('uploading','uploaded','failed')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_videos_project ON videos(project_id);

-- ---------- jobs ----------
CREATE TABLE IF NOT EXISTS jobs (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    video_id     UUID NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    status       TEXT NOT NULL DEFAULT 'queued'
                 CHECK (status IN ('queued','extracting','transcribing','structuring',
                                   'annotating','verifying','rendering','done','failed')),
    progress_pct INTEGER NOT NULL DEFAULT 0,
    stage_detail TEXT,
    error        TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_jobs_video ON jobs(video_id);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);

-- ---------- manuals ----------
CREATE TABLE IF NOT EXISTS manuals (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id      UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    doc_number  TEXT,
    manual_type TEXT NOT NULL DEFAULT 'fieldwork'
                CHECK (manual_type IN ('screen','fieldwork')),
    language    TEXT NOT NULL DEFAULT 'ja',
    version     TEXT NOT NULL DEFAULT 'v1.0',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_manuals_job ON manuals(job_id);

-- ---------- manual_sections ----------
CREATE TABLE IF NOT EXISTS manual_sections (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    manual_id  UUID NOT NULL REFERENCES manuals(id) ON DELETE CASCADE,
    order_idx  INTEGER NOT NULL,
    kind       TEXT,    -- safety | overview | tools | environment | keypoints | steps | ng | quality | troubleshooting | glossary
    title      TEXT NOT NULL,
    body_md    TEXT
);
CREATE INDEX IF NOT EXISTS idx_sections_manual ON manual_sections(manual_id, order_idx);

-- ---------- manual_steps ----------
CREATE TABLE IF NOT EXISTS manual_steps (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    section_id     UUID NOT NULL REFERENCES manual_sections(id) ON DELETE CASCADE,
    order_idx      INTEGER NOT NULL,
    step_no        TEXT,                 -- "1", "準備", "7-10" など
    title          TEXT NOT NULL,
    description_md TEXT,
    timestamp_sec  DOUBLE PRECISION,
    youtube_url    TEXT,
    is_critical    BOOLEAN NOT NULL DEFAULT FALSE,   -- ★急所★
    safety_warning TEXT,                 -- ⚠ 危険ボックス本文（任意）
    op_box_md      TEXT                  -- 「操作: ❶ … → ❷ …」
);
CREATE INDEX IF NOT EXISTS idx_steps_section ON manual_steps(section_id, order_idx);

-- ---------- frames ----------
CREATE TABLE IF NOT EXISTS frames (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    step_id               UUID NOT NULL REFERENCES manual_steps(id) ON DELETE CASCADE,
    timestamp_sec         DOUBLE PRECISION NOT NULL,
    storage_key_raw       TEXT NOT NULL,   -- frames/{job}/raw/{step}.png
    storage_key_annotated TEXT,            -- frames/{job}/annotated/{step}.png
    sharpness_score       DOUBLE PRECISION,
    width                 INTEGER,
    height                INTEGER
);
CREATE INDEX IF NOT EXISTS idx_frames_step ON frames(step_id);

-- ---------- annotations ----------
CREATE TABLE IF NOT EXISTS annotations (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    frame_id     UUID NOT NULL REFERENCES frames(id) ON DELETE CASCADE,
    marker_no    INTEGER,
    target_label TEXT,                  -- 注釈対象（『顧問先一覧』『トルクレンチ』等）
    x            INTEGER,               -- マーカー中心 x
    y            INTEGER,               -- マーカー中心 y
    bbox_x1      INTEGER,
    bbox_y1      INTEGER,
    bbox_x2      INTEGER,
    bbox_y2      INTEGER,
    source       TEXT CHECK (source IN ('ocr','llm')),
    kind         TEXT NOT NULL DEFAULT 'marker'
                 CHECK (kind IN ('marker','danger','mask')),
    verified     BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX IF NOT EXISTS idx_annotations_frame ON annotations(frame_id);

-- ---------- glossary_terms ----------
CREATE TABLE IF NOT EXISTS glossary_terms (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    manual_id  UUID NOT NULL REFERENCES manuals(id) ON DELETE CASCADE,
    term       TEXT NOT NULL,
    definition TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_glossary_manual ON glossary_terms(manual_id);

-- updated_at 自動更新
CREATE OR REPLACE FUNCTION touch_updated_at() RETURNS trigger AS $$
BEGIN NEW.updated_at = now(); RETURN NEW; END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_jobs_touch ON jobs;
CREATE TRIGGER trg_jobs_touch BEFORE UPDATE ON jobs
FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

-- =====================================================================
-- 物流ABC 見積もりエンジン マスタ（P0: ②標準時間 / ③フルコスト / ①見積もり）
-- 既存本番DBには db/migrations/001_ops_masters.sql を手動適用する。
-- =====================================================================

-- ---------- centers（テナント＝センター。既定時給と学習境界） ----------
CREATE TABLE IF NOT EXISTS centers (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            TEXT NOT NULL,
    hourly_rate_jpy INTEGER NOT NULL DEFAULT 1200,   -- 既定平均時給
    layout_json     JSONB,                           -- ⑤フロアマップ（I/O点・キャンバス設定）
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------- activities（標準時間を持つ連結可能なアクティビティ） ----------
CREATE TABLE IF NOT EXISTS activities (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id         UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    code              TEXT,                          -- PICK-CASE / WRAP / SPLIT ...
    name              TEXT NOT NULL,
    uom               TEXT NOT NULL DEFAULT 'オーダー', -- 処理単位: 回/行/個/ケース/オーダー
    strain            TEXT NOT NULL DEFAULT 'normal'
                      CHECK (strain IN ('light','normal','heavy','cold')),
    net_sec           DOUBLE PRECISION NOT NULL DEFAULT 0,   -- 正味時間(観測×レイティング)
    allowance_pct     DOUBLE PRECISION NOT NULL DEFAULT 0.20, -- 余裕率
    std_sec           DOUBLE PRECISION NOT NULL DEFAULT 0,   -- 見積用ST = net×(1+allowance)
    material_cost_jpy DOUBLE PRECISION NOT NULL DEFAULT 0,   -- 1回あたり資材費
    source_manual_id  UUID REFERENCES manuals(id) ON DELETE SET NULL,
    sample_n          INTEGER,                       -- 観測サイクル数
    cv                DOUBLE PRECISION,              -- 変動係数
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_activities_center ON activities(center_id);

-- ---------- cost_pools（費目＝原価プール。フルコスト配賦の入力） ----------
CREATE TABLE IF NOT EXISTS cost_pools (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id   UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL
                CHECK (kind IN ('labor','space','equipment','material','overhead')),
    name        TEXT NOT NULL,
    amount_jpy  DOUBLE PRECISION NOT NULL DEFAULT 0,
    period      TEXT,                                -- 例 2026-07
    alloc_basis TEXT NOT NULL DEFAULT 'time'
                CHECK (alloc_basis IN ('time','area','runtime','usage','headcount','revenue')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_cost_pools_center ON cost_pools(center_id);

-- ---------- quotes（見積もり。診断シート＋算出結果） ----------
CREATE TABLE IF NOT EXISTS quotes (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id          UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    customer           TEXT,
    sheet_json         JSONB,                        -- 診断シート回答（監査可能）
    per_unit_cost_jpy  DOUBLE PRECISION,
    per_unit_price_jpy DOUBLE PRECISION,
    total_jpy          DOUBLE PRECISION,
    margin_pct         DOUBLE PRECISION,
    cost_ratio         DOUBLE PRECISION,             -- 物流費率（貨物金額比。妥当性チェック）
    monthly_qty        DOUBLE PRECISION,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_quotes_center ON quotes(center_id);

-- ---------- quote_lines（アクティビティ別明細） ----------
CREATE TABLE IF NOT EXISTS quote_lines (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    quote_id      UUID NOT NULL REFERENCES quotes(id) ON DELETE CASCADE,
    activity_id   UUID REFERENCES activities(id) ON DELETE SET NULL,
    label         TEXT NOT NULL,
    occurrences   DOUBLE PRECISION NOT NULL DEFAULT 0,
    unit_rate_jpy DOUBLE PRECISION NOT NULL DEFAULT 0,   -- フルコスト単価
    planned_sec   DOUBLE PRECISION NOT NULL DEFAULT 0,
    amount_jpy    DOUBLE PRECISION NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_quote_lines_quote ON quote_lines(quote_id);

-- =====================================================================
-- ④ WMS連携（AI柔軟マッピング）— 任意WMSの出荷書き出しを取り込み正規化
-- 既存本番DBには db/migrations/002_wms.sql を手動適用する。
-- =====================================================================

-- ---------- wms_imports（取込ジョブ。AIが推定した列マッピングと集計を保持） ----------
CREATE TABLE IF NOT EXISTS wms_imports (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id    UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    filename     TEXT,
    encoding     TEXT,
    delimiter    TEXT,
    row_count    INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'done',   -- done / failed
    mapped_by    TEXT,                           -- llm / heuristic
    mapping_json JSONB,                          -- 正準フィールド↔元列の対応（監査可能）
    summary_json JSONB,                          -- 延べ工数・原価・ABC の集計
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_wms_imports_center ON wms_imports(center_id);

-- ---------- shipments（正規化後の出荷ヘッダ） ----------
CREATE TABLE IF NOT EXISTS shipments (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    import_id    UUID NOT NULL REFERENCES wms_imports(id) ON DELETE CASCADE,
    center_id    UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    ship_date    TEXT,                           -- 正規化 YYYY-MM-DD（不定形は原文）
    order_no     TEXT,
    store_code   TEXT,
    carrier_code TEXT
);
CREATE INDEX IF NOT EXISTS idx_shipments_import ON shipments(import_id);

-- ---------- shipment_lines（正規化後の明細＝活動へ紐付く鍵） ----------
CREATE TABLE IF NOT EXISTS shipment_lines (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    shipment_id  UUID NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
    item_code    TEXT,
    item_name    TEXT,
    qty          DOUBLE PRECISION NOT NULL DEFAULT 0,
    uom          TEXT,                           -- CS/BL/PC/PL に正規化
    wrap_flag    BOOLEAN NOT NULL DEFAULT FALSE,
    insert_count INTEGER NOT NULL DEFAULT 0,
    split_unit   INTEGER NOT NULL DEFAULT 0,
    location_code TEXT,
    worker_code  TEXT,
    lot          TEXT,
    expiry       TEXT
);
CREATE INDEX IF NOT EXISTS idx_shipment_lines_shipment ON shipment_lines(shipment_id);

-- =====================================================================
-- ⑤ ロケーション最適化（スロッティング）— db/migrations/003_slotting.sql
-- =====================================================================
CREATE TABLE IF NOT EXISTS locations (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id    UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    code         TEXT NOT NULL,                 -- 生ロケーション（住所式の自由文字列）
    zone         TEXT,
    aisle        TEXT,                          -- 列
    bay          TEXT,                          -- 連
    level        INTEGER,                       -- 段
    position     INTEGER,                       -- 間口
    storage_type TEXT NOT NULL DEFAULT 'case'
                 CHECK (storage_type IN ('pallet','case','piece')),
    io_distance  DOUBLE PRECISION NOT NULL DEFAULT 0,  -- I/O口からの距離（配置優先度の鍵）
    capacity     INTEGER NOT NULL DEFAULT 1,     -- 収容SKU数
    hazard_flags TEXT,                          -- 危険物/温度帯など（カンマ区切り・任意）
    x            DOUBLE PRECISION,              -- ⑤フロアマップ上の座標
    y            DOUBLE PRECISION,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_locations_center ON locations(center_id);

-- ---------- daily_revenues（⑨ 売上/請求。原価率＝原価÷売上の算出用） ----------
CREATE TABLE IF NOT EXISTS daily_revenues (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id  UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    date       TEXT NOT NULL,                  -- YYYY-MM-DD
    amount_jpy DOUBLE PRECISION NOT NULL DEFAULT 0,
    UNIQUE (center_id, date)
);
CREATE INDEX IF NOT EXISTS idx_daily_revenues_center ON daily_revenues(center_id);

-- ---------- W1 サンプルセンターの目印 — db/migrations/006_demo_seed.sql ----------
-- NULL = 通常のセンター。値あり = サンプル投入で作った架空センター（中身の版）。
ALTER TABLE centers ADD COLUMN IF NOT EXISTS demo_seed_version TEXT;

-- ---------- W4 見積内訳書・再取得の欠落修正 — db/migrations/007_quote_detail.sql ----------
-- code: 明細の作業コード／line_no: 明細の並び順（1始まり）／missing_codes: 未登録で外した作業コード。
ALTER TABLE quote_lines ADD COLUMN IF NOT EXISTS code TEXT;
ALTER TABLE quote_lines ADD COLUMN IF NOT EXISTS line_no INTEGER;
ALTER TABLE quotes ADD COLUMN IF NOT EXISTS missing_codes JSONB;

-- ---------- W2 段4 需要予測 — db/migrations/008_forecast.sql ----------
-- 品目ごとの在庫・発注パラメータ（未登録の品目は既定値で予測する）。
CREATE TABLE IF NOT EXISTS forecast_item_params (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id       UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    item_code       TEXT NOT NULL,
    item_name       TEXT,
    on_hand         DOUBLE PRECISION,              -- 手持ち在庫（NULL=在庫CSVの最新値を使う）
    on_order_json   JSONB,                         -- 入荷予定 [{"week_offset":1,"qty":600}]（1=来週）
    lead_time_weeks INTEGER NOT NULL DEFAULT 2,
    lot_size        DOUBLE PRECISION NOT NULL DEFAULT 1,   -- 発注単位
    unit_price_jpy  DOUBLE PRECISION,              -- ABC（金額基準）用
    sec_per_unit    DOUBLE PRECISION,              -- 1出荷単位の作業秒（NULL=標準時間から自動）
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (center_id, item_code)
);
CREATE INDEX IF NOT EXISTS idx_forecast_item_params_center ON forecast_item_params(center_id);

-- 在庫CSVの取込値。在庫0または欠品フラグのあった週は学習から外す。
CREATE TABLE IF NOT EXISTS inventory_snapshots (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id  UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    item_code  TEXT NOT NULL,
    date       TEXT NOT NULL,                      -- YYYY-MM-DD
    on_hand    DOUBLE PRECISION NOT NULL DEFAULT 0,
    stockout   BOOLEAN NOT NULL DEFAULT FALSE,     -- 欠品フラグ（CSVにあれば）
    source     TEXT,                               -- csv / sample / manual
    UNIQUE (center_id, item_code, date)
);
CREATE INDEX IF NOT EXISTS idx_inventory_snapshots_center ON inventory_snapshots(center_id);

-- 販促（過去=実績、未来=予定）。
CREATE TABLE IF NOT EXISTS promo_events (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    center_id   UUID NOT NULL REFERENCES centers(id) ON DELETE CASCADE,
    item_code   TEXT,                              -- NULL=全品目
    week_start  TEXT NOT NULL,                     -- その週の月曜 YYYY-MM-DD
    intensity   DOUBLE PRECISION NOT NULL DEFAULT 100,  -- 販促の強さ（チラシ1回=100の目安）
    note        TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_promo_events_center ON promo_events(center_id);

-- ---------- W3 段1 e-learning 受講管理（名簿方式） — db/migrations/009_learning.sql ----------
-- 認証なしの名簿方式。受講者リンク（割当 ID）を知っていれば誰でも回答できる。
-- 名簿は全体で1つ（センターとは結び付けない。センター別名簿が必要かは要確認）。
CREATE TABLE IF NOT EXISTS learners (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name        TEXT NOT NULL,
    team        TEXT,                       -- 班（自由入力）
    code        TEXT,                       -- 社員番号など（任意・重複不可）
    email       TEXT,
    active      BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- 社員番号の一意は会社の中だけ（uq_learners_tenant_code。末尾の 019 の節）。全体の一意（uq_learners_code）は 019 で外した
CREATE INDEX IF NOT EXISTS idx_learners_team ON learners(team);

-- マニュアル×受講者の割当。id が受講者リンク /learn/{id}。
CREATE TABLE IF NOT EXISTS learning_assignments (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    manual_id       UUID NOT NULL REFERENCES manuals(id) ON DELETE CASCADE,
    learner_id      UUID NOT NULL REFERENCES learners(id) ON DELETE CASCADE,
    due_date        TEXT,                   -- YYYY-MM-DD
    assigned_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    viewed_at       TIMESTAMPTZ,
    completed_at    TIMESTAMPTZ,
    best_score      INTEGER,
    best_total      INTEGER,
    certificate_no  TEXT,                   -- LM-YYYYMMDD-XXXXXX
    UNIQUE (manual_id, learner_id)
);
CREATE INDEX IF NOT EXISTS idx_learning_assignments_manual ON learning_assignments(manual_id);
CREATE INDEX IF NOT EXISTS idx_learning_assignments_learner ON learning_assignments(learner_id);

-- 閲覧完了・クイズ回答の記録。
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

-- 催促の文面（送信はしない）。同じ割当・同じ日・同じ形式は二重に作らない。
CREATE TABLE IF NOT EXISTS learning_reminders (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    assignment_id  UUID NOT NULL REFERENCES learning_assignments(id) ON DELETE CASCADE,
    style          TEXT NOT NULL DEFAULT 'line' CHECK (style IN ('line','mail')),
    message        TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT '未接続(skip)',   -- 送信はしない
    created_on     TEXT NOT NULL,                          -- YYYY-MM-DD（同日の二重作成防止）
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (assignment_id, created_on, style)
);
CREATE INDEX IF NOT EXISTS idx_learning_reminders_assignment ON learning_reminders(assignment_id);

-- ---------- W5 段2 フルコストの費目別配賦 — db/migrations/010_cost_drivers.sql ----------
-- 費目を作業へ振り分けるための数値（面積・稼働時間・使用量・人数・売上・月の処理回数。すべて任意）。
ALTER TABLE activities ADD COLUMN IF NOT EXISTS driver_json JSONB;

-- ---------- W6 段2 標準時間マスタの完成 — db/migrations/011_activity_observations.sql ----------
-- 実測の秒の配列・レイティング係数・必要観測数・観測日時（すべて任意。旧行は NULL）。
ALTER TABLE activities ADD COLUMN IF NOT EXISTS observations_json JSONB;
ALTER TABLE activities ADD COLUMN IF NOT EXISTS rating DOUBLE PRECISION;
ALTER TABLE activities ADD COLUMN IF NOT EXISTS required_n INTEGER;
ALTER TABLE activities ADD COLUMN IF NOT EXISTS observed_at TIMESTAMPTZ;

-- ---------- W7 段2 重複取込対策 — db/migrations/012_wms_dedupe.sql ----------
-- 取込ファイルの SHA-256（旧行は NULL）。重複を承知で取り込んだ行は status='duplicate' で集計から外す。
ALTER TABLE wms_imports ADD COLUMN IF NOT EXISTS file_sha256 TEXT;
CREATE INDEX IF NOT EXISTS idx_wms_imports_sha ON wms_imports(center_id, file_sha256);

-- ---------- W8 段3 ABC 分析のセンター横断化 — db/migrations/013_abc_index.sql ----------
-- センターの全取込を出荷日の期間で読むための索引（テーブル・列は変えない）。
CREATE INDEX IF NOT EXISTS idx_shipments_center_date ON shipments(center_id, ship_date);
CREATE INDEX IF NOT EXISTS idx_shipment_lines_item ON shipment_lines(item_code);

-- ---------- W9 段3 棚並べ替え提案の精度 — db/migrations/014_item_master.sql ----------
-- 品目マスタ（1出荷単位の保管容積・危険物区分）。容積は COI の分子（未登録は 1.0）。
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

-- ---------- 見積明細の1回の標準時間（TP-BH20-04） — db/migrations/015_quote_line_std_sec.sql ----------
-- 見積を作ったときの作業の標準時間（秒）。旧行は NULL（内訳書は planned_sec ÷ occurrences で出す）。
ALTER TABLE quote_lines ADD COLUMN IF NOT EXISTS std_sec DOUBLE PRECISION;

-- =====================================================================
-- プラットフォーム化（db/migrations/016_platform.sql と同じ）
-- =====================================================================
CREATE TABLE IF NOT EXISTS tenants (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app_users (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    email          TEXT NOT NULL UNIQUE,
    display_name   TEXT NOT NULL,
    role           TEXT NOT NULL DEFAULT 'viewer'
                   CHECK (role IN ('admin','editor','reviewer','viewer')),
    password_hash  TEXT NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_app_users_tenant ON app_users(tenant_id);

CREATE TABLE IF NOT EXISTS auth_sessions (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    token_hash  TEXT NOT NULL UNIQUE,
    expires_at  TIMESTAMPTZ NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions(user_id);

ALTER TABLE manuals ADD COLUMN IF NOT EXISTS tenant_id UUID REFERENCES tenants(id) ON DELETE SET NULL;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS folder_site TEXT;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS folder_process TEXT;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS tags JSONB;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS worker_name TEXT;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'published' CHECK (status IN ('draft','reviewed','published'));
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS revision INTEGER NOT NULL DEFAULT 1;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS reviewed_revision INTEGER;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS search_doc JSONB;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS search_rev INTEGER;
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS meta_adopted BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX IF NOT EXISTS idx_manuals_tenant ON manuals(tenant_id, created_at);

ALTER TABLE jobs ADD COLUMN IF NOT EXISTS meta_json JSONB;

CREATE TABLE IF NOT EXISTS manual_revisions (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    manual_id      UUID NOT NULL REFERENCES manuals(id) ON DELETE CASCADE,
    revision       INTEGER NOT NULL,
    snapshot_json  JSONB NOT NULL,
    note           TEXT,
    author_id      UUID REFERENCES app_users(id) ON DELETE SET NULL,
    author_name    TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_manual_revisions_manual ON manual_revisions(manual_id, revision);

CREATE TABLE IF NOT EXISTS edit_proposals (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    manual_id         UUID NOT NULL REFERENCES manuals(id) ON DELETE CASCADE,
    target_kind       TEXT NOT NULL,
    target_id         UUID,
    instruction       TEXT NOT NULL,
    before_json       JSONB NOT NULL,
    after_json        JSONB NOT NULL,
    explanation       TEXT,
    base_revision     INTEGER NOT NULL,
    status            TEXT NOT NULL DEFAULT 'proposed'
                      CHECK (status IN ('proposed','applied','rejected')),
    applied_revision  INTEGER,
    source            TEXT NOT NULL DEFAULT 'ai',
    created_by        UUID REFERENCES app_users(id) ON DELETE SET NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_edit_proposals_manual ON edit_proposals(manual_id, created_at);

CREATE TABLE IF NOT EXISTS step_checks (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    manual_id   UUID NOT NULL REFERENCES manuals(id) ON DELETE CASCADE,
    step_id     UUID NOT NULL REFERENCES manual_steps(id) ON DELETE CASCADE,
    user_id     UUID NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
    checked_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, step_id)
);
CREATE INDEX IF NOT EXISTS idx_step_checks_manual ON step_checks(manual_id, user_id);

-- =====================================================================
-- 「AIに質問」と「文書からマニュアル」（db/migrations/017_qa_and_documents.sql と同じ）
-- =====================================================================
-- AIに質問の記録（質問・答え・出典・見つからなかったか）。後で「検索の記録」に使う
CREATE TABLE IF NOT EXISTS qa_logs (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id          UUID REFERENCES app_users(id) ON DELETE SET NULL,
    question         TEXT NOT NULL,
    answer           TEXT,
    citations        JSONB,
    found            BOOLEAN NOT NULL DEFAULT FALSE,
    mode             TEXT NOT NULL DEFAULT 'ai'
                     CHECK (mode IN ('ai','search_only','not_found','error')),
    candidate_count  INTEGER NOT NULL DEFAULT 0,
    model            TEXT,
    input_tokens     INTEGER,
    output_tokens    INTEGER,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_qa_logs_tenant ON qa_logs(tenant_id, created_at);

-- 会社ごとの1日の質問数の上限（NULL = 既定値。api の QA_DAILY_LIMIT）
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS qa_daily_limit INTEGER;

-- 文書から作ったマニュアルの印と、元の文書の情報（ページ画像・手順ごとの元のページ）
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS source_kind TEXT NOT NULL DEFAULT 'video' CHECK (source_kind IN ('video','document'));
ALTER TABLE manuals ADD COLUMN IF NOT EXISTS source_meta JSONB;

-- =====================================================================
-- 「検索の記録」（db/migrations/018_search_logs.sql と同じ）
-- =====================================================================
-- 横断検索の言葉の記録（会社ごと。ログイン中の検索だけ）。管理者の「検索の記録」画面で使う
CREATE TABLE IF NOT EXISTS search_logs (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id          UUID REFERENCES app_users(id) ON DELETE SET NULL,
    query            TEXT NOT NULL,
    normalized       TEXT NOT NULL,
    result_count     INTEGER NOT NULL DEFAULT 0,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_search_logs_tenant ON search_logs(tenant_id, created_at);

-- =====================================================================
-- 作業単価・予測・教育を会社ごとに分ける（db/migrations/019_tenant_ops_learning.sql と同じ）
-- 会社の列は centers と learners だけ。ほかの表はすべてこの2つからたどる（api/app/tenancy.py）。
-- =====================================================================
ALTER TABLE centers ADD COLUMN IF NOT EXISTS tenant_id UUID REFERENCES tenants(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS idx_centers_tenant ON centers(tenant_id);

ALTER TABLE learners ADD COLUMN IF NOT EXISTS tenant_id UUID REFERENCES tenants(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS idx_learners_tenant ON learners(tenant_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_learners_tenant_code ON learners(tenant_id, code);
