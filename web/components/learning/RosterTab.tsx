"use client";

// 受講管理 タブ1「名簿」: 受講する人の追加・CSV取込・一覧（班で絞り込み・編集・休止・削除）。

import { useEffect, useMemo, useState } from "react";
import { createLearner, deleteLearner, importLearners, updateLearner } from "@/lib/api";
import type { Learner, LearnerImport } from "@/lib/types";
import { activeTeamFilter, learnerEditValues, matchesTeam, rosterTeams } from "@/lib/learning";
import { TeamSelect, errText } from "./LearningParts";

export default function RosterTab({
  learners,
  onChanged,
}: {
  learners: Learner[];
  onChanged: () => Promise<void>;
}) {
  const [teamFilter, setTeamFilter] = useState("");
  const [error, setError] = useState<string | null>(null);

  // 絞り込みの班は名簿から作る（休止中の人だけの班も出す。TP-BH4-03）
  const filterTeams = useMemo(() => rosterTeams(learners), [learners]);
  // 選んでいた班が名簿から消えたら「すべての班」に戻す（表示と一覧をそろえる。TP-BH15-01）
  const activeFilter = activeTeamFilter(teamFilter, filterTeams);
  useEffect(() => {
    if (activeFilter !== teamFilter) setTeamFilter(activeFilter);
  }, [activeFilter, teamFilter]);
  const rows = useMemo(
    () => learners.filter((l) => matchesTeam(l.team, activeFilter)),
    [learners, activeFilter],
  );

  return (
    <div className="space-y-5">
      {learners.length === 0 && (
        <div className="card p-5 text-center">
          <h2 className="text-lg font-black text-heading">まず受講する人を登録します</h2>
          <p className="mt-1 text-sm text-slate-500">
            1人ずつ入れるか、名簿の CSV をまとめて取り込めます。
          </p>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <AddForm onAdded={onChanged} onError={setError} />
        <CsvImport onImported={onChanged} />
      </div>

      {error && (
        <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}

      {learners.length > 0 && (
        <section className="card p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-lg font-black text-heading">名簿（{learners.length}人）</h2>
            <TeamSelect value={activeFilter} onChange={setTeamFilter} teams={filterTeams} />
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-left text-xs text-slate-500">
                  <th className="py-2 pr-2">氏名</th>
                  <th className="py-2 pr-2">班</th>
                  <th className="py-2 pr-2">社員番号</th>
                  <th className="py-2 pr-2">メール</th>
                  <th className="py-2 pr-2 text-right">修了 / 割当</th>
                  <th className="py-2" />
                </tr>
              </thead>
              <tbody>
                {rows.map((l) => (
                  <LearnerRow key={l.id} learner={l} onChanged={onChanged} onError={setError} />
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}

function AddForm({
  onAdded,
  onError,
}: {
  onAdded: () => Promise<void>;
  onError: (m: string | null) => void;
}) {
  const [name, setName] = useState("");
  const [team, setTeam] = useState("");
  const [code, setCode] = useState("");
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);

  async function add() {
    if (!name.trim()) return;
    setBusy(true);
    onError(null);
    try {
      await createLearner({ name: name.trim(), team, code, email });
      setName("");
      setCode("");
      setEmail("");
      await onAdded();
    } catch (e) {
      onError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  const input = "w-full rounded-md border border-slate-300 px-3 py-2 text-sm";
  return (
    <section className="card p-4">
      <h2 className="text-base font-black text-heading">1人ずつ追加</h2>
      <div className="mt-3 grid grid-cols-2 gap-2">
        <label className="col-span-2 flex flex-col gap-1 text-sm sm:col-span-1">
          <span className="text-slate-500">氏名（必須）</span>
          <input value={name} onChange={(e) => setName(e.target.value)} className={input} placeholder="山田 太郎" />
        </label>
        <label className="col-span-2 flex flex-col gap-1 text-sm sm:col-span-1">
          <span className="text-slate-500">班</span>
          <input value={team} onChange={(e) => setTeam(e.target.value)} className={input} placeholder="A班" />
        </label>
        <label className="col-span-2 flex flex-col gap-1 text-sm sm:col-span-1">
          <span className="text-slate-500">社員番号（重ならないもの）</span>
          <input value={code} onChange={(e) => setCode(e.target.value)} className={input} placeholder="E001" />
        </label>
        <label className="col-span-2 flex flex-col gap-1 text-sm sm:col-span-1">
          <span className="text-slate-500">メール</span>
          <input
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className={input}
            placeholder="任意"
          />
        </label>
      </div>
      <button
        type="button"
        onClick={() => {
          add().catch(() => undefined);
        }}
        disabled={busy || !name.trim()}
        className="btn-primary mt-3 !py-2 disabled:opacity-60"
      >
        {busy ? "追加しています…" : "追加する"}
      </button>
    </section>
  );
}

function CsvImport({ onImported }: { onImported: () => Promise<void> }) {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<LearnerImport | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    if (!file) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      setResult(await importLearners(file));
      await onImported();
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card p-4">
      <h2 className="text-base font-black text-heading">名簿の CSV を取り込む</h2>
      <p className="mt-1 text-xs text-slate-500">
        1行目は見出しにします。例：<code className="rounded bg-slate-100 px-1">氏名,班,社員番号,メール</code>
        （Excel の CSV でも読めます）。社員番号が同じ人は上書きします。
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <input
          type="file"
          accept=".csv,.tsv,.txt,text/csv"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          className="max-w-full text-sm"
        />
        <button
          type="button"
          onClick={() => {
            run().catch(() => undefined);
          }}
          disabled={!file || busy}
          className="btn-secondary !py-2 disabled:opacity-60"
        >
          {busy ? "取り込んでいます…" : "取り込む"}
        </button>
      </div>
      {error && <p className="mt-2 text-sm text-red-700">{error}</p>}
      {result && (
        <div className="mt-3 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
          追加 {result.created}人・上書き {result.updated}人
          {result.skipped.length > 0 && <>・飛ばした行 {result.skipped.length}</>}
          {(result.notes ?? []).map((n) => (
            <p key={n} className="mt-1 text-xs text-amber-800">
              {n}
            </p>
          ))}
          {result.skipped.length > 0 && (
            <ul className="mt-1 text-xs text-amber-800">
              {result.skipped.slice(0, 10).map((s) => (
                <li key={`${s.row}-${s.reason}`}>
                  {s.row}行目：{s.reason}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

function LearnerRow({
  learner,
  onChanged,
  onError,
}: {
  learner: Learner;
  onChanged: () => Promise<void>;
  onError: (m: string | null) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");
  const [team, setTeam] = useState("");
  const [code, setCode] = useState("");
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);

  // ［編集］を押すたびに、そのときの値を入れ直す。最初に表示した時の値で固定すると、CSV 取込で
  // 上書きした氏名・メールが、保存で古い値に戻っていた。［やめる］で打った値も残らない（TP-BH15-02）
  function startEdit() {
    const v = learnerEditValues(learner);
    setName(v.name);
    setTeam(v.team);
    setCode(v.code);
    setEmail(v.email);
    setEditing(true);
  }

  async function act(fn: () => Promise<unknown>) {
    setBusy(true);
    onError(null);
    try {
      await fn();
      await onChanged();
      setEditing(false);
    } catch (e) {
      onError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  const input = "w-full rounded border border-slate-300 px-2 py-1 text-sm";
  if (editing) {
    return (
      <tr className="border-b border-slate-100 align-top">
        <td className="py-2 pr-2"><input value={name} onChange={(e) => setName(e.target.value)} className={input} /></td>
        <td className="py-2 pr-2"><input value={team} onChange={(e) => setTeam(e.target.value)} className={input} /></td>
        <td className="py-2 pr-2"><input value={code} onChange={(e) => setCode(e.target.value)} className={input} /></td>
        <td className="py-2 pr-2"><input value={email} onChange={(e) => setEmail(e.target.value)} className={input} /></td>
        <td className="py-2 pr-2" />
        <td className="whitespace-nowrap py-2 text-right">
          <button
            type="button"
            disabled={busy || !name.trim()}
            onClick={() => act(() => updateLearner(learner.id, { name: name.trim(), team, code, email }))}
            className="mr-2 text-xs font-bold text-opbox-bar disabled:opacity-50"
          >
            保存
          </button>
          <button type="button" onClick={() => setEditing(false)} className="text-xs text-slate-500">
            やめる
          </button>
        </td>
      </tr>
    );
  }
  return (
    <tr className={`border-b border-slate-100 ${learner.active ? "" : "text-slate-400"}`}>
      <td className="py-2 pr-2 font-bold">
        {learner.name}
        {!learner.active && <span className="ml-1 text-xs font-normal">（休止中）</span>}
      </td>
      <td className="py-2 pr-2">{learner.team ?? "—"}</td>
      <td className="py-2 pr-2">{learner.code ?? "—"}</td>
      <td className="py-2 pr-2">{learner.email ?? "—"}</td>
      <td className="py-2 pr-2 text-right tabular-nums">
        {learner.completed} / {learner.assigned}
      </td>
      <td className="whitespace-nowrap py-2 text-right">
        <button type="button" onClick={startEdit} className="mr-2 text-xs font-bold text-opbox-bar">
          編集
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => act(() => updateLearner(learner.id, { active: !learner.active }))}
          className="mr-2 text-xs text-slate-600"
          title="休止中の人には割り当て・催促をしません"
        >
          {learner.active ? "休止" : "戻す"}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            if (window.confirm(`${learner.name}さんを名簿から消します。受講の記録も消えます。よろしいですか？`)) {
              act(() => deleteLearner(learner.id)).catch(() => undefined);
            }
          }}
          className="text-xs text-red-700"
        >
          削除
        </button>
      </td>
    </tr>
  );
}
