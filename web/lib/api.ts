// LogiManual API クライアント。
// API ベースは NEXT_PUBLIC_API_BASE_URL（docs/CONVENTIONS.md 準拠）。
// 数GB動画に対応するためチャンク分割アップロード（init → PUT chunk → complete）を実装。

import { LOCAL_ME, LOCAL_MODE, LOCAL_TOKEN } from "./localMode";
import { formatApiDetail } from "./apiMessages";
import { AUTH_REQUIRED_EVENT } from "./authGate";
import { clearOfflineTenant, pruneOtherTenants } from "./offlineStore";
export { DOC_ACCEPT, DOC_MAX_BYTES, precheckDocument } from "./docImport";
import type {
  ManualGap,
  CaptionsResponse,
  ChunkResponse,
  ExportFormat,
  Job,
  JobCreateResponse,
  JobError,
  Manual,
  ManualTranslation,
  ManualType,
  ManualSource,
  SearchInsights,
  SourceStepMark,
  ManualVideo,
  DocImportResponse,
  QaAnswer,
  QaLogRow,
  QaUsage,
  QuizResponse,
  WorkAnalysis,
  Step,
  StepPatch,
  UploadCompleteResponse,
  UploadInitResponse,
} from "./types";

/**
 * API の基点。Vercel のプレビュー（と API_PROXY=1 のローカル）は同じ origin の
 * /api-proxy を通して Next.js の rewrites で API へ中継する（本番 API の CORS は
 * 許可した画面のドメインだけを許すため。next.config.js 参照）。
 */
export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_PROXY === "1"
    ? "/api-proxy"
    : (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000")
).replace(/\/+$/, "");

// --------------------------------------------------------------------------
// ログイン。トークンはこの端末の localStorage に置き、Bearer で送る。
// --------------------------------------------------------------------------
const TOKEN_KEY = "logimanual:token";
const ME_KEY = "logimanual:me";

export function getToken(): string | null {
  // 手元モード：ログインは無い。いつも「このパソコンの人」として動く
  if (LOCAL_MODE) return LOCAL_TOKEN;
  if (typeof window === "undefined") return null;
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setSession(token: string | null, me?: unknown): void {
  if (typeof window === "undefined") return;
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
    if (me) localStorage.setItem(ME_KEY, JSON.stringify(me));
    else if (!token) localStorage.removeItem(ME_KEY);
  } catch {
    /* noop */
  }
  // 別の会社でログインしたら、ほかの会社の保存データ（オフライン用）を消す
  const tenant = (me as { tenant_id?: string } | undefined)?.tenant_id;
  if (token && tenant) void pruneOtherTenants(tenant);
  window.dispatchEvent(new Event("logimanual:auth"));
}

export function cachedMe<T>(): T | null {
  if (typeof window === "undefined") return LOCAL_MODE ? (LOCAL_ME as T) : null;
  try {
    const raw = localStorage.getItem(ME_KEY);
    if (raw) return JSON.parse(raw) as T;
  } catch {
    /* noop */
  }
  return LOCAL_MODE ? (LOCAL_ME as T) : null;
}

function authHeaders(): Record<string, string> {
  const t = getToken();
  return t ? { Authorization: `Bearer ${t}` } : {};
}

/** <a href> や <video src> 用（ヘッダーを付けられない）。ログイン中だけ access_token を足す。 */
export function withToken(url: string): string {
  const t = getToken();
  if (!t) return url;
  return `${url}${url.includes("?") ? "&" : "?"}access_token=${encodeURIComponent(t)}`;
}

/** チャンクサイズ（既定 8 MiB）。.env の UPLOAD_CHUNK_BYTES と揃える。 */
export const UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024;

/**
 * API が 401（ログインが要る・ログインが切れた）を返したことを画面に知らせる。
 * ログインが要るページ（RequireLogin）はこれを受けてログイン画面へ案内する。共有ページには受け手がいない。
 * 持っているトークンが使えなくなっていたら、この端末から消す（次から「ログインしていない」として扱う）。
 */
function notifyAuthRequired(): void {
  if (typeof window === "undefined") return;
  // 手元モードでは消すトークンが無い（api が手元モードでないときだけ 401 が来る。RequireLogin が案内する）
  if (!LOCAL_MODE && getToken()) setSession(null);
  try {
    window.dispatchEvent(new CustomEvent(AUTH_REQUIRED_EVENT));
  } catch {
    /* noop */
  }
}

