"use client";

// ABC分析（W8）。センターの全取込（同じファイルの二重取込は除く）を通して、
// 出荷数で見る ABC と、出荷回数（出荷明細の行数）で見る ABC を、期間を指定して出す。
// 要約カード・パレート曲線・数量×回数の 3×3 表・品目表・CSV ダウンロード（ブラウザ内で作る）。

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ApiError, getCenterAbc } from "@/lib/api";
import type { AbcBasis, AbcCenter, AbcCenterRow, AbcRank } from "@/lib/types";
import Stat from "@/components/ops/Stat";
import { useOpsCenter } from "@/components/ops/OpsCenterContext";
import { sampleButtonLabel } from "@/lib/centerList";
import { num, pct } from "@/lib/format";
import { csvCell, csvTextCell } from "@/lib/csv";
import { abcNetNote } from "@/lib/dashboardText";

type Preset = "13" | "26" | "52" | "all" | "custom";

const PRESETS: [Preset, string][] = [
  ["13", "直近13週"],
  ["26", "直近26週"],
  ["52", "直近1年"],
  ["all", "全部"],
];

const RANKS: AbcRank[] = ["A", "B", "C"];

const RANK_COLOR: Record<string, string> = {
  A: "bg-opbox-bar text-white",
  B: "bg-blue-200 text-heading",
  C: "bg-slate-200 text-slate-600",
};

const RANK_NOTE: Record<string, string> = {
  A: "よく出る",
  B: "ふつう",
  C: "あまり出ない",
};

/** 3×3 表の読み方（数量ランク-回数ランク）。 */
const CROSS_NOTE: Record<string, string> = {
  "A-A": "主力品。出口のすぐ近くへ",
  "A-C": "まとめ買い品。量は多いが取りに行く回数は少ない",
  "C-A": "少しずつ何度も出る品。回数が多いので近くへ",
  "C-C": "あまり出ない品。奥の棚で十分",
};

const TABLE_LIMIT = 100;

function errText(e: unknown): string {
  return e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e);
}

/** 'YYYY-MM-DD' から n−1 日前（直近 n 日の開始日）。 */
function daysBefore(iso: string, n: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - (n - 1));
  return d.toISOString().slice(0, 10);
}

