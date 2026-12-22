"use client";

import { useState } from "react";
import { mediaUrl } from "@/lib/api";
import type { Frame } from "@/lib/types";

interface AnnotatedImageProps {
  frame: Frame;
  alt?: string;
}

/**
 * 注釈付きスクリーンショット表示。
 * - annotated_url があれば焼き込み済み画像を優先表示。
 * - 無い場合は raw 画像の上に marker_no / bbox を CSS オーバーレイで描画。
 *   座標はフレームの実ピクセル（width/height）基準なのでパーセントへ正規化する。
 */
export default function AnnotatedImage({ frame, alt }: AnnotatedImageProps) {
  const [overlayFailed, setOverlayFailed] = useState(false);
  const w = frame.width ?? 0;
  const h = frame.height ?? 0;
  const canOverlay = w > 0 && h > 0;

  const src = mediaUrl(frame.annotated_url ?? frame.raw_url) || undefined;
  const showOverlay = !frame.annotated_url && canOverlay && !overlayFailed;

  if (!src) {
    return (
      <div className="flex aspect-video w-full items-center justify-center rounded-md border border-slate-200 bg-slate-100 text-sm text-slate-400">
        画像を読み込めませんでした
      </div>
    );
  }

  return (
    <figure className="relative overflow-hidden rounded-md border border-slate-200 bg-slate-50">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={src}
        alt={alt ?? "作業画面のスクリーンショット"}
        className="block w-full"
        loading="lazy"
        onError={() => setOverlayFailed(true)}
      />

      {showOverlay &&
        frame.annotations.map((a) => {
          const isDanger = a.kind === "danger";
          const isMask = a.kind === "mask";

          // bbox（赤枠 or マスク）
          if (
            a.bbox_x1 != null &&
            a.bbox_y1 != null &&
            a.bbox_x2 != null &&
            a.bbox_y2 != null
          ) {
            const left = (a.bbox_x1 / w) * 100;
            const top = (a.bbox_y1 / h) * 100;
            const width = ((a.bbox_x2 - a.bbox_x1) / w) * 100;
            const height = ((a.bbox_y2 - a.bbox_y1) / h) * 100;
            return (
              <span
                key={a.id}
                className="absolute"
                style={{
                  left: `${left}%`,
                  top: `${top}%`,
                  width: `${width}%`,
                  height: `${height}%`,
                  border: isMask ? "none" : "3px solid #FF0000",
                  background: isMask ? "rgba(40,40,40,0.92)" : "transparent",
                  borderRadius: 2,
                }}
              >
                {a.marker_no != null && !isMask && (
                  <span
                    className="absolute -left-3 -top-3 flex h-6 w-6 items-center justify-center rounded-full text-xs font-bold text-white"
                    style={{ background: isDanger ? "#D9534F" : "#FF0000" }}
                  >
                    {a.marker_no}
                  </span>
                )}
              </span>
            );
          }

          // 点マーカー（x, y）
          if (a.x != null && a.y != null) {
            const left = (a.x / w) * 100;
            const top = (a.y / h) * 100;
            return (
              <span
                key={a.id}
                className="absolute flex h-7 w-7 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full text-xs font-bold text-white shadow"
                style={{
                  left: `${left}%`,
                  top: `${top}%`,
                  background: isDanger ? "#D9534F" : "#FF0000",
                }}
              >
                {a.marker_no ?? "●"}
              </span>
            );
          }
          return null;
        })}

      {/* マーカー → 対象ラベルの凡例 */}
      {frame.annotations.some((a) => a.target_label) && (
        <figcaption className="space-y-0.5 bg-white/95 px-3 py-2 text-xs text-slate-600">
          {frame.annotations
            .filter((a) => a.target_label)
            .map((a) => (
              <div key={a.id} className="flex items-center gap-1.5">
                <span
                  className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[10px] font-bold text-white"
                  style={{
                    background: a.kind === "danger" ? "#D9534F" : "#FF0000",
                  }}
                >
                  {a.marker_no ?? "●"}
                </span>
                <span>{a.target_label}</span>
              </div>
            ))}
        </figcaption>
      )}
    </figure>
  );
}
