"use client";

// 受講管理 タブ2「割当」: マニュアル → 人（個人／班ごと／全員）→ 期限 → 割り当てる。
// 下に、そのマニュアルの割当一覧（受講リンクのコピー・取り消し）。

import { useCallback, useEffect, useMemo, useState } from "react";
import { assignManual, deleteAssignment, learnerLinkUrl, listAssignments } from "@/lib/api";
import type { AssignResult, Learner, LearningAssignment, LearningTeam } from "@/lib/types";
import { CopyButton, ManualPicker, StatusBadge, TeamSelect, errText, md } from "./LearningParts";
import { assignEmptyText, assignableLearners } from "@/lib/learning";

type Mode = "person" | "team" | "all";

export default function AssignTab({
  manualId,
  setManualId,
  learners,
  teams,
  onAssigned,
}: {
  manualId: string;
  setManualId: (id: string) => void;
  learners: Learner[];
  teams: LearningTeam[];
  onAssigned: () => Promise<void>;
}) {
  const [mode, setMode] = useState<Mode>("team");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [team, setTeam] = useState("");
  const [due, setDue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<AssignResult | null>(null);
  const [rows, setRows] = useState<LearningAssignment[]>([]);

  const active = useMemo(() => learners.filter((l) => l.active), [learners]);
  // 「1人ずつ選ぶ」には休止中の人も出す（印つき。TP-BH17-02）
  const people = useMemo(() => assignableLearners(learners), [learners]);
  const emptyText = assignEmptyText(learners);
  // 在籍中の人がいないと班ごと・全員は使えないので、1人ずつ選ぶだけにする
  const shownMode: Mode = active.length === 0 ? "person" : mode;

  const loadRows = useCallback(async () => {
    if (!manualId) {
      setRows([]);
      return;
    }
    try {
      setRows(await listAssignments({ manual_id: manualId }));
    } catch (e) {
      setError(errText(e));
    }
  }, [manualId]);

  useEffect(() => {
    setResult(null);
    loadRows().catch(() => undefined);
  }, [loadRows]);

  const canAssign =
    !!manualId &&
    ((shownMode === "person" && picked.size > 0) || (shownMode === "team" && !!team) || shownMode === "all");

  async function assign() {
    if (!canAssign) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const r = await assignManual({
        manual_id: manualId,
        learner_ids: shownMode === "person" ? Array.from(picked) : [],
        team: shownMode === "team" ? team : null,
        all_active: shownMode === "all",
        due_date: due || null,
      });
      setResult(r);
      setPicked(new Set());
      await Promise.all([loadRows(), onAssigned()]);
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  async function remove(a: LearningAssignment) {
    if (!window.confirm(`${a.learner_name}さんへの割り当てを取り消します。受講の記録も消えます。よろしいですか？`)) return;
    try {
      await deleteAssignment(a.id);
      await Promise.all([loadRows(), onAssigned()]);
    } catch (e) {
      setError(errText(e));
    }
  }

  return (
    <div className="space-y-5">
      <section className="card space-y-4 p-4">
        <div>
          <p className="mb-2 text-sm font-bold text-heading">1. マニュアルを選ぶ</p>
          <ManualPicker value={manualId} onChange={setManualId} />
        </div>

        <div>
          <p className="mb-2 text-sm font-bold text-heading">2. 受講する人を選ぶ</p>
          {emptyText && <p className="mb-2 text-sm text-slate-500">{emptyText}</p>}
          {learners.length > 0 && (
            <>
              <div className="flex flex-wrap gap-2 text-sm">
                {(
                  (active.length > 0
                    ? [
                        ["team", "班ごと"],
                        ["person", "1人ずつ選ぶ"],
                        ["all", `全員（${active.length}人）`],
                      ]
                    : [["person", "1人ずつ選ぶ"]]) as [Mode, string][]
                ).map(([m, label]) => (
                  <label
                    key={m}
                    className={`flex cursor-pointer items-center gap-1.5 rounded-full border px-3 py-1.5 ${
                      shownMode === m ? "border-opbox-bar bg-opbox-bg font-bold text-opbox-bar" : "border-slate-200"
                    }`}
                  >
                    <input
                      type="radio"
                      name="assign-mode"
                      checked={shownMode === m}
                      onChange={() => setMode(m)}
                      className="accent-opbox-bar"
                    />
                    {label}
                  </label>
                ))}
              </div>
              {shownMode === "team" && (
                <div className="mt-3">
                  <TeamSelect value={team} onChange={setTeam} teams={teams} allLabel="班を選んでください" />
                </div>
              )}
              {shownMode === "person" && (
                <div className="mt-3 flex max-h-56 flex-wrap gap-2 overflow-y-auto rounded-md border border-slate-200 p-2">
                  {people.map((l) => (
                    <label key={l.id} className="flex items-center gap-1.5 rounded border border-slate-200 px-2 py-1 text-sm">
                      <input
                        type="checkbox"
                        checked={picked.has(l.id)}
                        onChange={(e) => {
                          const next = new Set(picked);
                          if (e.target.checked) next.add(l.id);
                          else next.delete(l.id);
                          setPicked(next);
                        }}
                        className="accent-opbox-bar"
                      />
                      {l.name}
                      {l.team && <span className="text-xs text-slate-400">{l.team}</span>}
                      {l.paused && <span className="text-xs text-amber-700">（休止）</span>}
                    </label>
                  ))}
                </div>
              )}
            </>
          )}
        </div>

        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-bold text-heading">3. 期限（なくても可）</span>
            <input
              type="date"
              value={due}
              onChange={(e) => setDue(e.target.value)}
              className="rounded-md border border-slate-300 px-3 py-2 text-sm"
            />
          </label>
          <button
            type="button"
            onClick={() => {
              assign().catch(() => undefined);
            }}
            disabled={!canAssign || busy}
            className="btn-primary !py-2 disabled:opacity-60"
          >
            {busy ? "割り当てています…" : "割り当てる"}
          </button>
        </div>
        {result && (
          <p className="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
            {result.created}人に割り当てました。
            {result.already > 0 && ` ${result.already}人はすでに割り当て済みです（期限は変えていません）。`}
            下の一覧から受講リンクをコピーして、本人に渡してください。
          </p>
        )}
        {error && (
          <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">{error}</p>
        )}
      </section>

      {manualId && (
        <section className="card p-4">
          <h2 className="text-lg font-black text-heading">このマニュアルの割り当て（{rows.length}人）</h2>
          <p className="mt-1 text-xs text-slate-500">
            受講リンクは本人だけに渡してください。リンクを知っている人は誰でも開けます。
          </p>
          {rows.length === 0 ? (
            <p className="mt-3 text-sm text-slate-500">まだ誰にも割り当てていません。</p>
          ) : (
            <div className="mt-3 overflow-x-auto">
              <table className="w-full min-w-[640px] text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-left text-xs text-slate-500">
                    <th className="py-2 pr-2">氏名</th>
                    <th className="py-2 pr-2">班</th>
                    <th className="py-2 pr-2">期限</th>
                    <th className="py-2 pr-2">状態</th>
                    <th className="py-2 pr-2">受講リンク</th>
                    <th className="py-2" />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((a) => {
                    const url = learnerLinkUrl(a.link);
                    return (
                      <tr key={a.id} className="border-b border-slate-100">
                        <td className="py-2 pr-2 font-bold">{a.learner_name}</td>
                        <td className="py-2 pr-2">{a.team ?? "—"}</td>
                        <td className="py-2 pr-2 tabular-nums">{md(a.due_date)}</td>
                        <td className="py-2 pr-2"><StatusBadge status={a.status} /></td>
                        <td className="py-2 pr-2">
                          <div className="flex items-center gap-2">
                            <a href={a.link} target="_blank" rel="noreferrer" className="max-w-[16rem] truncate text-xs">
                              {url}
                            </a>
                            <CopyButton text={url} />
                          </div>
                        </td>
                        <td className="py-2 text-right">
                          <button
                            type="button"
                            onClick={() => {
                              remove(a).catch(() => undefined);
                            }}
                            className="text-xs text-red-700"
                          >
                            取り消す
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
