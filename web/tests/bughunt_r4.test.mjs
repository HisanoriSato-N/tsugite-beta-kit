// バグ報告 第4回（TP-BH4）の画面側の再現テスト。docs/TEST_PLAN.md §17。
// 実行: npm test（node --test。追加の依存なし。lib/*.ts は Node の型除去で直接読む）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

// TP-BH4-02: 割り当てが0件（または全員休止）なのに「全員が修了」と出さない
test("TP-BH4-02 割り当てがないときに「全員が修了」と出さない", async () => {
  const { pendingEmptyMessage } = await import("../lib/learning.ts");
  assert.match(pendingEmptyMessage({ overdueOnly: false, assigned: 0, activeAssigned: 0 }), /まだ割り当てがありません/);
  assert.match(pendingEmptyMessage({ overdueOnly: true, assigned: 0, activeAssigned: 0 }), /まだ割り当てがありません/);
  assert.match(pendingEmptyMessage({ overdueOnly: false, assigned: 2, activeAssigned: 0 }), /休止/);
  assert.equal(pendingEmptyMessage({ overdueOnly: true, assigned: 2, activeAssigned: 2 }), "期限切れの人はいません。");
  assert.equal(
    pendingEmptyMessage({ overdueOnly: false, assigned: 2, activeAssigned: 2 }),
    "全員が修了しています。催促は不要です。",
  );
  const tab = read("components/learning/ReminderTab.tsx");
  assert.match(tab, /pendingEmptyMessage\(/);
  assert.match(tab, /listAssignments\(/);
  assert.doesNotMatch(tab, /"全員が修了しています。催促は不要です。"/);
});

// TP-BH4-03: 名簿の班の絞り込みに、全員が休止中の班と「（班なし）」も出す
test("TP-BH4-03 名簿の絞り込みに休止中の人だけの班も出す", async () => {
  const { rosterTeams, matchesTeam } = await import("../lib/learning.ts");
  const learners = [
    { team: "B班", active: false },
    { team: "B班", active: false },
    { team: null, active: false },
    { team: " A班 ", active: true },
  ];
  assert.deepEqual(
    rosterTeams(learners).map((t) => [t.label, t.learners]),
    [["A班", 1], ["B班", 2], ["（班なし）", 1]],
  );
  assert.equal(learners.filter((l) => matchesTeam(l.team, "B班")).length, 2);
  assert.equal(learners.filter((l) => matchesTeam(l.team, "（班なし）")).length, 1);
  assert.equal(learners.filter((l) => matchesTeam(l.team, "A班")).length, 1);
  assert.equal(learners.filter((l) => matchesTeam(l.team, "")).length, 4);
  const tab = read("components/learning/RosterTab.tsx");
  assert.match(tab, /rosterTeams\(learners\)/);
  assert.match(tab, /teams=\{filterTeams\}/);
});
