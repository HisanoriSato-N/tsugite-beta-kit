// バグ報告 第11回（TP-BH11）の画面側のテスト。docs/TEST_PLAN.md §33。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("TP-BH11-02 マニュアルの選択欄は、狭い幅では検索欄の下に折り返して幅いっぱいに広がる", () => {
  const parts = read("components/learning/LearningParts.tsx");
  const picker = parts.slice(parts.indexOf("export function ManualPicker"));
  // 選択欄の枠: 最小幅（12rem）を持ち、足りなければ次の行へ折り返す（min-w-0 で 26px までつぶれない）
  const selectLabel = picker.match(/<label className="([^"]*)">\s*<span className="text-slate-500">マニュアル<\/span>/);
  assert.ok(selectLabel, "選択欄の枠が見つからない");
  assert.match(selectLabel[1], /min-w-\[12rem\]/);
  assert.match(selectLabel[1], /flex-1/);
  assert.doesNotMatch(selectLabel[1], /(^|\s)min-w-0(\s|$)/);
  // 検索欄も狭い幅では行いっぱい（w-full）、広い幅で w-44
  assert.match(picker, /className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm sm:w-44"/);
  // 進み具合タブ: 外側の枠も最小幅を持ち、［読み直す］は狭い幅では次の行へ
  const progress = read("components/learning/ProgressTab.tsx");
  const wrap = progress.match(/<div className="([^"]*)">\s*<ManualPicker value=\{manualId\} onChange=\{setManualId\} allowAll \/>/);
  assert.ok(wrap, "進み具合タブの枠が見つからない");
  assert.match(wrap[1], /min-w-\[16rem\]/);
  assert.doesNotMatch(wrap[1], /(^|\s)min-w-0(\s|$)/);
});

test("TP-BH11-04 作業の編集は、正味時間の欄を変えていなければ net_sec を送らない", async () => {
  const { numFromInput } = await import("../lib/inputs.ts");
  // 欄を変えていなければ保存してある値をそのまま（送らない判断に使う）
  assert.deepEqual(numFromInput("0", "0", 0), { changed: false, value: 0 });
  assert.deepEqual(numFromInput("12.5", "12.5", 12.5), { changed: false, value: 12.5 });
  // 変えたら読んだ値
  assert.deepEqual(numFromInput("10", "0", 0), { changed: true, value: 10 });
  assert.deepEqual(numFromInput("abc", "0", 0), { changed: true, value: null });
  // 保存してある値が壊れている（空欄から入れ直す）ときは、入れた値を送る
  assert.deepEqual(numFromInput("8", "", null), { changed: true, value: 8 });
  const form = read("components/ops/ActivityEditForm.tsx");
  assert.doesNotMatch(form, /^\s*net_sec: net,\s*$/m);
  assert.match(form, /if \(netIn\.changed\) payload\.net_sec = net;/);
});

test("TP-BH11-07 実測フォームの速さの補正は保存値と同じ桁で出し、変えていなければ同じ値を送る", async () => {
  const { pctInputText, pctFromInput } = await import("../lib/inputs.ts");
  for (const [r, text] of [[1.125, "112.5"], [0.955, "95.5"], [0.875, "87.5"], [1, "100"], [1.1, "110"]]) {
    assert.equal(pctInputText(r), text);
    assert.equal(pctFromInput(text, text, r), r);
  }
  assert.equal(pctFromInput("120", "112.5", 1.125), 1.2);
  const form = read("components/ops/ObservationForm.tsx");
  assert.doesNotMatch(form, /Math\.round\(\(activity\.rating \?\? 1\) \* 100\)/);
  assert.match(form, /const ratingInitial = pctInputText\(activity\.rating \?\? 1\);/);
  assert.match(form, /rating: pctFromInput\(ratingPct, ratingInitial, activity\.rating\) \?\? r \/ 100/);
});
