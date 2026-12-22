"use client";

// 荷主向け 需要予測の提案レポート（W2・印刷用）。A4 縦。
// 表紙 → 要点3つ → 欠品リスク → 発注提案 → 在庫過多 → 13週の人員計画 → 予測の確かさ → 注意書き。
// 数値・文面はすべて API（GET /api/forecast/centers/{id}/report）が作ったもの。荷主名だけ画面で入れる。

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { md, qty, toServiceLevel } from "@/components/ops/ForecastParts";
import { useOpsCenter } from "@/components/ops/OpsCenterContext";
import { getForecastReport } from "@/lib/api";
import { coverWeeksText, pct, sumShown, sumShownLocale } from "@/lib/format";
import { fvaBaseText } from "@/lib/fva";
import type { ForecastItemSummary, ForecastReport } from "@/lib/types";

const PRINT_CSS = `
@page { size: A4; margin: 12mm; }
@media print {
  body > div > header, body > div > footer { display: none !important; }
  .fc-report { font-size: 10.5pt; }
  .fc-report table { font-size: 9pt; }
  .fc-report section { break-inside: avoid; }
}
`;

export default function ForecastReportPage() {
  return (
    <Suspense fallback={<p className="text-sm text-slate-400">読み込み中…</p>}>
      <ReportView />
    </Suspense>
  );
}

