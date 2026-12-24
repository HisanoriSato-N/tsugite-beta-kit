// 手元モードの画面側テスト（npm test）。オフ（既定）では何も変わらないことも確かめる。
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("LM1 オンになる値は api と同じ（1・true・yes・on）。既定はオフ", async () => {
  const { isOn, LOCAL_MODE, LOCAL_ME } = await import("../lib/localMode.ts");
  for (const v of ["1", "true", "TRUE", " yes ", "on"]) assert.equal(isOn(v), true, v);
  for (const v of ["", "0", "false", "off", undefined, null, "2"]) assert.equal(isOn(v), false, String(v));
  assert.equal(LOCAL_MODE, false); // npm test はビルドの値を入れない＝オフ
  // api の app/local_mode.py と同じ id（このパソコンの会社と人）
  const py = readFileSync(join(WEB, "..", "api", "app", "local_mode.py"), "utf8");
  assert.ok(py.includes(LOCAL_ME.user_id) && py.includes(LOCAL_ME.tenant_id));
  assert.ok(py.includes(`"${LOCAL_ME.tenant_name}"`));
});

test("LM2 手元モードでは token と自分の情報を「このパソコンの人」にし、401 でトークンを消さない", () => {
  const s = read("lib/api.ts");
  assert.match(s, /export function getToken\(\)[^{]*\{\s*\/\/[^\n]*\n\s*if \(LOCAL_MODE\) return LOCAL_TOKEN;/);
  assert.match(s, /return LOCAL_MODE \? \(LOCAL_ME as T\) : null;/);
  assert.match(s, /if \(!LOCAL_MODE && getToken\(\)\) setSession\(null\);/);
});

test("LM3 ログインが要るページは、手元モードではログイン画面へ送らずに中身を出す", () => {
  const s = read("components/RequireLogin.tsx");
  assert.match(s, /LOCAL_MODE \? "ok" : "checking"/);
  // 手元モードの分岐はログイン画面へ送る（router.replace）より前で return する
  const i = s.indexOf("if (LOCAL_MODE) {");
  const j = s.indexOf("router.replace(loginHref");
  assert.ok(i > 0 && j > i);
  assert.ok(s.slice(i, j).includes("return () =>"));
  assert.ok(s.includes("TSUGITE_LOCAL_MODE=1")); // api がオフのときの案内
});

test("LM4 右上の「ログイン」・メニューの「ログイン・会社の管理」・ログイン画面を、手元モードでは出さない", () => {
  const h = read("components/HeaderAuth.tsx");
  assert.match(h, /if \(LOCAL_MODE\) \{[\s\S]*?💻 このパソコン[\s\S]*?\}\s*return <LoginLink \/>;/);
  const lay = read("app/layout.tsx");
  assert.match(lay, /\{!LOCAL_MODE && \(\s*<li className="sm:hidden">\s*<Link href="\/login"/);
  const login = read("app/login/page.tsx");
  assert.match(login, /export default function LoginRoute\(\) \{[\s\S]*?if \(LOCAL_MODE\) return <LocalModeNotice \/>;/);
  assert.ok(login.includes("LOCAL_SHARED_PC_NOTICE"));
  const lm = read("lib/localMode.ts");
  assert.ok(lm.includes("ログインは要りません。このパソコンの中だけで動きます。"));
  assert.ok(lm.includes("同じパソコンを使う人は、誰でも全部のマニュアル・データを見たり直したりできます。"));
});

test("LM5 「作る」ボタンは手元モードでは最初から作る画面へ（ログイン画面を通らない）", () => {
  for (const f of ["components/HeaderCreateButton.tsx", "components/ThumbCaptureButton.tsx"]) {
    assert.ok(read(f).includes("useState(LOCAL_MODE)"), f);
  }
  assert.ok(read("components/CreateManualButton.tsx").includes('href={LOCAL_MODE ? "/upload" : href}'));
});

test("LM6 ビルドのときに TSUGITE_LOCAL_MODE を web に渡す（Dockerfile と compose。β配布キットは既定でオン）", () => {
  const d = read("Dockerfile");
  assert.match(d, /ARG NEXT_PUBLIC_TSUGITE_LOCAL_MODE=0\nENV NEXT_PUBLIC_TSUGITE_LOCAL_MODE=\$NEXT_PUBLIC_TSUGITE_LOCAL_MODE/);
  const c = readFileSync(join(WEB, "..", "docker-compose.yml"), "utf8");
  assert.ok(c.includes("NEXT_PUBLIC_TSUGITE_LOCAL_MODE: ${TSUGITE_LOCAL_MODE:-1}"));
  assert.ok(c.includes("      TSUGITE_LOCAL_MODE: ${TSUGITE_LOCAL_MODE:-1}"));
});

test("LM7 手元モードの受講管理の案内に「ログインした人だけ」を出さない", () => {
  const s = read("app/learning/layout.tsx");
  assert.match(s, /import \{ LOCAL_MODE \} from "@\/lib\/localMode"/);
  const local = s.slice(s.indexOf("{LOCAL_MODE"), s.indexOf(":", s.indexOf("{LOCAL_MODE")));
  assert.match(local, /このパソコンを使う人なら誰でも使えます/);
  assert.doesNotMatch(local, /ログインした人だけ/);
});

test("LM8 画面に出る「ログイン」の文がある所は決まった所だけ（手元モードで出ない条件を確かめた所）。新しく足したら手元モードで出ないか見直す", () => {
  const files = [];
  const walk = (d) => {
    for (const e of readdirSync(join(WEB, d), { withFileTypes: true })) {
      const p = join(d, e.name);
      if (e.isDirectory()) walk(p);
      else if (p.endsWith(".tsx")) files.push(p);
    }
  };
  walk("app");
  walk("components");
  const visible = (src) =>
    src.split("\n").filter((l) => /ログイン/.test(l) && !/^\s*(\/\/|\*|\/\*|\{\/\*)/.test(l));
  const found = files.filter((f) => visible(read(f)).length > 0).sort();
  assert.deepEqual(found, [
    "app/import/page.tsx", // me が無いときだけ（手元モードは最初から LOCAL_ME）
    "app/insights/page.tsx", // 管理者でないときだけ／下の注記は LOCAL_MODE で分ける
    "app/layout.tsx", // メニューは !LOCAL_MODE で隠す
    "app/learning/layout.tsx", // LOCAL_MODE で分ける
    "app/login/page.tsx", // 手元モードは LocalModeNotice だけ
    "components/HeaderAuth.tsx", // 手元モードは「💻 このパソコン」
    "components/HeaderCreateButton.tsx", // 説明だけ
    "components/ManualAdminPanel.tsx", // me が無いときだけ
    "components/RequireLogin.tsx", // 手元モードでは api がずれたときの案内だけ
    "components/ThumbCaptureButton.tsx", // 説明だけ
  ]);
  const ins = read("app/insights/page.tsx");
  const i = ins.indexOf("記録するのは");
  assert.ok(ins.lastIndexOf("{LOCAL_MODE", i) > ins.lastIndexOf("</section>", i), "注記は LOCAL_MODE で分ける");
  assert.match(ins, /記録するのは、このパソコンでマニュアル一覧から探した言葉と/);
});

