"use client";

// ops 共通シェル（W1）。
// 1. サブナビ（全 ops ページ＋受講管理）
// 2. センター選択バー（選択・新規作成・名前と時給の変更（W6）・サンプル投入・サンプル削除）
// 3. このページのバッジ（● 単体で動く／◆ 連携が必要）と、足りないデータの案内
// 4. 子ページ（センター0件のときは「はじめに」画面。配送ルートはセンター不要）

import { useState } from "react";
import { usePathname } from "next/navigation";
import FeatureBadge from "@/components/ops/FeatureBadge";
import RequireLogin from "@/components/RequireLogin";
import OpsEmptyState from "@/components/ops/OpsEmptyState";
import OpsNav from "@/components/ops/OpsNav";
import ReadinessList from "@/components/ops/ReadinessList";
import CenterEditForm from "@/components/ops/CenterEditForm";
import { OpsCenterProvider, useOpsCenter } from "@/components/ops/OpsCenterContext";
import { createCenter, deleteCenter } from "@/lib/api";
import { findTab } from "@/lib/opsNav";
import { yen } from "@/lib/format";
import { centerListView, sampleButtonLabel } from "@/lib/centerList";

export default function OpsLayout({ children }: { children: React.ReactNode }) {
  return (
    // ログイン必須化：センターの読み込みより前に、ログインを確かめる
    <RequireLogin>
      <OpsCenterProvider>
        <OpsShell>{children}</OpsShell>
      </OpsCenterProvider>
    </RequireLogin>
  );
}

function OpsShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const tab = findTab(pathname);
  const {
    centers, loading, loadFailed, reload, error, setError, readiness, seed, seeding, centerId, dataVersion,
  } = useOpsCenter();
  const centerFree = tab?.centerFree ?? false;
  // 初回画面は「一覧の取得に成功して0件」のときだけ。読み込みに失敗したときは出さない（TP-BH6-02）。
  const view = centerListView({ loading, loadFailed, count: centers.length });
  const noCenter = view === "empty";
  const listFailed = view === "failed";

  return (
    <div className="mx-auto max-w-6xl px-4 pt-6">
      {/* 画面用の操作欄（サブナビ・センター選択・バッジ・準備状況）は印刷しない（W4 内訳書など） */}
      <div className="no-print">
        <OpsNav />

        {error && (
          <p className="mt-3 flex items-start justify-between gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
            <span>{error}</span>
            <button type="button" onClick={() => setError(null)} className="text-xs underline">
              閉じる
            </button>
          </p>
        )}

        {centerFree ? (
          <p className="mt-3 text-xs text-slate-500">このページはセンターなしで使えます。</p>
        ) : (
          !noCenter && !listFailed && <CenterBar />
        )}

        {tab && (
          <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-slate-500">
            <FeatureBadge kind={tab.kind} note={tab.kindNote} />
            <span>必要なデータ：{tab.needsText}</span>
          </div>
        )}
      </div>

      {!centerFree && listFailed ? (
        <div className="pb-10 pt-4">
          <div className="card p-5">
            <p className="font-bold text-heading">センター一覧を読み込めませんでした</p>
            <p className="mt-1 text-sm text-slate-600">
              データは消えていません。少し待ってから、もう一度読み込んでください。
            </p>
            <button
              type="button"
              onClick={() => reload().catch(() => undefined)}
              disabled={loading}
              className="btn-primary mt-3 !py-2 disabled:opacity-60"
            >
              再読み込み
            </button>
          </div>
        </div>
      ) : !centerFree && noCenter ? (
        <div className="pb-10">
          <OpsEmptyState />
        </div>
      ) : (
        <>
          {!centerFree && centerId && tab && (
            <div className="no-print mt-3">
              <ReadinessList
                needs={tab.needs}
                readiness={readiness}
                onSeed={() => seed(false)}
                seeding={seeding}
                seedLabel={sampleButtonLabel(centers, centerId)}
              />
            </div>
          )}
          {/* サンプル投入のたびに key が変わり、同じセンターでも子ページが読み直す */}
          <div key={dataVersion} className="pb-10 pt-4">{children}</div>
        </>
      )}
    </div>
  );
}

