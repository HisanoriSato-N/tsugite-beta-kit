"use client";

// そのページで使うデータが入っているか（✓／−）と、無いときの行き先。
// 足りないものがあるときだけ表示する。サンプルを入れるボタンも出す（文言は seedLabel。
// サンプルのセンターがあり別のセンターを選んでいるときは「切り替える」。TP-BH19-03）。

import Link from "next/link";
import { usePathname } from "next/navigation";
import { revealAnchor, samePageAnchor, type Need } from "@/lib/opsNav";
import type { Readiness } from "@/lib/types";
import { num } from "@/lib/format";

export default function ReadinessList({
  needs,
  readiness,
  onSeed,
  seeding,
  seedLabel,
}: {
  needs: Need[];
  readiness: Readiness | null;
  onSeed?: () => void;
  seeding?: boolean;
  seedLabel: string;
}) {
  const pathname = usePathname();
  if (!readiness || needs.length === 0) return null;
  const missing = needs.filter((n) => !(Number(readiness[n.key]) > 0));
  if (missing.length === 0) return null;
  return (
    <div className="rounded-md border border-slate-200 bg-slate-50 px-4 py-3 text-sm">
      <p className="font-bold text-heading">この画面で使うデータ</p>
      <ul className="mt-1 space-y-1">
        {needs.map((n) => {
          const count = Number(readiness[n.key]) || 0;
          const ok = count > 0;
          return (
            <li key={n.key} className="flex flex-wrap items-center gap-2">
              <span className={ok ? "text-emerald-600" : "text-slate-400"}>{ok ? "✓" : "−"}</span>
              <span className={ok ? "text-slate-700" : "text-slate-500"}>
                {n.label}：{ok ? `${num(count)} 件` : "まだありません"}
              </span>
              {!ok && <NeedLink need={n} pathname={pathname} />}
            </li>
          );
        })}
      </ul>
      {onSeed && (
        <button
          type="button"
          onClick={onSeed}
          disabled={seeding}
          className="btn-secondary mt-2 !py-1.5 text-xs disabled:opacity-60"
        >
          {seeding ? "サンプルを入れています（10秒ほど）…" : seedLabel}
        </button>
      )}
    </div>
  );
}

/** 案内リンク。同じページの欄なら、その欄へスクロールして開く（リンクのままだと何も起きない）。 */
function NeedLink({ need, pathname }: { need: Need; pathname: string | null }) {
  const anchor = samePageAnchor(pathname, need.href);
  if (anchor) {
    return (
      <button
        type="button"
        onClick={() => revealAnchor(anchor)}
        className="text-xs text-link underline"
      >
        {need.linkLabel}（この画面の下）
      </button>
    );
  }
  return (
    <Link href={need.href} className="text-xs text-link underline">
      {need.linkLabel}
    </Link>
  );
}
