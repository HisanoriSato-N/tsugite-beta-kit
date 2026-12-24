// ログイン必須化の画面側テスト（npm test）。
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

// ---------------------------------------------------------------- 戻り先
test("L1 ログイン後の戻り先は、自分のサイトの中のパスだけ", async () => {
  const { safeNext } = await import("../lib/authGate.ts");
  assert.equal(safeNext("/upload"), "/upload");
  assert.equal(safeNext("/jobs/abc?x=1#y"), "/jobs/abc?x=1#y");
  assert.equal(safeNext("/manuals?q=%E3%83%86"), "/manuals?q=%E3%83%86");
  for (const bad of [
    "https://evil.example.com/",
    "http://evil.example.com",
    "//evil.example.com",
    "/\\evil.example.com",
    "\\\\evil.example.com",
    "/%2Fevil.example.com",
    "/%5Cevil.example.com",
    "javascript:alert(1)",
    "evil.example.com",
    "upload",
    "/upload\nSet-Cookie: x",
    "/login",
    "/login?next=/upload",
    "",
    null,
    undefined,
    "/" + "a".repeat(3000),
  ]) {
    assert.equal(safeNext(bad), "/", String(bad));
  }
  assert.equal(safeNext("https://evil.example.com", ""), "");
});

test("L2 ログイン画面への案内は ?next= に今のパスを入れる（外の URL は入れない）", async () => {
  const { loginHref } = await import("../lib/authGate.ts");
  assert.equal(loginHref("/upload"), "/login?next=%2Fupload");
  assert.equal(loginHref("/jobs/1?a=b"), "/login?next=%2Fjobs%2F1%3Fa%3Db");
  assert.equal(loginHref("https://evil.example.com"), "/login");
  assert.equal(loginHref("//evil.example.com"), "/login");
});

// ---------------------------------------------------------------- ログインが要るページ
test("L3 ログインが要るページと、ログインなしで開けるページの区別", async () => {
  const { needsLogin } = await import("../lib/authGate.ts");
  for (const p of ["/upload", "/import", "/manuals", "/insights", "/ops", "/ops/dashboard",
    "/ops/forecast/items/A1", "/learning", "/learning/progress", "/jobs/123",
    "/manuals/abc/edit", "/manuals/abc/source"]) {
    assert.equal(needsLogin(p), true, p);
  }
  for (const p of ["/", "/login", "/offline", "/manuals/abc", "/manuals/abc/qr",
    "/learn/abc", "/learn/abc/certificate", "/uploads", "/operations"]) {
    assert.equal(needsLogin(p), false, p);
  }
});

function pages(dir = join(WEB, "app")) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) out.push(...pages(p));
    else if (name === "page.tsx") out.push(p);
  }
  return out;
}

test("L4 全ページをたどり、ログインが要るページは必ず RequireLogin で包まれている（新しいページの付け忘れも落ちる）", async () => {
  const { needsLogin } = await import("../lib/authGate.ts");
  const appDir = join(WEB, "app");
  let count = 0;
  for (const file of pages()) {
    const relDir = relative(appDir, dirname(file));
    const parts = relDir ? relDir.split(sep) : [];
    const route = "/" + parts.map((s) => s.replace(/^\[(.+)\]$/, "x")).join("/");
    // 包んでいるか：このページか、ルート以外の上の layout.tsx に RequireLogin がある
    let wrapped = /<RequireLogin>/.test(readFileSync(file, "utf8"));
    for (let i = 1; i <= parts.length && !wrapped; i++) {
      const layout = join(appDir, ...parts.slice(0, i), "layout.tsx");
      if (existsSync(layout) && /<RequireLogin>/.test(readFileSync(layout, "utf8"))) wrapped = true;
    }
    assert.equal(wrapped, needsLogin(route), `${route}（${relative(WEB, file)}）`);
    count++;
  }
  assert.ok(count >= 25, `ページの数 ${count}`);
  // ルートの layout では包まない（共有ページ・受講者リンクまでログインが要るようになってしまう）
  assert.doesNotMatch(read("app/layout.tsx"), /RequireLogin/);
});

test("L5 ログインが要るページの入口：ログインがなければログイン画面へ、使っている途中で 401 になっても白い画面にしない", () => {
  const gate = read("components/RequireLogin.tsx");
  assert.match(gate, /if \(!getToken\(\)\)/);
  assert.match(gate, /router\.replace\(loginHref\(currentPath\(pathname\)\)\)/);
  assert.match(gate, /addEventListener\(AUTH_REQUIRED_EVENT, go\)/);
  assert.match(gate, /ログインが必要です/);
  assert.match(gate, /共有リンク（マニュアル・受講のリンク）は、ログインなしで今までどおり開けます/);
  const api = read("lib/api.ts");
  assert.equal((api.match(/if \(res\.status === 401\) notifyAuthRequired\(\);/g) || []).length, 2);
  assert.match(api, /window\.dispatchEvent\(new CustomEvent\(AUTH_REQUIRED_EVENT\)\)/);
  // ops はセンターを読む前に確かめる（読み込みの 401 を先に出さない）
  const ops = read("app/ops/layout.tsx");
  assert.ok(ops.indexOf("<RequireLogin>") < ops.indexOf("<OpsCenterProvider>"));
});

test("L6 ログイン画面：?next= を安全に読み、ログイン・登録の後と、ログイン済みのときに元のページへ戻る", () => {
  const page = read("app/login/page.tsx");
  assert.match(page, /safeNext\(raw, ""\)/);
  assert.match(page, /if \(m && n\) router\.replace\(n\)/);
  assert.match(page, /if \(next\) router\.replace\(next\)/);
  assert.match(page, /data-testid="login-next"/);
  assert.doesNotMatch(page, /window\.location\.href = /);
});

