"use client";

// 需要予測（W2）品目詳細: 需要グラフ（実績・学習に使った値・欠品・発売前・まとめ出荷の抑制・
// 予測と80%の幅・販促）、在庫の見通し、予測方法の比較、在庫・発注の設定（保存すると再計算）。
// 数値はすべて API（GET /api/forecast/centers/{id}/items/{code}/detail）の値。

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useReducer, useRef, useState } from "react";
import {
  md,
  qty,
  ServiceLevelPicker,
  StatusBadge,
  toServiceLevel,
} from "@/components/ops/ForecastParts";
import { useOpsCenter } from "@/components/ops/OpsCenterContext";
import Stat from "@/components/ops/Stat";
import { deleteForecastItem, getForecastItemDetail, saveForecastItem } from "@/lib/api";
import { readParams } from "@/lib/inputs";
import { coverWeeksText, pct, yen } from "@/lib/format";
import { fvaBaseText } from "@/lib/fva";
import {
  initialLoad,
  loadingText,
  reloadReducer,
  type ReloadAction,
  type ReloadState,
} from "@/lib/reloadState";
import type { ForecastItemDetail, OnOrder, ServiceLevel } from "@/lib/types";

function message(e: unknown): string {
  return e instanceof Error ? e.message.replace(/^API \d+: /, "") : String(e);
}

export default function ForecastItemPage() {
  return (
    <Suspense fallback={<p className="text-sm text-slate-400">読み込み中…</p>}>
      <ItemView />
    </Suspense>
  );
}

type DetailState = ReloadState<ForecastItemDetail>;
const detailReducer = (s: DetailState, a: ReloadAction<ForecastItemDetail>): DetailState => reloadReducer(s, a);

