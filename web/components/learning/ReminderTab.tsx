"use client";

// 受講管理 タブ4「催促」: まだ修了していない人の一覧 → 文面の形（LINE／メール）→ 催促文を作る
// → 文面をコピー。送信はしない（API の status は常に「未接続(skip)」）。

import { useCallback, useEffect, useState } from "react";
import { draftReminders, listAssignments, listPendingAssignments } from "@/lib/api";
import { pendingCountText, pendingEmptyMessage } from "@/lib/learning";
import type { LearningAssignment, LearningTeam, ReminderDraftResult, ReminderStyle } from "@/lib/types";
import { CopyButton, ManualPicker, StatusBadge, TeamSelect, errText, md } from "./LearningParts";

export default function ReminderTab({
  manualId,
  setManualId,
  teams,
}: {
  manualId: string;
  setManualId: (id: string) => void;
  teams: LearningTeam[];
}) {
  const [team, setTeam] = useState("");
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [style, setStyle] = useState<ReminderStyle>("line");
  const [pending, setPending] = useState<LearningAssignment[]>([]);
  // 割り当ての件数（全員・在籍中の人）。0人のときに「全員が修了」と言ってよいかを決める（TP-BH4-02）
  const [assigned, setAssigned] = useState({ all: 0, active: 0 });
  const [result, setResult] = useState<ReminderDraftResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [p, all] = await Promise.all([
        listPendingAssignments({
          manual_id: manualId || undefined,
          team: team || undefined,
          overdue_only: overdueOnly,
        }),
        listAssignments({ manual_id: manualId || undefined, team: team || undefined }),
      ]);
      setPending(p);
      setAssigned({ all: all.length, active: all.filter((a) => a.active).length });
    } catch (e) {
      setError(errText(e));
    }
  }, [manualId, team, overdueOnly]);

  useEffect(() => {
    setResult(null);
    load().catch(() => undefined);
  }, [load]);

  async function draft() {
    setBusy(true);
    setError(null);
    try {
      setResult(
        await draftReminders({
          manual_id: manualId || null,
          team: team || null,
          overdue_only: overdueOnly,
          style,
          base_url: typeof window !== "undefined" ? window.location.origin : null,
        }),
      );
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-5">
      <p className="rounded-md border border-blue-200 bg-blue-50 px-4 py-2 text-sm text-opbox-bar">
        送信はしません。文面をコピーして、いつもの方法（LINE・メールなど）で送ってください。
      </p>

      <section className="card space-y-3 p-4">
        <ManualPicker value={manualId} onChange={setManualId} allowAll />
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <TeamSelect value={team} onChange={setTeam} teams={teams} />
          <label className="flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={overdueOnly}
              onChange={(e) => setOverdueOnly(e.target.checked)}
              className="accent-opbox-bar"
            />
            期限切れの人だけ
          </label>
        </div>
      </section>

      {error && (
        <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">{error}</p>
      )}

      <section className="card p-4">
        <h2 className="text-lg font-black text-heading">まだ修了していない人（{pendingCountText(pending)}）</h2>
        {pending.length === 0 ? (
          <p className="mt-2 text-sm text-slate-500">
            {pendingEmptyMessage({ overdueOnly, assigned: assigned.all, activeAssigned: assigned.active })}
          </p>
        ) : (
          <ul className="mt-3 divide-y divide-slate-100 text-sm">
            {pending.map((a) => (
              <li key={a.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                <span className="font-bold text-heading">{a.learner_name}</span>
                <span className="text-xs text-slate-500">{a.team ?? "（班なし）"}</span>
                <span className="min-w-0 flex-1 truncate text-slate-600">{a.manual_title}</span>
                <span className="text-xs tabular-nums text-slate-500">期限 {md(a.due_date)}</span>
                <StatusBadge status={a.status} />
              </li>
            ))}
          </ul>
        )}

        {pending.length > 0 && (
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <span className="text-sm text-slate-500">文面の形</span>
            {(
              [
                ["line", "LINE（短く）"],
                ["mail", "メール（件名つき）"],
              ] as [ReminderStyle, string][]
            ).map(([s, label]) => (
              <label key={s} className="flex items-center gap-1.5 text-sm">
                <input
                  type="radio"
                  name="reminder-style"
                  checked={style === s}
                  onChange={() => setStyle(s)}
                  className="accent-opbox-bar"
                />
                {label}
              </label>
            ))}
            <button
              type="button"
              onClick={() => {
                draft().catch(() => undefined);
              }}
              disabled={busy}
              className="btn-primary !py-2 disabled:opacity-60"
            >
              {busy ? "作っています…" : "催促文を作る"}
            </button>
          </div>
        )}
      </section>

      {result && (
        <section className="card p-4">
          <h2 className="text-lg font-black text-heading">催促文（{result.drafts.length}件）</h2>
          <p className="mt-1 text-xs text-slate-500">
            新しく作った文面 {result.created}件
            {result.skipped_same_day > 0 && `・今日すでに作った文面 ${result.skipped_same_day}件（同じ文面を出しています）`}
            。どれも送信はしていません。
          </p>
          <ul className="mt-3 space-y-3">
            {result.drafts.map((d) => (
              <li key={`${d.assignment_id}-${d.style}`} className="rounded-md border border-slate-200 p-3">
                <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">
                  <span className="font-bold text-heading">{d.learner_name}</span>
                  {d.style === "mail" && d.email && <span className="text-xs text-slate-500">{d.email}</span>}
                  <span className="rounded bg-slate-100 px-1.5 text-[11px] text-slate-500">{d.status}</span>
                  <span className="ml-auto">
                    <CopyButton text={d.message} label="文面をコピー" />
                  </span>
                </div>
                <pre className="whitespace-pre-wrap break-words rounded bg-slate-50 p-2 font-sans text-sm text-slate-700">
                  {d.message}
                </pre>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
