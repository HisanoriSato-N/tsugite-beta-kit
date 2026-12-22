// O2（同じセンター内で同じ作業コードの作業を作れてしまう）の画面側のテスト。docs/TEST_PLAN.md §27。
// 実行: npm test（node --test。追加の依存なし）
// 原因: 「作業追加」は使用中のコードでも注意を出すだけで送信でき、API も重複を確かめずに保存していた。
// 直し方: API は作成・コード変更で 409（日本語）。画面は使用中のコードなら「作業追加」を押せなくし、
// 409 が返ったら（同時に足された場合など）フォームの下に理由を出す。既存の重複は一覧に「コード重複」。
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");
const lib = () => import("../lib/activityCodes.ts");

test("O2 使用中のコードは足せないと知らせる文", async () => {
  const { codeInUseMessage } = await lib();
  assert.equal(
    codeInUseMessage("PICK-CASE", { name: "ケースピッキング" }),
    "PICK-CASE はもう『ケースピッキング』で使っています。同じコードは足せません。別のコードにするか、一覧の［編集］で直してください。",
  );
});

test("O2 API の 409 は「API 409:」を外して、そのまま読める文にする", async () => {
  const { conflictText } = await lib();
  // lib/api.ts の ApiError と同じ形（status・body）。conflictText は形で見分ける。
  class ApiError extends Error {
    constructor(status, message, body) {
      super(message);
      this.status = status;
      this.body = body;
    }
  }
  const e = new ApiError(409, "API 409: 作業コード「PICK-CASE」はもう『ケースピッキング』で使っています。", {
    detail: "作業コード「PICK-CASE」はもう『ケースピッキング』で使っています。",
  });
  assert.equal(conflictText(e), "作業コード「PICK-CASE」はもう『ケースピッキング』で使っています。");
  assert.equal(conflictText(new ApiError(500, "API 500: x", { detail: "x" })), null);
  assert.equal(conflictText(new Error("通信できませんでした")), null);
});

test("O2 既存の重複は一覧に「コード重複」を出す（API の code_warning をそのまま使う）", async () => {
  const { duplicateWarning } = await lib();
  assert.equal(duplicateWarning({ code_duplicate: false, code_warning: null }), null);
  assert.equal(duplicateWarning({}), null);
  assert.equal(
    duplicateWarning({ code_duplicate: true, code_warning: "コード重複：『A』・『B』が同じコード「X」です。" }),
    "コード重複：『A』・『B』が同じコード「X」です。",
  );
  // 文が空でも、重複なら最低限の文を出す
  assert.equal(duplicateWarning({ code_duplicate: true, code_warning: null }), "コード重複：同じコードの作業がほかにあります。");
});

test("O2 画面: 使用中のコードでは「作業追加」を押せず、409 はフォームの下に出す", () => {
  const page = read("app/ops/page.tsx");
  assert.match(page, /const takenBy = codeOwner\(code, activities\);/);
  assert.match(page, /disabled=\{busy \|\| takenBy != null\}/);
  assert.match(page, /codeInUseMessage\(code, takenBy\)/);
  assert.doesNotMatch(page, /足しても見積には使われません/);
  assert.match(page, /const conflict = conflictText\(e\);/);
  assert.match(page, /if \(conflict\) setAddError\(conflict\);/);
  assert.match(page, /role="alert"[^>]*>\s*\{addError\}/);
  // コードを選び直したら前の知らせを消す
  assert.match(page, /setCode\(e\.target\.value\);\s*setAddError\(null\);/);
  // 一覧の「コード重複」
  assert.match(page, /duplicateWarning\(a\)/);
  const types = read("lib/types.ts");
  assert.match(types, /code_duplicate\?: boolean;/);
  assert.match(types, /code_warning\?: string \| null;/);
});
