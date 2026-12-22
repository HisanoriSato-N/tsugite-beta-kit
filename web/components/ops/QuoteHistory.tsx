"use client";

// 見積もり履歴の表（W4）。/ops の見積もりカードと /ops/quotes の一覧ページで共通。
// 日付・お客様名・1個あたり見積単価・総額・判定と、[開く][印刷][削除]。

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import CostRatioBadge from "@/components/ops/CostRatioBadge";
import { ApiError, deleteQuote, listQuotes } from "@/lib/api";
import { jstDate } from "@/lib/datetime";
import { yen, yen2 } from "@/lib/format";
import type { Quote } from "@/lib/types";
import { nonFiniteWarning } from "@/lib/nonFinite";

/** 見積の日付（日本時間。内訳書の作成日と同じ '2026/10/26'）。M2 */
export function quoteDate(iso: string | null): string {
  return jstDate(iso);
}

export default function QuoteHistory({
  centerId,
  refreshKey = 0,
  onOpen,
  onDeleted,
  onError,
}: {
  centerId: string;
  /** 値が変わると読み直す（新しい見積もりを作ったあと）。 */
  refreshKey?: number;
  /** 指定すると [開く] ボタンを出す（同じ画面の結果欄に表示する）。 */
  onOpen?: (q: Quote) => void;
  /** 削除したあとに呼ぶ（同じ画面の結果欄に出している見積もりを消す。TP-BH2-03）。 */
  onDeleted?: (id: string) => void;
  onError: (msg: string) => void;
}) {
  const [rows, setRows] = useState<Quote[] | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!centerId) return;
    setRows(await listQuotes(centerId));
  }, [centerId]);

  useEffect(() => {
    setRows(null);
    load().catch((e) => onError(e instanceof Error ? e.message : String(e)));
  }, [load, refreshKey, onError]);

  async function remove(q: Quote) {
    if (!q.id) return;
    const who = q.customer ? `「${q.customer}」の` : "";
    if (!window.confirm(`${who}見積もり（${quoteDate(q.created_at)}）を削除します。よろしいですか？`)) return;
    setBusyId(q.id);
    try {
      await deleteQuote(q.id);
      onDeleted?.(q.id);
      await load();
    } catch (e) {
      onError(e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  }

  if (rows === null) {
    return <p className="text-sm text-slate-400">読み込み中…</p>;
  }
  if (rows.length === 0) {
    return <p className="text-sm text-slate-500">まだ見積もりはありません</p>;
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[560px] border-collapse text-sm">
        <thead>
          <tr className="bg-slate-100 text-heading">
            <th className="px-2 py-1.5 text-left">日付</th>
            <th className="px-2 py-1.5 text-left">お客様名</th>
            <th className="px-2 py-1.5 text-right">1個あたり見積単価</th>
            <th className="px-2 py-1.5 text-right">月の総額</th>
            <th className="px-2 py-1.5 text-center">物流費率</th>
            <th className="px-2 py-1.5 text-right">操作</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((q) => (
            <tr key={q.id ?? ""} className="border-b border-slate-100">
              <td className="whitespace-nowrap px-2 py-1.5 tabular-nums">{quoteDate(q.created_at)}</td>
              <td className="px-2 py-1.5">
                {q.customer || <span className="text-slate-400">（未入力）</span>}
                {nonFiniteWarning(q) && (
                  <span className="mt-0.5 block rounded bg-red-50 px-1.5 py-0.5 text-xs text-red-800">
                    {nonFiniteWarning(q)}
                  </span>
                )}
              </td>
              <td className="px-2 py-1.5 text-right font-bold tabular-nums">{yen2(q.per_unit_price_jpy)}</td>
              <td className="px-2 py-1.5 text-right tabular-nums">{yen(q.total_jpy)}</td>
              <td className="px-2 py-1.5 text-center">
                <CostRatioBadge band={q.cost_ratio_band} />
              </td>
              <td className="whitespace-nowrap px-2 py-1.5 text-right text-xs">
                {onOpen && (
                  <button type="button" onClick={() => onOpen(q)} className="mr-2 text-link underline">
                    開く
                  </button>
                )}
                {q.id && (
                  <Link href={`/ops/quotes/${q.id}/print`} className="mr-2">
                    印刷
                  </Link>
                )}
                <button
                  type="button"
                  onClick={() => remove(q)}
                  disabled={busyId === q.id}
                  className="text-slate-500 underline disabled:opacity-60"
                >
                  削除
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
