"use client";

// ヘッダーのログイン表示。ログイン中は会社名・名前、無ければ「ログイン」。
import { useEffect, useState } from "react";
import Link from "next/link";
import { cachedMe, getMe } from "@/lib/api";
import { LOCAL_MODE, LOCAL_NOTICE, LOCAL_SHARED_PC_NOTICE } from "@/lib/localMode";
import type { Me } from "@/lib/types";

export default function HeaderAuth() {
  // 手元モード：「ログイン」は出さない。このパソコンの中だけで動いていることだけを見せる
  if (LOCAL_MODE) {
    return (
      <span
        className="hidden leading-[56px] text-heading sm:inline-block"
        title={`${LOCAL_NOTICE}${LOCAL_SHARED_PC_NOTICE}`}
        data-testid="local-mode-badge"
      >
        💻 このパソコン
      </span>
    );
  }
  return <LoginLink />;
}

function LoginLink() {
  const [me, setMe] = useState<Me | null>(null);
  useEffect(() => {
    setMe(cachedMe<Me>());
    getMe().then(setMe);
    const on = () => setMe(cachedMe<Me>());
    window.addEventListener("logimanual:auth", on);
    return () => window.removeEventListener("logimanual:auth", on);
  }, []);
  return (
    <Link
      href="/login"
      className="hidden max-w-[12rem] truncate leading-[56px] text-heading no-underline hover:text-link sm:inline-block"
      title={me ? `${me.tenant_name}・${me.display_name}（${me.role_label}）` : "ログイン"}
    >
      {me ? `👤 ${me.display_name}` : "ログイン"}
    </Link>
  );
}
