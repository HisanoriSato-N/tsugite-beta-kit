-- LogiManual migration 019 — 作業単価・予測・教育を会社ごとに分ける
--
-- 既存の本番/ステージング DB に1回だけ適用する（冪等。何度流しても同じ結果）:
--   psql "$DATABASE_URL" -f db/migrations/019_tenant_ops_learning.sql
-- api は起動時にも同じ DDL を冪等実行する（app/bootstrap.py）。
-- ※ api の起動時に自動で当たる（何度流しても同じ結果になる）。
--
-- 会社の列は centers と learners の2つだけに足す。ほかの表はすべてこの2つからたどる
-- （センターの下：作業・費目・見積と明細・WMS の取込と出荷・棚・売上・予測の品目・在庫・販促・品目マスタ。
--   受講者の下：割り当て・回答・催促）。
-- 既存の行は tenant_id = NULL のまま残す（行は消さない・書き換えない）。会社の無い行は誰にも見せず、
-- 運用者が POST /api/admin/claim-ops-legacy（ADMIN_TOKEN）で会社に引き取る。
--
-- 途中で止まっても壊れない順番にしてある：社員番号の一意は「会社の中の一意」を先に作ってから、
-- 全体の一意（uq_learners_code）を外す。どの時点で止まっても、重なりを防ぐ索引が必ず1つある。

ALTER TABLE centers ADD COLUMN IF NOT EXISTS tenant_id UUID REFERENCES tenants(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS idx_centers_tenant ON centers(tenant_id);

ALTER TABLE learners ADD COLUMN IF NOT EXISTS tenant_id UUID REFERENCES tenants(id) ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS idx_learners_tenant ON learners(tenant_id);
-- 社員番号は会社の中で重ならない（他社が同じ番号を使える。重複のエラーで他社の存在を漏らさない）
CREATE UNIQUE INDEX IF NOT EXISTS uq_learners_tenant_code ON learners(tenant_id, code);
-- 全体の一意を外す（索引だけ。行・列は消さない）。追加のみの決まりの、ただ1つの例外（試験で名指し）
DROP INDEX IF EXISTS uq_learners_code;
