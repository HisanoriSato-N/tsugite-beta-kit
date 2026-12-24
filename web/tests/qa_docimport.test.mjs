// 「AIに質問（出典つき）」と「文書からマニュアル」の画面側テスト（npm test）。
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

test("Q1 送る前の確かめ：古い形式・対象外・空・大きすぎを分かる言葉で断る", async () => {
  const { precheckDocument, DOC_ACCEPT, DOC_MAX_BYTES } = await import("../lib/docImport.ts");
  assert.equal(DOC_ACCEPT, ".pdf,.docx,.xlsx,.pptx");
  for (const name of ["手順.pdf", "手順.DOCX", "表.xlsx", "スライド.pptx"]) {
    assert.equal(precheckDocument({ name, size: 1000 }), null, name);
  }
  assert.match(precheckDocument({ name: "手順.doc", size: 10 }), /古い形式のWord.*\.docx/);
  assert.match(precheckDocument({ name: "表.xls", size: 10 }), /\.xlsx/);
  assert.match(precheckDocument({ name: "スライド.ppt", size: 10 }), /PowerPoint/);
  assert.match(precheckDocument({ name: "メモ.txt", size: 10 }), /PDF・Word/);
  assert.match(precheckDocument({ name: "空.pdf", size: 0 }), /空/);
  assert.match(precheckDocument({ name: "大.pdf", size: DOC_MAX_BYTES + 1 }), /大きすぎます.*30MB/);
});

test("Q2 サーバーの上限（30MB）と画面の上限がそろっている", () => {
  const api = readFileSync(join(WEB, "..", "api", "app", "routers", "documents.py"), "utf8");
  assert.match(api, /DEFAULT_MAX_DOC_BYTES = 30 \* 1024 \* 1024/);
});

test("Q3 出典の1行：マニュアル名・手順番号・手順の題名", async () => {
  const { citationLabel } = await import("../lib/qaText.ts");
  assert.equal(citationLabel({ manual_title: "台車の点検", step_no: "4", step_title: "ブレーキを確かめる" }),
    "台車の点検・手順4・ブレーキを確かめる");
  assert.equal(citationLabel({ manual_title: "台車の点検", step_no: null, step_title: null }), "台車の点検");
});

test("Q4 一覧の上に「AIに質問」があり、ログイン中だけ出る。出典は押すと飛べる", () => {
  const list = read("app/manuals/page.tsx");
  assert.match(list, /<AskAIPanel \/>/);
  const panel = read("components/AskAIPanel.tsx");
  assert.match(panel, /if \(!me\) return null/);
  assert.match(panel, /href=\{c\.url\}/);
  assert.match(panel, /マニュアルに見当たりません/);
  assert.match(panel, /今日あと/);
  assert.match(panel, /近い手順（答えではありません）/);
  // 秒があるものは ▶ と mm:ss を出す
  assert.match(panel, /formatMmSs\(c\.t\)/);
});

test("Q5 文書から作る入口：一覧・動画の作成画面・メニューから /import へ行ける", () => {
  assert.ok(existsSync(join(WEB, "app/import/page.tsx")));
  assert.match(read("app/manuals/page.tsx"), /href="\/import"/);
  assert.match(read("app/upload/page.tsx"), /href="\/import"/);
  assert.match(read("app/layout.tsx"), /href="\/import"/);
  const page = read("app/import/page.tsx");
  assert.match(page, /importDocument\(/);
  assert.match(page, /precheckDocument\(/);
  assert.match(page, /\/jobs\/\$\{r\.job_id\}\?doc=1/);
});

test("Q6 ファイルは FormData で送る（JSON の Content-Type を付けない）", () => {
  const api = read("lib/api.ts");
  const fn = api.slice(api.indexOf("export async function importDocument"));
  const body = fn.slice(0, fn.indexOf("\n}\n"));
  assert.match(body, /new FormData\(\)/);
  assert.doesNotMatch(body, /Content-Type/);
  assert.match(body, /\/api\/documents\/import/);
});

test("Q7 進み具合：文書の段（読み取り・手順に分ける・図を付ける・仕上げ）。できたら確認画面へ", () => {
  const stepper = read("components/StageStepper.tsx");
  for (const w of ["読み取り", "手順に分ける", "図を付ける", "仕上げ"]) assert.match(stepper, new RegExp(w));
  const job = read("app/jobs/[id]/page.tsx");
  assert.match(job, /isDoc \? `\/manuals\/\$\{manualId\}\/source`/);
  assert.match(job, /kind=\{isDoc \? "document" : "video"\}/);
});

test("Q8 確認画面：元のページと手順を並べ、要確認の印・動画の URL と秒・公開の操作がある", () => {
  const page = read("app/manuals/[id]/source/page.tsx");
  assert.match(page, /getManualSource\(/);
  assert.match(page, /data-testid="source-page"/);
  assert.match(page, /data-testid="needs-review"/);
  assert.match(page, /patch\.youtube_url/);
  assert.match(page, /patch\.timestamp_sec/);
  assert.match(page, /<ManualAdminPanel/);
  assert.match(page, /lg:grid-cols-2/);
});

test("Q9 「文書から作成」の印：一覧のカードと詳細。詳細は動画の代わりに案内を出す", () => {
  assert.match(read("app/manuals/page.tsx"), /source_kind === "document"[\s\S]*📄 文書から作成/);
  const detail = read("app/manuals/[id]/page.tsx");
  assert.match(detail, /data-testid="doc-badge"/);
  assert.match(detail, /data-testid="doc-no-video"/);
});

test("Q10 新しい画面に料金を入れていない", () => {
  for (const f of ["components/AskAIPanel.tsx", "app/import/page.tsx", "app/manuals/[id]/source/page.tsx", "lib/docImport.ts", "lib/qaText.ts"]) {
    const s = read(f);
    assert.doesNotMatch(s, /円\/|料金|価格|￥|¥/, f);
  }
});
