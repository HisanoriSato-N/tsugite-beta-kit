// バグ報告 第8回（TP-BH8）の画面側の再現テスト。docs/TEST_PLAN.md §21。
// 実行: npm test（node --test。追加の依存なし。lib/*.ts は Node の型除去で直接読む）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

// --------------------------------------------------------------------------
// TP-BH8-01: 使用中の作業コードを選んで取り込むと、取り込んだ作業が見積に一度も使われない
// --------------------------------------------------------------------------
const ACTS = [
  { id: "a1", code: "PICK-CASE", name: "ケースピッキング", created_at: "2026-10-01T00:00:00" },
  { id: "a2", code: "PACK", name: "梱包", created_at: "2026-10-02T00:00:00" },
  { id: "a3", code: "PICK-CASE", name: "包装作業", created_at: "2026-10-03T00:00:00" },
];

test("TP-BH8-01 使用中のコードの持ち主・見積に使われない作業がわかる", async () => {
  const { codeOwner, shadowedBy, codeTakenMessage } = await import("../lib/activityCodes.ts");
  assert.equal(codeOwner("PICK-CASE", ACTS)?.id, "a1");
  assert.equal(codeOwner("PICK-CASE", ACTS, "a1")?.id, "a3"); // 自分は除く
  assert.equal(codeOwner("PICK-PIECE", ACTS), null);
  assert.equal(codeOwner("  ", ACTS), null);
  assert.equal(shadowedBy(ACTS[2], ACTS)?.id, "a1"); // 後から足した方は使われない
  assert.equal(shadowedBy(ACTS[0], ACTS), null);
  assert.equal(shadowedBy(ACTS[1], ACTS), null);
  assert.equal(
    codeTakenMessage("PICK-CASE", ACTS[0]),
    "PICK-CASE はもう『ケースピッキング』で登録があります。見積に使うのは1つだけです。置き換えますか？",
  );
});

test("TP-BH8-01 取り込み: 使用中のコードは、置き換えるか付けないかを選ぶまで取り込まない", () => {
  const f = read("components/ops/ManualImportForm.tsx");
  assert.doesNotMatch(f, /usedCodes/);
  assert.match(f, /const owner = code \? codeOwner\(code, activities\) : null;/);
  assert.match(f, /const needChoice = owner != null && onTaken == null;/);
  assert.match(f, /disabled=\{busy \|\| !manualId \|\| needChoice\}/);
  assert.match(f, /if \(owner\) patch\.replace_code = true;/);
  assert.match(f, /codeTakenMessage\(code, owner\)/);
  assert.match(f, /コードを付けずに足す（見積には使われません）/);
  // コードを選び直したら選択をやり直す
  assert.match(f, /setCode\(e\.target\.value\);\s*setOnTaken\(null\);/);
});

test("TP-BH8-01 編集: 使用中のコードに変えるときも同じく選ばせる", () => {
  const f = read("components/ops/ActivityEditForm.tsx");
  assert.match(f, /codeOwner\(newCode, activities, activity\.id\)/);
  assert.match(f, /disabled=\{busy \|\| needChoice\}/);
  assert.match(f, /if \(owner && onTaken === "replace"\) payload\.replace_code = true;/);
  assert.match(f, /code: keepCode \? activity\.code : newCode \|\| null,/);
  const page = read("app/ops/page.tsx");
  assert.match(page, /<ActivityEditForm\s+activity=\{a\}\s+activities=\{activities\}/);
  assert.match(page, /<ManualImportForm\s+centerId=\{centerId\}\s+activities=\{activities\}/);
  // 前からある重なり（同じコードが2件）も一覧で知らせる
  assert.match(page, /shadowedBy\(a, activities\)/);
  assert.match(page, /この作業は見積に使われません/);
  assert.match(read("lib/types.ts"), /replace_code\?: boolean;/);
});

