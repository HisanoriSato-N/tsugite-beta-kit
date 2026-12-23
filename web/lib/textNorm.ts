// 検索用の表記ゆれ正規化（横断検索）。api/app/text_norm.py と同じ規則。
// 1) NFKC（半角カナ→全角、全角英数→半角） 2) 英字は小文字 3) カナの後ろのハイフン類→「ー」
// 4) カタカナ→ひらがな 5) 空白・中黒を1つの空白に。
// 例：「ﾃｰﾌﾟ」「てーぷ」「テープ」→ すべて「てーぷ」。

const DASH_AFTER_KANA = /(?<=[ぁ-ゖァ-ヺ])[-‐‑‒–—―−～〜]/g;
const SPACES = /[\s　・]+/g;

export function kataToHira(text: string): string {
  let out = "";
  for (const ch of text) {
    const c = ch.codePointAt(0) ?? 0;
    out += c >= 0x30a1 && c <= 0x30f6 ? String.fromCodePoint(c - 0x60) : ch;
  }
  return out;
}

export function normalize(text: string | null | undefined): string {
  if (!text) return "";
  let s = String(text).normalize("NFKC").toLowerCase();
  s = s.replace(DASH_AFTER_KANA, "ー");
  s = kataToHira(s);
  return s.replace(SPACES, " ").trim();
}

/** 検索語を空白で区切った語（すべての語を含むものだけ当てる＝AND）。 */
export function tokens(query: string | null | undefined): string[] {
  return normalize(query).split(" ").filter(Boolean);
}

/** 正規化した本文に語が含まれるか（AND）。 */
export function matchesAll(normText: string, toks: string[]): boolean {
  return toks.every((t) => normText.includes(t));
}
