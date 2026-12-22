// 作業ごとの「振り分けの数値が未入力です」の注意（TP-BH8-02）。
// 費目の配分（api/app/engines/cost.py の allocate）では、空欄は「その作業は使わない（0）」として
// 扱える。注意を出すのは、その費目が作業時間での代わりの配分（fallback_time）になっているときだけ。
// - 数値を入れた作業に月の処理回数がない → その作業に「月の処理回数がわからない」と出す
// - どの作業にも数値がない → 月の処理回数がある作業にだけ「未入力」と出す
//   （月の処理回数がない作業に数値を入れると、かえって代わりの配分になるため案内しない）
import type { Activity, ChargeRate } from "./types";

export interface DriverField {
  key: string;
  basis: string | null;
  label: string;
}

type Row = Pick<Activity, "id" | "drivers">;

function driverValue(a: Row, key: string): number {
  const v = (a.drivers as Record<string, number | null | undefined> | null)?.[key];
  return typeof v === "number" && Number.isFinite(v) && v > 0 ? v : 0;
}

export function driverHints(
  a: Row,
  activities: Row[],
  rate: Pick<ChargeRate, "allocations" | "per_activity"> | null,
  fields: DriverField[],
): string[] {
  if (!rate) return [];
  const vol = new Map(rate.per_activity.map((p) => [p.activity_id, p.monthly_volume]));
  const hasVolume = (x: Row) => {
    const v = vol.get(x.id);
    return typeof v === "number" && v > 0;
  };
  const hints: string[] = [];
  const seen = new Set<string>();
  for (const p of rate.allocations) {
    if (p.method !== "fallback_time" || seen.has(p.basis)) continue;
    seen.add(p.basis);
    const f = fields.find((x) => x.basis === p.basis);
    if (!f) continue;
    const mine = driverValue(a, f.key);
    if (mine > 0 && !hasVolume(a)) {
      hints.push(
        `月の処理回数がわからないため、${f.label}で振り分けられません（今は作業時間で振り分け中）。月の処理回数を入れるか、${f.label}を空にしてください`,
      );
    } else if (mine === 0 && hasVolume(a) && !activities.some((x) => driverValue(x, f.key) > 0)) {
      hints.push(`${f.label}が未入力です（今は作業時間で振り分け中）`);
    }
  }
  return hints;
}
