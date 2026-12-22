// 需要予測（W2）の画面で共有する小さな部品: 判定バッジ・欠品を許す割合の選択・週の表示・人時の棒グラフ。

import type { ForecastStatus, ServiceLevel } from "@/lib/types";

const STATUS_STYLE: Record<ForecastStatus, { cls: string; dot: string }> = {
  danger: { cls: "border-red-200 bg-red-50 text-red-700", dot: "bg-red-500" },
  order: { cls: "border-amber-200 bg-amber-50 text-amber-800", dot: "bg-amber-400" },
  excess: { cls: "border-sky-200 bg-sky-50 text-sky-800", dot: "bg-sky-500" },
  ok: { cls: "border-emerald-200 bg-emerald-50 text-emerald-800", dot: "bg-emerald-500" },
  unknown: { cls: "border-slate-200 bg-slate-50 text-slate-600", dot: "bg-slate-400" },
};

export const STATUS_TEXT: Record<ForecastStatus, string> = {
  danger: "欠品のおそれ",
  order: "発注準備",
  excess: "在庫過多",
  ok: "問題なし",
  unknown: "要確認",
};

export function statusStyle(s: ForecastStatus) {
  return STATUS_STYLE[s] ?? STATUS_STYLE.unknown;
}

export function StatusBadge({ status, label }: { status: ForecastStatus; label?: string }) {
  const s = statusStyle(status);
  return (
    <span
      className={`inline-flex items-center gap-1 whitespace-nowrap rounded border px-1.5 py-0.5 text-xs font-bold ${s.cls}`}
    >
      <span className={`inline-block h-1.5 w-1.5 rounded-full ${s.dot}`} />
      {label ?? STATUS_TEXT[status]}
    </span>
  );
}

export const SERVICE_LEVELS: { value: ServiceLevel; label: string }[] = [
  { value: 90, label: "10%" },
  { value: 95, label: "5%" },
  { value: 98, label: "2%" },
];

export function toServiceLevel(v: string | null | undefined): ServiceLevel {
  return v === "90" ? 90 : v === "98" ? 98 : 95;
}

/** 欠品を許す割合（= 100 − サービス水準）のラジオ。 */
export function ServiceLevelPicker({
  value,
  onChange,
}: {
  value: ServiceLevel;
  onChange: (v: ServiceLevel) => void;
}) {
  return (
    <fieldset className="flex flex-wrap items-center gap-2 text-sm">
      <legend className="sr-only">欠品を許す割合</legend>
      <span className="text-slate-500">欠品を許す割合</span>
      {SERVICE_LEVELS.map((o) => (
        <label
          key={o.value}
          className={`cursor-pointer rounded-md border px-3 py-1.5 ${
            value === o.value
              ? "border-opbox-bar bg-opbox-bg font-bold text-opbox-bar"
              : "border-slate-300 text-slate-600"
          }`}
        >
          <input
            type="radio"
            name="service-level"
            value={o.value}
            checked={value === o.value}
            onChange={() => onChange(o.value)}
            className="sr-only"
          />
          {o.label}
        </label>
      ))}
    </fieldset>
  );
}

/** 'YYYY-MM-DD' → 'M/D'。 */
export function md(iso: string | null | undefined): string {
  if (!iso) return "—";
  const [, m, d] = iso.split("-");
  return m && d ? `${Number(m)}/${Number(d)}` : iso;
}

/** 数量（小数1桁まで、3桁区切り）。 */
export function qty(n: number | null | undefined): string {
  return n == null || Number.isNaN(n)
    ? "—"
    : n.toLocaleString("ja-JP", { maximumFractionDigits: 1 });
}

/** 週別の必要人時（棒）と人日（棒の上の数字）。 */
export function LaborBars({
  weeks,
  hours,
  personDays,
  height = 160,
}: {
  weeks: string[];
  hours: number[];
  personDays: number[];
  height?: number;
}) {
  const n = weeks.length;
  if (n === 0) return null;
  const W = 640;
  const pad = { l: 8, r: 8, t: 22, b: 22 };
  const max = Math.max(1, ...hours);
  const bw = (W - pad.l - pad.r) / n;
  const ih = height - pad.t - pad.b;
  return (
    <svg
      viewBox={`0 0 ${W} ${height}`}
      className="h-auto w-full"
      role="img"
      aria-label="週ごとの必要人時"
    >
      {hours.map((h, i) => {
        const bh = (h / max) * ih;
        const x = pad.l + i * bw;
        return (
          <g key={weeks[i]}>
            <rect
              x={x + bw * 0.15}
              y={pad.t + ih - bh}
              width={bw * 0.7}
              height={Math.max(0, bh)}
              rx={2}
              className="fill-opbox-bar"
              opacity={0.85}
            >
              <title>{`${md(weeks[i])} の週: ${h.toFixed(1)} 時間（${personDays[i]?.toFixed(1)} 人日）`}</title>
            </rect>
            <text
              x={x + bw / 2}
              y={pad.t + ih - bh - 4}
              textAnchor="middle"
              className="fill-slate-600"
              fontSize={10}
            >
              {personDays[i]?.toFixed(1)}
            </text>
            <text
              x={x + bw / 2}
              y={height - 6}
              textAnchor="middle"
              className="fill-slate-500"
              fontSize={10}
            >
              {md(weeks[i])}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
