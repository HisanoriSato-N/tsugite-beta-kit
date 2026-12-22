// バグ報告 第2回（TP-BH2）の画面側の再現テスト。docs/TEST_PLAN.md §14。
// 実行: npm test（node --test。追加の依存なし。lib/*.ts は Node の型除去で直接読む）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

// TP-BH2-01: 「いま◯週」は API が数えた週数（途中までの最終週を外す）を出す
test("TP-BH2-01 短い期間の案内は API の週数を使う", async () => {
  const { shortHistoryText } = await import("../lib/apiMessages.ts");
  const msg =
    "API 400: 期間が8週より短いため予測できません（いま 7 週。あと 1 週分の出荷データが必要です）";
  const t = shortHistoryText(msg);
  assert.match(t, /あと 1 週分/);
  assert.match(t, /いま 7 週/);
  assert.equal(shortHistoryText("API 400: 出荷データがありません"), null);
  const page = read("app/ops/forecast/page.tsx");
  assert.doesNotMatch(page, /ship_weeks/, "準備状況の週数で案内を作らない");
  assert.match(page, /shortHistoryText\(error\)/);
});

// TP-BH2-02: 422 の detail（配列）を [object Object] にしない。移し替え費用は画面でも上限を見る
test("TP-BH2-02 422 の detail を読める日本語にする", async () => {
  const { formatApiDetail } = await import("../lib/apiMessages.ts");
  const detail = [
    { type: "less_than_equal", loc: ["body", "move_cost_jpy"], msg: "Input should be less than or equal to 10000000" },
  ];
  const t = formatApiDetail(detail, "Unprocessable Entity");
  assert.doesNotMatch(t, /\[object Object\]/);
  assert.match(t, /範囲の外/);
  assert.match(t, /move_cost_jpy/);
  assert.equal(formatApiDetail("見積もりが見つかりません", "Not Found"), "見積もりが見つかりません");
  assert.equal(formatApiDetail(undefined, "Bad Gateway"), "Bad Gateway");
  const api = read("lib/api.ts");
  assert.match(api, /formatApiDetail\(/);
  const page = read("app/ops/slotting/page.tsx");
  assert.match(page, /MOVE_COST_MAX = 10_000_000/);
  assert.match(page, /params\.moveCost <= MOVE_COST_MAX/);
});

// TP-BH2-03: 表示中の見積もりを履歴から消したら、結果欄も空に戻す
test("TP-BH2-03 削除した見積もりを結果欄に残さない", () => {
  const hist = read("components/ops/QuoteHistory.tsx");
  const removeBody = hist.slice(hist.indexOf("async function remove"), hist.indexOf("if (rows === null)"));
  assert.match(removeBody, /onDeleted\?\.\(q\.id\)/);
  const page = read("app/ops/page.tsx");
  assert.match(page, /onDeleted=\{\(id\) => setQuote\(\(cur\) => \(cur\?\.id === id \? null : cur\)\)\}/);
});

// TP-BH2-04: 修了証は印刷できる範囲（273×186mm）に収める
test("TP-BH2-04 修了証は A4 横1枚に収まる", () => {
  const page = read("app/learn/[aid]/certificate/page.tsx");
  const css = page.slice(page.indexOf("const PRINT_CSS"), page.indexOf("`;", page.indexOf("const PRINT_CSS")));
  assert.match(css, /@page \{ size: A4 landscape; margin: 12mm; \}/);
  assert.match(css, /\.cert-wrap \{[^}]*padding: 0 !important/);
  const h = /\.cert-sheet \{[^}]*height: (\d+)mm !important/.exec(css);
  assert.ok(h && Number(h[1]) <= 186, "枠の高さは 186mm 以下");
  const w = /\.cert-sheet \{[^}]*width: (\d+)mm !important/.exec(css);
  assert.ok(w && Number(w[1]) <= 273, "枠の幅は 273mm 以下");
  assert.match(css, /break-inside: avoid/);
  assert.match(page, /className="cert-wrap /);
});

// TP-BH2-05: 準備状況の案内は入力欄の id へ。同じページならスクロールする
test("TP-BH2-05 同じページへの案内は入力欄へスクロールする", async () => {
  const { OPS_TABS, samePageAnchor } = await import("../lib/opsNav.ts");
  const needs = new Map();
  for (const t of OPS_TABS) for (const n of t.needs) needs.set(n.key, n.href);
  assert.equal(needs.get("revenue_days"), "/ops/dashboard#revenue");
  assert.equal(needs.get("activities"), "/ops#activities");
  assert.equal(needs.get("cost_pools"), "/ops#cost-pools");
  assert.equal(needs.get("locations"), "/ops/slotting#locations");
  // どの案内先も「#id」を持ち、そのページに同じ id の欄がある
  const files = {
    "/ops": "app/ops/page.tsx",
    "/ops/dashboard": "app/ops/dashboard/page.tsx",
    "/ops/slotting": ["app/ops/slotting/page.tsx", "components/ops/ItemVolumePanel.tsx"],
  };
  for (const href of needs.values()) {
    if (!href.includes("#")) continue;
    const [path, id] = href.split("#");
    const src = [files[path]].flat().map(read).join("\n");
    assert.match(src, new RegExp(`id="${id}"`), `${href} の欄がある`);
  }
  assert.equal(samePageAnchor("/ops/dashboard", "/ops/dashboard#revenue"), "revenue");
  assert.equal(samePageAnchor("/ops/forecast", "/ops/dashboard#revenue"), null);
  assert.equal(samePageAnchor("/ops", "/ops/wms"), null);
  const list = read("components/ops/ReadinessList.tsx");
  assert.match(list, /samePageAnchor\(pathname, need\.href\)/);
  assert.match(list, /revealAnchor\(anchor\)/);
});
