// バグ報告 第16回（TP-BH16）の画面側のテスト。docs/TEST_PLAN.md §38。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("TP-BH16-01 ヘッダーのメニューは、項目を押す・ページが変わると閉じる", () => {
  const layout = read("app/layout.tsx");
  // ルートレイアウトに素の <details> を置かない（作り直されないので開いたまま残る）
  assert.doesNotMatch(layout, /<details/);
  assert.match(layout, /import HeaderMenu from "@\/components\/HeaderMenu"/);
  assert.match(layout, /<HeaderMenu/);
  const menu = read("components/HeaderMenu.tsx");
  assert.match(menu, /^"use client";/);
  // ページが変わったら閉じる
  assert.match(menu, /usePathname\(\)/);
  assert.match(menu, /useEffect\(\(\) => \{\s*if \(ref\.current\) ref\.current\.open = false;\s*\}, \[pathname\]\)/);
  // リンクを押したら閉じる（同じページのリンクでも）
  assert.match(menu, /closest\("a"\)[\s\S]*?\.open = false/);
  assert.match(menu, /onClick=\{onClick\}/);
  // 外を押したら閉じる
  assert.match(menu, /addEventListener\("mousedown"/);
});

test("TP-BH16-02 総出荷数は平均と同じ数量（返品を引かない数）で出し、返品の差を知らせる", async () => {
  const { shippedQty, returnsNote } = await import("../lib/dashboardText.ts");
  // 報告の例: 100個・返品 -20個・100個。36秒・1,000円/時
  const d = { total_qty: 180, total_picked_qty: 200, total_cost_jpy: 2000, total_hours: 2,
    avg_cost_per_unit_jpy: 10, avg_productivity: 100 };
  assert.equal(shippedQty(d), 200);
  // 表示した合計だけで平均を検算できる
  assert.equal(d.total_cost_jpy / shippedQty(d), d.avg_cost_per_unit_jpy);
  assert.equal(shippedQty(d) / d.total_hours, d.avg_productivity);
  const note = returnsNote(d);
  assert.match(note, /返品・訂正/);
  assert.match(note, /180/);
  assert.match(note, /20/);
  // 返品がなければ注記なし。古い応答（total_picked_qty なし）は total_qty
  assert.equal(returnsNote({ total_qty: 200, total_picked_qty: 200 }), null);
  assert.equal(shippedQty({ total_qty: 50 }), 50);
  assert.equal(returnsNote({ total_qty: 50 }), null);
  const types = read("lib/types.ts");
  assert.match(types, /total_picked_qty\?: number;/);
  const page = read("app/ops/dashboard/page.tsx");
  assert.doesNotMatch(page, /value=\{data\.total_qty\.toLocaleString/);
  assert.match(page, /shippedQty\(data\)/);
  assert.match(page, /returnsNote\(data\)/);
});

test("TP-BH16-06 費目の金額が空欄・読めない値なら保存しない（0円にしない）", async () => {
  const { readPoolAmount } = await import("../lib/inputs.ts");
  for (const raw of ["", "   ", "1e", "1,000", "abc", "-1"]) {
    const r = readPoolAmount(raw);
    assert.equal(r.ok, false, raw);
    assert.match(r.error, /金額を入れてください/);
  }
  assert.deepEqual(readPoolAmount("0"), { ok: true, value: 0 });
  assert.deepEqual(readPoolAmount("300000"), { ok: true, value: 300000 });
  assert.deepEqual(readPoolAmount("３００"), { ok: true, value: 300 });
  const src = read("components/ops/CostPoolEditor.tsx");
  assert.doesNotMatch(src, /\? 0\) : Number\(amount\)/);
  assert.doesNotMatch(src, /Number\(amount\)/);
  assert.match(src, /readPoolAmount\(amount\)/);
});

test("TP-BH16-07 実測の秒数は全角数字でも読む", async () => {
  const { parseSeconds } = await import("../components/ops/standardTimeLabels.ts");
  assert.deepEqual(parseSeconds("２１、１９．５、２２"), { values: [21, 19.5, 22], bad: [] });
  assert.deepEqual(parseSeconds("２１，１９．５　２２"), { values: [21, 19.5, 22], bad: [] });
  // 半角は今までどおり、読めない値は bad
  assert.deepEqual(parseSeconds("21, 19.5"), { values: [21, 19.5], bad: [] });
  assert.deepEqual(parseSeconds("２１、あ、０"), { values: [21], bad: ["あ", "0"] });
});