// --------------------------------------------------------------------------
// TP-BH8-02: サンプルの作業一覧に「〇〇が未入力です」が14件。言われたとおり入れると代わりの配分に戻る
// --------------------------------------------------------------------------
const FIELDS = [
  { key: "area_m2", basis: "area", label: "面積" },
  { key: "runtime_h", basis: "runtime", label: "稼働時間" },
  { key: "usage", basis: "usage", label: "使用量" },
  { key: "monthly_volume", basis: null, label: "月の処理回数" },
];
const pool = (basis, method) => ({ basis, method, pool_name: basis, kind: "space", basis_label: basis,
  monthly_jpy: 1, note: null, shares: [], pool_id: null });
const vol = (id, v) => ({ activity_id: id, monthly_volume: v });
// サンプルと同じ形: フォークリフトは PICK-PALLET だけ、資材は PACK だけ、面積は全員。SPLIT は処理回数なし
const SAMPLE = [
  { id: "pallet", drivers: { area_m2: 300, runtime_h: 120 } },
  { id: "case", drivers: { area_m2: 900 } },
  { id: "pack", drivers: { area_m2: 300, usage: 9000 } },
  { id: "split", drivers: null },
];
const VOLS = [vol("pallet", 575), vol("case", 9352), vol("pack", 9946), vol("split", null)];

test("TP-BH8-02 費目が数値で配分できているときは、空欄の作業に注意を出さない", async () => {
  const { driverHints } = await import("../lib/driverHints.ts");
  const rate = { allocations: [pool("area", "driver"), pool("runtime", "driver"), pool("usage", "driver")],
    per_activity: VOLS };
  const all = SAMPLE.flatMap((a) => driverHints(a, SAMPLE, rate, FIELDS));
  assert.deepEqual(all, []); // 直す前は 稼働時間×3・使用量×3 などが出ていた
  assert.deepEqual(driverHints(SAMPLE[0], SAMPLE, null, FIELDS), []);
});

test("TP-BH8-02 月の処理回数がない作業に数値を入れて代わりの配分になったら、その作業にだけ原因を出す", async () => {
  const { driverHints } = await import("../lib/driverHints.ts");
  const acts = SAMPLE.map((a) => (a.id === "split" ? { ...a, drivers: { area_m2: 10 } } : a));
  const rate = { allocations: [pool("area", "fallback_time"), pool("runtime", "driver")], per_activity: VOLS };
  const split = driverHints(acts[3], acts, rate, FIELDS);
  assert.equal(split.length, 1);
  assert.match(split[0], /月の処理回数がわからないため、面積で振り分けられません/);
  assert.match(split[0], /月の処理回数を入れるか、面積を空にしてください/);
  for (const a of acts.slice(0, 3)) assert.deepEqual(driverHints(a, acts, rate, FIELDS), []);
});

test("TP-BH8-02 どの作業にも数値がなく代わりの配分のときは、処理回数がある作業にだけ未入力を出す", async () => {
  const { driverHints } = await import("../lib/driverHints.ts");
  const acts = SAMPLE.map((a) => ({ ...a, drivers: null }));
  const rate = { allocations: [pool("area", "fallback_time")], per_activity: VOLS };
  assert.deepEqual(driverHints(acts[0], acts, rate, FIELDS), ["面積が未入力です（今は作業時間で振り分け中）"]);
  assert.deepEqual(driverHints(acts[3], acts, rate, FIELDS), []); // SPLIT には案内しない
  const page = read("app/ops/page.tsx");
  assert.match(page, /driverHints\(a, activities, rate, DRIVER_FIELDS\)/);
  assert.doesNotMatch(page, /driverBases/);
});

// --------------------------------------------------------------------------
// TP-BH8-04: 一覧の「欠品のおそれ 4品目」と、「欠品しそうな週」が入った8行がずれる
// --------------------------------------------------------------------------
test("TP-BH8-04 欠品のおそれのカードに、予測期間内の欠品予定の数も出す", () => {
  const page = read("app/ops/forecast/page.tsx");
  assert.match(page, /stockoutNote\(run\.stockout_items, c\.danger \?\? 0, run\.horizon_weeks\)/);
  assert.match(page, /週のうちに欠品の予定は \$\{all\} 品目（ほか \$\{all - danger\} 品目は発注で間に合う）/);
  assert.match(read("lib/types.ts"), /stockout_items\?: number;/);
});
