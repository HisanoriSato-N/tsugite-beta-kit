// プラットフォーム化の画面側テスト（npm test）。
// 表記ゆれの正規化（API の text_norm.py と同じ規則）・予備モードの横断検索・
// スマホ（375px）の固定バー・書き出しの折りたたみ・入口の言葉・物流改善はオプション。
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("P1 正規化：ﾃｰﾌﾟ・てーぷ・テープ・テ－プ は同じ形になる（API と同じ規則）", async () => {
  const { normalize, tokens } = await import("../lib/textNorm.ts");
  for (const v of ["ﾃｰﾌﾟ", "てーぷ", "テープ", "テ－プ", "ﾃ-ﾌﾟ"]) assert.equal(normalize(v), "てーぷ");
  assert.equal(normalize("ＴＡＰＥ　１０ｍｍ"), "tape 10mm");
  assert.deepEqual(tokens("  テープ　 カッター "), ["てーぷ", "かったー"]);
});

const MANUAL = {
  id: "m1", job_id: "j", title: "箱のギフトラッピング", manual_type: "fieldwork", language: "ja",
  version: "v1.0", created_at: "2026-07-16T00:00:00Z", glossary: [{ id: "g", term: "キャラメル包み", definition: "箱を回さない包み方" }],
  sections: [{ id: "s", order_idx: 0, kind: "steps", title: "作業手順", body_md: null, steps: [
    { id: "a", order_idx: 0, step_no: "1", title: "箱を置く", description_md: "台の中央に置く", is_critical: false, timestamp_sec: 1, frames: [] },
    { id: "b", order_idx: 1, step_no: "2", title: "留める", description_md: "両面テープを貼る", safety_warning: "カッターの刃に注意", is_critical: true, timestamp_sec: 10, frames: [] },
  ] }],
};

test("P2 予備モードの横断検索：説明・注意書き・字幕・用語集に当たり、表記ゆれを吸収し、AND で絞る", async () => {
  const lf = await import("../lib/libraryFallback.ts");
  const rows = [{ summary: lf.summarizeManual(MANUAL), entries: lf.buildFallbackEntries(MANUAL, [{ start: 11, end: 12, text: "シーラーを使う" }]) }];
  for (const q of ["ﾃｰﾌﾟ", "てーぷ", "テープ"]) {
    const r = lf.searchFallback(rows, { q });
    assert.equal(r.total, 1, q);
    assert.equal(r.items[0].hits[0].step_no, "2");
  }
  assert.equal(lf.searchFallback(rows, { q: "かったー" }).total, 1);
  const cap = lf.searchFallback(rows, { q: "ｼｰﾗｰ" }).items[0].hits[0];
  assert.equal(cap.kind, "caption");
  assert.equal(cap.step_no, "2");
  assert.equal(lf.searchFallback(rows, { q: "きゃらめる" }).total, 1);
  assert.equal(lf.searchFallback(rows, { q: "テープ 存在しない" }).total, 0);
  assert.equal(lf.searchFallback(rows, { site: "（未分類）" }).total, 1);
  assert.equal(rows[0].summary.critical_count, 1);
});

