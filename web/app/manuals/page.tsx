"use client";

// マニュアル一覧・横断検索・フォルダ（現場 → 工程）・タグ。
// 検索は題名・手順の題名と説明・注意書き・操作・字幕・用語集が対象。
// 全角/半角・ひらがな/カタカナの違いは正規化して当てる（例：「ﾃｰﾌﾟ」「てーぷ」→「テープ」）。

import RequireLogin from "@/components/RequireLogin";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { getFacets, listManuals, mediaUrl } from "@/lib/api";
import type { Facets, ManualList, ManualSummary, SearchHit } from "@/lib/types";
import { jstDate } from "@/lib/datetime";
import { formatMmSs } from "@/components/StepPlayCard";
import VoiceSearchButton from "@/components/VoiceSearchButton";
import AskAIPanel from "@/components/AskAIPanel";
import { INDUSTRIES, findIndustry } from "@/lib/industries";

const HIT_KIND_JA: Record<string, string> = {
  title: "題名",
  meta: "フォルダ・タグ",
  section: "見出し",
  section_body: "本文",
  step_title: "手順",
  step_body: "説明",
  safety: "注意書き",
  op: "操作",
  caption: "字幕",
  glossary: "用語",
};

const STATUS_STYLE: Record<string, string> = {
  draft: "bg-slate-100 text-slate-600",
  reviewed: "bg-sky-100 text-sky-700",
  published: "bg-emerald-100 text-emerald-700",
};

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setV(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return v;
}

function hitHref(m: ManualSummary, h: SearchHit, q: string): string {
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (h.t != null && h.kind === "caption") params.set("t", String(Math.floor(h.t)));
  const qs = params.toString();
  return `/manuals/${m.id}${qs ? `?${qs}` : ""}${h.step_id ? `#step-${h.step_id}` : ""}`;
}

