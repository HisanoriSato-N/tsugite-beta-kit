// バグ報告 第6回（TP-BH6）の画面側の再現テスト。docs/TEST_PLAN.md §19。
// 実行: npm test（node --test。追加の依存なし。lib/*.ts は Node の型除去で直接読む）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

// TP-BH6-01: 配置を保存してもヒートマップ（提案の置き方）が古い割付のまま
test("TP-BH6-01 配置を保存したらヒートマップを捨てて、表示中なら同じモードで出し直す", () => {
  const page = read("app/ops/floor/page.tsx");
  const save = page.slice(page.indexOf("async function save()"), page.indexOf("async function loadHeat("));
  assert.ok(save.length > 0);
  assert.match(save, /setHeat\(null\)/);
  assert.match(save, /if \(showHeat\) await loadHeat\(heatMode\)/);
  // 出し直しは「保存しました」より前
  assert.ok(save.indexOf("loadHeat(heatMode)") < save.indexOf("setSaved(true)"));
});

// TP-BH6-02: センター一覧の読み込みに失敗すると初回画面（サンプル投入・センター作成）が出る
test("TP-BH6-02 一覧の読み込みに失敗したときは初回画面にしない", async () => {
  const { centerListView } = await import("../lib/centerList.ts");
  assert.equal(centerListView({ loading: false, loadFailed: true, count: 0 }), "failed");
  assert.equal(centerListView({ loading: false, loadFailed: false, count: 0 }), "empty");
  assert.equal(centerListView({ loading: true, loadFailed: false, count: 0 }), "loading");
  assert.equal(centerListView({ loading: false, loadFailed: true, count: 2 }), "ready");
  const ctx = read("components/ops/OpsCenterContext.tsx");
  assert.match(ctx, /setLoadFailed\(true\)/);
  assert.match(ctx, /setLoadFailed\(false\)/);
  const layout = read("app/ops/layout.tsx");
  assert.doesNotMatch(layout, /noCenter = !loading && centers\.length === 0/);
  assert.match(layout, /centerListView\(/);
  assert.match(layout, /センター一覧を読み込めませんでした/);
  assert.match(layout, /再読み込み/);
});

// TP-BH6-09・10: 空欄（読めない値）を 0 として保存しない
test("TP-BH6-09/10 空欄・読めない値は null（0 にしない）。0 は明示したときだけ", async () => {
  const { parseNonNegNumber } = await import("../lib/inputs.ts");
  for (const bad of ["", "  ", "1e", "-1", "abc", "Infinity", "1,5"]) {
    assert.equal(parseNonNegNumber(bad), null, `「${bad}」は null`);
  }
  assert.equal(parseNonNegNumber("0"), 0);
  assert.equal(parseNonNegNumber(" 12.5 "), 12.5);
  assert.equal(parseNonNegNumber(".5"), 0.5);
  assert.equal(parseNonNegNumber("1e3"), 1000);
});

test("TP-BH6-09 作業の編集: 正味時間・余裕率の空欄は保存しない", () => {
  const form = read("components/ops/ActivityEditForm.tsx");
  assert.doesNotMatch(form, /= Number\(netSec\)/);
  assert.doesNotMatch(form, /= Number\(allowance\)/);
  assert.match(form, /parseNonNegNumber\(netSec\)/);
  assert.match(form, /parseNonNegNumber\(allowance\)/);
  assert.match(form, /正味時間を入れてください/);
  assert.match(form, /余裕率を入れてください/);
});

test("TP-BH6-10 棚の編集・追加: I/O距離の空欄は保存しない", () => {
  const page = read("app/ops/slotting/page.tsx");
  assert.doesNotMatch(page, /= Number\(io\)/);
  assert.doesNotMatch(page, /setIo\(Number\(e\.target\.value\) \|\| 0\)/);
  assert.match(page, /parseNonNegNumber\(io\)/);
  assert.match(page, /I\/O距離を入れてください/);
});
