// 画面共通の数値表示（円・割合・個数・時間）。null/undefined は「—」。

type N = number | null | undefined;

/** 円（整数に丸める）。例 ¥12,345 */
export const yen = (n: N): string =>
  n == null || Number.isNaN(n) ? "—" : `¥${Math.round(n).toLocaleString("ja-JP")}`;

/** 円（小数2桁まで）。単価向け。例 ¥12.34 */
export const yen2 = (n: N): string =>
  n == null || Number.isNaN(n)
    ? "—"
    : `¥${n.toLocaleString("ja-JP", { maximumFractionDigits: 2 })}`;

/** 割合（0.123 → 12.3%）。 */
export const pct = (n: N, digits = 1): string =>
  n == null || Number.isNaN(n) ? "—" : `${(n * 100).toFixed(digits)}%`;

/**
 * 物流費率（見積単価 ÷ 貨物の単価）の表示。ふだんは小数1桁。API の判定（3%未満・3〜8%・8%超。
 * quote.cost_ratio_band）の境をまたぐ値が、丸めて境と同じ「8.0%」「3.0%」になるときだけ小数2桁で出す
 * （TP-BH19-01。0.0802 が「8.0%・8%を超えています」と出て、表示と判定の文が合わなかった）。
 */
export function costRatioText(n: N): string {
  if (n == null || !Number.isFinite(n)) return "—";
  const one = (n * 100).toFixed(1);
  if ((one === "8.0" && n > 0.08) || (one === "3.0" && n < 0.03)) return `${(n * 100).toFixed(2)}%`;
  return `${one}%`;
}

/**
 * 在庫週数の表示。ふだんは小数1桁。在庫過多の判定（16週超。forecast.EXCESS_WEEKS）に入る値が
 * 丸めて「16.0 週」になるときだけ小数2桁で出す（TP-BH19-02。16.04 週が「16.0 週」で「16週超」に並んだ）。
 */
export function coverWeeksText(w: N): string {
  if (w == null || !Number.isFinite(w)) return "—";
  const one = w.toFixed(1);
  if (w > 16 && Number(one) <= 16) return `${w.toFixed(2)} 週`;
  return `${one} 週`;
}

/** 数（3桁区切り）。 */
export const num = (n: N): string =>
  n == null || Number.isNaN(n) ? "—" : n.toLocaleString("ja-JP");

/**
 * 作業の月の処理回数（API の monthly_volume）の表示。注記（api の cost.low_volume_note）と同じ出し方
 * （TP-BH18-04。整数に丸めると 0.4 回が「0」、99.6 回が「100」と出て注記と合わなかった）:
 * 0.001 未満は「0.001未満」、1 未満は有効数字2桁、100 未満は小数1桁で切り捨て、100 以上は整数。
 */
export function monthlyVolumeText(v: N): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const strip = (s: string) => (s.includes(".") ? s.replace(/0+$/, "").replace(/\.$/, "") : s);
  if (v > 0 && v < 0.001) return "0.001未満";
  if (v > 0 && v < 1) return strip(v.toFixed(1 - Math.floor(Math.log10(v))));
  if (v < 100) {
    const t = Math.floor(v * 10 + 1e-9) / 10;
    return t.toLocaleString("ja-JP", { maximumFractionDigits: 1 });
  }
  return Math.round(v).toLocaleString("ja-JP");
}

/**
 * 小数 digits 桁で表示した値（toFixed と同じ丸め）を足した合計（TP-BH9-03）。
 * 表の各行を toFixed で出すとき、合計行も同じ値の和にする（丸める前の値を足してから丸めると、
 * 13週とも 1.24 で各行「1.2」なのに合計が「16.1」になり、行を足した 15.6 と合わない）。
 * 有限でない値は 0 として数える。
 */
export const sumShown = (values: readonly (number | null | undefined)[], digits = 1): number => {
  const f = 10 ** digits;
  const units = values.reduce<number>(
    (a, v) => a + (v == null || !Number.isFinite(v) ? 0 : Math.round(Number(v.toFixed(digits)) * f)),
    0,
  );
  return units / f;
};

/**
 * toLocaleString（maximumFractionDigits: digits）で表示した値を足した合計（TP-BH10-01）。
 * 需要予測の数量 qty() は toLocaleString で丸める（1234.15 → 1,234.2）。toFixed は2進数の値で
 * 丸める（1234.15 → 1234.1）ので、sumShown で足すと合計行が各行の和と合わない。表示と同じ丸めで足す。
 * 有限でない値は 0 として数える。
 */
export const sumShownLocale = (
  values: readonly (number | null | undefined)[],
  digits = 1,
): number => {
  const f = 10 ** digits;
  const units = values.reduce<number>((a, v) => {
    if (v == null || !Number.isFinite(v)) return a;
    const shown = Number(v.toLocaleString("en-US", { maximumFractionDigits: digits, useGrouping: false }));
    return a + Math.round(shown * f);
  }, 0);
  return units / f;
};

/**
 * 円（計算に使った値のまま。小数 maxDigits 桁まで、末尾の0は付けない）。帳票の「数量 × 単価」向け
 * （TP-BH9-05）。¥33.33 を ¥33 と出すと、お客様が検算した値が月額と合わない。
 */
export const yenExact = (n: N, maxDigits = 4): string =>
  n == null || Number.isNaN(n)
    ? "—"
    : `¥${n.toLocaleString("ja-JP", { maximumFractionDigits: maxDigits })}`;

/** 時間（小数1桁 + h）。 */
export const hours = (n: N): string =>
  n == null || Number.isNaN(n) ? "—" : `${n.toFixed(1)}h`;

