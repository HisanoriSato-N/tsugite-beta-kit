// 予備モードの一覧・横断検索。
// API が古く /api/manuals が無いとき（例：プレビューの画面 × 本番の API）でも、
// 既存の API（manual-options・manuals/{id}・captions）から画面側で同じ規則の検索をする。
// 規則は api/app/platform_core.py の build_search_doc / search_hits と同じ。
import type { Manual, ManualList, ManualSummary, SearchHit } from "./types";
import { normalize, tokens } from "./textNorm.ts";

export interface FallbackEntry {
  kind: string;
  text: string;
  norm: string;
  step_id: string | null;
  step_no: string | null;
  t: number | null;
}

export function summarizeManual(m: Manual): ManualSummary {
  const steps = m.sections.flatMap((s) => s.steps);
  let thumb: string | null = null;
  for (const s of [...m.sections].sort((a, b) => a.order_idx - b.order_idx)) {
    for (const st of [...s.steps].sort((a, b) => a.order_idx - b.order_idx)) {
      const f = st.frames[0];
      if (f && (f.annotated_url || f.raw_url)) {
        thumb = (f.annotated_url || f.raw_url) ?? null;
        break;
      }
    }
    if (thumb) break;
  }
  return {
    id: m.id,
    title: m.title,
    status: m.status ?? "published",
    status_label: m.status_label ?? "公開",
    revision: m.revision ?? 1,
    version: m.version,
    folder_site: m.folder_site ?? null,
    folder_process: m.folder_process ?? null,
    tags: m.tags ?? [],
    worker_name: m.worker_name ?? null,
    step_count: steps.length,
    critical_count: steps.filter((s) => s.is_critical).length,
    created_at: m.created_at,
    updated_at: m.updated_at ?? null,
    thumbnail_url: thumb,
    hits: [],
  };
}

export function buildFallbackEntries(
  m: Manual,
  captions: { start: number; end: number; text: string }[] = [],
): FallbackEntry[] {
  const out: FallbackEntry[] = [];
  const add = (kind: string, text: string | null | undefined, step_id: string | null = null,
    step_no: string | null = null, t: number | null = null) => {
    if (!text || !String(text).trim()) return;
    out.push({ kind, text: String(text).slice(0, 2000), norm: normalize(text).slice(0, 2000), step_id, step_no, t });
  };
  add("title", m.title);
  add("meta", [m.folder_site, m.folder_process, m.worker_name, ...(m.tags ?? [])].filter(Boolean).join(" "));
  const timed: { t: number; id: string; no: string }[] = [];
  for (const s of [...m.sections].sort((a, b) => a.order_idx - b.order_idx)) {
    add("section", s.title);
    add("section_body", s.body_md);
    [...s.steps].sort((a, b) => a.order_idx - b.order_idx).forEach((st, i) => {
      const no = st.step_no ? String(st.step_no) : String(i + 1);
      const t = st.timestamp_sec ?? null;
      add("step_title", st.title, st.id, no, t);
      add("step_body", st.description_md, st.id, no, t);
      add("safety", st.safety_warning, st.id, no, t);
      add("op", st.op_box_md, st.id, no, t);
      if (t != null) timed.push({ t, id: st.id, no });
    });
  }
  for (const g of m.glossary) add("glossary", `${g.term}：${g.definition}`);
  timed.sort((a, b) => a.t - b.t);
  for (const c of captions) {
    let owner: { id: string; no: string } | null = null;
    for (const x of timed) {
      if (x.t <= c.start + 0.001) owner = x;
      else break;
    }
    add("caption", c.text, owner?.id ?? null, owner?.no ?? null, c.start);
  }
  return out;
}

/** 当たった箇所の並び順（手順の中身を先に。長い本文は最後）。API の platform_core と同じ。 */
export const HIT_PRIORITY = [
  "step_title", "step_body", "safety", "op", "caption", "glossary", "title", "meta", "section", "section_body",
];

/** 語の前後だけを切り出す（正規化で長さが少し変わるので位置は目安）。 */
export function snippetAround(text: string, norm: string, token: string, width = 60): string {
  const pos = norm.indexOf(token);
  if (pos < 0 || text.length <= width) return text.slice(0, width);
  const start = Math.max(0, Math.min(pos - Math.floor(width / 3), text.length - width));
  return `${start > 0 ? "…" : ""}${text.slice(start, start + width)}${start + width < text.length ? "…" : ""}`;
}

export function hitsFor(entries: FallbackEntry[], toks: string[], limit = 3): { ok: boolean; hits: SearchHit[] } {
  if (toks.length === 0) return { ok: true, hits: [] };
  const found = new Set<string>();
  const all: { e: FallbackEntry; tok: string }[] = [];
  for (const e of entries) {
    const matched = toks.filter((t) => e.norm.includes(t));
    if (matched.length === 0) continue;
    matched.forEach((t) => found.add(t));
    all.push({ e, tok: matched[0] });
  }
  const rank = (k: string) => {
    const i = HIT_PRIORITY.indexOf(k);
    return i < 0 ? HIT_PRIORITY.length : i;
  };
  all.sort((a, b) => rank(a.e.kind) - rank(b.e.kind));
  const hits = all.slice(0, limit).map(({ e, tok }) => ({
    kind: e.kind,
    text: snippetAround(e.text.replace(/\s+/g, " "), e.norm, tok),
    step_id: e.step_id,
    step_no: e.step_no,
    t: e.t,
  }));
  return { ok: toks.every((t) => found.has(t)), hits };
}

export function searchFallback(
  rows: { summary: ManualSummary; entries: FallbackEntry[] }[],
  p: { q?: string; site?: string; process?: string; tags?: string[]; worker?: string; status?: string },
): ManualList {
  const toks = tokens(p.q);
  const wantTags = new Set((p.tags ?? []).map((t) => normalize(t)).filter(Boolean));
  const items: ManualSummary[] = [];
  for (const { summary: s, entries } of rows) {
    if (p.site != null && p.site !== "") {
      if (p.site === "（未分類）" ? !!s.folder_site : normalize(s.folder_site) !== normalize(p.site)) continue;
    }
    if (p.process && normalize(s.folder_process) !== normalize(p.process)) continue;
    if (wantTags.size && ![...wantTags].every((t) => s.tags.some((x) => normalize(x) === t))) continue;
    if (p.worker && normalize(s.worker_name) !== normalize(p.worker)) continue;
    if (p.status && s.status !== p.status) continue;
    const { ok, hits } = hitsFor(entries, toks);
    if (!ok) continue;
    items.push({ ...s, hits });
  }
  return { items, total: items.length, query: p.q ?? null, normalized_query: toks.join(" ") || null };
}
