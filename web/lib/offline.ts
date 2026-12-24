// オフライン再生：選んだマニュアル（手順・図・動画）を端末に保存して、電波の無い所でも見る。
// 中身は Cache Storage（会社ごとの箱）、目録は localStorage（lib/offlineStore.ts）。

import {
  API_BASE_URL,
  getCaptions,
  getManual,
  getManualVideo,
  mediaUrl,
  withToken,
} from "./api";
import {
  cacheNameFor,
  offlineKey,
  PUBLIC_TENANT,
  readIndex,
  removeEntry,
  upsertEntry,
  writeIndex,
  type OfflineEntry,
} from "./offlineStore";
import type { Caption, Manual } from "./types";

export interface SaveProgress {
  done: number;
  total: number;
  label: string;
}

export interface OfflineManual {
  entry: OfflineEntry;
  manual: Manual;
  captions: Caption[];
  /** 動画（blob: の URL）。無ければ null */
  videoUrl: string | null;
  /** 画像の id → blob: の URL */
  frameUrls: Record<string, string>;
}

function offlineFileUrl(manualId: string, part: string): string {
  return withToken(`${API_BASE_URL}/api/manuals/${encodeURIComponent(manualId)}/offline/${part}`);
}

/** まず保存場所から直接、だめなら api を通して取る（保存場所が直接の取り出しを許していないとき）。 */
async function fetchBlob(direct: string | null, viaApi: string): Promise<Blob> {
  if (direct) {
    try {
      const r = await fetch(direct, { mode: "cors", credentials: "omit" });
      if (r.ok) return await r.blob();
    } catch {
      /* api を通す */
    }
  }
  const r = await fetch(viaApi, { credentials: "omit" });
  if (!r.ok) throw new Error(`取り出せませんでした（${r.status}）`);
  return await r.blob();
}

/** 1冊を端末に保存する。会社のマニュアルは会社の箱、会社の無い公開マニュアルは公開の箱へ。 */
export async function saveManualOffline(
  manualId: string,
  tenantId: string | null,
  onProgress?: (p: SaveProgress) => void,
): Promise<OfflineEntry> {
  if (typeof caches === "undefined") throw new Error("この端末（ブラウザ）は保存に対応していません");
  const manual = await getManual(manualId);
  const tenant = manual.has_tenant ? tenantId || PUBLIC_TENANT : PUBLIC_TENANT;
  const frames = manual.sections.flatMap((s) => s.steps.flatMap((st) => st.frames.slice(0, 1)));
  let video: Awaited<ReturnType<typeof getManualVideo>> | null = null;
  if (manual.source_kind !== "document") {
    try {
      video = await getManualVideo(manualId);
    } catch {
      video = null;
    }
  }
  let captions: Caption[] = [];
  try {
    captions = (await getCaptions(manualId)).segments ?? [];
  } catch {
    captions = [];
  }
  const total = frames.length + (video ? 1 : 0) + 1;
  let done = 0;
  const step = (label: string) => onProgress?.({ done: ++done, total, label });

  const cache = await caches.open(cacheNameFor(tenant));
  let bytes = 0;
  const put = async (part: string, blob: Blob, type: string) => {
    bytes += blob.size;
    await cache.put(offlineKey(manualId, part), new Response(blob, { headers: { "Content-Type": type } }));
  };
  if (video) {
    onProgress?.({ done, total, label: "動画を保存しています" });
    const blob = await fetchBlob(
      video.url.startsWith("http") ? video.url : null,
      offlineFileUrl(manualId, "video"),
    );
    await put("video", blob, video.content_type || blob.type || "video/mp4");
    step("動画を保存しました");
  }
  for (const f of frames) {
    const direct = f.annotated_url || f.raw_url;
    const blob = await fetchBlob(direct ? mediaUrl(direct) : null, offlineFileUrl(manualId, `frame-${f.id}`));
    await put(`frame-${f.id}`, blob, blob.type || "image/png");
    step("写真・図を保存しています");
  }
  const json = new Blob([JSON.stringify({ manual, captions })], { type: "application/json" });
  await put("manual.json", json, "application/json");
  step("手順を保存しました");

  const entry: OfflineEntry = {
    id: manual.id,
    title: manual.title,
    revision: manual.revision ?? 1,
    version: manual.version,
    tenant,
    savedAt: new Date().toISOString(),
    bytes,
    hasVideo: !!video,
    steps: manual.sections.reduce((a, s) => a + s.steps.length, 0),
    latestRevision: manual.revision ?? 1,
    checkedAt: new Date().toISOString(),
  };
  writeIndex(upsertEntry(readIndex(), entry));
  return entry;
}

export async function loadOfflineManual(manualId: string): Promise<OfflineManual | null> {
  const entry = readIndex().find((x) => x.id === manualId);
  if (!entry || typeof caches === "undefined") return null;
  const cache = await caches.open(cacheNameFor(entry.tenant));
  const res = await cache.match(offlineKey(manualId, "manual.json"));
  if (!res) return null;
  const { manual, captions } = (await res.json()) as { manual: Manual; captions: Caption[] };
  let videoUrl: string | null = null;
  const v = await cache.match(offlineKey(manualId, "video"));
  if (v) videoUrl = URL.createObjectURL(await v.blob());
  const frameUrls: Record<string, string> = {};
  for (const s of manual.sections) {
    for (const st of s.steps) {
      const f = st.frames[0];
      if (!f) continue;
      const r = await cache.match(offlineKey(manualId, `frame-${f.id}`));
      if (r) frameUrls[f.id] = URL.createObjectURL(await r.blob());
    }
  }
  return { entry, manual, captions: captions ?? [], videoUrl, frameUrls };
}

export async function deleteOfflineManual(manualId: string): Promise<void> {
  const list = readIndex();
  const entry = list.find((x) => x.id === manualId);
  writeIndex(removeEntry(list, manualId));
  if (!entry || typeof caches === "undefined") return;
  const cache = await caches.open(cacheNameFor(entry.tenant));
  const keys = await cache.keys();
  const prefix = offlineKey(manualId, "");
  await Promise.all(keys.filter((k) => k.url.startsWith(prefix)).map((k) => cache.delete(k)));
}

/** 通信できるときに、保存したマニュアルの今の版を確かめる（新しい版があれば目録に印）。 */
export async function checkOfflineUpdates(): Promise<OfflineEntry[]> {
  const list = readIndex();
  const out: OfflineEntry[] = [];
  for (const e of list) {
    try {
      const m = await getManual(e.id);
      out.push({ ...e, latestRevision: m.revision ?? 1, checkedAt: new Date().toISOString() });
    } catch {
      out.push(e);
    }
  }
  writeIndex(out);
  return out;
}

/** 端末の保存の使用量（ブラウザが分かる範囲）。 */
export async function storageEstimate(): Promise<{ usage: number | null; quota: number | null; persisted: boolean | null }> {
  try {
    const est = await navigator.storage?.estimate?.();
    const persisted = (await navigator.storage?.persisted?.()) ?? null;
    return { usage: est?.usage ?? null, quota: est?.quota ?? null, persisted };
  } catch {
    return { usage: null, quota: null, persisted: null };
  }
}

/** 消されにくくする（対応する端末だけ。iPhone は「ホーム画面に追加」したときに効く）。 */
export async function requestPersist(): Promise<boolean> {
  try {
    return (await navigator.storage?.persist?.()) ?? false;
  } catch {
    return false;
  }
}
