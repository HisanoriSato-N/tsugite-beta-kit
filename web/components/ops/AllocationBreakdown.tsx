"use client";

// W5: 費目の振り分け内訳（費目 → 基準 → 月額 → 振り分け方 → 作業ごとの額）と作業ごとの単価表。
// 数値はすべて API（GET /charge-rate）の値。画面では計算しない。

import type { ChargeRate } from "@/lib/types";
import { monthlyVolumeText, splitShown, yen, yen2 } from "@/lib/format";
import { METHOD_LABEL } from "./costLabels";

const METHOD_CLS: Record<string, string> = {
  labor: "bg-slate-100 text-slate-600",
  time: "bg-sky-50 text-sky-700",
  driver: "bg-emerald-50 text-emerald-700",
  fallback_time: "bg-amber-50 text-amber-800",
};

export default function AllocationBreakdown({ rate }: { rate: ChargeRate | null }) {
  if (!rate) return null;
  const pools = rate.allocations.filter((p) => p.method !== "labor");

  return (
    <section className="card mt-6 border-l-4 border-l-opbox-bar p-5">
      <h2 className="text-lg font-bold text-heading">費目の振り分け内訳</h2>
      <p className="mt-1 text-xs text-slate-500">
        人件費以外の費目を、決めた基準で作業ごとに振り分けます。作業時間の費目は時間単価に上乗せします。
      </p>

      <div className="mt-3 overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <thead>
            <tr className="bg-slate-100 text-heading">
              <th className="px-2 py-1.5 text-left">費目</th>
              <th className="px-2 py-1.5 text-left">基準</th>
              <th className="px-2 py-1.5 text-right">月額</th>
              <th className="px-2 py-1.5 text-left">振り分け方</th>
              <th className="px-2 py-1.5 text-left">作業ごと（1回あたり / 月）</th>
            </tr>
          </thead>
          <tbody>
            {pools.length === 0 && (
              <tr>
                <td colSpan={5} className="px-2 py-3 text-slate-400">
                  人件費以外の費目がありません。
                </td>
              </tr>
            )}
            {pools.map((p, i) => (
              <tr key={p.pool_id ?? i} className="border-b border-slate-100 align-top">
                <td className="px-2 py-1.5">{p.pool_name}</td>
                <td className="px-2 py-1.5">{p.basis_label}</td>
                <td className="px-2 py-1.5 text-right tabular-nums">{yen(p.monthly_jpy)}</td>
                <td className="px-2 py-1.5">
                  <span className={`rounded px-1.5 py-0.5 text-xs font-bold ${METHOD_CLS[p.method] ?? ""}`}>
                    {METHOD_LABEL[p.method]}
                  </span>
                </td>
                <td className="px-2 py-1.5">
                  {p.shares.length === 0 ? (
                    <span className="text-xs text-slate-400">—</span>
                  ) : (
                    <ul className="space-y-0.5 text-xs">
                      {p.shares.map((s) => (
                        <li key={s.activity_id ?? s.name} className="flex flex-wrap gap-x-2">
                          <span className="font-mono text-opbox-bar">{s.code ?? s.name}</span>
                          <span className="tabular-nums">{yen2(s.per_occurrence_jpy)}/回</span>
                          {s.monthly_jpy != null && (
                            <span className="tabular-nums text-slate-500">{yen(s.monthly_jpy)}/月</span>
                          )}
                          {s.share != null && (
                            <span className="tabular-nums text-slate-400">
                              （{Math.round(s.share * 1000) / 10}%）
                            </span>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {rate.notes.length > 0 && (
        <ul className="mt-3 space-y-1 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {rate.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}

      <h3 className="mt-5 text-base font-bold text-heading">作業ごとの単価</h3>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <thead>
            <tr className="bg-slate-100 text-heading">
              <th className="px-2 py-1.5 text-left">作業</th>
              <th className="px-2 py-1.5 text-right">月の回数</th>
              <th className="px-2 py-1.5 text-right">時間分</th>
              <th className="px-2 py-1.5 text-right">上乗せ分</th>
              <th className="px-2 py-1.5 text-right">資材費</th>
              <th className="px-2 py-1.5 text-right">合計/回</th>
            </tr>
          </thead>
          <tbody>
            {rate.per_activity.length === 0 && (
              <tr>
                <td colSpan={6} className="px-2 py-3 text-slate-400">
                  作業が未登録です。
                </td>
              </tr>
            )}
            {rate.per_activity.map((a) => {
              // 表に出す3つの欄の和が「合計/回」の表示と合うよう、端数を配る（TP-BH12-05）
              const [timeShown, surShown, matShown] = splitShown(
                [a.time_cost_jpy, a.surcharge_jpy, a.material_jpy],
                a.unit_cost_jpy,
              );
              return (
              <tr key={a.activity_id} className="border-b border-slate-100">
                <td className="px-2 py-1.5">
                  {a.code && (
                    <span className="mr-1.5 rounded bg-opbox-bg px-1.5 py-0.5 font-mono text-xs text-opbox-bar">
                      {a.code}
                    </span>
                  )}
                  {a.name}
                </td>
                <td className="px-2 py-1.5 text-right tabular-nums">
                  {a.monthly_volume == null ? "—" : monthlyVolumeText(a.monthly_volume)}
                  {a.low_volume && (
                    <span className="ml-1 rounded bg-amber-50 px-1 text-xs font-bold text-amber-800">
                      回数が少ない
                    </span>
                  )}
                </td>
                <td className="px-2 py-1.5 text-right tabular-nums">{yen2(timeShown)}</td>
                <td className="px-2 py-1.5 text-right tabular-nums">{yen2(surShown)}</td>
                <td className="px-2 py-1.5 text-right tabular-nums">{yen2(matShown)}</td>
                <td className="px-2 py-1.5 text-right font-bold tabular-nums">{yen2(a.unit_cost_jpy)}</td>
              </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-xs text-slate-500">
        時間分・上乗せ分・資材費は、足すと合計/回になるよう1銭の端数をそろえています。月の回数は、作業に入れた数か、最新の出荷データの実績です。見積と出荷データの原価はこの単価を使います（保存済みの見積は変わりません）。
      </p>
    </section>
  );
}
