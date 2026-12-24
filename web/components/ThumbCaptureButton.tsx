"use client";

// スマホ右下の「撮る」ボタン。親指が届く位置に、手袋でも押せる大きさで。
// アップロード中・ログイン・生成中の画面では出さない（押し間違いを防ぐ）。
// ログイン必須化：ログインしていない人には共有ページ（マニュアル・QR・受講者リンク）で出さない。
// ほかのページでは、ログイン画面を通って作る画面へ進む。
import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { getToken } from "@/lib/api";
import { isSharedPage, loginHref } from "@/lib/authGate";
import { LOCAL_MODE } from "@/lib/localMode";

const HIDE_ON = ["/upload", "/login", "/jobs/"];

export default function ThumbCaptureButton() {
  const pathname = usePathname() ?? "";
  const [loggedIn, setLoggedIn] = useState(LOCAL_MODE); // 手元モードは最初からログイン済みと同じ
  useEffect(() => {
    setLoggedIn(!!getToken());
  }, [pathname]);
  if (HIDE_ON.some((p) => pathname.startsWith(p))) return null;
  if (!loggedIn && isSharedPage(pathname)) return null;
  return (
    <Link
      href={loggedIn ? "/upload" : loginHref("/upload")}
      data-testid="thumb-capture"
      className="no-print fixed bottom-[max(1rem,env(safe-area-inset-bottom))] right-4 z-40 inline-flex min-h-[64px] items-center gap-2 rounded-full bg-brand-orange px-6 text-lg font-black text-black no-underline shadow-[0_8px_24px_rgba(255,106,19,0.45)] sm:hidden"
    >
      <span aria-hidden="true">🎥</span> 撮る
    </Link>
  );
}
