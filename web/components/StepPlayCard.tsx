"use client";

import AnnotatedImage from "./AnnotatedImage";
import MarkdownText from "./MarkdownText";
import type { Step } from "@/lib/types";

/** 翻訳テキストの差し替え（無ければ原文を表示）。番号・画像・タイムスタンプは原文維持。 */
export interface StepTextOverride {
  title?: string | null;
  description_md?: string | null;
  op_box_md?: string | null;
  safety_warning?: string | null;
}

interface StepPlayCardProps {
  step: Step;
  /** セクション内通番（表示補助）。 */
  index: number;
  /** この手順が現在「再生中」としてハイライトされているか。 */
  active?: boolean;
  /** 動画再生が可能か（video エンドポイント取得済み）。 */
  canPlay?: boolean;
  /** 「この手順を動画で見る」押下時。timestamp_sec を渡す。 */
  onPlay?: (sec: number) => void;
  /** 確認済みか（localStorage 連動）。 */
  done?: boolean;
  /** 確認済みトグル押下時。 */
  onToggleDone?: (next: boolean) => void;
  /** 翻訳テキストの差し替え（任意）。 */
  override?: StepTextOverride;
  /** 読み上げ（端末にこの言語の声があるときだけボタンを出す） */
  canSpeak?: boolean;
  speaking?: boolean;
  onSpeak?: () => void;
}

/** 秒数を mm:ss に整形する。 */
export function formatMmSs(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

/**
 * 動画連動ステップカード。
 * 共有の <video> をシークして「この手順を動画で見る」を実現する。
 * 印刷時はボタン等を隠し、画像＋本文＋操作＋安全のみ残す（PDF パリティ）。
 */
export default function StepPlayCard({
  step,
  index,
  active = false,
  canPlay = false,
  onPlay,
  done = false,
  onToggleDone,
  override,
  canSpeak = false,
  speaking = false,
  onSpeak,
}: StepPlayCardProps) {
  const frame = step.frames[0];
  const stepLabel = step.step_no ?? String(index + 1);
  const hasTimestamp = step.timestamp_sec != null && step.timestamp_sec >= 0;

  // 翻訳テキストがあれば差し替える（無ければ原文）。番号・画像は常に原文維持。
  const title = override?.title ?? step.title;
  const description = override?.description_md ?? step.description_md;
  const opBox = override?.op_box_md ?? step.op_box_md;
  const safety = override?.safety_warning ?? step.safety_warning;

  return (
    <article
      id={`step-${step.id}`}
      data-step-id={step.id}
      className={`step-card card p-4 transition sm:p-5 ${
        active
          ? "border-opbox-bar ring-2 ring-opbox-bar/40"
          : done
            ? "border-slate-200 bg-slate-50/60"
            : "border-slate-200"
      }`}
    >
      <header className="mb-3 flex items-start gap-3">
        <span className="flex h-8 min-w-8 shrink-0 items-center justify-center rounded-md bg-opbox-bar px-2 text-sm font-black text-white">
          {stepLabel}
        </span>
        <div className="flex flex-wrap items-center gap-2">
          <h3
            className={`text-base font-bold sm:text-lg ${
              step.is_critical ? "text-safety" : "text-heading"
            } ${done ? "text-slate-400 line-through decoration-1" : ""}`}
          >
            {title}
          </h3>
          {step.is_critical && <span className="critical-badge">★急所★</span>}
          {active && (
            <span className="no-print inline-flex items-center rounded bg-opbox-bar px-2 py-0.5 text-xs font-bold text-white">
              ▶ 再生中
            </span>
          )}
          {canSpeak && onSpeak && (
            <button
              type="button"
              onClick={onSpeak}
              aria-label={speaking ? "読み上げを止める" : `手順「${title}」から読み上げる`}
              className={`no-print inline-flex min-h-[44px] items-center rounded-lg border px-2 text-xs font-bold ${
                speaking ? "border-safety text-safety" : "border-slate-300 text-slate-600 hover:bg-slate-50"
              }`}
              data-testid="step-speak"
            >
              {speaking ? "⏹ 止める" : "🔊 読む"}
            </button>
          )}
          {done && (
            <span className="no-print inline-flex items-center rounded bg-emerald-600 px-2 py-0.5 text-xs font-bold text-white">
              ✓ 確認済み
            </span>
          )}
        </div>
        {/* 確認済みトグル（印刷時は非表示。タップ領域 44px 以上） */}
        {onToggleDone && (
          <label className="no-print ml-auto flex min-h-[56px] shrink-0 cursor-pointer items-center gap-1.5 text-sm font-bold text-slate-600">
            <input
              type="checkbox"
              checked={done}
              onChange={(e) => onToggleDone(e.target.checked)}
              className="h-5 w-5 accent-emerald-600"
              aria-label={`手順「${title}」を確認済みにする`}
            />
            確認済み
          </label>
        )}
      </header>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {frame && (
          <div>
            <AnnotatedImage frame={frame} alt={title} />
          </div>
        )}

        <div className="space-y-3">
          {description && (
            <MarkdownText
              className="text-sm text-slate-700"
              text={description}
            />
          )}

          {opBox && (
            <div className="op-box">
              <p className="mb-1 font-bold text-opbox-bar">操作</p>
              <MarkdownText className="text-slate-700" text={opBox} />
            </div>
          )}

          {safety && (
            <div className="danger-box">
              <p className="mb-1 font-bold">⚠ 安全上の注意</p>
              <p className="whitespace-pre-wrap">{safety}</p>
            </div>
          )}

          {/* 動画連動ボタン（印刷時は非表示） */}
          {hasTimestamp && canPlay && (
            <button
              type="button"
              onClick={() => onPlay?.(step.timestamp_sec as number)}
              aria-label={`手順「${step.title}」を動画で見る（${formatMmSs(
                step.timestamp_sec as number,
              )}）`}
              className="no-print btn-primary w-full justify-center sm:w-auto"
            >
              ▶ この手順を動画で見る（
              {formatMmSs(step.timestamp_sec as number)}）
            </button>
          )}

          {/* 動画が無い場合の YouTube フォールバック（あれば） */}
          {!canPlay && step.youtube_url && (
            <a
              href={step.youtube_url}
              target="_blank"
              rel="noopener noreferrer"
              className="no-print inline-flex items-center gap-1 text-sm font-bold no-underline hover:underline"
            >
              🎬 動画で確認する
              {hasTimestamp && (
                <span className="text-xs text-slate-400">
                  （{formatMmSs(step.timestamp_sec as number)}）
                </span>
              )}
            </a>
          )}

          {/* 印刷時の参照用タイムスタンプ表示 */}
          {hasTimestamp && (
            <p className="print-only hidden text-xs text-slate-500">
              動画タイムスタンプ: {formatMmSs(step.timestamp_sec as number)}
            </p>
          )}
        </div>
      </div>
    </article>
  );
}
