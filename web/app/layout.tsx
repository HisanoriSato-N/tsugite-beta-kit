import type { Metadata } from "next";
import Link from "next/link";
import FeatureBadge from "@/components/ops/FeatureBadge";
import HeaderMenu from "@/components/HeaderMenu";
import ServiceWorkerRegister from "@/components/ServiceWorkerRegister";
import HeaderAuth from "@/components/HeaderAuth";
import HeaderCreateButton from "@/components/HeaderCreateButton";
import BrandMark from "@/components/BrandMark";
import ThumbCaptureButton from "@/components/ThumbCaptureButton";
import { OPS_TABS } from "@/lib/opsNav";
import { LOCAL_MODE } from "@/lib/localMode";
import "./globals.css";

// 物流改善メニュー（オプション）を出すか。ビルド時の NEXT_PUBLIC_SHOW_OPS（.env の SHOW_OPS_MENU）で切り替える。
// "0" のときだけ隠す（既定は出す）。
const SHOW_OPS = process.env.NEXT_PUBLIC_SHOW_OPS !== "0";

// OGP 画像などの絶対 URL の基準。手元のパソコンで動かすので既定は localhost。NEXT_PUBLIC_SITE_URL があればそれを優先する。
const SITE_URL = process.env.NEXT_PUBLIC_SITE_URL ?? "http://localhost:3000";

export const metadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  title: "TSUGITE（ツギテ）｜現場のための動画マニュアルプラットフォーム",
  description:
    "TSUGITE（ツギテ）は、動画を入れるだけで、技術伝承から作業単価の計算・作業能率の改善までが詰まった、現場のための動画マニュアルプラットフォーム。",
  applicationName: "TSUGITE",
  // マーク（app/icon.svg・favicon.ico・apple-icon.png・opengraph-image.png）は Next.js がファイルから自動で読む
  openGraph: {
    title: "TSUGITE（ツギテ）｜現場のための動画マニュアルプラットフォーム",
    description: "匠の技を、次の継ぎ手へ。動画を入れるだけで、技術伝承から作業単価の計算・作業能率の改善まで。",
    siteName: "TSUGITE",
    type: "website",
  },
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="ja">
      <body>
        <ServiceWorkerRegister />
        <div className="flex min-h-screen flex-col">
          <header className="border-b border-slate-200 bg-white">
            <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-2">
              <Link href="/" className="flex min-h-[56px] items-center gap-2 no-underline" aria-label="TSUGITE（ツギテ）ホーム">
                <BrandMark size={34} />
                <span className="text-xl font-black tracking-wide text-brand-ink">
                  TSUGITE
                </span>
                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-800">
                  β版
                </span>
                <span className="hidden text-xs text-slate-500 md:inline">
                  現場のための動画マニュアルプラットフォーム
                </span>
              </Link>
              <nav className="flex items-center gap-3 text-sm font-bold sm:gap-4">
                <Link
                  href="/"
                  className="hidden min-h-[56px] items-center text-heading no-underline hover:text-link lg:inline-flex"
                >
                  ホーム
                </Link>
                <Link
                  href="/manuals"
                  className="inline-flex min-h-[56px] items-center text-heading no-underline hover:text-link"
                >
                  📚 マニュアル一覧
                </Link>
                {/* オプション：物流改善（全 ops ページ＋受講管理）。項目を押す・ページが変わると閉じる（TP-BH16-01） */}
                {SHOW_OPS ? (
                <HeaderMenu label={<>オプション <span className="text-xs">▾</span></>}>
                    <p className="px-2 pb-1 text-[11px] font-bold text-slate-400">
                      オプション：物流改善（見積もり・作業単価・能率）
                    </p>
                    <ul className="flex flex-col text-sm font-normal">
                      <li className="sm:hidden">
                        <Link href="/" className="block rounded px-2 py-3 text-heading no-underline hover:bg-slate-50">
                          ホーム
                        </Link>
                      </li>
                      {OPS_TABS.map((t) => (
                        <li key={t.href}>
                          <Link
                            href={t.href}
                            className="flex items-center gap-2 rounded px-2 py-3 text-heading no-underline hover:bg-slate-50"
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
                        <Link href="/upload" className="block rounded px-2 py-3 font-bold text-opbox-bar no-underline hover:bg-slate-50">
                          新規マニュアル作成
                        </Link>
                      </li>
                      <li className="sm:hidden">
                        <Link href="/import" className="block rounded px-2 py-3 font-bold text-opbox-bar no-underline hover:bg-slate-50">
                          文書（PDF・Word など）から作る
                        </Link>
                      </li>
                      {/* 手元モードではログイン・会社の管理は無い */}
                      {!LOCAL_MODE && (
                        <li className="sm:hidden">
                          <Link href="/login" className="block rounded px-2 py-3 text-heading no-underline hover:bg-slate-50">
                            ログイン・会社の管理
                          </Link>
                        </li>
                      )}
                      <li>
                        <Link href="/offline" className="block rounded px-2 py-3 text-heading no-underline hover:bg-slate-50">
                          📥 端末に保存したマニュアル
                        </Link>
                      </li>
                      <li>
                        <Link href="/insights" className="block rounded px-2 py-3 text-heading no-underline hover:bg-slate-50">
                          🔎 検索の記録（管理者）
                        </Link>
                      </li>
                    </ul>
                    <p className="mt-1 border-t border-slate-100 px-2 pt-2 text-[11px] leading-relaxed text-slate-500">
                      <span className="text-emerald-600">●</span> 単体で動く ／{" "}
                      <span className="text-opbox-bar">◆</span> 連携が必要（それまではCSV取込）
                    </p>
                </HeaderMenu>
                ) : null}
                <HeaderAuth />
                <HeaderCreateButton />
              </nav>
            </div>
          </header>

          <main className="flex-1 pb-24 sm:pb-0">{children}</main>
          <ThumbCaptureButton />

          <footer className="border-t border-slate-200 bg-white">
            <div className="mx-auto max-w-6xl px-4 py-6 text-xs text-slate-500">
              <p>
                © {new Date().getFullYear()} TSUGITE（ツギテ）— 現場のための動画マニュアルプラットフォーム／ 本サービスが生成する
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
