"use client";

// W6: 実測から標準時間を作る。
// 秒をカンマ区切りで入れて [計算する]（保存しない）→ 結果を見て [この値で保存]。
// API: POST /api/ops/activities/{id}/observations（apply=false で計算だけ、true で保存）。
// 計算はサーバの engines/standard_time.observe()：正味 = 平均 × レイティング、
// 必要な観測回数 n = ⌈(1.96 × ばらつき ÷ (5% × 平均))²⌉。

import { useState } from "react";
import { observeActivity } from "@/lib/api";
import type { Activity, ObservationResult } from "@/lib/types";
import { pct } from "@/lib/format";
import { pctFromInput, pctInputText } from "@/lib/inputs";
import { parseSeconds } from "./standardTimeLabels";

export default function ObservationForm({
  activity,
  onSaved,
  onCancel,
  onError,
}: {
  activity: Activity;
  onSaved: () => void;
  onCancel: () => void;
  onError: (msg: string) => void;
}) {
  const [text, setText] = useState(activity.observations?.join(", ") ?? "");
  // 保存してある値と同じ桁で出す（整数の % に丸めると、112.5% が 113% で保存し直される。TP-BH11-07）
  const ratingInitial = pctInputText(activity.rating ?? 1);
  const [ratingPct, setRatingPct] = useState(ratingInitial);
  const [result, setResult] = useState<ObservationResult | null>(null);
  const [busy, setBusy] = useState(false);

  function build(apply: boolean) {
    const { values, bad } = parseSeconds(text);
    if (bad.length) {
      onError(`数として読めない値があります: ${bad.join("、")}（0 より大きい秒数で入力）`);
      return null;
    }
    if (values.length === 0) {
      onError("秒をカンマ区切りで入れてください（例: 21, 19.5, 22, 20）");
      return null;
    }
    const r = Number(ratingPct.normalize("NFKC").trim());
    if (!Number.isFinite(r) || r < 50 || r > 150) {
      onError("速さの補正は 50〜150% で入力してください");
      return null;
    }
    // 欄を変えていなければ保存してある値をそのまま送る
    return { samples_sec: values, rating: pctFromInput(ratingPct, ratingInitial, activity.rating) ?? r / 100, apply };
  }

  async function run(apply: boolean) {
    const payload = build(apply);
    if (!payload) return;
    setBusy(true);
    try {
      const res = await observeActivity(activity.id, payload);
      setResult(res);
      if (apply) onSaved();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-md bg-opbox-bg p-3">
      <p className="text-xs text-slate-500">
        ストップウォッチや動画で測った1回ごとの秒数を入れます。何回か測るほど確かになります。
      </p>
      <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-4">
        <label className="flex flex-col gap-1 text-xs text-slate-500 sm:col-span-3">
          測った秒数（カンマ区切り）
          <input
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              setResult(null);
            }}
            placeholder="21, 19.5, 22, 20"
            className="rounded-md border border-slate-300 px-2 py-1.5 text-sm tabular-nums"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-slate-500">
          速さの補正（%）
          <input
            type="number"
            min={50}
            max={150}
            step="any"
            value={ratingPct}
            onChange={(e) => {
              setRatingPct(e.target.value);
              setResult(null);
            }}
            className="rounded-md border border-slate-300 px-2 py-1.5 text-right text-sm tabular-nums"
          />
        </label>
      </div>
      <p className="mt-1 text-[11px] text-slate-400">
        速さの補正：ふつうの人の速さを 100%。測った人が速ければ 110% のように上げます（レイティング）。
      </p>

      {result && (
        <div className="mt-3 rounded-md border border-slate-200 bg-white p-3 text-sm">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <Item label="正味時間" value={`${result.net_sec.toFixed(1)}秒`} />
            <Item label="標準時間" value={`${result.std_sec.toFixed(1)}秒`} strong />
            <Item label="ばらつき" value={pct(result.cv)} />
            <Item
              label="必要な観測回数"
              value={`${result.required_n}回（今 ${result.sample_n}回）`}
            />
          </div>
          <p
            className={`mt-2 text-xs font-bold ${result.sufficient ? "text-emerald-700" : "text-amber-700"}`}
          >
            {result.sufficient
              ? "回数は足りています"
              : result.sample_n < 2
                ? "1回だけでは、回数が足りているか分かりません。あと1回以上測ってください"
                : `あと ${result.required_n - result.sample_n} 回測ると確かになります`}
          </p>
          {result.warnings
            .filter((w) => !w.includes("あと "))
            .map((w) => (
              <p key={w} className="mt-1 text-xs text-amber-700">
                {w}
              </p>
            ))}
          <p className="mt-1 text-[11px] text-slate-400">
            平均 {result.mean_sec.toFixed(1)}秒 × 補正 ＝ 正味時間。標準時間 ＝ 正味 ×（1＋余裕率{" "}
            {pct(result.allowance_pct)}）。ばらつきは CV（標準偏差÷平均）です。
          </p>
        </div>
      )}

      <div className="mt-2 flex justify-end gap-2">
        <button type="button" onClick={onCancel} className="text-xs text-slate-500 hover:underline">
          やめる
        </button>
        <button
          type="button"
          onClick={() => run(false)}
          disabled={busy}
          className="btn-secondary !py-1.5 text-xs disabled:opacity-60"
        >
          計算する
        </button>
        <button
          type="button"
          onClick={() => run(true)}
          disabled={busy || !result}
          className="btn-primary !py-1.5 text-xs disabled:opacity-60"
          title={result ? "" : "先に［計算する］で結果を確かめてください"}
        >
          この値で保存
        </button>
      </div>
    </div>
  );
}

function Item({ label, value, strong }: { label: string; value: string; strong?: boolean }) {
  return (
    <div>
      <p className="text-xs text-slate-500">{label}</p>
      <p className={`tabular-nums ${strong ? "font-black text-opbox-bar" : "font-bold text-heading"}`}>
        {value}
      </p>
    </div>
  );
}
