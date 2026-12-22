// 「● 単体で動く」「◆ 連携が必要（それまではCSV取込）」のバッジ。
// サーバー部品（ヘッダー）からも使うので "use client" を付けない。

import type { FeatureKind } from "@/lib/opsNav";

const TEXT: Record<FeatureKind, { full: string; short: string; title: string; cls: string }> = {
  standalone: {
    full: "● 単体で動く",
    short: "●",
    title: "この画面だけで使えます。手入力やサンプルデータで試せます。",
    cls: "border-emerald-200 bg-emerald-50 text-emerald-700",
  },
  linked: {
    full: "◆ 連携が必要（それまではCSV取込）",
    short: "◆",
    title: "WMS などのデータ連携で自動化します。連携までは CSV を取り込んで使えます。",
    cls: "border-blue-200 bg-blue-50 text-opbox-bar",
  },
};

export default function FeatureBadge({
  kind,
  compact,
  note,
}: {
  kind: FeatureKind;
  /** 記号だけ（ナビ・ヘッダー用）。 */
  compact?: boolean;
  /** 補足（title に足す）。 */
  note?: string;
}) {
  const t = TEXT[kind];
  const title = note ? `${t.title}（${note}）` : t.title;
  if (compact) {
    return (
      <span
        title={title}
        aria-label={t.full}
        className={kind === "standalone" ? "text-emerald-600" : "text-opbox-bar"}
      >
        {t.short}
      </span>
    );
  }
  return (
    <span
      title={title}
      className={`inline-flex items-center whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-bold ${t.cls}`}
    >
      {t.full}
    </span>
  );
}
