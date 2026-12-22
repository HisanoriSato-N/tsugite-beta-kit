"use client";

// 物流作業 見積内訳書（W4・印刷用帳票）。A4 縦。
// 数値はすべて API（GET /api/ops/quotes/{id}/document）が計算した値を出すだけ。
// 画面上部の操作とサイトのヘッダー・サブナビは印刷しない（.no-print）。

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { costRatioStyle } from "@/components/ops/CostRatioBadge";
import { getQuoteDocument } from "@/lib/api";
import { costRatioText, num, pctExact, yen, yen2, yenExact } from "@/lib/format";
import type { QuoteDocument } from "@/lib/types";

const INSPECT_LABEL: Record<string, string> = { all: "全数", sample: "抜き取り", none: "なし" };

// このページだけ: サイトのヘッダー・フッターと ops 共通の操作欄を印刷から外し、A4 縦にする。
const PRINT_CSS = `
@page { size: A4; margin: 12mm; }
@media print {
  body > div > header, body > div > footer { display: none !important; }
  .quote-doc { font-size: 10.5pt; }
  .quote-doc table { font-size: 9.5pt; }
}
`;

export default function QuotePrintPage() {
  const params = useParams<{ id: string }>();
  const id = typeof params?.id === "string" ? params.id : "";
  const [doc, setDoc] = useState<QuoteDocument | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!id) return;
    let cancelled = false;
    setDoc(null);
    setError(null);
    getQuoteDocument(id)
      .then((d) => !cancelled && setDoc(d))
      .catch((e) => !cancelled && setError(e instanceof Error ? e.message : String(e)));
    return () => {
      cancelled = true;
    };
  }, [id]);

  return (
    <div>
      {/* 文字列の子にすると SSR で「>」が &gt; になりハイドレーションがずれる */}
      <style dangerouslySetInnerHTML={{ __html: PRINT_CSS }} />
      <div className="no-print mb-4 flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => window.print()}
          disabled={!doc}
          className="btn-primary !py-2 disabled:opacity-60"
        >
          印刷する
        </button>
        <Link href="/ops" className="btn-secondary !py-2 no-underline">
          見積もりに戻る
        </Link>
        <Link href="/ops/quotes" className="text-sm">
          履歴を見る
        </Link>
      </div>

      {error && (
        <p className="no-print rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}
      {!doc && !error && <p className="text-sm text-slate-400">読み込み中…</p>}
      {doc && <QuoteSheet doc={doc} />}
    </div>
  );
}

function QuoteSheet({ doc }: { doc: QuoteDocument }) {
  const c = doc.conditions;
  // 表示する金額は API が端数をそろえた値（行の合計＝小計・合計）。画面では計算しない。
  // 月の総額も「表示の単価 × 月の出荷数」と合う shown.total を出す（TP-BH7-06）。
  const s = doc.shown;
  const shownLine = new Map(s.lines.map((x) => [x.line_no, x]));
  const band = costRatioStyle(doc.cost_ratio_band);
  const options = [
    `ラッピング ${c.wrap ? "あり" : "なし"}`,
    `封入 ${c.insert_count > 0 ? `${c.insert_count}点` : "なし"}`,
    `検品 ${INSPECT_LABEL[c.inspect] ?? c.inspect}`,
    `梱包 ${c.pack ? "あり" : "なし"}`,
    `小分け ${c.split_unit > 0 ? `${c.split_unit}個で1` : "なし"}`,
  ];

  return (
    <article className="quote-doc mx-auto max-w-[190mm] bg-white p-6 text-slate-800 shadow-sm print:p-0 print:shadow-none">
      {/* 1. 表題・宛先・発行元 */}
      <header className="border-b-2 border-heading pb-3">
        <h1 className="text-center text-2xl font-black tracking-widest text-heading">
          物流作業 見積内訳書
        </h1>
        <div className="mt-4 flex flex-wrap items-end justify-between gap-4">
          <p className="text-lg font-bold">
            {doc.customer ? `${doc.customer} 御中` : "＿＿＿＿＿＿＿＿ 御中"}
          </p>
          <dl className="grid grid-cols-[auto_auto] gap-x-3 text-xs">
            <dt className="text-slate-500">見積番号</dt>
            <dd className="tabular-nums">{doc.quote_no}</dd>
            <dt className="text-slate-500">作成日</dt>
            <dd className="tabular-nums">{doc.quote_date}</dd>
            <dt className="text-slate-500">発行元</dt>
            <dd>{doc.center_name}</dd>
          </dl>
        </div>
        <div className="mt-4 flex flex-wrap items-baseline justify-between gap-2 rounded-md bg-slate-50 px-4 py-3 print:border print:border-slate-300">
          <span className="text-sm font-bold">1個あたり見積単価</span>
          <span className="text-2xl font-black tabular-nums text-opbox-bar">
            {yen2(doc.shown.price)}
          </span>
          <span className="text-sm">
            月の総額 <b className="tabular-nums">{yen(s.total)}</b>
          </span>
        </div>
      </header>

      {/* 2. 前提 */}
      <Section title="見積の前提">
        <ul className="grid grid-cols-1 gap-1 text-sm sm:grid-cols-2">
          <li>月の出荷数：<b className="tabular-nums">{num(doc.monthly_qty)} 個</b></li>
          <li>
            荷姿の割合：パレット {pctExact(c.pallet)}・ケース {pctExact(c.case)}・バラ {pctExact(c.piece)}
          </li>
          <li className="sm:col-span-2">作業：{options.join("／")}</li>
          {c.cargo_value_per_unit_jpy != null && (
            <li>貨物の単価：<span className="tabular-nums">{yenExact(c.cargo_value_per_unit_jpy)}</span>／個</li>
          )}
        </ul>
      </Section>

      {/* 3. 作業ごとの内訳 */}
      <Section title="作業ごとの内訳">
        {doc.lines.length === 0 ? (
          <p className="text-sm text-slate-500">計算に入った作業はありません。</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[560px] border-collapse text-sm">
              <thead>
                <tr className="border-y border-slate-300 bg-slate-100 text-heading">
                  <th className="px-2 py-1.5 text-left">作業</th>
                  <th className="px-2 py-1.5 text-right">1個あたり回数</th>
                  <th className="px-2 py-1.5 text-right">1回の標準時間</th>
                  <th className="px-2 py-1.5 text-right">1回の単価</th>
                  <th className="px-2 py-1.5 text-right">1個あたり金額</th>
                  <th className="px-2 py-1.5 text-right">月の回数</th>
                  <th className="px-2 py-1.5 text-right">月の金額</th>
                </tr>
              </thead>
              <tbody>
                {doc.lines.map((l) => (
                  <tr key={l.line_no} className="border-b border-slate-200">
                    <td className="px-2 py-1.5">{l.label}</td>
                    <td className="px-2 py-1.5 text-right tabular-nums">{num(l.occurrences_per_unit)}</td>
                    <td className="px-2 py-1.5 text-right tabular-nums">{num(l.std_sec)} 秒</td>
                    <td className="px-2 py-1.5 text-right tabular-nums">{yen2(l.unit_rate_jpy)}</td>
                    <td className="px-2 py-1.5 text-right font-bold tabular-nums">
                      {yen2(shownLine.get(l.line_no)?.amount_per_unit_jpy ?? l.amount_per_unit_jpy)}
                    </td>
                    <td className="px-2 py-1.5 text-right tabular-nums">{num(Math.round(l.monthly_occurrences))}</td>
                    <td className="px-2 py-1.5 text-right tabular-nums">
                      {yen(shownLine.get(l.line_no)?.monthly_amount_jpy ?? l.monthly_amount_jpy)}
                    </td>
                  </tr>
                ))}
                <tr className="border-b border-slate-300 font-bold">
                  <td className="px-2 py-1.5" colSpan={4}>作業の小計</td>
                  <td className="px-2 py-1.5 text-right tabular-nums">{yen2(s.work)}</td>
                  <td className="px-2 py-1.5" />
                  <td className="px-2 py-1.5 text-right tabular-nums">{yen(doc.monthly_work_jpy)}</td>
                </tr>
              </tbody>
            </table>
          </div>
        )}
      </Section>

      {/* 4. 保管・配送 */}
      <Section title="保管・配送">
        <table className="w-full border-collapse text-sm">
          <thead>
            <tr className="border-y border-slate-300 bg-slate-100 text-heading">
              <th className="px-2 py-1.5 text-left">項目</th>
              <th className="px-2 py-1.5 text-left">計算</th>
              <th className="px-2 py-1.5 text-right">1個あたり</th>
              <th className="px-2 py-1.5 text-right">月額</th>
            </tr>
          </thead>
          <tbody>
            <tr className="border-b border-slate-200">
              <td className="px-2 py-1.5">保管費</td>
              <td className="px-2 py-1.5 text-xs text-slate-600 tabular-nums">
                {num(c.storage_units)} × {yenExact(c.storage_unit_price_jpy)}
              </td>
              <td className="px-2 py-1.5 text-right tabular-nums">{yen2(s.storage)}</td>
              <td className="px-2 py-1.5 text-right tabular-nums">{yen(doc.monthly_storage_jpy)}</td>
            </tr>
            <tr className="border-b border-slate-200">
              <td className="px-2 py-1.5">配送費</td>
              <td className="px-2 py-1.5 text-xs text-slate-600 tabular-nums">
                {yenExact(doc.shipping_per_unit_jpy)} × {num(doc.monthly_qty)} 個
              </td>
              <td className="px-2 py-1.5 text-right tabular-nums">{yen2(s.shipping)}</td>
              <td className="px-2 py-1.5 text-right tabular-nums">{yen(doc.monthly_shipping_jpy)}</td>
            </tr>
          </tbody>
        </table>
      </Section>

      {/* 5. 合計 */}
      <Section title="合計（1個あたり）">
        <table className="ml-auto w-full max-w-md border-collapse text-sm">
          <tbody>
            <SumRow label="作業" value={yen2(s.work)} />
            <SumRow label="保管" value={yen2(s.storage)} />
            <SumRow label="配送" value={yen2(s.shipping)} />
            <SumRow label="1個あたり原価" value={yen2(s.cost)} bold />
            <SumRow label={`販管費（${pctExact(doc.sga_pct)}）`} value={yen2(s.sga)} />
            <SumRow label={`利益（${pctExact(doc.margin_pct)}）`} value={yen2(s.margin)} />
            <SumRow label="1個あたり見積単価" value={yen2(s.price)} strong />
            <SumRow
              label={`月の総額（${num(doc.monthly_qty)} 個）`}
              value={yen(s.total)}
              strong
            />
          </tbody>
        </table>
      </Section>

      {/* 6. 物流費率 */}
      <Section title="物流費率の判定">
        <div className={`rounded-md border px-4 py-3 text-sm ${band.cls}`}>
          <p className="font-bold">
            {doc.cost_ratio != null ? (
              <>
                物流費率 <span className="tabular-nums">{costRatioText(doc.cost_ratio)}</span>（見積単価 ÷ 貨物の単価）・
                {band.text}
              </>
            ) : (
              "物流費率：判定なし"
            )}
          </p>
          <p className="mt-1">{doc.cost_ratio_message}</p>
        </div>
      </Section>

      {/* 7. 注記 */}
      <Section title="注記">
        <ul className="list-disc space-y-1 pl-5 text-xs leading-relaxed text-slate-600">
          {doc.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
          <li>物流費率の目安 3〜8% は JILS（日本ロジスティクスシステム協会）の調査値です。</li>
        </ul>
      </Section>
    </article>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="mt-5 break-inside-avoid">
      <h2 className="mb-2 border-l-4 border-opbox-bar pl-2 text-base font-black text-heading">{title}</h2>
      {children}
    </section>
  );
}

function SumRow({
  label,
  value,
  bold,
  strong,
}: {
  label: string;
  value: string;
  bold?: boolean;
  strong?: boolean;
}) {
  return (
    <tr className={`border-b border-slate-200 ${strong ? "bg-slate-50" : ""}`}>
      <td className={`px-2 py-1.5 ${bold || strong ? "font-bold" : ""}`}>{label}</td>
      <td
        className={`px-2 py-1.5 text-right tabular-nums ${
          strong ? "text-lg font-black text-opbox-bar" : bold ? "font-bold" : ""
        }`}
      >
        {value}
      </td>
    </tr>
  );
}
