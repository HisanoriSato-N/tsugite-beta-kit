"use client";

// 検索の記録。会社の管理者だけが見られる。自分の会社の分だけ。
// よく探された言葉・見つからなかった言葉・AI への質問の「見当たりません」を並べ、
// そこから「このマニュアルを作る」（撮って作る／文書から作る）へ進める。

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { ApiError, cachedMe, getSearchInsights } from "@/lib/api";
import { createLinks, INSIGHT_DAYS, zeroRate } from "@/lib/insightsText";
import type { InsightRow, Me, SearchInsights } from "@/lib/types";
import { jstDate } from "@/lib/datetime";
import { LOCAL_ME, LOCAL_MODE } from "@/lib/localMode";

function CreateButtons({ q }: { q: string }) {
  const l = createLinks(q);
  return (
    <div className="flex flex-wrap gap-2" data-testid="create-from-insight">
      <Link
        href={l.video}
        className="inline-flex min-h-[44px] items-center rounded-lg bg-brand-orange px-3 text-sm font-bold text-white no-underline hover:opacity-90"
      >
        🎥 撮って作る
      </Link>
      <Link
        href={l.document}
        className="inline-flex min-h-[44px] items-center rounded-lg border-2 border-brand-ink bg-white px-3 text-sm font-bold text-heading no-underline hover:bg-slate-50"
      >
        📄 文書から作る
      </Link>
    </div>
  );
}

function Rows({
  rows,
  empty,
  showCreate,
  testid,
}: {
  rows: InsightRow[];
  empty: string;
  showCreate: boolean;
  testid: string;
}) {
  if (rows.length === 0) return <p className="text-sm text-slate-500">{empty}</p>;
  return (
    <ol className="divide-y divide-slate-100" data-testid={testid}>
      {rows.map((r, i) => (
        <li key={`${r.query}-${i}`} className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0">
            <p className="break-words font-bold text-heading">
              <span className="mr-2 text-sm text-slate-400">{i + 1}</span>
              {r.query}
            </p>
            <p className="text-xs text-slate-500">
              {r.count} 回
              {r.zero_count > 0 && <span className="ml-2 font-bold text-safety">0件 {r.zero_count} 回</span>}
              {r.last_at && <span className="ml-2">最後：{jstDate(r.last_at)}</span>}
            </p>
          </div>
          {showCreate && <CreateButtons q={r.query} />}
        </li>
      ))}
    </ol>
  );
}

