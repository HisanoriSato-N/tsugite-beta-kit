// 入力欄の値の読み取り（画面共通）。空欄・数字でない値は null（0 にしない）。
// 全角の数字・小数点（日本語入力のまま打った「１２」「０．５」）は半角に直してから読む（TP-BH7-05・14）。

/** 全角の英数字・記号を半角にする（NFKC）。前後の空白も除く。 */
export function toHalfWidth(raw: string): string {
  return raw.normalize("NFKC").trim();
}

/**
 * 0以上の整数（円など）を読む。空欄・空白だけ・数字でない・小数・マイナスは null。
 * Number("") は 0 になるため、空欄のまま保存すると 0円で保存されてしまう（TP-BH3-01）。
 * 0 は、明示的に「0」と入れたときだけ通す。
 */
export function parseNonNegInt(raw: string): number | null {
  const s = toHalfWidth(raw);
  if (!/^\d+$/.test(s)) return null;
  const n = Number(s);
  return Number.isSafeInteger(n) ? n : null;
}

/**
 * 0以上の数（小数も可）を読む。空欄・空白だけ・数字でない・マイナス・Infinity は null。
 * type="number" の欄は途中の値（「1e」など）でも value が "" になり、Number("") は 0 になる。
 * そのまま保存すると正味時間0秒・I/O距離0の棚として保存されてしまう（TP-BH6-09・10）。
 * 0 は、明示的に「0」と入れたときだけ通す。
 */
