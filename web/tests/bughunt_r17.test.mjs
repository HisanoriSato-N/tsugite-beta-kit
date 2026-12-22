// バグ報告 第17回（TP-BH17）の画面側のテスト。docs/TEST_PLAN.md §39。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("TP-BH17-01 ダッシュボードは、センターの時給が変わったら読み直す（/ops と同じ）", () => {
  const page = read("app/ops/dashboard/page.tsx");
  assert.match(page, /const \{[^}]*\bcenter\b[^}]*\} = useOpsCenter\(\)/);
  assert.match(page, /const hourlyRate = center\?\.hourly_rate_jpy;/);
  // 読み込みの effect の依存に時給を入れる（時給を保存すると getDashboard を呼び直す）
  assert.match(page, /load\(\);\s*\}, \[load, hourlyRate\]\);/);
});

test("TP-BH17-02 割当の「1人ずつ選ぶ」に休止中の人も出し、全員が休止中なら正しく案内する", async () => {
  const { assignableLearners, assignEmptyText } = await import("../lib/learning.ts");
  const a = { id: "a", name: "田中", team: "A班", active: true };
  const b = { id: "b", name: "鈴木", team: null, active: false };
  const c = { id: "c", name: "佐藤", team: "B班", active: true };
  // 在籍中の人を先に、休止中の人はあとに（休止と分かる印をつける）
  assert.deepEqual(assignableLearners([b, a, c]).map((x) => [x.id, x.paused]), [
    ["a", false], ["c", false], ["b", true],
  ]);
  assert.equal(assignEmptyText([]), "名簿に人がいません。「名簿」タブで先に登録してください。");
  const onlyPaused = assignEmptyText([b]);
  assert.match(onlyPaused, /在籍中の人がいません/);
  assert.match(onlyPaused, /休止中の人は「1人ずつ選ぶ」で選べます/);
  assert.doesNotMatch(onlyPaused, /名簿に人がいません/);
  assert.equal(assignEmptyText([a, b]), null);
  const tab = read("components/learning/AssignTab.tsx");
  assert.match(tab, /assignableLearners\(learners\)/);
  assert.match(tab, /assignEmptyText\(learners\)/);
  assert.match(tab, /（休止）/);
  // 全員が休止中でも、人を選ぶ欄を全部は隠さない
  assert.doesNotMatch(tab, /active\.length === 0 \? \(/);
});

test("TP-BH17-03 結果画面の作業原価・保管費・配送費・明細は、内訳書と同じ規則で端数を配る", async () => {
  const { quoteShownParts } = await import("../lib/format.ts");
  // 報告の例1: 内訳書（api test_tp_bh17_03）は 作業 1.00・保管 1.01・配送 1.00・明細 1.00
  let r = quoteShownParts([1.004, 1.004, 1.004], 3.012, [1.004]);
  assert.deepEqual(r.parts, [1, 1.01, 1]);
  assert.deepEqual(r.lines, [1]);
  // 報告の例2: 内訳書は 作業 3.00・保管 1.01・配送 0・明細 3.00
  r = quoteShownParts([3.0049, 1.0048, 0], 4.0097, [3.0049]);
  assert.deepEqual(r.parts, [3, 1.01, 0]);
  assert.deepEqual(r.lines, [3]);
  // 作業原価は四捨五入で固定（1.005 → 1.01。内訳書の price_to_sen と同じ）
  r = quoteShownParts([1.005, 0.5, 0.25], 1.755, [0.6, 0.405]);
  assert.deepEqual(r.parts, [1.01, 0.5, 0.25]);
  assert.deepEqual(r.lines, [0.6, 0.41]);
  // TP-BH14-05 の例も内訳書と同じ（10.13・5.12・0）
  r = quoteShownParts([10.125, 5.125, 0], 15.25, [10.125]);
  assert.deepEqual(r.parts, [10.13, 5.12, 0]);
});

test("TP-BH17-07 品目の容積は、読めない値なら保存せずに知らせ、空欄のときだけ消す", async () => {
  const { readItemVolume } = await import("../lib/inputs.ts");
  const bad = readItemVolume("C-310", "0.05e");
  assert.equal(bad.ok, false);
  assert.equal(bad.error, "C-310 の容積は 0 より大きい数字で入れてください。");
  assert.equal(readItemVolume("C-310", "0").ok, false);
  assert.equal(readItemVolume("C-310", "-1").ok, false);
  assert.deepEqual(readItemVolume("C-310", ""), { ok: true, value: null });
  assert.deepEqual(readItemVolume("C-310", "  "), { ok: true, value: null });
  assert.deepEqual(readItemVolume("C-310", "０．０５"), { ok: true, value: 0.05 });
  assert.deepEqual(readItemVolume("C-310", "0.03"), { ok: true, value: 0.03 });
  const panel = read("components/ops/ItemVolumePanel.tsx");
  // type=number は打ちかけの値で value が "" になり、空欄と見分けられない
  assert.doesNotMatch(panel, /type="number"/);
  assert.match(panel, /inputMode="decimal"/);
  assert.match(panel, /readItemVolume\(i\.item_code, d\.volume\)/);
  assert.doesNotMatch(panel, /Number\(v\)/);
});

test("TP-BH17-08 振り分けの数値は、読めない値ならエラーで保存せず、全角数字も読む", async () => {
  const { readDrivers } = await import("../lib/inputs.ts");
  const fields = [
    { key: "area_m2", label: "面積" },
    { key: "monthly_volume", label: "月の処理回数" },
  ];
  const bad = readDrivers(fields, { area_m2: "1.5e", monthly_volume: "" });
  assert.equal(bad.ok, false);
  assert.equal(bad.error, "面積は0以上の数で入力してください");
  assert.deepEqual(readDrivers(fields, { area_m2: "１２０", monthly_volume: "" }), {
    ok: true, drivers: { area_m2: 120 },
  });
  assert.deepEqual(readDrivers(fields, { area_m2: "", monthly_volume: " " }), { ok: true, drivers: {} });
  assert.equal(readDrivers(fields, { area_m2: "-3", monthly_volume: "" }).ok, false);
  const form = read("components/ops/ActivityDriversForm.tsx");
  assert.doesNotMatch(form, /type="number"/);
  assert.match(form, /inputMode="decimal"/);
  assert.match(form, /readDrivers\(DRIVER_FIELDS, draft\)/);
  assert.doesNotMatch(form, /Number\(raw\)/);
});

test("TP-BH17-09 ABC の出荷数の合計は構成比と同じ母数。返品を引いた数は別に出す", async () => {
  const { abcNetNote } = await import("../lib/dashboardText.ts");
  assert.equal(abcNetNote({ total_qty: 14, net_qty: -1 }), "返品・訂正を引くと -1 です（構成比には入れていません）");
  assert.equal(abcNetNote({ total_qty: 10, net_qty: 10 }), null);
  assert.equal(abcNetNote({ total_qty: 10 }), null); // 古い API
  const page = read("app/ops/abc/page.tsx");
  assert.match(page, /abcNetNote\(data\)/);
  const types = read("lib/types.ts");
  assert.match(types, /net_qty\?: number;/);
});
