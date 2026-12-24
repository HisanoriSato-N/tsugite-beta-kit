"use client";

// 端末に保存したマニュアル。電波の無い現場でも、保存した手順・図・動画を開ける。
// - 一覧：保存したもの・大きさ・最終更新・使っている容量。通信できるときは「新しい版があります」を出す。
// - ?id=… のとき：保存したものを通信なしで開く（動画は端末に保存したものを再生）。
// この画面は通信が無くても開けるよう、サービスワーカー（/sw.js）が覚えておく。
// 画面の中の移動は素の <a>（ページごと読み直す）。通信が無くてもサービスワーカーが覚えた画面を出せるように。

import { useCallback, useEffect, useRef, useState } from "react";
import MarkdownText from "@/components/MarkdownText";
import {
  checkOfflineUpdates,
  deleteOfflineManual,
  loadOfflineManual,
  requestPersist,
  storageEstimate,
  type OfflineManual,
} from "@/lib/offline";
import { formatBytes, hasNewerVersion, readIndex, totalBytes, type OfflineEntry } from "@/lib/offlineStore";
import { jstDateTime } from "@/lib/datetime";

function mmss(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function Viewer({ id }: { id: string }) {
  const [data, setData] = useState<OfflineManual | null>(null);
  const [missing, setMissing] = useState(false);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    let urls: string[] = [];
    (async () => {
      const d = await loadOfflineManual(id);
      if (!d) {
        setMissing(true);
        return;
      }
      urls = [d.videoUrl, ...Object.values(d.frameUrls)].filter(Boolean) as string[];
      setData(d);
    })();
    return () => urls.forEach((u) => URL.revokeObjectURL(u));
  }, [id]);

  if (missing) {
    return (
      <div className="rounded-xl border-2 border-slate-200 bg-white p-5">
        <p className="font-bold text-heading">このマニュアルは、この端末に保存されていません。</p>
        <a href="/offline" className="mt-2 inline-block text-link underline">
          保存したマニュアルの一覧へ
        </a>
      </div>
    );
  }
  if (!data) return <p className="text-sm text-slate-500">端末から読み出しています…</p>;
  const { manual, entry } = data;
  const sections = [...manual.sections].sort((a, b) => a.order_idx - b.order_idx);
  const play = (sec: number) => {
    const v = videoRef.current;
    if (!v) return;
    v.currentTime = sec;
    void v.play().catch(() => undefined);
    v.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  return (
    <article data-testid="offline-viewer">
      <div className="mb-4 rounded-xl border-2 border-emerald-600 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
        📴 端末に保存したものを開いています（第{entry.revision}版・{jstDateTime(entry.savedAt)} に保存）。
        {hasNewerVersion(entry) && (
          <span className="ml-1 font-bold text-amber-800">新しい版があります。通信できる所で保存し直してください。</span>
        )}
      </div>
      <h1 className="text-2xl font-black text-heading sm:text-3xl">{manual.title}</h1>
      <p className="mt-1 text-xs text-slate-500">
        {manual.version}・手順 {entry.steps} 個・{formatBytes(entry.bytes)}
      </p>

      {data.videoUrl ? (
        <div className="mt-4 overflow-hidden rounded-xl bg-black">
          {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
          <video
            ref={videoRef}
            src={data.videoUrl}
            controls
            playsInline
            preload="metadata"
            className="block max-h-[50vh] w-full bg-black"
            data-testid="offline-video"
          />
        </div>
      ) : (
        <p className="mt-4 rounded-md bg-slate-50 px-3 py-2 text-xs text-slate-500">
          {manual.source_kind === "document" ? "文書から作ったマニュアルです（動画はありません）。" : "動画は保存されていません。"}
        </p>
      )}

      <div className="mt-6 space-y-8">
        {sections.map((sec) => {
          const steps = [...sec.steps].sort((a, b) => a.order_idx - b.order_idx);
          return (
            <section key={sec.id}>
              <h2 className="border-b-2 border-slate-200 pb-2 text-xl font-black text-heading">{sec.title}</h2>
              {sec.body_md && <MarkdownText className="mt-2 text-sm text-slate-700" text={sec.body_md} />}
              <ol className="mt-3 space-y-4">
                {steps.map((st, i) => {
                  const f = st.frames[0];
                  const img = f ? data.frameUrls[f.id] : undefined;
                  return (
                    <li key={st.id} className="rounded-xl border-2 border-slate-200 bg-white p-4">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded-md bg-opbox-bar px-2 py-0.5 text-sm font-black text-white">
                          {st.step_no ?? i + 1}
                        </span>
                        <h3 className={`font-bold ${st.is_critical ? "text-safety" : "text-heading"}`}>{st.title}</h3>
                        {st.is_critical && <span className="critical-badge">★急所★</span>}
                        {data.videoUrl && st.timestamp_sec != null && (
                          <button
                            type="button"
                            onClick={() => play(st.timestamp_sec ?? 0)}
                            className="ml-auto inline-flex min-h-[44px] items-center rounded-lg bg-brand-orange px-3 text-sm font-bold text-white"
                          >
                            ▶ {mmss(st.timestamp_sec)} から
                          </button>
                        )}
                      </div>
                      {img && (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src={img} alt={st.title} className="mt-3 w-full rounded-lg border border-slate-200" />
                      )}
                      {st.description_md && <MarkdownText className="mt-2 text-sm text-slate-700" text={st.description_md} />}
                      {st.safety_warning && (
                        <p className="mt-2 rounded-md border-l-4 border-safety bg-red-50 px-3 py-2 text-sm text-safety">
                          ⚠ {st.safety_warning}
                        </p>
                      )}
                    </li>
                  );
                })}
              </ol>
            </section>
          );
        })}
      </div>
    </article>
  );
}

function List() {
  const [items, setItems] = useState<OfflineEntry[]>([]);
  const [online, setOnline] = useState(true);
  const [est, setEst] = useState<{ usage: number | null; quota: number | null; persisted: boolean | null } | null>(null);

  const reload = useCallback(() => setItems(readIndex()), []);

  useEffect(() => {
    reload();
    setOnline(navigator.onLine);
    storageEstimate().then(setEst);
    const on = () => setOnline(navigator.onLine);
    window.addEventListener("online", on);
    window.addEventListener("offline", on);
    window.addEventListener("tsugite:offline", reload);
    return () => {
      window.removeEventListener("online", on);
      window.removeEventListener("offline", on);
      window.removeEventListener("tsugite:offline", reload);
    };
  }, [reload]);

  // 通信できるときは、新しい版が出ていないか確かめる
  useEffect(() => {
    if (online && readIndex().length) checkOfflineUpdates().then(setItems).catch(() => undefined);
  }, [online]);

  return (
    <div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="rounded-xl border-2 border-slate-200 bg-white p-4">
          <p className="text-xs font-bold text-slate-500">保存したマニュアル</p>
          <p className="text-3xl font-black text-heading" data-testid="offline-count">{items.length}</p>
        </div>
        <div className="rounded-xl border-2 border-slate-200 bg-white p-4">
          <p className="text-xs font-bold text-slate-500">使っている容量</p>
          <p className="text-3xl font-black text-heading">{formatBytes(totalBytes(items))}</p>
          {est?.quota != null && (
            <p className="text-[11px] text-slate-500">この端末で使える目安：{formatBytes(est.quota)}</p>
          )}
        </div>
        <div className="rounded-xl border-2 border-slate-200 bg-white p-4">
          <p className="text-xs font-bold text-slate-500">いまの通信</p>
          <p className={`text-xl font-black ${online ? "text-emerald-700" : "text-safety"}`} data-testid="offline-online">
            {online ? "つながっています" : "📴 通信なし"}
          </p>
          {est?.persisted === false && (
            <button type="button" onClick={() => requestPersist().then(() => storageEstimate().then(setEst))} className="mt-1 text-xs text-link underline">
              消されにくくする
            </button>
          )}
        </div>
      </div>

      {items.length === 0 ? (
        <p className="mt-6 rounded-xl border-2 border-dashed border-slate-300 bg-white p-6 text-sm text-slate-600">
          まだ保存したマニュアルはありません。マニュアルを開いて「📥 この端末に保存」を押すと、電波の無い所でも見られます。
        </p>
      ) : (
        <ul className="mt-6 space-y-3">
          {items.map((e) => (
            <li key={e.id} className="flex flex-col gap-2 rounded-xl border-2 border-slate-200 bg-white p-4 sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0">
                <p className="break-words font-bold text-heading">{e.title}</p>
                <p className="text-xs text-slate-500">
                  第{e.revision}版・{formatBytes(e.bytes)}・{e.hasVideo ? "動画あり" : "動画なし"}・最終更新 {jstDateTime(e.savedAt)}
                </p>
                {hasNewerVersion(e) && (
                  <p className="mt-1 inline-block rounded bg-amber-100 px-2 py-0.5 text-xs font-bold text-amber-800" data-testid="offline-newer">
                    新しい版があります（第{e.latestRevision}版）。マニュアルを開いて保存し直してください。
                  </p>
                )}
              </div>
              <div className="flex shrink-0 gap-2">
                <a
                  href={`/offline?id=${encodeURIComponent(e.id)}`}
                  className="inline-flex min-h-[44px] items-center rounded-lg bg-brand-orange px-4 text-sm font-bold text-white no-underline"
                >
                  開く
                </a>
                {online && (
                  <a href={`/manuals/${e.id}`} className="inline-flex min-h-[44px] items-center rounded-lg border-2 border-slate-200 px-3 text-sm font-bold text-heading no-underline">
                    ウェブ版
                  </a>
                )}
                <button
                  type="button"
                  onClick={async () => {
                    await deleteOfflineManual(e.id);
                    reload();
                  }}
                  className="inline-flex min-h-[44px] items-center px-2 text-sm text-slate-500 underline"
                >
                  消す
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}

      <details className="mt-6 rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-600">
        <summary className="cursor-pointer font-bold text-heading">iPhone・iPad でのご注意</summary>
        <ul className="mt-2 list-disc space-y-1 pl-5">
          <li>Safari は、しばらく（目安 7 日）開かなかったサイトの保存データを自動で消すことがあります。ホーム画面に追加して使うと消されにくくなります。</li>
          <li>保存できる量には端末ごとの上限があります。動画の長いマニュアルは容量が大きくなります。空きが足りないときは、使わないものを消してください。</li>
          <li>ログアウトすると、その会社の保存データはこの端末から消えます。</li>
        </ul>
      </details>
    </div>
  );
}

export default function OfflinePage() {
  const [id, setId] = useState<string | null | undefined>(undefined);

  useEffect(() => {
    const read = () => setId(new URLSearchParams(window.location.search).get("id"));
    read();
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
  }, []);

  return (
    <div className="mx-auto max-w-4xl px-4 py-8">
      {id === undefined ? null : id ? (
        <>
          <a href="/offline" className="mb-4 inline-block text-sm text-link underline">
            ← 保存したマニュアルの一覧
          </a>
          <Viewer id={id} />
        </>
      ) : (
        <>
          <h1 className="text-2xl font-black text-heading sm:text-3xl">📥 端末に保存したマニュアル</h1>
          <p className="mb-6 mt-1 text-sm text-slate-600">電波の無い現場でも、ここから開けます。</p>
          <List />
        </>
      )}
    </div>
  );
}
