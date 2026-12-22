// O3（対策前に inf・NaN で保存された見積・作業・棚があると一覧が 500）の画面側のテスト。docs/TEST_PLAN.md §28。
// 実行: npm test（node --test。追加の依存なし）
// 直し方: API は壊れた値を null にして non_finite・non_finite_warning を返す。画面は「—」と警告を出し、
// null で落ちない（toFixed などを null に呼ばない）。編集欄は空欄から入れ直す。
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");
const lib = () => import("../lib/nonFinite.ts");

test("O3-W1 警告は API の non_finite_warning をそのまま使う。壊れていなければ null", async () => {
  const { nonFiniteWarning } = await lib();
  assert.equal(nonFiniteWarning({ non_finite: false, non_finite_warning: null }), null);
  assert.equal(nonFiniteWarning({}), null);
  assert.equal(nonFiniteWarning(null), null);
  const w = "数値の異常：この作業の正味時間が壊れた値（無限大など）で保存されていたため、空欄で表示しています。";
  assert.equal(nonFiniteWarning({ non_finite: true, non_finite_warning: w }), w);
  assert.match(nonFiniteWarning({ non_finite: true }), /^数値の異常：/);
});

test("O3-W2 null の秒は「—」、入力欄は空欄", async () => {
  const { secText, inputText } = await lib();
  assert.equal(secText(null), "—");
  assert.equal(secText(Infinity), "—");
  assert.equal(secText(12.34), "12.3s");
  assert.equal(inputText(null), "");
  assert.equal(inputText(NaN), "");
  assert.equal(inputText(5), "5");
});

test("O3-W3 一覧（作業・見積・棚）に警告を出し、null に toFixed を呼ばない", () => {
  const ops = read("app/ops/page.tsx");
  assert.match(ops, /nonFiniteWarning\(a\)/);
  assert.match(ops, /nonFiniteWarning\(quote\)/);
  assert.doesNotMatch(ops, /a\.net_sec\.toFixed|a\.std_sec\.toFixed/);
  assert.match(ops, /quote\.monthly_qty == null \? "—" :/);
  assert.match(read("components/ops/QuoteHistory.tsx"), /nonFiniteWarning\(q\)/);
  const slot = read("app/ops/slotting/page.tsx");
  assert.match(slot, /nonFiniteWarning\(l\)/);
  assert.match(slot, /l\.io_distance \?\? "—"/);
  assert.doesNotMatch(slot, /String\(loc\.io_distance\)/);
});

test("O3-W4 型: 壊れうる数は number | null、警告の項目を持つ", () => {
  const types = read("lib/types.ts");
  assert.match(types, /export interface NonFiniteFlags \{[\s\S]*?non_finite\?: boolean;[\s\S]*?non_finite_warning\?: string \| null;/);
  for (const name of ["Activity", "ActivityCost", "QuoteLine", "Quote", "Location"]) {
    assert.match(types, new RegExp(`export interface ${name} extends NonFiniteFlags \\{`));
  }
  assert.match(types, /net_sec: number \| null;/);
  assert.match(types, /total_jpy: number \| null;/);
  assert.match(types, /io_distance: number \| null;/);
  const form = read("components/ops/ActivityEditForm.tsx");
  assert.match(form, /activity\.allowance_pct == null \|\|/);
});