function ManualCard({ m, q, eager }: { m: ManualSummary; q: string; eager?: boolean }) {
  const thumb = m.thumbnail_url ? mediaUrl(m.thumbnail_url) : "";
  return (
    <li className="card flex flex-col overflow-hidden">
      <Link href={`/manuals/${m.id}${q ? `?q=${encodeURIComponent(q)}` : ""}`} className="block no-underline">
        <div className="relative aspect-video w-full bg-slate-100">
          {thumb ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={thumb} alt="" loading={eager ? "eager" : "lazy"} className="h-full w-full object-cover" />
          ) : (
            <div className="flex h-full items-center justify-center text-3xl text-slate-300">
              {m.source_kind === "document" ? "📄" : "🎞️"}
            </div>
          )}
          <span
            className={`absolute left-2 top-2 rounded px-2 py-0.5 text-[11px] font-bold ${STATUS_STYLE[m.status] ?? STATUS_STYLE.published}`}
          >
            {m.status_label}
          </span>
          {m.source_kind === "document" && (
            <span className="absolute right-2 top-2 rounded bg-white/95 px-2 py-0.5 text-[11px] font-bold text-brand-ink shadow-sm">
              📄 文書から作成
            </span>
          )}
        </div>
        <div className="p-4 pb-2">
          <p className="text-[11px] text-slate-400">
            {m.folder_site || "未分類"}
            {m.folder_process ? ` ／ ${m.folder_process}` : ""}
          </p>
          <h3 className="mt-1 line-clamp-2 text-base font-bold leading-snug text-heading">{m.title}</h3>
          <p className="mt-1 text-xs text-slate-500">
            {m.step_count} 手順
            {m.critical_count > 0 && <span className="text-safety"> ・★急所 {m.critical_count}</span>}
            {" ・ "}
            {m.version} ・ {jstDate(m.updated_at || m.created_at)}
          </p>
        </div>
      </Link>
      {(m.tags.length > 0 || m.worker_name) && (
        <div className="flex flex-wrap gap-1 px-4 pb-2">
          {m.worker_name && (
            <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-bold text-amber-700">
              👷 {m.worker_name}
            </span>
          )}
          {m.tags.map((t) => (
            <span key={t} className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600">
              #{t}
            </span>
          ))}
        </div>
      )}
      {m.hits.length > 0 && (
        <ul className="mx-4 mb-4 space-y-1 border-t border-slate-100 pt-2" data-testid="search-hits">
          {m.hits.map((h, i) => (
            <li key={i}>
              <Link href={hitHref(m, h, q)} className="block rounded px-1 py-0.5 text-xs no-underline hover:bg-amber-50">
                <span className="mr-1 rounded bg-opbox-bg px-1 text-[10px] font-bold text-opbox-bar">
                  {HIT_KIND_JA[h.kind ?? ""] ?? "一致"}
                  {h.step_no ? ` ${h.step_no}` : ""}
                  {h.kind === "caption" && h.t != null ? ` ${formatMmSs(h.t)}` : ""}
                </span>
                <span className="text-slate-600">{h.text}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

function ManualListInner() {
  const router = useRouter();
  const sp = useSearchParams();
  const [q, setQ] = useState(sp.get("q") ?? "");
  const site = sp.get("site") ?? "";
  const process = sp.get("process") ?? "";
  const tags = useMemo(() => sp.getAll("tag"), [sp]);
  const industry = findIndustry(sp.get("industry"));
  const dq = useDebounced(q, 250);

  const [data, setData] = useState<ManualList | null>(null);
  const [facets, setFacets] = useState<(Facets & { fallback?: boolean }) | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const setParam = useCallback(
    (patch: Record<string, string | string[] | null>) => {
      const next = new URLSearchParams(sp.toString());
      for (const [k, v] of Object.entries(patch)) {
        next.delete(k);
        if (Array.isArray(v)) v.forEach((x) => next.append(k, x));
        else if (v) next.set(k, v);
      }
      router.replace(`/manuals${next.toString() ? `?${next}` : ""}`, { scroll: false });
    },
    [router, sp],
  );

  // 検索語を URL にも残す（戻る・共有で同じ結果）
  useEffect(() => {
    if ((sp.get("q") ?? "") !== dq) setParam({ q: dq || null });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dq]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    listManuals({ q: dq || undefined, site: site || undefined, process: process || undefined, tags })
      .then((d) => !cancelled && setData(d))
      .catch((e) => !cancelled && setError(e instanceof Error ? e.message : "一覧を読み込めませんでした"))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [dq, site, process, tags]);

  useEffect(() => {
    getFacets().then(setFacets).catch(() => setFacets(null));
  }, []);

  const toggleTag = (t: string) =>
    setParam({ tag: tags.includes(t) ? tags.filter((x) => x !== t) : [...tags, t] });

  const FolderTree = (
    <nav aria-label="フォルダ" className="text-sm">
      <p className="mb-2 text-xs font-bold text-slate-400">フォルダ（現場 → 工程）</p>
      <ul className="space-y-1">
        <li>
          <button
            type="button"
            onClick={() => setParam({ site: null, process: null })}
            className={`w-full flex min-h-[48px] items-center rounded px-2 py-2 text-left ${!site ? "bg-brand-orange-soft font-bold text-brand-ink" : "text-heading hover:bg-slate-50"}`}
          >
            📚 すべて
          </button>
        </li>
        {(facets?.folders ?? []).map((f) => (
          <li key={f.site}>
            <button
              type="button"
              onClick={() => setParam({ site: f.site, process: null })}
              className={`flex min-h-[48px] w-full items-center justify-between rounded px-2 py-2 text-left ${site === f.site && !process ? "bg-brand-orange-soft font-bold text-brand-ink" : "text-heading hover:bg-slate-50"}`}
            >
              <span>📁 {f.site}</span>
              <span className="text-xs text-slate-400">{f.count}</span>
            </button>
            {site === f.site && f.processes.length > 0 && (
              <ul className="ml-4 border-l border-slate-200 pl-2">
                {f.processes.map((p) => (
                  <li key={p.name}>
                    <button
                      type="button"
                      onClick={() => setParam({ site: f.site, process: p.name })}
                      className={`flex min-h-[44px] w-full items-center justify-between rounded px-2 py-2 text-left text-sm ${process === p.name ? "bg-brand-orange-soft font-bold text-brand-ink" : "text-heading hover:bg-slate-50"}`}
                    >
                      <span>└ {p.name}</span>
                      <span className="text-slate-400">{p.count}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
      {(facets?.tags.length ?? 0) > 0 && (
        <>
          <p className="mb-2 mt-5 text-xs font-bold text-slate-400">タグ（作業者・設備・言語など）</p>
          <div className="flex flex-wrap gap-2">
            {facets!.tags.map((t) => (
              <button
                key={t.name}
                type="button"
                onClick={() => toggleTag(t.name)}
                className={`min-h-[44px] rounded-full px-3 py-1 text-sm ${tags.includes(t.name) ? "bg-brand-ink text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"}`}
              >
                #{t.name} <span className="opacity-60">{t.count}</span>
              </button>
            ))}
          </div>
        </>
      )}
    </nav>
  );

  return (
    <div className="mx-auto max-w-6xl px-4 py-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-black text-heading">マニュアル一覧</h1>
          <p className="mt-1 text-sm text-slate-500">
            現場の技を、探せる・見返せる形で。題名だけでなく、手順の説明・注意書き・字幕まで横断して探せます。
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link href="/import" className="btn-secondary no-underline" data-testid="to-import">
            📄 文書から作る
          </Link>
          <Link href="/upload" className="btn-primary no-underline">
            🎥 撮ってマニュアルを作る
          </Link>
        </div>
      </div>

      {/* AI に質問。ログイン中だけ出る */}
      <AskAIPanel />

      <div className="mt-5">
        <label htmlFor="library-search" className="sr-only">
          マニュアルを横断検索
        </label>
        <div className="flex gap-2">
          <input
            id="library-search"
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="🔍 例：テープ／ｶｯﾀｰ／ふぉーくりふと（全角・半角・ひらがな・カタカナどれでも）"
            className="input-lg min-w-0 flex-1"
          />
          <VoiceSearchButton onText={setQ} />
        </div>
        <p className="mt-1 text-xs text-slate-500" aria-live="polite">
          {loading
            ? "探しています…"
            : data
              ? `${data.total} 件${dq ? `（「${dq}」で検索）` : ""}${site ? `・📁 ${site}${process ? ` ／ ${process}` : ""}` : ""}${tags.length ? `・${tags.map((t) => `#${t}`).join(" ")}` : ""}`
              : ""}
        </p>
      </div>

      {/* 業種から入る。押すと、その業種でよく使う言葉で探せる */}
      <nav aria-label="業種から入る" className="mt-4">
        <ul className="grid grid-cols-3 gap-2 lg:grid-cols-6" data-testid="industry-entry">
          {INDUSTRIES.map((ind) => {
            const on = industry?.id === ind.id;
            return (
              <li key={ind.id}>
                <button
                  type="button"
                  aria-pressed={on}
                  onClick={() => setParam({ industry: on ? null : ind.id })}
                  className={`flex min-h-[56px] w-full items-center justify-center gap-1 rounded-xl border-2 px-1 text-sm font-bold ${on ? "border-brand-orange bg-brand-orange-soft text-brand-ink" : "border-slate-200 bg-white text-brand-ink hover:border-brand-orange"}`}
                >
                  <span aria-hidden="true">{ind.icon}</span>
                  {ind.label}
                </button>
              </li>
            );
          })}
        </ul>
        {industry && (
          <div className="mt-3 rounded-xl border-2 border-brand-orange bg-brand-orange-soft p-3" data-testid="industry-keywords">
            <p className="text-sm font-bold text-brand-ink">
              {industry.icon} {industry.label}：この言葉で探す
            </p>
            <div className="mt-2 flex flex-wrap gap-2">
              {industry.keywords.map((k) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setQ(k)}
                  className="min-h-[48px] rounded-full border-2 border-brand-ink bg-white px-4 text-sm font-bold text-brand-ink"
                >
                  {k}
                </button>
              ))}
              <button
                type="button"
                onClick={() => toggleTag(`業種:${industry.label}`)}
                className="min-h-[48px] rounded-full bg-brand-ink px-4 text-sm font-bold text-white"
              >
                #業種:{industry.label} で絞る
              </button>
            </div>
          </div>
        )}
      </nav>

      {/* スマホ：フォルダは折りたたみ */}
      <details className="card mt-4 p-3 lg:hidden">
        <summary className="flex min-h-[48px] cursor-pointer items-center text-sm font-bold text-heading">
          📁 フォルダ・タグで絞り込む{site ? `（${site}${process ? ` ／ ${process}` : ""}）` : ""}
        </summary>
        <div className="mt-3">{FolderTree}</div>
      </details>

      <div className="mt-6 lg:grid lg:grid-cols-[220px_minmax(0,1fr)] lg:gap-8">
        <aside className="hidden lg:block">{FolderTree}</aside>
        <section>
          {error && (
            <div className="danger-box">
              <p className="font-bold">一覧を読み込めませんでした</p>
              <p className="mt-1 text-sm">{error}</p>
            </div>
          )}
          {data && data.items.length === 0 && !loading && (
            <div className="card p-8 text-center text-sm text-slate-500">
              {dq || site || tags.length ? "条件に合うマニュアルはありません。" : "まだマニュアルがありません。"}
              <div className="mt-3">
                <Link href="/upload" className="text-link underline">
                  動画からマニュアルを作る
                </Link>
              </div>
            </div>
          )}
          {data && data.items.length > 0 && (
            <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
              {data.items.map((m, i) => (
                <ManualCard key={m.id} m={m} q={dq} eager={i < 6} />
              ))}
            </ul>
          )}
          {data?.fallback && (
            <p className="mt-6 text-[11px] text-slate-400">
              ※ この環境のサーバーは旧版のため、一覧と検索は画面側で行っています（フォルダ・タグの保存は新しいサーバーの反映後に使えます）。
            </p>
          )}
        </section>
      </div>
    </div>
  );
}

export default function ManualListPage() {
  // ログイン必須化：一覧は会社のメンバーだけ。共有ページ /manuals/{id} は今までどおり
  return (
    <RequireLogin>
      <ManualListBody />
    </RequireLogin>
  );
}

function ManualListBody() {
  return (
    <Suspense fallback={<div className="mx-auto max-w-6xl px-4 py-20 text-center text-slate-400">読み込んでいます…</div>}>
      <ManualListInner />
    </Suspense>
  );
}
