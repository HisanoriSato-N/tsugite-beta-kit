// 文書からマニュアルの、送る前の確かめ。サーバー（api/app/routers/documents.py）でも同じ確かめをする。
// ほかのモジュールを読み込まない（node --test から直接試せるように）。

export const DOC_ACCEPT = ".pdf,.docx,.xlsx,.pptx";
export const DOC_MAX_BYTES = 30 * 1024 * 1024;
/** 画像だけのページ（スキャン）から文字を読み取るのは、このページ数まで（worker の OCR_MAX_PAGES と同じ） */
export const OCR_MAX_PAGES = 30;

/** 送る前に分かる問題を、分かる言葉で返す（問題が無ければ null）。サーバーでも同じ確かめをする。 */
export function precheckDocument(file: { name: string; size: number }): string | null {
  const ext = (file.name.split(".").pop() || "").toLowerCase();
  const old: Record<string, string> = { doc: "Word", xls: "Excel", ppt: "PowerPoint" };
  if (old[ext]) {
    return `古い形式の${old[ext]}（.${ext}）は読めません。${old[ext]}で開き、「名前を付けて保存」で .${ext}x の形にしてからお試しください。`;
  }
  if (!["pdf", "docx", "xlsx", "pptx"].includes(ext)) {
    return "読める形式は PDF・Word（.docx）・Excel（.xlsx）・PowerPoint（.pptx）です。";
  }
  if (file.size === 0) return "ファイルが空です。";
  if (file.size > DOC_MAX_BYTES) {
    return `ファイルが大きすぎます（${(file.size / 1024 / 1024).toFixed(1)}MB）。30MB までにしてください（ページを分けると読めます）。`;
  }
  return null;
}

