"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import UploadDropzone from "@/components/UploadDropzone";
import { createJob, uploadFile, type UploadProgress } from "@/lib/api";
import type { ManualType } from "@/lib/types";
import { INDUSTRIES, findIndustry } from "@/lib/industries";
import { titleParam } from "@/lib/insightsText";

type Phase = "idle" | "uploading" | "creating" | "error";

const MANUAL_TYPES: { value: ManualType; label: string; hint: string }[] = [
  { value: "auto", label: "自動判定", hint: "動画内容からAIが種別を判定します" },
  { value: "screen", label: "画面録画", hint: "PC操作・システム操作の手順" },
  { value: "fieldwork", label: "現場作業", hint: "組立・梱包・調理・清掃など手を動かす作業" },
];

function formatBytes(bytes: number): string {
  if (bytes === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const i = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  return `${(bytes / Math.pow(1024, i)).toFixed(1)} ${units[i]}`;
}

export default function UploadPage() {
  const router = useRouter();
  const [file, setFile] = useState<File | null>(null);
  const [youtubeUrl, setYoutubeUrl] = useState("");
  const [manualType, setManualType] = useState<ManualType>("auto");
  // 題名・フォルダ（現場 → 工程）・タグ・作業者（ベテラン名）
  const [title, setTitle] = useState("");
  // 「検索の記録」から来たときは、探された言葉を題名の初めの値にする
  useEffect(() => {
    const t = titleParam(window.location.search);
    if (t) setTitle(t);
  }, []);
  const [folderSite, setFolderSite] = useState("");
  const [folderProcess, setFolderProcess] = useState("");
  const [tagsText, setTagsText] = useState("");
  const [workerName, setWorkerName] = useState("");
  // 業種。選ぶとタグ「業種:〇〇」が付き、一覧の業種の入口から絞り込める
  const [industryId, setIndustryId] = useState<string | null>(null);
  const industry = findIndustry(industryId);
  const typedTags = tagsText
    .split(/[,、，\n]/)
    .map((t) => t.trim())
    .filter(Boolean);
  const tags = useMemo(
    () => (industry && !typedTags.includes(`業種:${industry.label}`) ? [`業種:${industry.label}`, ...typedTags] : typedTags),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [industry, tagsText],
  );
  const [phase, setPhase] = useState<Phase>("idle");
  const [progress, setProgress] = useState<UploadProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const busy = phase === "uploading" || phase === "creating";

  const start = useCallback(async () => {
    if (!file) return;
    setError(null);
    setPhase("uploading");
    setProgress(null);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const { videoId } = await uploadFile(file, {
        signal: controller.signal,
        onProgress: setProgress,
      });

      setPhase("creating");
      const { job_id } = await createJob({
        videoId,
        youtubeUrl: youtubeUrl.trim() || undefined,
        manualType,
        title: title.trim() || undefined,
        folderSite: folderSite.trim() || undefined,
        folderProcess: folderProcess.trim() || undefined,
        tags,
        workerName: workerName.trim() || undefined,
      });

      router.push(`/jobs/${job_id}`);
    } catch (err) {
      if ((err as Error)?.name === "AbortError") {
        setPhase("idle");
        setProgress(null);
        return;
      }
      setPhase("error");
      setError(err instanceof Error ? err.message : "不明なエラーが発生しました");
    } finally {
      abortRef.current = null;
    }
  }, [file, youtubeUrl, manualType, title, folderSite, folderProcess, tags, workerName, router]);

  const cancel = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  return (
    <div className="mx-auto max-w-3xl px-4 py-10">
      <h1 className="text-2xl font-black text-heading">新規マニュアル作成</h1>
      <p className="mt-2 text-sm text-slate-600">
        作業動画をアップロードして、図解マニュアルの自動生成を開始します。
        数GBの動画はチャンク分割で安定して送信されます。
      </p>
      <p className="mt-2 text-sm">
        <Link href="/import" className="font-bold text-link underline" data-testid="upload-to-import">
          📄 今ある手順書（PDF・Word・Excel・PowerPoint）から作る場合はこちら
        </Link>
      </p>

      <details className="card mt-4 p-4 text-sm">
        <summary className="flex min-h-[48px] cursor-pointer items-center font-bold text-heading">📱 上手な撮り方（30秒で読めます）</summary>
        <ul className="mt-2 list-disc space-y-1 pl-5 text-slate-600">
          <li>手元が画面の真ん中に大きく映る位置から撮る（横向きがおすすめ）</li>
          <li>1つの作業を最初から最後まで止めずに撮る。説明しながらだと字幕・急所の精度が上がります</li>
          <li>急所（ここを間違えると危ない・やり直しになる）は、声に出して「ここが大事」と言う</li>
          <li>明るい場所で。逆光と、手が影になる位置は避ける</li>
        </ul>
      </details>

      <section className="mt-6" aria-label="業種">
        <h2 className="mb-2 text-sm font-bold text-heading">どの現場の作業ですか？（任意）</h2>
        <div className="grid grid-cols-3 gap-2 sm:grid-cols-6" data-testid="industry-entry">
          {INDUSTRIES.map((ind) => {
            const on = industryId === ind.id;
            return (
              <button
                key={ind.id}
                type="button"
                aria-pressed={on}
                disabled={busy}
                onClick={() => setIndustryId(on ? null : ind.id)}
                className={`flex min-h-[64px] flex-col items-center justify-center rounded-xl border-2 px-1 text-xs font-bold sm:text-sm ${on ? "border-brand-orange bg-brand-orange-soft text-brand-ink" : "border-slate-200 bg-white text-brand-ink hover:border-brand-orange"}`}
              >
                <span className="text-2xl" aria-hidden="true">
                  {ind.icon}
                </span>
                {ind.label}
              </button>
            );
          })}
        </div>
        {industry && (
          <p className="mt-2 rounded-xl bg-brand-orange-soft px-3 py-2 text-sm text-brand-ink">
            📱 {industry.label}の撮り方のコツ：{industry.tip}
          </p>
        )}
      </section>

      <div className="mt-8 space-y-8">
        {/* 1. 動画 */}
        <section>
          <h2 className="mb-3 text-sm font-bold text-heading">
            1. 作業動画をアップロード
          </h2>
          <UploadDropzone file={file} onFile={setFile} disabled={busy} />
        </section>

        {/* 2. 題名・フォルダ・タグ・作業者 */}
        <section>
          <h2 className="mb-1 text-sm font-bold text-heading">2. 題名・置き場所・タグ（任意）</h2>
          <p className="mb-3 text-xs text-slate-500">
            入れておくと、マニュアル一覧でフォルダ分け・絞り込み・検索ができます。後からでも直せます。
          </p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="text-xs font-bold text-slate-600 sm:col-span-2">
              題名（空なら AI が付けます）
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                disabled={busy}
                maxLength={200}
                placeholder="例：ギフト包装（キャラメル包み）"
                className="mt-1 min-h-[56px] w-full rounded-xl border-2 border-slate-300 px-3 py-2 text-base font-normal focus:border-brand-orange focus:outline-none disabled:bg-slate-100"
              />
            </label>
            <label className="text-xs font-bold text-slate-600">
              フォルダ1：現場（拠点・ライン）
              <input
                value={folderSite}
                onChange={(e) => setFolderSite(e.target.value)}
                disabled={busy}
                maxLength={120}
                placeholder="例：本社工場 第1ライン"
                className="mt-1 min-h-[56px] w-full rounded-xl border-2 border-slate-300 px-3 py-2 text-base font-normal focus:border-brand-orange focus:outline-none disabled:bg-slate-100"
              />
            </label>
            <label className="text-xs font-bold text-slate-600">
              フォルダ2：工程
              <input
                value={folderProcess}
                onChange={(e) => setFolderProcess(e.target.value)}
                disabled={busy}
                maxLength={120}
                placeholder="例：梱包"
                className="mt-1 min-h-[56px] w-full rounded-xl border-2 border-slate-300 px-3 py-2 text-base font-normal focus:border-brand-orange focus:outline-none disabled:bg-slate-100"
              />
            </label>
            <label className="text-xs font-bold text-slate-600">
              作業者（ベテランの名前）
              <input
                value={workerName}
                onChange={(e) => setWorkerName(e.target.value)}
                disabled={busy}
                maxLength={120}
                placeholder="例：山田（勤続20年）"
                className="mt-1 min-h-[56px] w-full rounded-xl border-2 border-slate-300 px-3 py-2 text-base font-normal focus:border-brand-orange focus:outline-none disabled:bg-slate-100"
              />
            </label>
            <label className="text-xs font-bold text-slate-600">
              タグ（読点・カンマ区切り）
              <input
                value={tagsText}
                onChange={(e) => setTagsText(e.target.value)}
                disabled={busy}
                placeholder="例：設備:シーラー、言語:vi、難しさ:中"
                className="mt-1 min-h-[56px] w-full rounded-xl border-2 border-slate-300 px-3 py-2 text-base font-normal focus:border-brand-orange focus:outline-none disabled:bg-slate-100"
              />
            </label>
          </div>
          {tags.length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1">
              {tags.map((t) => (
                <span key={t} className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600">
                  #{t}
                </span>
              ))}
            </div>
          )}
        </section>

        {/* 3. YouTube URL */}
        <section>
          <h2 className="mb-1 text-sm font-bold text-heading">
            3. 参照する YouTube URL（任意）
          </h2>
          <p className="mb-2 text-xs text-slate-500">
            同じ作業の YouTube 動画があれば、各手順に「🎬 動画で確認する」リンクを付与します。
          </p>
          <input
            type="url"
            inputMode="url"
            value={youtubeUrl}
            onChange={(e) => setYoutubeUrl(e.target.value)}
            disabled={busy}
            placeholder="https://www.youtube.com/watch?v=..."
            className="min-h-[56px] w-full rounded-xl border-2 border-slate-300 px-3 py-2 text-base focus:border-brand-orange focus:outline-none disabled:bg-slate-100"
          />
        </section>

        {/* 4. マニュアル種別 */}
        <section>
          <h2 className="mb-3 text-sm font-bold text-heading">
            4. マニュアル種別
          </h2>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            {MANUAL_TYPES.map((t) => (
              <label
                key={t.value}
                className={[
                  "flex min-h-[56px] cursor-pointer flex-col rounded-xl border-2 p-3 transition",
                  manualType === t.value
                    ? "border-brand-orange bg-brand-orange-soft"
                    : "border-slate-300 bg-white hover:border-slate-400",
                  busy ? "pointer-events-none opacity-60" : "",
                ].join(" ")}
              >
                <span className="flex items-center gap-2">
                  <input
                    type="radio"
                    name="manualType"
                    value={t.value}
                    checked={manualType === t.value}
                    onChange={() => setManualType(t.value)}
                    disabled={busy}
                  />
                  <span className="text-sm font-bold text-heading">
                    {t.label}
                  </span>
                </span>
                <span className="mt-1 text-xs text-slate-500">{t.hint}</span>
              </label>
            ))}
          </div>
        </section>

        {/* 進捗 */}
        {phase === "uploading" && progress && (
          <section className="card p-4">
            <div className="flex items-center justify-between text-sm">
              <span className="font-bold text-heading">アップロード中…</span>
              <span className="text-slate-500">
                {Math.round(progress.ratio * 100)}%（
                {formatBytes(progress.loaded)} / {formatBytes(progress.total)}・
                チャンク {progress.chunkIndex}/{progress.chunkCount}）
              </span>
            </div>
            <div className="mt-2 h-2.5 w-full overflow-hidden rounded-full bg-slate-200">
              <div
                className="h-full bg-brand-orange transition-all"
                style={{ width: `${Math.round(progress.ratio * 100)}%` }}
              />
            </div>
            <button
              type="button"
              onClick={cancel}
              className="btn-secondary mt-3"
            >
              キャンセル
            </button>
          </section>
        )}

        {phase === "creating" && (
          <section className="card p-4 text-sm font-bold text-heading">
            アップロード完了。生成ジョブを作成しています…
          </section>
        )}

        {phase === "error" && error && (
          <div className="danger-box">
            <p className="font-bold">エラー</p>
            <p className="mt-1">{error}</p>
          </div>
        )}

        {/* CTA */}
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:gap-3">
          <button
            type="button"
            className="btn-primary w-full text-lg sm:w-auto"
            disabled={!file || busy}
            onClick={start}
          >
            {busy ? "処理中…" : "マニュアル生成を開始"}
          </button>
          {!file && (
            <span className="text-sm text-slate-600">
              動画ファイルを選択してください
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
