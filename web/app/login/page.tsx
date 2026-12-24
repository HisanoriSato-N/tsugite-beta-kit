"use client";

// ログイン・会社の登録・メンバー管理。
// 役割：管理者 / 作る人 / 確認する人 / 見る人。会社ごとにマニュアルが分かれ、他社からは見えない。
// 既に配っている共有URL・QR はログインなしで今までどおり開ける。

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { safeNext } from "@/lib/authGate";
import { LOCAL_MODE, LOCAL_NOTICE, LOCAL_SHARED_PC_NOTICE } from "@/lib/localMode";
import { ApiError, addMember, cachedMe, getMe, listMembers, login, logout, signup } from "@/lib/api";
import type { Me } from "@/lib/types";

const ROLES: { value: Me["role"]; label: string; note: string }[] = [
  { value: "editor", label: "作る人", note: "動画を入れてマニュアルを作り、直す" },
  { value: "reviewer", label: "確認する人", note: "中身を確かめて「確認済み」「公開」にする" },
  { value: "viewer", label: "見る人", note: "確認済み・公開のマニュアルを見て、確認チェックを付ける" },
  { value: "admin", label: "管理者", note: "メンバーの追加と、すべての操作" },
];

const input =
  "mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm font-normal focus:border-opbox-bar focus:outline-none";

function errText(e: unknown): string {
  if (e instanceof ApiError && [404, 405].includes(e.status)) {
    return "この環境のサーバーは旧版のため、ログインはまだ使えません（新しいサーバーの反映後に使えます）。";
  }
  return e instanceof Error ? e.message : "うまくいきませんでした";
}

function Members({ me }: { me: Me }) {
  const [rows, setRows] = useState<Me[]>([]);
  const [f, setF] = useState({ display_name: "", email: "", role: "viewer" as Me["role"], password: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const load = () => listMembers().then(setRows).catch(() => setRows([]));
  useEffect(() => {
    load();
  }, []);
  return (
    <section className="card mt-6 p-5">
      <h2 className="text-base font-black text-heading">メンバー（{me.tenant_name}）</h2>
      <ul className="mt-3 divide-y divide-slate-100 text-sm">
        {rows.map((r) => (
          <li key={r.user_id} className="flex justify-between py-1.5">
            <span>{r.display_name} <span className="text-xs text-slate-400">{r.email}</span></span>
            <span className="text-xs font-bold text-opbox-bar">{r.role_label}</span>
          </li>
        ))}
      </ul>
      <form
        className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-2"
        onSubmit={async (e) => {
          e.preventDefault();
          setMsg(null);
          try {
            await addMember(f);
            setMsg(`${f.display_name} さんを足しました。仮のパスワードを本人に伝えてください（メールは送りません）。`);
            setF({ display_name: "", email: "", role: "viewer", password: "" });
            load();
          } catch (err) {
            setMsg(errText(err));
          }
        }}
      >
        <input required placeholder="名前" value={f.display_name} onChange={(e) => setF({ ...f, display_name: e.target.value })} className={input} />
        <input required type="email" placeholder="メールアドレス" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} className={input} />
        <select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value as Me["role"] })} className={input}>
          {ROLES.map((r) => (
            <option key={r.value} value={r.value}>{r.label}：{r.note}</option>
          ))}
        </select>
        <input required minLength={8} placeholder="仮のパスワード（8文字以上）" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} className={input} />
        <button type="submit" className="btn-secondary sm:col-span-2">メンバーを足す</button>
      </form>
      {msg && <p className="mt-2 text-xs font-bold text-opbox-bar">{msg}</p>}
    </section>
  );
}

export default function LoginRoute() {
  // 手元モード：ログイン・会社の登録・メンバー・役割の画面は出さない
  if (LOCAL_MODE) return <LocalModeNotice />;
  return <LoginPage />;
}

function LocalModeNotice() {
  return (
    <div className="mx-auto max-w-xl px-4 py-16" data-testid="local-mode-login">
      <div className="card p-6 text-center">
        <p className="text-3xl" aria-hidden>
          💻
        </p>
        <h1 className="mt-2 text-xl font-black text-heading">{LOCAL_NOTICE}</h1>
        <p className="mt-2 text-sm text-slate-700">{LOCAL_SHARED_PC_NOTICE}</p>
        <div className="mt-5 flex justify-center gap-3">
          <Link href="/" className="btn-primary no-underline">
            トップへ
          </Link>
          <Link href="/manuals" className="btn-secondary no-underline">
            マニュアル一覧
          </Link>
        </div>
      </div>
    </div>
  );
}

