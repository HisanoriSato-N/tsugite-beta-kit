"use client";

// 受講管理（W3）の画面で共通に使う小さな部品: 状態バッジ・マニュアル選択・コピー・日付表示。

import { useEffect, useState } from "react";
import { listManualOptions } from "@/lib/api";
import type { AssignmentStatus, ManualOption } from "@/lib/types";
import { jstMonthDayTime } from "@/lib/datetime";

export const STATUS_TEXT: Record<AssignmentStatus, string> = {
  completed: "修了",
  in_progress: "受講中",
  not_started: "まだ",
  overdue: "期限切れ",
};

const STATUS_CLS: Record<AssignmentStatus, string> = {
  completed: "border-emerald-200 bg-emerald-50 text-emerald-700",
  in_progress: "border-blue-200 bg-blue-50 text-opbox-bar",
  not_started: "border-slate-200 bg-slate-50 text-slate-600",
  overdue: "border-red-200 bg-red-50 text-red-700",
};

export function StatusBadge({ status }: { status: AssignmentStatus }) {
  return (
    <span
      className={`inline-flex whitespace-nowrap rounded border px-2 py-0.5 text-xs font-bold ${STATUS_CLS[status]}`}
    >
      {STATUS_TEXT[status]}
    </span>
  );
}

/** API のエラー文から「API 400: 」を外す。 */
export function errText(e: unknown): string {
  return e instanceof Error ? e.message.replace(/^API \d+: /, "") : String(e);
}

/** '2026-10-31' → '10/31'。空は「—」。 */
export function md(d: string | null | undefined): string {
  if (!d) return "—";
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d);
  return m ? `${Number(m[2])}/${Number(m[3])}` : d;
}

/** 日時（ISO）→ 日本時間の '10/25 14:03'。空は「—」。M2 */
export function mdhm(iso: string | null | undefined): string {
  return jstMonthDayTime(iso);
}

export function scoreText(score: number | null, total: number | null): string {
  return score == null || !total ? "—" : `${score} / ${total}`;
}

/** 文字をクリップボードへ。使えない環境では false。 */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export function CopyButton({ text, label = "コピー" }: { text: string; label?: string }) {
  const [state, setState] = useState<"idle" | "ok" | "ng">("idle");
  return (
    <button
      type="button"
      onClick={async () => {
        setState((await copyText(text)) ? "ok" : "ng");
        window.setTimeout(() => setState("idle"), 1800);
      }}
      className="whitespace-nowrap rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-bold text-slate-700 hover:border-opbox-bar hover:text-opbox-bar"
    >
      {state === "ok" ? "コピーしました" : state === "ng" ? "選んでコピーしてください" : label}
    </button>
  );
}

/**
 * マニュアルを選ぶ（タイトルで検索できるセレクト）。候補は新しい順に最大100件。
 * allowAll なら「すべてのマニュアル」（空文字）も選べる。
 */
export function ManualPicker({
  value,
  onChange,
  allowAll,
  onLoaded,
}: {
  value: string;
  onChange: (id: string) => void;
  allowAll?: boolean;
  onLoaded?: (options: ManualOption[]) => void;
}) {
  const [q, setQ] = useState("");
  const [options, setOptions] = useState<ManualOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const t = window.setTimeout(() => {
      setLoading(true);
      listManualOptions(q.trim() || undefined)
        .then((o) => {
          if (cancelled) return;
          setOptions(o);
          setError(null);
          onLoaded?.(o);
        })
        .catch((e) => !cancelled && setError(errText(e)))
        .finally(() => !cancelled && setLoading(false));
    }, q ? 300 : 0);
    return () => {
      cancelled = true;
      window.clearTimeout(t);
    };
    // onLoaded は親の再描画で変わるため依存に入れない（検索語が変わったときだけ読む）
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q]);

  const current = options.find((o) => o.id === value);

  return (
    <div className="flex flex-wrap items-end gap-2">
      <label className="flex w-full flex-col gap-1 text-sm sm:w-auto">
        <span className="text-slate-500">マニュアルを探す</span>
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="タイトルの一部"
          className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm sm:w-44"
        />
      </label>
      {/* 最小幅を持たせ、狭い幅では検索欄の下に折り返して幅いっぱいに広げる（min-w-0 だと
          スマホ幅の進み具合タブで 26px までつぶれ、選んだマニュアル名が読めなかった。TP-BH11-02） */}
      <label className="flex min-w-[12rem] flex-1 flex-col gap-1 text-sm">
        <span className="text-slate-500">マニュアル</span>
        <select
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="w-full min-w-0 rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">{allowAll ? "すべてのマニュアル" : "選んでください"}</option>
          {value && !current && <option value={value}>（選択中のマニュアル）</option>}
          {options.map((o) => (
            <option key={o.id} value={o.id}>
              {o.title}
              {o.has_quiz ? `（確認テスト ${o.question_count}問）` : "（テストなし）"}
            </option>
          ))}
        </select>
      </label>
      {loading && <span className="pb-2 text-xs text-slate-400">読み込み中…</span>}
      {error && <span className="pb-2 text-xs text-red-700">{error}</span>}
      {!loading && !error && options.length === 0 && (
        <span className="pb-2 text-xs text-slate-500">
          {q ? "見つかりません" : "マニュアルがまだありません。ホームで動画から作れます。"}
        </span>
      )}
    </div>
  );
}

/** 班の選択肢（「（班なし）」を含む）。 */
export function TeamSelect({
  value,
  onChange,
  teams,
  allLabel = "すべての班",
}: {
  value: string;
  onChange: (team: string) => void;
  teams: { label: string; learners: number }[];
  allLabel?: string;
}) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
    >
      <option value="">{allLabel}</option>
      {teams.map((t) => (
        <option key={t.label} value={t.label}>
          {t.label}（{t.learners}人）
        </option>
      ))}
    </select>
  );
}
