// 日時の表示（M2）。API の日時は UTC の "Z" 付き（例 "2026-10-25T21:02:00Z"）。
// 画面はブラウザの場所に関係なく、日本時間（Asia/Tokyo）で出す。
// タイムゾーンのない値（古い API・"2026-10-25T21:02:00"）は UTC とみなす（ローカル時刻として読まない）。
// 空・読めない値は「—」。

const TZ = "Asia/Tokyo";

type S = string | null | undefined;

/** ISO の日時 → Date。タイムゾーンなしは UTC とみなす。読めなければ null。 */
export function parseUtc(iso: S): Date | null {
  if (!iso) return null;
  const s = iso.trim();
  const hasTime = /T\d{2}:\d{2}/.test(s) || / \d{2}:\d{2}/.test(s);
  const hasZone = /(Z|[+-]\d{2}:?\d{2})$/i.test(s);
  const d = new Date(hasTime && !hasZone ? `${s.replace(" ", "T")}Z` : s);
  return Number.isNaN(d.getTime()) ? null : d;
}

function parts(iso: S): Record<string, string> | null {
  const d = parseUtc(iso);
  if (!d) return null;
  const out: Record<string, string> = {};
  for (const p of new Intl.DateTimeFormat("ja-JP", {
    timeZone: TZ,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(d)) {
    out[p.type] = p.value;
  }
  return out;
}

/** 日本時間の日付 '2026/10/26'（見積の内訳書の作成日と同じ形）。 */
export function jstDate(iso: S): string {
  const p = parts(iso);
  return p ? `${p.year}/${p.month}/${p.day}` : "—";
}

/** 日本時間の日時 '2026/10/26 06:02'。 */
export function jstDateTime(iso: S): string {
  const p = parts(iso);
  return p ? `${p.year}/${p.month}/${p.day} ${p.hour}:${p.minute}` : "—";
}

/** 日本時間の月日と時刻 '10/26 06:02'（表の中の短い形）。 */
export function jstMonthDayTime(iso: S): string {
  const p = parts(iso);
  return p ? `${Number(p.month)}/${Number(p.day)} ${p.hour}:${p.minute}` : "—";
}

/**
 * 日本時間で「その日を含む週の月曜」'2026-10-26'。販促の週（API が月曜に丸めて保存する）と比べる基準（TP-BH20-07）。
 * 日本時間は夏時間がないので、9時間進めた UTC の日付で曜日を数える。
 */
export function jstWeekMonday(now: Date = new Date()): string {
  const j = new Date(now.getTime() + 9 * 3600 * 1000);
  const back = (j.getUTCDay() + 6) % 7; // 月曜 0 … 日曜 6
  j.setUTCDate(j.getUTCDate() - back);
  return j.toISOString().slice(0, 10);
}