export function parseNonNegNumber(raw: string): number | null {
  const s = toHalfWidth(raw);
  if (!/^(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/.test(s)) return null;
  const n = Number(s);
  return Number.isFinite(n) && n >= 0 ? n : null;
}

/**
 * 費目の金額（円）を読む。空欄・読めない値（type=number の欄では途中の値も ""）は保存しない。
 * 0円になるのは「0」と入れたときだけ（TP-BH16-06。TP-BH3-01 と同じ考え方）。
 */
export function readPoolAmount(raw: string): { ok: true; value: number } | { ok: false; error: string } {
  const n = parseNonNegNumber(raw);
  if (n == null) return { ok: false, error: "金額を入れてください（0以上の数。0円なら「0」）" };
  return { ok: true, value: n };
}

/** 空欄なら「入れていない」（blank）、0以上の数ならその数、それ以外は読めない（invalid）。 */
export function parseOptionalNonNegNumber(
  raw: string,
): { kind: "blank" } | { kind: "value"; value: number } | { kind: "invalid" } {
  if (toHalfWidth(raw) === "") return { kind: "blank" };
  const n = parseNonNegNumber(raw);
  return n == null ? { kind: "invalid" } : { kind: "value", value: n };
}

/**
 * 品目の容積の欄を読む（TP-BH17-07）。空欄なら null（登録を消す）、0 より大きい数ならその数。
 * 読めない値（打ちかけの「0.05e」など）・0 以下は保存せずに知らせる。全角数字は半角に直して読む。
 */
export function readItemVolume(
  code: string,
  raw: string,
): { ok: true; value: number | null } | { ok: false; error: string } {
  const r = parseOptionalNonNegNumber(raw);
  if (r.kind === "blank") return { ok: true, value: null };
  if (r.kind === "value" && r.value > 0) return { ok: true, value: r.value };
  return { ok: false, error: `${code} の容積は 0 より大きい数字で入れてください。` };
}

/**
 * 作業の「振り分けの数値」の欄を読む（TP-BH17-08）。空欄の項目は入れない（未入力）。
 * 読めない値・マイナスは保存せずに知らせる（drivers は丸ごと置き換えなので、黙って飛ばすと登録済みの値が消える）。
 */
export function readDrivers<K extends string>(
  fields: readonly { key: K; label: string }[],
  draft: Readonly<Record<K, string>>,
): { ok: true; drivers: Partial<Record<K, number>> } | { ok: false; error: string } {
  const drivers: Partial<Record<K, number>> = {};
  for (const f of fields) {
    const r = parseOptionalNonNegNumber(draft[f.key] ?? "");
    if (r.kind === "blank") continue;
    if (r.kind === "invalid") return { ok: false, error: `${f.label}は0以上の数で入力してください` };
    drivers[f.key] = r.value;
  }
  return { ok: true, drivers };
}

// --- 需要予測の品目設定（在庫・発注の設定。forecast/items/[code]）
// 保存する値を読む。空欄・読めない値（全角は半角に直してから読む）を黙って 0・1・null にしない（TP-BH7-05・14）。
/** 発注単位の下限（API の schemas_forecast.LOT_SIZE_MIN と同じ）。 */
export const LOT_SIZE_MIN = 0.001;
export type ParamsInput = { onHand: string; lt: string; lot: string; price: string; sec: string };
export type ParamsValues = {
  on_hand: number | null;
  lead_time_weeks: number;
  lot_size: number;
  unit_price_jpy: number | null;
  sec_per_unit: number | null;
};

export function readParams(v: ParamsInput): { ok: true; values: ParamsValues } | { ok: false; error: string } {
  const lt = parseNonNegInt(v.lt);
  if (lt == null) return { ok: false, error: "リードタイムは0以上の整数（週）で入れてください。" };
  if (lt > 52) return { ok: false, error: "リードタイムは52週までで入れてください。" };
  const lot = parseNonNegNumber(v.lot);
  if (lot == null || lot <= 0) return { ok: false, error: "発注単位は0より大きい数で入れてください。" };
  // とても小さい数（1e-320 など）は予測の計算が無限大になる（TP-BH15-04。API の下限と同じ）
  if (lot < LOT_SIZE_MIN) return { ok: false, error: "発注単位は0.001以上で入れてください。" };
  const onHand = parseOptionalNonNegNumber(v.onHand);
  if (onHand.kind === "invalid") {
    return { ok: false, error: "手持ち在庫は0以上の数で入れてください（空欄なら在庫CSVの最新値を使います）。" };
  }
  const price = parseOptionalNonNegNumber(v.price);
  if (price.kind === "invalid") return { ok: false, error: "単価は0以上の数で入れてください（空欄でも保存できます）。" };
  const sec = parseOptionalNonNegNumber(v.sec);
  if (sec.kind === "invalid") {
    return { ok: false, error: "1個あたりの作業秒は0以上の数で入れてください（空欄なら自動）。" };
  }
  return {
    ok: true,
    values: {
      on_hand: onHand.kind === "value" ? onHand.value : null,
      lead_time_weeks: lt,
      lot_size: lot,
      unit_price_jpy: price.kind === "value" ? price.value : null,
      sec_per_unit: sec.kind === "value" ? sec.value : null,
    },
  };
}


/**
 * 割合（0.1725）を入力欄の % 表記（"17.25"）にする。保存してある値と同じ桁で出し、丸めない
 * （小数1桁に丸めて出すと、名前だけ直しても 17.25% が 17.3% で保存され、標準時間が黙って変わる。
 * TP-BH10-05）。壊れた値・null は空欄。
 */
export function pctInputText(p: number | null | undefined): string {
  if (p == null || !Number.isFinite(p)) return "";
  return String(Number((p * 100).toPrecision(12)));
}

/**
 * 割合の欄から送る値。欄を最初の表示（initialText）から変えていなければ保存してある値（stored）を
 * そのまま返す（丸め・小数の誤差で値を変えない）。変えたら 入力 ÷ 100。読めなければ null。
 */
export function pctFromInput(
  text: string,
  initialText: string,
  stored: number | null | undefined,
): number | null {
  if (text === initialText && stored != null && Number.isFinite(stored)) return stored;
  const n = parseNonNegNumber(text);
  return n == null ? null : n / 100;
}

/**
 * 数の欄（0以上）の値と、最初の表示（initialText）から変えたか。欄を変えていなければ保存してある値
 * （stored）を返し、changed=false（送らない判断に使う）。変えたら読んだ値（読めなければ null）。
 * 標準時間を直接入れた作業（正味時間 0）で名前だけ直したときに、正味時間を送って標準時間が
 * 0 秒で出し直されないようにする（TP-BH11-04）。保存値が壊れている（null）ときは入れた値を送る。
 */
export function numFromInput(
  text: string,
  initialText: string,
  stored: number | null | undefined,
): { changed: boolean; value: number | null } {
  if (text === initialText && stored != null && Number.isFinite(stored)) {
    return { changed: false, value: stored };
  }
  return { changed: true, value: parseNonNegNumber(text) };
}
