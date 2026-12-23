"use client";

import { useEffect, useState } from "react";
import { qrPngUrl, webManualShareUrl } from "@/lib/api";

interface SharePanelProps {
  manualId: string;
}

/**
 * 共有 / QR パネル。
 * - API の qr.png を <img> 表示（取得失敗時はパネルごと非表示）。
 * - 共有用ウェブ URL を表示し「コピー」できる。
 * 作業者がスマホでスキャンしてこのウェブマニュアルを開く想定。
 */
export default function SharePanel({ manualId }: SharePanelProps) {
  const [shareUrl, setShareUrl] = useState("");
  const [qrSrc, setQrSrc] = useState("");
  const [qrFailed, setQrFailed] = useState(false);
  const [copied, setCopied] = useState(false);

  // origin はクライアントでのみ確定する（QR にも origin を載せてサーバ設定不要にする）。
  useEffect(() => {
    setShareUrl(webManualShareUrl(manualId));
    setQrSrc(qrPngUrl(manualId));
  }, [manualId]);

  const handleCopy = async () => {
    if (!shareUrl) return;
    try {
      await navigator.clipboard.writeText(shareUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      /* クリップボード不可環境では何もしない */
    }
  };

  // QR も URL も使えないなら描画しない。
  if (qrFailed && !shareUrl) return null;

  return (
    <section className="no-print card p-4 sm:p-5">
      <p className="text-sm font-bold text-heading">
        📱 スマホでこのウェブマニュアルを開く
      </p>
      <div className="mt-3 flex flex-col items-start gap-4 sm:flex-row sm:items-center">
        {!qrFailed && qrSrc && (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={qrSrc}
            alt="このマニュアルを開く QR コード"
            width={128}
            height={128}
            className="h-32 w-32 shrink-0 rounded-md border border-slate-200 bg-white p-1"
            onError={() => setQrFailed(true)}
          />
        )}
        <div className="w-full min-w-0 flex-1">
          <p className="text-xs text-slate-500">共有用 URL</p>
          <div className="mt-1 flex flex-col gap-2 sm:flex-row sm:items-center">
            <code className="block w-full truncate rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-700">
              {shareUrl || "…"}
            </code>
            <button
              type="button"
              onClick={handleCopy}
              disabled={!shareUrl}
              className="btn-secondary shrink-0 !py-2"
            >
              {copied ? "✓ コピー済み" : "コピー"}
            </button>
          </div>
          <p className="mt-2 text-xs text-slate-400">
            QR を読み取ると、スマートフォンでこのページが開きます。
          </p>
        </div>
      </div>
    </section>
  );
}
