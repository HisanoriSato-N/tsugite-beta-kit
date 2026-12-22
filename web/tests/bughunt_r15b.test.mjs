// バグ報告 第15回（TP-BH15-12）の画面側のテスト。docs/TEST_PLAN.md §37。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("TP-BH15-12 ABC の CSV は = + - @ で始まるセルを文字として書き、商品コードは文字のまま出す", async () => {
  const { csvCell, csvTextCell } = await import("../lib/csv.ts");
  // 数式として実行されない（先頭に ' を付ける）
  assert.equal(csvCell('=HYPERLINK("http://example.invalid","開く")'), `"'=HYPERLINK(""http://example.invalid"",""開く"")"`);
  assert.equal(csvCell("-1+1"), "'-1+1");
  assert.equal(csvCell("+81"), "'+81");
  assert.equal(csvCell("@SUM(A1)"), "'@SUM(A1)");
  assert.equal(csvCell("\tx"), "'\tx");
  assert.equal(csvCell("\rx"), `"'\rx"`);
  // 数（出荷数・構成比）はそのまま。負の数も数として残す
  assert.equal(csvCell(12), "12");
  assert.equal(csvCell(-5), "-5");
  assert.equal(csvCell(0.25), "0.25");
  assert.equal(csvCell(null), "");
  assert.equal(csvCell("a,b"), '"a,b"');
  assert.equal(csvCell("普通の名前"), "普通の名前");
  // 商品コード: 数字だけのコードは Excel が数にしない形（="..."）で、先頭の 0 と13桁を残す
  assert.equal(csvTextCell("00123"), '"=""00123"""');
  assert.equal(csvTextCell("4901234567894"), '"=""4901234567894"""');
  assert.equal(csvTextCell("A-01"), "A-01");
  assert.equal(csvTextCell("=1+1"), "'=1+1");
  assert.equal(csvTextCell(null), "");
  // ABC 画面はこの関数を使い、商品コードの列は csvTextCell
  const src = read("app/ops/abc/page.tsx");
  assert.match(src, /from "@\/lib\/csv"/);
  assert.match(src, /csvTextCell\(r\.item_code\)/);
  assert.doesNotMatch(src, /function csvCell/);
});
