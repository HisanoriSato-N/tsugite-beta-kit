"use client";

import { useState } from "react";
import Link from "next/link";
import {
  ApiError,
  exportUrl,
  fetchTranslatedExport,
  triggerBlobDownload,
} from "@/lib/api";
import type { ExportFormat } from "@/lib/types";

interface ExportBarProps {
  manualId: string;
  /** 現在の表示言語。ja 以外だと翻訳版を（生成後に）ダウンロードする。 */
  lang?: string;
  /** マニュアルのタイトル（ダウンロード名に使用）。 */
  title?: string;
  /** 編集ページへのリンクを出すか（直せる人だけ。共有ページでは出さない：）。 */
  showEdit?: boolean;
}

const FORMATS: { format: ExportFormat; label: string; icon: string }[] = [
  { format: "pdf", label: "PDF", icon: "📄" },
  { format: "md", label: "Markdown", icon: "📝" },
  { format: "html", label: "HTML", icon: "🌐" },
];

function safeName(title: string | undefined): string {
  const base = (title ?? "manual").replace(/[\\/:*?"<>|]+/g, "_").trim();
  return base || "manual";
}

export default function ExportBar({
  manualId,
  lang = "ja",
  title,
  showEdit = false,
}: ExportBarProps) {
  const translated = lang !== "ja";
  // 翻訳版DLの進行状態（format -> busy）。
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);

  async function handleTranslated(format: ExportFormat) {
    setError(null);
    setBusy((b) => ({ ...b, [format]: true }));
    try {
      const blob = await fetchTranslatedExport(manualId, format, lang);
      triggerBlobDownload(blob, `${safeName(title)}_${lang}.${format}`);
    } catch (e) {
      const msg =
        e instanceof ApiError && e.status === 503
          ? "翻訳機能が未設定のため翻訳版を生成できません（サーバー側の AI 接続設定が必要です）。日本語版はそのままダウンロードできます。"
          : e instanceof Error
            ? e.message
            : "翻訳版の生成に失敗しました。";
      setError(msg);
    } finally {
      setBusy((b) => ({ ...b, [format]: false }));
    }
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="mr-1 text-sm font-bold text-heading">
          エクスポート{translated ? `（${lang}）` : ""}:
        </span>
        {FORMATS.map((f) => {
          if (!translated) {
            // 日本語版：既存のパイプライン成果物を直接DL。
            return (
              <a
                key={f.format}
                href={exportUrl(manualId, f.format, "ja")}
                {...(f.format === "pdf"
                  ? { target: "_blank", rel: "noopener noreferrer" }
                  : { download: "" })}
                className="btn-secondary !py-2 no-underline"
              >
                <span className="mr-1">{f.icon}</span>
                {f.label}
              </a>
            );
          }
          // 翻訳版：生成→ポーリング→Blob DL。
          const isBusy = !!busy[f.format];
          return (
            <button
              key={f.format}
              type="button"
              onClick={() => handleTranslated(f.format)}
              disabled={isBusy}
              className="btn-secondary !py-2 disabled:opacity-60"
            >
              <span className="mr-1">{f.icon}</span>
              {isBusy ? `${f.label}（生成中…）` : f.label}
            </button>
          );
        })}
        {showEdit && (
          <Link
            href={`/manuals/${manualId}/edit`}
            className="btn-primary !py-2 no-underline"
          >
            ✏️ 編集する
          </Link>
        )}
      </div>
      {translated && (
        <p className="text-xs text-slate-500">
          ※ 翻訳版は初回のみ生成に数十秒かかります（以後はすぐダウンロードできます）。画像内の注記は元の言語のまま表示されます。
        </p>
      )}
      {error && (
        <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {error}
        </p>
      )}
    </div>
  );
}
