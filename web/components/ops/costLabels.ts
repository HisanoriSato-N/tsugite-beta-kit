// W5: 費目・配賦の画面表示ラベル（専門用語を避ける）。API の値はそのまま、表示だけ変える。

import type { ActivityDrivers, AllocBasis, AllocMethod, CostPeriod } from "@/lib/types";

export const BASIS_LABEL: Record<AllocBasis, string> = {
  time: "作業時間",
  area: "面積",
  runtime: "稼働時間",
  usage: "使用量",
  headcount: "人数",
  revenue: "売上",
};

export const PERIOD_LABEL: Record<CostPeriod, string> = {
  monthly: "月額",
  annual: "年額",
  weekly: "週額",
  daily: "日額",
};

// API（engines/cost.py の PERIOD_FACTOR・_DAILY）が読める期間の書き方。前後の空白は無視する。
const PERIOD_ALIASES: Record<string, CostPeriod> = {
  "": "monthly", monthly: "monthly", 月: "monthly", 月額: "monthly",
  annual: "annual", 年: "annual", 年額: "annual",
  weekly: "weekly", 週: "weekly", 週額: "weekly",
  daily: "daily", 日: "daily", 日額: "daily",
};

/**
 * 保存値を画面の選択肢にそろえる（サーバーの period_known と同じ判定。TP-BH13-02）。
 * null・空文字は月額。API が読めない値は null。
 */
export function normalizePeriod(period: string | null | undefined): CostPeriod | null {
  if (period == null) return "monthly";
  const p = period.trim();
  return Object.prototype.hasOwnProperty.call(PERIOD_ALIASES, p) ? PERIOD_ALIASES[p] : null;
}

/** 保存値（null・日本語・英語）を画面の期間ラベルに。知らない値はそのまま出す。 */
export function periodLabel(period: string | null | undefined): string {
  const p = normalizePeriod(period);
  return p ? PERIOD_LABEL[p] : String(period);
}

export const METHOD_LABEL: Record<AllocMethod, string> = {
  labor: "分母（人件費）",
  time: "時間単価に上乗せ",
  driver: "作業へ直接",
  fallback_time: "代わりに時間で",
};

/** 基準ごとに作業へ入れる数値のキーと入力欄の名前・単位。 */
export const DRIVER_FIELDS: {
  key: keyof ActivityDrivers;
  basis: AllocBasis | null;
  label: string;
  unit: string;
}[] = [
  { key: "area_m2", basis: "area", label: "面積", unit: "㎡" },
  { key: "runtime_h", basis: "runtime", label: "稼働時間", unit: "時間/月" },
  { key: "usage", basis: "usage", label: "使用量", unit: "/月" },
  { key: "headcount", basis: "headcount", label: "人数", unit: "人" },
  { key: "revenue_jpy", basis: "revenue", label: "売上", unit: "円/月" },
  { key: "monthly_volume", basis: null, label: "月の処理回数", unit: "回/月" },
];
