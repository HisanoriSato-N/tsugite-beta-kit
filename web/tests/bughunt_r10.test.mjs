// バグ報告 第10回（TP-BH10）の画面側のテスト。docs/TEST_PLAN.md §32。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");
const fmt = () => import("../lib/format.ts");
// 画面の qty()（ForecastParts.tsx）と同じ表示
const qtyText = (n) => n.toLocaleString("ja-JP", { maximumFractionDigits: 1 });
const shownNum = (s) => Number(s.replace(/,/g, ""));

test("TP-BH10-01 出荷予測の合計行は、各週の行に出した値（qty の丸め）の和", async () => {
  const { sumShownLocale } = await fmt();
  const weeks = [1234.15, 980.45, 1502.05, 1110.35, 875.15];
  assert.deepEqual(weeks.map(qtyText), ["1,234.2", "980.5", "1,502.1", "1,110.4", "875.2"]);
  assert.equal(qtyText(sumShownLocale(weeks)), "5,702.4");
  assert.equal(qtyText(sumShownLocale([1.15])), "1.2");
  assert.equal(sumShownLocale([]), 0);
  // ランダム（API と同じ小数2桁）でも「各行の表示の和」と一致
  for (let k = 0; k < 500; k++) {
    const xs = Array.from({ length: 13 }, () => Math.round(Math.random() * 500000) / 100);
    const want = xs.reduce((a, v) => a + Math.round(shownNum(qtyText(v)) * 10), 0) / 10;
    assert.equal(qtyText(sumShownLocale(xs)), qtyText(want));
  }
  const rep = read("app/ops/forecast/report/page.tsx");
  assert.match(rep, /qty\(sumShownLocale\(rep\.labor_plan\.map\(\(r\) => r\.qty\)\)\)/);
  assert.doesNotMatch(rep, /qty\(sumShown\(/);
});

test("TP-BH10-02 見積内訳書の配送費「計算」欄は計算に使った単価のまま（¥12.345 × 1,000 個）", async () => {
  const { yenExact } = await fmt();
  assert.equal(yenExact(12.345), "¥12.345");
  const print = read("app/ops/quotes/[id]/print/page.tsx");
  assert.match(print, /\{yenExact\(doc\.shipping_per_unit_jpy\)\} × \{num\(doc\.monthly_qty\)\} 個/);
  assert.doesNotMatch(print, /yen2\(doc\.shipping_per_unit_jpy\)/);
});

test("TP-BH10-05 余裕率の欄は保存してある値と同じ桁で出し、変えていなければ同じ値を送る", async () => {
  const { pctInputText, pctFromInput } = await import("../lib/inputs.ts");
  assert.equal(pctInputText(0.1725), "17.25");
  assert.equal(pctInputText(0.2234), "22.34");
  assert.equal(pctInputText(0.2), "20");
  assert.equal(pctInputText(0.175), "17.5");
  assert.equal(pctInputText(0.07), "7");
  assert.equal(pctInputText(null), "");
  assert.equal(pctInputText(Infinity), "");
  for (const p of [0.1725, 0.2234, 0.2, 0.175, 0.07, 0.123456, 0.3]) {
    const text = pctInputText(p);
    // 欄を変えていなければ保存してある値をそのまま送る（標準時間が変わらない）
    assert.equal(pctFromInput(text, text, p), p);
    assert.ok(Math.abs(Number(text) / 100 - p) < 1e-12, `${p} → ${text}`);
  }
  // 欄を変えたら入れた値
  assert.equal(pctFromInput("18", "17.25", 0.1725), 0.18);
  assert.equal(pctFromInput("abc", "17.25", 0.1725), null);
  const form = read("components/ops/ActivityEditForm.tsx");
  assert.doesNotMatch(form, /Math\.round\(activity\.allowance_pct \* 1000\) \/ 10/);
  assert.match(form, /pctInputText\(activity\.allowance_pct\)/);
  assert.match(form, /pctFromInput\(/);
});

test("TP-BH10-06 改善率の文言は、API が返す比べた相手に合わせる", async () => {
  const { fvaBaseText } = await import("../lib/fva.ts");
  assert.equal(fvaBaseText("snaive"), "前年の同じ週で当てる");
  assert.equal(fvaBaseText("ma8"), "直近8週の平均で当てる");
  assert.match(fvaBaseText("mixed"), /前年の同じ週.*直近8週の平均/);
  assert.doesNotMatch(fvaBaseText(null), /前年/);
  assert.doesNotMatch(fvaBaseText(undefined), /前年/);
  const types = read("lib/types.ts");
  assert.match(types, /fva_baseline\?: FvaBaseline/);
  for (const p of ["app/ops/forecast/page.tsx", "app/ops/forecast/report/page.tsx",
                   "app/ops/forecast/items/[code]/page.tsx"]) {
    const src = read(p);
    assert.match(src, /fvaBaseText\(/, p);
    assert.doesNotMatch(src, /前年の同じ週で当てる|前年同週より/, p);
  }
});

test("TP-BH10-07・08 WMS 取込の警告と、取り込まなかった行の総数を出す", () => {
  const types = read("lib/types.ts");
  assert.match(types, /skipped_count\?: number/);
  assert.match(types, /broken_codes\?: string\[\]/);
  const wms = read("app/ops/wms/page.tsx");
  assert.match(wms, /r\.skipped_count \?\? r\.skipped\.length/);
  assert.match(wms, /r\.warnings/);
});
