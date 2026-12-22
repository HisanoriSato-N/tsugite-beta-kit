// O4（見積の total_jpy と内訳書の月の総額がずれる）の画面側のテスト。docs/TEST_PLAN.md §29。
// 実行: npm test（node --test。追加の依存なし）
// 直し方: 総額は API が1つの規則（見積単価を銭まで四捨五入 × 月の出荷数、円未満を四捨五入）で出す。
// 画面は API の値をそのまま出し、単価 × 数量を自分で計算しない。単価の表示（銭まで）も四捨五入で API とそろう。
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("O4-W1 単価の表示は銭まで四捨五入（API の price_to_sen と同じ）、総額は円", async () => {
  const { yen, yen2 } = await import("../lib/format.ts");
  assert.equal(yen2(1.005), "¥1.01");
  assert.equal(yen2(12.345), "¥12.35");
  assert.equal(yen2(12.2814), "¥12.28");
  assert.equal(yen(122800), "¥122,800");
});

test("O4-W2 見積の結果・履歴・内訳書は API の総額をそのまま出す（画面で単価 × 数量を計算しない）", () => {
  const ops = read("app/ops/page.tsx");
  assert.match(ops, /yen\(quote\.total_jpy\)/);
  const hist = read("components/ops/QuoteHistory.tsx");
  assert.match(hist, /yen\(q\.total_jpy\)/);
  const print = read("app/ops/quotes/[id]/print/page.tsx");
  assert.equal((print.match(/yen\(s\.total\)/g) ?? []).length, 2);
  for (const src of [ops, hist, print]) {
    assert.doesNotMatch(src, /per_unit_price_jpy\s*\*|\*\s*[\w.]*monthly_qty|price\s*\*\s*[\w.]*qty/);
  }
});
