"use client";

// 受講者用ページ（W3）。管理画面で作った受講リンク /learn/{割当ID} で開く。
// マニュアルを読んで「読み終えた」を押す → 確認テストがあれば答える（採点はサーバー）。
// 確認テストがないマニュアルは「読み終えた」で修了。修了したら修了証を出せる。
// ログインなしの名簿方式なので、その旨をページの上に出す。

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import ComprehensionQuiz from "@/components/ComprehensionQuiz";
import MarkdownText from "@/components/MarkdownText";
import StepCard from "@/components/StepCard";
import { StatusBadge, errText, scoreText } from "@/components/learning/LearningParts";
import {
  ApiError,
  getLearnerQuiz,
  getLearnerView,
  getManual,
  getManualVideo,
  markViewed,
  mediaUrl,
  submitLearnerQuiz,
} from "@/lib/api";
import type { LearnerQuizQuestion, LearnerView, Manual, ManualVideo } from "@/lib/types";

function dueText(d: string | null): string {
  if (!d) return "期限なし";
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d);
  return m ? `${Number(m[2])}月${Number(m[3])}日まで` : d;
}

export default function LearnerPage() {
  const params = useParams<{ aid: string }>();
  const aid = typeof params?.aid === "string" ? params.aid : "";
  const [view, setView] = useState<LearnerView | null>(null);
  const [manual, setManual] = useState<Manual | null>(null);
  // 動画はこのページの中で見せる（TP-BH20-01）。/manuals/{id} は理解度チェックの正解・解説を出すので案内しない。
  const [video, setVideo] = useState<ManualVideo | null>(null);
  const [questions, setQuestions] = useState<LearnerQuizQuestion[]>([]);
  const [invalid, setInvalid] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!aid) return;
    try {
      const v = await getLearnerView(aid);
      setView(v);
      const [m, q, vid] = await Promise.all([
        getManual(v.manual_id).catch(() => null),
        v.has_quiz ? getLearnerQuiz(aid).then((r) => r.questions) : Promise.resolve([]),
        getManualVideo(v.manual_id).catch(() => null),
      ]);
      setManual(m);
      setVideo(vid);
      setQuestions(q);
    } catch (e) {
      if (e instanceof ApiError && (e.status === 404 || e.status === 422)) setInvalid(true);
      else setError(errText(e));
    }
  }, [aid]);

  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);

  async function finishReading() {
    setBusy(true);
    setError(null);
    try {
      setView(await markViewed(aid));
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  if (invalid) {
    return (
      <div className="mx-auto max-w-xl px-4 py-12 text-center">
        <h1 className="text-xl font-black text-heading">このリンクは使えません</h1>
        <p className="mt-2 text-sm text-slate-600">担当の方に確認してください。</p>
      </div>
    );
  }

  if (!view) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-10">
        {error ? (
          <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">{error}</p>
        ) : (
          <p className="text-sm text-slate-400">読み込み中…</p>
        )}
      </div>
    );
  }

  const completed = view.status === "completed";

  return (
    <div className="mx-auto max-w-3xl px-4 pb-16 pt-6">
      <p role="note" className="mb-4 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900">
        {view.notice}このページのリンクは、ほかの人に渡さないでください。
      </p>

      <header className="card p-5">
        <p className="text-sm text-slate-500">{view.learner_name}さんの受講ページ</p>
        <h1 className="mt-1 text-2xl font-black text-heading">{view.manual_title}</h1>
        <div className="mt-3 flex flex-wrap items-center gap-3 text-sm">
          <StatusBadge status={view.status} />
          <span className="text-slate-600">{dueText(view.due_date)}</span>
          {view.has_quiz ? (
            <span className="text-slate-600">
              確認テスト {view.question_count}問（{Math.round(view.pass_rate * 100)}%以上で合格）
            </span>
          ) : (
            <span className="text-slate-600">確認テストなし（読み終えたら修了）</span>
          )}
          {view.best_total != null && (
            <span className="text-slate-600">最高点 {scoreText(view.best_score, view.best_total)}</span>
          )}
        </div>
        {completed && (
          <div className="mt-4 flex flex-wrap items-center gap-3 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2">
            <span className="text-sm font-bold text-emerald-800">修了しました。おつかれさまでした。</span>
            <Link href={`/learn/${view.assignment_id}/certificate`} className="btn-primary !py-1.5 no-underline">
              修了証を見る
            </Link>
          </div>
        )}
      </header>

      {error && (
        <p className="mt-4 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">{error}</p>
      )}

      <section className="mt-6 space-y-5" aria-label="マニュアル本文">
        <h2 className="text-xl font-black text-heading">1. マニュアルを読む</h2>
        {video && (
          <div className="card overflow-hidden bg-black">
            {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
            <video
              src={mediaUrl(video.url)}
              controls
              preload="metadata"
              playsInline
              className="block max-h-[50vh] w-full bg-black"
            />
          </div>
        )}
        {!manual ? (
          <p className="text-sm text-slate-500">
            本文を読み込めませんでした。少し待ってから、このページを開き直してください。
          </p>
        ) : (
          manual.sections.map((sec) => (
            <div key={sec.id} className="space-y-3">
              <h3 className="border-b-2 border-slate-200 pb-1 text-lg font-bold text-heading">{sec.title}</h3>
              {sec.body_md && <MarkdownText className="text-sm text-slate-700" text={sec.body_md} />}
              {sec.steps.map((st, i) => (
                <StepCard key={st.id} step={st} index={i} />
              ))}
            </div>
          ))
        )}
        <div className="card flex flex-wrap items-center gap-3 p-4">
          {view.viewed_at ? (
            <span className="text-sm font-bold text-opbox-bar">読み終えた記録があります。</span>
          ) : (
            <span className="text-sm text-slate-600">最後まで読んだら押してください。</span>
          )}
          <button
            type="button"
            onClick={() => {
              finishReading().catch(() => undefined);
            }}
            disabled={busy}
            className={`${view.viewed_at ? "btn-secondary" : "btn-primary"} !py-2 disabled:opacity-60`}
          >
            {busy ? "記録しています…" : view.viewed_at ? "もう一度記録する" : "読み終えた"}
          </button>
        </div>
      </section>

      {view.has_quiz && questions.length > 0 && (
        <section className="mt-8">
          <p className="mb-2 text-xl font-black text-heading">2. 確認テストに答える</p>
          <ComprehensionQuiz
            questions={questions}
            serverGraded
            onSubmit={async (answers) => {
              const r = await submitLearnerQuiz(aid, answers);
              // 修了・最高点を画面の上部にも反映する
              getLearnerView(aid).then(setView).catch(() => undefined);
              return r;
            }}
          />
        </section>
      )}
    </div>
  );
}
