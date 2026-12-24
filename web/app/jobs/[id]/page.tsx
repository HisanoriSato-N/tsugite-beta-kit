"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import StageStepper from "@/components/StageStepper";
import JobErrorPanel from "@/components/JobErrorPanel";
import { retryJob, subscribeJob } from "@/lib/api";
import type { Job } from "@/lib/types";

/** 文書から作るとき（。/import から ?doc=1 で来る）の段の名前 */
const DOC_STATUS_LABEL: Record<string, string> = {
  queued: "順番待ち",
  extracting: "文書を読み取り中",
  structuring: "手順に分けています",
  annotating: "写真・図を手順に付けています",
  rendering: "マニュアルを仕上げ中",
  done: "できました",
  failed: "読み取れませんでした",
};

const STATUS_LABEL: Record<string, string> = {
  queued: "順番待ち",
  extracting: "フレーム抽出中",
  transcribing: "音声を文字起こし中",
  structuring: "手順を構成中",
  annotating: "注釈を付与中",
  verifying: "内容を検証中",
  rendering: "マニュアルを生成中",
  done: "完成しました",
  failed: "失敗しました",
};

export default function JobPage({ params }: { params: { id: string } }) {
  const router = useRouter();
  const sp = useSearchParams();
  const isDoc = sp.get("doc") === "1";
  const jobId = params.id;
  const [job, setJob] = useState<Job | null>(null);
  const [manualId, setManualId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState<string | null>(null);

  // 完了・失敗を知らせる（別のタブを見ていても気づけるよう、題名と通知で）
  useEffect(() => {
    if (typeof window === "undefined") return;
    if ("Notification" in window && Notification.permission === "default") {
      Notification.requestPermission().catch(() => undefined);
    }
  }, []);
  useEffect(() => {
    const st = job?.status;
    if (st !== "done" && st !== "failed") return;
    const msg = st === "done" ? "✅ マニュアルが完成しました" : "⚠ マニュアルの生成に失敗しました";
    document.title = `${msg}｜TSUGITE`;
    try {
      if ("Notification" in window && Notification.permission === "granted" && document.hidden) {
        new Notification(msg, { body: st === "done" ? "開いて中身を確かめてください。" : "やり直しボタンから再実行できます。" });
      }
    } catch {
      /* 通知できない端末は題名だけ */
    }
  }, [job?.status]);

  useEffect(() => {
    const unsubscribe = subscribeJob(
      jobId,
      (j) => {
        setJob(j);
        if (j.status === "done" && j.manual_id) setManualId(j.manual_id);
      },
      (err) =>
        setError(err instanceof Error ? err.message : "進捗の取得に失敗しました"),
    );
    return unsubscribe;
  }, [jobId]);

  // API が job.manual_id を返すので、done になれば確実に解決する。
  useEffect(() => {
    if (job?.status === "done" && job.manual_id && !manualId) {
      setManualId(job.manual_id);
    }
  }, [job, manualId]);

  // 完成 & manual_id 判明で自動遷移。
  useEffect(() => {
    if (job?.status === "done" && manualId) {
      // 文書から作ったものは、元の文書と並べて確かめる画面へ
      const to = isDoc ? `/manuals/${manualId}/source` : `/manuals/${manualId}`;
      const t = setTimeout(() => router.push(to), 1200);
      return () => clearTimeout(t);
    }
  }, [job?.status, manualId, router, isDoc]);

  const status = job?.status ?? "queued";
  const pct = job?.progress_pct ?? 0;

  return (
    <div className="mx-auto max-w-3xl px-4 py-10">
      <h1 className="text-2xl font-black text-heading">{isDoc ? "文書からマニュアルを作成中" : "マニュアルを生成中"}</h1>
      <p className="mt-2 text-sm text-slate-600">
        {isDoc
          ? "文書を読み取り、手順に分けて、写真・図を手順に付けています。この画面は開いたままでお待ちください（たいてい1〜3分です）。"
          : "作業動画を解析し、図解マニュアルを自動生成しています。この画面は開いたままでお待ちください（数分〜数十分かかる場合があります）。"}
      </p>

      <div className="mt-8 card p-6">
        <StageStepper status={status} progressPct={pct} kind={isDoc ? "document" : "video"} />

        <div className="mt-6">
          <div className="flex items-center justify-between text-sm">
            <span className="font-bold text-heading">
              {(isDoc ? DOC_STATUS_LABEL : STATUS_LABEL)[status] ?? status}
            </span>
            <span className="text-slate-500">{pct}%</span>
          </div>
          <div className="mt-2 h-2.5 w-full overflow-hidden rounded-full bg-slate-200">
            <div
              className={`h-full transition-all ${
                status === "failed" ? "bg-safety" : "bg-opbox-bar"
              }`}
              style={{ width: `${Math.min(100, Math.max(0, pct))}%` }}
            />
          </div>
          {job?.stage_detail && (
            <p className="mt-2 text-xs text-slate-500">{job.stage_detail}</p>
          )}
        </div>
      </div>

      {/* 完了 */}
      {status === "done" && (
        <div className="mt-6 card border-opbox-bar/40 p-6 text-center">
          <p className="text-2xl">🎉</p>
          <p className="mt-2 font-bold text-heading">
            マニュアルが完成しました
          </p>
          {manualId ? (
            <Link
              href={isDoc ? `/manuals/${manualId}/source` : `/manuals/${manualId}`}
              className="btn-primary mt-4 no-underline"
            >
              {isDoc ? "元の文書と並べて確かめる" : "マニュアルを開く"}
            </Link>
          ) : (
            <p className="mt-3 text-sm text-slate-500">
              マニュアルを読み込んでいます…
            </p>
          )}
        </div>
      )}

      {/* 失敗：原因・ヒント・詳細ログ（コピー可）を表示 */}
      {status === "failed" && (
        <div className="mt-6">
          <JobErrorPanel jobId={jobId} error={job?.error} />
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <button
              type="button"
              className="btn-primary"
              disabled={retrying}
              onClick={async () => {
                setRetrying(true);
                setRetryError(null);
                try {
                  const r = await retryJob(jobId);
                  router.push(`/jobs/${r.job_id}${isDoc ? "?doc=1" : ""}`);
                } catch (e) {
                  setRetryError(
                    e instanceof Error ? e.message : "やり直しを始められませんでした",
                  );
                  setRetrying(false);
                }
              }}
            >
              {retrying ? "やり直しを始めています…" : isDoc ? "🔁 同じ文書でやり直す" : "🔁 同じ動画でやり直す"}
            </button>
            <span className="text-xs text-slate-500">
              {isDoc ? "パスワード付き・壊れた文書は、直したファイルを入れ直してください。" : "アップロードし直す必要はありません。"}
            </span>
          </div>
          {retryError && <p className="mt-2 text-xs font-bold text-safety">{retryError}</p>}
        </div>
      )}

      {error && status !== "failed" && (
        <p className="mt-4 text-xs text-slate-400">通信メモ: {error}</p>
      )}
    </div>
  );
}
