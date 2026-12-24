"use client";

import { useState } from "react";
import { setGapResolved } from "@/lib/api";
import type { ManualGap } from "@/lib/types";

/** 知らせの場所（どの手順のあとか）。 */
export function gapPlace(g: ManualGap): string {
  if (g.after_step_no) return `手順${g.after_step_no}のあと`;
  if (g.before_step_no) return "最初の手順の前";
  return "場所は不明";
}

/** 抜けているかもしれない工程の知らせ。確認が済むまでマニュアルの上に出す。 */
export default function GapNotice({
  manualId,
  gaps,
  canEdit,
  onChange,
}: {
  manualId: string;
  gaps: ManualGap[];
  canEdit: boolean;
  onChange: (gaps: ManualGap[]) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const open = gaps
    .filter((g) => !g.resolved)
    .sort((a, b) => Number(b.is_safety) - Number(a.is_safety));
  const done = gaps.filter((g) => g.resolved);

  async function resolve(id: string, resolved: boolean) {
    setBusy(true);
    setError(null);
    try {
      onChange(await setGapResolved(manualId, id, resolved));
    } catch (e) {
      setError(e instanceof Error ? e.message : "保存できませんでした");
    } finally {
      setBusy(false);
    }
  }

  if (open.length === 0 && !(canEdit && done.length > 0)) return null;

  return (
    <section className="mb-6" aria-label="抜けているかもしれない工程" data-testid="gap-notice">
      {open.length > 0 && (
        <div className="danger-box">
          <h2 className="text-base font-black">⚠ 抜けているかもしれない工程が{open.length}件あります</h2>
          <p className="mt-1 text-slate-700">
            AI が前後の場面から気づいた点です。動画に写っていない作業は、手順に入れていません。
            必要な工程なら、手順の説明に書き足すか、動画を撮り直してください。
          </p>
          <ul className="mt-3 space-y-3">
            {open.map((g) => (
              <li key={g.id} className="rounded-md bg-white p-3 text-slate-700">
                <p className="text-xs font-bold text-slate-600">
                  {gapPlace(g)}
                  {g.after_title ? `（${g.after_title}）` : ""}
                  {g.is_safety && (
                    <span className="ml-2 rounded bg-safety px-2 py-0.5 text-white">安全・品質に関わる</span>
                  )}
                </p>
                <p className="mt-1 font-bold text-heading">{g.missing}</p>
                {g.why && <p className="mt-1">{g.why}</p>}
                {canEdit && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => resolve(g.id, true)}
                    className="no-print btn-secondary mt-2"
                  >
                    確認した（知らせを消す）
                  </button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      {canEdit && done.length > 0 && (
        <details className="no-print mt-2 text-sm text-slate-600">
          <summary className="cursor-pointer">確認した知らせ（{done.length}件）</summary>
          <ul className="mt-1 space-y-1">
            {done.map((g) => (
              <li key={g.id}>
                {gapPlace(g)}：{g.missing}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => resolve(g.id, false)}
                  className="ml-2 inline-flex min-h-[44px] items-center text-link underline"
                >
                  もう一度出す
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}
      {error && <p className="mt-2 text-sm font-bold text-safety">{error}</p>}
    </section>
  );
}