function downloadCsv(data: AbcCenter) {
  const head = ["順位", "ランク", "出荷数ランク", "回数ランク", "商品コード", "商品名", "出荷数", "出荷回数", "構成比", "累積"];
  const lines = [head.join(",")];
  data.rows.forEach((r, i) => {
    lines.push(
      // 商品名・コードが = + - @ で始まっても数式にしない。コードは文字のまま（TP-BH15-12）
      [
        csvCell(i + 1), csvCell(r.rank), csvCell(r.rank_qty), csvCell(r.rank_lines), csvTextCell(r.item_code),
        csvCell(r.item_name), csvCell(r.qty), csvCell(r.lines), csvCell(r.share), csvCell(r.cum_share),
      ].join(","),
    );
  });
  // Excel で文字化けしないよう BOM をつける。
  const blob = new Blob(["﻿" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  const period = `${data.date_from ?? data.first_date ?? ""}_${data.date_to ?? data.last_date ?? ""}`;
  a.download = `abc_${data.basis === "lines" ? "回数" : "出荷数"}_${period}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

export default function AbcPage() {
  const { centers, centerId, readiness, seed, seeding } = useOpsCenter();
  const lastDate = readiness?.last_ship_date ?? null;

  const [basis, setBasis] = useState<AbcBasis>("qty");
  const [preset, setPreset] = useState<Preset>("all");
  const [customFrom, setCustomFrom] = useState("");
  const [customTo, setCustomTo] = useState("");
  const [data, setData] = useState<AbcCenter | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [showAll, setShowAll] = useState(false);

  // 早押し（直近13週など）は、出荷データの最終日を起点にする（過去データでも空にならないように）。
  const quick = preset !== "custom" && preset !== "all" && lastDate != null;
  const dateFrom =
    preset === "custom" ? customFrom : quick ? daysBefore(lastDate as string, Number(preset) * 7) : "";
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
      const res = await getCenterAbc(centerId, {
        basis,
        date_from: dateFrom || null,
        date_to: dateTo || null,
      });
      if (my === seq.current) setData(res);
    } catch (e) {
      if (my === seq.current) setError(errText(e));
    } finally {
      if (my === seq.current) setLoading(false);
    }
  }, [centerId, basis, dateFrom, dateTo]);

  useEffect(() => {
    setData(null);
    setShowAll(false);
    load();
  }, [load]);

  const noShipments = readiness != null && readiness.shipment_lines === 0;

  return (
    <div>
      <div className="mb-6">
        <p className="text-sm font-bold uppercase tracking-widest text-opbox-bar">ABC分析</p>
        <h1 className="mt-1 text-3xl font-black text-heading">よく出る商品の順位</h1>
        <p className="mt-1 text-sm text-slate-500">
          センターの出荷をまとめて、多い順に並べます。上位で全体の7割を占める商品を A、9割までを B、残りを C とします。
          A の商品を出口の近くに置くと、歩く距離が減ります。
        </p>
      </div>

      {error && (
        <p className="mb-4 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}

      {centerId && noShipments && (
        <div className="rounded-md border border-slate-200 bg-slate-50 px-4 py-6 text-center text-sm text-slate-500">
          <p>出荷データがまだありません。</p>
          <div className="mt-3 flex flex-wrap justify-center gap-2">
            <Link href="/ops/wms" className="btn-secondary !py-2">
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
        </div>
      )}

      {centerId && !noShipments && (
        <section className="card mb-4 flex flex-col gap-3 p-4">
          <div className="flex flex-wrap items-end gap-3">
            <div className="flex flex-col gap-1 text-sm">
              <span className="font-bold text-heading">何で並べるか</span>
              <div className="flex flex-wrap gap-1">
                {(
                  [
                    ["qty", "出荷数で見る"],
                    ["lines", "出荷回数（行数）で見る"],
                  ] as [AbcBasis, string][]
                ).map(([b, label]) => (
                  <button
                    key={b}
                    type="button"
                    onClick={() => setBasis(b)}
                    className={`rounded-md border px-3 py-1.5 text-xs font-bold ${
                      basis === b
                        ? "border-opbox-bar bg-opbox-bar text-white"
                        : "border-slate-300 bg-white text-slate-600"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
            <div className="flex flex-col gap-1 text-sm">
              <span className="font-bold text-heading">期間</span>
              <div className="flex flex-wrap gap-1">
                {PRESETS.map(([p, label]) => (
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
          </div>
          <p className="text-xs text-slate-400">
            ※ 棚の並べ方は「出荷回数」で見るのがおすすめです（取りに行く回数＝歩く回数のため）。
            {loading && " 読み込み中…"}
          </p>
        </section>
      )}

      {data && data.excluded_duplicate_imports > 0 && (
        <p className="mb-3 text-xs text-slate-500">
          同じファイルの取込 {data.excluded_duplicate_imports} 件は、二重に数えないよう集計から外しています。
        </p>
      )}

      {data && !noShipments && data.item_count === 0 && (
        <p className="rounded-md border border-slate-200 bg-slate-50 px-4 py-6 text-center text-sm text-slate-500">
          この期間の出荷がありません。期間を広げてください。
        </p>
      )}

      {data && (data.warnings ?? []).length > 0 && (
        <ul className="mb-4 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {(data.warnings ?? []).map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}

      {data && data.item_count > 0 && (
        <>
          <section className="card border-l-4 border-l-opbox-bar p-5">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <Stat label="品目数" value={`${num(data.item_count)} 品`} />
              <div>
                <Stat
                  label={data.basis === "lines" ? "出荷回数の合計" : "出荷数の合計"}
                  value={data.basis === "lines" ? `${num(data.total_lines)} 回` : num(data.total_qty)}
                />
                {data.basis !== "lines" && abcNetNote(data) && (
                  <p className="mt-1 text-[11px] text-slate-500">{abcNetNote(data)}</p>
                )}
              </div>
              <Stat label="集計した期間" value={`${data.first_date ?? "—"} 〜 ${data.last_date ?? "—"}`} />
              <Stat label="基準" value={data.basis === "lines" ? "出荷回数" : "出荷数"} />
            </div>
            <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
              {RANKS.map((rk) => {
                const s = data.summary.find((x) => x.rank === rk);
                return (
                  <div key={rk} className="rounded-md border border-slate-200 p-3">
                    <div className="flex items-center gap-2">
                      <span className={`rounded px-2 py-0.5 text-xs font-bold ${RANK_COLOR[rk]}`}>{rk}</span>
                      <span className="text-xs text-slate-500">{RANK_NOTE[rk]}</span>
                    </div>
                    <p className="mt-2 text-xl font-black tabular-nums text-heading">{num(s?.items ?? 0)} 品</p>
                    <p className="text-xs text-slate-500">
                      品目の {pct(s?.item_ratio ?? 0)} で、{data.basis === "lines" ? "回数" : "出荷数"}の{" "}
                      <b className="text-heading">{pct(s?.share ?? 0)}</b>
                    </p>
                  </div>
                );
              })}
            </div>
          </section>

          <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
            <section className="card p-4">
              <h2 className="mb-1 text-sm font-bold text-heading">パレート曲線</h2>
              <p className="mb-2 text-xs text-slate-500">
                横は品目（多い順に並べた割合）、縦は全体に占める割合の積み上げです。左上で急に立ち上がるほど、少ない品目に出荷が集まっています。
              </p>
              <ParetoChart points={data.pareto} aCut={data.a_cut} bCut={data.b_cut} />
            </section>
            <section className="card p-4">
              <h2 className="mb-1 text-sm font-bold text-heading">出荷数 × 出荷回数</h2>
              <p className="mb-2 text-xs text-slate-500">
                2つの見方のランクを組み合わせた品目数です。棚の置き場所を考えるヒントになります。
              </p>
              <CrossTable cross={data.cross} />
            </section>
          </div>

          <section className="card mt-4 p-4">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-bold text-heading">品目の一覧</h2>
              <button type="button" onClick={() => downloadCsv(data)} className="btn-secondary !py-1.5 text-xs">
                CSVで保存
              </button>
            </div>
            <RowsTable rows={showAll ? data.rows : data.rows.slice(0, TABLE_LIMIT)} basis={data.basis} />
            {data.rows.length > TABLE_LIMIT && (
              <button
                type="button"
                onClick={() => setShowAll((v) => !v)}
                className="mt-2 text-xs text-link underline"
              >
                {showAll ? `上位${TABLE_LIMIT}件だけ表示` : `全${num(data.rows.length)}品目を表示`}
              </button>
            )}
          </section>
        </>
      )}
    </div>
  );
}

function ParetoChart({ points, aCut, bCut }: { points: { x: number; y: number }[]; aCut: number; bCut: number }) {
  const W = 480;
  const H = 240;
  const L = 40;
  const R = 10;
  const T = 10;
  const B = 28;
  const px = (x: number) => L + x * (W - L - R);
  const py = (y: number) => T + (1 - y) * (H - T - B);
  const path = points.map((p) => `${px(p.x).toFixed(1)},${py(p.y).toFixed(1)}`).join(" ");
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" role="img" aria-label="パレート曲線">
      {[0, 0.5, 1].map((v) => (
        <g key={`g${v}`}>
          <line x1={L} x2={W - R} y1={py(v)} y2={py(v)} stroke="#e2e8f0" />
          <text x={L - 6} y={py(v) + 4} textAnchor="end" fontSize="10" fill="#64748b">
            {Math.round(v * 100)}%
          </text>
          <text x={px(v)} y={H - 10} textAnchor="middle" fontSize="10" fill="#64748b">
            {Math.round(v * 100)}%
          </text>
        </g>
      ))}
      {[aCut, bCut].map((c) => (
        <g key={`c${c}`}>
          <line x1={L} x2={W - R} y1={py(c)} y2={py(c)} stroke="#94a3b8" strokeDasharray="4 3" />
          <text x={W - R - 2} y={py(c) - 3} textAnchor="end" fontSize="10" fill="#475569">
            {Math.round(c * 100)}%（{c === aCut ? "A" : "B"}まで）
          </text>
        </g>
      ))}
      <line x1={L} x2={L} y1={T} y2={H - B} stroke="#cbd5e1" />
      <line x1={L} x2={W - R} y1={H - B} y2={H - B} stroke="#cbd5e1" />
      {points.length > 1 && <polyline points={path} fill="none" stroke="#1d4ed8" strokeWidth="2" />}
    </svg>
  );
}

function CrossTable({ cross }: { cross: Record<string, Record<string, number>> }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="bg-slate-100 text-heading">
            <th className="px-2 py-1.5 text-left text-xs">出荷数 ＼ 出荷回数</th>
            {RANKS.map((l) => (
              <th key={l} className="px-2 py-1.5 text-center">
                回数 {l}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {RANKS.map((q) => (
            <tr key={q} className="border-b border-slate-100">
              <th className="px-2 py-1.5 text-left">数量 {q}</th>
              {RANKS.map((l) => {
                const n = cross[q]?.[l] ?? 0;
                const note = CROSS_NOTE[`${q}-${l}`];
                return (
                  <td key={l} className="px-2 py-1.5 text-center align-top">
                    <span className={`tabular-nums ${n > 0 ? "font-bold text-heading" : "text-slate-300"}`}>
                      {num(n)} 品
                    </span>
                    {note && <span className="mt-0.5 block text-[11px] leading-tight text-slate-500">{note}</span>}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RowsTable({ rows, basis }: { rows: AbcCenterRow[]; basis: AbcBasis }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="bg-slate-100 text-heading">
            <th className="px-2 py-1.5 text-right">順位</th>
            <th className="px-2 py-1.5 text-center">ランク</th>
            <th className="px-2 py-1.5 text-left">商品コード</th>
            <th className="px-2 py-1.5 text-left">商品名</th>
            <th className={`px-2 py-1.5 text-right ${basis === "qty" ? "underline" : ""}`}>出荷数</th>
            <th className={`px-2 py-1.5 text-right ${basis === "lines" ? "underline" : ""}`}>出荷回数</th>
            <th className="px-2 py-1.5 text-right">構成比</th>
            <th className="px-2 py-1.5 text-right">累積</th>
            <th className="px-2 py-1.5 text-center text-xs">もう一方で見ると</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const other = basis === "qty" ? r.rank_lines : r.rank_qty;
            return (
              <tr key={r.item_code} className="border-b border-slate-100">
                <td className="px-2 py-1.5 text-right tabular-nums text-slate-500">{i + 1}</td>
                <td className="px-2 py-1.5 text-center">
                  <span className={`inline-block rounded px-2 py-0.5 text-xs font-bold ${RANK_COLOR[r.rank] ?? ""}`}>
                    {r.rank}
                  </span>
                </td>
                <td className="px-2 py-1.5 font-mono text-xs">{r.item_code}</td>
                <td className="px-2 py-1.5">{r.item_name ?? "—"}</td>
                <td className="px-2 py-1.5 text-right tabular-nums">{num(r.qty)}</td>
                <td className="px-2 py-1.5 text-right tabular-nums">{num(r.lines)}</td>
                <td className="px-2 py-1.5 text-right tabular-nums">{pct(r.share)}</td>
                <td className="px-2 py-1.5 text-right tabular-nums text-slate-500">{pct(r.cum_share)}</td>
                <td className="px-2 py-1.5 text-center text-xs text-slate-500">
                  {basis === "qty" ? "回数" : "出荷数"} {other}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