function ItemView() {
  const params = useParams<{ code: string }>();
  const search = useSearchParams();
  const code = decodeURIComponent(typeof params?.code === "string" ? params.code : "");
  const { centerId } = useOpsCenter();
  const [sl, setSl] = useState<ServiceLevel>(toServiceLevel(search?.get("sl")));
  // 読み直しの途中・失敗でも前の結果を残す（M4）。いちばん新しい読み込みの応答だけを使う。
  const [st, dispatch] = useReducer(detailReducer, undefined, () => initialLoad<ForecastItemDetail>());
  const seqRef = useRef(0);
  const d = st.data;
  const error = st.error;
  const busyText = loadingText(st);

  /** 読み込んで、結果を出せたら true。 */
  const load = useCallback(async (): Promise<boolean> => {
    if (!centerId || !code) return false;
    const seq = ++seqRef.current;
    dispatch({ type: "start", seq });
    try {
      dispatch({ type: "done", seq, data: await getForecastItemDetail(centerId, code, sl, 13) });
      return true;
    } catch (e) {
      dispatch({ type: "fail", seq, error: message(e) });
      return false;
    }
  }, [centerId, code, sl]);

  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center gap-3 text-sm">
        <Link href={`/ops/forecast?sl=${sl}`}>← 需要予測の一覧</Link>
      </div>
      {error && (
        <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {d ? `計算し直せませんでした（${error}）。前の結果を表示しています。` : error}
        </p>
      )}
      {!d && !error && <p className="text-sm text-slate-400">計算中…</p>}
      {d && busyText && (
        <p
          role="status"
          className="sticky top-2 z-10 mb-3 w-fit rounded-full border border-blue-200 bg-blue-50 px-3 py-1 text-xs font-bold text-opbox-bar shadow-sm"
        >
          {busyText}
        </p>
      )}
      {d && (
        <div aria-busy={st.loading} className={st.loading ? "opacity-60 transition-opacity" : "transition-opacity"}>
          <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
            <div>
              <p className="text-sm font-bold uppercase tracking-widest text-opbox-bar">
                需要予測（段4）・商品の詳細
              </p>
              <h1 className="mt-1 text-2xl font-black text-heading">{d.item_name ?? d.item_code}</h1>
              <p className="mt-1 text-xs text-slate-500">
                {d.item_code}・荷姿 {d.uom}・ABC {d.abc_rank ?? "—"}・売れ方「{d.pattern_label}」・予測のしかた「
                {d.method_label}」
              </p>
            </div>
            <StatusBadge status={d.status} label={d.status_label} />
          </div>

          <section className="card flex flex-wrap items-center gap-x-6 gap-y-2 p-4">
            <ServiceLevelPicker value={sl} onChange={setSl} />
            <span className="text-xs text-slate-400">予測は {md(d.as_of_week)} の週から13週</span>
          </section>

          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Stat label="4週の予測" value={qty(d.next4_qty)} strong />
            <Stat label="予測のずれ" value={pct(d.wape, 0)} />
            <Stat
              label={`${fvaBaseText(d.fva_baseline)}より`}
              value={d.fva == null ? "—" : `${d.fva >= 0 ? "" : "▲"}${pct(Math.abs(d.fva), 0)} ${d.fva >= 0 ? "改善" : "悪化"}`}
            />
            <Stat label="在庫週数" value={coverWeeksText(d.weeks_of_cover)} />
            <Stat label="欠品しそうな週" value={d.stockout_week ? `${md(d.stockout_week)} の週` : "なし"} />
            <Stat
              label="発注のおすすめ"
              value={d.order_qty > 0 ? qty(d.order_qty) : d.stockout_week ? "今週は不要" : "なし"}
            />
          </div>

          {d.warnings.length > 0 && (
            <ul className="mt-3 space-y-1 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
              {d.warnings.map((w) => (
                <li key={w}>・{w}</li>
              ))}
            </ul>
          )}

          <section className="card mt-4 p-5">
            <h2 className="text-lg font-bold text-heading">出荷の実績と予測</h2>
            <DemandChart d={d} />
            <Legend />
          </section>

          <section className="card mt-4 p-5">
            <h2 className="text-lg font-bold text-heading">在庫の見通し</h2>
            {d.forecast.some((f) => f.projected_stock != null) ? (
              <>
                <StockChart d={d} />
                <p className="mt-1 text-xs text-slate-500">
                  発注点 {qty(d.reorder_point)}（＝リードタイム {d.lead_time_weeks} 週の予測＋安全在庫{" "}
                  {qty(d.safety_stock)}）。在庫がこの線を下回る前に発注します。
                </p>
              </>
            ) : (
              <p className="mt-2 text-sm text-slate-500">
                在庫が未入力のため見通しを出せません。下の「在庫・発注の設定」に手持ち在庫を入れるか、
                <Link href={`/ops/forecast?sl=${sl}`}>一覧</Link>から在庫CSVを取り込んでください。
              </p>
            )}
          </section>

          <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
            <section className="card p-5">
              <h2 className="text-lg font-bold text-heading">予測のしかたの比べ方</h2>
              <p className="mt-1 text-xs text-slate-500">
                直近13週を隠して当て、いちばんずれが小さい方法を選びました（★）。
              </p>
              {d.backtest.length === 0 ? (
                <p className="mt-2 text-sm text-slate-500">
                  データが短いため比べていません（{d.method_label}で予測）。
                </p>
              ) : (
                <table className="mt-2 w-full border-collapse text-sm">
                  <thead>
                    <tr className="bg-slate-100 text-heading">
                      <th className="px-2 py-1.5 text-left">方法</th>
                      <th className="px-2 py-1.5 text-right">ずれ</th>
                      <th className="px-2 py-1.5 text-right">かたより</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.backtest.map((b) => (
                      <tr key={b.method} className="border-b border-slate-100">
                        <td className="px-2 py-1.5">
                          {b.method === d.method && <span className="mr-1 text-amber-500">★</span>}
                          {b.label}
                        </td>
                        <td className="px-2 py-1.5 text-right tabular-nums">{pct(b.wape, 1)}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums">
                          {b.bias != null && b.bias > 0 ? "+" : ""}
                          {pct(b.bias, 1)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {d.backtest_window.length > 0 && (
                <details className="mt-3 text-sm">
                  <summary className="cursor-pointer text-xs text-slate-500">
                    隠した13週の実績と予測を見る
                  </summary>
                  <table className="mt-2 w-full border-collapse text-xs">
                    <thead>
                      <tr className="bg-slate-50">
                        <th className="px-2 py-1 text-left">週</th>
                        <th className="px-2 py-1 text-right">実績</th>
                        <th className="px-2 py-1 text-right">予測</th>
                      </tr>
                    </thead>
                    <tbody>
                      {d.backtest_window.map((p) => (
                        <tr key={p.week} className="border-b border-slate-100">
                          <td className="px-2 py-1">{md(p.week)}</td>
                          <td className="px-2 py-1 text-right tabular-nums">
                            {p.actual == null ? "（欠品で除外）" : qty(p.actual)}
                          </td>
                          <td className="px-2 py-1 text-right tabular-nums">{qty(p.predicted)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </details>
              )}
              <p className="mt-3 text-xs text-slate-400">
                ※ ずれ＝WAPE、かたより＝予測が実績より多い（＋）か少ない（−）か。売れ方の指標 ADI{" "}
                {d.adi == null ? "—" : d.adi.toFixed(2)}・CV² {d.cv2.toFixed(2)}
                {d.promo_coef > 0 && `・販促の効き 強さ1あたり ${d.promo_coef.toFixed(2)}`}
              </p>
            </section>

            <ParamsForm d={d} centerId={centerId} onSaved={load} />
          </div>
        </div>
      )}
    </div>
  );
}

// --------------------------------------------------------------------------
// グラフ
// --------------------------------------------------------------------------
const W = 760;
const H = 260;
const PAD = { l: 44, r: 10, t: 12, b: 34 };

function niceMax(v: number): number {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  const n = v / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
}

function DemandChart({ d }: { d: ForecastItemDetail }) {
  const hist = d.history;
  const fc = d.forecast;
  const n = hist.length + fc.length;
  const ymax = niceMax(
    Math.max(1, ...hist.map((h) => h.qty), ...fc.map((f) => f.hi80)),
  );
  const iw = W - PAD.l - PAD.r;
  const ih = H - PAD.t - PAD.b;
  const x = (i: number) => PAD.l + (n <= 1 ? 0 : (i / (n - 1)) * iw);
  const y = (v: number) => PAD.t + ih - (v / ymax) * ih;
  const startX = x(hist.length - 0.5);
  const raw = hist.map((h, i) => `${x(i)},${y(h.qty)}`).join(" ");
  const used = hist
    .map((h, i) => (h.used_value == null ? null : `${x(i)},${y(h.used_value)}`))
    .filter(Boolean)
    .join(" ");
  const fcLine = [
    hist.length ? `${x(hist.length - 1)},${y(hist[hist.length - 1].used_value ?? hist[hist.length - 1].qty)}` : "",
    ...fc.map((f, i) => `${x(hist.length + i)},${y(f.qty)}`),
  ]
    .filter(Boolean)
    .join(" ");
  const band = [
    ...fc.map((f, i) => `${x(hist.length + i)},${y(f.hi80)}`),
    ...fc.map((f, i) => `${x(hist.length + i)},${y(f.lo80)}`).reverse(),
  ].join(" ");
  const pre = hist.findIndex((h) => h.reason !== "発売前");
  const preEnd = pre < 0 ? hist.length : pre;
  const allPromo = [...hist.map((h) => h.promo), ...fc.map((f) => f.promo)];
  const maxPromo = Math.max(1, ...allPromo);
  const ticks = [0, ymax / 2, ymax];
  // 年ごとの目盛り（各年の最初の週）
  const labels: { i: number; text: string }[] = [];
  const weeks = [...hist.map((h) => h.week), ...fc.map((f) => f.week)];
  weeks.forEach((w, i) => {
    const prev = weeks[i - 1];
    if (i === 0 || (prev && prev.slice(0, 7) !== w.slice(0, 7) && ["01", "04", "07", "10"].includes(w.slice(5, 7)))) {
      labels.push({ i, text: `${w.slice(2, 4)}/${Number(w.slice(5, 7))}` });
    }
  });

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="mt-2 h-auto w-full" role="img" aria-label="出荷の実績と予測">
      <defs>
        <pattern id="prelaunch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <line x1="0" y1="0" x2="0" y2="6" stroke="#cbd5e1" strokeWidth="2" />
        </pattern>
      </defs>
      {ticks.map((t) => (
        <g key={t}>
          <line x1={PAD.l} x2={W - PAD.r} y1={y(t)} y2={y(t)} stroke="#e2e8f0" />
          <text x={PAD.l - 4} y={y(t) + 3} textAnchor="end" fontSize={10} className="fill-slate-400">
            {Math.round(t).toLocaleString("ja-JP")}
          </text>
        </g>
      ))}
      {preEnd > 0 && (
        <rect x={PAD.l} y={PAD.t} width={Math.max(0, x(preEnd) - PAD.l)} height={ih} fill="url(#prelaunch)">
          <title>発売前</title>
        </rect>
      )}
      <rect x={startX} y={PAD.t} width={W - PAD.r - startX} height={ih} fill="#EBF5FF" opacity={0.5} />
      {/* 販促（下の目盛り） */}
      {allPromo.map((p, i) =>
        p > 0 ? (
          <rect
            key={`p${i}`}
            x={x(i) - 1.5}
            y={PAD.t + ih - (p / maxPromo) * 14}
            width={3}
            height={(p / maxPromo) * 14}
            fill="#f59e0b"
          >
            <title>{`${md(weeks[i])} の週 販促 ${p}`}</title>
          </rect>
        ) : null,
      )}
      <polygon points={band} fill="#1A56DB" opacity={0.15} />
      <polyline points={raw} fill="none" stroke="#94a3b8" strokeWidth={1.2} />
      {used && <polyline points={used} fill="none" stroke="#475569" strokeWidth={1} strokeDasharray="3 2" opacity={0.6} />}
      <polyline points={fcLine} fill="none" stroke="#1A56DB" strokeWidth={2} />
      {hist.map((h, i) =>
        h.reason === "欠品" ? (
          <g key={`s${i}`} stroke="#dc2626" strokeWidth={1.8}>
            <line x1={x(i) - 4} x2={x(i) + 4} y1={y(h.qty) - 4} y2={y(h.qty) + 4} />
            <line x1={x(i) - 4} x2={x(i) + 4} y1={y(h.qty) + 4} y2={y(h.qty) - 4} />
            <title>{`${md(h.week)} の週 欠品（学習から除外）`}</title>
          </g>
        ) : h.reason === "まとめ出荷を抑制" && h.used_value != null ? (
          <g key={`c${i}`}>
            <polygon
              points={`${x(i)},${y(h.used_value) - 6} ${x(i) - 5},${y(h.used_value) + 3} ${x(i) + 5},${y(h.used_value) + 3}`}
              fill="#7c3aed"
            />
            <title>{`${md(h.week)} の週 まとめ出荷 ${qty(h.qty)} → ${qty(h.used_value)} に抑えて学習`}</title>
          </g>
        ) : null,
      )}
      {labels.map((l) => (
        <text key={l.i} x={x(l.i)} y={H - 18} textAnchor="middle" fontSize={10} className="fill-slate-500">
          {l.text}
        </text>
      ))}
      <text x={startX + 4} y={PAD.t + 12} fontSize={10} className="fill-opbox-bar">
        予測 →
      </text>
      <text x={PAD.l} y={H - 4} fontSize={9} className="fill-slate-400">
        年/月
      </text>
    </svg>
  );
}

function Legend() {
  const item = (el: React.ReactNode, text: string) => (
    <span className="inline-flex items-center gap-1">
      {el}
      {text}
    </span>
  );
  return (
    <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
      {item(<span className="inline-block h-0.5 w-5 bg-slate-400" />, "実績")}
      {item(<span className="inline-block h-0.5 w-5 border-t border-dashed border-slate-600" />, "学習に使った値")}
      {item(<span className="inline-block h-0.5 w-5 bg-opbox-bar" />, "予測")}
      {item(<span className="inline-block h-3 w-5 bg-opbox-bar/20" />, "予測の幅（80%）")}
      {item(<span className="font-bold text-red-600">×</span>, "欠品の週（学習から除外）")}
      {item(<span className="text-violet-600">▲</span>, "まとめ出荷を抑えた週")}
      {item(<span className="inline-block h-3 w-5 border border-slate-300 bg-[repeating-linear-gradient(45deg,#cbd5e1_0,#cbd5e1_2px,transparent_2px,transparent_6px)]" />, "発売前")}
      {item(<span className="inline-block h-3 w-1 bg-amber-500" />, "販促")}
    </div>
  );
}

function StockChart({ d }: { d: ForecastItemDetail }) {
  const pts = d.forecast.map((f) => f.projected_stock ?? 0);
  const n = pts.length;
  const lo = Math.min(0, ...pts);
  const hi = niceMax(Math.max(1, ...pts, d.reorder_point, d.safety_stock));
  const h = 200;
  const iw = W - PAD.l - PAD.r;
  const ih = h - PAD.t - PAD.b;
  const x = (i: number) => PAD.l + (n <= 1 ? 0 : (i / (n - 1)) * iw);
  const y = (v: number) => PAD.t + ih - ((v - lo) / (hi - lo || 1)) * ih;
  const so = d.stockout_week ? d.forecast.findIndex((f) => f.week === d.stockout_week) : -1;
  return (
    <svg viewBox={`0 0 ${W} ${h}`} className="mt-2 h-auto w-full" role="img" aria-label="在庫の見通し">
      <line x1={PAD.l} x2={W - PAD.r} y1={y(0)} y2={y(0)} stroke="#94a3b8" />
      <text x={PAD.l - 4} y={y(0) + 3} textAnchor="end" fontSize={10} className="fill-slate-400">0</text>
      <text x={PAD.l - 4} y={y(hi) + 3} textAnchor="end" fontSize={10} className="fill-slate-400">
        {Math.round(hi).toLocaleString("ja-JP")}
      </text>
      <line x1={PAD.l} x2={W - PAD.r} y1={y(d.reorder_point)} y2={y(d.reorder_point)} stroke="#f59e0b" strokeDasharray="5 3" />
      <text x={W - PAD.r} y={y(d.reorder_point) - 3} textAnchor="end" fontSize={10} fill="#b45309">
        発注点
      </text>
      <line x1={PAD.l} x2={W - PAD.r} y1={y(d.safety_stock)} y2={y(d.safety_stock)} stroke="#10b981" strokeDasharray="2 3" />
      <text x={W - PAD.r} y={y(d.safety_stock) + 11} textAnchor="end" fontSize={10} fill="#047857">
        安全在庫
      </text>
      {so >= 0 && (
        <g>
          <line x1={x(so)} x2={x(so)} y1={PAD.t} y2={PAD.t + ih} stroke="#dc2626" strokeWidth={1.5} />
          <text x={x(so) + 3} y={PAD.t + 10} fontSize={10} fill="#dc2626">
            欠品しそう
          </text>
        </g>
      )}
      <polyline points={pts.map((v, i) => `${x(i)},${y(v)}`).join(" ")} fill="none" stroke="#1A56DB" strokeWidth={2} />
      {pts.map((v, i) => (
        <circle key={i} cx={x(i)} cy={y(v)} r={2.5} fill={v < 0 ? "#dc2626" : "#1A56DB"}>
          <title>{`${md(d.forecast[i].week)} の週末 ${qty(v)}`}</title>
        </circle>
      ))}
      {d.forecast.map((f, i) => (
        <text key={f.week} x={x(i)} y={h - 14} textAnchor="middle" fontSize={10} className="fill-slate-500">
          {md(f.week)}
        </text>
      ))}
    </svg>
  );
}

// --------------------------------------------------------------------------
// 在庫・発注の設定
// --------------------------------------------------------------------------
function ParamsForm({
  d,
  centerId,
  onSaved,
}: {
  d: ForecastItemDetail;
  centerId: string;
  /** 計算し直す。結果を出せたら true（失敗の知らせはページの上に出る）。 */
  onSaved: () => Promise<boolean>;
}) {
  const p = d.params;
  const [onHand, setOnHand] = useState(p.params_on_hand == null ? "" : String(p.params_on_hand));
  const [orders, setOrders] = useState<OnOrder[]>(p.on_order);
  const [lt, setLt] = useState(String(p.lead_time_weeks));
  const [lot, setLot] = useState(String(p.lot_size));
  const [price, setPrice] = useState(p.unit_price_jpy == null ? "" : String(p.unit_price_jpy));
  const [sec, setSec] = useState(p.sec_per_unit == null ? "" : String(p.sec_per_unit));
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    setOnHand(p.params_on_hand == null ? "" : String(p.params_on_hand));
    setOrders(p.on_order);
    setLt(String(p.lead_time_weeks));
    setLot(String(p.lot_size));
    setPrice(p.unit_price_jpy == null ? "" : String(p.unit_price_jpy));
    setSec(p.sec_per_unit == null ? "" : String(p.sec_per_unit));
  }, [p]);

  async function save() {
    const read = readParams({ onHand, lt, lot, price, sec });
    if (!read.ok) {
      setMsg(read.error);
      return;
    }
    setBusy(true);
    setMsg(null);
    try {
      await saveForecastItem(centerId, d.item_code, {
        item_name: d.item_name,
        ...read.values,
        on_order: orders.filter((o) => o.week_offset >= 1 && o.qty > 0),
      });
      const ok = await onSaved();
      setMsg(ok ? "保存して計算し直しました。" : "保存しました。計算し直せなかったので、もう一度押してください。");
    } catch (e) {
      setMsg(message(e));
    } finally {
      setBusy(false);
    }
  }

  async function reset() {
    setBusy(true);
    setMsg(null);
    try {
      await deleteForecastItem(centerId, d.item_code);
      const ok = await onSaved();
      setMsg(ok ? "設定を消して、最初の値に戻しました。" : "設定を消しました。計算し直せなかったので、ページを読み直してください。");
    } catch (e) {
      setMsg(message(e));
    } finally {
      setBusy(false);
    }
  }

  const field = "rounded-md border border-slate-300 px-2 py-1.5 text-right text-sm tabular-nums";
  return (
    <section className="card p-5">
      <h2 className="text-lg font-bold text-heading">在庫・発注の設定</h2>
      <p className="mt-1 text-xs text-slate-500">保存すると、すぐに計算し直します。</p>
      <div className="mt-3 grid grid-cols-2 gap-3 text-sm">
        <label className="flex flex-col gap-1">
          <span className="text-xs text-slate-500">手持ち在庫</span>
          <input value={onHand} onChange={(e) => setOnHand(e.target.value)} inputMode="decimal"
            placeholder={p.latest_inventory_qty != null ? `CSV ${p.latest_inventory_qty}` : "未入力"} className={field} />
          <span className="text-[11px] text-slate-400">
            空欄なら在庫CSVの最新値
            {p.latest_inventory_date ? `（${p.latest_inventory_date}：${qty(p.latest_inventory_qty)}）` : "（未取込）"}
          </span>
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-xs text-slate-500">リードタイム（週）</span>
          <input value={lt} onChange={(e) => setLt(e.target.value)} inputMode="numeric" className={field} />
          <span className="text-[11px] text-slate-400">発注してから届くまで</span>
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-xs text-slate-500">発注単位</span>
          <input value={lot} onChange={(e) => setLot(e.target.value)} inputMode="decimal" className={field} />
          <span className="text-[11px] text-slate-400">この数の倍数で発注をすすめます</span>
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-xs text-slate-500">単価（円）</span>
          <input value={price} onChange={(e) => setPrice(e.target.value)} inputMode="decimal" placeholder="未入力" className={field} />
          <span className="text-[11px] text-slate-400">ABC（金額）に使う{p.unit_price_jpy != null && `・${yen(p.unit_price_jpy)}`}</span>
        </label>
        <label className="col-span-2 flex flex-col gap-1">
          <span className="text-xs text-slate-500">1個あたりの作業秒</span>
          <input value={sec} onChange={(e) => setSec(e.target.value)} inputMode="decimal"
            placeholder={`自動（いま ${d.sec_per_unit} 秒）`} className={`${field} max-w-[12rem]`} />
          <span className="text-[11px] text-slate-400">空欄なら標準時間（ピッキング＋梱包）から自動。必要人時に使います</span>
        </label>
      </div>

      <div className="mt-4">
        <p className="text-xs text-slate-500">入荷予定</p>
        {orders.length === 0 && <p className="mt-1 text-xs text-slate-400">なし</p>}
        {(p.on_order_past ?? []).length > 0 && (
          <p className="mt-1 rounded-md bg-amber-50 px-2 py-1 text-xs text-amber-800">
            予定の週になった入荷予定（
            {(p.on_order_past ?? []).map((o) => `${o.arrival_week ?? "—"}の週に${qty(o.qty)}`).join("・")}
            ）は予測に入れていません。届いていれば在庫CSVを取り込み、まだなら足し直してください。
          </p>
        )}
        <ul className="mt-1 space-y-1">
          {orders.map((o, i) => (
            <li key={i} className="flex flex-wrap items-center gap-2 text-sm">
              <input
                type="number" min={1} max={52} value={o.week_offset}
                onChange={(e) => setOrders(orders.map((x, j) => (j === i ? { ...x, week_offset: Number(e.target.value) || 1 } : x)))}
                className={`${field} w-16`} aria-label="何週後"
              />
              <span className="text-xs text-slate-500">週後に</span>
              <input
                type="number" min={0} value={o.qty}
                onChange={(e) => setOrders(orders.map((x, j) => (j === i ? { ...x, qty: Number(e.target.value) || 0 } : x)))}
                className={`${field} w-24`} aria-label="数量"
              />
              <span className="text-xs text-slate-500">入る</span>
              <button type="button" onClick={() => setOrders(orders.filter((_, j) => j !== i))} className="text-xs text-red-700 underline">
                削除
              </button>
            </li>
          ))}
        </ul>
        <button type="button" onClick={() => setOrders([...orders, { week_offset: 1, qty: 0 }])} className="mt-1 text-xs underline">
          ＋ 入荷予定を足す
        </button>
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <button type="button" onClick={save} disabled={busy} className="btn-primary !py-2 disabled:opacity-60">
          {busy ? "計算し直しています…" : "保存して計算し直す"}
        </button>
        {p.has_params && (
          <button type="button" onClick={reset} disabled={busy} className="btn-secondary !py-2 disabled:opacity-60">
            設定を消す
          </button>
        )}
      </div>
      {msg && <p className="mt-2 text-xs text-slate-600">{msg}</p>}
    </section>
  );
}
