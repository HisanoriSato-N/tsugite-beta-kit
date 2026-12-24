// オフライン再生の保存の決まり。ほかのモジュールを読み込まない（node --test で直接試す・api.ts からも使う）。
//
// 置き場所：
// - 中身（マニュアルの JSON・動画・画像）… ブラウザの Cache Storage。会社ごとに分けた箱「tsugite-offline-<会社>」。
//   会社の無い公開マニュアル（共有 URL のもの）は「tsugite-offline-public」。
// - 目録（題名・版・大きさ・保存した日時）… localStorage の1つの鍵。
// ログアウトしたら、その会社の箱と目録の行を消す（clearOfflineTenant）。別の会社でログインしたときも、ほかの会社の分を消す。
// 鍵（ログインの印）は保存しない：取り出す URL に付いた access_token は、保存の鍵（synthetic な URL）には入れない。

export const OFFLINE_CACHE_PREFIX = "tsugite-offline-";
export const OFFLINE_INDEX_KEY = "tsugite:offline:index";
export const PUBLIC_TENANT = "public";

export interface OfflineEntry {
  id: string;
  title: string;
  /** 保存した版（数字）と表示の版（v1.0 など） */
  revision: number;
  version: string;
  /** 会社の箱（会社の id、または "public"） */
  tenant: string;
  savedAt: string;
  bytes: number;
  hasVideo: boolean;
  steps: number;
  /** 最後に確かめたサーバーの版（新しい版があるかの表示に使う） */
  latestRevision?: number | null;
  checkedAt?: string | null;
}

export function cacheNameFor(tenant: string | null | undefined): string {
  return OFFLINE_CACHE_PREFIX + (tenant || PUBLIC_TENANT);
}

/** Cache Storage の鍵（本物の URL ではない。ログインの印を含めない）。 */
export function offlineKey(manualId: string, part: string): string {
  return `https://offline.tsugite.invalid/${encodeURIComponent(manualId)}/${part}`;
}

export function hasNewerVersion(e: Pick<OfflineEntry, "revision" | "latestRevision">): boolean {
  return e.latestRevision != null && e.latestRevision > e.revision;
}

export function formatBytes(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return "0 KB";
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(n < 10 * 1024 * 1024 ? 1 : 0)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function parseIndex(raw: string | null | undefined): OfflineEntry[] {
  if (!raw) return [];
  try {
    const v = JSON.parse(raw);
    return Array.isArray(v) ? v.filter((x) => x && typeof x.id === "string" && typeof x.tenant === "string") : [];
  } catch {
    return [];
  }
}

export function upsertEntry(list: OfflineEntry[], e: OfflineEntry): OfflineEntry[] {
  return [e, ...list.filter((x) => !(x.id === e.id))];
}

export function removeEntry(list: OfflineEntry[], id: string): OfflineEntry[] {
  return list.filter((x) => x.id !== id);
}

/** その会社の行を消した目録と、消した行。 */
export function withoutTenant(list: OfflineEntry[], tenant: string): { kept: OfflineEntry[]; removed: OfflineEntry[] } {
  return { kept: list.filter((x) => x.tenant !== tenant), removed: list.filter((x) => x.tenant === tenant) };
}

/** いまの会社（と公開）以外の行を消した目録と、消した会社。別の会社でログインしたときに使う。 */
export function onlyTenant(list: OfflineEntry[], tenant: string | null): { kept: OfflineEntry[]; removedTenants: string[] } {
  const keep = new Set([PUBLIC_TENANT, ...(tenant ? [tenant] : [])]);
  const removedTenants = Array.from(new Set(list.filter((x) => !keep.has(x.tenant)).map((x) => x.tenant)));
  return { kept: list.filter((x) => keep.has(x.tenant)), removedTenants };
}

export function totalBytes(list: OfflineEntry[]): number {
  return list.reduce((a, x) => a + (x.bytes || 0), 0);
}

// ---- ブラウザでだけ動く部分（Cache Storage と localStorage） ----

export function readIndex(): OfflineEntry[] {
  try {
    return parseIndex(typeof localStorage !== "undefined" ? localStorage.getItem(OFFLINE_INDEX_KEY) : null);
  } catch {
    return [];
  }
}

export function writeIndex(list: OfflineEntry[]): void {
  try {
    localStorage.setItem(OFFLINE_INDEX_KEY, JSON.stringify(list));
    window.dispatchEvent(new Event("tsugite:offline"));
  } catch {
    /* noop */
  }
}

/** ログアウトしたとき：その会社の保存データ（中身の箱・目録の行）を端末から消す。 */
export async function clearOfflineTenant(tenant: string | null | undefined): Promise<number> {
  if (!tenant || tenant === PUBLIC_TENANT) return 0;
  const { kept, removed } = withoutTenant(readIndex(), tenant);
  writeIndex(kept);
  try {
    if (typeof caches !== "undefined") await caches.delete(cacheNameFor(tenant));
  } catch {
    /* noop */
  }
  return removed.length;
}

/** ログインしたとき：いまの会社と公開以外の保存データを消す（同じ端末で別の会社に入ったとき）。 */
export async function pruneOtherTenants(tenant: string | null | undefined): Promise<void> {
  const { kept, removedTenants } = onlyTenant(readIndex(), tenant || null);
  if (!removedTenants.length) return;
  writeIndex(kept);
  try {
    if (typeof caches !== "undefined") await Promise.all(removedTenants.map((t) => caches.delete(cacheNameFor(t))));
  } catch {
    /* noop */
  }
}