test("P3 一覧ページがあり、ヘッダーに「マニュアル一覧」の入口がある", () => {
  const list = read("app/manuals/page.tsx");
  assert.match(list, /listManuals\(/);
  assert.match(list, /getFacets\(/);
  const layout = read("app/layout.tsx");
  assert.match(layout, /href="\/manuals"/);
  assert.match(layout, /マニュアル一覧/);
});

test("P4 スマホの詳細画面：検索と今の手順を上に固定、書き出しは折りたたみ", () => {
  const page = read("app/manuals/[id]/page.tsx");
  assert.match(page, /data-testid="mobile-sticky-bar"/);
  assert.match(page, /sticky top-0/);
  assert.match(page, /lg:hidden/);
  assert.match(page, /<details[^>]*data-testid="export-collapse"/);
});

test("P5 入口の言葉は業種を問わない（物流専用の言葉を前に出さない）、物流改善はオプション", () => {
  const top = read("app/page.tsx");
  assert.match(top, /現場のための動画マニュアルプラットフォーム/);
  for (const w of ["撮るだけでマニュアル", "作業単価", "能率"]) assert.match(top, new RegExp(w));
  const layout = read("app/layout.tsx");
  assert.match(layout, /オプション/);
  assert.doesNotMatch(layout, /物流現場向け 図解マニュアル自動生成/);
  assert.doesNotMatch(read("app/layout.tsx"), /title: "LogiManual｜物流現場向け/);
});

test("P6 アップロードで題名・フォルダ（現場・工程）・タグ・作業者を入れられる", () => {
  const up = read("app/upload/page.tsx");
  for (const k of ["folderSite", "folderProcess", "tags", "workerName", "title"]) assert.match(up, new RegExp(k));
});

test("P7 プレビューは /api-proxy で API へ中継（本番 API の CORS を変えずに動く）", () => {
  const cfg = read("next.config.js");
  assert.match(cfg, /api-proxy/);
  assert.match(cfg, /VERCEL_ENV/);
  assert.match(read("lib/api.ts"), /NEXT_PUBLIC_API_PROXY === "1"/);
});

test("P8 サービス名は TSUGITE（画面・メタ情報・トップ）。® や ™ は付けない。内部の名前（localStorage のキー）は変えない", () => {
  const layout = read("app/layout.tsx");
  assert.match(layout, /title: "TSUGITE（ツギテ）｜現場のための動画マニュアルプラットフォーム"/);
  assert.match(layout, /siteName: "TSUGITE"/);
  assert.doesNotMatch(layout, /LogiManual/);
  assert.match(read("app/page.tsx"), /TSUGITE（ツギテ）/);
  assert.doesNotMatch(read("app/jobs/[id]/page.tsx"), /LogiManual/);
  for (const f of ["app/layout.tsx", "app/page.tsx"]) assert.doesNotMatch(read(f), /[®™]/);
  assert.match(read("lib/api.ts"), /logimanual:token/);
});

test("P9 ロゴ：ヘッダーは日の丸のマーク＋TSUGITE（仮の「T」は使わない）。赤 #ed272d はマークだけ、ボタンは安全オレンジ", () => {
  const layout = read("app/layout.tsx");
  assert.match(layout, /<BrandMark size=\{34\} \/>/);
  assert.doesNotMatch(layout, /bg-opbox-bar text-sm font-black text-white">\s*T\s*</);
  const mark = read("components/BrandMark.tsx");
  assert.match(mark, /#ed272d/);
  assert.match(mark, /viewBox="45 14 172 172"/);
  // 赤はマーク以外で使わない
  for (const f of ["app/globals.css", "tailwind.config.ts", "app/page.tsx", "app/manuals/page.tsx", "app/upload/page.tsx"]) {
    assert.doesNotMatch(read(f).toLowerCase(), /#ed272d/, f);
  }
  assert.match(read("tailwind.config.ts"), /orange: "#FF6A13"/);
  // ファビコン・アプリのアイコン・OGP 画像はファイルで置く（Next.js が自動で読む）
  for (const f of ["app/icon.svg", "app/favicon.ico", "app/apple-icon.png", "app/opengraph-image.png", "public/tsugite-mark.svg"]) {
    assert.ok(existsSync(join(WEB, f)), f);
  }
  assert.match(read("app/icon.svg"), /fill="#ed272d"/);
  // OGP 画像の URL の基準：β配布キットは手元のパソコンで動かすので、既定は localhost（NEXT_PUBLIC_SITE_URL で変えられる）
  assert.match(layout, /metadataBase: new URL\(SITE_URL\)/);
  assert.match(layout, /NEXT_PUBLIC_SITE_URL \?\? "http:\/\/localhost:3000"/);
  assert.match(layout, /process\.env\.NEXT_PUBLIC_SITE_URL \?\?/);
});

test("P10 案5のトップ：写真・業種の入口6つ・声でも探せる検索欄（JS なしでも /manuals?q= へ）", () => {
  const top = read("app/page.tsx");
  assert.match(top, /匠の技を、/);
  assert.match(top, /\/top-hero\.jpg/);
  assert.match(top, /<TopSearch \/>/);
  assert.match(top, /INDUSTRIES\.map/);
  const search = read("components/TopSearch.tsx");
  assert.match(search, /action="\/manuals"/);
  assert.match(search, /name="q"/);
  assert.match(search, /VoiceSearchButton/);
  const ind = read("lib/industries.ts");
  for (const w of ["建築・建設", "工場・製造", "農業・出荷", "物流・倉庫", "食品・調理", "清掃・保守"]) assert.match(ind, new RegExp(w));
  assert.ok(existsSync(join(WEB, "public/top-hero.jpg")));
});

test("P11 手袋でも押せる大きさ（56px 以上）と、屋外でも読める明暗差（文字は 7:1 目安）", () => {
  const css = read("app/globals.css");
  assert.match(css, /\.btn-primary \{\s*@apply[^;]*min-h-\[56px\][^;]*bg-brand-orange[^;]*text-black/);
  assert.match(css, /\.btn-secondary \{\s*@apply[^;]*min-h-\[56px\]/);
  assert.match(css, /\.input-lg \{\s*@apply[^;]*min-h-\[56px\]/);
  const tw = read("tailwind.config.ts");
  assert.match(tw, /link: "#0052A3"/);
  assert.match(tw, /500: "#475569"/);
  // 一覧・詳細・アップロードにも大きい検索欄・ボタン・業種の入口
  assert.match(read("app/manuals/page.tsx"), /className="input-lg/);
  assert.match(read("app/manuals/page.tsx"), /data-testid="industry-entry"/);
  assert.match(read("app/upload/page.tsx"), /data-testid="industry-entry"/);
  assert.match(read("app/upload/page.tsx"), /業種:\$\{industry\.label\}/);
  const detail = read("app/manuals/[id]/page.tsx");
  assert.match(detail, /min-h-\[56px\] min-w-0 flex-1 rounded-xl/);
  assert.match(detail, /<VoiceSearchButton/);
  // 明暗差の計算（WCAG の相対輝度）：黒×安全オレンジ・リンク色・灰色の文字が白地で 7:1 前後
  const lum = (hex) => {
    const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  };
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
  assert.ok(ratio("#000000", "#FF6A13") >= 7, "黒×オレンジ");
  assert.ok(ratio("#FFFFFF", "#FF6A13") < 3, "白×オレンジは読めない（使わない）");
  assert.ok(ratio("#0052A3", "#FFFFFF") >= 7, "リンク");
  assert.ok(ratio("#475569", "#FFFFFF") >= 7, "灰色の文字");
  assert.ok(ratio("#9A3412", "#FFFFFF") >= 7, "オレンジ系の文字");
});

test("P12 スマホ右下の「撮る」ボタン：親指の位置・スマホだけ・アップロード中などは出さない", () => {
  const btn = read("components/ThumbCaptureButton.tsx");
  assert.match(btn, /fixed bottom-\[max\(1rem,env\(safe-area-inset-bottom\)\)\] right-4/);
  assert.match(btn, /min-h-\[64px\]/);
  assert.match(btn, /sm:hidden/);
  assert.match(btn, /"\/upload", "\/login", "\/jobs\/"/);
  assert.match(read("app/layout.tsx"), /<ThumbCaptureButton \/>/);
  assert.match(read("app/layout.tsx"), /pb-24 sm:pb-0/);
});
