// 物流費率の判定バッジ（W4）。区分は API の cost_ratio_band（目安 3〜8%）をそのまま使う。

import type { CostRatioBand } from "@/lib/types";

const STYLE: Record<CostRatioBand | "none", { text: string; cls: string }> = {
  low: { text: "低め", cls: "border-amber-200 bg-amber-50 text-amber-800" },
  ok: { text: "目安内", cls: "border-emerald-200 bg-emerald-50 text-emerald-800" },
  high: { text: "高め", cls: "border-red-200 bg-red-50 text-red-700" },
  none: { text: "判定なし", cls: "border-slate-200 bg-slate-50 text-slate-500" },
};

export function costRatioStyle(band: CostRatioBand | null | undefined) {
  return STYLE[band ?? "none"];
}

export default function CostRatioBadge({ band }: { band: CostRatioBand | null | undefined }) {
  const s = costRatioStyle(band);
  return (
    <span className={`inline-block whitespace-nowrap rounded border px-1.5 py-0.5 text-xs font-bold ${s.cls}`}>
      {s.text}
    </span>
  );
}
