// ops のセンター一覧の見え方（layout で使う。node --test で直接読めるよう依存なし）。
/** センター一覧の見え方。初回画面（empty）は一覧の取得に成功して0件のときだけ（TP-BH6-02）。 */
export type CenterListView = "loading" | "failed" | "empty" | "ready";

export function centerListView(s: { loading: boolean; loadFailed: boolean; count: number }): CenterListView {
  if (s.count > 0) return "ready";
  if (s.loading) return "loading";
  return s.loadFailed ? "failed" : "empty";
}

/**
 * サンプルのボタンの文言（準備状況の欄・ABC・需要予測の空の画面）。サンプルのセンターがすでにあり、
 * 今選んでいるのが別のセンターなら、押すとサンプルのセンターへ切り替わる（seed は選んでいるセンターに
 * 入れない）ので、そう分かる文言にする（TP-BH19-03）。
 */
export function sampleButtonLabel(
  centers: readonly { id: string; is_demo?: boolean }[],
  centerId: string,
): string {
  const demo = centers.find((c) => c.is_demo);
  return demo && demo.id !== centerId ? "サンプルのセンターに切り替える" : "サンプルデータを入れる";
}

/**
 * いま選んでいるセンターの準備状況だけを返す。前のセンターの応答が後から届いても、
 * center_id が違えば使わない（TP-BH20-02）。
 */
export function readinessFor<T extends { center_id: string }>(readiness: T | null, centerId: string): T | null {
  return readiness && centerId && readiness.center_id === centerId ? readiness : null;
}
