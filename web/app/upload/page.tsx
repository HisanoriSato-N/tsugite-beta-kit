"use client";

import { useCallback, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import UploadDropzone from "@/components/UploadDropzone";
import { createJob, uploadFile, type UploadProgress } from "@/lib/api";
import type { ManualType } from "@/lib/types";

type Phase = "idle" | "uploading" | "creating" | "error";

const MANUAL_TYPES: { value: ManualType; label: string; hint: string }[] = [
  { value: "auto", label: "自動判定", hint: "動画内容からAIが種別を判定します" },
  { value: "screen", label: "画面録画", hint: "PC操作・システム操作の手順" },
  { value: "fieldwork", label: "現場作業", hint: "ピッキング・検品・梱包など物理作業" },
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
  }, [file, youtubeUrl, manualType, router]);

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

      <div className="mt-8 space-y-8">
        {/* 1. 動画 */}
        <section>
          <h2 className="mb-3 text-sm font-bold text-heading">
            1. 作業動画をアップロード
          </h2>
          <UploadDropzone file={file} onFile={setFile} disabled={busy} />
        </section>

        {/* 2. YouTube URL */}
        <section>
          <h2 className="mb-1 text-sm font-bold text-heading">
            2. 参照する YouTube URL（任意）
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
            className="w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-opbox-bar focus:outline-none focus:ring-1 focus:ring-opbox-bar disabled:bg-slate-100"
          />
        </section>

        {/* 3. マニュアル種別 */}
        <section>
          <h2 className="mb-3 text-sm font-bold text-heading">
            3. マニュアル種別
          </h2>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            {MANUAL_TYPES.map((t) => (
              <label
                key={t.value}
                className={[
                  "flex cursor-pointer flex-col rounded-md border p-3 transition",
                  manualType === t.value
                    ? "border-opbox-bar bg-opbox-bg"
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
                className="h-full bg-opbox-bar transition-all"
                style={{ width: `${Math.round(progress.ratio * 100)}%` }}
              />
            </div>
            <button
              type="button"
              onClick={cancel}
              className="mt-3 text-xs text-link underline"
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
        <div className="flex items-center gap-3">
          <button
            type="button"
            className="btn-primary"
            disabled={!file || busy}
            onClick={start}
          >
            {busy ? "処理中…" : "マニュアル生成を開始"}
          </button>
          {!file && (
            <span className="text-sm text-slate-400">
              動画ファイルを選択してください
            </span>
          )}
        </div>
      </div>
    </div>
  );
}
