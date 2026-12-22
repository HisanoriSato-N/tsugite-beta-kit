// 日次ダッシュボードの合計の表示（TP-BH16-02）。

type Totals = { total_qty: number; total_picked_qty?: number };

/**
 * 「総出荷数」に出す数量。平均単位原価・平均生産性の分母と同じ、返品・訂正を引かない数量
 * （total_picked_qty）。古い応答でないときは total_qty。差し引きの数を出すと、
 * 総原価 ÷ 総出荷数 が平均単位原価と合わなかった。
 */
export function shippedQty(d: Totals): number {
  return d.total_picked_qty ?? d.total_qty;
}

/** 返品・訂正があるときの注記。なければ null。 */
export function returnsNote(d: Totals): string | null {
  const picked = shippedQty(d);
  const diff = picked - d.total_qty;
  if (!(Math.abs(diff) > 1e-9)) return null;
  const n = (v: number) => v.toLocaleString("ja-JP", { maximumFractionDigits: 1 });
  return `総出荷数はピッキングした数です。返品・訂正の ${n(diff)} 個を引くと ${n(d.total_qty)} 個です（平均はピッキングした数で計算）。`;
}

/**
 * ABC 分析の「出荷数の合計」の注記（TP-BH17-09）。合計は構成比と同じ母数（品目ごとに0未満を0にした数）。
 * 返品・訂正のマイナスを引いた数（net_qty）が違うときだけ、別に知らせる。古い API（net_qty なし）は null。
 */
export function abcNetNote(d: { total_qty: number; net_qty?: number }): string | null {
  if (d.net_qty == null || !(Math.abs(d.net_qty - d.total_qty) > 1e-9)) return null;
  const n = d.net_qty.toLocaleString("ja-JP", { maximumFractionDigits: 2 });
  return `返品・訂正を引くと ${n} です（構成比には入れていません）`;
}
