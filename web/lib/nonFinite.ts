// 修正 O3: 保存済みの数が壊れた値（無限大など）のとき、API はその項目を null にして
// non_finite・non_finite_warning で知らせる。画面は「—」と警告を出し、落ちないようにする。
import type { NonFiniteFlags } from "./types";

const FALLBACK = "数値の異常：壊れた値（無限大など）があるため、空欄で表示しています。正しい値を入れ直してください。";

/** 一覧に出す警告の文。壊れた値がなければ null。 */
export function nonFiniteWarning(x: NonFiniteFlags | null | undefined): string | null {
  if (!x || !x.non_finite) return null;
  return x.non_finite_warning || FALLBACK;
}

/** 秒（小数1桁）。null は「—」。例 12.5s */
export function secText(n: number | null | undefined): string {
  return n == null || !Number.isFinite(n) ? "—" : `${n.toFixed(1)}s`;
}

/** 入力欄の初期値。null（壊れた値）は空欄にして、入れ直してもらう。 */
export function inputText(n: number | null | undefined): string {
  return n == null || !Number.isFinite(n) ? "" : String(n);
}
