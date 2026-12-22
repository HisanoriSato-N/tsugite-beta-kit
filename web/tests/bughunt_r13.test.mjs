// バグ報告 第13回（TP-BH13）の画面側のテスト。docs/TEST_PLAN.md §35。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("TP-BH13-01・08 作業ごとの単価表の各欄の表示の和は、合計/回の表示（yen2）と必ず合う", async () => {
  const { splitShown, yen2 } = await import("../lib/format.ts");
  const cents = (s) => Math.round(Number(s.replace(/[¥,]/g, "")) * 100);
  const cases = [
    // 報告1: 1.005（0.6675＋0.3375＋0）→ 合計 ¥1.01
    [[0.6675, 0.3375, 0], 1.005],
    [[1.005, 0, 0], 1.005],
    // 報告8: 時間分だけ 2.675 → ¥2.68、10.235 → ¥10.24
    [[2.675, 0, 0], 2.675],
    [[10.235, 0, 0], 10.235],
    [[10, 0.235, 0], 10.235],
    // 第12回の例も変わらず合う
    [[1.6667, 1.6667, 0], 3.3334],
    [[1.005, 1.005, 1.005], 3.015],
    [[0.3333, 0.3333, 0.3334], 1],
  ];
  for (const [vals, total] of cases) {
    const out = splitShown(vals, total);
    const sum = out.reduce((a, v) => a + cents(yen2(v)), 0);
    assert.equal(sum, cents(yen2(total)), JSON.stringify([vals, out, yen2(total)]));
    out.forEach((v, i) => {
      assert.ok(v >= 0, JSON.stringify(out));
      assert.ok(Math.abs(v - vals[i]) < 0.01 + 1e-9, JSON.stringify([vals, out]));
    });
  }
  // 欄が1つだけなら、その欄の表示は合計/回の表示と同じ
  assert.equal(yen2(splitShown([2.675, 0, 0], 2.675)[0]), yen2(2.675));
  assert.equal(yen2(splitShown([1.005, 0, 0], 1.005)[0]), "¥1.01");
});

test("TP-BH13-02 費目の編集は、API が読める期間（年額・年・週・空文字など）を『読めない値』と出さない", async () => {
  const { normalizePeriod, periodLabel } = await import("../components/ops/costLabels.ts");
  const cases = {
    年額: "annual", 年: "annual", annual: "annual",
    週額: "weekly", 週: "weekly", weekly: "weekly",
    日額: "daily", 日: "daily", daily: "daily",
    月額: "monthly", 月: "monthly", monthly: "monthly", "": "monthly", " 年額 ": "annual",
  };
  for (const [v, want] of Object.entries(cases)) assert.equal(normalizePeriod(v), want, v);
  assert.equal(normalizePeriod(null), "monthly");
  assert.equal(normalizePeriod(undefined), "monthly");
  // 本当に読めない値だけ null
  assert.equal(normalizePeriod("quarterly"), null);
  assert.equal(periodLabel("年"), "年額");
  assert.equal(periodLabel(""), "月額");
  assert.equal(periodLabel("quarterly"), "quarterly");
  const src = read("components/ops/CostPoolEditor.tsx");
  assert.doesNotMatch(src, /pool\.period in PERIOD_LABEL/);
  assert.match(src, /normalizePeriod\(pool\.period\)/);
});

test("TP-BH13-03 需要予測の一覧は、詳細から戻っても選んだ『欠品を許す割合』のまま", () => {
  const list = read("app/ops/forecast/page.tsx");
  assert.doesNotMatch(list, /useState<ServiceLevel>\(95\)/);
  assert.match(list, /toServiceLevel\(search\?\.get\("sl"\)\)/);
  // 一覧で変えたら URL にも残す（ブラウザで戻ったときも同じ割合）
  assert.match(list, /router\.replace\(`\/ops\/forecast\?sl=\$\{v\}`/);
  // useSearchParams は Suspense の中（build のため）
  assert.match(list, /<ForecastView \/>\s*<\/Suspense>/);
  const detail = read("app/ops/forecast/items/[code]/page.tsx");
  assert.doesNotMatch(detail, /href="\/ops\/forecast"/);
  assert.match(detail, /href=\{`\/ops\/forecast\?sl=\$\{sl\}`\}>← 需要予測の一覧/);
  const report = read("app/ops/forecast/report/page.tsx");
  assert.doesNotMatch(report, /href="\/ops\/forecast"/);
});

test("TP-BH13-09 ABC 分析の画面は、ありえない出荷日を外した知らせを出す", () => {
  const src = read("app/ops/abc/page.tsx");
  assert.match(src, /data\.warnings \?\? \[\]\)\.map/);
  assert.match(read("lib/types.ts"), /warnings\?: string\[\];\n\}\nexport interface WmsImport/);
});
