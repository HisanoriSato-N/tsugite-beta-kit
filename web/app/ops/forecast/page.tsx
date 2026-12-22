"use client";

// 需要予測（段4・W2）一覧。開いたら自動で予測し、欠品のおそれ・発注準備・在庫過多・
// 予測のずれ、週ごとの必要人時、品目一覧を出す。在庫CSVの取込と販促予定の登録もここで行う。
// 計算はすべて API（POST /api/forecast/centers/{id}/run）。画面は表示だけ。

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import {
  LaborBars,
  md,
  qty,
  ServiceLevelPicker,
  StatusBadge,
  STATUS_TEXT,
  toServiceLevel,
} from "@/components/ops/ForecastParts";
import { useOpsCenter } from "@/components/ops/OpsCenterContext";
import { sampleButtonLabel } from "@/lib/centerList";
import {
  createPromo,
  deletePromo,
  importInventory,
  listPromos,
  runForecast,
} from "@/lib/api";
import { shortHistoryText } from "@/lib/apiMessages";
import { jstWeekMonday } from "@/lib/datetime";
import { coverWeeksText, pct, sumShown } from "@/lib/format";
import { fvaBaseText } from "@/lib/fva";
import type {
  ForecastRun,
  ForecastStatus,
  InventoryImport,
  Promo,
  ServiceLevel,
} from "@/lib/types";

const FILTERS: (ForecastStatus | "all")[] = ["all", "danger", "order", "excess", "ok", "unknown"];

function message(e: unknown): string {
  return e instanceof Error ? e.message.replace(/^API \d+: /, "") : String(e);
}

export default function ForecastPage() {
  return (
    <Suspense fallback={<p className="text-sm text-slate-400">読み込み中…</p>}>
      <ForecastView />
    </Suspense>
  );
}

