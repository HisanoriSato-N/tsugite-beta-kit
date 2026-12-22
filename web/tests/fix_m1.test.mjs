// M1（基準の回数が少ないと単価が高く出る）の画面側のテスト。docs/TEST_PLAN.md §22。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("M1 型: 見積の注意（notes）と作業ごとの low_volume がある", () => {
  const t = read("lib/types.ts");
  // O3 で「extends NonFiniteFlags」が付いたため、どちらの形でも Quote の本体を切り出す
  const qStart = t.search(/export interface Quote( extends [A-Za-z]+)? \{/);
  const quote = t.slice(qStart, t.indexOf("}", qStart));
  assert.match(quote, /notes\?: string\[\];/);
  const cost = t.slice(t.indexOf("export interface ActivityCost"), t.indexOf("}", t.indexOf("export interface ActivityCost")));
  assert.match(cost, /low_volume\?: boolean;/);
});

test("M1 見積の画面: 応答の注意（基準の回数が少ない等）を表示する", () => {
  const f = read("app/ops/page.tsx");
  assert.match(f, /\(quote\.notes \?\? \[\]\)\.length > 0 &&/);
  assert.match(f, /\(quote\.notes \?\? \[\]\)\.map\(\(n\) => \(/);
});

test("M1 配賦の内訳: 回数が少ない作業に印を出す", () => {
  const f = read("components/ops/AllocationBreakdown.tsx");
  assert.match(f, /a\.low_volume &&/);
  assert.match(f, /回数が少ない/);
});
