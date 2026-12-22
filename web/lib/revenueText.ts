// 売上の「手で入れる」欄の読み取り（日次ダッシュボード）。CSV 取込（api の parse_revenue_rows）と同じ読み方。

export interface RevenueTextRow {
  date: string;
  amount_jpy: number;
}

export interface RevenueTextError {
  line: number;
  reason: string;
}

export interface RevenueTextResult {
  rows: RevenueTextRow[];
  errors: RevenueTextError[];
}

const YMD = /^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?$/;

function validIso(y: number, m: number, d: number): string | null {
  if (m < 1 || m > 12 || d < 1 || d > 31) return null;
  const dt = new Date(Date.UTC(y, m - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== m - 1 || dt.getUTCDate() !== d) return null;
  return `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

/** '2026-07-16'・'2026/7/16'・'2026年7月16日'・'20260716' を 'YYYY-MM-DD' にする。読めなければ null。 */
export function parseRevenueDate(raw: string): string | null {
  const s = raw.normalize("NFKC").trim();
  const m = YMD.exec(s);
  if (m) return validIso(Number(m[1]), Number(m[2]), Number(m[3]));
  if (/^\d{8}$/.test(s)) return validIso(Number(s.slice(0, 4)), Number(s.slice(4, 6)), Number(s.slice(6, 8)));
  return null;
}

/** '50,000'・'¥50000'・'50000円'・全角数字を数にする。空欄・読めない値は null（0 にしない）。 */
export function parseRevenueAmount(raw: string): number | null {
  const s = raw.normalize("NFKC").replace(/[,¥\\円\s]/g, "");
  if (!/^\d+(\.\d+)?$/.test(s)) return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

/**
 * 1行に「日付,売上金額」。区切りはタブ（Excel から貼り付け）か、最初のカンマ。
 * 最初のカンマより後ろは全部金額として読む（「2026-07-16,50,000」は 50,000円。TP-BH7-03）。
 * 空行は飛ばす。読めない行は errors に行番号（1行目から）と理由を入れる（保存はしない）。
 */
export function parseRevenueText(text: string): RevenueTextResult {
  const rows: RevenueTextRow[] = [];
  const errors: RevenueTextError[] = [];
  text.split(/\r?\n/).forEach((rawLine, i) => {
    const line = rawLine.trim();
    if (!line) return;
    const n = i + 1;
    let datePart: string;
    let amountPart: string;
    if (line.includes("\t")) {
      const cells = line.split("\t").map((c) => c.trim());
      datePart = cells[0];
      amountPart = cells.slice(1).find((c) => c !== "") ?? "";
    } else {
      const k = line.indexOf(",");
      datePart = k < 0 ? line : line.slice(0, k);
      amountPart = k < 0 ? "" : line.slice(k + 1);
    }
    const date = parseRevenueDate(datePart);
    if (!date) {
      errors.push({ line: n, reason: `日付が読めません（${datePart.trim() || "空"}）` });
      return;
    }
    if (!amountPart.trim()) {
      errors.push({ line: n, reason: "金額が入っていません" });
      return;
    }
    const amount = parseRevenueAmount(amountPart);
    if (amount == null) {
      errors.push({ line: n, reason: `金額が数字ではありません（${amountPart.trim()}）` });
      return;
    }
    rows.push({ date, amount_jpy: amount });
  });
  return { rows, errors };
}

/** 保存できないときの知らせ。保存してよいときは null。 */
export function revenueTextProblem(res: RevenueTextResult): string | null {
  if (res.errors.length > 0) {
    const head = res.errors
      .slice(0, 5)
      .map((e) => `${e.line}行目：${e.reason}`)
      .join("／");
    const more = res.errors.length > 5 ? `／ほか ${res.errors.length - 5} 行` : "";
    return `読めない行があるので保存していません。${head}${more}`;
  }
  if (res.rows.length === 0) return "読める行がありません（例 2026-07-16,50000）";
  return null;
}
