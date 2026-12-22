// バグ報告 第3回（TP-BH3）の画面側の再現テスト。docs/TEST_PLAN.md §16。
// 実行: npm test（node --test。追加の依存なし。lib/*.ts は Node の型除去で直接読む）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

// TP-BH3-01: 時給の欄が空欄・数字でないときは保存しない（0円にしない）。0 は「0」と入れたときだけ
test("TP-BH3-01 空欄の時給を0円で保存しない", async () => {
  const { parseNonNegInt } = await import("../lib/inputs.ts");
  assert.equal(parseNonNegInt(""), null);
  assert.equal(parseNonNegInt("   "), null);
  assert.equal(parseNonNegInt("abc"), null);
  assert.equal(parseNonNegInt("1.5"), null);
  assert.equal(parseNonNegInt("-1"), null);
  assert.equal(parseNonNegInt("0"), 0);
  assert.equal(parseNonNegInt(" 1200 "), 1200);
  const form = read("components/ops/CenterEditForm.tsx");
  assert.doesNotMatch(form, /Number\(rate\)/, "Number(\"\") は 0 になるので使わない");
  assert.match(form, /時給を入れてください/);
  assert.match(form, /parseNonNegInt\(rate\)/);
});

// TP-BH3-02: 内訳書の率は計算に使った値と同じ精度（7.5% を 8% と出さない）
test("TP-BH3-02 内訳書の率を丸めない", async () => {
  const { pctExact } = await import("../lib/format.ts");
  assert.equal(pctExact(0.075), "7.5%");
  assert.equal(pctExact(0.125), "12.5%");
  assert.equal(pctExact(0.375), "37.5%");
  assert.equal(pctExact(0.5), "50%");
  assert.equal(pctExact(0.1), "10%");
  assert.equal(pctExact(0), "0%");
  assert.equal(pctExact(0.12345), "約12.35%");
  assert.equal(pctExact(null), "—");
  // 荷姿 0.125/0.375/0.5 の表記を足すと 100%
  const sum = [0.125, 0.375, 0.5].map((v) => Number(pctExact(v).replace("%", ""))).reduce((a, b) => a + b, 0);
  assert.equal(sum, 100);
  const page = read("app/ops/quotes/[id]/print/page.tsx");
  assert.doesNotMatch(page, /pct\(doc\.(sga|margin)_pct, 0\)/);
  assert.doesNotMatch(page, /pct\(c\.(pallet|case|piece), 0\)/);
  assert.match(page, /pctExact\(doc\.sga_pct\)/);
  assert.match(page, /pctExact\(doc\.margin_pct\)/);
});
