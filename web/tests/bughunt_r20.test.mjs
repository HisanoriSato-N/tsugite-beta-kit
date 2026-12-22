// バグ報告 第20回（TP-BH20）の画面側のテスト。docs/TEST_PLAN.md §42。
// 実行: npm test（node --test。追加の依存なし）
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("TP-BH20-01 受講ページは、正解・解説を出す /manuals/{id} へ案内せず、動画はページの中で見せる", () => {
  const src = read("app/learn/[aid]/page.tsx");
  assert.doesNotMatch(src, /href=\{`\/manuals\//);
  assert.doesNotMatch(src, /動画つきで見る/);
  assert.match(src, /getManualVideo\(v\.manual_id\)/);
  assert.match(src, /<video/);
  // 受講ページで使うクイズは正解を持たない受講者用 API だけ
  assert.doesNotMatch(src, /\bgetQuiz\(/);
  assert.match(src, /serverGraded/);
});

test("TP-BH20-02 準備状況は、いま選んでいるセンターのものだけを使う", async () => {
  const { readinessFor } = await import("../lib/centerList.ts");
  const a = { center_id: "A", shipments: 0 };
  const b = { center_id: "B", shipments: 800 };
  assert.equal(readinessFor(a, "B"), null);   // 前のセンターの応答が後から届いても使わない
  assert.equal(readinessFor(b, "B"), b);
  assert.equal(readinessFor(null, "B"), null);
  assert.equal(readinessFor(b, ""), null);
  const src = read("components/ops/OpsCenterContext.tsx");
  assert.match(src, /readiness:\s*readinessFor\(readiness,\s*centerId\)/);
  assert.match(src, /readinessGate\.isLatest\(token\)/);
});

test("TP-BH20-03 センターを続けて切り替えても、前のセンターの作業・費目・棚で上書きしない", async () => {
  const { createLatestGate } = await import("../lib/latest.ts");
  const g = createLatestGate();
  const ta = g.begin(); // センター A への依頼
  const tb = g.begin(); // センター B への依頼
  assert.equal(g.isLatest(ta), false); // A の応答が後から届いても反映しない
  assert.equal(g.isLatest(tb), true);
  for (const p of ["app/ops/page.tsx", "app/ops/slotting/page.tsx"]) {
    const src = read(p);
    assert.match(src, /createLatestGate\(\)/, p);
    assert.match(src, /loadGate\.isLatest\(token\)/, p);
  }
  // 見積画面は、反映の前に必ず確かめる
  const ops = read("app/ops/page.tsx");
  assert.ok(ops.indexOf("if (!loadGate.isLatest(token)) return;") < ops.indexOf("setActivities(a);"));
});

test("TP-BH20-07 予測がないとき、今週の販促も「これからの予定」に出す（基準は日本時間の週の月曜）", async () => {
  const { jstWeekMonday } = await import("../lib/datetime.ts");
  assert.equal(jstWeekMonday(new Date("2026-10-28T03:00:00Z")), "2026-10-26"); // 水曜
  assert.equal(jstWeekMonday(new Date("2026-10-26T00:00:00Z")), "2026-10-26"); // 月曜 9時
  assert.equal(jstWeekMonday(new Date("2026-10-25T14:59:00Z")), "2026-10-19"); // 日曜 23:59（日本時間）
  assert.equal(jstWeekMonday(new Date("2026-10-25T15:00:00Z")), "2026-10-26"); // 月曜 0時（日本時間）
  assert.equal(jstWeekMonday(new Date("2026-11-01T10:00:00Z")), "2026-10-26"); // 日曜
  const src = read("app/ops/forecast/page.tsx");
  assert.match(src, /asOfWeek \?\? jstWeekMonday\(\)/);
  assert.doesNotMatch(src, /new Date\(\)\.toISOString\(\)\.slice\(0, 10\)/);
});
