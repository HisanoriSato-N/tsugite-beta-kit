"use client";

// スマホ右下の「撮る」ボタン（案5 ③）。親指が届く位置に、手袋でも押せる大きさで。
// アップロード中・ログイン・生成中の画面では出さない（押し間違いを防ぐ）。
import Link from "next/link";
import { usePathname } from "next/navigation";

const HIDE_ON = ["/upload", "/login", "/jobs/"];

export default function ThumbCaptureButton() {
  const pathname = usePathname() ?? "";
  if (HIDE_ON.some((p) => pathname.startsWith(p))) return null;
  return (
    <Link
      href="/upload"
      data-testid="thumb-capture"
      className="no-print fixed bottom-[max(1rem,env(safe-area-inset-bottom))] right-4 z-40 inline-flex min-h-[64px] items-center gap-2 rounded-full bg-brand-orange px-6 text-lg font-black text-black no-underline shadow-[0_8px_24px_rgba(255,106,19,0.45)] sm:hidden"
    >
      <span aria-hidden="true">🎥</span> 撮る
    </Link>
  );
}
