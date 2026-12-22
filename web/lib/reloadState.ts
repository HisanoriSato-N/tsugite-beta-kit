// 読み直しのある画面の読み込み状態（M4）。
// - 読み直しの途中も、失敗しても、前の結果（data）を消さない（本体が一瞬消えるのを防ぐ）。
// - 読み込みごとに番号（seq）を付け、いちばん新しい読み込みの応答だけを使う。
// 需要予測の品目詳細（保存して計算し直す・サービス率の切り替え）で使う。

export interface ReloadState<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  /** いちばん新しく始めた読み込みの番号。 */
  seq: number;
}

export type ReloadAction<T> =
  | { type: "start"; seq: number }
  | { type: "done"; seq: number; data: T }
  | { type: "fail"; seq: number; error: string };

export function initialLoad<T>(): ReloadState<T> {
  return { data: null, error: null, loading: false, seq: 0 };
}

export function reloadReducer<T>(s: ReloadState<T>, a: ReloadAction<T>): ReloadState<T> {
  if (a.type === "start") return { ...s, loading: true, error: null, seq: a.seq };
  if (a.seq !== s.seq) return s; // 古い読み込みの応答は捨てる
  if (a.type === "done") return { ...s, data: a.data, error: null, loading: false };
  return { ...s, error: a.error, loading: false };
}

/** 読み込み中の文言。最初は「計算中…」、前の結果があるときは「計算し直しています…」。 */
export function loadingText<T>(s: ReloadState<T>): string | null {
  if (!s.loading) return null;
  return s.data == null ? "計算中…" : "計算し直しています…";
}
