// 続き（オフライン・検索の記録・翻訳と読み上げ・画像だけの PDF・小さな直し）の画面側テスト（npm test）。
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

// ---------------------------------------------------------------- 小さな直し
test("M1 急所の手順で「★急所★」が2重に出ない（題名の前に付けず、札だけ）", () => {
  const src = read("components/StepPlayCard.tsx");
  assert.equal((src.match(/★急所★/g) || []).length, 1);
  assert.match(src, /critical-badge">★急所★/);
});

test("M2 確認画面に「要確認」を外す・戻すボタンがあり、受け口を呼ぶ", () => {
  const page = read("app/manuals/[id]/source/page.tsx");
  assert.match(page, /data-testid="mark-reviewed"/);
  assert.match(page, /確かめた（要確認を外す）/);
  assert.match(page, /要確認に戻す/);
  assert.match(page, /markSourceStep\(manualId, step\.id, needsReview\)/);
  const api = read("lib/api.ts");
  assert.match(api, /source\/steps\/\$\{encodeURIComponent\(stepId\)\}/);
  assert.match(api, /method: "PATCH", body: JSON\.stringify\(\{ needs_review: needsReview \}\)/);
});

// ---------------------------------------------------------------- 検索の記録
test("L1 探された言葉・質問から、作るマニュアルの題名の案を作る", async () => {
  const { titleFromQuery } = await import("../lib/insightsText.ts");
  assert.equal(titleFromQuery("フォークリフトの点検"), "フォークリフトの点検");
  assert.equal(titleFromQuery("脚立の高さの決まりは？"), "脚立の高さの決まり");
  assert.equal(titleFromQuery("  シーラー  の温度は?  "), "シーラー の温度");
  assert.equal(titleFromQuery(""), "");
  assert.ok(titleFromQuery("あ".repeat(200)).length <= 60);
});

test("L2 「このマニュアルを作る」は撮って作る・文書から作るへ、題名を入れて進む", async () => {
  const { createLinks, titleParam } = await import("../lib/insightsText.ts");
  const l = createLinks("脚立の高さの決まりは？");
  assert.equal(l.video, "/upload?title=" + encodeURIComponent("脚立の高さの決まり") + "&from=insights");
  assert.equal(l.document, "/import?title=" + encodeURIComponent("脚立の高さの決まり") + "&from=insights");
  assert.equal(titleParam(l.document.slice("/import".length)), "脚立の高さの決まり");
  assert.equal(titleParam("?x=1"), "");
  for (const p of ["app/upload/page.tsx", "app/import/page.tsx"]) {
    assert.match(read(p), /titleParam\(window\.location\.search\)/, p);
  }
});

test("L3 0件の割合", async () => {
  const { zeroRate } = await import("../lib/insightsText.ts");
  assert.equal(zeroRate(0, 0), null);
  assert.equal(zeroRate(3, 1), 33);
  assert.equal(zeroRate(5, 5), 100);
});

test("L4 検索の記録の画面は管理者だけ（管理者でなければ中身を取りに行かない）・メニューに入口", () => {
  const page = read("app/insights/page.tsx");
  assert.ok(page.includes('if (me?.role === "admin") load(days);'));
  assert.match(page, /会社の管理者だけが見られます/);
  assert.match(page, /testid="zero-rows"/);
  assert.match(page, /testid="qa-rows"/);
  assert.match(read("app/layout.tsx"), /href="\/insights"/);
  assert.match(read("lib/api.ts"), /\/api\/insights\/search\?days=/);
});

// ---------------------------------------------------------------- 翻訳20言語・読み上げ
test("T1 日本語＋20言語。今までの9言語もそのまま・code は重ならない", async () => {
  const { LANGS, langOptionLabel } = await import("../lib/languages.ts");
  assert.equal(LANGS.length, 21);
  const codes = LANGS.map((l) => l.code);
  assert.equal(new Set(codes).size, 21);
  for (const c of ["ja", "en", "zh", "vi", "pt", "id", "th", "ko", "es"]) assert.ok(codes.includes(c), c);
  assert.equal(langOptionLabel(LANGS[0]), "日本語");
  assert.equal(langOptionLabel(LANGS.find((l) => l.code === "ne")), "नेपाली（ネパール語）");
  const types = read("lib/types.ts");
  for (const c of codes) assert.match(types, new RegExp(`\\| "${c}"`), c);
});

test("T2 声の選び方：言語タグの前方一致・端末の中の声を優先・無ければ null", async () => {
  const { pickVoice } = await import("../lib/languages.ts");
  const voices = [
    { name: "Kyoko", lang: "ja-JP", localService: true },
    { name: "Google 日本語", lang: "ja-JP", localService: false },
    { name: "Samantha", lang: "en-US", localService: true },
    { name: "Mei-Jia", lang: "zh_TW", localService: true },
    { name: "Ting-Ting", lang: "zh-CN", localService: true },
    { name: "Google Filipino", lang: "fil-PH", localService: false },
  ];
  assert.equal(pickVoice(voices, "ja").name, "Kyoko");
  assert.equal(pickVoice(voices, "en").name, "Samantha");
  assert.equal(pickVoice(voices, "zh-tw").name, "Mei-Jia"); // zh_TW も読める
  assert.equal(pickVoice(voices, "zh").name, "Ting-Ting"); // 簡体字に繁体字の声を使わない
  assert.equal(pickVoice(voices, "tl").name, "Google Filipino");
  assert.equal(pickVoice(voices, "ne"), null);
  assert.equal(pickVoice([], "ja"), null);
});

test("T3 声が無い言語はボタンを出さずに分かる言葉で伝える", async () => {
  const { noVoiceMessage } = await import("../lib/languages.ts");
  assert.match(noVoiceMessage("my"), /ミャンマー語の読み上げの声がありません/);
  const bar = read("components/ReadAloud.tsx");
  // 声が無いとき：説明の文だけ（ボタンなし）
  const noVoice = bar.slice(bar.indexOf("if (!ra.voice)"), bar.indexOf("const speaking"));
  assert.match(noVoice, /speech-no-voice/);
  assert.doesNotMatch(noVoice, /<button/);
  // 手順カードの「読む」も声があるときだけ
  const page = read("app/manuals/[id]/page.tsx");
  assert.match(page, /canSpeak=\{!!ra\.voice\}/);
  assert.match(read("components/StepPlayCard.tsx"), /canSpeak && onSpeak &&/);
  // 端末の標準の読み上げだけ（外の読み上げサービスを呼ばない＝費用0円）
  assert.match(bar, /new SpeechSynthesisUtterance/);
  assert.doesNotMatch(bar, /fetch\(|request</);
});

test("T4 読み上げる文：番号・題名・説明・注意。記号は読まない", async () => {
  const { stepSpeechText, plainForSpeech } = await import("../lib/languages.ts");
  assert.equal(
    stepSpeechText({ no: "2", title: "**テープ**で留める", description: "❶ 短い辺に貼る", safety: "⚠ 刃に注意" }),
    "2. テープで留める 短い辺に貼る 刃に注意",
  );
  assert.equal(plainForSpeech("[手順書](https://x) を見る"), "手順書 を見る");
  assert.equal(stepSpeechText({ title: "", description: null }), "");
});

test("T5 翻訳は言語を選んだときだけ取りに行く（自動で全言語を作らない）", () => {
  const page = read("app/manuals/[id]/page.tsx");
  const calls = page.match(/getTranslation\(/g) || [];
  assert.equal(calls.length, 2); // 選んだとき・「翻訳し直す」を押したとき だけ
  assert.doesNotMatch(page, /LANGS\.map\([^)]*getTranslation/);
});

// ---------------------------------------------------------------- 画像だけの PDF（OCR）
test("O1 取り込み画面：スキャンした PDF も読む（既定オン）・外したときだけ ocr=false を送る", async () => {
  const page = read("app/import/page.tsx");
  assert.match(page, /data-testid="ocr-option"/);
  assert.match(page, /useState\(true\)/);
  assert.match(page, /すべて「要確認」になります/);
  assert.doesNotMatch(page, /画像だけの PDF は今は読めません/);
  const api = read("lib/api.ts");
  assert.match(api, /if \(opts\.ocr === false\) fd\.append\("ocr", "false"\)/);
  const { OCR_MAX_PAGES } = await import("../lib/docImport.ts");
  assert.equal(OCR_MAX_PAGES, 30);
  const worker = readFileSync(join(WEB, "..", "worker", "logimanual", "docimport", "ocr_pages.py"), "utf8");
  assert.match(worker, new RegExp(`DEFAULT_MAX_PAGES = ${OCR_MAX_PAGES}`));
});

// ---------------------------------------------------------------- オフライン再生
test("F1 保存の決まり：会社ごとの箱・鍵にログインの印を入れない・新しい版", async () => {
  const s = await import("../lib/offlineStore.ts");
  assert.equal(s.cacheNameFor("t1"), "tsugite-offline-t1");
  assert.equal(s.cacheNameFor(null), "tsugite-offline-public");
  const k = s.offlineKey("m-1", "video");
  assert.ok(k.startsWith("https://offline.tsugite.invalid/m-1/"));
  assert.doesNotMatch(k, /token/);
  assert.equal(s.hasNewerVersion({ revision: 2, latestRevision: 3 }), true);
  assert.equal(s.hasNewerVersion({ revision: 3, latestRevision: 3 }), false);
  assert.equal(s.hasNewerVersion({ revision: 3, latestRevision: null }), false);
  assert.equal(s.formatBytes(0), "0 KB");
  assert.equal(s.formatBytes(5 * 1024 * 1024), "5.0 MB");
  assert.equal(s.formatBytes(300 * 1024 * 1024), "300 MB");
});

test("F2 ログアウト：その会社の行だけ消える・別の会社に入ったらほかの会社の分を消す", async () => {
  const s = await import("../lib/offlineStore.ts");
  const e = (id, tenant) => ({ id, tenant, title: id, revision: 1, version: "v1", savedAt: "", bytes: 10, hasVideo: false, steps: 1 });
  const list = [e("a", "t1"), e("b", "t2"), e("c", "public")];
  const { kept, removed } = s.withoutTenant(list, "t1");
  assert.deepEqual(kept.map((x) => x.id), ["b", "c"]);
  assert.deepEqual(removed.map((x) => x.id), ["a"]);
  const o = s.onlyTenant(list, "t2");
  assert.deepEqual(o.kept.map((x) => x.id), ["b", "c"]);
  assert.deepEqual(o.removedTenants, ["t1"]);
  assert.equal(s.totalBytes(list), 30);
  assert.deepEqual(s.parseIndex("壊れた"), []);
  assert.deepEqual(s.upsertEntry(list, e("a", "t1")).map((x) => x.id), ["a", "b", "c"]);
  // api.ts のログアウトがこれを呼ぶ
  const api = read("lib/api.ts");
  assert.match(api, /await clearOfflineTenant\(tenant\);\s*setSession\(null\);/);
  assert.match(api, /void pruneOtherTenants\(tenant\)/);
});

test("F3 サービスワーカー：/offline を覚え、通信が無いときに出す・API には触らない", () => {
  const sw = readFileSync(join(WEB, "public", "sw.js"), "utf8");
  assert.match(sw, /const OFFLINE_PAGE = "\/offline"/);
  assert.match(sw, /url\.origin !== self\.location\.origin\) return/);
  assert.match(sw, /\/_next\/static\//);
  assert.match(sw, /\$\{OFFLINE_PAGE\}\?id=\$\{m\[1\]\}/);
  assert.doesNotMatch(sw, /access_token/);
  assert.match(read("app/layout.tsx"), /<ServiceWorkerRegister \/>/);
  const page = read("app/offline/page.tsx");
  assert.match(page, /data-testid="offline-video"/);
  assert.match(page, /新しい版があります/);
  assert.match(page, /iPhone・iPad でのご注意/);
  assert.match(page, /grid-cols-1 gap-3 sm:grid-cols-3/);
  assert.doesNotMatch(page, /from "next\/link"/); // 通信なしでもページごと読み直せるよう素の <a>
  assert.match(read("app/manuals/[id]/page.tsx"), /<OfflineSaveButton manual=\{manual\} \/>/);
  assert.match(read("lib/offline.ts"), /\/offline\/\$\{part\}/);
});
