// バグ報告 第18回（TP-BH18）の画面側のテスト。docs/TEST_PLAN.md §40。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("TP-BH18-01 センターの選択欄は、スマホ幅でも名前が読める幅を保ち、操作は次の行へ折り返す", () => {
  const layout = read("app/ops/layout.tsx");
  const label = layout.match(/<label className="([^"]*)">\s*<span className="[^"]*">センター<\/span>/);
  assert.ok(label, "センターの選択欄の枠が見つからない");
  // 最小幅（16rem）を持ち、足りなければ操作群が次の行へ折り返す（min-w-0 で 26px までつぶれない）
  assert.match(label[1], /min-w-\[16rem\]/);
  assert.match(label[1], /flex-1/);
  assert.doesNotMatch(label[1], /(^|\s)min-w-0(\s|$)/);
});

test("TP-BH18-04 作業ごとの単価の『月の回数』は注記と同じ出し方（整数に丸めない）", async () => {
  const { monthlyVolumeText } = await import("../lib/format.ts");
  assert.equal(monthlyVolumeText(0.4), "0.4");
  assert.equal(monthlyVolumeText(99.6), "99.6");
  assert.equal(monthlyVolumeText(99.99), "99.9");
  assert.equal(monthlyVolumeText(0.04), "0.04");
  assert.equal(monthlyVolumeText(0.0005), "0.001未満");
  assert.equal(monthlyVolumeText(10), "10");
  assert.equal(monthlyVolumeText(0), "0");
  assert.equal(monthlyVolumeText(150.4), "150");
  assert.equal(monthlyVolumeText(1234.6), "1,235");
  assert.equal(monthlyVolumeText(null), "—");
  const comp = read("components/ops/AllocationBreakdown.tsx");
  assert.match(comp, /monthlyVolumeText\(a\.monthly_volume\)/);
  assert.doesNotMatch(comp, /num\(Math\.round\(a\.monthly_volume\)\)/);
});
