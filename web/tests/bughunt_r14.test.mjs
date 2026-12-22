// バグ報告 第14回（TP-BH14）の画面側のテスト。docs/TEST_PLAN.md §36。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("TP-BH14-01・08 value_error は API の日本語の理由を出し、『数字を確かめて』や英語の項目名を出さない", async () => {
  const { formatApiDetail } = await import("../lib/apiMessages.ts");
  const email = [{ type: "value_error", loc: ["body", "email"], msg: "Value error, メールの形が正しくありません" }];
  const t = formatApiDetail(email, "Unprocessable Entity");
  assert.equal(t, "メールの形が正しくありません");
  assert.doesNotMatch(t, /数字を確かめて/);
  assert.doesNotMatch(t, /email/);
  const url = [{ type: "value_error", loc: ["body", "base_url"],
    msg: "Value error, リンクの頭は http:// か https:// にしてください" }];
  assert.equal(formatApiDetail(url, "x"), "リンクの頭は http:// か https:// にしてください");
  // 同じ理由が2つなら1回だけ
  assert.equal(formatApiDetail([...email, ...email], "x"), "メールの形が正しくありません");
  // 数の欄は従来どおり（TP-BH2-02・TP-BH5-02）
  assert.match(formatApiDetail([{ type: "less_than_equal", loc: ["body", "qty"] }], "x"), /数字を確かめてください（項目: qty）/);
  // 数でも value_error でもない入力チェックで「数字を確かめて」と言わない
  const missing = formatApiDetail([{ type: "missing", loc: ["body", "name"], msg: "Field required" }], "x");
  assert.equal(missing, "入力の値を確かめてください");
  // 文字数は従来どおり
  assert.equal(
    formatApiDetail([{ type: "string_too_long", loc: ["body", "name"], ctx: { max_length: 100 } }], "x"),
    "名前は100文字までにしてください",
  );
});

test("TP-BH14-03 画面のエラーに「API 404: 」を付けない（ApiError の文は detail だけ）", () => {
  const api = read("lib/api.ts");
  assert.doesNotMatch(api, /`API \$\{res\.status\}: /);
  assert.match(api, /new ApiError\(res\.status, detail, body\)/);
  // 内訳書・ops 共通の帯は e.message をそのまま出す（頭が付かないので、そのままで日本語だけになる）
  const print = read("app/ops/quotes/[id]/print/page.tsx");
  assert.match(print, /e\.message/);
});

test("TP-BH14-05 見積の結果の3つの欄の表示の和は『1個あたり原価』の表示と、明細の和は作業原価の表示と合う", async () => {
  const { quoteShownParts, yen2 } = await import("../lib/format.ts");
  const cents = (s) => Math.round(Number(s.replace(/[¥,]/g, "")) * 100);
  // 報告の例: 作業 10.125・保管 5.125・配送 0、1個あたり 15.25
  const r = quoteShownParts([10.125, 5.125, 0], 15.25, [10.125]);
  assert.deepEqual(r.parts.map(yen2), ["¥10.13", "¥5.12", "¥0"]);
  assert.deepEqual(r.lines.map(yen2), ["¥10.13"]);
  const cases = [
    [[10.125, 5.125, 0], 15.25, [10.125]],
    [[3.335, 1.115, 0.225], 4.675, [1.1117, 1.1117, 1.1116]],
    [[1.005, 1.005, 1.005], 3.015, [0.5025, 0.5025]],
    [[2.675, 0, 0], 2.675, [2.675]],
  ];
  for (const [parts, per, lines] of cases) {
    const out = quoteShownParts(parts, per, lines);
    const sum = out.parts.reduce((a, v) => a + cents(yen2(v)), 0);
    assert.equal(sum, cents(yen2(per)), JSON.stringify([parts, out.parts]));
    const ls = out.lines.reduce((a, v) => a + cents(yen2(v)), 0);
    assert.equal(ls, cents(yen2(out.parts[0])), JSON.stringify([lines, out.lines]));
    out.parts.forEach((v, i) => assert.ok(Math.abs(v - parts[i]) < 0.01 + 1e-9));
  }
  // 壊れた値（null）はそのまま
  const nul = quoteShownParts([null, 1, 0], 1, [null]);
  assert.equal(nul.parts[0], null);
  assert.equal(nul.lines[0], null);
  const page = read("app/ops/page.tsx");
  assert.match(page, /quoteShownParts\(/);
  assert.match(page, /yen2\(shown\.lines\[i\]\)/);
});

test("TP-BH14-06 棚の置ける品目数は 1〜1,000（画面も確かめる）", () => {
  const page = read("app/ops/slotting/page.tsx");
  assert.match(page, /const LOCATION_CAPACITY_MAX = 1000;/);
  assert.equal((page.match(/max=\{LOCATION_CAPACITY_MAX\}/g) ?? []).length, 2);
  assert.match(page, /capN <= LOCATION_CAPACITY_MAX/);
});

test("TP-BH14-02 取込の画面は『登録すると反映されます』だけで終わらず、どこに反映されるかを書く", () => {
  const wms = read("app/ops/wms/page.tsx");
  assert.doesNotMatch(wms, /（見積もり画面②で登録すると反映されます）/);
  assert.match(wms, /日次ダッシュボードの原価に反映されます/);
});
