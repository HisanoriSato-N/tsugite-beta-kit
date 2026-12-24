"use client";

// 対話で直す（箇所を選んで頼む）— 第1版（。設計は docs/CHAT_EDIT_DESIGN.md）。
// 手順カードの「✏️ ここを直す」から開く。頼む → 差分（前／後）を見る → 「反映」で保存（版が1つ上がる）。
// AI は直接書き換えない。反映は必ず人が押す。元に戻すは「版の記録」から。

import { useState } from "react";
import { ApiError, applyEditProposal, createEditProposal, rejectEditProposal } from "@/lib/api";
import type { EditProposal, Step } from "@/lib/types";

const EXAMPLES = [
  "もっと短く、やさしい日本語に",
  "注意書きに「手袋をつける」を足して",
  "この手順を急所（★）にして",
];

function show(v: unknown): string {
  if (v === null || v === undefined || v === "") return "（なし）";
  if (typeof v === "boolean") return v ? "はい" : "いいえ";
  return String(v);
}

export default function ChatEditPanel({
  manualId,
  step,
  onApplied,
  onClose,
}: {
  manualId: string;
  step: Step;
  onApplied: () => void;
  onClose: () => void;
}) {
  const [mode, setMode] = useState<"ai" | "manual">("ai");
  const [instruction, setInstruction] = useState("");
  const [after, setAfter] = useState({
    title: step.title,
    description_md: step.description_md ?? "",
    safety_warning: step.safety_warning ?? "",
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [proposal, setProposal] = useState<EditProposal | null>(null);

  async function propose() {
    setBusy(true);
    setError(null);
    try {
      const p = await createEditProposal(manualId, {
        target_id: step.id,
        instruction: mode === "ai" ? instruction.trim() : instruction.trim() || "手で直す",
        mode,
        ...(mode === "manual" ? { after } : {}),
      });
      setProposal(p);
    } catch (e) {
      if (e instanceof ApiError && e.status === 503) {
        setError("AI の直しはこの環境ではまだ使えません（サーバーの AI 設定が必要）。「手で直す」なら今すぐ使えます。");
      } else if (e instanceof ApiError && [404, 405].includes(e.status)) {
        setError("この環境のサーバーは旧版のため、対話の直しはまだ使えません（新しいサーバーの反映後に使えます）。");
      } else {
        setError(e instanceof Error ? e.message : "変更案を作れませんでした");
      }
    } finally {
      setBusy(false);
    }
  }

  async function apply() {
    if (!proposal) return;
    setBusy(true);
    setError(null);
    try {
      await applyEditProposal(proposal.id);
      onApplied();
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "反映できませんでした");
    } finally {
      setBusy(false);
    }
  }

  async function reject() {
    if (!proposal) return;
    try {
      await rejectEditProposal(proposal.id);
    } catch {
      /* 見送りの記録に失敗しても画面は閉じる */
    }
    setProposal(null);
  }

  return (
    <div className="no-print mt-2 rounded-lg border-2 border-opbox-bar bg-white p-4 text-sm" data-testid="chat-edit-panel">
      <div className="flex items-center justify-between">
        <p className="font-bold text-heading">✏️ 手順 {step.step_no ?? ""} を直す</p>
        <button type="button" onClick={onClose} className="text-xs text-slate-500 underline">
          閉じる
        </button>
      </div>

      {!proposal && (
        <>
          <div className="mt-3 inline-flex rounded-md border border-slate-300 p-0.5 text-xs" role="tablist">
            {(["ai", "manual"] as const).map((m) => (
              <button
                key={m}
                type="button"
                role="tab"
                aria-selected={mode === m}
                onClick={() => setMode(m)}
                className={`rounded px-3 py-1.5 font-bold ${mode === m ? "bg-opbox-bar text-white" : "text-slate-600"}`}
              >
                {m === "ai" ? "🤖 AI に頼む" : "✍️ 手で直す"}
              </button>
            ))}
          </div>

          {mode === "ai" ? (
            <div className="mt-3">
              <label className="text-xs font-bold text-slate-600" htmlFor={`ce-${step.id}`}>
                どう直したいですか？
              </label>
              <textarea
                id={`ce-${step.id}`}
                value={instruction}
                onChange={(e) => setInstruction(e.target.value)}
                rows={2}
                maxLength={1000}
                placeholder="例：もっと短く、やさしい日本語に"
                className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 focus:border-opbox-bar focus:outline-none"
              />
              <div className="mt-1 flex flex-wrap gap-1">
                {EXAMPLES.map((ex) => (
                  <button
                    key={ex}
                    type="button"
                    onClick={() => setInstruction(ex)}
                    className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-200"
                  >
                    {ex}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mt-3 space-y-2">
              {(
                [
                  ["title", "手順の題名"],
                  ["description_md", "説明"],
                  ["safety_warning", "注意書き（⚠）"],
                ] as const
              ).map(([k, label]) => (
                <label key={k} className="block text-xs font-bold text-slate-600">
                  {label}
                  <textarea
                    value={after[k]}
                    onChange={(e) => setAfter((a) => ({ ...a, [k]: e.target.value }))}
                    rows={k === "title" ? 1 : 3}
                    className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 font-normal focus:border-opbox-bar focus:outline-none"
                  />
                </label>
              ))}
            </div>
          )}

          <button
            type="button"
            className="btn-primary mt-3"
            disabled={busy || (mode === "ai" && !instruction.trim())}
            onClick={propose}
          >
            {busy ? "変更案をつくっています…" : "変更案を見る（まだ保存しません）"}
          </button>
        </>
      )}

      {proposal && (
        <div className="mt-3" data-testid="chat-edit-diff">
          {proposal.explanation && <p className="text-xs text-slate-500">💬 {proposal.explanation}</p>}
          <table className="mt-2 w-full border-collapse text-xs">
            <thead>
              <tr className="bg-slate-100 text-left">
                <th className="w-24 border border-slate-200 px-2 py-1">欄</th>
                <th className="border border-slate-200 px-2 py-1">前</th>
                <th className="border border-slate-200 px-2 py-1">後</th>
              </tr>
            </thead>
            <tbody>
              {proposal.diffs.map((d) => (
                <tr key={d.field} className="align-top">
                  <td className="border border-slate-200 px-2 py-1 font-bold">{d.label}</td>
                  <td className="whitespace-pre-wrap border border-slate-200 bg-red-50 px-2 py-1 text-slate-500 line-through decoration-red-300">
                    {show(d.before)}
                  </td>
                  <td className="whitespace-pre-wrap border border-slate-200 bg-emerald-50 px-2 py-1 text-heading">
                    {show(d.after)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {proposal.stale && (
            <p className="mt-2 text-xs font-bold text-amber-700">
              ⚠ この案を作った後にマニュアルが直されています。反映すると、この欄は上書きされます。
            </p>
          )}
          <div className="mt-3 flex flex-wrap gap-2">
            <button type="button" className="btn-primary" disabled={busy} onClick={apply}>
              {busy ? "反映しています…" : "✅ 反映する（版が1つ上がります）"}
            </button>
            <button type="button" className="btn-secondary" disabled={busy} onClick={reject}>
              見送る
            </button>
          </div>
          <p className="mt-2 text-[11px] text-slate-400">
            反映すると PDF・Markdown・HTML も作り直します。前の版には「版の記録」からいつでも戻せます。
          </p>
        </div>
      )}

      {error && <p className="mt-2 text-xs font-bold text-safety">{error}</p>}
    </div>
  );
}
