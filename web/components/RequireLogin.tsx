"use client";

// ログインが要るページの入口（ログイン必須化）。
// - ログインしていなければ、ログイン画面へ案内する（ログイン後に今のページへ戻る）。
// - 使っている途中でログインが切れた（API が 401）ときも、白い画面にせずにログイン画面へ案内する。
// 共有ページ /manuals/{id} と受講者リンク /learn/... には付けない。

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { getToken } from "@/lib/api";
import { AUTH_REQUIRED_EVENT, loginHref } from "@/lib/authGate";
import { LOCAL_MODE } from "@/lib/localMode";

function currentPath(pathname: string | null): string {
  if (typeof window === "undefined") return pathname || "/";
  return `${window.location.pathname}${window.location.search}`;
}

export default function RequireLogin({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  // 手元モード：ログインは無い。最初から中身を出す
  const [state, setState] = useState<"checking" | "ok" | "login" | "local-mismatch">(
    LOCAL_MODE ? "ok" : "checking",
  );

  useEffect(() => {
    if (LOCAL_MODE) {
      // 画面は手元モードなのに api が 401 を返した＝api の TSUGITE_LOCAL_MODE が入っていない
      const mismatch = () => setState("local-mismatch");
      window.addEventListener(AUTH_REQUIRED_EVENT, mismatch);
      return () => window.removeEventListener(AUTH_REQUIRED_EVENT, mismatch);
    }
    const go = () => {
      setState("login");
      router.replace(loginHref(currentPath(pathname)));
    };
    if (!getToken()) {
      go();
      return;
    }
    setState("ok");
    window.addEventListener(AUTH_REQUIRED_EVENT, go);
    return () => window.removeEventListener(AUTH_REQUIRED_EVENT, go);
  }, [pathname, router]);

  if (state === "ok") return <>{children}</>;
  if (state === "local-mismatch") {
    return (
      <div className="mx-auto max-w-xl px-4 py-16" data-testid="local-mode-mismatch">
        <div className="card p-6 text-center">
          <h1 className="text-xl font-black text-heading">サーバーが手元モードになっていません</h1>
          <p className="mt-2 text-sm text-slate-700">
            画面は「ログインなし（手元モード）」ですが、サーバー（api）がログインを求めています。
            <code>.env</code> の <code>TSUGITE_LOCAL_MODE=1</code> を確かめてから、
            <code>docker compose up -d --build</code> で作り直してください。
          </p>
        </div>
      </div>
    );
  }
  return (
    <div className="mx-auto max-w-xl px-4 py-16" data-testid="login-required">
      <div className="card p-6 text-center">
        <p className="text-3xl" aria-hidden>
          🔒
        </p>
        <h1 className="mt-2 text-xl font-black text-heading">ログインが必要です</h1>
        <p className="mt-2 text-sm text-slate-700">
          このページは会社のメンバーだけが使えます。ログインすると、このページに戻ります。
        </p>
        <p className="mt-1 text-xs text-slate-500">
          配られた共有リンク（マニュアル・受講のリンク）は、ログインなしで今までどおり開けます。
        </p>
        <Link
          href={loginHref(currentPath(pathname))}
          className="btn-primary mt-5 inline-block no-underline"
        >
          {state === "checking" ? "確かめています…" : "ログイン画面へ"}
        </Link>
      </div>
    </div>
  );
}
