"use client";

// ops 共通サブナビ（見積もり〜受講管理）。現在のタブを強調する。
// スマホでは折り返さず横スクロールにする。/learning の layout でも使う。

import Link from "next/link";
import { usePathname } from "next/navigation";
import FeatureBadge from "./FeatureBadge";
import { OPS_TABS, findTab } from "@/lib/opsNav";

export default function OpsNav() {
  const pathname = usePathname();
  const active = findTab(pathname);
  return (
    <nav aria-label="物流改善のメニュー" className="-mx-4 overflow-x-auto px-4">
      <ul className="flex w-max gap-2 pb-1 text-sm">
        {OPS_TABS.map((t) => {
          const on = active?.href === t.href;
          return (
            <li key={t.href}>
              <Link
                href={t.href}
                aria-current={on ? "page" : undefined}
                className={`flex items-center gap-1.5 whitespace-nowrap rounded-full border px-3 py-1.5 no-underline ${
                  on
                    ? "border-opbox-bar bg-opbox-bg font-bold text-opbox-bar"
                    : "border-slate-200 bg-white text-slate-600 hover:border-opbox-bar hover:text-opbox-bar"
                }`}
              >
                <FeatureBadge kind={t.kind} compact note={t.kindNote} />
                {t.label}
                {t.isNew && (
                  <span className="rounded bg-amber-100 px-1 text-[10px] font-bold text-amber-700">
                    新
                  </span>
                )}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
