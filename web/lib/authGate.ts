// ログイン必須化。ログインが要るページと、ログイン後に戻る先の決まり。
// 画面から使うので、ここは React に頼らない関数だけにする（node --test で確かめる）。

/** ログインが要るページ（この頭で始まるパス）。共有ページ /manuals/{id} と受講者リンク /learn/... は含めない。 */
export const LOGIN_REQUIRED_PREFIXES = [
  "/upload",
  "/import",
  "/insights",
  "/ops",
  "/learning",
  "/jobs",
] as const;

/** /manuals（一覧）と /manuals/{id}/edit・source（直す・確かめる画面）はログインが要る。/manuals/{id}・qr は共有のまま。 */
export function needsLogin(pathname: string): boolean {
  const p = (pathname || "/").split(/[?#]/)[0];
  if (p === "/manuals" || p === "/manuals/") return true;
  if (/^\/manuals\/[^/]+\/(edit|source)\/?$/.test(p)) return true;
  return LOGIN_REQUIRED_PREFIXES.some((pre) => p === pre || p.startsWith(`${pre}/`));
}

/**
 * ログイン後に戻る先として使ってよいか。自分のサイトの中のパスだけを許す。
 * - "/" で始まる（相対パス・"https://..."・"javascript:" はだめ）
 * - "//" や "/\" で始まらない（別のサイトへ飛ぶ書き方）
 * - "\"・制御文字を含まない
 * - /login 自身には戻らない（行ったり来たりしない）
 */
export function safeNext(raw: string | null | undefined, fallback = "/"): string {
  if (!raw || typeof raw !== "string") return fallback;
  let v = raw.trim();
  try {
    // 1回だけ戻して確かめる（%2F%2F のような書き方で外へ出さない）
    const decoded = decodeURIComponent(v);
    if (decoded !== v && /^(\/\/|\/\\)/.test(decoded)) return fallback;
  } catch {
    return fallback;
  }
  if (v.length > 2000) return fallback;
  if (!v.startsWith("/")) return fallback;
  if (v.startsWith("//") || v.startsWith("/\\")) return fallback;
  if (/[\\\u0000-\u001f\u007f]/.test(v)) return fallback;
  if (v === "/login" || v.startsWith("/login?") || v.startsWith("/login/")) return fallback;
  return v;
}

/** ログイン画面への案内（ログイン後に path へ戻る）。 */
export function loginHref(path: string): string {
  const next = safeNext(path, "");
  return next ? `/login?next=${encodeURIComponent(next)}` : "/login";
}

/** 配布済みの共有ページ（マニュアル /manuals/{id}・手順別 QR・受講者リンク /learn/...）か。
 * ログインしていない人には、ここで「作る」ボタンを出さない。 */
export function isSharedPage(pathname: string): boolean {
  const p = (pathname || "/").split(/[?#]/)[0];
  if (/^\/manuals\/[^/]+(\/qr)?\/?$/.test(p)) return true;
  return p === "/learn" || p.startsWith("/learn/");
}

/** 画面の 401 をまとめて知らせるイベントの名前（lib/api.ts が出し、RequireLogin が受ける）。 */
export const AUTH_REQUIRED_EVENT = "tsugite:auth-required";
