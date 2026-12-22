// バグ報告 第5回（TP-BH5）の画面側の再現テスト。docs/TEST_PLAN.md §18。
// 実行: npm test（node --test。追加の依存なし。lib/*.ts は Node の型除去で直接読む）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

// TP-BH5-02: 荷主名が長すぎるとレポートが消え、「数字を確かめて」と英語の項目名が出る
test("TP-BH5-02 文字数の 422 は日本語の項目名と上限で案内する", async () => {
  const { formatApiDetail } = await import("../lib/apiMessages.ts");
  const tooLong = [{ type: "string_too_long", loc: ["query", "client_name"], msg: "String should have at most 100 characters", ctx: { max_length: 100 } }];
  const msg = formatApiDetail(tooLong, "x");
  assert.equal(msg, "荷主名は100文字までにしてください");
  assert.doesNotMatch(msg, /数字/);
  const cust = formatApiDetail([{ type: "string_too_long", loc: ["body", "customer"], ctx: { max_length: 200 } }], "x");
  assert.equal(cust, "顧客名は200文字までにしてください");
  // 数の範囲の 422 は従来どおり
  assert.match(formatApiDetail([{ type: "less_than_equal", loc: ["body", "qty"] }], "x"), /数字を確かめてください/);
});

test("TP-BH5-02 荷主名・顧客名の入力欄に上限があり、エラーでもレポートを消さない", () => {
  const page = read("app/ops/forecast/report/page.tsx");
  assert.match(page, /maxLength=\{100\}/);
  // TP-BH7-02 で仕様を変えた: センター・欠品を許す割合が変わったときだけ消す。荷主名だけのエラーでは残す
  const catchPart = page.slice(page.indexOf("} catch (e) {"), page.indexOf("} finally {"));
  assert.equal((catchPart.match(/setRep\(null\)/g) ?? []).length, 1);
  assert.match(catchPart, /if \(repBaseRef\.current !== base\) \{\s*setRep\(null\);/);
  const quote = read("app/ops/page.tsx");
  assert.match(quote, /value=\{customer\}[\s\S]{0,200}maxLength=\{200\}/);
});
