"use client";

import { useEffect, useState } from "react";
import type { Caption } from "@/lib/types";

interface CaptionOverlayProps {
  /** 同期対象の <video> 要素への ref（共有プレーヤー）。 */
  videoRef: React.RefObject<HTMLVideoElement | null>;
  /** 字幕セグメント（昇順想定。空なら何も描画しない）。 */
  segments: Caption[];
  /** 動画が再生可能か（false の間は購読しない）。 */
  canPlay: boolean;
}

/**
 * 動画の現在再生位置に対応する字幕テキストを表示するバー。
 * - timeupdate を軽くスロットルして currentTime を含むセグメントを探す。
 * - 字幕 ON/OFF をユーザーが切り替え可能（既定 ON）。
 * - segments が空なら静かに何も出さない。印刷時は非表示（no-print）。
 */
export default function CaptionOverlay({
  videoRef,
  segments,
  canPlay,
}: CaptionOverlayProps) {
  const [enabled, setEnabled] = useState(true);
  const [text, setText] = useState("");

  const hasCaptions = segments.length > 0;

  useEffect(() => {
    const el = videoRef.current;
    if (!el || !enabled || !hasCaptions || !canPlay) {
      setText("");
      return;
    }
    let raf = 0;
    let last = 0;
    const update = () => {
      const now = el.currentTime;
      let found = "";
      for (const seg of segments) {
        if (now >= seg.start && now < seg.end) {
          found = seg.text;
          break;
        }
      }
      setText((prev) => (prev === found ? prev : found));
    };
    const onTimeUpdate = () => {
      const now = el.currentTime;
      if (Math.abs(now - last) < 0.2) return; // 軽いスロットル
      last = now;
      if (raf) cancelAnimationFrame(raf);
      raf = requestAnimationFrame(update);
    };
    el.addEventListener("timeupdate", onTimeUpdate);
    el.addEventListener("seeked", update);
    update();
    return () => {
      el.removeEventListener("timeupdate", onTimeUpdate);
      el.removeEventListener("seeked", update);
      if (raf) cancelAnimationFrame(raf);
    };
  }, [videoRef, segments, enabled, canPlay, hasCaptions]);

  if (!hasCaptions) return null;

  return (
    <div className="no-print">
      <div className="flex items-center justify-between gap-2 border-t border-slate-200 px-4 py-2">
        <span className="text-xs font-bold uppercase tracking-wide text-opbox-bar">
          字幕
        </span>
        <button
          type="button"
          onClick={() => setEnabled((v) => !v)}
          aria-pressed={enabled}
          className="inline-flex min-h-[36px] items-center rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-bold text-heading transition hover:bg-slate-50"
        >
          {enabled ? "字幕 ON" : "字幕 OFF"}
        </button>
      </div>
      {enabled && (
        <div
          aria-live="polite"
          className="min-h-[2.75rem] bg-slate-900 px-4 py-2 text-center text-sm font-bold leading-snug text-white"
        >
          {text || " "}
        </div>
      )}
    </div>
  );
}
