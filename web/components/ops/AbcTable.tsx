// 出荷ABC分析の表（WMS取込・ABC分析の画面で共通）。

import type { AbcRow } from "@/lib/types";
import { num, pct } from "@/lib/format";

const RANK_COLOR: Record<string, string> = {
  A: "bg-opbox-bar text-white",
  B: "bg-blue-200 text-heading",
  C: "bg-slate-200 text-slate-600",
};

export default function AbcTable({ rows, limit = 30 }: { rows: AbcRow[]; limit?: number }) {
  return (
    <>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <thead>
            <tr className="bg-slate-100 text-heading">
              <th className="px-2 py-1.5 text-center">ランク</th>
              <th className="px-2 py-1.5 text-left">商品コード</th>
              <th className="px-2 py-1.5 text-left">商品名</th>
              <th className="px-2 py-1.5 text-right">出荷数</th>
              <th className="px-2 py-1.5 text-right">構成比</th>
              <th className="px-2 py-1.5 text-right">累積</th>
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, limit).map((row) => (
              <tr key={row.item_code} className="border-b border-slate-100">
                <td className="px-2 py-1.5 text-center">
                  <span className={`inline-block rounded px-2 py-0.5 text-xs font-bold ${RANK_COLOR[row.rank] ?? ""}`}>
                    {row.rank}
                  </span>
                </td>
                <td className="px-2 py-1.5 font-mono text-xs">{row.item_code}</td>
                <td className="px-2 py-1.5">{row.item_name ?? "—"}</td>
                <td className="px-2 py-1.5 text-right tabular-nums">{num(row.qty)}</td>
                <td className="px-2 py-1.5 text-right tabular-nums">{pct(row.share)}</td>
                <td className="px-2 py-1.5 text-right tabular-nums text-slate-500">{pct(row.cum_share)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > limit && (
        <p className="mt-2 text-xs text-slate-400">
          上位{limit}件を表示（全{rows.length}品目）
        </p>
      )}
    </>
  );
}
