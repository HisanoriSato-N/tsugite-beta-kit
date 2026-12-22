// M4（需要予測の品目詳細で「保存して計算し直す」を押すと、ページ本体が消える）のテスト。docs/TEST_PLAN.md §25。
// 実行: npm test（node --test。追加の依存なし）
// 原因: 品目詳細の読み込みが「結果 d が null なら本体を出さない」作りで、読み直しの途中・失敗の状態を持っていなかった。
// 読み直しが失敗すると d を null にして本体がすべて消え、読み直し中は何も出なかった。
// 直し方: 読み込みの状態を lib/reloadState.ts にまとめ、読み直し中も失敗しても前の結果を残す。
// 読み直し中は「計算し直しています…」を出す。古い応答（あとから届いた前の読み込み）は捨てる。
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");
const PAGE = "app/ops/forecast/items/[code]/page.tsx";

const lib = () => import("../lib/reloadState.ts");

test("M4 再現: 計算し直しの途中も、前の結果を残して「計算し直しています…」を出す", async () => {
  const { initialLoad, reloadReducer, loadingText } = await lib();
  let s = initialLoad();
  s = reloadReducer(s, { type: "start", seq: 1 });
  assert.equal(s.data, null);
  assert.equal(loadingText(s), "計算中…", "最初の読み込みは「計算中…」");
  s = reloadReducer(s, { type: "done", seq: 1, data: { v: 1 } });
  assert.deepEqual(s.data, { v: 1 });
  assert.equal(loadingText(s), null);

  // 保存して計算し直す → 読み直しの途中
  s = reloadReducer(s, { type: "start", seq: 2 });
  assert.deepEqual(s.data, { v: 1 }, "読み直しの途中で前の結果を消さない");
  assert.equal(s.loading, true);
  assert.equal(loadingText(s), "計算し直しています…");
  s = reloadReducer(s, { type: "done", seq: 2, data: { v: 2 } });
  assert.deepEqual(s.data, { v: 2 });
  assert.equal(s.loading, false);
  assert.equal(loadingText(s), null);
});

test("M4 失敗: 計算し直しに失敗しても前の結果を残し、知らせを出す", async () => {
  const { initialLoad, reloadReducer, loadingText } = await lib();
  let s = initialLoad();
  s = reloadReducer(s, { type: "start", seq: 1 });
  s = reloadReducer(s, { type: "done", seq: 1, data: { v: 1 } });
  s = reloadReducer(s, { type: "start", seq: 2 });
  s = reloadReducer(s, { type: "fail", seq: 2, error: "通信できませんでした" });
  assert.deepEqual(s.data, { v: 1 }, "失敗しても前の結果を消さない");
  assert.equal(s.error, "通信できませんでした");
  assert.equal(s.loading, false);
  assert.equal(loadingText(s), null);
  // 次の読み直しを始めたら、前の失敗の知らせは消す
  s = reloadReducer(s, { type: "start", seq: 3 });
  assert.equal(s.error, null);
  assert.deepEqual(s.data, { v: 1 });

  // 最初の読み込みの失敗は結果なし・知らせだけ
  let f = reloadReducer(initialLoad(), { type: "start", seq: 1 });
  f = reloadReducer(f, { type: "fail", seq: 1, error: "見つかりません" });
  assert.equal(f.data, null);
  assert.equal(f.error, "見つかりません");
  assert.equal(loadingText(f), null);
});

test("M4 順番: 古い読み込みの応答があとから届いても、新しい結果を上書きしない", async () => {
  const { initialLoad, reloadReducer } = await lib();
  let s = initialLoad();
  s = reloadReducer(s, { type: "start", seq: 1 });
  s = reloadReducer(s, { type: "start", seq: 2 });
  s = reloadReducer(s, { type: "done", seq: 2, data: { v: 2 } });
  s = reloadReducer(s, { type: "done", seq: 1, data: { v: 1 } });
  assert.deepEqual(s.data, { v: 2 });
  s = reloadReducer(s, { type: "fail", seq: 1, error: "古い失敗" });
  assert.equal(s.error, null, "古い失敗の知らせは出さない");
  // 新しい読み込みが終わるまでは「途中」のまま
  s = reloadReducer(s, { type: "start", seq: 3 });
  s = reloadReducer(s, { type: "done", seq: 2, data: { v: 9 } });
  assert.equal(s.loading, true);
  assert.deepEqual(s.data, { v: 2 });
});

test("M4 画面: 品目詳細は読み直しで本体を消さず、途中の知らせを出す", () => {
  const src = read(PAGE);
  assert.ok(!/setD\(\s*null\s*\)/.test(src), "読み直しの失敗で結果を null にしない");
  assert.ok(src.includes("reloadReducer"), "読み込みの状態は lib/reloadState.ts の reloadReducer で持つ");
  assert.ok(src.includes("loadingText("), "途中の文言は loadingText で出す");
  assert.ok(/aria-busy=\{/.test(src), "読み直しの途中は aria-busy で知らせる");
  assert.ok(/role="status"/.test(src), "途中の知らせは role=status（読み上げにも伝わる）");
  assert.ok(src.includes("前の結果を表示しています"), "失敗したときは前の結果を出していると伝える");
  const lib = read("lib/reloadState.ts");
  assert.ok(lib.includes("計算し直しています…"));
});