test("L7 進み具合（EventSource）はヘッダーを付けられないので access_token をクエリで渡す", () => {
  const api = read("lib/api.ts");
  assert.match(api, /new EventSource\(\s*withToken\(`\$\{API_BASE_URL\}\/api\/jobs\/\$\{encodeURIComponent\(jobId\)\}\/events`\)/);
});

test("L8 トップの「作る」はログインしていなければログイン画面を通る", () => {
  const top = read("app/page.tsx");
  assert.match(top, /<CreateManualButton className="btn-primary text-lg no-underline">/);
  assert.doesNotMatch(top, /<Link href="\/upload"/);
  const btn = read("components/CreateManualButton.tsx");
  assert.match(btn, /useState\(loginHref\("\/upload"\)\)/);
  assert.match(btn, /if \(getToken\(\)\) setHref\("\/upload"\)/);
});

// ---------------------------------------------------------------- 共有ページ
test("L9 共有ページでは編集・作成のボタンを出さない（直せる人だけ）", () => {
  const page = read("app/manuals/[id]/page.tsx");
  assert.match(page, /\{me && <ManualAdminPanel manual=\{manual\} me=\{me\} onChanged=\{reload\} \/>\}/);
  assert.equal((page.match(/showEdit=\{!!manual\.can_edit\}/g) || []).length, 3);
  assert.match(page, /\{me && \(\s*<Link href="\/upload"/);
  assert.match(page, /\{manual\.can_edit \? "書き出し・編集" : "書き出し"\}/);
  const bar = read("components/ExportBar.tsx");
  assert.match(bar, /showEdit = false,/);
  // 受講者リンク・修了証・共有ページはログインを求めない
  for (const f of ["app/learn/[aid]/page.tsx", "app/learn/[aid]/certificate/page.tsx", "app/manuals/[id]/page.tsx", "app/manuals/[id]/qr/page.tsx"]) {
    assert.doesNotMatch(read(f), /RequireLogin/, f);
  }
});

test("L10 まだ訳していない言語を選んだら、AI を呼べない理由を分かる言葉で出す（英語の頭を付けない）", () => {
  const page = read("app/manuals/[id]/page.tsx");
  assert.match(page, /err\.status === 401 \|\| err\.status === 403/);
  assert.match(page, /setTranslateNotice\(`\$\{err\.message\}（原文を表示しています）`\)/);
  const api = read("lib/api.ts");
  assert.doesNotMatch(api, /`export \$\{res\.status\}: /);
});

test("L11 受講管理の案内：ログインした人だけが使う。受講リンクはログインなしのまま", () => {
  const layout = read("app/learning/layout.tsx");
  assert.doesNotMatch(layout, /ログインなしの名簿方式/);
  assert.match(layout, /受講管理はログインした人だけが使えます/);
});

test("L12 ファイルを送る入口（WMS・品目・売上・在庫・名簿・文書）もログインのトークンを付ける。S3 へ直接送る分割だけは付けない", () => {
  const api = read("lib/api.ts");
  // 「body: fd」の前後 160 文字に authHeaders() がある（headers を body の前に書く所もある）
  const at = [...api.matchAll(/body: fd/g)].map((m) => m.index);
  assert.ok(at.length >= 6, String(at.length));
  for (const i of at) {
    assert.match(api.slice(Math.max(0, i - 160), i + 160), /authHeaders\(\)/, api.slice(i - 160, i + 40));
  }
  // S3 の署名つき URL に Authorization を付けると署名が壊れる
  assert.match(api, /const res = await fetch\(url, \{ method: "PUT", body: blob, signal \}\);/);
});

test("L13 ログインしていない人には、共有ページで「撮る」「撮って作る」を出さない。ほかではログインを通る", async () => {
  const { isSharedPage } = await import("../lib/authGate.ts");
  for (const p of ["/manuals/abc", "/manuals/abc/qr", "/learn/abc", "/learn/abc/certificate"]) assert.equal(isSharedPage(p), true, p);
  for (const p of ["/", "/manuals", "/manuals/abc/edit", "/manuals/abc/source", "/upload", "/learning"]) assert.equal(isSharedPage(p), false, p);
  for (const f of ["components/ThumbCaptureButton.tsx", "components/HeaderCreateButton.tsx"]) {
    const src = read(f);
    assert.match(src, /if \(!loggedIn && isSharedPage\(pathname\)\) return null;/, f);
    assert.match(src, /href=\{loggedIn \? "\/upload" : loginHref\("\/upload"\)\}/, f);
  }
  const layout = read("app/layout.tsx");
  assert.match(layout, /<HeaderCreateButton \/>/);
  // ヘッダーの大きなボタンは HeaderCreateButton だけ（オプションの中のリンクは、押すとログイン画面へ案内される）
  assert.doesNotMatch(layout, /href="\/upload"\s+className="btn-primary/);
});

test("L14 AI を使えない人（共有ページの閲覧者・他社）には、作業分析でサーバーの設定の話を出さない", () => {
  const src = read("components/WorkAnalysis.tsx");
  const i = src.indexOf('analysis.suggestions_status === "not_allowed"');
  const j = src.indexOf('analysis.suggestions_status === "llm_unavailable"');
  assert.ok(i > 0 && j > i, "not_allowed の分かれ道が、設定の案内より先にある");
  const branch = src.slice(i, j);
  assert.match(branch, /改善提案はまだありません。/);
  assert.doesNotMatch(branch, /ANTHROPIC_API_KEY|Railway|管理者の方/);
  // 会社の人向けの設定の案内は今までどおり
  assert.match(src.slice(j), /ANTHROPIC_API_KEY/);
});
