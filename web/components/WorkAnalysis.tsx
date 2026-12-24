"use client";

import { useMemo, useState } from "react";
import type { WorkAnalysis as WorkAnalysisData } from "@/lib/types";

interface WorkAnalysisProps {
  analysis: WorkAnalysisData;
}

/** 秒を「95.5秒」または「1分35秒」表記にする（60秒以上は分併記）。 */
function fmtSec(sec: number | null): string {
  if (sec === null || !Number.isFinite(sec)) return "—";
  if (sec < 60) return `${sec.toFixed(1)}秒`;
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return `${m}分${s}秒`;
}

/** 時給（円/時）から1手順のコストを計算する。 */
function costJpy(durationSec: number | null, rate: number): number | null {
  if (durationSec === null || !Number.isFinite(rate) || rate <= 0) return null;
  return Math.round((durationSec / 3600) * rate);
}

/**
 * 作業時間・コスト分析 + AIによる時短改善提案。
 * - 時間は動画タイムスタンプからの実測（サーバ計算）。
 * - コストは時給入力から純クライアント再計算（既定はサーバ設定の時給）。
 * - 最長手順（ボトルネック）を赤系で強調、構成比はバーで可視化。
 * - AI提案はECRS分類チップ＋想定短縮秒数付きのカード。
 */