function ReportView() {
  const search = useSearchParams();
  const sl = toServiceLevel(search?.get("service_level"));
  const { centerId } = useOpsCenter();
  const [clientName, setClientName] = useState(search?.get("client_name") ?? "");
  const [applied, setApplied] = useState(search?.get("client_name") ?? "");
  const [rep, setRep] = useState<ForecastReport | null>(null);
  // 表示中のレポートを作った条件（センター|欠品を許す割合|荷主名）。印刷してよいかの判定に使う
  const [repKey, setRepKey] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 「印刷する」を押したが、荷主名の反映（読み直し）が終わっていない（TP-BH7-01）
  const [printWanted, setPrintWanted] = useState(false);
  const reqId = useRef(0);
  const repBaseRef = useRef<string | null>(null); // 表示中のレポートのセンター|割合
  const curKey = reportKey(centerId, sl, applied);

  const load = useCallback(async () => {
    if (!centerId) return;
    const id = ++reqId.current;
    const base = reportKey(centerId, sl, null);
    setError(null);
    setLoading(true);
    // センター・欠品を許す割合が変わったら、前のレポートは消す（TP-BH7-02）。
    // 荷主名だけ変えたときは残す（荷主名だけ直せばよいことが多い。TP-BH5-02）
    setRep((cur) => (cur && repBaseRef.current === base ? cur : null));
    try {
      const r = await getForecastReport(centerId, sl, applied || undefined);
      if (id !== reqId.current) return; // 後から始めた読み込みを優先する
      repBaseRef.current = base;
      setRep(r);
      setRepKey(reportKey(centerId, sl, applied));
    } catch (e) {
      if (id !== reqId.current) return;
      if (repBaseRef.current !== base) {
        setRep(null);
        setRepKey(null);
      }
      setPrintWanted(false);
      setError(e instanceof Error ? e.message.replace(/^API \d+: /, "") : String(e));
    } finally {
      if (id === reqId.current) setLoading(false);
    }
  }, [centerId, sl, applied]);

  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);

  // 入れた荷主名でレポートを作り直し終えてから印刷する（TP-BH7-01）
  useEffect(() => {
    if (printWanted && !loading && rep && repKey === curKey) {
      setPrintWanted(false);
      window.print();
    }
  }, [printWanted, loading, rep, repKey, curKey]);

  const onPrint = () => {
    const name = clientName.trim();
    if (name !== applied) setApplied(name);
    setPrintWanted(true);
  };
  const canPrint = canPrintReport({ hasReport: rep != null, repKey, curKey, error: error != null });

  return (
    <div>
      {/* 文字列の子にすると「>」の扱いで hydration がずれるため innerHTML で入れる */}
      <style dangerouslySetInnerHTML={{ __html: PRINT_CSS }} />
      <div className="no-print mb-4 flex flex-wrap items-end gap-2">
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          荷主名（表紙に出ます）
          <input
            value={clientName}
            onChange={(e) => setClientName(e.target.value)}
            onBlur={() => setApplied(clientName.trim())}
            onKeyDown={(e) => e.key === "Enter" && setApplied(clientName.trim())}
            maxLength={100}
            placeholder="例：サンプル食品株式会社"
            className="w-64 rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-800"
          />
        </label>
        <button
          type="button"
          onClick={onPrint}
          disabled={!canPrint}
          className="btn-primary !py-2 disabled:opacity-60"
        >
          {printWanted ? "反映してから印刷します…" : "印刷する"}
        </button>
        <Link href={`/ops/forecast?sl=${sl}`} className="btn-secondary !py-2 no-underline">
          需要予測に戻る
        </Link>
      </div>
      {error && (
        <p className="no-print rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}
      {!rep && !error && <p className="text-sm text-slate-400">作成中…</p>}
      {rep && <ReportSheet rep={rep} />}
    </div>
  );
}

/** レポートを作った条件の鍵。clientName を null にするとセンターと欠品を許す割合だけ。 */
function reportKey(centerId: string | null | undefined, sl: unknown, clientName: string | null): string {
  return clientName == null ? `${centerId ?? ""}|${String(sl)}` : `${centerId ?? ""}|${String(sl)}|${clientName}`;
}

/**
 * 印刷ボタンを押せるか。レポートがないときは押せない。
 * 読み込みに失敗していて、表示中のレポートが今の条件（センター・割合・荷主名）で作ったものでないときも押せない
 * （前のセンターや前の荷主名のレポートを印刷しない。TP-BH7-01・02）。
 */
function canPrintReport(s: { hasReport: boolean; repKey: string | null; curKey: string; error: boolean }): boolean {
  if (!s.hasReport) return false;
  if (s.error && s.repKey !== s.curKey) return false;
  return true;
}

function ReportSheet({ rep }: { rep: ForecastReport }) {
  // 合計は表示した各週の値（小数1桁）の和にする（行を足した値と合計行をそろえる。TP-BH9-03）
  const totalDays = sumShown(rep.labor_plan.map((r) => r.person_days));
  const totalHours = sumShown(rep.labor_plan.map((r) => r.hours));
  const maxHours = Math.max(1, ...rep.labor_plan.map((r) => r.hours));
  return (
    <article className="fc-report mx-auto max-w-[190mm] bg-white p-6 text-slate-800 shadow-sm print:p-0 print:shadow-none">
      {/* 表紙 */}
      <header className="border-b-2 border-heading pb-4">
        {rep.is_demo && (
          <p className="mb-2 inline-block rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-xs font-bold text-amber-800">
            架空のサンプル
          </p>
        )}
        <h1 className="text-center text-2xl font-black tracking-widest text-heading">
          需要予測と在庫・人員のご提案
        </h1>
        <div className="mt-4 flex flex-wrap items-end justify-between gap-4">
          <p className="text-lg font-bold">
            {rep.client_name ? `${rep.client_name} 御中` : "＿＿＿＿＿＿＿＿ 御中"}
          </p>
          <dl className="grid grid-cols-[auto_auto] gap-x-3 text-xs">
            <dt className="text-slate-500">基準週</dt>
            <dd className="tabular-nums">{rep.as_of_week} の週から13週</dd>
            <dt className="text-slate-500">対象</dt>
            <dd className="tabular-nums">{rep.item_count} 品目</dd>
            <dt className="text-slate-500">欠品を許す割合</dt>
            <dd className="tabular-nums">{100 - rep.service_level}%</dd>
            <dt className="text-slate-500">作成</dt>
            <dd>{rep.center_name}</dd>
          </dl>
        </div>
      </header>

      <Section title="要点">
        <ol className="list-decimal space-y-1 pl-5 text-sm">
          {rep.headline.map((h) => (
            <li key={h}>{h}</li>
          ))}
        </ol>
      </Section>

      <Section title="欠品のおそれがある商品">
        <ItemTable
          rows={rep.risks}
          empty="欠品のおそれがある商品はありません。"
          cols={["stockout", "onhand", "next4", "order"]}
        />
      </Section>

      <Section title="発注のご提案">
        <ItemTable
          rows={rep.orders}
          empty="いま発注を急ぐ商品はありません。"
          cols={["order", "rop", "onhand", "stockout"]}
        />
      </Section>

      <Section title="在庫が多すぎる商品">
        <ItemTable
          rows={rep.excess}
          empty="在庫が多すぎる商品はありません。"
          cols={["cover", "onhand", "next4"]}
        />
      </Section>

      <Section title="13週の人員計画">
        <table className="w-full border-collapse text-sm">
          <thead>
            <tr className="border-y border-slate-300 bg-slate-100 text-heading">
              <th className="px-2 py-1 text-left">週</th>
              <th className="px-2 py-1 text-right">出荷予測</th>
              <th className="px-2 py-1 text-right">作業時間</th>
              <th className="px-2 py-1 text-right">人日</th>
              <th className="px-2 py-1 text-left" />
            </tr>
          </thead>
          <tbody>
            {rep.labor_plan.map((r) => (
              <tr key={r.week} className="border-b border-slate-100">
                <td className="px-2 py-1 tabular-nums">{md(r.week)} の週</td>
                <td className="px-2 py-1 text-right tabular-nums">{qty(r.qty)}</td>
                <td className="px-2 py-1 text-right tabular-nums">{r.hours.toFixed(1)} 時間</td>
                <td className="px-2 py-1 text-right tabular-nums">{r.person_days.toFixed(1)}</td>
                <td className="w-1/3 px-2 py-1">
                  <div className="h-2.5 rounded bg-slate-100">
                    <div
                      className="h-full rounded bg-opbox-bar print:bg-slate-600"
                      style={{ width: `${(r.hours / maxHours) * 100}%` }}
                    />
                  </div>
                </td>
              </tr>
            ))}
            <tr className="border-t-2 border-slate-300 font-bold">
              <td className="px-2 py-1">合計</td>
              <td className="px-2 py-1 text-right tabular-nums">
                {qty(sumShownLocale(rep.labor_plan.map((r) => r.qty)))}
              </td>
              <td className="px-2 py-1 text-right tabular-nums">
                {totalHours.toFixed(1)} 時間
              </td>
              <td className="px-2 py-1 text-right tabular-nums">{totalDays.toFixed(1)}</td>
              <td />
            </tr>
          </tbody>
        </table>
      </Section>

      <Section title="予測の確かさ">
        <ul className="space-y-1 text-sm">
          <li>
            予測のずれ（過去13週で検証）：<b className="tabular-nums">{pct(rep.accuracy.weighted_wape)}</b>
          </li>
          <li>
            {fvaBaseText(rep.accuracy.fva_baseline)}方法と比べて：
            <b className="tabular-nums">
              {rep.accuracy.avg_fva == null
                ? "—"
                : rep.accuracy.avg_fva >= 0
                  ? `${pct(rep.accuracy.avg_fva, 0)} 改善`
                  : `${pct(-rep.accuracy.avg_fva, 0)} 悪化`}
            </b>
          </li>
          <li>
            使った予測のしかた：
            {Object.entries(rep.accuracy.method_counts)
              .map(([k, v]) => `${k} ${v}品目`)
              .join("／")}
          </li>
        </ul>
      </Section>

      <Section title="ご注意">
        <ul className="list-disc space-y-0.5 pl-5 text-xs text-slate-600">
          {rep.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      </Section>
    </article>
  );
}

type Col = "stockout" | "onhand" | "next4" | "order" | "rop" | "cover";
const COL_LABEL: Record<Col, string> = {
  stockout: "欠品しそうな週",
  onhand: "手持ち在庫",
  next4: "4週の予測",
  order: "おすすめ発注量",
  rop: "発注点",
  cover: "在庫週数",
};

function cell(i: ForecastItemSummary, c: Col): string {
  switch (c) {
    case "stockout":
      return i.stockout_week ? `${md(i.stockout_week)} の週` : "—";
    case "onhand":
      return qty(i.on_hand);
    case "next4":
      return qty(i.next4_qty);
    case "order":
      return i.order_qty > 0 ? qty(i.order_qty) : i.stockout_week ? "今週は不要" : "—";
    case "rop":
      return qty(i.reorder_point);
    case "cover":
      return coverWeeksText(i.weeks_of_cover);
  }
}

function ItemTable({ rows, empty, cols }: { rows: ForecastItemSummary[]; empty: string; cols: Col[] }) {
  if (rows.length === 0) return <p className="text-sm text-slate-500">{empty}</p>;
  return (
    <table className="w-full border-collapse text-sm">
      <thead>
        <tr className="border-y border-slate-300 bg-slate-100 text-heading">
          <th className="px-2 py-1 text-left">商品</th>
          {cols.map((c) => (
            <th key={c} className="px-2 py-1 text-right">
              {COL_LABEL[c]}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((i) => (
          <tr key={i.item_code} className="border-b border-slate-100">
            <td className="px-2 py-1">
              {i.item_name ?? i.item_code}
              <span className="ml-1 text-xs text-slate-400">{i.item_code}</span>
            </td>
            {cols.map((c) => (
              <td key={c} className="px-2 py-1 text-right tabular-nums">
                {cell(i, c)}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mt-5">
      <h2 className="mb-2 border-l-4 border-opbox-bar pl-2 text-base font-bold text-heading">{title}</h2>
      {children}
    </section>
  );
}
