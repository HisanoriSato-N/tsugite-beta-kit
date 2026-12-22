// 受講管理の画面で使う小さな計算（純粋関数。node --test で直接読む）。

/** 班が空の人の表示名（API の learning.team_label と同じ）。 */
export const NO_TEAM_LABEL = "（班なし）";

/** 班の表示名（前後の空白を取り、空なら「（班なし）」）。 */
export function teamLabel(team: string | null | undefined): string {
  const t = (team ?? "").trim();
  return t ? t : NO_TEAM_LABEL;
}

/**
 * 名簿の一覧から班の選択肢を作る（休止中の人も数える）。
 * GET /teams は在籍中の人だけで数えるため、全員が休止中の班が選択肢から消え、
 * 名簿でその班に絞り込めなかった（TP-BH4-03）。並びは班名順、「（班なし）」は最後。
 */
export function rosterTeams(
  learners: { team: string | null }[],
): { team: string | null; label: string; learners: number }[] {
  const counts = new Map<string, number>();
  for (const l of learners) {
    const key = (l.team ?? "").trim();
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  const keys = [...counts.keys()].sort((a, b) => {
    if (!a) return 1;
    if (!b) return -1;
    return a < b ? -1 : a > b ? 1 : 0;
  });
  return keys.map((k) => ({ team: k || null, label: teamLabel(k), learners: counts.get(k) ?? 0 }));
}

/**
 * 絞り込みに使う班。選んでいた班が名簿から消えたら（最後の1人を別の班へ移した・消したなど）、
 * 「すべての班」（''）に戻す。select は選択肢にない値を「すべての班」と出すのに、一覧は消えた班で
 * 絞り込んで0行のままになり、もう一度「すべての班」を選んでも戻らなかった（TP-BH15-01）。
 */
export function activeTeamFilter(filter: string, teams: { label: string }[]): string {
  if (!filter) return "";
  return teams.some((t) => t.label === filter) ? filter : "";
}

/** 名簿の［編集］欄に入れる値（押したときの learner の値。null は空欄。TP-BH15-02）。 */
export function learnerEditValues(l: {
  name: string;
  team: string | null;
  code: string | null;
  email: string | null;
}): { name: string; team: string; code: string; email: string } {
  return { name: l.name, team: l.team ?? "", code: l.code ?? "", email: l.email ?? "" };
}

/** 名簿の行が、班の絞り込み（選択肢の label。空は全員）に入るか。 */
export function matchesTeam(team: string | null, filter: string): boolean {
  if (!filter) return true;
  return teamLabel(team) === filter;
}

/**
 * 催促タブで「まだ修了していない人」が0人のときの文言（TP-BH4-02）。
 * 割り当てが1件もない・在籍中の人への割り当てがない、のに「全員が修了」と出さない。
 * 「全員が修了」は、在籍中の人への割り当てが1件以上あるときだけ。
 */
export function pendingEmptyMessage(opts: {
  overdueOnly: boolean;
  assigned: number;
  activeAssigned: number;
}): string {
  if (opts.assigned === 0) return "まだ割り当てがありません。「割当」タブで割り当ててください。";
  if (opts.activeAssigned === 0) return "割り当てのある人は全員「休止」中です。催促する人はいません。";
  if (opts.overdueOnly) return "期限切れの人はいません。";
  return "全員が修了しています。催促は不要です。";
}

/**
 * 進み具合の「全体 修了 / 割当」（TP-BH12-02）。
 * /summary の assigned は割当の件数（1人×1マニュアルで1件）。マニュアルを1本に絞らないときは、
 * 同じ人を何回も数えるので「人」と書かず「件」にする。1本に絞ったときは1人1件なので「人」。
 */
export function progressTotalText(completed: number, assigned: number, singleManual: boolean): string {
  return `${completed} / ${assigned}${singleManual ? "人" : "件"}`;
}

/**
 * 催促の「まだ修了していない人（…）」の数（TP-BH12-02）。人数は受講者の重なりを除いて数える。
 * 1人に複数のマニュアルが残っているときは、件数も並べる（例「3人・6件」）。
 */
export function pendingCountText(rows: readonly { learner_id: string }[]): string {
  const people = new Set(rows.map((r) => r.learner_id)).size;
  return people === rows.length ? `${people}人` : `${people}人・${rows.length}件`;
}

/**
 * 割当の「1人ずつ選ぶ」に並べる人（TP-BH17-02）。在籍中の人を先に、休止中の人はあとに並べ、
 * paused で印をつける。休止の人は班・全員の割当から外すが、個人を直接選んだ割当はできる（設計書 W3）。
 */
export function assignableLearners<T extends { active: boolean }>(learners: readonly T[]): (T & { paused: boolean })[] {
  return [
    ...learners.filter((l) => l.active).map((l) => ({ ...l, paused: false })),
    ...learners.filter((l) => !l.active).map((l) => ({ ...l, paused: true })),
  ];
}

/** 割当で人を選べないとき・班と全員が使えないときの案内。在籍中の人がいれば null。 */
export function assignEmptyText(learners: readonly { active: boolean }[]): string | null {
  if (learners.length === 0) return "名簿に人がいません。「名簿」タブで先に登録してください。";
  if (!learners.some((l) => l.active)) {
    return "在籍中の人がいません（休止中の人は「1人ずつ選ぶ」で選べます）。";
  }
  return null;
}