function ForecastView() {
  const { centers, centerId, readiness, reloadReadiness, seed, seeding } = useOpsCenter();
  const router = useRouter();
  const search = useSearchParams();
  // 詳細から戻ったときも、選んでいた「欠品を許す割合」のまま出す（?sl=。TP-BH13-03）
  const [sl, setSlState] = useState<ServiceLevel>(toServiceLevel(search?.get("sl")));
  const setSl = useCallback(
    (v: ServiceLevel) => {
      setSlState(v);
      router.replace(`/ops/forecast?sl=${v}`, { scroll: false });
    },
    [router],
  );
  const [run, setRun] = useState<ForecastRun | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<ForecastStatus | "all">("all");

  const noData = readiness != null && readiness.shipment_lines === 0;

  const load = useCallback(async () => {
    if (!centerId) return;
    setLoading(true);
    setError(null);
    try {
      setRun(await runForecast(centerId, { service_level: sl, horizon_weeks: 13 }));
    } catch (e) {
      setRun(null);
      setError(message(e));
    } finally {
      setLoading(false);
    }
  }, [centerId, sl]);

  useEffect(() => {
    setRun(null);
    if (!centerId || noData) return;
    load().catch(() => undefined);
  }, [centerId, noData, load]);

  const rows = useMemo(
    () => (run ? run.items.filter((i) => filter === "all" || i.status === filter) : []),
    [run, filter],
  );

  return (
    <div>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm font-bold uppercase tracking-widest text-opbox-bar">需要予測（段4）</p>
          <h1 className="mt-1 text-3xl font-black text-heading">これから何がどれだけ出るか</h1>
          <p className="mt-1 text-sm text-slate-500">
            過去の出荷から、商品ごとに次の13週の出荷数を予測し、欠品しそうな商品と発注の目安を出します。
          </p>
        </div>
        {run && (
          <Link
            href={`/ops/forecast/report?service_level=${sl}`}
            className="btn-primary !py-2 no-underline"
          >
            荷主向けレポートを印刷
          </Link>
        )}
      </div>

      {noData ? (
        <section className="card p-6 text-center">
          <h2 className="text-lg font-bold text-heading">出荷データがまだありません</h2>
          <p className="mt-1 text-sm text-slate-500">
            WMS の出荷データを取り込むと予測できます。2年分あると季節の山まで読めます。
          </p>
          <div className="mt-4 flex flex-wrap justify-center gap-2">
            <Link href="/ops/wms" className="btn-secondary !py-2 no-underline">
              WMS取込へ
            </Link>
            <button
              type="button"
              onClick={() => seed(false)}
              disabled={seeding}
              className="btn-primary !py-2 disabled:opacity-60"
            >
              {seeding ? "サンプルを入れています…" : sampleButtonLabel(centers, centerId)}
            </button>
          </div>
        </section>
      ) : (
        <>
          <section className="card flex flex-wrap items-center gap-x-6 gap-y-2 p-4">
            <ServiceLevelPicker value={sl} onChange={setSl} />
            <span className="text-sm text-slate-500">予測する週数：13週</span>
            {run && (
              <span className="text-xs text-slate-400">
                実績 {run.history_weeks} 週 ／ 予測は {md(run.as_of_week)} の週から
              </span>
            )}
            {loading && <span className="text-xs text-slate-400">計算中…</span>}
          </section>

          {error && <ShortHistoryNotice error={error} />}

          {run && (
            <>
              <SummaryCards run={run} onPick={setFilter} />

              {run.warnings.length > 0 && (
                <ul className="mt-3 space-y-1 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                  {run.warnings.map((w) => (
                    <li key={w}>・{w}</li>
                  ))}
                </ul>
              )}

              <section className="card mt-4 p-5">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h2 className="text-lg font-bold text-heading">週ごとの必要な人手</h2>
                  <p className="text-xs text-slate-500">
                    棒＝必要な作業時間、数字＝人日（1人日＝8時間）。13週の合計{" "}
                    <b className="tabular-nums text-heading">
                      {sumShown(run.weekly_person_days).toFixed(1)} 人日
                    </b>
                  </p>
                </div>
                <div className="mt-2">
                  <LaborBars
                    weeks={run.weeks}
                    hours={run.weekly_labor_hours}
                    personDays={run.weekly_person_days}
                  />
                </div>
              </section>

              <section className="card mt-4 p-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-lg font-bold text-heading">商品ごとの予測</h2>
                  <div className="flex flex-wrap gap-1">
                    {FILTERS.map((f) => (
                      <button
                        key={f}
                        type="button"
                        onClick={() => setFilter(f)}
                        className={`rounded-full border px-3 py-1 text-xs ${
                          filter === f
                            ? "border-opbox-bar bg-opbox-bg font-bold text-opbox-bar"
                            : "border-slate-300 text-slate-600"
                        }`}
                      >
                        {f === "all"
                          ? `すべて ${run.items.length}`
                          : `${STATUS_TEXT[f]} ${run.status_counts[f] ?? 0}`}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full min-w-[880px] border-collapse text-sm">
                    <thead>
                      <tr className="bg-slate-100 text-heading">
                        <th className="px-2 py-2 text-left">商品</th>
                        <th className="px-2 py-2 text-center">ABC</th>
                        <th className="px-2 py-2 text-left">売れ方</th>
                        <th className="px-2 py-2 text-left">予測のしかた</th>
                        <th className="px-2 py-2 text-right">予測のずれ</th>
                        <th className="px-2 py-2 text-right">4週の予測</th>
                        <th className="px-2 py-2 text-right">在庫週数</th>
                        <th className="px-2 py-2 text-right">欠品しそうな週</th>
                        <th className="px-2 py-2 text-right">発注のおすすめ</th>
                        <th className="px-2 py-2 text-left">判定</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((i) => {
                        const href = `/ops/forecast/items/${encodeURIComponent(i.item_code)}?sl=${sl}`;
                        return (
                          <tr
                            key={i.item_code}
                            onClick={() => router.push(href)}
                            className="cursor-pointer border-b border-slate-100 hover:bg-slate-50"
                          >
                            <td className="px-2 py-2">
                              <Link
                                href={href}
                                className="font-bold"
                                onClick={(e) => e.stopPropagation()}
                              >
                                {i.item_name ?? i.item_code}
                              </Link>
                              <div className="text-xs text-slate-400">
                                {i.item_code}・{i.uom}
                                {i.masked_weeks > 0 && `・欠品週 ${i.masked_weeks}`}
                                {i.capped_weeks > 0 && `・まとめ出荷 ${i.capped_weeks}`}
                              </div>
                            </td>
                            <td className="px-2 py-2 text-center font-bold">{i.abc_rank ?? "—"}</td>
                            <td className="px-2 py-2">{i.pattern_label}</td>
                            <td className="px-2 py-2 text-xs">{i.method_label}</td>
                            <td className="px-2 py-2 text-right tabular-nums">{pct(i.wape, 0)}</td>
                            <td className="px-2 py-2 text-right tabular-nums">{qty(i.next4_qty)}</td>
                            <td className="px-2 py-2 text-right tabular-nums">
                              {coverWeeksText(i.weeks_of_cover)}
                            </td>
                            <td className="px-2 py-2 text-right tabular-nums">
                              {i.stockout_week ? `${md(i.stockout_week)} の週` : "—"}
                            </td>
                            <td className="px-2 py-2 text-right tabular-nums">
                              {i.order_qty > 0 ? (
                                qty(i.order_qty)
                              ) : i.stockout_week ? (
                                <span className="text-xs text-slate-500">今週は不要</span>
                              ) : (
                                "—"
                              )}
                            </td>
                            <td className="px-2 py-2">
                              <StatusBadge status={i.status} />
                            </td>
                          </tr>
                        );
                      })}
                      {rows.length === 0 && (
                        <tr>
                          <td colSpan={10} className="px-2 py-6 text-center text-sm text-slate-400">
                            この判定の商品はありません。
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
                <p className="mt-2 text-xs text-slate-400">
                  ※ 予測のずれ＝過去13週を隠して当てたときの外れ具合（WAPE）。売れ方は ADI/CV² による分類。
                  行を押すとグラフと在庫・発注の設定を開きます。
                </p>
              </section>
            </>
          )}

          {centerId && (
            <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
              <InventoryCard
                centerId={centerId}
                onDone={async () => {
                  await reloadReadiness();
                  await load();
                }}
              />
              <PromoCard
                centerId={centerId}
                itemCodes={run?.items.map((i) => ({ code: i.item_code, name: i.item_name })) ?? []}
                asOfWeek={run?.as_of_week ?? null}
                onChange={load}
              />
            </div>
          )}
        </>
      )}
    </div>
  );
}

function ShortHistoryNotice({ error }: { error: string }) {
  // 週数は API の数え方（途中までの最終週を外す）に合わせる。準備状況の週数は使わない（TP-BH2-01）
  const text = shortHistoryText(error);
  return (
    <p className="mt-4 rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
      {text ?? error}
    </p>
  );
}

// TP-BH8-04: 「欠品のおそれ」は今すぐ手を打たないと間に合わない品目だけ。表の「欠品しそうな週」は
// 発注準備の品目にも出るので、予測期間のうちに欠品の予定がある品目の数も並べて出す。
function stockoutNote(stockoutItems: number | undefined, danger: number, horizon: number): string {
  const all = stockoutItems ?? danger;
  if (all <= danger) return "今すぐ手を打たないと間に合わない品目";
  return `${horizon}週のうちに欠品の予定は ${all} 品目（ほか ${all - danger} 品目は発注で間に合う）`;
}

function SummaryCards({
  run,
  onPick,
}: {
  run: ForecastRun;
  onPick: (s: ForecastStatus) => void;
}) {
  const c = run.status_counts;
  const cards: { key: ForecastStatus; label: string; cls: string }[] = [
    { key: "danger", label: "欠品のおそれ", cls: "border-red-200 bg-red-50 text-red-700" },
    { key: "order", label: "発注準備", cls: "border-amber-200 bg-amber-50 text-amber-800" },
    { key: "excess", label: "在庫過多", cls: "border-sky-200 bg-sky-50 text-sky-800" },
  ];
  return (
    <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
      {cards.map((k) => (
        <button
          key={k.key}
          type="button"
          onClick={() => onPick(k.key)}
          className={`rounded-lg border p-4 text-left ${k.cls}`}
        >
          <p className="text-xs font-bold">{k.label}</p>
          <p className="mt-1 text-3xl font-black tabular-nums">
            {c[k.key] ?? 0}
            <span className="ml-1 text-sm font-bold">品目</span>
          </p>
          {k.key === "danger" && (
            <p className="mt-1 text-xs">{stockoutNote(run.stockout_items, c.danger ?? 0, run.horizon_weeks)}</p>
          )}
        </button>
      ))}
      <div className="rounded-lg border border-slate-200 bg-white p-4">
        <p className="text-xs font-bold text-slate-500">予測のずれ（数量で重みづけ）</p>
        <p className="mt-1 text-3xl font-black tabular-nums text-heading">{pct(run.weighted_wape)}</p>
        <p className="mt-1 text-xs text-slate-500">
          {run.avg_fva == null
            ? "検証できるデータがまだ短いです"
            : run.avg_fva >= 0
              ? `${fvaBaseText(run.fva_baseline)}より ${pct(run.avg_fva, 0)} 改善`
              : `${fvaBaseText(run.fva_baseline)}より ${pct(-run.avg_fva, 0)} 悪い`}
        </p>
      </div>
      {(c.unknown ?? 0) > 0 && (
        <button
          type="button"
          onClick={() => onPick("unknown")}
          className="col-span-2 rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-left text-xs text-slate-600 lg:col-span-4"
        >
          在庫が未入力の商品が {c.unknown} 品目あります（判定は「要確認」）。下の「在庫CSVを取り込む」から在庫を入れてください。
        </button>
      )}
    </div>
  );
}

function InventoryCard({ centerId, onDone }: { centerId: string; onDone: () => Promise<void> }) {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<InventoryImport | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function upload() {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      setResult(await importInventory(centerId, file));
      await onDone();
    } catch (e) {
      setResult(null);
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card p-5">
      <h2 className="text-lg font-bold text-heading">在庫CSVを取り込む</h2>
      <p className="mt-1 text-xs text-slate-500">
        見出しの例：<code>日付,商品コード,在庫数,欠品</code>（欠品の列はなくても可。1・○・欠品 を「欠品あり」とみなします）。
        在庫が0か欠品の週は、予測の学習から外します。
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <input
          type="file"
          accept=".csv,.tsv,.txt,text/csv,text/plain"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          className="max-w-full text-sm"
        />
        <button
          type="button"
          onClick={upload}
          disabled={!file || busy}
          className="btn-secondary !py-2 disabled:opacity-60"
        >
          {busy ? "取り込み中…" : "取り込む"}
        </button>
      </div>
      {error && <p className="mt-2 text-sm text-red-700">{error}</p>}
      {result && (
        <p className="mt-2 rounded-md bg-slate-50 px-3 py-2 text-sm text-slate-700">
          {result.items} 品目・{result.imported} 行を取り込みました（新規 {result.inserted}／更新{" "}
          {result.updated}、在庫0・欠品 {result.stockout_rows} 行、期間 {result.date_from}〜{result.date_to}）。
          {result.skipped > 0 && (
            <span className="text-amber-700">
              {" "}
              読めなかった行 {result.skipped}（例：{result.skipped_rows[0]?.row}行目{" "}
              {result.skipped_rows[0]?.reason}）
            </span>
          )}
        </p>
      )}
    </section>
  );
}

function PromoCard({
  centerId,
  itemCodes,
  asOfWeek,
  onChange,
}: {
  centerId: string;
  itemCodes: { code: string; name: string | null }[];
  /** 予測開始週。これ以降を「これからの予定」とする（無ければ今日）。 */
  asOfWeek: string | null;
  onChange: () => Promise<void>;
}) {
  const [promos, setPromos] = useState<Promo[]>([]);
  const [week, setWeek] = useState("");
  const [item, setItem] = useState("");
  const [intensity, setIntensity] = useState(100);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [showPast, setShowPast] = useState(false);

  const reload = useCallback(async () => {
    setPromos(await listPromos(centerId));
  }, [centerId]);

  useEffect(() => {
    reload().catch(() => undefined);
  }, [reload]);

  // 予測がないときは、今日（日本時間）の週の月曜から。今週の販促も「これからの予定」に出す（TP-BH20-07）
  const from = asOfWeek ?? jstWeekMonday();
  const shown = promos.filter((p) => showPast || p.week_start >= from);

  async function add() {
    if (!week) return;
    setBusy(true);
    setNote(null);
    try {
      const p = await createPromo(centerId, {
        item_code: item || null,
        week_start: week,
        intensity,
      });
      setNote(
        p.rounded_from
          ? `${p.rounded_from} は ${p.week_start}（月曜）の週として登録しました。`
          : null,
      );
      await reload();
      await onChange();
    } catch (e) {
      setNote(message(e));
    } finally {
      setBusy(false);
    }
  }

  async function remove(id: string) {
    await deletePromo(id);
    await reload();
    await onChange();
  }

  return (
    <section className="card p-5">
      <h2 className="text-lg font-bold text-heading">販促の予定</h2>
      <p className="mt-1 text-xs text-slate-500">
        チラシ・セールなどの週を入れると、その週の予測に上乗せします（強さの目安：チラシ1回＝100）。
      </p>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          週（日付）
          <input
            type="date"
            value={week}
            onChange={(e) => setWeek(e.target.value)}
            className="rounded-md border border-slate-300 px-2 py-1.5 text-sm text-slate-800"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          商品
          <select
            value={item}
            onChange={(e) => setItem(e.target.value)}
            className="max-w-[12rem] rounded-md border border-slate-300 px-2 py-1.5 text-sm text-slate-800"
          >
            <option value="">すべての商品</option>
            {itemCodes.map((i) => (
              <option key={i.code} value={i.code}>
                {i.name ?? i.code}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          強さ
          <input
            type="number"
            min={0}
            max={10000}
            value={intensity}
            onChange={(e) => setIntensity(Number(e.target.value) || 0)}
            className="w-20 rounded-md border border-slate-300 px-2 py-1.5 text-right text-sm tabular-nums text-slate-800"
          />
        </label>
        <button
          type="button"
          onClick={add}
          disabled={!week || busy}
          className="btn-secondary !py-2 disabled:opacity-60"
        >
          追加
        </button>
      </div>
      {note && <p className="mt-2 text-xs text-slate-600">{note}</p>}
      <div className="mt-3 flex items-center justify-between text-xs text-slate-500">
        <span>{showPast ? `すべて ${promos.length} 件` : `これからの予定 ${shown.length} 件`}</span>
        <button type="button" onClick={() => setShowPast((v) => !v)} className="underline">
          {showPast ? "これからの予定だけ" : "過去の販促も見る"}
        </button>
      </div>
      <ul className="mt-1 max-h-56 divide-y divide-slate-100 overflow-y-auto text-sm">
        {shown.map((p) => (
          <li key={p.id} className="flex items-center justify-between gap-2 py-1.5">
            <span>
              <b className="tabular-nums">{p.week_start}</b> の週・{p.item_code ?? "すべての商品"}・強さ{" "}
              <span className="tabular-nums">{p.intensity}</span>
              {p.note && <span className="text-xs text-slate-400">（{p.note}）</span>}
            </span>
            <button
              type="button"
              onClick={() => remove(p.id)}
              className="shrink-0 text-xs text-red-700 underline"
            >
              削除
            </button>
          </li>
        ))}
        {shown.length === 0 && <li className="py-2 text-xs text-slate-400">登録はありません。</li>}
      </ul>
    </section>
  );
}