function LoginPage() {
  const [me, setMe] = useState<Me | null>(null);
  const [tab, setTab] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [company, setCompany] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // ログイン後に戻る先。自分のサイトの中のパスだけ（外の URL には飛ばない）
  const router = useRouter();
  const [next, setNext] = useState<string | null>(null);

  useEffect(() => {
    const raw = new URLSearchParams(window.location.search).get("next");
    const n = safeNext(raw, "");
    setNext(n || null);
    setMe(cachedMe<Me>());
    getMe().then((m) => {
      setMe(m);
      // すでにログインしていれば、すぐ元のページへ
      if (m && n) router.replace(n);
    });
  }, [router]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const m =
        tab === "login"
          ? await login(email, password)
          : await signup({ company_name: company, display_name: name, email, password });
      setMe(m);
      if (next) router.replace(next);
    } catch (err) {
      setError(errText(err));
    } finally {
      setBusy(false);
    }
  }

  if (me) {
    return (
      <div className="mx-auto max-w-2xl px-4 py-10">
        <h1 className="text-2xl font-black text-heading">ログイン中</h1>
        <div className="card mt-4 p-5 text-sm">
          <p>
            <b>{me.display_name}</b>（{me.role_label}）／ {me.tenant_name}
          </p>
          <p className="mt-1 text-xs text-slate-500">{me.email}</p>
          <div className="mt-4 flex flex-wrap gap-2">
            <Link href="/manuals" className="btn-primary no-underline">📚 会社のマニュアル一覧へ</Link>
            <button
              type="button"
              className="btn-secondary"
              onClick={async () => {
                await logout();
                setMe(null);
              }}
            >
              ログアウト
            </button>
          </div>
        </div>
        {me.role === "admin" && <Members me={me} />}
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-md px-4 py-10">
      <h1 className="text-2xl font-black text-heading">{tab === "login" ? "ログイン" : "会社を登録"}</h1>
      {next && (
        <p className="mt-3 rounded-md border border-brand-orange bg-brand-orange-soft px-3 py-2 text-sm font-bold text-brand-ink" data-testid="login-next">
          🔒 このページはログインが必要です。ログインすると、開こうとしたページに戻ります。
        </p>
      )}
      <p className="mt-2 text-sm text-slate-500">
        マニュアルを作る・直す・一覧で探す・受講を管理するには、ログインが必要です。会社ごとにマニュアルを分けて管理できます（下書き → 確認済み → 公開、作業者ごとの確認）。
        配布済みの共有URL・QR・受講リンクは、ログインなしで今までどおり開けます。
      </p>
      <div className="mt-4 inline-flex rounded-md border border-slate-300 p-0.5 text-sm">
        {(["login", "signup"] as const).map((t) => (
          <button
            key={t}
            type="button"
            onClick={() => setTab(t)}
            className={`rounded px-3 py-1.5 font-bold ${tab === t ? "bg-opbox-bar text-white" : "text-slate-600"}`}
          >
            {t === "login" ? "ログイン" : "はじめての会社"}
          </button>
        ))}
      </div>
      <form onSubmit={submit} className="card mt-4 space-y-3 p-5">
        {tab === "signup" && (
          <>
            <label className="block text-xs font-bold text-slate-600">
              会社名
              <input required value={company} onChange={(e) => setCompany(e.target.value)} className={input} />
            </label>
            <label className="block text-xs font-bold text-slate-600">
              あなたの名前（最初の人は管理者になります）
              <input required value={name} onChange={(e) => setName(e.target.value)} className={input} />
            </label>
          </>
        )}
        <label className="block text-xs font-bold text-slate-600">
          メールアドレス
          <input required type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} className={input} />
        </label>
        <label className="block text-xs font-bold text-slate-600">
          パスワード{tab === "signup" ? "（8文字以上）" : ""}
          <input
            required
            type="password"
            minLength={tab === "signup" ? 8 : 1}
            autoComplete={tab === "login" ? "current-password" : "new-password"}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className={input}
          />
        </label>
        <button type="submit" disabled={busy} className="btn-primary w-full">
          {busy ? "確かめています…" : tab === "login" ? "ログイン" : "会社を登録してはじめる"}
        </button>
        {error && <p className="text-xs font-bold text-safety">{error}</p>}
      </form>
    </div>
  );
}
