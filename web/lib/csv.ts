// ブラウザで作る CSV の1セル（Excel で開いても数式として実行されない形。TP-BH15-12）。

// 先頭がこれらの文字だと、Excel・Google スプレッドシートが数式として読む（CSV インジェクション）。
const FORMULA_START = /^[=+\-@\t\r]/;

function quote(s: string): string {
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

/**
 * 1セルを CSV 用に書く。数はそのまま（負の数も数として残す）。文字で先頭が = + - @ タブ CR なら
 * 先頭に「'」を付けて文字として書く。「"」「,」改行を含むときは引用符で囲む。
 */
export function csvCell(v: string | number | null | undefined): string {
  if (v == null) return "";
  if (typeof v === "number") return Number.isFinite(v) ? String(v) : "";
  const s = String(v);
  return quote(FORMULA_START.test(s) ? `'${s}` : s);
}

/**
 * 商品コードなど、文字として残したい列。数字だけの値は ="00123" の形にして、先頭の 0 が消えたり
 * 13桁の JAN が 4.90123E+12 になったりしないようにする。それ以外は csvCell と同じ。
 */
export function csvTextCell(v: string | number | null | undefined): string {
  if (v == null) return "";
  const s = String(v);
  if (/^\d+$/.test(s)) return quote(`="${s}"`);
  return csvCell(s);
}
