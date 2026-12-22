// W6: 標準時間まわりの表示ラベル・入力の読み取り（画面共通）。

import type { Strain } from "@/lib/types";

/**
 * 見積で使う作業コードの候補。api/app/engines/quote.py の STANDARD_ACTIVITIES と同じ 8 件。
 * 見積は「コード」で作業を探すので、コードを変えると見積に使われなくなる点に注意。
 */
export const STANDARD_CODES: { code: string; label: string }[] = [
  { code: "PICK-PALLET", label: "パレットピッキング" },
  { code: "PICK-CASE", label: "ケースピッキング" },
  { code: "PICK-PIECE", label: "バラピッキング" },
  { code: "SPLIT", label: "小分け（端数化）" },
  { code: "WRAP", label: "ラッピング" },
  { code: "INSERT", label: "封入" },
  { code: "INSPECT", label: "検品" },
  { code: "PACK", label: "梱包" },
];

export const STRAIN_LABEL: Record<Strain, string> = {
  light: "軽作業（余裕16%）",
  normal: "中作業（余裕20%）",
  heavy: "重量物（余裕28%）",
  cold: "冷凍庫内（余裕30%）",
};

/**
 * 「21, 19.5, 22, 20」のような入力を秒の配列にする。区切りはカンマ・読点・空白・改行。
 * 数でない・0 以下の値は bad に入れて返す（画面で知らせる）。
 */
export function parseSeconds(text: string): { values: number[]; bad: string[] } {
  const values: number[] = [];
  const bad: string[] = [];
  // 全角数字（日本語入力のまま打った「２１、１９．５」）も半角に直して読む（TP-BH16-07。
  // 速さの補正の欄・lib/inputs.ts の toHalfWidth と同じ NFKC）
  for (const raw of text.normalize("NFKC").split(/[\s,、，]+/)) {
    const t = raw.trim();
    if (!t) continue;
    const n = Number(t);
    if (Number.isFinite(n) && n > 0) values.push(n);
    else bad.push(t);
  }
  return { values, bad };
}
