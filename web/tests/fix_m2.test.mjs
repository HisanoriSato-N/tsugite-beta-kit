// M2（日時が日本時間と1日ずれる）の画面側のテスト。docs/TEST_PLAN.md §23。
// 実行: npm test（node --test。追加の依存なし）
// どのタイムゾーンの PC で動かしても、日本時間で出ることを確かめる（TZ を変えて子プロセスでも実行）。
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

// [API の値, 日付, 日時, 月日時刻]。日本時間 0:00〜8:59 は UTC では前日。
const CASES = [
  ["2026-10-25T14:59:59Z", "2026/10/25", "2026/10/25 23:59", "10/25 23:59"],
  ["2026-10-25T15:00:00Z", "2026/10/26", "2026/10/26 00:00", "10/26 00:00"],
  ["2026-10-25T21:02:00Z", "2026/10/26", "2026/10/26 06:02", "10/26 06:02"],
  ["2026-10-25T23:59:59.999Z", "2026/10/26", "2026/10/26 08:59", "10/26 08:59"],
  ["2026-10-26T00:00:00Z", "2026/10/26", "2026/10/26 09:00", "10/26 09:00"],
  ["2026-10-26T06:02:00+09:00", "2026/10/26", "2026/10/26 06:02", "10/26 06:02"],
  // タイムゾーンなし（古い応答）は UTC とみなす。ローカル時刻として読まない
  ["2026-10-25T21:02:00", "2026/10/26", "2026/10/26 06:02", "10/26 06:02"],
  ["2026-10-25 21:02:00.123456", "2026/10/26", "2026/10/26 06:02", "10/26 06:02"],
];

test("M2 日時: 日本時間（Asia/Tokyo）で出す・日付の境界（日本時間 0〜9時）", async () => {
  const { jstDate, jstDateTime, jstMonthDayTime } = await import("../lib/datetime.ts");
  for (const [iso, d, dt, mdt] of CASES) {
    assert.equal(jstDate(iso), d, iso);
    assert.equal(jstDateTime(iso), dt, iso);
    assert.equal(jstMonthDayTime(iso), mdt, iso);
  }
  for (const bad of [null, undefined, "", "abc"]) {
    assert.equal(jstDate(bad), "—");
    assert.equal(jstDateTime(bad), "—");
    assert.equal(jstMonthDayTime(bad), "—");
  }
});

test("M2 日時: PC のタイムゾーンが UTC・ニューヨークでも同じ表示", () => {
  const code =
    'const m = await import("./lib/datetime.ts");' +
    'console.log([m.jstDate("2026-10-25T21:02:00Z"), m.jstMonthDayTime("2026-10-25T21:02:00")].join("|"));';
  for (const tz of ["UTC", "America/New_York", "Asia/Tokyo"]) {
    const out = execFileSync(process.execPath, ["--input-type=module", "-e", code], {
      cwd: WEB,
      env: { ...process.env, TZ: tz },
      encoding: "utf8",
    }).trim();
    assert.equal(out.split("\n").pop(), "2026/10/26|10/26 06:02", tz);
  }
});

// 日時を出す画面は、すべて lib/datetime.ts を使う（ブラウザのローカル時刻で出さない）
const SCREENS = [
  ["components/ops/QuoteHistory.tsx", /jstDate\(iso\)/],              // 見積もり履歴
  ["components/learning/LearningParts.tsx", /jstMonthDayTime\(iso\)/], // 受講管理の進み具合
  ["app/ops/wms/page.tsx", /jstDateTime\(h\.created_at\)/],           // WMS 取込の履歴
  ["app/manuals/[id]/page.tsx", /jstDate\(iso\)/],                     // マニュアルの作成日
];

test("M2 画面: 日時の表示は lib/datetime.ts（日本時間）にそろえる", () => {
  for (const [file, use] of SCREENS) {
    const f = read(file);
    assert.match(f, /from "@\/lib\/datetime"/, file);
    assert.match(f, use, file);
    assert.doesNotMatch(f, /new Date\([^)]*\)\.toLocale|toLocaleDateString\(|\.getHours\(\)|\.getDate\(\)/, file);
  }
});
