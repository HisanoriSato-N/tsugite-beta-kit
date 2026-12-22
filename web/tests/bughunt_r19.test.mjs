// バグ報告 第19回（TP-BH19）の画面側のテスト。docs/TEST_PLAN.md §41。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("TP-BH19-01 物流費率は、判定（3〜8%）の境をまたぐ値を境と同じ数字で出さない", async () => {
  const { costRatioText } = await import("../lib/format.ts");
  assert.equal(costRatioText(0.0802), "8.02%");   // 「高め」と判定される値を「8.0%」と出さない
  assert.equal(costRatioText(0.0299), "2.99%");   // 「3%未満」と判定される値を「3.0%」と出さない
  assert.equal(costRatioText(0.08), "8.0%");
  assert.equal(costRatioText(0.03), "3.0%");
  assert.equal(costRatioText(0.055), "5.5%");
  assert.equal(costRatioText(0.091), "9.1%");
  assert.equal(costRatioText(null), "—");
  for (const p of ["app/ops/page.tsx", "app/ops/quotes/[id]/print/page.tsx"]) {
    const src = read(p);
    assert.match(src, /costRatioText\((quote|doc)\.cost_ratio\)/, p);
    assert.doesNotMatch(src, /pct\((quote|doc)\.cost_ratio\)/, p);
  }
});

test("TP-BH19-02 在庫週数は、16週を超える値を「16.0 週」と出さない", async () => {
  const { coverWeeksText } = await import("../lib/format.ts");
  assert.equal(coverWeeksText(16.04), "16.04 週");
  assert.equal(coverWeeksText(16), "16.0 週");
  assert.equal(coverWeeksText(15.96), "16.0 週");
  assert.equal(coverWeeksText(3.25), "3.3 週");
  assert.equal(coverWeeksText(20), "20.0 週");
  assert.equal(coverWeeksText(null), "—");
  for (const p of [
    "app/ops/forecast/page.tsx",
    "app/ops/forecast/report/page.tsx",
    "app/ops/forecast/items/[code]/page.tsx",
  ]) {
    const src = read(p);
    assert.match(src, /coverWeeksText\(/, p);
    assert.doesNotMatch(src, /weeks_of_cover\.toFixed/, p);
  }
});

test("TP-BH19-03 サンプルがあるとき、サンプルのボタンは別のセンターに切り替わることが分かる文言", async () => {
  const { sampleButtonLabel } = await import("../lib/centerList.ts");
  const own = { id: "a", is_demo: false };
  const demo = { id: "d", is_demo: true };
  assert.equal(sampleButtonLabel([own], "a"), "サンプルデータを入れる");
  assert.equal(sampleButtonLabel([own, demo], "a"), "サンプルのセンターに切り替える");
  assert.equal(sampleButtonLabel([own, demo], "d"), "サンプルデータを入れる");
  // 準備状況の欄・ABC・需要予測の空の画面は、固定の文言でなくこの関数の文言を使う
  for (const p of ["components/ops/ReadinessList.tsx", "app/ops/abc/page.tsx", "app/ops/forecast/page.tsx"]) {
    const src = read(p);
    assert.doesNotMatch(src, /:\s*"サンプルデータを入れる"/, p);
  }
  assert.match(read("app/ops/layout.tsx"), /sampleButtonLabel\(/);
  assert.match(read("app/ops/abc/page.tsx"), /sampleButtonLabel\(/);
  assert.match(read("app/ops/forecast/page.tsx"), /sampleButtonLabel\(/);
});
