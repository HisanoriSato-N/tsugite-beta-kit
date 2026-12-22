// バグ報告 第15回（TP-BH15）の画面側のテスト。docs/TEST_PLAN.md §37。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("TP-BH15-01 選んでいた班が名簿から消えたら、絞り込みは「すべての班」に戻る", async () => {
  const { activeTeamFilter, matchesTeam, rosterTeams } = await import("../lib/learning.ts");
  // 報告の例: 鈴木（班なし）を C班 に移したあと
  const learners = [
    { team: "A班" }, { team: "A班" }, { team: "C班" },
  ];
  const teams = rosterTeams(learners);
  assert.deepEqual(teams.map((t) => t.label), ["A班", "C班"]);
  const f = activeTeamFilter("（班なし）", teams);
  assert.equal(f, "");
  assert.equal(learners.filter((l) => matchesTeam(l.team, f)).length, 3);
  // 残っている班はそのまま
  assert.equal(activeTeamFilter("C班", teams), "C班");
  assert.equal(activeTeamFilter("", teams), "");
  // 画面は消えた班の値のまま絞り込まない（表示と一覧を同じ値で出す）
  const src = read("components/learning/RosterTab.tsx");
  assert.match(src, /activeTeamFilter\(teamFilter, filterTeams\)/);
  assert.match(src, /<TeamSelect value=\{activeFilter\}/);
  assert.match(src, /matchesTeam\(l\.team, activeFilter\)/);
});

test("TP-BH15-02 ［編集］を押すたびに、そのときの値を入力欄に入れ直す", async () => {
  const { learnerEditValues } = await import("../lib/learning.ts");
  assert.deepEqual(
    learnerEditValues({ name: "山田 太郎", team: "B班", code: "E1", email: "taro@example.com" }),
    { name: "山田 太郎", team: "B班", code: "E1", email: "taro@example.com" },
  );
  assert.deepEqual(
    learnerEditValues({ name: "佐藤", team: null, code: null, email: null }),
    { name: "佐藤", team: "", code: "", email: "" },
  );
  const src = read("components/learning/RosterTab.tsx");
  // 最初の表示の値で固定しない
  assert.doesNotMatch(src, /useState\(learner\.name\)/);
  // ［編集］は startEdit（その時の learner の値を入れる）を呼ぶ
  assert.match(src, /function startEdit\(\)[\s\S]*?learnerEditValues\(learner\)[\s\S]*?setEditing\(true\)/);
  assert.match(src, /onClick=\{startEdit\}/);
  assert.doesNotMatch(src, /onClick=\{\(\) => setEditing\(true\)\}/);
});

test("TP-BH15-04 発注単位は 0.001 以上（とても小さい数は保存しない）", async () => {
  const { readParams } = await import("../lib/inputs.ts");
  const base = { onHand: "", lt: "2", lot: "1", price: "", sec: "" };
  for (const lot of ["1e-320", "0.0009", "1e-12"]) {
    const r = readParams({ ...base, lot });
    assert.equal(r.ok, false, lot);
    assert.match(r.error, /0\.001以上/);
  }
  assert.equal(readParams({ ...base, lot: "0.001" }).ok, true);
  assert.equal(readParams({ ...base, lot: "12" }).values.lot_size, 12);
  // 0 や読めない値は従来の文
  assert.match(readParams({ ...base, lot: "0" }).error, /発注単位は0より大きい数/);
});
