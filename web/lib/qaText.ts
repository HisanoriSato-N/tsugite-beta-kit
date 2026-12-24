// 「AIに質問」の出典の見せ方。ほかのモジュールを読み込まない（node --test から直接試せるように）。
import type { QaCitation } from "./types";

/** 出典の1行：「マニュアル名・手順N・手順の題名」 */
export function citationLabel(c: Pick<QaCitation, "manual_title" | "step_no" | "step_title">): string {
  const parts = [c.manual_title];
  if (c.step_no) parts.push(`手順${c.step_no}`);
  if (c.step_title) parts.push(c.step_title);
  return parts.join("・");
}

