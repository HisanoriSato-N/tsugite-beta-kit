// バグ報告 第7回（TP-BH7）の画面側の再現テスト。docs/TEST_PLAN.md §20。
// 実行: npm test（node --test。追加の依存なし。lib/*.ts は Node の型除去で直接読む）
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

// TP-BH7-01: 荷主名を入れてすぐ「印刷する」を押すと、表紙の宛名が空のまま印刷される
test("TP-BH7-01 印刷は荷主名の反映（読み直し）が終わってから", () => {
  const page = read("app/ops/forecast/report/page.tsx");
  // ボタンから直接 window.print() しない
  assert.doesNotMatch(page, /onClick=\{\(\) => window\.print\(\)\}/);
  const onPrint = page.slice(page.indexOf("const onPrint = () =>"), page.indexOf("const canPrint ="));
  assert.ok(onPrint.length > 0);
  assert.match(onPrint, /if \(name !== applied\) setApplied\(name\)/);
  assert.match(onPrint, /setPrintWanted\(true\)/);
  assert.doesNotMatch(onPrint, /window\.print/);
  // 印刷は「読み込み中でなく、今の条件で作ったレポート」のときだけ
  assert.match(page, /if \(printWanted && !loading && rep && repKey === curKey\)/);
});

// TP-BH7-02: 出荷データのないセンターに切り替えても、前のセンターのレポートが残って印刷できる
test("TP-BH7-02 センター・割合が変わったら前のレポートを消し、失敗したら印刷させない", () => {
  const page = read("app/ops/forecast/report/page.tsx");
  const load = page.slice(page.indexOf("const load = useCallback("), page.indexOf("}, [centerId, sl, applied]);"));
  assert.ok(load.length > 0);
  assert.match(load, /setRep\(\(cur\) => \(cur && repBaseRef\.current === base \? cur : null\)\)/);
  const catchPart = load.slice(load.indexOf("} catch (e) {"));
  assert.match(catchPart, /if \(repBaseRef\.current !== base\) \{\s*setRep\(null\);/);
  assert.match(page, /disabled=\{!canPrint\}/);
  assert.match(page, /if \(s\.error && s\.repKey !== s\.curKey\) return false;/);
});

// TP-BH7-03・04: 売上の手入力で「50,000」が50円・タブ区切りが黙って捨てられる
test("TP-BH7-03 3桁区切り・¥・円つきの金額を正しく読む", async () => {
  const { parseRevenueText, revenueTextProblem } = await import("../lib/revenueText.ts");
  const r = parseRevenueText("2026-07-16,50,000\n2026-07-17,¥48,000\n2026/7/18,1,234,567円\n");
  assert.deepEqual(r.errors, []);
  assert.deepEqual(r.rows, [
    { date: "2026-07-16", amount_jpy: 50000 },
    { date: "2026-07-17", amount_jpy: 48000 },
    { date: "2026-07-18", amount_jpy: 1234567 },
  ]);
  assert.equal(revenueTextProblem(r), null);
  // 全角数字も読む
  assert.deepEqual(parseRevenueText("２０２６-０７-１６,５０，０００").rows, [{ date: "2026-07-16", amount_jpy: 50000 }]);
});

test("TP-BH7-03 金額が空・読めない行は保存せず、何行目かを知らせる", async () => {
  const { parseRevenueText, revenueTextProblem } = await import("../lib/revenueText.ts");
  const r = parseRevenueText("2026-07-16,\n\n2026-07-17,abc\n2026-02-30,100\n2026-07-18,100");
  assert.deepEqual(r.errors.map((e) => e.line), [1, 3, 4]);
  assert.equal(r.rows.length, 1);
  const msg = revenueTextProblem(r);
  assert.match(msg, /保存していません/);
  assert.match(msg, /1行目：金額が入っていません/);
  assert.match(msg, /3行目：金額が数字ではありません/);
  assert.match(msg, /4行目：日付が読めません/);
});

test("TP-BH7-04 Excel から貼った「日付<TAB>金額」を読む。0件なら知らせる", async () => {
  const { parseRevenueText, revenueTextProblem } = await import("../lib/revenueText.ts");
  const r = parseRevenueText("2026-07-16\t50000\n2026-07-17\t48,000\r\n");
  assert.deepEqual(r.errors, []);
  assert.deepEqual(r.rows, [
    { date: "2026-07-16", amount_jpy: 50000 },
    { date: "2026-07-17", amount_jpy: 48000 },
  ]);
  assert.equal(revenueTextProblem(parseRevenueText("\n \n")), "読める行がありません（例 2026-07-16,50000）");
});

test("TP-BH7-03/04 画面: 読めないときは保存せず onError で知らせる", () => {
  const page = read("app/ops/dashboard/page.tsx");
  assert.doesNotMatch(page, /function parseRevenue\(/);
  assert.doesNotMatch(page, /line\.split\(","\)/);
  const save = page.slice(page.indexOf("const saveText = () =>"), page.indexOf("const removeDay ="));
  assert.match(save, /parseRevenueText\(revText\)/);
  assert.match(save, /onError\(problem\)/);
  assert.match(save, /putRevenue\(centerId, parsed\.rows\)/);
});

// TP-BH7-05・14: 品目設定のリードタイム・発注単位・在庫が、空欄・全角で黙って 0・1・null になる
test("TP-BH7-05/14 全角数字は半角に直して読む", async () => {
  const { parseNonNegInt, parseNonNegNumber, readParams } = await import("../lib/inputs.ts");
  assert.equal(parseNonNegInt("２"), 2);
  assert.equal(parseNonNegNumber("１００"), 100);
  assert.equal(parseNonNegNumber("０．５"), 0.5);
  const r = readParams({ onHand: "１００", lt: "２", lot: "１２", price: "", sec: "" });
  assert.equal(r.ok, true);
  assert.deepEqual(r.values, {
    on_hand: 100, lead_time_weeks: 2, lot_size: 12, unit_price_jpy: null, sec_per_unit: null,
  });
});

test("TP-BH7-05/14 空欄・読めない値は保存を止めて知らせる", async () => {
  const { readParams } = await import("../lib/inputs.ts");
  const base = { onHand: "", lt: "2", lot: "1", price: "", sec: "" };
  for (const lt of ["", " ", "abc", "1.5", "-1"]) {
    const r = readParams({ ...base, lt });
    assert.equal(r.ok, false, `リードタイム「${lt}」`);
    assert.match(r.error, /リードタイムは0以上の整数（週）で入れてください/);
  }
  assert.match(readParams({ ...base, lt: "53" }).error, /52週まで/);
  for (const lot of ["", "0", "abc"]) {
    assert.match(readParams({ ...base, lot }).error, /発注単位は0より大きい数/);
  }
  assert.match(readParams({ ...base, onHand: "abc" }).error, /手持ち在庫は0以上の数/);
  assert.match(readParams({ ...base, price: "x" }).error, /単価は0以上の数/);
  assert.match(readParams({ ...base, sec: "-3" }).error, /作業秒は0以上の数/);
  // 空欄の在庫は「在庫CSVの最新値」（null）。0 は明示したときだけ
  assert.equal(readParams(base).values.on_hand, null);
  assert.equal(readParams({ ...base, onHand: "0", lt: "0" }).values.on_hand, 0);
  assert.equal(readParams({ ...base, lt: "0" }).values.lead_time_weeks, 0);
});

test("TP-BH7-05/14 画面: 保存は readParams を通す（Number(lt) || 0 をしない）", () => {
  const page = read("app/ops/forecast/items/[code]/page.tsx");
  assert.doesNotMatch(page, /Number\(lt\) \|\| 0/);
  assert.doesNotMatch(page, /Number\(lot\) \|\| 1/);
  assert.doesNotMatch(page, /function numOrNull/);
  const save = page.slice(page.indexOf("async function save()"), page.indexOf("async function reset()"));
  assert.match(save, /readParams\(\{ onHand, lt, lot, price, sec \}\)/);
  assert.match(save, /if \(!read\.ok\) \{\s*setMsg\(read\.error\);\s*return;/);
});

// TP-BH7-06: 内訳書の「単価 × 月の出荷数」と「月の総額」が合わない
test("TP-BH7-06 内訳書の月の総額は shown.total（表示の単価 × 数量）を出す", () => {
  const page = read("app/ops/quotes/[id]/print/page.tsx");
  assert.doesNotMatch(page, /yen\(doc\.total_jpy\)/);
  assert.equal((page.match(/yen\(s\.total\)/g) ?? []).length, 2);
  const types = read("lib/types.ts");
  const shown = types.slice(types.indexOf("export interface QuoteShown {"));
  assert.match(shown.slice(0, shown.indexOf("}")), /total: number;/);
});

// TP-BH7-07: 1回だけの実測で「回数は足りています」
test("TP-BH7-07 1回だけの実測は「判定できない」と出す", () => {
  const form = read("components/ops/ObservationForm.tsx");
  assert.match(form, /result\.sample_n < 2/);
  assert.match(form, /1回だけでは、回数が足りているか分かりません/);
});

// TP-BH7-09: 入れ替えの組
test("TP-BH7-09 棚最適化: 入れ替えの組を画面に出す", () => {
  const types = read("lib/types.ts");
  assert.match(types, /group_size: number;/);
  assert.match(types, /group_net_benefit_jpy: number \| null;/);
  assert.match(types, /blocked: boolean;/);
  const page = read("app/ops/slotting/page.tsx");
  assert.match(page, /m\.group_size > 1/);
  assert.match(page, /品目の入れ替え・組の得/);
  assert.doesNotMatch(page, /大きい品目は少し後回し/);
  assert.ok(existsSync(join(WEB, "lib/revenueText.ts")));
});
