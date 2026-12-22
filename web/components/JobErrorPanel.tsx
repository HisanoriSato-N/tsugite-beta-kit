"use client";

import { useState } from "react";
import Link from "next/link";
import { getJobError } from "@/lib/api";

interface JobErrorPanelProps {
  jobId: string;
  /** JobOut.error（一行要約＋「ヒント: …」を含み得る）。 */
  error?: string | null;
}

/** 概要文字列を「要約」と「ヒント」に分割する（worker が "\nヒント: " で連結）。 */
function splitError(raw?: string | null): { summary: string; hint?: string } {
  if (!raw) return { summary: "処理中にエラーが発生しました。" };
  const idx = raw.indexOf("ヒント:");
  if (idx >= 0) {
    return {
      summary: raw.slice(0, idx).trim(),
      hint: raw.slice(idx + "ヒント:".length).trim(),
    };
  }
  return { summary: raw.trim() };
}

/**
 * 失敗ジョブのエラー可視化パネル。
 * - 要約と日本語ヒントを画面に直接表示。
 * - 「詳細ログを表示」で完全レポート（ステージ・トレースバック）を取得し、
 *   そのままコピーして共有できる。
 */
export default function JobErrorPanel({ jobId, error }: JobErrorPanelProps) {
  const { summary, hint } = splitError(error);
  const [report, setReport] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const loadReport = async () => {
    setOpen((v) => !v);
    if (report !== null || loading) return;
    setLoading(true);
    setFetchError(null);
    try {
      const r = await getJobError(jobId);
      setReport(r.report ?? "（詳細レポートは見つかりませんでした）");
    } catch (e) {
      setFetchError(e instanceof Error ? e.message : "詳細ログの取得に失敗しました");
    } finally {
      setLoading(false);
    }
  };

  const copyAll = async () => {
    const text = report ?? summary;
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      /* クリップボード不可環境では何もしない */
    }
  };

  return (
    <div className="danger-box">
      <p className="font-bold">生成に失敗しました</p>

      {/* 要約：原因が一目で分かる */}
      <p className="mt-1 whitespace-pre-wrap break-words font-mono text-sm">
        {summary}
      </p>

      {/* 日本語の対処ヒント */}
      {hint && (
        <div className="mt-3 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900">
          <span className="font-bold">💡 ヒント：</span>
          {hint}
        </div>
      )}

      {/* 詳細ログ（コピー可能） */}
      <div className="mt-3 flex flex-wrap gap-3">
        <button
          type="button"
          onClick={loadReport}
          className="text-sm font-bold underline"
        >
          {open ? "詳細ログを隠す" : "詳細ログを表示"}
        </button>
        <button
          type="button"
          onClick={copyAll}
          className="text-sm font-bold underline"
        >
          {copied ? "✓ コピーしました" : "エラー内容をコピー"}
        </button>
      </div>

      {open && (
        <div className="mt-2">
          {loading && (
            <p className="text-xs text-slate-500">読み込み中…</p>
          )}
          {fetchError && (
            <p className="text-xs text-slate-500">{fetchError}</p>
          )}
          {report !== null && (
            <pre className="mt-1 max-h-96 overflow-auto rounded-md bg-slate-900 p-3 text-xs leading-relaxed text-slate-100">
              {report}
            </pre>
          )}
        </div>
      )}

      <Link href="/upload" className="mt-3 inline-block font-bold underline">
        もう一度アップロードする
      </Link>
    </div>
  );
}
