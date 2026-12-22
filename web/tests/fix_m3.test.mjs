// M3（スマホ幅 375px で /ops・/ops/slotting に横スクロールが出る）のテスト。docs/TEST_PLAN.md §24。
// 実行: npm test（node --test。追加の依存なし）
// 原因: 列数の指定が lg: などの画面幅つきだけの grid は、スマホ幅で列の幅が「中身の最小幅」になる。
// 中の表（横スクロールの枠に入れてある）の幅がそのまま列の幅になり、ページ全体が広がっていた。
// 直し方: スマホ幅の列を grid-cols-1（minmax(0, 1fr)）にして、列が画面幅より広がらないようにする。
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = (p) => readFileSync(join(WEB, p), "utf8");

function walk(dir) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) out.push(...walk(p));
    else if (p.endsWith(".tsx")) out.push(p);
  }
  return out;
}

// className="..." と className={`...`} の中身を取り出す（複数行も可）。
function classNames(src) {
  const out = [];
  const re = /className=(?:"([^"]*)"|\{`([^`]*)`\})/g;
  let m;
  while ((m = re.exec(src))) {
    const line = src.slice(0, m.index).split("\n").length;
    out.push({ cls: (m[1] ?? m[2]).replace(/\s+/g, " "), line });
  }
  return out;
}

// 画面幅つきの列指定（sm:/md:/lg:/xl:/2xl:grid-cols-N）だけで、スマホ幅の列指定がない grid。
function unsafeGrids(src) {
  return classNames(src).filter(({ cls }) => {
    const tokens = cls.split(" ");
    if (!tokens.includes("grid")) return false;
    const responsive = tokens.some((t) => /^(sm|md|lg|xl|2xl):grid-cols-/.test(t));
    const base = tokens.some((t) => /^grid-cols-/.test(t));
    return responsive && !base;
  });
}

test("M3 再現: /ops と /ops/slotting の2列の枠に、スマホ幅の列指定（grid-cols-1）がある", () => {
  for (const p of ["app/ops/page.tsx", "app/ops/slotting/page.tsx"]) {
    const bad = unsafeGrids(read(p));
    assert.deepEqual(
      bad.map((b) => `${p}:${b.line} ${b.cls}`),
      [],
      "lg:grid-cols-2 だけだと、スマホ幅で中の表の幅だけ列が広がる",
    );
  }
});

test("M3 全ページ: 画面幅つきの列指定だけの grid を作らない（スマホ幅は grid-cols-1）", () => {
  const files = [...walk(join(WEB, "app")), ...walk(join(WEB, "components"))];
  const bad = [];
  for (const f of files) {
    for (const b of unsafeGrids(readFileSync(f, "utf8"))) bad.push(`${relative(WEB, f)}:${b.line} ${b.cls}`);
  }
  assert.deepEqual(bad, []);
});

test("M3 表: /ops と /ops/slotting の表は横スクロールの枠（overflow-x-auto / overflow-auto）の中にある", () => {
  for (const p of ["app/ops/page.tsx", "app/ops/slotting/page.tsx"]) {
    const src = read(p);
    const lines = src.split("\n");
    lines.forEach((l, i) => {
      if (!l.includes("<table")) return;
      const before = lines.slice(Math.max(0, i - 2), i).join(" ");
      assert.match(before, /overflow-(x-)?auto/, `${p}:${i + 1} の表は横スクロールの枠に入れる`);
    });
  }
});

test("M3 検出器の確認: lg: だけの grid は検出し、grid-cols-1 つきは通す", () => {
  assert.equal(unsafeGrids('<div className="grid gap-6 lg:grid-cols-2">').length, 1);
  assert.equal(unsafeGrids('<div className={`mt-4 grid\n gap-4 md:grid-cols-2`}>').length, 1);
  assert.equal(unsafeGrids('<div className="grid grid-cols-1 gap-6 lg:grid-cols-2">').length, 0);
  assert.equal(unsafeGrids('<div className="grid grid-cols-3 gap-2">').length, 0);
  assert.equal(unsafeGrids('<div className="flex lg:grid-cols-2">').length, 0);
});
