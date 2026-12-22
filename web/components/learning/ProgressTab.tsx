"use client";

// 受講管理 タブ3「進み具合」: 班ごとの修了率（横棒）と表、その下に1人ずつの表。

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { getLearningSummary, listAssignments } from "@/lib/api";
import { pct } from "@/lib/format";
import type { LearningAssignment, TeamSummary } from "@/lib/types";
import { progressTotalText } from "@/lib/learning";
import { ManualPicker, StatusBadge, errText, md, mdhm, scoreText } from "./LearningParts";

export default function ProgressTab({
  manualId,
  setManualId,
}: {
  manualId: string;
  setManualId: (id: string) => void;
}) {
  const [summary, setSummary] = useState<TeamSummary[]>([]);
  const [rows, setRows] = useState<LearningAssignment[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const p = manualId ? { manual_id: manualId } : {};
      const [s, r] = await Promise.all([getLearningSummary(p), listAssignments(p)]);
      setSummary(s);
      setRows(r);
    } catch (e) {
      setError(errText(e));
    } finally {
      setLoading(false);
    }
  }, [manualId]);

  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);

  const total = summary.reduce(
    (acc, s) => ({ assigned: acc.assigned + s.assigned, completed: acc.completed + s.completed }),
    { assigned: 0, completed: 0 },
  );

  return (
    <div className="space-y-5">
      <section className="card flex flex-wrap items-end justify-between gap-3 p-4">
        {/* 最小幅を持たせ、狭い幅では［読み直す］を次の行へ送る（TP-BH11-02） */}
        <div className="min-w-[16rem] flex-1">
          <ManualPicker value={manualId} onChange={setManualId} allowAll />
        </div>
        <button type="button" onClick={() => load()} className="btn-secondary !py-2">
          読み直す
        </button>
      </section>

      {error && (
        <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">{error}</p>
      )}
      {loading && <p className="text-sm text-slate-400">読み込み中…</p>}

      {!loading && summary.length === 0 && !error && (
        <div className="card p-5 text-center text-sm text-slate-500">
          まだ割り当てがありません。「割当」タブでマニュアルを人に割り当てると、ここに進み具合が出ます。
        </div>
      )}

      {summary.length > 0 && (
        <section className="card p-4">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-lg font-black text-heading">班ごとの修了率</h2>
            <p className="text-sm text-slate-500">
              {/* マニュアルを絞らないときは割当の件数（同じ人を何回も数える）なので「件」（TP-BH12-02） */}
              全体 {progressTotalText(total.completed, total.assigned, Boolean(manualId))}（
              {pct(total.assigned ? total.completed / total.assigned : 0, 0)}）
            </p>
          </div>
          <ul className="mt-3 space-y-2">
            {summary.map((s) => (
              <li key={s.team} className="grid grid-cols-[6rem_1fr_3.5rem] items-center gap-2 text-sm sm:grid-cols-[8rem_1fr_4rem]">
                <span className="truncate font-bold text-heading">{s.team}</span>
                <span className="h-4 overflow-hidden rounded bg-slate-100" aria-hidden>
                  <span
                    className="block h-full rounded bg-opbox-bar"
                    style={{ width: `${Math.round(s.completion_rate * 100)}%` }}
                  />
                </span>
                <span className="text-right tabular-nums">{pct(s.completion_rate, 0)}</span>
              </li>
            ))}
          </ul>
          <div className="mt-4 overflow-x-auto">
            <table className="w-full min-w-[560px] text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-right text-xs text-slate-500">
                  <th className="py-2 pr-2 text-left">班</th>
                  <th className="py-2 pr-2">割当</th>
                  <th className="py-2 pr-2">修了</th>
                  <th className="py-2 pr-2">受講中</th>
                  <th className="py-2 pr-2">まだ</th>
                  <th className="py-2 pr-2">期限切れ</th>
                  <th className="py-2">平均点</th>
                </tr>
              </thead>
              <tbody>
                {summary.map((s) => (
                  <tr key={s.team} className="border-b border-slate-100 text-right tabular-nums">
                    <td className="py-2 pr-2 text-left font-bold">{s.team}</td>
                    <td className="py-2 pr-2">{s.assigned}</td>
                    <td className="py-2 pr-2">{s.completed}</td>
                    <td className="py-2 pr-2">{s.in_progress}</td>
                    <td className="py-2 pr-2">{s.not_started}</td>
                    <td className={`py-2 pr-2 ${s.overdue ? "font-bold text-red-700" : ""}`}>{s.overdue}</td>
                    <td className="py-2">{s.avg_score == null ? "—" : `${s.avg_score}点`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-2 text-xs text-slate-400">
            平均点は確認テストの最高点を100点満点にそろえた平均です（テストがないマニュアルは「—」）。
          </p>
        </section>
      )}

      {rows.length > 0 && (
        <section className="card p-4">
          <h2 className="text-lg font-black text-heading">1人ずつの進み具合</h2>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[720px] text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-left text-xs text-slate-500">
                  <th className="py-2 pr-2">氏名</th>
                  <th className="py-2 pr-2">班</th>
                  {!manualId && <th className="py-2 pr-2">マニュアル</th>}
                  <th className="py-2 pr-2">状態</th>
                  <th className="py-2 pr-2">期限</th>
                  <th className="py-2 pr-2">読み終えた日時</th>
                  <th className="py-2 pr-2 text-right">点数</th>
                  <th className="py-2">修了証</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((a) => (
                  <tr key={a.id} className="border-b border-slate-100">
                    <td className="py-2 pr-2 font-bold">{a.learner_name}</td>
                    <td className="py-2 pr-2">{a.team ?? "—"}</td>
                    {!manualId && <td className="max-w-[14rem] truncate py-2 pr-2">{a.manual_title}</td>}
                    <td className="py-2 pr-2"><StatusBadge status={a.status} /></td>
                    <td className="py-2 pr-2 tabular-nums">{md(a.due_date)}</td>
                    <td className="py-2 pr-2 tabular-nums">{mdhm(a.viewed_at)}</td>
                    <td className="py-2 pr-2 text-right tabular-nums">
                      {a.has_quiz ? scoreText(a.best_score, a.best_total) : "テストなし"}
                    </td>
                    <td className="py-2">
                      {a.certificate_no ? (
                        <Link href={`/learn/${a.id}/certificate`} className="text-xs font-bold">
                          見る
                        </Link>
                      ) : (
                        <span className="text-xs text-slate-400">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
