"use client";

// ヘッダーの「撮って作る」（ログイン必須化）。
// ログインしていない人には共有ページ（マニュアル・QR・受講者リンク）で出さない。ほかのページではログイン画面を通る。
import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { getToken } from "@/lib/api";
import { isSharedPage, loginHref } from "@/lib/authGate";
import { LOCAL_MODE } from "@/lib/localMode";

export default function HeaderCreateButton() {
  const pathname = usePathname() ?? "";
  const [loggedIn, setLoggedIn] = useState(LOCAL_MODE); // 手元モードは最初からログイン済みと同じ
  useEffect(() => {
    setLoggedIn(!!getToken());
  }, [pathname]);
  if (!loggedIn && isSharedPage(pathname)) return null;
  return (
    <Link
      href={loggedIn ? "/upload" : loginHref("/upload")}
      className="btn-primary hidden no-underline sm:inline-flex"
      data-testid="header-create"
    >
      🎥 撮って作る
    </Link>
  );
}
