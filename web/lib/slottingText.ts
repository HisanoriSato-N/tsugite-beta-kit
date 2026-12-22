// 棚最適化の「移し替えをすすめる品目」の説明文（純粋関数。node --test で直接読む）。

const n1 = (v: number): string => v.toLocaleString("ja-JP", { maximumFractionDigits: 1 });

/**
 * 計算に使った日数を出す（TP-BH12-06）。API は 1日あたりの回数 = 頻度 ÷ 稼働日数（period_work_days）、
 * 効果を見る日数のうちの稼働日 = horizon_days × 稼働曜日数 ÷ 7 で出す（TP-BH11-06）。
 * 暦日（period_days）を出すと、画面の数で検算しても合わない。
 * 稼働日が返らない（古い応答）ときは従来どおり暦日で書く。
 */
export function slottingDaysText(
  params: Record<string, unknown> | undefined,
  periodDays: number,
): { horizon: string; basis: string } {
  const horizon = Number(params?.horizon_days ?? 30);
  const work = Number(params?.period_work_days);
  const perWeek = Number(params?.work_days_per_week);
  if (!Number.isFinite(work) || work <= 0 || !Number.isFinite(perWeek) || perWeek <= 0) {
    return {
      horizon: `${n1(horizon)} 日分`,
      basis: `出荷データ ${n1(periodDays)} 日分から1日あたりの回数を出しています。`,
    };
  }
  const horizonWork = (horizon * perWeek) / 7;
  const horizonText = perWeek >= 7 ? `${n1(horizon)} 日分` : `${n1(horizon)} 日（うち稼働日 ${n1(horizonWork)} 日）`;
  const basis =
    work === periodDays
      ? `出荷データ ${n1(work)} 日分から1日あたりの回数を出しています。`
      : `出荷データの稼働日 ${n1(work)} 日分（暦日 ${n1(periodDays)} 日）から1日あたりの回数を出しています。`;
  return { horizon: horizonText, basis };
}
