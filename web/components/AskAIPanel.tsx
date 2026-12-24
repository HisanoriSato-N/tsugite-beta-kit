"use client";

// 「AIに質問」。現場の言葉で聞くと、その会社の公開済みマニュアルだけから答える。
// 答えには必ず出典（マニュアル名・手順番号・動画の秒）。押すとその手順／動画のその秒へ飛ぶ。
// 出典が見つからないときは「マニュアルに見当たりません」と出し、作り話をしない（API 側で確かめる）。
// ログインしていないときは出さない（会社が分からないと、どのマニュアルから答えるか決められない）。

import { useEffect, useState } from "react";
import Link from "next/link";
import { askQuestion, cachedMe, getQaUsage } from "@/lib/api";
import type { Me, QaAnswer, QaCitation, QaUsage } from "@/lib/types";
import { formatMmSs } from "@/components/StepPlayCard";
import { citationLabel } from "@/lib/qaText";
import VoiceSearchButton from "@/components/VoiceSearchButton";

const EXAMPLES = ["ブレーキの確かめ方は？", "テープはどこに貼る？", "脚立は何段目まで乗っていい？"];

function CitationLink({ c, tone }: { c: QaCitation; tone: "cite" | "related" }) {
  return (
    <Link
      href={c.url}
      className={`flex min-h-[48px] items-center gap-2 rounded-lg border-2 px-3 py-2 text-sm no-underline ${
        tone === "cite"
          ? "border-brand-orange bg-white text-brand-ink hover:bg-brand-orange-soft"
          : "border-slate-200 bg-white text-heading hover:border-brand-orange"
      }`}
      data-testid={tone === "cite" ? "qa-citation" : "qa-related"}
    >
      <span aria-hidden="true">{c.t != null ? "▶" : "📄"}</span>
      <span className="min-w-0 flex-1 truncate">{citationLabel(c)}</span>
      {c.t != null && (
        <span className="shrink-0 rounded bg-brand-ink px-1.5 py-0.5 text-[11px] font-bold text-white">
          {formatMmSs(c.t)}
        </span>
      )}
    </Link>
  );
}

export default function AskAIPanel() {
  const [me, setMe] = useState<Me | null>(null);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<QaAnswer | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [usage, setUsage] = useState<QaUsage | null>(null);

  useEffect(() => {
    const load = () => {
      const m = cachedMe<Me>();
      setMe(m);
      if (m) getQaUsage().then(setUsage).catch(() => setUsage(null));
    };
    load();
    window.addEventListener("logimanual:auth", load);
    return () => window.removeEventListener("logimanual:auth", load);
  }, []);

  if (!me) return null;

  const ask = async (question: string) => {
    const text = question.trim();
    if (!text || busy) return;
    setBusy(true);
    setErr(null);
    try {
      const r = await askQuestion(text);
      setRes(r);
      setUsage({ used: r.used, limit: r.limit, remaining: r.remaining });
    } catch (e) {
      setErr(e instanceof Error ? e.message : "質問を送れませんでした");
    } finally {
      setBusy(false);
    }
  };

  const remainingText = usage ? `今日あと ${usage.remaining} 回（1日 ${usage.limit} 回まで）` : "";

  return (
    <section
      aria-labelledby="ask-ai-title"
      className="mt-5 rounded-2xl border-2 border-brand-ink bg-white p-4 shadow-sm sm:p-5"
      data-testid="ask-ai"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="ask-ai-title" className="text-lg font-black text-brand-ink">
          💬 AIに質問
        </h2>
        <p className="text-xs text-slate-500">
          {me.tenant_name} の公開中のマニュアルだけから答えます。{remainingText}
        </p>
      </div>
      <form
        className="mt-3 flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          ask(q);
        }}
      >
        <label htmlFor="ask-ai-input" className="sr-only">
          AIに質問する
        </label>
        <input
          id="ask-ai-input"
          type="text"
          value={q}
          maxLength={300}
          onChange={(e) => setQ(e.target.value)}
          placeholder="例：ブレーキの確かめ方は？（現場の言葉でどうぞ）"
          className="input-lg min-w-0 flex-1"
        />
        <VoiceSearchButton onText={setQ} />
        <button type="submit" className="btn-primary shrink-0" disabled={busy || !q.trim()}>
          {busy ? "考えています…" : "聞く"}
        </button>
      </form>
      {!res && !err && (
        <div className="mt-2 flex flex-wrap gap-2">
          {EXAMPLES.map((ex) => (
            <button
              key={ex}
              type="button"
              onClick={() => {
                setQ(ex);
                ask(ex);
              }}
              className="min-h-[44px] rounded-full bg-slate-100 px-3 text-xs text-slate-600 hover:bg-brand-orange-soft"
            >
              {ex}
            </button>
          ))}
        </div>
      )}

      {err && (
        <p className="mt-3 rounded-lg bg-red-50 p-3 text-sm font-bold text-safety" role="alert">
          {err}
        </p>
      )}

      {res && (
        <div className="mt-4" aria-live="polite" data-testid="qa-result" data-mode={res.mode}>
          <p className="text-xs text-slate-400">「{res.question}」</p>
          {res.found && res.answer ? (
            <>
              <p className="mt-1 whitespace-pre-wrap text-base leading-relaxed text-heading" data-testid="qa-answer">
                {res.answer}
              </p>
              <p className="mt-3 text-xs font-bold text-brand-ink">出典（押すとその手順・動画のその秒へ）</p>
              <ul className="mt-1 grid grid-cols-1 gap-2 sm:grid-cols-2">
                {res.citations.map((c) => (
                  <li key={c.id}>
                    <CitationLink c={c} tone="cite" />
                  </li>
                ))}
              </ul>
              <p className="mt-2 text-[11px] text-slate-400">
                AI の答えは下書きです。急所・安全に関わることは、必ず出典の手順で確かめてください。
              </p>
            </>
          ) : (
            <>
              <p className="mt-1 text-base font-bold text-heading" data-testid="qa-not-found">
                {res.mode === "search_only" ? res.message || "AI の答えは今は使えません。" : res.answer || "マニュアルに見当たりません。"}
              </p>
              {res.mode !== "search_only" && res.message && <p className="mt-1 text-sm text-slate-600">{res.message}</p>}
              {res.related.length > 0 && (
                <>
                  <p className="mt-3 text-xs font-bold text-slate-500">近い手順（答えではありません）</p>
                  <ul className="mt-1 grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {res.related.map((c) => (
                      <li key={c.id}>
                        <CitationLink c={c} tone="related" />
                      </li>
                    ))}
                  </ul>
                </>
              )}
              {res.mode === "not_found" && (
                <p className="mt-2 text-[11px] text-slate-400">
                  この質問は「見つからなかった質問」として記録されます。マニュアルを足すときの参考になります。
                </p>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}
