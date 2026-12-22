// バグ報告 第9回（TP-BH9）の画面側のテスト。docs/TEST_PLAN.md §31。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");
const fmt = () => import("../lib/format.ts");

test("TP-BH9-03 合計は表示した行（小数1桁）の和。13週とも 1.24 なら 15.6、10.04 時間なら 130.0", async () => {
  const { sumShown } = await fmt();
  const days = Array(13).fill(1.24);
  const shownRows = days.map((v) => Number(v.toFixed(1)));
  assert.equal(sumShown(days).toFixed(1), "15.6");
  assert.equal(sumShown(days).toFixed(1), shownRows.reduce((a, b) => a + b, 0).toFixed(1));
  assert.equal(sumShown(Array(13).fill(10.04)).toFixed(1), "130.0");
  // toFixed と同じ丸め（0.15 は 0.1 と表示される）で足す
  assert.equal(sumShown([0.15, 0.15]).toFixed(1), (Number((0.15).toFixed(1)) * 2).toFixed(1));
  assert.equal(sumShown([]), 0);
  // ランダムでも「各行の表示の和」と一致
  for (let k = 0; k < 500; k++) {
    const xs = Array.from({ length: 13 }, () => Math.random() * 50);
    const want = xs.reduce((a, v) => a + Math.round(Number(v.toFixed(1)) * 10), 0) / 10;
    assert.equal(sumShown(xs).toFixed(1), want.toFixed(1));
  }
});

test("TP-BH9-03b 人員の合計（レポートの表・予測一覧）は丸める前の値を足さない", () => {
  const rep = read("app/ops/forecast/report/page.tsx");
  assert.doesNotMatch(rep, /reduce\(\(a, r\) => a \+ r\.(hours|person_days), 0\)/);
  assert.match(rep, /sumShown\(rep\.labor_plan\.map\(\(r\) => r\.person_days\)\)/);
  assert.match(rep, /sumShown\(rep\.labor_plan\.map\(\(r\) => r\.hours\)\)/);
  const list = read("app/ops/forecast/page.tsx");
  assert.doesNotMatch(list, /weekly_person_days\.reduce\(/);
  assert.match(list, /sumShown\(run\.weekly_person_days\)/);
});

test("TP-BH9-05 帳票の単価は計算に使った値のまま出す（33.33 円を ¥33 にしない）", async () => {
  const { yenExact } = await fmt();
  assert.equal(yenExact(33.33), "¥33.33");
  assert.equal(yenExact(12.5), "¥12.5");
  assert.equal(yenExact(100), "¥100");
  assert.equal(yenExact(1.2345), "¥1.2345");
  assert.equal(yenExact(null), "—");
  const print = read("app/ops/quotes/[id]/print/page.tsx");
  assert.match(print, /\{num\(c\.storage_units\)\} × \{yenExact\(c\.storage_unit_price_jpy\)\}/);
  assert.match(print, /yenExact\(c\.cargo_value_per_unit_jpy\)/);
  assert.doesNotMatch(print, /yen\(c\.(storage_unit_price_jpy|cargo_value_per_unit_jpy)\)/);
});

test("TP-BH9-07 費目・売上が壊れた値でも落ちず、警告を出す", () => {
  const types = read("lib/types.ts");
  assert.match(types, /export interface CostPool extends NonFiniteFlags/);
  assert.match(types, /amount_jpy: number \| null;\s*\n\s*period: string \| null;/);
  const ops = read("app/ops/page.tsx");
  assert.match(ops, /nonFiniteWarning\(p\)/);
  const editor = read("components/ops/CostPoolEditor.tsx");
  assert.doesNotMatch(editor, /useState\(pool\.amount_jpy\)/);
  const dash = read("app/ops/dashboard/page.tsx");
  assert.match(dash, /\.warnings/);
});

test("TP-BH9-06 WMS 取込で飛ばした行を知らせる", () => {
  const types = read("lib/types.ts");
  assert.match(types, /skipped\?: \{ line: number; reason: string \}\[\]/);
});
