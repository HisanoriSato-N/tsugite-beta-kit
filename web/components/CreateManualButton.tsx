"use client";

// トップの「作る」ボタン（ログイン必須化）。ログインしていなければ、ログイン画面を通って作る画面へ。

import { useEffect, useState } from "react";
import Link from "next/link";
import { getToken } from "@/lib/api";
import { loginHref } from "@/lib/authGate";
import { LOCAL_MODE } from "@/lib/localMode";

export default function CreateManualButton({ className, children }: { className?: string; children: React.ReactNode }) {
  const [href, setHref] = useState(loginHref("/upload"));
  useEffect(() => {
    if (getToken()) setHref("/upload");
  }, []);
  return (
    // 手元モードはログインが無いので、最初から作る画面へ
    <Link href={LOCAL_MODE ? "/upload" : href} className={className} data-testid="create-manual">
      {children}
    </Link>
  );
}
