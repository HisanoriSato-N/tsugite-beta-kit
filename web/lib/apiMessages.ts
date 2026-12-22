// API のエラー本文を、画面に出せる日本語の文に直す（TP-BH2-02・TP-BH2-01）。
// 型の注釈だけを使う（Node の型除去で直接読めるようにする。tests/bughunt_r2.test.mjs）。

interface ValidationItem {
  loc?: unknown;
  msg?: unknown;
  type?: unknown;
  ctx?: { max_length?: unknown } | null;
}

// 文字の欄の項目名（英語の項目名を画面に出さない。TP-BH5-02）
const TEXT_FIELD_LABELS: Record<string, string> = {
  client_name: "荷主名",
  customer: "顧客名",
  name: "名前",
  title: "題名",
  note: "メモ",
};

/** 文字数の 422（string_too_long）を「荷主名は100文字までにしてください」の形にする。違えば null。 */
function textTooLongMessage(items: unknown[]): string | null {
  const parts: string[] = [];
  for (const d of items) {
    const it = d as ValidationItem | null;
    if (!it || it.type !== "string_too_long") return null;
    const loc = Array.isArray(it.loc) ? it.loc : [];
    const last = loc.length > 0 ? String(loc[loc.length - 1]) : "";
    const label = TEXT_FIELD_LABELS[last] ?? "入力";
    const max = typeof it.ctx?.max_length === "number" ? it.ctx.max_length : null;
    parts.push(max != null ? `${label}は${max}文字までにしてください` : `${label}の文字が多すぎます`);
  }
  return parts.length > 0 ? Array.from(new Set(parts)).join("。") : null;
}

// 数の入力チェック（pydantic v2 の type）。これだけ「範囲の外です。数字を確かめてください」と出す（TP-BH14-01）
const NUMBER_ERROR_TYPES = new Set([
  "greater_than", "greater_than_equal", "less_than", "less_than_equal", "multiple_of",
  "finite_number", "int_parsing", "int_type", "int_from_float", "float_parsing", "float_type",
  "decimal_parsing", "decimal_type", "decimal_max_digits", "decimal_max_places",
]);

/** value_error（field_validator の ValueError）の日本語の理由。頭の「Value error, 」を外す。違えば null。 */
function valueErrorMessage(it: ValidationItem | null): string | null {
  if (!it || it.type !== "value_error" || typeof it.msg !== "string") return null;
  const msg = it.msg.replace(/^Value error,\s*/, "").trim();
  return msg || null;
}

/** FastAPI の detail（文字列・入力チェックの配列・その他）を読める文に直す。 */
export function formatApiDetail(detail: unknown, fallback: string): string {
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail)) {
    const tooLong = textTooLongMessage(detail);
    if (tooLong) return tooLong;
    // API が日本語で返した理由（value_error）はそのまま出す。英語の項目名は出さない（TP-BH14-01・08）
    const reasons: string[] = [];
    const numberFields: string[] = [];
    let other = false;
    for (const d of detail) {
      const it = d as ValidationItem | null;
      const reason = valueErrorMessage(it);
      if (reason) {
        reasons.push(reason);
        continue;
      }
      if (it && typeof it.type === "string" && NUMBER_ERROR_TYPES.has(it.type)) {
        const loc = it.loc;
        const last = Array.isArray(loc) && loc.length > 0 ? loc[loc.length - 1] : "";
        if (typeof last === "string" || typeof last === "number") numberFields.push(String(last));
        continue;
      }
      other = true;
    }
    const parts: string[] = Array.from(new Set(reasons));
    const uniq = Array.from(new Set(numberFields.filter((s) => s !== "")));
    if (uniq.length > 0) {
      // 数の欄は従来どおり項目名をつけて知らせる（TP-BH2-02）
      parts.push(`入力の値が範囲の外です。数字を確かめてください（項目: ${uniq.join("、")}）`);
    } else if (numberFields.length > 0) {
      parts.push("入力の値が範囲の外です。数字を確かめてください");
    }
    if (other && parts.length === 0) parts.push("入力の値を確かめてください");
    return parts.length > 0 ? parts.join("。") : "入力の値を確かめてください";
  }
  if (detail != null && typeof detail === "object") {
    const msg = (detail as ValidationItem).msg;
    if (typeof msg === "string" && msg) return msg;
  }
  return fallback;
}

/**
 * 需要予測の「期間が8週より短い」エラーから、API が数えた週数で案内を作る。
 * 途中までの最終週は API が外して数えるので、準備状況の週数とは違うことがある。
 * 当てはまらなければ null。
 */
export function shortHistoryText(error: string): string | null {
  if (!error.includes("8週より短い")) return null;
  const now = /いま\s*(\d+)\s*週/.exec(error);
  const more = /あと\s*(\d+)\s*週/.exec(error);
  if (!now) return "出荷データが8週分そろうと予測できます。";
  const n = Number(now[1]);
  const m = more ? Number(more[1]) : Math.max(1, 8 - n);
  return `あと ${m} 週分の出荷データがあると予測できます（いま ${n} 週。途中までの最後の週は数えません）。`;
}
