import type { Metadata } from "next";
import Link from "next/link";
import FeatureBadge from "@/components/ops/FeatureBadge";
import HeaderMenu from "@/components/HeaderMenu";
import { OPS_TABS } from "@/lib/opsNav";
import "./globals.css";

// 物流改善メニュー（オプション）を出すか。ビルド時の NEXT_PUBLIC_SHOW_OPS（.env の SHOW_OPS_MENU）で切り替える。
// "0" のときだけ隠す（既定は出す）。
const SHOW_OPS = process.env.NEXT_PUBLIC_SHOW_OPS !== "0";

export const metadata: Metadata = {
  title: "LogiManual｜物流現場向け 図解作業マニュアル自動生成",
  description:
    "作業動画をアップロードするだけで、注釈付きスクリーンショット入りの図解作業マニュアル（Web・PDF・Markdown）を自動生成します。",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="ja">
      <body>
        <div className="flex min-h-screen flex-col">
          <header className="border-b border-slate-200 bg-white">
            <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-3">
              <Link href="/" className="flex items-center gap-2 no-underline">
                <span className="flex h-8 w-8 items-center justify-center rounded bg-opbox-bar text-sm font-black text-white">
                  LM
                </span>
                <span className="text-lg font-black text-heading">
                  LogiManual
                </span>
                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-700">
                  β版
                </span>
                <span className="hidden text-xs text-slate-400 sm:inline">
                  物流現場向け 図解マニュアル自動生成
                </span>
              </Link>
              <nav className="flex items-center gap-4 text-sm font-bold">
                <Link
                  href="/"
                  className="hidden text-heading no-underline hover:text-link sm:inline"
                >
                  ホーム
                </Link>
                {/* 物流改善（全 ops ページ＋受講管理）。項目を押す・ページが変わると閉じる（TP-BH16-01） */}
                {SHOW_OPS ? (
                <HeaderMenu label={<>物流改善 <span className="text-xs">▾</span></>}>
                    <ul className="flex flex-col text-sm font-normal">
                      <li className="sm:hidden">
                        <Link href="/" className="block rounded px-2 py-1.5 text-heading no-underline hover:bg-slate-50">
                          ホーム
                        </Link>
                      </li>
                      {OPS_TABS.map((t) => (
                        <li key={t.href}>
                          <Link
                            href={t.href}
                            className="flex items-center gap-2 rounded px-2 py-1.5 text-heading no-underline hover:bg-slate-50"
                          >
                            <FeatureBadge kind={t.kind} compact note={t.kindNote} />
                            <span>{t.label}</span>
                            {t.isNew && (
                              <span className="rounded bg-amber-100 px-1 text-[10px] font-bold text-amber-700">
                                新
                              </span>
                            )}
                          </Link>
                        </li>
                      ))}
                      <li className="sm:hidden">
                        <Link href="/upload" className="block rounded px-2 py-1.5 font-bold text-opbox-bar no-underline hover:bg-slate-50">
                          新規マニュアル作成
                        </Link>
                      </li>
                    </ul>
                    <p className="mt-1 border-t border-slate-100 px-2 pt-2 text-[11px] leading-relaxed text-slate-500">
                      <span className="text-emerald-600">●</span> 単体で動く ／{" "}
                      <span className="text-opbox-bar">◆</span> 連携が必要（それまではCSV取込）
                    </p>
                </HeaderMenu>
                ) : (
                  <Link href="/upload" className="text-heading no-underline hover:text-link sm:hidden">
                    新規作成
                  </Link>
                )}
                <Link
                  href="/upload"
                  className="btn-primary hidden !px-4 !py-2 no-underline sm:inline-flex"
                >
                  新規マニュアル作成
                </Link>
              </nav>
            </div>
          </header>

          <main className="flex-1">{children}</main>

          <footer className="border-t border-slate-200 bg-white">
            <div className="mx-auto max-w-6xl px-4 py-6 text-xs text-slate-400">
              <p>
                © {new Date().getFullYear()} LogiManual ／ 本サービスが生成する
                マニュアルは AI による下書きです。現場での運用前に必ず有識者の
                確認を受けてください。β版のため無保証です。
              </p>
            </div>
          </footer>
        </div>
      </body>
    </html>
  );
}