export default function InsightsPage() {
  const [me, setMe] = useState<Me | null>(LOCAL_MODE ? (LOCAL_ME as Me) : null);
  const [ready, setReady] = useState(false);
  const [days, setDays] = useState<number>(30);
  const [data, setData] = useState<SearchInsights | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setMe(cachedMe<Me>());
    setReady(true);
    const on = () => setMe(cachedMe<Me>());
    window.addEventListener("logimanual:auth", on);
    return () => window.removeEventListener("logimanual:auth", on);
  }, []);

  const load = useCallback(async (d: number) => {
    setError(null);
    try {
      setData(await getSearchInsights(d));
    } catch (e) {
      setData(null);
      setError(
        e instanceof ApiError && e.status === 403
          ? "検索の記録は、会社の管理者だけが見られます。"
          : e instanceof Error
            ? e.message
            : "読み込めませんでした",
      );
    }
  }, []);

  useEffect(() => {
    if (me?.role === "admin") load(days);
  }, [me, days, load]);

  if (!ready) return null;
  if (!me || me.role !== "admin") {
    return (
      <div className="mx-auto max-w-3xl px-4 py-10">
        <h1 className="text-2xl font-black text-heading">🔎 検索の記録</h1>
        <div className="mt-4 rounded-xl border-2 border-slate-200 bg-white p-5" data-testid="insights-closed">
          <p className="font-bold text-heading">この画面は、会社の管理者だけが見られます。</p>
          <p className="mt-1 text-sm text-slate-600">
            {me ? `いまは「${me.role_label}」でログインしています。` : "ログインしていません。"}
            管理者の方にお願いしてください。
          </p>
          {!me && (
            <Link href="/login" className="mt-3 inline-block text-link underline">
              ログインする
            </Link>
          )}
        </div>
      </div>
    );
  }

  const rate = data ? zeroRate(data.search_total, data.search_zero_total) : null;

  return (
    <div className="mx-auto max-w-5xl px-4 py-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-black text-heading sm:text-3xl">🔎 検索の記録</h1>
          <p className="mt-1 text-sm text-slate-600">
            {me.tenant_name} の中で、探された言葉と、見つからなかった言葉です。足りないマニュアルを見つけて作れます。
          </p>
        </div>
        <div className="flex gap-2" role="group" aria-label="期間">
          {INSIGHT_DAYS.map((d) => (
            <button
              key={d}
              type="button"
              onClick={() => setDays(d)}
              className={`min-h-[44px] rounded-lg border-2 px-3 text-sm font-bold ${
                days === d ? "border-brand-orange bg-brand-orange text-white" : "border-slate-200 bg-white text-heading"
              }`}
            >
              {d}日
            </button>
          ))}
        </div>
      </div>

      {error && (
        <div className="danger-box mt-4">
          <p className="font-bold">{error}</p>
        </div>
      )}

      {data && (
        <>
          <div className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="rounded-xl border-2 border-slate-200 bg-white p-4">
              <p className="text-xs font-bold text-slate-500">検索の回数</p>
              <p className="text-3xl font-black text-heading">{data.search_total}</p>
            </div>
            <div className="rounded-xl border-2 border-slate-200 bg-white p-4">
              <p className="text-xs font-bold text-slate-500">見つからなかった検索</p>
              <p className="text-3xl font-black text-safety">
                {data.search_zero_total}
                {rate != null && <span className="ml-2 text-base font-bold text-slate-500">（{rate}%）</span>}
              </p>
            </div>
            <div className="rounded-xl border-2 border-slate-200 bg-white p-4">
              <p className="text-xs font-bold text-slate-500">AI の「見当たりません」</p>
              <p className="text-3xl font-black text-safety">{data.qa_not_found_total}</p>
            </div>
          </div>

          <section className="mt-6 rounded-xl border-2 border-brand-orange bg-white p-5">
            <h2 className="text-lg font-black text-heading">⚠ 見つからなかった言葉</h2>
            <p className="mb-2 text-xs text-slate-500">探したのに 0 件だった言葉。マニュアルを作る候補です。</p>
            <Rows rows={data.zero_result_queries} empty="見つからなかった検索はありません。" showCreate testid="zero-rows" />
          </section>

          <section className="mt-6 rounded-xl border-2 border-brand-orange bg-white p-5">
            <h2 className="text-lg font-black text-heading">💬 AI への質問で「見当たりません」だったもの</h2>
            <p className="mb-2 text-xs text-slate-500">マニュアルに答えが無かった質問です。</p>
            <Rows rows={data.qa_not_found} empty="「見当たりません」だった質問はありません。" showCreate testid="qa-rows" />
          </section>

          <section className="mt-6 rounded-xl border-2 border-slate-200 bg-white p-5">
            <h2 className="text-lg font-black text-heading">📈 よく探された言葉</h2>
            <p className="mb-2 text-xs text-slate-500">全角・半角、ひらがな・カタカナの違いは同じ言葉として数えます。</p>
            <Rows rows={data.top_queries} empty="まだ検索の記録がありません。" showCreate={false} testid="top-rows" />
          </section>

          <p className="mt-6 text-xs text-slate-500">
            {LOCAL_MODE
              ? "記録するのは、このパソコンでマニュアル一覧から探した言葉と、AI への質問だけです。"
              : "記録するのは、ログインした人がマニュアル一覧で探した言葉と、AI への質問だけです。ほかの会社の記録は入りません。"}
          </p>
        </>
      )}
    </div>
  );
}