/**
 * 割合を、計算に使った値と同じ精度で出す（帳票向け。TP-BH3-02）。
 * 0.075 → "7.5%"、0.1 → "10%"、0.125 → "12.5%"。小数は maxDigits 桁まで（末尾の0は付けない）。
 * それより細かい値は丸めたことが分かるよう「約」を付ける（0.12345 → "約12.35%"）。
 */
export const pctExact = (n: N, maxDigits = 2): string => {
  if (n == null || Number.isNaN(n)) return "—";
  const v = n * 100;
  const f = 10 ** maxDigits;
  const r = Math.round(v * f) / f;
  const text = `${r.toLocaleString("ja-JP", { maximumFractionDigits: maxDigits, useGrouping: false })}%`;
  return Math.abs(v - r) > 1e-9 ? `約${text}` : text;
};

/**
 * 内訳の各欄を小数 digits 桁で出したとき、欄の和が合計の表示（yen2 と同じ toLocaleString の丸め）と一致するよう
 * 端数を配る（最大剰余法。API の quote.allocate_rounded と同じ考え方。TP-BH12-05）。
 * 例: 時間分 1.6667・上乗せ分 1.6667・資材費 0、合計 3.3334 → 1.67・1.66・0（和 3.33 ＝ 合計 ¥3.33）。
 * 各欄の動きは 1 単位（0.01円）未満。端数は値のある欄（> 0）にだけ配り、どの欄もマイナスにしない。
 * 値か合計のどれかが null・有限でないときは、そのまま返す（直さない）。
 */
export function splitShown(
  values: readonly (number | null | undefined)[],
  total: number | null | undefined,
  digits = 2,
): (number | null | undefined)[] {
  if (total == null || !Number.isFinite(total) || values.some((v) => v == null || !Number.isFinite(v))) {
    return [...values];
  }
  const f = 10 ** digits;
  const vs = values as number[];
  // 合わせる先は「合計/回」の表示（yen2 ＝ toLocaleString）と同じ丸め。toFixed は2進数の値で丸めるので
  // 1.005 を 1.00 にし、表示の ¥1.01 と合わない（TP-BH13-01）
  const target = Math.round(
    Number(total.toLocaleString("en-US", { maximumFractionDigits: digits, useGrouping: false })) * f,
  );
  const raw = vs.map((v) => v * f);
  const base = raw.map((r) => Math.floor(r + 1e-9));
  let rem = target - base.reduce((a, b) => a + b, 0);
  const order = vs.map((_, i) => i).sort((a, b) => raw[b] - base[b] - (raw[a] - base[a]) || a - b);
  const live = order.filter((i) => vs[i] > 0);
  const pool = live.length ? live : order;
  let k = 0;
  while (rem > 0 && pool.length) {
    base[pool[k % pool.length]] += 1;
    rem -= 1;
    k += 1;
  }
  k = 0;
  const rev = [...pool].reverse();
  let guard = 0;
  while (rem < 0 && rev.length && guard < rev.length * 1000) {
    const i = rev[k % rev.length];
    if (base[i] > 0) {
      base[i] -= 1;
      rem += 1;
    }
    k += 1;
    guard += 1;
  }
  return base.map((b) => b / f);
}

/**
 * 見積の結果画面の「1個あたり原価の構成」（作業原価・保管費・配送費）と明細の「金額/個」を、
 * 表示の和が上の表示とそろうように端数を配る（TP-BH14-05。内訳書の allocate_rounded・splitShown と同じ考え方）。
 * - parts: 作業原価・保管費・配送費の表示の和 ＝「1個あたり原価」の表示
 *   作業原価は銭まで四捨五入で固定し、差は保管費・配送費で埋める（内訳書 quote.build_document の shown と
 *   同じ規則。3欄まとめて配ると作業原価にも1銭寄り、同じ見積で画面と内訳書の数字が違った。TP-BH17-03）
 * - lines: 明細の金額/個の表示の和 ＝ 作業原価の表示（明細の和が作業原価と1銭以上違うときは直さない）
 * 値が null・有限でないときは、その組はそのまま返す。
 */
/** 銭まで四捨五入（表示の yen2 と同じ丸め。内訳書の price_to_sen と同じ値）。 */
function toSen(v: number): number {
  return Number(v.toLocaleString("en-US", { maximumFractionDigits: 2, useGrouping: false }));
}

/** 作業原価を銭まで四捨五入で固定し、保管費・配送費で「1個あたり原価」の表示との差を埋める。 */
function shownCostParts(
  parts: readonly (number | null | undefined)[],
  perUnit: number | null | undefined,
): (number | null | undefined)[] {
  const [work, ...rest] = parts;
  if (work == null || !Number.isFinite(work) || perUnit == null || !Number.isFinite(perUnit)) return [...parts];
  if (rest.some((v) => v == null || !Number.isFinite(v))) return [...parts];
  const workS = toSen(work);
  const restS = splitShown(rest, (Math.round(toSen(perUnit) * 100) - Math.round(workS * 100)) / 100);
  return [workS, ...restS];
}

export function quoteShownParts(
  parts: readonly (number | null | undefined)[],
  perUnit: number | null | undefined,
  lines: readonly (number | null | undefined)[],
): { parts: (number | null | undefined)[]; lines: (number | null | undefined)[] } {
  const shownParts = shownCostParts(parts, perUnit);
  const work = shownParts[0];
  const rawWork = parts[0];
  const lineVals = lines.filter((v): v is number => v != null && Number.isFinite(v));
  const lineSum = lineVals.reduce((a, v) => a + v, 0);
  const close =
    lineVals.length === lines.length &&
    lines.length > 0 &&
    rawWork != null &&
    Number.isFinite(rawWork) &&
    Math.abs(lineSum - rawWork) < 0.005;
  const shownLines = close && work != null ? splitShown(lines, work) : [...lines];
  return { parts: shownParts, lines: shownLines };
}
