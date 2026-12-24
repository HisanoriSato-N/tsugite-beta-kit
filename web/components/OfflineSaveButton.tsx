"use client";

// 「この端末に保存」。選んだマニュアル（手順・図・動画）を端末に保存し、電波の無い所でも見られるようにする。
// 保存したものより新しい版があれば「新しい版があります」と出して保存し直せる。

import { useEffect, useState } from "react";
import Link from "next/link";
import { saveManualOffline, deleteOfflineManual, type SaveProgress } from "@/lib/offline";
import { formatBytes, readIndex, type OfflineEntry } from "@/lib/offlineStore";
import { cachedMe } from "@/lib/api";
import type { Manual, Me } from "@/lib/types";

export default function OfflineSaveButton({ manual }: { manual: Manual }) {
  const [entry, setEntry] = useState<OfflineEntry | null>(null);
  const [busy, setBusy] = useState<SaveProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [supported, setSupported] = useState(true);

  useEffect(() => {
    setSupported(typeof window !== "undefined" && "caches" in window);
    const load = () => setEntry(readIndex().find((x) => x.id === manual.id) ?? null);
    load();
    window.addEventListener("tsugite:offline", load);
    return () => window.removeEventListener("tsugite:offline", load);
  }, [manual.id]);

  if (!supported) return null;
  const current = manual.revision ?? 1;
  const newer = entry != null && current > entry.revision;

  const save = async () => {
    setError(null);
    setBusy({ done: 0, total: 1, label: "保存を始めます" });
    try {
      const me = cachedMe<Me>();
      setEntry(await saveManualOffline(manual.id, me?.tenant_id ?? null, setBusy));
    } catch (e) {
      setError(
        e instanceof DOMException && e.name === "QuotaExceededError"
          ? "端末の空きが足りません。ほかの保存したマニュアルを消してからお試しください。"
          : e instanceof Error
            ? `保存できませんでした：${e.message}`
            : "保存できませんでした",
      );
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="no-print rounded-xl border-2 border-slate-200 bg-white p-3" data-testid="offline-save">
      {busy ? (
        <div>
          <p className="text-sm font-bold text-heading">📥 {busy.label}…</p>
          <div className="mt-2 h-2 w-full overflow-hidden rounded bg-slate-100">
            <div
              className="h-2 bg-brand-orange transition-all"
              style={{ width: `${Math.round((busy.done / Math.max(1, busy.total)) * 100)}%` }}
            />
          </div>
        </div>
      ) : entry ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-bold text-emerald-700" data-testid="offline-saved">
            ✓ この端末に保存済み（第{entry.revision}版・{formatBytes(entry.bytes)}）
          </span>
          {newer && (
            <span className="rounded bg-amber-100 px-2 py-0.5 text-xs font-bold text-amber-800" data-testid="offline-newer">
              新しい版があります（第{current}版）
            </span>
          )}
          <Link href={`/offline?id=${encodeURIComponent(manual.id)}`} className="text-sm font-bold text-link underline">
            通信なしで開く
          </Link>
          <button type="button" onClick={save} className="min-h-[44px] px-2 text-sm font-bold text-heading underline">
            {newer ? "新しい版で保存し直す" : "保存し直す"}
          </button>
          <button
            type="button"
            onClick={async () => {
              await deleteOfflineManual(manual.id);
              setEntry(null);
            }}
            className="min-h-[44px] px-2 text-sm text-slate-500 underline"
          >
            端末から消す
          </button>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={save}
            className="inline-flex min-h-[48px] items-center rounded-xl border-2 border-brand-ink bg-white px-4 text-sm font-bold text-heading hover:bg-slate-50"
            data-testid="offline-save-button"
          >
            📥 この端末に保存（電波が無くても見られる）
          </button>
          <Link href="/offline" className="text-xs text-slate-500 underline">
            保存したマニュアルの一覧
          </Link>
        </div>
      )}
      {error && <p className="mt-2 text-xs font-bold text-safety">{error}</p>}
    </div>
  );
}
