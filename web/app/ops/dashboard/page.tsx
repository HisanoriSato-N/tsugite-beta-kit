"use client";

// ⑨ 日次オペレーション・ダッシュボード。WMS取込の日別実績を横断集計し、
// 生産性（個/時）・単位原価（円/個）・原価率（原価÷売上）と、ふだんの幅（平均±2σ）から
// 外れた日を見せる（W7: 期間・判定の幅・上下の向き・売上 CSV・売上の削除）。

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  deleteRevenueDay,
  deleteRevenueRange,
  getDashboard,
  listRevenue,
  putRevenue,
  uploadRevenue,
} from "@/lib/api";
import type {
  Dashboard,
  DashboardAnomaly,
  DashboardDay,
  DashboardMetric,
  RevenueRow,
  RevenueUpload,
} from "@/lib/types";
import Stat from "@/components/ops/Stat";
import { returnsNote, shippedQty } from "@/lib/dashboardText";
import { useOpsCenter } from "@/components/ops/OpsCenterContext";
import { pct, yen } from "@/lib/format";
import { parseRevenueText, revenueTextProblem } from "@/lib/revenueText";

type Preset = "30" | "90" | "all" | "custom";

const SIGMA_OPTIONS: { value: number; label: string }[] = [
  { value: 2, label: "ふつう ±2σ（おすすめ）" },
  { value: 1.5, label: "敏感 ±1.5σ" },
  { value: 3, label: "ゆるめ ±3σ" },
];

const METRIC_LABEL: Record<DashboardMetric, string> = {
  cost_per_unit_jpy: "単位原価（円/個）",
  productivity: "生産性（個/時）",
  cost_ratio: "原価率（原価÷売上）",
};

function errText(e: unknown): string {
  return e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e);
}

/** 'YYYY-MM-DD' から n−1 日前（直近 n 日の開始日）。 */
function daysBefore(iso: string, n: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - (n - 1));
  return d.toISOString().slice(0, 10);
}

function metricValue(d: DashboardDay, m: DashboardMetric): number | null {
  if (m === "cost_ratio") return d.cost_ratio;
  const v = m === "productivity" ? d.productivity : d.cost_per_unit_jpy;
  return v > 0 ? v : null;
}

function fmtMetric(m: DashboardMetric, v: number | null): string {
  if (v == null) return "—";
  if (m === "cost_ratio") return pct(v);
  if (m === "productivity") return `${v.toLocaleString("ja-JP", { maximumFractionDigits: 1 })}個/時`;
  return `${yen(v)}/個`;
}

function anomalyText(a: DashboardAnomaly): string {
  const arrow = a.direction === "high" ? "↑ 高い" : "↓ 低い";
  const z = a.z != null ? `${a.z >= 0 ? "+" : ""}${a.z.toFixed(1)}σ` : "";
  const how = a.rule === "ratio" ? "前の判定方法" : z;
  return `${a.label} ${arrow}${how ? `（${how}）` : ""}`;
}

