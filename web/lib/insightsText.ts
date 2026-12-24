// 検索の記録の画面の小さな決まり。import を持たない（node --test で直接読む）。

/** 探された言葉・質問から、作るマニュアルの題名の案を作る（「？」や「は」で終わる問いの形を外す）。 */
export function titleFromQuery(q: string): string {
  let t = (q || "").replace(/\s+/g, " ").trim();
  t = t.replace(/[?？!！。、\s]+$/u, "");
  t = t.replace(/(はどう(すれば|やって)?(いい|よい)?(ですか|の)?|はどこ|はなに|は何|って何|とは|は)$/u, "");
  return t.slice(0, 60).trim();
}

/** 「このマニュアルを作る」の行き先（撮って作る・文書から作る）。題名を入れた状態で開く。 */
export function createLinks(q: string): { video: string; document: string; title: string } {
  const title = titleFromQuery(q);
  const p = `?title=${encodeURIComponent(title)}&from=insights`;
  return { video: `/upload${p}`, document: `/import${p}`, title };
}

/** URL の ?title= を、作る画面の題名の欄の初めの値にする（長すぎ・空は使わない）。 */
export function titleParam(search: string): string {
  try {
    const v = new URLSearchParams(search).get("title");
    return v ? v.trim().slice(0, 120) : "";
  } catch {
    return "";
  }
}

/** 0件だった割合（%・小数なし）。検索が無ければ null。 */
export function zeroRate(total: number, zero: number): number | null {
  if (!total || total <= 0) return null;
  return Math.round((Math.max(0, zero) / total) * 100);
}

export const INSIGHT_DAYS = [7, 30, 90] as const;