function CenterBar() {
  const { centers, centerId, center, setCenterId, reload, seed, seeding, setError } = useOpsCenter();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");
  const [rate, setRate] = useState(1200);
  const [busy, setBusy] = useState(false);

  async function add() {
    if (!name.trim()) return;
    setBusy(true);
    try {
      const c = await createCenter(name.trim(), rate);
      setName("");
      setOpen(false);
      await reload(c.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function removeDemo() {
    if (!center?.is_demo) return;
    if (!window.confirm(`「${center.name}」と中のデータをすべて削除します。よろしいですか？`)) return;
    setBusy(true);
    try {
      await deleteCenter(center.id);
      await reload("");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const hasDemo = centers.some((c) => c.is_demo);

  return (
    <div className="card mt-3 p-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        {/* 最小幅を持たせ、狭い幅では操作群を次の行へ送る。min-w-0 だと、ボタンが2つのとき
            スマホ幅で選択欄が 26px までつぶれ、選んだセンター名が読めなかった（TP-BH18-01） */}
        <label className="flex min-w-[16rem] flex-1 items-center gap-2 sm:flex-none">
          <span className="whitespace-nowrap font-bold text-heading">センター</span>
          <select
            value={centerId}
            onChange={(e) => setCenterId(e.target.value)}
            className="min-w-0 flex-1 rounded-md border border-slate-300 px-3 py-1.5 text-sm sm:min-w-52 sm:flex-none"
          >
            {centers.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}（時給 {yen(c.hourly_rate_jpy)}）
              </option>
            ))}
          </select>
        </label>
        {center?.is_demo && (
          <span className="rounded bg-amber-100 px-2 py-0.5 text-xs font-bold text-amber-800">
            架空のサンプル
          </span>
        )}
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {center && (
            <button
              type="button"
              onClick={() => {
                setEditing((v) => !v);
                setOpen(false);
              }}
              className="text-xs text-opbox-bar hover:underline"
            >
              {editing ? "変更をやめる" : "名前・時給を変える"}
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              setOpen((v) => !v);
              setEditing(false);
            }}
            className="btn-secondary !px-3 !py-1.5 text-xs"
          >
            {open ? "閉じる" : "＋ センターを作る"}
          </button>
          {!hasDemo && (
            <button
              type="button"
              onClick={() => seed(false)}
              disabled={seeding}
              className="btn-secondary !px-3 !py-1.5 text-xs disabled:opacity-60"
            >
              {seeding ? "サンプルを入れています…" : "サンプルを入れる"}
            </button>
          )}
          {center?.is_demo && (
            <button
              type="button"
              onClick={removeDemo}
              disabled={busy}
              className="text-xs text-slate-500 underline disabled:opacity-60"
            >
              サンプルを削除
            </button>
          )}
        </div>
      </div>
      {open && (
        <div className="mt-3 flex flex-wrap items-end gap-2 border-t border-slate-100 pt-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="text-slate-500">センター名</span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="新越谷DC"
              className="w-44 rounded-md border border-slate-300 px-3 py-1.5 text-sm"
            />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="text-slate-500">平均時給（円）</span>
            <input
              type="number"
              min={0}
              value={rate}
              onChange={(e) => setRate(Number(e.target.value) || 0)}
              className="w-28 rounded-md border border-slate-300 px-3 py-1.5 text-right text-sm tabular-nums"
            />
          </label>
          <button
            type="button"
            onClick={add}
            disabled={busy || !name.trim()}
            className="btn-primary !py-1.5 disabled:opacity-60"
          >
            作成
          </button>
        </div>
      )}
      {editing && center && (
        <CenterEditForm
          key={center.id}
          center={center}
          onSaved={async (c) => {
            setEditing(false);
            await reload(c.id);
          }}
          onCancel={() => setEditing(false)}
          onError={setError}
        />
      )}
    </div>
  );
}
