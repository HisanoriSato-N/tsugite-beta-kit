-- LogiManual migration 009 — W3 段1 e-learning 受講管理（名簿方式）
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等）:
--   psql "$DATABASE_URL" -f db/migrations/009_learning.sql
-- api は起動時にも同等の DDL を冪等実行する（app/bootstrap.py）。
-- learners: 受講者の名簿（全体で1つ。センターとは結び付けない）。
-- learning_assignments: マニュアル×受講者の割当。id が受講者リンク /learn/{id}。
-- learning_attempts: 閲覧完了・クイズ回答の記録。
-- learning_reminders: 催促の文面（送信はしない。status は常に「未接続(skip)」）。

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