export class ApiError extends Error {
  status: number;
  body: unknown;
  constructor(status: number, message: string, body?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      Accept: "application/json",
      ...authHeaders(),
      ...(init?.body && !(init.body instanceof ArrayBuffer) && !(init.body instanceof Blob)
        ? { "Content-Type": "application/json" }
        : {}),
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    let body: unknown = undefined;
    try {
      body = await res.json();
    } catch {
      /* noop */
    }
    // detail は文字列のほか、422 では配列になる（そのまま出すと [object Object]）。TP-BH2-02
    // 画面にそのまま出すので「API 404: 」のような技術の頭は付けない（状態コードは status。TP-BH14-03）
    const detail = formatApiDetail((body as { detail?: unknown } | undefined)?.detail, res.statusText);
    if (res.status === 401) notifyAuthRequired();
    throw new ApiError(res.status, detail, body);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// --------------------------------------------------------------------------
// Uploads（チャンク分割）
// --------------------------------------------------------------------------
export interface UploadProgress {
  /** 送信済みバイト数 */
  loaded: number;
  /** 総バイト数 */
  total: number;
  /** 0..1 */
  ratio: number;
  /** 送信済みチャンク数 */
  chunkIndex: number;
  /** 総チャンク数 */
  chunkCount: number;
}

export interface UploadOptions {
  projectId?: string;
  onProgress?: (p: UploadProgress) => void;
  /** 既に途中まで送られているチャンク数（再開用）。 */
  startChunkIndex?: number;
  signal?: AbortSignal;
}

export async function initUpload(
  file: File,
  projectId?: string,
): Promise<UploadInitResponse> {
  return request<UploadInitResponse>("/api/uploads/init", {
    method: "POST",
    body: JSON.stringify({
      filename: file.name,
      size_bytes: file.size,
      ...(projectId ? { project_id: projectId } : {}),
    }),
  });
}

export async function putChunk(
  uploadId: string,
  index: number,
  chunk: Blob,
  signal?: AbortSignal,
): Promise<ChunkResponse> {
  const buf = await chunk.arrayBuffer();
  return request<ChunkResponse>(
    `/api/uploads/${encodeURIComponent(uploadId)}/chunk?index=${index}`,
    {
      method: "PUT",
      body: buf,
      headers: { "Content-Type": "application/octet-stream" },
      signal,
    },
  );
}

export async function completeUpload(
  uploadId: string,
  body?: { s3_upload_id: string; parts: { part_number: number; etag: string }[] },
): Promise<UploadCompleteResponse> {
  return request<UploadCompleteResponse>(
    `/api/uploads/${encodeURIComponent(uploadId)}/complete`,
    {
      method: "POST",
      ...(body ? { body: JSON.stringify(body) } : {}),
    },
  );
}

// --- S3/R2 multipart helpers（ブラウザから直接 PUT する経路）-------------
/** part-url を取得。サーバがキーを導出し、対象パートの presigned PUT URL を返す。 */
async function getPartUrl(
  uploadId: string,
  s3UploadId: string,
  partNumber: number,
): Promise<string> {
  const res = await request<{ part_number: number; url: string }>(
    `/api/uploads/${encodeURIComponent(uploadId)}/part-url` +
      `?s3_upload_id=${encodeURIComponent(s3UploadId)}&part_number=${partNumber}`,
  );
  return res.url;
}

/**
 * presigned URL へ 1 パートを直接 PUT（API ベースも認証ヘッダも付けない）。
 * 戻り値は ETag（前後のダブルクォートは除去）。
 */
async function putPartDirect(
  url: string,
  blob: Blob,
  signal?: AbortSignal,
): Promise<string> {
  const res = await fetch(url, { method: "PUT", body: blob, signal });
  if (!res.ok) {
    throw new ApiError(res.status, `S3 part PUT ${res.status}: ${res.statusText}`);
  }
  const etag = res.headers.get("ETag") ?? res.headers.get("etag");
  if (!etag) {
    throw new ApiError(
      res.status,
      "S3 part PUT: missing ETag header (check bucket CORS ExposeHeaders)",
    );
  }
  return etag.replace(/^"|"$/g, "");
}

/**
 * 大容量ファイルをチャンク分割でアップロードする。
 * init → 各チャンクを順次 PUT（onProgress 通知）→ complete。
 * 戻り値は確定した video_id。
 */
export async function uploadFile(
  file: File,
  options: UploadOptions = {},
): Promise<{ uploadId: string; videoId: string }> {
  const { projectId, onProgress, startChunkIndex = 0, signal } = options;

  const init = await initUpload(file, projectId);

  // S3/R2: ブラウザから presigned URL へ各パートを直接 PUT する経路。
  if (init.mode === "s3_multipart") {
    return uploadFileS3Multipart(file, init, onProgress, signal);
  }

  // 既定（chunked）: API 経由でチャンクを順次 PUT する従来経路。
  const chunkCount = Math.max(1, Math.ceil(file.size / UPLOAD_CHUNK_BYTES));

  const notify = (chunkIndex: number) => {
    const loaded = Math.min(chunkIndex * UPLOAD_CHUNK_BYTES, file.size);
    onProgress?.({
      loaded,
      total: file.size,
      ratio: file.size === 0 ? 1 : loaded / file.size,
      chunkIndex,
      chunkCount,
    });
  };

  notify(startChunkIndex);

  for (let i = startChunkIndex; i < chunkCount; i++) {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    const start = i * UPLOAD_CHUNK_BYTES;
    const end = Math.min(start + UPLOAD_CHUNK_BYTES, file.size);
    const blob = file.slice(start, end);
    await putChunk(init.upload_id, i, blob, signal);
    notify(i + 1);
  }

  const done = await completeUpload(init.upload_id);
  return { uploadId: init.upload_id, videoId: done.video_id };
}

/**
 * s3_multipart 経路: 各パートの presigned URL を取得し、ブラウザから R2/S3 へ
 * 直接 PUT、ETag を集めて complete に渡す。API は本文を一切中継しない。
 */
async function uploadFileS3Multipart(
  file: File,
  init: UploadInitResponse,
  onProgress?: (p: UploadProgress) => void,
  signal?: AbortSignal,
): Promise<{ uploadId: string; videoId: string }> {
  const s3UploadId = init.s3_upload_id;
  const partSize = init.part_size ?? UPLOAD_CHUNK_BYTES;
  if (!s3UploadId) {
    throw new ApiError(500, "s3_multipart init missing s3_upload_id");
  }

  const partCount = Math.max(1, Math.ceil(file.size / partSize));
  const parts: { part_number: number; etag: string }[] = [];

  const notify = (donePartCount: number) => {
    const loaded = Math.min(donePartCount * partSize, file.size);
    onProgress?.({
      loaded,
      total: file.size,
      ratio: file.size === 0 ? 1 : loaded / file.size,
      chunkIndex: donePartCount,
      chunkCount: partCount,
    });
  };

  notify(0);

  for (let i = 0; i < partCount; i++) {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    const partNumber = i + 1; // S3 のパート番号は 1 始まり。
    const start = i * partSize;
    const end = Math.min(start + partSize, file.size);
    const blob = file.slice(start, end);
    const url = await getPartUrl(init.upload_id, s3UploadId, partNumber);
    const etag = await putPartDirect(url, blob, signal);
    parts.push({ part_number: partNumber, etag });
    notify(i + 1);
  }

  const done = await completeUpload(init.upload_id, {
    s3_upload_id: s3UploadId,
    parts,
  });
  return { uploadId: init.upload_id, videoId: done.video_id };
}

// --------------------------------------------------------------------------
// Jobs
// --------------------------------------------------------------------------
export async function createJob(params: {
  videoId: string;
  youtubeUrl?: string;
  manualType: ManualType;
  /** 題名・フォルダ・タグ・作業者（古い API は無視するだけ） */
  title?: string;
  folderSite?: string;
  folderProcess?: string;
  tags?: string[];
  workerName?: string;
}): Promise<JobCreateResponse> {
  return request<JobCreateResponse>("/api/jobs", {
    method: "POST",
    body: JSON.stringify({
      video_id: params.videoId,
      ...(params.youtubeUrl ? { youtube_url: params.youtubeUrl } : {}),
      manual_type: params.manualType,
      ...(params.title ? { title: params.title } : {}),
      ...(params.folderSite ? { folder_site: params.folderSite } : {}),
      ...(params.folderProcess ? { folder_process: params.folderProcess } : {}),
      ...(params.tags && params.tags.length ? { tags: params.tags } : {}),
      ...(params.workerName ? { worker_name: params.workerName } : {}),
    }),
  });
}

/** 失敗したジョブを同じ動画・同じ入力でやり直す。 */
export async function retryJob(jobId: string): Promise<JobCreateResponse> {
  return request<JobCreateResponse>(`/api/jobs/${encodeURIComponent(jobId)}/retry`, {
    method: "POST",
  });
}

export async function getJob(jobId: string): Promise<Job> {
  return request<Job>(`/api/jobs/${encodeURIComponent(jobId)}`);
}

/** 失敗ジョブの詳細（要約 + 完全な診断レポート全文）を取得する。 */
export async function getJobError(jobId: string): Promise<JobError> {
  return request<JobError>(`/api/jobs/${encodeURIComponent(jobId)}/error`);
}

const TERMINAL_STATUSES = new Set(["done", "failed"]);

/**
 * ジョブ進捗を購読する。SSE（EventSource）を優先し、失敗時はポーリングに自動フォールバック。
 * 戻り値の関数で購読解除する。
 */
export function subscribeJob(
  jobId: string,
  onUpdate: (job: Job) => void,
  onError?: (err: unknown) => void,
): () => void {
  let closed = false;
  let source: EventSource | null = null;
  let pollTimer: ReturnType<typeof setTimeout> | null = null;

  const stop = () => {
    closed = true;
    if (source) {
      source.close();
      source = null;
    }
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
  };

  const handle = (job: Job) => {
    onUpdate(job);
    if (TERMINAL_STATUSES.has(job.status)) stop();
  };

  const startPolling = () => {
    if (closed || pollTimer) return;
    const tick = async () => {
      if (closed) return;
      try {
        const job = await getJob(jobId);
        handle(job);
      } catch (err) {
        onError?.(err);
      }
      if (!closed) pollTimer = setTimeout(tick, 2500);
    };
    void tick();
  };

  // EventSource が無い環境（SSR 等）は即ポーリング。
  if (typeof EventSource === "undefined") {
    startPolling();
    return stop;
  }

  try {
    // EventSource はヘッダーを付けられないので、ログインのトークンを ?access_token= で渡す
    source = new EventSource(
      withToken(`${API_BASE_URL}/api/jobs/${encodeURIComponent(jobId)}/events`),
    );
    // The API emits named SSE events ("progress" / "done"), and may also emit
    // default "message" events; listen to all so progress is never missed.
    const onData = (ev: MessageEvent) => {
      try {
        handle(JSON.parse(ev.data) as Job);
      } catch (err) {
        onError?.(err);
      }
    };
    source.onmessage = onData;
    source.addEventListener("progress", onData as EventListener);
    source.addEventListener("done", onData as EventListener);
    source.onerror = () => {
      // SSE が落ちたらポーリングへフォールバック。
      if (source) {
        source.close();
        source = null;
      }
      if (!closed) startPolling();
    };
  } catch (err) {
    onError?.(err);
    startPolling();
  }

  return stop;
}

// --------------------------------------------------------------------------
// Manuals
// --------------------------------------------------------------------------
export async function getManual(manualId: string): Promise<Manual> {
  return request<Manual>(`/api/manuals/${encodeURIComponent(manualId)}`);
}

export async function patchStep(
  manualId: string,
  stepId: string,
  patch: StepPatch,
): Promise<Step> {
  return request<Step>(
    `/api/manuals/${encodeURIComponent(manualId)}/steps/${encodeURIComponent(stepId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(patch),
    },
  );
}

/** エクスポート用 URL（PDF/MD/HTML）。lang=ja は直接 <a href> でDL可。 */
export function exportUrl(
  manualId: string,
  format: ExportFormat,
  lang: string = "ja",
): string {
  const l = lang && lang !== "ja" ? `&lang=${encodeURIComponent(lang)}` : "";
  return withToken(
    `${API_BASE_URL}/api/manuals/${encodeURIComponent(manualId)}/export?format=${format}${l}`,
  );
}

/**
 * 翻訳エクスポート（lang != ja）を取得する。
 * サーバーは初回 202「生成中」を返し得るため、200 になるまでポーリングして
 * Blob を返す。生成には数十秒かかることがある。
 * onStatus("generating"|"ready") で進捗を通知。
 */
export async function fetchTranslatedExport(
  manualId: string,
  format: ExportFormat,
  lang: string,
  onStatus?: (s: "generating" | "ready") => void,
  opts: { intervalMs?: number; maxAttempts?: number } = {},
): Promise<Blob> {
  const url = exportUrl(manualId, format, lang);
  const interval = opts.intervalMs ?? 4000;
  const maxAttempts = opts.maxAttempts ?? 45; // ~3分
  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    const res = await fetch(url, { headers: { Accept: "*/*", ...authHeaders() } });
    if (res.status === 200) {
      onStatus?.("ready");
      return await res.blob();
    }
    if (res.status === 202) {
      onStatus?.("generating");
      await new Promise((r) => setTimeout(r, interval));
      continue;
    }
    // 4xx/5xx: 詳細を拾ってエラーに。
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = (body as { detail?: string }).detail ?? detail;
    } catch {
      /* noop */
    }
    // 画面にそのまま出すので「export 401:」のような技術の頭は付けない（まだ訳していない言語の案内など。）
    throw new ApiError(res.status, formatApiDetail(detail, res.statusText), detail);
  }
  throw new ApiError(504, "翻訳版の生成がタイムアウトしました。時間をおいて再度お試しください。");
}

/** Blob をファイル名付きでダウンロードさせる（object URL 経由）。 */
export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/**
 * メディア URL を解決する。
 * - 空なら ""。
 * - "http" 始まり（絶対 / presigned）はそのまま。
 * - それ以外（"/api/media/..." 等の相対）は API ベースを前置。
 */
export function mediaUrl(u?: string | null): string {
  if (!u) return "";
  if (u.startsWith("http")) return u;
  return withToken(`${API_BASE_URL}${u}`);
}

/** 元動画のストリーミング情報を取得する（range/seek 対応 URL を含む）。 */
export async function getManualVideo(manualId: string): Promise<ManualVideo> {
  return request<ManualVideo>(
    `/api/manuals/${encodeURIComponent(manualId)}/video`,
  );
}

/** 動画字幕（同期テキスト）を取得する。segments は空配列の場合がある。 */
export async function getCaptions(
  manualId: string,
): Promise<CaptionsResponse> {
  return request<CaptionsResponse>(
    `/api/manuals/${encodeURIComponent(manualId)}/captions`,
  );
}

/** 理解度チェックの設問を取得する。questions は空配列の場合がある。 */
export async function getQuiz(manualId: string): Promise<QuizResponse> {
  return request<QuizResponse>(
    `/api/manuals/${encodeURIComponent(manualId)}/quiz`,
  );
}

/**
 * 作業時間・コスト分析 + AI時短提案を取得する。
 * アーティファクト未生成のマニュアルではサーバ側でオンデマンド計算されるため、
 * 初回は数秒かかることがある（以後はキャッシュ）。
 */
export async function getWorkAnalysis(
  manualId: string,
): Promise<WorkAnalysis> {
  return request<WorkAnalysis>(
    `/api/manuals/${encodeURIComponent(manualId)}/analysis`,
  );
}

/**
 * マニュアルの翻訳テキストを取得する。
 * lang は ja 以外（en/zh/vi/pt/id/th/ko/es）。翻訳不可の場合 503 を返し得る
 * （呼び出し側で ApiError を捕捉して ja へ復帰する）。
 */
export async function getTranslation(
  manualId: string,
  lang: string,
  refresh = false,
): Promise<ManualTranslation> {
  return request<ManualTranslation>(
    `/api/manuals/${encodeURIComponent(manualId)}/translate?lang=${encodeURIComponent(lang)}${refresh ? "&refresh=true" : ""}`,
  );
}

/**
 * マニュアルの QR コード PNG の URL（<img src> に直接指定）。
 * ブラウザの origin を ?origin= で渡すことで、サーバ側 WEB_BASE_URL 未設定でも
 * 正しいウェブ版 URL を指す QR を生成できる（SSR 時は origin を付けない）。
 */
export function qrPngUrl(manualId: string, t?: number): string {
  const base = `${API_BASE_URL}/api/manuals/${encodeURIComponent(manualId)}/qr.png`;
  const params = new URLSearchParams();
  if (typeof window !== "undefined") params.set("origin", window.location.origin);
  if (typeof t === "number" && t >= 0) params.set("t", String(Math.floor(t)));
  const qs = params.toString();
  return qs ? `${base}?${qs}` : base;
}

/**
 * 共有用のウェブマニュアル URL（現在のブラウザ origin + /manuals/{id}）。
 * SSR では window が無いため空文字を返す。
 */
export function webManualShareUrl(manualId: string): string {
  if (typeof window === "undefined") return "";
  return `${window.location.origin}/manuals/${encodeURIComponent(manualId)}`;
}

// --------------------------------------------------------------------------
// 物流ABC 見積もりエンジン（/api/ops/*）
// --------------------------------------------------------------------------
import type {
  Activity,
  ActivityCreate,
  ActivityPatch,
  AllocBasis,
  Center,
  CenterPatch,
  ChargeRate,
  CostKind,
  CostPool,
  CostPoolPatch,
  DemoSeedResult,
  Quote,
  QuoteDocument,
  QuoteRequest,
  ObservationInput,
  ObservationResult,
  Readiness,
} from "./types";

const enc = encodeURIComponent;

/** センター（テナント）一覧。 */
export async function listCenters(): Promise<Center[]> {
  return request<Center[]>("/api/ops/centers");
}

/** センターを新規作成する。 */
export async function createCenter(
  name: string,
  hourly_rate_jpy: number,
): Promise<Center> {
  return request<Center>("/api/ops/centers", {
    method: "POST",
    body: JSON.stringify({ name, hourly_rate_jpy }),
  });
}

/** W1: 架空のサンプルセンターを用意する（2回目以降は既存を補って返す）。reset=true で作り直す。 */
export async function seedDemo(reset = false): Promise<DemoSeedResult> {
  return request<DemoSeedResult>("/api/ops/demo-seed", {
    method: "POST",
    body: JSON.stringify({ reset }),
  });
}

/** W1: センターに各機能で使うデータがどれだけあるか。 */
export async function getReadiness(centerId: string): Promise<Readiness> {
  return request<Readiness>(`/api/ops/centers/${enc(centerId)}/readiness`);
}

/** W6: センターの名前・時給を変える（時間単価に反映。保存済みの見積は変わらない）。 */
export async function patchCenter(centerId: string, payload: CenterPatch): Promise<Center> {
  return request<Center>(`/api/ops/centers/${enc(centerId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

/** センターを削除する（配下のデータもすべて消える）。 */
export async function deleteCenter(centerId: string): Promise<void> {
  await request<void>(`/api/ops/centers/${enc(centerId)}`, { method: "DELETE" });
}

/** フルコストの時間単価（配賦内訳込み）。 */
export async function getChargeRate(centerId: string): Promise<ChargeRate> {
  return request<ChargeRate>(`/api/ops/centers/${enc(centerId)}/charge-rate`);
}

/** アクティビティ（標準時間マスタ）一覧。 */
export async function listActivities(centerId: string): Promise<Activity[]> {
  return request<Activity[]>(`/api/ops/centers/${enc(centerId)}/activities`);
}

/** アクティビティを作成する（net_sec+strain で標準時間を自動導出）。 */
export async function createActivity(
  centerId: string,
  payload: ActivityCreate,
): Promise<Activity> {
  return request<Activity>(`/api/ops/centers/${enc(centerId)}/activities`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** アクティビティを部分更新する（W5: 振り分けの数値 drivers を含む）。 */
export async function patchActivity(
  activityId: string,
  payload: ActivityPatch,
): Promise<Activity> {
  return request<Activity>(`/api/ops/activities/${enc(activityId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

/** W6: 実測の秒から正味時間・ばらつき・必要観測数を出す（apply=false は計算だけ）。 */
export async function observeActivity(
  activityId: string,
  payload: ObservationInput,
): Promise<ObservationResult> {
  return request<ObservationResult>(`/api/ops/activities/${enc(activityId)}/observations`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** W6: マニュアルから作業を取り込む（動画の長さから正味時間を推定）。 */
export async function importActivityFromManual(
  centerId: string,
  manualId: string,
): Promise<Activity> {
  return request<Activity>(
    `/api/ops/centers/${enc(centerId)}/activities/from-manual/${enc(manualId)}`,
    { method: "POST" },
  );
}

/** アクティビティを削除する。 */
export async function deleteActivity(activityId: string): Promise<void> {
  await request<void>(`/api/ops/activities/${enc(activityId)}`, { method: "DELETE" });
}

/** 費目（原価プール）一覧。 */
export async function listCostPools(centerId: string): Promise<CostPool[]> {
  return request<CostPool[]>(`/api/ops/centers/${enc(centerId)}/cost-pools`);
}

/** 費目を追加する。 */
export async function createCostPool(
  centerId: string,
  payload: { kind: CostKind; name: string; amount_jpy: number; alloc_basis?: AllocBasis; period?: string | null },
): Promise<CostPool> {
  return request<CostPool>(`/api/ops/centers/${enc(centerId)}/cost-pools`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** 費目を部分更新する（W5: 名前・金額・期間・配賦の基準）。 */
export async function patchCostPool(poolId: string, payload: CostPoolPatch): Promise<CostPool> {
  return request<CostPool>(`/api/ops/cost-pools/${enc(poolId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

/** 費目を削除する。 */
export async function deleteCostPool(poolId: string): Promise<void> {
  await request<void>(`/api/ops/cost-pools/${enc(poolId)}`, { method: "DELETE" });
}

/** 見積もり診断シートを送信して見積もりを算出・保存する。 */
export async function createQuote(
  centerId: string,
  req: QuoteRequest,
): Promise<Quote> {
  return request<Quote>(`/api/ops/centers/${enc(centerId)}/quotes`, {
    method: "POST",
    body: JSON.stringify(req),
  });
}

/** センターの過去見積もり一覧。 */
export async function listQuotes(centerId: string): Promise<Quote[]> {
  return request<Quote[]>(`/api/ops/centers/${enc(centerId)}/quotes`);
}

/** W4: 保存済みの見積もりを1件取得する（明細のコード・並び順・未登録コードも作成時のまま）。 */
export async function getQuote(quoteId: string): Promise<Quote> {
  return request<Quote>(`/api/ops/quotes/${enc(quoteId)}`);
}

/** W4: 見積もりを削除する（無くても成功扱い）。 */
export async function deleteQuote(quoteId: string): Promise<void> {
  await request<void>(`/api/ops/quotes/${enc(quoteId)}`, { method: "DELETE" });
}

/** W4: 見積内訳書（印刷用）の数値一式。計算はすべて API 側。 */
export async function getQuoteDocument(quoteId: string): Promise<QuoteDocument> {
  return request<QuoteDocument>(`/api/ops/quotes/${enc(quoteId)}/document`);
}

// --------------------------------------------------------------------------
// ④ WMS連携（AI柔軟マッピング）— multipart アップロード
// --------------------------------------------------------------------------
import type { WmsImport } from "./types";

/**
 * WMS書き出しファイルを取り込み、AIで列を対応付けて集計する。
 * 同じファイルを2回目に送ると 409（allowDuplicate=true なら記録だけ残し、集計に入れない）。
 */
export async function importWms(
  centerId: string,
  file: File,
  allowDuplicate = false,
): Promise<WmsImport> {
  const fd = new FormData();
  fd.append("file", file);
  // FormData は Content-Type をブラウザが境界付きで自動設定するため request<T> は使わない。
  const res = await fetch(
    `${API_BASE_URL}/api/ops/centers/${enc(centerId)}/wms-imports${allowDuplicate ? "?allow_duplicate=true" : ""}`,
    { method: "POST", body: fd, headers: { Accept: "application/json", ...authHeaders() } },
  );
  if (!res.ok) {
    let body: unknown = undefined;
    try {
      body = await res.json();
    } catch {
      /* noop */
    }
    const detail =
      (body as { detail?: string } | undefined)?.detail ?? res.statusText;
    throw new ApiError(res.status, detail, body);
  }
  return (await res.json()) as WmsImport;
}

/** センターの過去WMS取込一覧。 */
export async function listWmsImports(centerId: string): Promise<WmsImport[]> {
  return request<WmsImport[]>(`/api/ops/centers/${enc(centerId)}/wms-imports`);
}

/** W7: WMS取込を1件消す（出荷明細も消える。無くても成功）。 */
export async function deleteWmsImport(importId: string): Promise<void> {
  await request<void>(`/api/ops/wms-imports/${enc(importId)}`, { method: "DELETE" });
}

// --------------------------------------------------------------------------
// ⑤ ロケーション最適化（スロッティング）
// --------------------------------------------------------------------------
import type {
  ItemMaster,
  ItemMasterIn,
  ItemMasterUpload,
  Location,
  Slotting,
  SlottingRequest,
  StorageType,
} from "./types";

/** ロケーション一覧（I/O距離昇順）。 */
export async function listLocations(centerId: string): Promise<Location[]> {
  return request<Location[]>(`/api/ops/centers/${enc(centerId)}/locations`);
}

/** ロケーションを追加する。 */
export async function createLocation(
  centerId: string,
  payload: {
    code: string;
    io_distance?: number;
    storage_type?: StorageType;
    capacity?: number;
    zone?: string | null;
    aisle?: string | null;
    bay?: string | null;
    hazard_flags?: string | null;
  },
): Promise<Location> {
  return request<Location>(`/api/ops/centers/${enc(centerId)}/locations`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** ロケーションを削除する。 */
export async function deleteLocation(locationId: string): Promise<void> {
  await request<void>(`/api/ops/locations/${enc(locationId)}`, { method: "DELETE" });
}

/** ロケーションを部分更新する（capacity・I/O距離・危険物区分など）。 */
export async function patchLocation(
  locationId: string,
  payload: {
    code?: string;
    io_distance?: number;
    storage_type?: StorageType;
    capacity?: number;
    hazard_flags?: string | null;
  },
): Promise<Location> {
  return request<Location>(`/api/ops/locations/${enc(locationId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

/**
 * スロッティング最適化を実行する（頻度はWMS取込実績から自動集計）。
 * W9: current を渡さなければ出荷データの棚番から現配置を自動で作る。頻度の基準・期間・秒/距離・
 * 移し替え費用・効果日数を指定できる。
 */
export async function computeSlotting(centerId: string, req: SlottingRequest = {}): Promise<Slotting> {
  return request<Slotting>(`/api/ops/centers/${enc(centerId)}/slotting`, {
    method: "POST",
    body: JSON.stringify(req),
  });
}

/** W9: 品目マスタの一覧（出荷実績のある品目＋登録済み。未登録は容積 null）。 */
export async function listItemMasters(centerId: string): Promise<ItemMaster[]> {
  return request<ItemMaster[]>(`/api/ops/centers/${enc(centerId)}/items`);
}

/** W9: 品目マスタをまとめて登録・更新する（商品コードで上書き。最大5000行）。 */
export async function putItemMasters(centerId: string, rows: ItemMasterIn[]): Promise<ItemMaster[]> {
  return request<ItemMaster[]>(`/api/ops/centers/${enc(centerId)}/items`, {
    method: "PUT",
    body: JSON.stringify({ rows }),
  });
}

/** W9: 品目マスタ CSV（商品コード・商品名・容積・危険物区分）を取り込む。 */
export async function uploadItemMasters(centerId: string, file: File): Promise<ItemMasterUpload> {
  const fd = new FormData();
  fd.append("file", file);
  // FormData は Content-Type をブラウザが境界付きで自動設定するため request<T> は使わない。
  const res = await fetch(`${API_BASE_URL}/api/ops/centers/${enc(centerId)}/items/upload`, {
    method: "POST",
    body: fd,
    headers: { Accept: "application/json", ...authHeaders() },
  });
  if (!res.ok) {
    let body: unknown = undefined;
    try {
      body = await res.json();
    } catch {
      /* noop */
    }
    const detail = (body as { detail?: string } | undefined)?.detail ?? res.statusText;
    throw new ApiError(res.status, detail, body);
  }
  return (await res.json()) as ItemMasterUpload;
}

/** W9: 品目マスタを1件消す（無くても成功）。 */
export async function deleteItemMaster(centerId: string, itemCode: string): Promise<void> {
  await request<void>(`/api/ops/centers/${enc(centerId)}/items/${enc(itemCode)}`, {
    method: "DELETE",
  });
}

// --------------------------------------------------------------------------
// ⑧ 配送ルート / ⑨ ダッシュボード / ⑤⑦ フロア・ヒートマップ
// --------------------------------------------------------------------------
import type {
  AbcBasis,
  AbcCenter,
  Dashboard,
  FloorLayout,
  Heatmap,
  HeatmapMode,
  RouteResult,
  RouteStop,
} from "./types";

/** 配送ルート最適化（緯度経度・便数・速度）。 */
export async function optimizeRoute(req: {
  stops: RouteStop[];
  depot_index?: number;
  vehicles?: number;
  speed_kmph?: number;
  service_min_per_stop?: number;
}): Promise<RouteResult> {
  return request<RouteResult>("/api/ops/route-optimize", {
    method: "POST",
    body: JSON.stringify(req),
  });
}

/** 期間（YYYY-MM-DD・両端を含む）。 */
export interface DatePeriod {
  date_from?: string | null;
  date_to?: string | null;
}

/**
 * 日次オペレーション・ダッシュボード（WMS実績横断＋異常検知）。
 * W7: 既定は平均±2σ・倍率判定なし。k_sigma（0.5〜5）・ratio（1.01〜5）・期間を指定できる。
 */
export async function getDashboard(
  centerId: string,
  opts: DatePeriod & { k_sigma?: number; ratio?: number | null } = {},
): Promise<Dashboard> {
  const q = qs({
    date_from: opts.date_from,
    date_to: opts.date_to,
    k_sigma: opts.k_sigma != null ? String(opts.k_sigma) : undefined,
    ratio: opts.ratio != null ? String(opts.ratio) : undefined,
  });
  return request<Dashboard>(`/api/ops/centers/${enc(centerId)}/dashboard${q}`);
}

/**
 * W8: センターの全取込（重複取込を除く）を通した ABC。
 * basis="lines" は出荷回数（行数）で並べる。top は表の行数だけを絞る（1〜5000）。
 */
export async function getCenterAbc(
  centerId: string,
  opts: DatePeriod & { basis?: AbcBasis; top?: number } = {},
): Promise<AbcCenter> {
  const q = qs({
    basis: opts.basis,
    date_from: opts.date_from,
    date_to: opts.date_to,
    top: opts.top != null ? String(opts.top) : undefined,
  });
  return request<AbcCenter>(`/api/ops/centers/${enc(centerId)}/abc${q}`);
}

/** フロアマップ（棚座標＋I/O点）を取得する。 */
export async function getFloor(centerId: string): Promise<FloorLayout> {
  return request<FloorLayout>(`/api/ops/centers/${enc(centerId)}/floor`);
}

/** フロアマップの座標を保存し、io_distance を再計算する。 */
export async function saveFloor(
  centerId: string,
  io_x: number,
  io_y: number,
  locations: { id: string; x: number; y: number }[],
): Promise<FloorLayout> {
  return request<FloorLayout>(`/api/ops/centers/${enc(centerId)}/floor`, {
    method: "PUT",
    body: JSON.stringify({ io_x, io_y, locations }),
  });
}

/** 動線ヒートマップ（棚別の出荷頻度）。W9: mode="current" で今の置き方（出荷データの棚番）。 */
export async function getHeatmap(centerId: string, mode: HeatmapMode = "optimized"): Promise<Heatmap> {
  return request<Heatmap>(`/api/ops/centers/${enc(centerId)}/heatmap${qs({ mode })}`);
}

// ⑨ 日次売上/請求（原価率算出用）
import type { RevenueRow, RevenueUpload } from "./types";

/** 日次売上を取得する（W7: 期間で絞れる）。 */
export async function listRevenue(centerId: string, period: DatePeriod = {}): Promise<RevenueRow[]> {
  return request<RevenueRow[]>(
    `/api/ops/centers/${enc(centerId)}/revenue${qs({ date_from: period.date_from, date_to: period.date_to })}`,
  );
}

/** W7: 売上 CSV（日付・売上）を取り込む。onDuplicate="sum" なら同じ日付を合計する。 */
export async function uploadRevenue(
  centerId: string,
  file: File,
  onDuplicate: "error" | "sum" = "error",
): Promise<RevenueUpload> {
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch(
    `${API_BASE_URL}/api/ops/centers/${enc(centerId)}/revenue/upload?on_duplicate=${onDuplicate}`,
    { method: "POST", body: fd, headers: { Accept: "application/json", ...authHeaders() } },
  );
  if (!res.ok) {
    let body: unknown = undefined;
    try {
      body = await res.json();
    } catch {
      /* noop */
    }
    const detail = (body as { detail?: string } | undefined)?.detail ?? res.statusText;
    throw new ApiError(res.status, detail, body);
  }
  return (await res.json()) as RevenueUpload;
}

/** W7: 売上を1日分消す。 */
export async function deleteRevenueDay(centerId: string, date: string): Promise<void> {
  await request<void>(`/api/ops/centers/${enc(centerId)}/revenue/${enc(date)}`, {
    method: "DELETE",
  });
}

/** W7: 売上を期間でまとめて消す（どちらか一方は必須）。 */
export async function deleteRevenueRange(centerId: string, period: DatePeriod): Promise<void> {
  await request<void>(
    `/api/ops/centers/${enc(centerId)}/revenue${qs({ date_from: period.date_from, date_to: period.date_to })}`,
    { method: "DELETE" },
  );
}

/** 日次売上を upsert する（date, amount_jpy の配列）。 */
export async function putRevenue(
  centerId: string,
  rows: RevenueRow[],
): Promise<RevenueRow[]> {
  return request<RevenueRow[]>(`/api/ops/centers/${enc(centerId)}/revenue`, {
    method: "PUT",
    body: JSON.stringify({ rows }),
  });
}

// --------------------------------------------------------------------------
// W2 段4 需要予測（/api/forecast/...）
// --------------------------------------------------------------------------
import type {
  ForecastItem,
  ForecastItemDetail,
  ForecastItemParamsIn,
  ForecastReport,
  ForecastRun,
  ForecastRunRequest,
  InventoryImport,
  Promo,
  ServiceLevel,
} from "./types";

/** 予測の対象品目と、在庫・発注パラメータ（未登録は既定値）。 */
export async function listForecastItems(centerId: string): Promise<ForecastItem[]> {
  return request<ForecastItem[]>(`/api/forecast/centers/${enc(centerId)}/items`);
}

/** 品目パラメータを保存する（無ければ作る）。 */
export async function saveForecastItem(
  centerId: string,
  itemCode: string,
  body: ForecastItemParamsIn,
): Promise<ForecastItem> {
  return request<ForecastItem>(
    `/api/forecast/centers/${enc(centerId)}/items/${enc(itemCode)}`,
    { method: "PUT", body: JSON.stringify(body) },
  );
}

/** 品目パラメータを消す（既定値に戻る）。 */
export async function deleteForecastItem(centerId: string, itemCode: string): Promise<void> {
  await request<void>(`/api/forecast/centers/${enc(centerId)}/items/${enc(itemCode)}`, {
    method: "DELETE",
  });
}

/** 在庫CSV（日付・商品コード・在庫数・欠品フラグ）を取り込む。 */
export async function importInventory(centerId: string, file: File): Promise<InventoryImport> {
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch(`${API_BASE_URL}/api/forecast/centers/${enc(centerId)}/inventory`, {
    method: "POST",
    body: fd,
    headers: { Accept: "application/json", ...authHeaders() },
  });
  if (!res.ok) {
    let body: unknown = undefined;
    try {
      body = await res.json();
    } catch {
      /* noop */
    }
    const detail = (body as { detail?: string } | undefined)?.detail ?? res.statusText;
    throw new ApiError(res.status, detail, body);
  }
  return (await res.json()) as InventoryImport;
}

/** 販促一覧（過去=実績、未来=予定）。 */
export async function listPromos(centerId: string): Promise<Promo[]> {
  return request<Promo[]>(`/api/forecast/centers/${enc(centerId)}/promos`);
}

/** 販促を追加する（月曜以外の日付は、その週の月曜に丸めて保存）。 */
export async function createPromo(
  centerId: string,
  body: { item_code: string | null; week_start: string; intensity: number; note?: string | null },
): Promise<Promo> {
  return request<Promo>(`/api/forecast/centers/${enc(centerId)}/promos`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function deletePromo(promoId: string): Promise<void> {
  await request<void>(`/api/forecast/promos/${enc(promoId)}`, { method: "DELETE" });
}

/** 全品目の予測・在庫判定・必要人時。 */
export async function runForecast(
  centerId: string,
  body: ForecastRunRequest = {},
): Promise<ForecastRun> {
  return request<ForecastRun>(`/api/forecast/centers/${enc(centerId)}/run`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** 1品目の予測詳細（グラフ用）。 */
export async function getForecastItemDetail(
  centerId: string,
  itemCode: string,
  serviceLevel: ServiceLevel = 95,
  horizonWeeks = 13,
): Promise<ForecastItemDetail> {
  return request<ForecastItemDetail>(
    `/api/forecast/centers/${enc(centerId)}/items/${enc(itemCode)}/detail` +
      `?service_level=${serviceLevel}&horizon_weeks=${horizonWeeks}`,
  );
}

/** 荷主向け提案レポート。 */
export async function getForecastReport(
  centerId: string,
  serviceLevel: ServiceLevel = 95,
  clientName?: string,
): Promise<ForecastReport> {
  const q = new URLSearchParams({ service_level: String(serviceLevel) });
  if (clientName) q.set("client_name", clientName);
  return request<ForecastReport>(`/api/forecast/centers/${enc(centerId)}/report?${q.toString()}`);
}

// --------------------------------------------------------------------------
// 受講管理（段1・W3）— /api/learning/*
// --------------------------------------------------------------------------
import type {
  AssignmentStatus,
  AssignRequest,
  AssignResult,
  Learner,
  LearnerImport,
  LearnerInput,
  LearnerQuizQuestion,
  LearnerView,
  LearningAssignment,
  LearningCertificate,
  LearningTeam,
  ManualOption,
  QuizResult,
  ReminderDraftRequest,
  ReminderDraftResult,
  TeamSummary,
} from "./types";

function qs(params: Record<string, string | boolean | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** 割当に使うマニュアルの候補（最大100件・クイズの有無つき）。 */
export async function listManualOptions(q?: string): Promise<ManualOption[]> {
  return request<ManualOption[]>(`/api/learning/manual-options${qs({ q })}`);
}

export async function listLearners(
  params: { team?: string; active?: boolean } = {},
): Promise<Learner[]> {
  return request<Learner[]>(`/api/learning/learners${qs(params)}`);
}

export async function createLearner(body: LearnerInput): Promise<Learner> {
  return request<Learner>("/api/learning/learners", { method: "POST", body: JSON.stringify(body) });
}

export async function updateLearner(id: string, body: Partial<LearnerInput>): Promise<Learner> {
  return request<Learner>(`/api/learning/learners/${enc(id)}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export async function deleteLearner(id: string): Promise<void> {
  await request<void>(`/api/learning/learners/${enc(id)}`, { method: "DELETE" });
}

/** 名簿 CSV（氏名・班・社員番号・メール）を取り込む。 */
export async function importLearners(file: File): Promise<LearnerImport> {
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch(`${API_BASE_URL}/api/learning/learners/import`, {
    method: "POST",
    body: fd,
    headers: { Accept: "application/json", ...authHeaders() },
  });
  if (!res.ok) {
    let body: unknown = undefined;
    try {
      body = await res.json();
    } catch {
      /* noop */
    }
    const detail = (body as { detail?: string } | undefined)?.detail ?? res.statusText;
    throw new ApiError(res.status, detail, body);
  }
  return (await res.json()) as LearnerImport;
}

export async function listLearningTeams(): Promise<LearningTeam[]> {
  return request<LearningTeam[]>("/api/learning/teams");
}

export async function assignManual(body: AssignRequest): Promise<AssignResult> {
  return request<AssignResult>("/api/learning/assignments", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function listAssignments(
  params: { manual_id?: string; team?: string; status?: AssignmentStatus } = {},
): Promise<LearningAssignment[]> {
  return request<LearningAssignment[]>(`/api/learning/assignments${qs(params)}`);
}

export async function deleteAssignment(id: string): Promise<void> {
  await request<void>(`/api/learning/assignments/${enc(id)}`, { method: "DELETE" });
}

/** 受講者用（割当リンクで開くページ）。 */
export async function getLearnerView(assignmentId: string): Promise<LearnerView> {
  return request<LearnerView>(`/api/learning/assignments/${enc(assignmentId)}`);
}

/** 受講者用クイズ（正解・解説なし）。 */
export async function getLearnerQuiz(
  assignmentId: string,
): Promise<{ questions: LearnerQuizQuestion[] }> {
  return request<{ questions: LearnerQuizQuestion[] }>(
    `/api/learning/assignments/${enc(assignmentId)}/quiz`,
  );
}

export async function markViewed(assignmentId: string): Promise<LearnerView> {
  return request<LearnerView>(`/api/learning/assignments/${enc(assignmentId)}/view`, {
    method: "POST",
  });
}

export async function submitLearnerQuiz(assignmentId: string, answers: number[]): Promise<QuizResult> {
  return request<QuizResult>(`/api/learning/assignments/${enc(assignmentId)}/quiz`, {
    method: "POST",
    body: JSON.stringify({ answers }),
  });
}

export async function getCertificate(assignmentId: string): Promise<LearningCertificate> {
  return request<LearningCertificate>(`/api/learning/assignments/${enc(assignmentId)}/certificate`);
}

export async function getLearningSummary(
  params: { manual_id?: string; team?: string } = {},
): Promise<TeamSummary[]> {
  return request<TeamSummary[]>(`/api/learning/summary${qs(params)}`);
}

export async function listPendingAssignments(
  params: { manual_id?: string; team?: string; overdue_only?: boolean } = {},
): Promise<LearningAssignment[]> {
  return request<LearningAssignment[]>(`/api/learning/pending${qs(params)}`);
}

/** 催促文面を作る（送信はしない）。 */
export async function draftReminders(body: ReminderDraftRequest): Promise<ReminderDraftResult> {
  return request<ReminderDraftResult>("/api/learning/reminders/draft", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** 受講者リンク（ブラウザの origin + /learn/{id}）。SSR では相対パス。 */
export function learnerLinkUrl(link: string): string {
  if (typeof window === "undefined") return link;
  return `${window.location.origin}${link}`;
}

// --------------------------------------------------------------------------
// 一覧・横断検索・フォルダ/タグ・状態と版・確認チェック・対話で直す・ログイン
// --------------------------------------------------------------------------
import type {
  EditProposal,
  Facets,
  ManualList,
  ManualMetaPatch,
  ManualStatus,
  ManualSummary,
  Me,
  Revision,
} from "./types";
import { buildFallbackEntries, searchFallback, summarizeManual } from "./libraryFallback";

export interface ListParams {
  q?: string;
  site?: string;
  process?: string;
  tags?: string[];
  worker?: string;
  status?: ManualStatus;
}

function listQuery(p: ListParams): string {
  const qs = new URLSearchParams();
  if (p.q) qs.set("q", p.q);
  if (p.site) qs.set("site", p.site);
  if (p.process) qs.set("process", p.process);
  for (const t of p.tags ?? []) qs.append("tag", t);
  if (p.worker) qs.set("worker", p.worker);
  if (p.status) qs.set("status", p.status);
  const s = qs.toString();
  return s ? `?${s}` : "";
}

/** 古い API（/api/manuals が無い）かどうか。404/405/422 を「無い」とみなす。 */
function isMissingEndpoint(e: unknown): boolean {
  return e instanceof ApiError && [404, 405, 422].includes(e.status);
}

// 予備モード用のキャッシュ（同じ画面で何度も取りに行かない）。
let fallbackCache: Promise<{ summary: ManualSummary; entries: ReturnType<typeof buildFallbackEntries> }[]> | null = null;

async function loadFallback() {
  if (!fallbackCache) {
    fallbackCache = (async () => {
      const opts = await request<{ id: string }[]>("/api/learning/manual-options");
      const rows = await Promise.all(
        opts.map(async (o) => {
          try {
            const m = await getManual(o.id);
            let caps: { start: number; end: number; text: string }[] = [];
            try {
              caps = (await getCaptions(o.id)).segments ?? [];
            } catch {
              /* 字幕なしで続行 */
            }
            return { summary: summarizeManual(m), entries: buildFallbackEntries(m, caps) };
          } catch {
            return null;
          }
        }),
      );
      return rows.filter((r): r is NonNullable<typeof r> => r !== null);
    })();
    fallbackCache.catch(() => {
      fallbackCache = null;
    });
  }
  return fallbackCache;
}

/** マニュアル一覧・横断検索。API が古ければ画面側で同じ規則の検索をする（予備モード）。 */
export async function listManuals(p: ListParams = {}): Promise<ManualList> {
  try {
    return await request<ManualList>(`/api/manuals${listQuery(p)}`);
  } catch (e) {
    if (!isMissingEndpoint(e)) throw e;
  }
  const rows = await loadFallback();
  return { ...searchFallback(rows, p), fallback: true };
}

export async function getFacets(): Promise<Facets & { fallback?: boolean }> {
  try {
    return await request<Facets>("/api/manuals/facets");
  } catch (e) {
    if (!isMissingEndpoint(e)) throw e;
  }
  const rows = await loadFallback();
  const sites = new Map<string, Map<string, number>>();
  const siteCount = new Map<string, number>();
  const tags = new Map<string, number>();
  for (const { summary: s } of rows) {
    const site = s.folder_site || "（未分類）";
    siteCount.set(site, (siteCount.get(site) ?? 0) + 1);
    if (s.folder_process) {
      const m = sites.get(site) ?? new Map<string, number>();
      m.set(s.folder_process, (m.get(s.folder_process) ?? 0) + 1);
      sites.set(site, m);
    }
    for (const t of s.tags) tags.set(t, (tags.get(t) ?? 0) + 1);
  }
  return {
    fallback: true,
    folders: [...siteCount.entries()].map(([site, count]) => ({
      site,
      count,
      processes: [...(sites.get(site) ?? new Map()).entries()].map(([name, n]) => ({ name, count: n })),
    })),
    tags: [...tags.entries()].map(([name, count]) => ({ name, count })),
    workers: [],
    statuses: [],
  };
}

export async function patchManualMeta(manualId: string, patch: ManualMetaPatch): Promise<ManualSummary> {
  return request<ManualSummary>(`/api/manuals/${encodeURIComponent(manualId)}/meta`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

/** 抜けていそうな工程の知らせ（無ければ空）。 */
export async function getManualGaps(manualId: string): Promise<ManualGap[]> {
  const res = await request<{ items: ManualGap[] }>(`/api/manuals/${encodeURIComponent(manualId)}/gaps`);
  return res.items ?? [];
}

export async function setGapResolved(
  manualId: string,
  gapId: string,
  resolved: boolean,
): Promise<ManualGap[]> {
  const res = await request<{ items: ManualGap[] }>(
    `/api/manuals/${encodeURIComponent(manualId)}/gaps/${encodeURIComponent(gapId)}`,
    { method: "PATCH", body: JSON.stringify({ resolved }) },
  );
  return res.items ?? [];
}

export async function changeManualStatus(
  manualId: string,
  status: ManualStatus,
  note?: string,
): Promise<ManualSummary> {
  return request<ManualSummary>(`/api/manuals/${encodeURIComponent(manualId)}/status`, {
    method: "POST",
    body: JSON.stringify({ status, ...(note ? { note } : {}) }),
  });
}

export async function listRevisions(manualId: string): Promise<Revision[]> {
  return request<Revision[]>(`/api/manuals/${encodeURIComponent(manualId)}/revisions`);
}

export async function restoreRevision(manualId: string, revision: number): Promise<ManualSummary> {
  return request<ManualSummary>(
    `/api/manuals/${encodeURIComponent(manualId)}/revisions/${revision}/restore`,
    { method: "POST" },
  );
}

export async function getMyChecks(manualId: string): Promise<string[]> {
  return request<string[]>(`/api/manuals/${encodeURIComponent(manualId)}/checks`);
}

export async function putCheck(manualId: string, stepId: string, checked: boolean): Promise<string[]> {
  return request<string[]>(`/api/manuals/${encodeURIComponent(manualId)}/checks`, {
    method: "PUT",
    body: JSON.stringify({ step_id: stepId, checked }),
  });
}

export async function createEditProposal(
  manualId: string,
  body: { target_id: string; instruction: string; mode: "ai" | "manual"; after?: Record<string, unknown> },
): Promise<EditProposal> {
  return request<EditProposal>(`/api/manuals/${encodeURIComponent(manualId)}/edit-proposals`, {
    method: "POST",
    body: JSON.stringify({ target_kind: "step", ...body }),
  });
}

export async function listEditProposals(manualId: string): Promise<EditProposal[]> {
  return request<EditProposal[]>(`/api/manuals/${encodeURIComponent(manualId)}/edit-proposals`);
}

export async function applyEditProposal(id: string): Promise<EditProposal> {
  return request<EditProposal>(`/api/edit-proposals/${encodeURIComponent(id)}/apply`, { method: "POST" });
}

export async function rejectEditProposal(id: string): Promise<EditProposal> {
  return request<EditProposal>(`/api/edit-proposals/${encodeURIComponent(id)}/reject`, { method: "POST" });
}

export async function login(email: string, password: string): Promise<Me> {
  const r = await request<{ token: string; me: Me }>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
  setSession(r.token, r.me);
  return r.me;
}

export async function signup(body: {
  company_name: string;
  display_name: string;
  email: string;
  password: string;
}): Promise<Me> {
  const r = await request<{ token: string; me: Me }>("/api/auth/signup", {
    method: "POST",
    body: JSON.stringify(body),
  });
  setSession(r.token, r.me);
  return r.me;
}

export async function logout(): Promise<void> {
  const tenant = cachedMe<{ tenant_id?: string }>()?.tenant_id;
  try {
    await request<void>("/api/auth/logout", { method: "POST" });
  } catch {
    /* 失効済みでも手元は消す */
  }
  // その会社の、端末に保存したマニュアル（オフライン用）も消す
  await clearOfflineTenant(tenant);
  setSession(null);
}

export async function getMe(): Promise<Me | null> {
  if (!getToken()) return null;
  try {
    const me = await request<Me>("/api/auth/me");
    setSession(getToken(), me);
    return me;
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) setSession(null);
    return null;
  }
}

export async function listMembers(): Promise<Me[]> {
  return request<Me[]>("/api/auth/members");
}

export async function addMember(body: {
  display_name: string;
  email: string;
  role: Me["role"];
  password: string;
}): Promise<Me> {
  return request<Me>("/api/auth/members", { method: "POST", body: JSON.stringify(body) });
}

// --------------------------------------------------------------------------
// AI に質問（出典つき）。その会社の公開マニュアルだけから答える。
// --------------------------------------------------------------------------
export async function askQuestion(question: string): Promise<QaAnswer> {
  return request<QaAnswer>("/api/qa/ask", { method: "POST", body: JSON.stringify({ question }) });
}

export async function getQaUsage(): Promise<QaUsage> {
  return request<QaUsage>("/api/qa/usage");
}

export async function listQaLogs(found?: boolean): Promise<QaLogRow[]> {
  const q = found === undefined ? "" : `?found=${found ? "true" : "false"}`;
  return request<QaLogRow[]>(`/api/qa/logs${q}`);
}

// --------------------------------------------------------------------------
// 文書からマニュアル。request() は本文を JSON 扱いにするので、
// ファイルは FormData を別の fetch で送る（Content-Type はブラウザが付ける）。
// --------------------------------------------------------------------------
export async function importDocument(
  file: File,
  meta: { title?: string; folder_site?: string; folder_process?: string; tags?: string; worker_name?: string } = {},
  opts: { ocr?: boolean } = {},
): Promise<DocImportResponse> {
  const fd = new FormData();
  fd.append("file", file, file.name);
  for (const [k, v] of Object.entries(meta)) if (v && v.trim()) fd.append(k, v.trim());
  // 画像だけのページも文字を読み取る（費用0円の OCR）。外したときだけ送る
  if (opts.ocr === false) fd.append("ocr", "false");
  const res = await fetch(`${API_BASE_URL}/api/documents/import`, {
    method: "POST",
    headers: { Accept: "application/json", ...authHeaders() },
    body: fd,
  });
  if (!res.ok) {
    let body: unknown = undefined;
    try {
      body = await res.json();
    } catch {
      /* noop */
    }
    const detail = formatApiDetail((body as { detail?: unknown } | undefined)?.detail, res.statusText);
    if (res.status === 401) notifyAuthRequired();
    throw new ApiError(res.status, detail, body);
  }
  return (await res.json()) as DocImportResponse;
}

/** 確認画面：手順の「要確認」を外す（needs_review=false）／付け直す（true）。 */
export async function markSourceStep(
  manualId: string,
  stepId: string,
  needsReview: boolean,
): Promise<SourceStepMark> {
  return request<SourceStepMark>(
    `/api/manuals/${encodeURIComponent(manualId)}/source/steps/${encodeURIComponent(stepId)}`,
    { method: "PATCH", body: JSON.stringify({ needs_review: needsReview }) },
  );
}

export async function getManualSource(manualId: string): Promise<ManualSource> {
  return request<ManualSource>(`/api/manuals/${encodeURIComponent(manualId)}/source`);
}

/** 検索の記録（管理者だけ）。よく探された言葉・見つからなかった言葉・AI の「見当たりません」。 */
export async function getSearchInsights(days = 30): Promise<SearchInsights> {
  return request<SearchInsights>(`/api/insights/search?days=${encodeURIComponent(String(days))}`);
}
