// 需要予測の改善率（FVA）を何と比べたか（TP-BH10-06）。
// 前年の同じ週が使えない品目（データが60週未満など）は、直近8週の平均と比べている。
// API の fva_baseline に合わせて文言を変え、比べていない「前年の同じ週」と書かない。
import type { FvaBaseline } from "./types";

/** 「◯◯より 3% 改善」「◯◯方法と比べて」の ◯◯。 */
export function fvaBaseText(b: FvaBaseline | null | undefined): string {
  switch (b) {
    case "snaive":
      return "前年の同じ週で当てる";
    case "ma8":
      return "直近8週の平均で当てる";
    case "mixed":
      return "前年の同じ週か直近8週の平均で当てる";
    default:
      return "単純に当てる";
  }
}