export default function DashboardPage() {
  const { centerId, center, readiness, reloadReadiness } = useOpsCenter();
  // TP-BH17-01: 上のバーで時給を直したら読み直す（原価は API が今の時給で出し直す。/ops の W6 と同じ）
  const hourlyRate = center?.hourly_rate_jpy;
  const lastDate = readiness?.last_ship_date ?? null;

  const [preset, setPreset] = useState<Preset>("90");
  const [customFrom, setCustomFrom] = useState("");
  const [customTo, setCustomTo] = useState("");
  const [sigma, setSigma] = useState(2);
  const [legacy, setLegacy] = useState(false);
  const [metric, setMetric] = useState<DashboardMetric>("cost_per_unit_jpy");

  const [data, setData] = useState<Dashboard | null>(null);
  const [revenue, setRevenue] = useState<RevenueRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  // 早押し（直近30日／90日／全部）は、出荷データの最終日を起点にする。
  const quick = preset !== "custom" && preset !== "all" && lastDate != null;
  const dateFrom =
    preset === "custom" ? customFrom : quick ? daysBefore(lastDate as string, Number(preset)) : "";
  const dateTo = preset === "custom" ? customTo : quick ? (lastDate as string) : "";

  function editPeriod(which: "from" | "to", value: string) {
    // 手で日付を変えたら「期間指定」に切り替える（いまの表示を起点にする）。
    setCustomFrom(which === "from" ? value : dateFrom);
    setCustomTo(which === "to" ? value : dateTo);
    setPreset("custom");
  }

  // 古い応答が新しい応答を上書きしないよう、最後の依頼だけを使う。
  const seq = useRef(0);
  const load = useCallback(async () => {
    if (!centerId) return;
    const my = ++seq.current;
    setLoading(true);
    setError(null);
    try {
      const period = { date_from: dateFrom || null, date_to: dateTo || null };
      const [dash, rev] = await Promise.all([
        getDashboard(centerId, { ...period, k_sigma: sigma, ratio: legacy ? 1.25 : null }),
        listRevenue(centerId, period),
      ]);
      if (my !== seq.current) return;
      setData(dash);
      setRevenue(rev);
    } catch (e) {
      if (my === seq.current) setError(errText(e));
    } finally {
      if (my === seq.current) setLoading(false);
    }
  }, [centerId, dateFrom, dateTo, sigma, legacy]);

  useEffect(() => {
    setData(null);
    setRevenue([]);
    load();
  }, [load, hourlyRate]);

  async function afterRevenueChange() {
    await load();
    await reloadReadiness();
  }

  const badDays = data ? data.days.filter((d) => d.anomaly) : [];
  const goodCount = data
    ? data.days.filter((d) => d.anomalies.some((a) => !a.bad)).length
    : 0;

  return (
    <div>
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm font-bold uppercase tracking-widest text-opbox-bar">
            ⑨ 日次オペレーション・ダッシュボード
          </p>
          <h1 className="mt-1 text-3xl font-black text-heading">日次ダッシュボード</h1>
          <p className="mt-1 text-sm text-slate-500">
            WMS取込の日別実績から生産性・単位原価・原価率を出し、ふだんの幅から外れた日を知らせます。
          </p>
        </div>
      </div>

      {error && (
        <p className="mb-4 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}

      {centerId && (
        <section className="card mb-4 flex flex-col gap-3 p-4">
          <div className="flex flex-wrap items-end gap-3">
            <div className="flex flex-col gap-1 text-sm">
              <span className="font-bold text-heading">期間</span>
              <div className="flex flex-wrap gap-1">
                {(
                  [
                    ["30", "直近30日"],
                    ["90", "直近90日"],
                    ["all", "全部"],
                  ] as [Preset, string][]
                ).map(([p, label]) => (
                  <button
                    key={p}
                    type="button"
                    onClick={() => setPreset(p)}
                    className={`rounded-md border px-3 py-1.5 text-xs font-bold ${
                      preset === p
                        ? "border-opbox-bar bg-opbox-bar text-white"
                        : "border-slate-300 bg-white text-slate-600"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
            <label className="flex flex-col gap-1 text-sm">
              <span className="text-xs text-slate-500">開始日</span>
              <input
                type="date"
                value={dateFrom}
                onChange={(e) => editPeriod("from", e.target.value)}
                className="rounded-md border border-slate-300 px-2 py-1 text-sm"
              />
            </label>
            <label className="flex flex-col gap-1 text-sm">
              <span className="text-xs text-slate-500">終了日</span>
              <input
                type="date"
                value={dateTo}
                onChange={(e) => editPeriod("to", e.target.value)}
                className="rounded-md border border-slate-300 px-2 py-1 text-sm"
              />
            </label>
            <label className="flex flex-col gap-1 text-sm">
              <span className="font-bold text-heading">外れの判定の幅</span>
              <select
                value={sigma}
                onChange={(e) => setSigma(Number(e.target.value))}
                className="rounded-md border border-slate-300 px-2 py-1.5 text-sm"
              >
                {SIGMA_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-2 pb-1.5 text-sm text-slate-600">
              <input type="checkbox" checked={legacy} onChange={(e) => setLegacy(e.target.checked)} />
              前の判定方法も使う（平均の1.25倍）
            </label>
          </div>
          <p className="text-xs text-slate-400">
            ※ σ（シグマ）は日ごとのばらつきの大きさ。±2σ の外に出るのは、ふつうは約20日に1日です。
            {loading && " 読み込み中…"}
          </p>
        </section>
      )}

      {centerId && (
        <RevenuePanel
          centerId={centerId}
          rows={revenue}
          dateFrom={dateFrom}
          dateTo={dateTo}
          onChanged={afterRevenueChange}
          onError={setError}
        />
      )}

      {data?.warnings?.map((w) => (
        <p key={w} className="mt-4 rounded-md bg-red-50 px-3 py-2 text-sm text-red-800">
          {w}
        </p>
      ))}

      {data && data.excluded_duplicate_imports > 0 && (
        <p className="mt-4 text-xs text-slate-500">
          同じファイルの取込 {data.excluded_duplicate_imports} 件は、二重に数えないよう集計から外しています。
        </p>
      )}

      {data && (data.undated_days ?? 0) > 0 && (
        <p className="mt-2 text-xs text-slate-500">
          日付が読めない、またはありえない日付（9999年など）の出荷があります。合計には入れていますが、平均と「いつもと違う日」の判定には使っていません。
        </p>
      )}

      {data && data.days.length === 0 && (
        <p className="mt-6 rounded-md border border-slate-200 bg-slate-50 px-4 py-6 text-center text-sm text-slate-500">
          この期間の日別実績がありません。期間を広げるか、先にWMSデータを取り込んでください。
        </p>
      )}

      {data && data.days.length > 0 && (
        <>
          <div className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat label="総出荷数" value={shippedQty(data).toLocaleString("ja-JP")} />
            <Stat label="総原価" value={yen(data.total_cost_jpy)} strong />
            <Stat label="平均生産性" value={`${data.avg_productivity.toLocaleString("ja-JP")} 個/時`} />
            <Stat label="平均単位原価" value={`${yen(data.avg_cost_per_unit_jpy)}/個`} />
          </div>
          {returnsNote(data) && <p className="mt-2 text-xs text-slate-500">{returnsNote(data)}</p>}
          {data.avg_cost_ratio != null && (
            <p className="mt-2 text-sm text-slate-600">
              平均原価率{" "}
              <b className="text-heading tabular-nums">{pct(data.avg_cost_ratio)}</b>
              {data.total_revenue_jpy != null && (
                <span className="text-slate-400">（総売上 {yen(data.total_revenue_jpy)}）</span>
              )}
            </p>
          )}

          {badDays.length > 0 ? (
            <p className="mt-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-safety">
              ⚠ 悪い方に外れた日：{badDays.length}日（{badDays.slice(0, 5).map((d) => d.date).join(", ")}
              {badDays.length > 5 ? " ほか" : ""}）
            </p>
          ) : (
            <p className="mt-4 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
              悪い方に外れた日はありません。
            </p>
          )}
          {goodCount > 0 && (
            <p className="mt-1 text-xs text-emerald-700">良い方に外れた日：{goodCount}日（緑の点）</p>
          )}

          <section className="card mt-4 p-4">
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-bold text-heading">日ごとの動き</h2>
              {(Object.keys(METRIC_LABEL) as DashboardMetric[]).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setMetric(m)}
                  className={`rounded-md border px-2 py-1 text-xs font-bold ${
                    metric === m
                      ? "border-opbox-bar bg-opbox-bar text-white"
                      : "border-slate-300 bg-white text-slate-600"
                  }`}
                >
                  {METRIC_LABEL[m]}
                </button>
              ))}
            </div>
            <TrendChart data={data} metric={metric} />
          </section>

          <div className="mt-4 overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="bg-slate-100 text-heading">
                  <th className="px-3 py-2 text-left">日付</th>
                  <th className="px-3 py-2 text-right">出荷数</th>
                  <th className="px-3 py-2 text-right">延べ時間</th>
                  <th className="px-3 py-2 text-right">生産性</th>
                  <th className="px-3 py-2 text-right">単位原価</th>
                  <th className="px-3 py-2 text-right">原価率</th>
                  <th className="px-3 py-2 text-left">どちらに外れたか</th>
                </tr>
              </thead>
              <tbody>
                {data.days.map((d) => (
                  <tr
                    key={d.date}
                    className={`border-b border-slate-100 ${d.anomaly ? "bg-red-50" : ""}`}
                  >
                    <td className="px-3 py-2">
                      {d.date}
                      {d.anomaly && (
                        <span className="ml-2 rounded bg-safety px-1.5 py-0.5 text-xs font-bold text-white">
                          注意
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {d.qty.toLocaleString("ja-JP")}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">{d.hours.toFixed(1)}h</td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {d.productivity.toLocaleString("ja-JP")} 個/時
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">{yen(d.cost_per_unit_jpy)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{pct(d.cost_ratio)}</td>
                    <td className="px-3 py-2 text-xs">
                      {d.anomalies.length === 0 && <span className="text-slate-300">—</span>}
                      {d.anomalies.map((a) => (
                        <div
                          key={`${a.metric}-${a.direction}`}
                          className={a.bad ? "font-bold text-safety" : "text-emerald-700"}
                        >
                          {anomalyText(a)}
                        </div>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-3 text-xs text-slate-400">
            ※ 赤は悪い方（原価・原価率が高い、生産性が低い）、緑は良い方に外れた日です。売上を入れると原価率も出ます。
          </p>
        </>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------
// 折れ線（SVG）: 平均線・±kσ の帯・外れた日の点
// --------------------------------------------------------------------------
function TrendChart({ data, metric }: { data: Dashboard; metric: DashboardMetric }) {
  const W = 720;
  const H = 220;
  const PAD = { l: 64, r: 12, t: 12, b: 24 };
  const stat = data.stats[metric];

  const pts = useMemo(
    () =>
      data.days
        .map((d, i) => ({ i, d, v: metricValue(d, metric) }))
        .filter((p): p is { i: number; d: DashboardDay; v: number } => p.v != null),
    [data.days, metric],
  );

  if (pts.length === 0) {
    return (
      <p className="py-8 text-center text-xs text-slate-400">
        {metric === "cost_ratio" ? "売上を入れると原価率の動きが出ます。" : "表示できる値がありません。"}
      </p>
    );
  }

  const values = pts.map((p) => p.v);
  const extra = [stat?.upper, stat?.lower, stat?.mean].filter((v): v is number => v != null);
  let lo = Math.min(...values, ...extra);
  let hi = Math.max(...values, ...extra);
  if (lo === hi) {
    lo -= 1;
    hi += 1;
  }
  const n = Math.max(1, data.days.length - 1);
  const x = (i: number) => PAD.l + ((W - PAD.l - PAD.r) * i) / n;
  const y = (v: number) => PAD.t + (H - PAD.t - PAD.b) * (1 - (v - lo) / (hi - lo));

  const path = pts
    .map((p, k) => `${k === 0 ? "M" : "L"}${x(p.i).toFixed(1)},${y(p.v).toFixed(1)}`)
    .join(" ");
  const marks = pts.flatMap((p) =>
    p.d.anomalies.filter((a) => a.metric === metric).map((a) => ({ p, a })),
  );
  const first = data.days[0]?.date ?? "";
  const last = data.days[data.days.length - 1]?.date ?? "";

  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" role="img" aria-label={METRIC_LABEL[metric]}>
        {stat?.upper != null && stat?.lower != null && (
          <rect
            x={PAD.l}
            width={W - PAD.l - PAD.r}
            y={y(stat.upper)}
            height={Math.max(0, y(stat.lower) - y(stat.upper))}
            fill="#e2e8f0"
            opacity={0.6}
          />
        )}
        {stat && (
          <line
            x1={PAD.l}
            x2={W - PAD.r}
            y1={y(stat.mean)}
            y2={y(stat.mean)}
            stroke="#64748b"
            strokeDasharray="4 3"
          />
        )}
        <path d={path} fill="none" stroke="#334155" strokeWidth={1.5} />
        {marks.map(({ p, a }) => (
          <circle
            key={`${p.d.date}-${a.direction}`}
            cx={x(p.i)}
            cy={y(p.v)}
            r={4}
            fill={a.bad ? "#dc2626" : "#16a34a"}
          >
            <title>{`${p.d.date} ${anomalyText(a)}`}</title>
          </circle>
        ))}
        <text x={PAD.l - 6} y={y(hi) + 4} textAnchor="end" fontSize={10} fill="#64748b">
          {fmtMetric(metric, hi)}
        </text>
        <text x={PAD.l - 6} y={y(lo)} textAnchor="end" fontSize={10} fill="#64748b">
          {fmtMetric(metric, lo)}
        </text>
        <text x={PAD.l} y={H - 6} fontSize={10} fill="#64748b">
          {first}
        </text>
        <text x={W - PAD.r} y={H - 6} textAnchor="end" fontSize={10} fill="#64748b">
          {last}
        </text>
      </svg>
      <p className="mt-1 text-xs text-slate-500">
        点線＝平均 {fmtMetric(metric, stat?.mean ?? null)}
        {stat?.upper != null && stat?.lower != null ? (
          <>
            ／灰色の帯＝ふだんの幅（±{data.k_sigma}σ：{fmtMetric(metric, stat.lower)}〜
            {fmtMetric(metric, stat.upper)}）
          </>
        ) : (stat?.n ?? 0) < (data.min_days ?? 0) ? (
          `／日数が少ないため外れの判定はしていません（${data.min_days}日以上で判定します。いま ${
            stat?.n ?? 0
          }日）`
        ) : (
          "／毎日同じ値のため外れの判定はしていません"
        )}
      </p>
    </div>
  );
}

// --------------------------------------------------------------------------
// 売上: CSV 取込・手入力・一覧と削除
// --------------------------------------------------------------------------
function RevenuePanel({
  centerId,
  rows,
  dateFrom,
  dateTo,
  onChanged,
  onError,
}: {
  centerId: string;
  rows: RevenueRow[];
  dateFrom: string;
  dateTo: string;
  onChanged: () => Promise<void>;
  onError: (msg: string | null) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [onDup, setOnDup] = useState<"error" | "sum">("error");
  const [result, setResult] = useState<RevenueUpload | null>(null);
  const [revText, setRevText] = useState("");
  const [busy, setBusy] = useState(false);

  async function run(fn: () => Promise<boolean>) {
    setBusy(true);
    onError(null);
    try {
      if (await fn()) await onChanged();
    } catch (e) {
      onError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  const upload = () =>
    run(async () => {
      if (!file) return false;
      setResult(null);
      setResult(await uploadRevenue(centerId, file, onDup));
      return true;
    });

  const saveText = () =>
    run(async () => {
      // 3桁区切り・¥・円・タブ区切り（Excel の貼り付け）も読む。読めない行があれば保存せず知らせる（TP-BH7-03・04）
      const parsed = parseRevenueText(revText);
      const problem = revenueTextProblem(parsed);
      if (problem) {
        onError(problem);
        return false;
      }
      await putRevenue(centerId, parsed.rows);
      setRevText("");
      return true;
    });

  const removeDay = (date: string) =>
    run(async () => {
      if (!window.confirm(`${date} の売上を消します。よろしいですか？`)) return false;
      await deleteRevenueDay(centerId, date);
      return true;
    });

  const removeRange = () =>
    run(async () => {
      const label = `${dateFrom || "最初"} 〜 ${dateTo || "最後"}`;
      if (
        !window.confirm(
          `${label} の売上 ${rows.length} 日分をまとめて消します。元に戻せません。よろしいですか？`,
        )
      ) {
        return false;
      }
      await deleteRevenueRange(centerId, { date_from: dateFrom || null, date_to: dateTo || null });
      return true;
    });

  const hasPeriod = Boolean(dateFrom || dateTo);
  const panelRef = useRef<HTMLDetailsElement>(null);
  // 準備状況などから「#revenue」で来たら開いておく（TP-BH2-05）
  useEffect(() => {
    if (typeof window !== "undefined" && window.location.hash === "#revenue" && panelRef.current) {
      panelRef.current.open = true;
    }
  }, []);

  return (
    <details id="revenue" ref={panelRef} className="card scroll-mt-4 p-4">
      <summary className="cursor-pointer text-sm font-bold text-heading">
        売上/請求を入れる・直す（原価率を出す）
        <span className="ml-2 text-xs font-normal text-slate-500">この期間 {rows.length} 日分</span>
      </summary>

      <div className="mt-3 flex flex-col gap-4">
        <div>
          <p className="text-sm font-bold text-heading">CSV で取り込む</p>
          <p className="mt-1 text-xs text-slate-500">
            見出しの例 <code>日付,売上</code>（「請求額」「金額」も可）。UTF-8・Shift-JIS どちらでも読めます。すでにある日付は上書きします。
          </p>
          <div className="mt-2 flex flex-wrap items-end gap-3">
            <input
              type="file"
              accept=".csv,.tsv,.txt,text/csv,text/plain"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              className="text-sm"
            />
            <label className="flex flex-col gap-1 text-xs text-slate-500">
              ファイルの中で同じ日付が2回あったら
              <select
                value={onDup}
                onChange={(e) => setOnDup(e.target.value as "error" | "sum")}
                className="rounded-md border border-slate-300 px-2 py-1 text-sm text-heading"
              >
                <option value="error">取り込まずに知らせる（おすすめ）</option>
                <option value="sum">合計して取り込む</option>
              </select>
            </label>
            <button
              type="button"
              onClick={upload}
              disabled={busy || !file}
              className="btn-secondary !py-2 disabled:opacity-60"
            >
              {busy ? "取込中…" : "CSV を取り込む"}
            </button>
          </div>
          {result && (
            <div className="mt-2 rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
              {result.rows_read}行を読み、新しく {result.inserted} 日・上書き {result.updated} 日。
              {result.duplicate_dates.length > 0 && (
                <> 同じ日付を合計：{result.duplicate_dates.join(", ")}。</>
              )}
              {result.skipped.length > 0 && (
                <ul className="mt-1 list-disc pl-5 text-amber-800">
                  {result.skipped.slice(0, 10).map((s) => (
                    <li key={s.line}>
                      {s.line}行目：{s.reason}
                    </li>
                  ))}
                  {result.skipped.length > 10 && <li>ほか {result.skipped.length - 10} 行</li>}
                </ul>
              )}
            </div>
          )}
        </div>

        <div>
          <p className="text-sm font-bold text-heading">手で入れる</p>
          <p className="mt-1 text-xs text-slate-500">
            1行に「日付,売上金額」（例 <code>2026-07-16,50000</code>）。Excel の2列（日付・売上）をそのまま貼っても読めます。
          </p>
          <textarea
            value={revText}
            onChange={(e) => setRevText(e.target.value)}
            rows={3}
            placeholder={"2026-07-16,50000\n2026-07-17,48000"}
            className="mt-2 w-full rounded-md border border-slate-300 px-3 py-2 font-mono text-xs"
          />
          <button
            type="button"
            onClick={saveText}
            disabled={busy || !revText.trim()}
            className="btn-secondary mt-2 !py-2 disabled:opacity-60"
          >
            {busy ? "保存中…" : "売上を保存"}
          </button>
        </div>

        <div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm font-bold text-heading">この期間の売上</p>
            <button
              type="button"
              onClick={removeRange}
              disabled={busy || !hasPeriod || rows.length === 0}
              className="rounded-md border border-red-200 px-2 py-1 text-xs font-bold text-safety disabled:opacity-40"
              title={hasPeriod ? "" : "期間を選ぶと使えます"}
            >
              この期間をまとめて消す
            </button>
          </div>
          {rows.length === 0 ? (
            <p className="mt-2 text-xs text-slate-400">この期間の売上はまだありません。</p>
          ) : (
            <div className="mt-2 max-h-64 overflow-y-auto">
              <table className="w-full border-collapse text-xs">
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.date} className="border-b border-slate-100">
                      <td className="px-2 py-1">{r.date}</td>
                      <td className="px-2 py-1 text-right tabular-nums">{yen(r.amount_jpy)}</td>
                      <td className="px-2 py-1 text-right">
                        <button
                          type="button"
                          onClick={() => removeDay(r.date)}
                          disabled={busy}
                          className="text-safety underline disabled:opacity-40"
                        >
                          消す
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </details>
  );
}
