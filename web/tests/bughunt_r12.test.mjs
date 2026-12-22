// バグ報告 第12回（TP-BH12）の画面側のテスト。docs/TEST_PLAN.md §34。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("TP-BH12-02 マニュアルを絞らないときは、割当の件数を「人」と書かない", async () => {
  const { progressTotalText, pendingCountText } = await import("../lib/learning.ts");
  // 3人 × マニュアル2本 = 割当6件
  assert.equal(progressTotalText(0, 6, false), "0 / 6件");
  assert.equal(progressTotalText(2, 3, true), "2 / 3人");
  const rows = ["a", "b", "c"].flatMap((id) => [{ learner_id: id }, { learner_id: id }]);
  assert.equal(pendingCountText(rows), "3人・6件");
  assert.equal(pendingCountText(rows.slice(0, 1)), "1人");
  assert.equal(pendingCountText([]), "0人");
  const progress = read("components/learning/ProgressTab.tsx");
  assert.doesNotMatch(progress, /\{total\.assigned\}人/);
  assert.match(progress, /progressTotalText\(total\.completed, total\.assigned, Boolean\(manualId\)\)/);
  const reminder = read("components/learning/ReminderTab.tsx");
  assert.doesNotMatch(reminder, /\{pending\.length\}人/);
  assert.match(reminder, /まだ修了していない人（\{pendingCountText\(pending\)\}）/);
});

test("TP-BH12-05 作業ごとの単価表は、時間分＋上乗せ分＋資材費の表示が合計/回と合う", async () => {
  const { splitShown } = await import("../lib/format.ts");
  const round2 = (v) => Math.round(v * 100);
  // 報告の例: 1.6667・1.6667・0、合計 3.3334（表示 ¥3.33）
  const parts = splitShown([1.6667, 1.6667, 0], 3.3334);
  assert.deepEqual(parts, [1.67, 1.66, 0]);
  assert.equal(round2(parts.reduce((a, b) => a + b, 0)), 333);
  // いろいろな値で、各欄の和が合計の表示と一致し、どの欄もマイナスにならず、動きは1銭未満
  for (const [vals, total] of [
    [[1.005, 1.005, 1.005], 3.015],
    [[0.3333, 0.3333, 0.3334], 1],
    [[12.344, 0.004, 0.004], 12.352],
    [[0, 2.5, 0], 2.5],
    [[7.68, 0, 0.1], 7.78],
  ]) {
    const out = splitShown(vals, total);
    assert.equal(round2(out.reduce((a, b) => a + b, 0)), round2(Number(total.toFixed(2))), JSON.stringify(vals));
    out.forEach((v, i) => {
      assert.ok(v >= 0, JSON.stringify(out));
      assert.ok(Math.abs(v - vals[i]) < 0.01 + 1e-9, JSON.stringify([vals, out]));
    });
  }
  // 壊れた値（null）が混じるときは直さない
  assert.deepEqual(splitShown([1, null, 0], 1), [1, null, 0]);
  assert.deepEqual(splitShown([1, 2, 0], null), [1, 2, 0]);
  const src = read("components/ops/AllocationBreakdown.tsx");
  assert.match(src, /splitShown\(\s*\[a\.time_cost_jpy, a\.surcharge_jpy, a\.material_jpy\],\s*a\.unit_cost_jpy,?\s*\)/);
  assert.doesNotMatch(src, /\{yen2\(a\.time_cost_jpy\)\}/);
});

test("TP-BH12-06 棚最適化の説明文は、計算に使った稼働日の数を出す", async () => {
  const { slottingDaysText } = await import("../lib/slottingText.ts");
  // 平日だけの現場・月曜〜翌週日曜の14日分（稼働日10日）、効果を見る30日
  const t = slottingDaysText({ horizon_days: 30, period_work_days: 10, work_days_per_week: 5 }, 14);
  assert.equal(t.basis, "出荷データの稼働日 10 日分（暦日 14 日）から1日あたりの回数を出しています。");
  assert.equal(t.horizon, "30 日（うち稼働日 21.4 日）");
  // 土日も出荷がある（毎日稼働）なら従来どおり
  const all = slottingDaysText({ horizon_days: 30, period_work_days: 14, work_days_per_week: 7 }, 14);
  assert.equal(all.basis, "出荷データ 14 日分から1日あたりの回数を出しています。");
  assert.equal(all.horizon, "30 日分");
  // 稼働日が返らない古い応答は暦日のまま
  assert.equal(slottingDaysText({ horizon_days: 30 }, 14).horizon, "30 日分");
  const page = read("app/ops/slotting/page.tsx");
  assert.doesNotMatch(page, /出荷データ \{num\(r\.period_days\)\} 日分/);
  assert.match(page, /slottingDaysText\(r\.params, r\.period_days\)\.basis/);
});

test("TP-BH12-12 需要予測の手法の表は、ずれ・かたよりが null（測れない）でも壊れない", () => {
  const types = read("lib/types.ts");
  const bt = types.slice(types.indexOf("export interface ForecastBacktest"));
  assert.match(bt.slice(0, 300), /wape: number \| null;/);
  assert.match(bt.slice(0, 300), /bias: number \| null;/);
  const page = read("app/ops/forecast/items/[code]/page.tsx");
  assert.match(page, /b\.bias != null && b\.bias > 0 \? "\+" : ""/);
});
