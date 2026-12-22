// 作業コードの重なり（TP-BH8-01）。
// 見積と WMS 原価は、同じコードの作業が複数あると「先に作った作業」だけを使う
// （api/app/routers/ops_shared.py の cost_context の by_code）。あとから足した作業は使われない。
// そのため、使用中のコードを付けるときは「置き換える」か「付けない」を選んでもらう。
import type { Activity } from "./types";

type CodeRow = Pick<Activity, "id" | "code" | "name" | "created_at">;

/** そのコードを今使っている、ほかの作業（なければ null）。自分（selfId）は除く。 */
export function codeOwner<T extends CodeRow>(code: string, activities: T[], selfId?: string): T | null {
  const c = code.trim();
  if (!c) return null;
  return activities.find((a) => a.id !== selfId && a.code === c) ?? null;
}

/** 同じコードの作業が先にあり、見積に使われていない作業なら、その先の作業を返す。 */
export function shadowedBy<T extends CodeRow>(activity: T, activities: T[]): T | null {
  if (!activity.code) return null;
  const same = activities
    .filter((a) => a.code === activity.code)
    .sort((x, y) => (x.created_at < y.created_at ? -1 : x.created_at > y.created_at ? 1 : 0));
  return same.length > 1 && same[0].id !== activity.id ? same[0] : null;
}

/** 使用中のコードを選んだときの知らせ（画面の文言）。 */
export function codeTakenMessage(code: string, owner: { name: string }): string {
  return `${code} はもう『${owner.name}』で登録があります。見積に使うのは1つだけです。置き換えますか？`;
}

// --------------------------------------------------------------------------
// 修正 O2: 同じセンターで同じコードの作業は作れない（API は作成・コード変更で 409）。
// --------------------------------------------------------------------------

/** 「作業追加」で使用中のコードを選んだときの知らせ（押せなくする）。 */
export function codeInUseMessage(code: string, owner: { name: string }): string {
  return `${code} はもう『${owner.name}』で使っています。同じコードは足せません。別のコードにするか、一覧の［編集］で直してください。`;
}

/** API の 409（使用中のコード）なら、そのまま読める理由の文。それ以外は null。 */
export function conflictText(e: unknown): string | null {
  if (!(e instanceof Error)) return null;
  const err = e as Error & { status?: unknown; body?: unknown };
  if (err.status !== 409) return null;
  const detail = (err.body as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  return err.message.replace(/^API 409:\s*/, "");
}

/** 既存の重複（O2 より前に作られたもの）の一覧の警告。重複でなければ null。 */
export function duplicateWarning(a: { code_duplicate?: boolean; code_warning?: string | null }): string | null {
  if (!a.code_duplicate) return null;
  return a.code_warning || "コード重複：同じコードの作業がほかにあります。";
}