export default function WorkAnalysis({ analysis }: WorkAnalysisProps) {
  const [rate, setRate] = useState<number>(analysis.hourly_rate_jpy || 1200);

  const timedSteps = useMemo(
    () => analysis.steps.filter((s) => s.duration_sec !== null),
    [analysis.steps],
  );
  const totalCycle = analysis.total_cycle_sec;
  const totalCost = costJpy(totalCycle, rate);
  const savings = analysis.expected_savings_sec_total;
  const savingsCost = costJpy(savings, rate);
  const maxShare = useMemo(
    () =>
      Math.max(
        1,
        ...timedSteps.map((s) => s.share_pct ?? 0),
      ),
    [timedSteps],
  );
  const speedSuggestions = useMemo(
    () => analysis.suggestions.filter((s) => s.kind !== "quality"),
    [analysis.suggestions],
  );
  const qualitySuggestions = useMemo(
    () => analysis.suggestions.filter((s) => s.kind === "quality"),
    [analysis.suggestions],
  );

  if (timedSteps.length === 0) return null;

  return (
    <section aria-label="作業時間・コスト分析">
      <h2 className="border-b-2 border-slate-200 pb-2 text-xl font-black text-heading">
        ⏱ 作業時間・コスト分析
      </h2>
      <p className="mt-2 text-sm text-slate-600">
        動画から実測した1個（1サイクル）あたりの作業時間です。人件費は時給から自動計算されます。
      </p>

      {/* 時給入力（画面のみ。印刷時は非表示） */}
      <div className="no-print mt-3 flex flex-wrap items-center gap-2">
        <label htmlFor="hourly-rate" className="text-sm font-bold text-heading">
          時給
        </label>
        <input
          id="hourly-rate"
          type="number"
          min={1}
          step={50}
          value={rate}
          onChange={(e) => setRate(Number(e.target.value) || 0)}
          className="w-28 rounded-md border border-slate-300 px-3 py-1.5 text-right text-sm font-bold"
        />
        <span className="text-sm text-slate-600">円で試算</span>
      </div>

      {/* 手順別テーブル */}
      <div className="mt-4 overflow-x-auto">
        <table className="w-full min-w-[560px] border-collapse text-sm">
          <thead>
            <tr className="bg-slate-100 text-left text-heading">
              <th className="border border-slate-200 px-3 py-2">手順</th>
              <th className="border border-slate-200 px-3 py-2 text-right">実測時間</th>
              <th className="border border-slate-200 px-3 py-2">構成比</th>
              <th className="border border-slate-200 px-3 py-2 text-right">人件費目安</th>
            </tr>
          </thead>
          <tbody>
            {analysis.steps.map((s, i) => {
              const cost = costJpy(s.duration_sec, rate);
              return (
                <tr
                  key={`${s.step_no ?? ""}-${i}`}
                  className={s.is_bottleneck ? "bg-red-50" : undefined}
                >
                  <td className="border border-slate-200 px-3 py-2">
                    {s.step_no ? `${s.step_no}. ` : ""}
                    {s.title}
                    {s.is_critical && (
                      <span className="ml-2 inline-flex items-center rounded bg-safety px-1.5 py-0.5 text-xs font-bold text-white">
                        ★急所
                      </span>
                    )}
                    {s.is_bottleneck && (
                      <span className="ml-2 inline-flex items-center rounded bg-red-600 px-1.5 py-0.5 text-xs font-bold text-white">
                        最長
                      </span>
                    )}
                  </td>
                  <td className="border border-slate-200 px-3 py-2 text-right font-bold tabular-nums">
                    {fmtSec(s.duration_sec)}
                  </td>
                  <td className="border border-slate-200 px-3 py-2">
                    {s.share_pct !== null ? (
                      <div className="flex items-center gap-2">
                        <div className="h-2.5 w-24 overflow-hidden rounded bg-slate-100">
                          <div
                            className={`h-full rounded ${s.is_bottleneck ? "bg-red-500" : "bg-opbox-bar"}`}
                            style={{
                              width: `${Math.min(100, (s.share_pct / maxShare) * 100)}%`,
                            }}
                          />
                        </div>
                        <span className="tabular-nums text-slate-600">
                          {Math.round(s.share_pct)}%
                        </span>
                      </div>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className="border border-slate-200 px-3 py-2 text-right tabular-nums">
                    {cost !== null ? `約${cost}円` : "—"}
                  </td>
                </tr>
              );
            })}
            {totalCycle !== null && (
              <tr className="bg-slate-50 font-black text-heading">
                <td className="border border-slate-200 px-3 py-2">合計（1個あたり）</td>
                <td className="border border-slate-200 px-3 py-2 text-right tabular-nums">
                  {fmtSec(totalCycle)}
                </td>
                <td className="border border-slate-200 px-3 py-2">100%</td>
                <td className="border border-slate-200 px-3 py-2 text-right tabular-nums">
                  {totalCost !== null ? `約${totalCost}円` : "—"}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {/* AIによる改善提案（時短 + 品質の2レンズ） */}
      {analysis.suggestions.length > 0 ? (
        <div className="mt-8">
          <h2 className="border-b-2 border-slate-200 pb-2 text-xl font-black text-heading">
            💡 AIによる改善提案
          </h2>

          {speedSuggestions.length > 0 && (
            <>
              <h3 className="mt-4 text-base font-black text-heading">
                ⚡ 時短の提案（ECRS）
              </h3>
              <div className="mt-2 space-y-4">
                {speedSuggestions.map((sg, i) => (
                  <div
                    key={`s-${i}`}
                    className="card border-l-4 border-l-opbox-bar p-4 sm:p-5"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="flex h-6 min-w-6 shrink-0 items-center justify-center rounded bg-opbox-bar px-1.5 text-xs font-black text-white">
                        {i + 1}
                      </span>
                      <span className="font-bold text-heading">{sg.title}</span>
                      <span className="ml-auto inline-flex items-center rounded bg-emerald-100 px-2 py-0.5 text-sm font-black text-emerald-700 tabular-nums">
                        ▲約{Math.round(sg.expected_savings_sec)}秒
                      </span>
                    </div>
                    <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
                      <span>対象手順: {sg.target_step_no || "全体"}</span>
                      <span>分類: {sg.category_ja || sg.category}</span>
                      <span>難易度: {sg.difficulty_ja || sg.difficulty}</span>
                    </div>
                    <p className="mt-2 text-sm leading-relaxed">{sg.proposal}</p>
                    {sg.rationale && (
                      <p className="mt-1 text-xs text-slate-500">理由: {sg.rationale}</p>
                    )}
                    {sg.caution && (
                      <p className="mt-2 rounded bg-amber-50 px-3 py-2 text-xs font-bold text-amber-800">
                        ⚠ {sg.caution}
                      </p>
                    )}
                  </div>
                ))}
              </div>
              {analysis.expected_cycle_after_sec !== null &&
                totalCycle !== null &&
                savings > 0 && (
                  <div className="mt-4 rounded-md border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm font-bold text-emerald-800">
                    時短提案の全適用時: {fmtSec(totalCycle)} →{" "}
                    約{fmtSec(analysis.expected_cycle_after_sec)}／個（▲
                    {Math.round(savings)}秒
                    {savingsCost !== null ? `・約${savingsCost}円／個の削減` : ""}）
                  </div>
                )}
            </>
          )}

          {qualitySuggestions.length > 0 && (
            <>
              <h3 className="mt-6 text-base font-black text-heading">
                🎯 品質アップの提案
              </h3>
              <div className="mt-2 space-y-4">
                {qualitySuggestions.map((sg, i) => (
                  <div
                    key={`q-${i}`}
                    className="card border-l-4 border-l-emerald-600 p-4 sm:p-5"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="flex h-6 min-w-6 shrink-0 items-center justify-center rounded bg-emerald-600 px-1.5 text-xs font-black text-white">
                        {i + 1}
                      </span>
                      <span className="font-bold text-heading">{sg.title}</span>
                      <span className="ml-auto inline-flex items-center rounded bg-emerald-100 px-2 py-0.5 text-xs font-bold text-emerald-700">
                        {sg.category_ja || sg.category}
                      </span>
                    </div>
                    <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
                      <span>対象手順: {sg.target_step_no || "全体"}</span>
                      <span>難易度: {sg.difficulty_ja || sg.difficulty}</span>
                    </div>
                    <p className="mt-2 text-sm leading-relaxed">{sg.proposal}</p>
                    {sg.expected_effect && (
                      <p className="mt-1 text-sm font-bold text-emerald-800">
                        期待効果: {sg.expected_effect}
                      </p>
                    )}
                    {sg.rationale && (
                      <p className="mt-1 text-xs text-slate-500">理由: {sg.rationale}</p>
                    )}
                    {sg.caution && (
                      <p className="mt-2 rounded bg-amber-50 px-3 py-2 text-xs font-bold text-amber-800">
                        ⚠ {sg.caution}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            </>
          )}

          <p className="mt-2 text-xs text-slate-500">
            ※ 提案はAIによる自動生成です。安全・品質への影響を現場責任者が確認したうえで採用してください。
          </p>
        </div>
      ) : analysis.suggestions_status === "not_allowed" ? (
        // ログイン必須化：AI を使えない人（共有ページの閲覧者・他社）には、サーバーの設定の話を出さない
        <p className="no-print mt-6 text-sm text-slate-500" data-testid="analysis-no-suggestions">
          改善提案はまだありません。
        </p>
      ) : (
        analysis.suggestions_status === "llm_unavailable" && (
          <div className="no-print mt-6 rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
            <p className="font-bold">💡 AIによる改善提案（時短・品質）は未生成です</p>
            <p className="mt-1">
              AIの接続が未設定のため提案を生成できません。キットのフォルダの{" "}
              <code className="rounded bg-amber-100 px-1">.env</code> に{" "}
              <code className="rounded bg-amber-100 px-1">ANTHROPIC_API_KEY</code>{" "}
              を入れて api を再起動すると、このページを開き直すだけで自動生成されます。
            </p>
          </div>
        )
      )}
    </section>
  );
}
