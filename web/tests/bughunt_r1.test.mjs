// バグ報告 第1回（TP-BH1）の画面側の再現テスト。docs/TEST_PLAN.md §13。
// 実行: npm test（node --test。追加の依存なし。lib/*.ts は Node の型除去で直接読む）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

function walk(dir) {
  const out = [];
  for (const name of readdirSync(join(WEB, dir))) {
    const p = join(dir, name);
    if (statSync(join(WEB, p)).isDirectory()) out.push(...walk(p));
    else if (p.endsWith(".tsx")) out.push(p);
  }
  return out;
}

// TP-BH1-01: 同じサンプルセンターでも、サンプル投入のあと準備状況と子ページを読み直す
test("TP-BH1-01 seed() は同じセンターでも準備状況と子ページを読み直す", () => {
  const ctx = read("components/ops/OpsCenterContext.tsx");
  const seedBody = ctx.slice(ctx.indexOf("const seed = useCallback"), ctx.indexOf("const value = useMemo"));
  assert.match(seedBody, /getReadiness\(res\.center\.id\)/, "seed のあと準備状況を読み直す");
  assert.match(seedBody, /setDataVersion\(/, "seed のあと再読込キーを進める");
  assert.match(ctx, /dataVersion: number;/, "context に再読込キーがある");
  const layout = read("app/ops/layout.tsx");
  assert.match(layout, /key=\{dataVersion\}/, "子ページを再読込キーで描き直す");
});

// TP-BH1-02: <style> は文字列の子にしない（SSR で「>」が &gt; になりハイドレーションがずれる）
test("TP-BH1-02 <style>{...}</style> を使わない", () => {
  const bad = [...walk("app"), ...walk("components")].filter((p) => /<style>\s*\{/.test(read(p)));
  assert.deepEqual(bad, []);
});

// TP-BH1-04: /ops/quotes 以下は「① 見積もり」タブ
test("TP-BH1-04 見積もり履歴・内訳書は ① 見積もり タブ", async () => {
  const { findTab } = await import("../lib/opsNav.ts");
  assert.equal(findTab("/ops")?.label, "① 見積もり");
  assert.equal(findTab("/ops/quotes")?.label, "① 見積もり");
  assert.equal(findTab("/ops/quotes/abc/print")?.label, "① 見積もり");
  assert.equal(findTab("/ops/quotesx"), undefined);
  assert.equal(findTab("/ops/wms")?.href, "/ops/wms");
  assert.equal(findTab("/ops/unknown"), undefined);
});

// TP-BH1-08（画面）: 内訳書は API の表示値を出し、小計を画面で計算しない
test("TP-BH1-08 内訳書は小計を画面で計算しない", () => {
  const page = read("app/ops/quotes/[id]/print/page.tsx");
  assert.doesNotMatch(page, /work_cost_per_unit_jpy \* doc\.monthly_qty/);
  assert.match(page, /monthly_work_jpy/);
  assert.match(page, /doc\.shown\./);
});

// TP-BH1-03（画面）: 作成日は見積番号と同じサーバーの日付を出す
test("TP-BH1-03 内訳書の作成日は quote_date を出す", () => {
  const page = read("app/ops/quotes/[id]/print/page.tsx");
  assert.match(page, /doc\.quote_date/);
});
