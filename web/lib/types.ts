// LogiManual のマニュアル JSON とジョブ／アップロード API のレスポンスを写経した型定義。
// 正本は api/app/schemas.py（Pydantic）/ db/schema.sql。変更時は両者を追従させること。

/** マニュアル種別。auto は生成時のみ。保存後は screen | fieldwork。 */
export type ManualType = "auto" | "screen" | "fieldwork";

/** ジョブのステージ（jobs.status）。 */
export type JobStatus =
  | "queued"
  | "extracting"
  | "transcribing"
  | "structuring"
  | "annotating"
  | "verifying"
  | "rendering"
  | "done"
  | "failed";

/** エクスポート形式。 */
export type ExportFormat = "pdf" | "md" | "html";

// --------------------------------------------------------------------------
// Uploads
// --------------------------------------------------------------------------
export interface UploadInitResponse {
  upload_id: string;
  video_id: string;
  /** "chunked"（既定・API 経由）| "s3_multipart"（ブラウザから R2/S3 へ直接 PUT）。 */
  mode?: "chunked" | "s3_multipart";
  /** s3_multipart 時のみ。S3 multipart の UploadId。クライアントが保持し complete に渡す。 */
  s3_upload_id?: string | null;
  /** s3_multipart 時のみ。サーバが確定したオブジェクトキー。 */
  storage_key?: string | null;
  /** s3_multipart 時のみ。1 パートのバイト数（UPLOAD_PART_BYTES）。 */
  part_size?: number | null;
}

export interface ChunkResponse {
  upload_id: string;
  index: number;
  received_bytes: number;
  total_received_bytes: number;
}

export interface UploadCompleteResponse {
  video_id: string;
}

// --------------------------------------------------------------------------
// Jobs
// --------------------------------------------------------------------------
export interface JobCreateResponse {
  job_id: string;
}

export interface Job {
  id: string;
  video_id: string;
  status: JobStatus;
  progress_pct: number;
  stage_detail?: string | null;
  error?: string | null;
  created_at: string;
  updated_at: string;
  /** 完了時に API が付与し得る（任意）。無ければマニュアル一覧から解決。 */
  manual_id?: string | null;
}

/** 失敗ジョブの詳細（要約 + 完全な診断レポート）。 */
export interface JobError {
  job_id: string;
  status: string;
  /** 一行要約（ステージ・例外・ヒント）。JobOut.error と同じ。 */
  error?: string | null;
  /** 完全なレポート全文（ステージ・トレースバック・文脈）。コピー用。 */
  report?: string | null;
}

// --------------------------------------------------------------------------
// Manual（ネスト読み取りモデル）
// --------------------------------------------------------------------------
export type AnnotationKind = "marker" | "danger" | "mask";
export type AnnotationSource = "ocr" | "llm";

export interface Annotation {
  id: string;
  marker_no?: number | null;
  target_label?: string | null;
  x?: number | null;
  y?: number | null;
  bbox_x1?: number | null;
  bbox_y1?: number | null;
  bbox_x2?: number | null;
  bbox_y2?: number | null;
  source?: AnnotationSource | null;
  kind: AnnotationKind;
  verified: boolean;
}

export interface Frame {
  id: string;
  timestamp_sec: number;
  storage_key_raw: string;
  storage_key_annotated?: string | null;
  sharpness_score?: number | null;
  width?: number | null;
  height?: number | null;
  /** ストレージ解決済み URL（API がシリアライズ時に付与）。 */
  raw_url?: string | null;
  annotated_url?: string | null;
  annotations: Annotation[];
}

export interface Step {
  id: string;
  order_idx: number;
  step_no?: string | null;
  title: string;
  description_md?: string | null;
  timestamp_sec?: number | null;
  youtube_url?: string | null;
  is_critical: boolean;
  safety_warning?: string | null;
  op_box_md?: string | null;
  frames: Frame[];
}

/** セクション種別（db: manual_sections.kind）。 */
export type SectionKind =
  | "safety"
  | "overview"
  | "tools"
  | "environment"
  | "keypoints"
  | "steps"
  | "ng"
  | "quality"
  | "troubleshooting"
  | "glossary";

export interface Section {
  id: string;
  order_idx: number;
  kind?: SectionKind | string | null;
  title: string;
  body_md?: string | null;
  steps: Step[];
}

export interface GlossaryTerm {
  id: string;
  term: string;
  definition: string;
}

/** 元動画のストリーミング情報（GET /api/manuals/{id}/video）。 */
export interface ManualVideo {
  /** 相対（"/api/media/..."）または絶対（https presigned）。range/seek 対応。 */
  url: string;
  content_type: string | null;
  duration_sec: number | null;
  width: number | null;
  height: number | null;
}

export interface Manual {
  id: string;
  job_id: string;
  title: string;
  doc_number?: string | null;
  manual_type: string;
  language: string;
  version: string;
  created_at: string;
  sections: Section[];
  glossary: GlossaryTerm[];
  // ---- プラットフォーム化（古い API では無い → 既定値で扱う）----
  status?: ManualStatus;
  status_label?: string;
  revision?: number;
  reviewed_revision?: number | null;
  folder_site?: string | null;
  folder_process?: string | null;
  tags?: string[] | null;
  worker_name?: string | null;
  updated_at?: string | null;
  has_tenant?: boolean;
  can_edit?: boolean;
  /** video＝動画から作成 / document＝文書（PDF・Word・Excel・PowerPoint）から作成 */
  source_kind?: SourceKind;
}

export type SourceKind = "video" | "document";

export type ManualStatus = "draft" | "reviewed" | "published";

// --------------------------------------------------------------------------
// Captions（字幕）— GET /api/manuals/{id}/captions
// --------------------------------------------------------------------------
/** 動画字幕の 1 セグメント（[start, end] 秒で text を表示）。 */
export interface Caption {
  start: number;
  end: number;
  text: string;
}

export interface CaptionsResponse {
  /** 空配列なら字幕 UI は表示しない。 */
  segments: Caption[];
}

// --------------------------------------------------------------------------
// Quiz（理解度チェック）— GET /api/manuals/{id}/quiz
// --------------------------------------------------------------------------
export interface QuizQuestion {
  question: string;
  choices: string[];
  /** choices 配列中の正解インデックス。 */
  answer_index: number;
  explanation: string;
}

export interface QuizResponse {
  /** 空配列なら理解度チェックは表示しない。 */
  questions: QuizQuestion[];
}

// --------------------------------------------------------------------------
// WorkAnalysis（作業時間・コスト分析 + AI時短提案）
//   GET /api/manuals/{id}/analysis
// --------------------------------------------------------------------------
/** 1手順の実測時間・コスト（動画タイムスタンプから決定的に計算）。 */
/** 抜けていそうな工程の知らせ。GET /api/manuals/{id}/gaps */
export interface ManualGap {
  id: string;
  after_step_no: string | null;
  after_title: string | null;
  before_step_no: string | null;
  before_title: string | null;
  missing: string;
  why: string;
  is_safety: boolean;
  resolved: boolean;
}

export interface WorkAnalysisStep {
  step_no: string | null;
  title: string;
  start_sec: number | null;
  duration_sec: number | null;
  share_pct: number | null;
  /** サーバ既定時給での目安。画面では時給入力から再計算する。 */
  cost_jpy: number | null;
  is_critical: boolean;
  is_bottleneck: boolean;
}

/** AI改善提案1件。kind=speed（ECRS時短）/ quality（品質アップ）。 */
export interface WorkAnalysisSuggestion {
  kind: "speed" | "quality" | string;
  kind_ja: string;
  target_step_no: string | null;
  category: string;
  category_ja: string;
  title: string;
  proposal: string;
  /** speedのみ有効（qualityは常に0）。 */
  expected_savings_sec: number;
  /** qualityのみ: どんなミス・不良が減るか。 */
  expected_effect: string | null;
  difficulty: "low" | "medium" | "high" | string;
  difficulty_ja: string;
  rationale: string;
  caution: string | null;
}

export interface WorkAnalysis {
  version: number;
  total_cycle_sec: number | null;
  hourly_rate_jpy: number;
  total_cost_jpy: number | null;
  steps: WorkAnalysisStep[];
  suggestions: WorkAnalysisSuggestion[];
  /** ok / empty（生成失敗） / llm_unavailable（AI未接続） / not_allowed（AI を使えない人。提案なし） / null（旧データ）。 */
  suggestions_status: string | null;
  expected_savings_sec_total: number;
  expected_cycle_after_sec: number | null;
  expected_savings_cost_jpy: number | null;
  generated_by: string | null;
}

// --------------------------------------------------------------------------
// Translation（多言語）— GET /api/manuals/{id}/translate?lang=<code>
// --------------------------------------------------------------------------
/** 対応言語コード（日本語＋20言語。lib/languages.ts と api/app/languages.py と同じ）。ja は原文（翻訳しない）。 */
export type TranslationLang =
  | "ja"
  | "en"
  | "zh"
  | "zh-tw"
  | "ko"
  | "vi"
  | "pt"
  | "es"
  | "id"
  | "th"
  | "tl"
  | "ne"
  | "my"
  | "km"
  | "si"
  | "mn"
  | "bn"
  | "hi"
  | "uz"
  | "fr"
  | "ru";

/** 翻訳されたステップ（テキストのみ。番号・タイムスタンプ・画像は原文を維持）。 */
export interface TranslatedStep {
  step_no: string | null;
  title: string;
  description_md: string | null;
  op_box_md: string | null;
  safety_warning: string | null;
}

export interface TranslatedSection {
  title: string;
  body_md: string | null;
  steps: TranslatedStep[];
}

/** マニュアルの翻訳結果（表示テキストの差し替え用）。 */
export interface ManualTranslation {
  lang: string;
  title: string;
  sections: TranslatedSection[];
  glossary: { term: string; definition: string }[];
  /** 翻訳したときの日本語の版と今の版。stale=true なら「日本語が変わったので翻訳し直し」。 */
  source_revision?: number;
  current_revision?: number;
  stale?: boolean;
}

// --------------------------------------------------------------------------
// 一覧・横断検索・フォルダ/タグ・ログイン・対話で直す
// --------------------------------------------------------------------------
export interface SearchHit {
  kind?: string | null;
  text: string;
  step_id?: string | null;
  step_no?: string | null;
  t?: number | null;
}

export interface ManualSummary {
  id: string;
  title: string;
  status: ManualStatus;
  status_label: string;
  revision: number;
  version: string;
  folder_site?: string | null;
  folder_process?: string | null;
  tags: string[];
  worker_name?: string | null;
  step_count: number;
  critical_count: number;
  created_at: string;
  updated_at?: string | null;
  thumbnail_url?: string | null;
  hits: SearchHit[];
  /** 文書から作ったマニュアルは "document"（古い API では無い → 動画扱い） */
  source_kind?: SourceKind;
}

export interface ManualList {
  items: ManualSummary[];
  total: number;
  query?: string | null;
  normalized_query?: string | null;
  /** 予備モード（API が古く /api/manuals が無い。画面側で一覧・検索した）。 */
  fallback?: boolean;
}

export interface FolderNode {
  site: string;
  count: number;
  processes: { name: string; count: number }[];
}

export interface Facets {
  folders: FolderNode[];
  tags: { name: string; count: number }[];
  workers: { name: string; count: number }[];
  statuses: { status: ManualStatus; label: string; count: number }[];
}

export interface ManualMetaPatch {
  title?: string;
  folder_site?: string | null;
  folder_process?: string | null;
  tags?: string[];
  worker_name?: string | null;
}

export interface Me {
  user_id: string;
  display_name: string;
  email: string;
  role: "admin" | "editor" | "reviewer" | "viewer";
  role_label: string;
  tenant_id: string;
  tenant_name: string;
  /** 手元モード（TSUGITE_LOCAL_MODE=1）で動いているか（。古い api には無い） */
  local_mode?: boolean;
}

export interface Revision {
  revision: number;
  note?: string | null;
  author_name?: string | null;
  created_at: string;
}

export interface FieldDiff {
  field: string;
  label: string;
  before: unknown;
  after: unknown;
}

export interface EditProposal {
  id: string;
  manual_id: string;
  target_kind: string;
  target_id?: string | null;
  target_label?: string | null;
  instruction: string;
  explanation?: string | null;
  diffs: FieldDiff[];
  base_revision: number;
  status: "proposed" | "applied" | "rejected";
  applied_revision?: number | null;
  source: "ai" | "manual";
  stale: boolean;
  created_at: string;
}

/** ステップ編集の PATCH ペイロード（全フィールド任意）。 */
export interface StepPatch {
  title?: string;
  description_md?: string | null;
  is_critical?: boolean;
  order_idx?: number;
  /** セクションをまたぐ並べ替えの移り先。 */
  section_id?: string;
  safety_warning?: string | null;
  op_box_md?: string | null;
  /** あとで撮った動画の URL（空文字で外す）と、その中の秒 */
  youtube_url?: string | null;
  timestamp_sec?: number | null;
}

// --------------------------------------------------------------------------
// 物流ABC 見積もりエンジン（/api/ops/*）— api/app/schemas.py を写経
// --------------------------------------------------------------------------
export type Strain = "light" | "normal" | "heavy" | "cold";
export type CostKind = "labor" | "space" | "equipment" | "material" | "overhead";
export type AllocBasis =
  | "time" | "area" | "runtime" | "usage" | "headcount" | "revenue";

export interface Center {
  id: string;
  name: string;
  hourly_rate_jpy: number;
  created_at: string;
  /** W1: サンプル投入で作った架空センターの版（通常のセンターは null）。 */
  demo_seed_version?: string | null;
  /** W1: サンプルセンターか（画面に「架空のサンプル」と出す）。 */
  is_demo?: boolean;
}

/** W1: POST /api/ops/demo-seed の結果。 */
export interface DemoSeedResult {
  center: Center;
  created: boolean;
  seed_version: string;
  counts: Record<string, number>;
}

/** W1: GET /api/ops/centers/{cid}/readiness（各機能で使うデータの件数）。 */
export interface Readiness {
  center_id: string;
  is_demo: boolean;
  activities: number;
  cost_pools: number;
  locations: number;
  quotes: number;
  wms_imports: number;
  shipments: number;
  shipment_lines: number;
  ship_days: number;
  ship_weeks: number;
  first_ship_date: string | null;
  last_ship_date: string | null;
  /** ありえない出荷日（9999/12/31・1900/1/1 など）で数えなかった日数（TP-BH5-01） */
  ignored_ship_dates?: number;
  revenue_days: number;
  /** W2 需要予測 */
  forecast_params: number;
  inventory_snapshots: number;
  promo_events: number;
  /** W9 品目マスタ（容積・危険物区分） */
  item_masters: number;
}

/**
 * 修正 O3: 保存済みの数が壊れた値（無限大など）のとき、API はその項目を null にして知らせる。
 * non_finite_fields は項目名（見積の明細は "lines[0].amount_jpy"）、non_finite_warning は画面に出す文。
 */
export interface NonFiniteFlags {
  non_finite?: boolean;
  non_finite_fields?: string[];
  non_finite_warning?: string | null;
}

export interface Activity extends NonFiniteFlags {
  id: string;
  center_id: string;
  code: string | null;
  name: string;
  uom: string;
  strain: string;
  net_sec: number | null;
  allowance_pct: number | null;
  std_sec: number | null;
  material_cost_jpy: number | null;
  source_manual_id: string | null;
  sample_n: number | null;
  cv: number | null;
  /** W5: 費目を振り分けるための数値（未入力は null）。 */
  drivers: ActivityDrivers | null;
  /** W6: 実測の秒の配列・レイティング係数・必要観測数・観測日時（実測なしは null）。 */
  observations?: number[] | null;
  rating?: number | null;
  required_n?: number | null;
  observed_at?: string | null;
  /** W6: 余裕率が目安（16〜30%）の外なら注意の文。 */
  allowance_warning?: string | null;
  /** 修正 O2: 既存 DB に同じコードの作業が残っているとき true（自動では直さない）。 */
  code_duplicate?: boolean;
  /** 修正 O2: そのときの警告文（「コード重複：…」）。 */
  code_warning?: string | null;
  created_at: string;
}

/** W6: PATCH /api/ops/centers/{cid} */
export interface CenterPatch {
  name?: string;
  hourly_rate_jpy?: number;
}

/** W6: POST /api/ops/activities/{aid}/observations の入力。 */
export interface ObservationInput {
  samples_sec: number[];
  rating?: number;
  allowance_pct?: number | null;
  rel_precision?: number;
  apply?: boolean;
}

/** W6: 実測の計算結果。apply=true のとき activity に更新後の作業。 */
export interface ObservationResult {
  activity: Activity | null;
  net_sec: number;
  mean_sec: number;
  stdev_sec: number;
  cv: number;
  sample_n: number;
  required_n: number;
  sufficient: boolean;
  allowance_pct: number;
  std_sec: number;
  warnings: string[];
}

/** W5: 作業ごとの振り分けの数値（すべて任意・月あたり）。 */
export interface ActivityDrivers {
  area_m2?: number | null;
  runtime_h?: number | null;
  usage?: number | null;
  headcount?: number | null;
  revenue_jpy?: number | null;
  monthly_volume?: number | null;
}

/** W5: 作業の部分更新（drivers は丸ごと置き換え。null で全部消す）。 */
export interface ActivityPatch {
  name?: string;
  code?: string | null;
  uom?: string;
  strain?: Strain;
  net_sec?: number;
  allowance_pct?: number;
  std_sec?: number;
  material_cost_jpy?: number;
  drivers?: ActivityDrivers | null;
  /** TP-BH8-01: ほかの作業が使っているコードに変えるとき true で付け替える（false なら 409）。 */
  replace_code?: boolean;
}

export interface ActivityCreate {
  name: string;
  code?: string | null;
  uom?: string;
  strain?: Strain;
  net_sec?: number;
  allowance_pct?: number | null;
  std_sec?: number | null;
  material_cost_jpy?: number;
  drivers?: ActivityDrivers | null;
}

/** 費目。保存済みの金額が壊れた値（無限大など）なら amount_jpy は null で non_finite が付く（TP-BH9-07）。 */
export interface CostPool extends NonFiniteFlags {
  id: string;
  center_id: string;
  kind: string;
  name: string;
  amount_jpy: number | null;
  period: string | null;
  alloc_basis: string;
  created_at: string;
}

/** W5: 費目の期間（画面で選ばせる値。API は自由文字列も受ける）。 */
export type CostPeriod = "monthly" | "annual" | "weekly" | "daily";

/** W5: 費目の部分更新。送った項目だけ変わる。 */
export interface CostPoolPatch {
  kind?: CostKind;
  name?: string;
  amount_jpy?: number;
  period?: string | null;
  alloc_basis?: AllocBasis;
}

/** W5: 費目の振り分け方。labor=人件費 / time=時間単価に上乗せ / driver=作業へ直接 / fallback_time=代わりに時間で。 */
export type AllocMethod = "labor" | "time" | "driver" | "fallback_time";

export interface AllocationShare {
  activity_id: string | null;
  code: string | null;
  name: string;
  driver_value: number | null;
  share: number | null;
  monthly_jpy: number | null;
  per_occurrence_jpy: number;
}

export interface PoolAllocation {
  pool_id: string | null;
  pool_name: string;
  kind: string;
  basis: string;
  basis_label: string;
  monthly_jpy: number;
  method: AllocMethod;
  note: string | null;
  shares: AllocationShare[];
}

export interface ActivityCost extends NonFiniteFlags {
  activity_id: string;
  code: string | null;
  name: string;
  std_sec: number | null;
  monthly_volume: number | null;
  time_cost_jpy: number | null;
  surcharge_jpy: number | null;
  material_jpy: number | null;
  unit_cost_jpy: number | null;
  /** M1: 作業へ直接振り分けた費目を、月100回未満の回数で割っている（単価が高く出る）。 */
  low_volume?: boolean;
}

export interface ChargeRate {
  hourly_rate_jpy: number;
  labor_rate_jpy: number;
  /** 全間接費 ÷ 人件費（月額）。 */
  overhead_ratio: number;
  /** 時間単価（時給 ×（1＋時間上乗せ率））。 */
  full_rate_jpy: number;
  labor_pool_jpy: number;
  indirect_pool_jpy: number;
  /** W5: 作業時間で配賦する間接費 ÷ 人件費。 */
  time_overhead_ratio: number;
  allocations: PoolAllocation[];
  per_activity: ActivityCost[];
  notes: string[];
}

export interface PackMix {
  pallet: number;
  case: number;
  piece: number;
}

export interface QuoteRequest {
  customer?: string | null;
  pack_mix: PackMix;
  split_unit: number;
  wrap: boolean;
  insert_count: number;
  inspect: "all" | "sample" | "none";
  pack: boolean;
  monthly_qty: number;
  storage_units: number;
  storage_unit_price_jpy: number;
  shipping_jpy_per_unit: number;
  sga_pct: number;
  margin_pct: number;
  cargo_value_per_unit_jpy?: number | null;
}

export interface QuoteLine extends NonFiniteFlags {
  activity_id: string | null;
  code: string | null;
  label: string;
  occurrences: number | null;
  unit_rate_jpy: number | null;
  planned_sec: number | null;
  amount_jpy: number | null;
  /** 見積を作ったときの1回の標準時間（秒）。列を足す前の明細は null（TP-BH20-04）。 */
  std_sec?: number | null;
}

export interface Quote extends NonFiniteFlags {
  id: string | null;
  center_id: string;
  customer: string | null;
  per_unit_cost_jpy: number | null;
  per_unit_price_jpy: number | null;
  total_jpy: number | null;
  monthly_qty: number | null;
  margin_pct: number | null;
  sga_pct: number | null;
  work_cost_per_unit_jpy: number | null;
  storage_per_unit_jpy: number | null;
  shipping_per_unit_jpy: number | null;
  cost_ratio: number | null;
  cost_ratio_ok: boolean | null;
  /** W4: 物流費率の3区分（目安 3〜8%）。貨物単価が未入力なら null。 */
  cost_ratio_band: CostRatioBand | null;
  lines: QuoteLine[];
  missing_codes: string[];
  created_at: string | null;
  /** M1: 作成時の注意（基準の回数が少なく単価が高く出ている等）。取得・一覧では空。 */
  notes?: string[];
}

// --------------------------------------------------------------------------
// W4 見積内訳書（routers/ops_quotes.py）
// --------------------------------------------------------------------------
export type CostRatioBand = "low" | "ok" | "high";

export interface QuoteConditions {
  pallet: number;
  case: number;
  piece: number;
  split_unit: number;
  wrap: boolean;
  insert_count: number;
  inspect: string;
  pack: boolean;
  storage_units: number;
  storage_unit_price_jpy: number;
  shipping_jpy_per_unit: number;
  cargo_value_per_unit_jpy: number | null;
}

export interface QuoteDocumentLine {
  line_no: number;
  code: string | null;
  label: string;
  occurrences_per_unit: number;
  std_sec: number;
  unit_rate_jpy: number;
  amount_per_unit_jpy: number;
  monthly_occurrences: number;
  monthly_amount_jpy: number;
}

/** 内訳書の作業1行の表示値（行の合計が小計と一致するよう API が端数を配った値）。 */
export interface QuoteShownLine {
  line_no: number;
  /** 1個あたり金額（銭まで） */
  amount_per_unit_jpy: number;
  /** 月の金額（円まで） */
  monthly_amount_jpy: number;
}

/** 内訳書の合計表の表示値（作業＋保管＋配送＝原価、原価＋販管費＋利益＝見積単価）。 */
export interface QuoteShown {
  work: number;
  storage: number;
  shipping: number;
  cost: number;
  sga: number;
  margin: number;
  price: number;
  /** 月の総額（円まで）＝ 表示の見積単価 × 月の出荷数。検算して合う値（TP-BH7-06） */
  total: number;
  lines: QuoteShownLine[];
}

export interface QuoteDocument {
  quote: Quote;
  quote_no: string;
  /** 作成日 "2026/10/26"（見積番号と同じ日本時間の日付） */
  quote_date: string;
  center_name: string;
  customer: string | null;
  conditions: QuoteConditions;
  lines: QuoteDocumentLine[];
  monthly_qty: number;
  work_cost_per_unit_jpy: number;
  storage_per_unit_jpy: number;
  shipping_per_unit_jpy: number;
  per_unit_cost_jpy: number;
  sga_pct: number;
  margin_pct: number;
  sga_amount_per_unit_jpy: number;
  margin_amount_per_unit_jpy: number;
  per_unit_price_jpy: number;
  total_jpy: number;
  monthly_storage_jpy: number;
  monthly_shipping_jpy: number;
  /** 作業の月額小計（表示行の月の金額の合計） */
  monthly_work_jpy: number;
  shown: QuoteShown;
  cost_ratio: number | null;
  cost_ratio_band: CostRatioBand | null;
  cost_ratio_message: string;
  notes: string[];
}

// --------------------------------------------------------------------------
// ④ WMS連携（AI柔軟マッピング）
// --------------------------------------------------------------------------
export interface WmsSummaryDate {
  date: string;
  qty: number;
  sec: number;
  cost: number;
}
export interface WmsSummaryActivity {
  code: string;
  label: string;
  occurrences: number;
  sec: number;
  cost: number;
}
export interface WmsSummary {
  total_qty: number;
  total_sec: number;
  total_hours: number;
  total_cost_jpy: number;
  by_date: WmsSummaryDate[];
  by_activity: WmsSummaryActivity[];
  missing_codes: string[];
  /** TP-BH10-07: 標準時間・資材費が壊れた値のため原価に入れなかった作業コード */
  broken_codes?: string[];
}
export interface AbcRow {
  item_code: string;
  item_name: string | null;
  qty: number;
  share: number;
  cum_share: number;
  rank: string;
}
/** W8: センター横断 ABC の基準（qty=出荷数 / lines=出荷回数＝行数）。 */
export type AbcBasis = "qty" | "lines";
export type AbcRank = "A" | "B" | "C";
export interface AbcCenterRow {
  item_code: string;
  item_name: string | null;
  qty: number;
  /** 出荷回数（出荷明細の行数） */
  lines: number;
  share: number;
  cum_share: number;
  rank: string;
  rank_qty: string;
  rank_lines: string;
}
export interface AbcSummary {
  rank: string;
  items: number;
  item_ratio: number;
  share: number;
}
export interface AbcCenter {
  center_id: string;
  basis: AbcBasis;
  a_cut: number;
  b_cut: number;
  date_from: string | null;
  date_to: string | null;
  first_date: string | null;
  last_date: string | null;
  rows: AbcCenterRow[];
  summary: AbcSummary[];
  /** 横=品目の累積割合、縦=累積構成比 */
  pareto: { x: number; y: number }[];
  /** {数量ランク: {回数ランク: 品目数}} */
  cross: Record<string, Record<string, number>>;
  /** 構成比の母数（品目ごとに0未満を0にした合計。TP-BH17-09） */
  total_qty: number;
  /** 返品・訂正のマイナスを引いた差し引き（古い API では無い） */
  net_qty?: number;
  total_lines: number;
  item_count: number;
  excluded_duplicate_imports: number;
  /** ありえない出荷日を期間から外した、などの知らせ（古い API では無い） */
  warnings?: string[];
}
export interface WmsImport {
  id: string;
  center_id: string;
  filename: string | null;
  encoding: string | null;
  delimiter: string | null;
  row_count: number;
  status: string;
  mapped_by: string | null;
  mapping: Record<string, string | null>;
  summary: WmsSummary | null;
  abc: AbcRow[];
  preview: Record<string, unknown>[];
  created_at: string | null;
  /** W7: 取込ファイルの SHA-256（旧取込は null） */
  file_sha256?: string | null;
  /** W7: 同じファイルを承知で取り込んだ記録（集計には入れない） */
  is_duplicate?: boolean;
  /** 数量が読めない・大きすぎて保存しなかった行（line はファイルの行番号。先頭50件。TP-BH9-06・BH10-03） */
  skipped?: { line: number; reason: string }[];
  /** TP-BH10-08: 保存しなかった行の総数（skipped は先頭だけ） */
  skipped_count?: number;
  /** TP-BH10-07: 壊れた値の作業・集計の知らせ */
  warnings?: string[];
}

// --------------------------------------------------------------------------
// ⑤ ロケーション最適化（スロッティング）
// --------------------------------------------------------------------------
export type StorageType = "pallet" | "case" | "piece";
export interface Location extends NonFiniteFlags {
  id: string;
  center_id: string;
  code: string;
  zone: string | null;
  aisle: string | null;
  bay: string | null;
  level: number | null;
  position: number | null;
  storage_type: string;
  io_distance: number | null;
  capacity: number;
  hazard_flags: string | null;
  x: number | null;
  y: number | null;
  created_at: string;
}
export interface Placement {
  item_code: string;
  item_name: string | null;
  rank: string;
  frequency: number;
  location_id: string | null;
  location_code: string;
  io_distance: number;
}
export interface SlottingMove {
  item_code: string;
  item_name: string | null;
  from_io: number;
  to_io: number;
  to_location: string;
  saved_sec: number;
  saved_cost_jpy: number;
  net_benefit_jpy: number;
  recommend: boolean;
  /** 入れ替えでつながる移し替えの組の品目数（どかす品目も同じ組。TP-BH7-09） */
  group_size: number;
  /** 組の差し引きの得（どかす品目の損・全員分の移し替え費用を引いた値） */
  group_net_benefit_jpy: number | null;
  /** 移す先の棚が、動かない品目で埋まっている */
  blocked: boolean;
}
export interface SlottingUnplaced {
  item_code: string;
  item_name: string | null;
  rank: string;
  /** 置く棚の種類（その種類の棚が足りずに置けなかったとき） */
  storage_type?: string | null;
  /** 置けなかった理由（区分が合う棚がない・棚が足りない。TP-BH15-11） */
  reason?: string | null;
}
export interface SlottingUnmatched {
  item_code: string;
  location_code: string;
}
export type FrequencyBasis = "qty" | "lines";
export interface Slotting {
  placements: Placement[];
  unplaced: SlottingUnplaced[];
  travel_baseline: number;
  travel_optimized: number;
  reduction_pct: number;
  moves: SlottingMove[];
  recommended_moves: SlottingMove[];
  location_count: number;
  item_count: number;
  /** W9: 現配置の出どころ（request=画面で指定 / wms=出荷データの棚番 / none=なし） */
  current_source: "request" | "wms" | "none";
  current_matched: number;
  current_unmatched: SlottingUnmatched[];
  current_unmatched_count: number;
  current_missing: number;
  travel_current: number | null;
  travel_naive: number;
  baseline_source: "current" | "naive";
  volume_source: "master" | "default";
  volume_items: number;
  period_days: number;
  /** ありえない出荷日を日数から外したときの知らせ（TP-BH5-11） */
  warnings?: string[];
  params: Record<string, unknown>;
}
/** W9: POST /slotting の条件。 */
export interface SlottingRequest {
  current?: Record<string, number>;
  auto_current?: boolean;
  frequency_basis?: FrequencyBasis;
  date_from?: string | null;
  date_to?: string | null;
  sec_per_distance?: number;
  move_cost_jpy?: number;
  horizon_days?: number;
}
/** W9: 品目マスタ（出荷実績のある品目＋登録済み）。 */
export interface ItemMaster {
  item_code: string;
  item_name: string | null;
  unit_volume: number | null;
  hazard_flags: string | null;
  registered: boolean;
  lines: number;
  qty: number;
  updated_at: string | null;
}
export interface ItemMasterIn {
  item_code: string;
  item_name?: string | null;
  unit_volume?: number | null;
  hazard_flags?: string | null;
}
export interface ItemMasterUpload {
  rows_read: number;
  upserted: number;
  skipped: number;
  skipped_rows: { line: number; reason: string }[];
  encoding: string | null;
  mapping: Record<string, string | null>;
}

// --------------------------------------------------------------------------
// ⑧ 配送ルート / ⑨ ダッシュボード / ⑤⑦ フロア・ヒートマップ
// --------------------------------------------------------------------------
export interface RouteStop {
  name: string;
  lat: number;
  lng: number;
}
export interface RouteVehicle {
  stops: RouteStop[];
  order_index: number[];
  distance_km: number;
  drive_min: number;
  service_min: number;
  time_min: number;
  stop_count: number;
}
export interface RouteResult {
  routes: RouteVehicle[];
  total_distance_km: number;
  total_time_min: number;
  stop_count: number;
  vehicles: number;
  distance_source: string; // "google"（実道路）| "haversine"（直線）
}
export type DashboardMetric = "cost_per_unit_jpy" | "productivity" | "cost_ratio";
/** W7: 1日・1指標の外れ（平均±kσ、または倍率判定）。 */
export interface DashboardAnomaly {
  metric: DashboardMetric;
  label: string;
  direction: "high" | "low";
  value: number;
  mean: number;
  sd: number;
  z: number | null;
  threshold: number;
  /** true=悪い向き（赤）、false=良い向き（緑） */
  bad: boolean;
  rule: "sigma" | "ratio";
}
/** W7: 指標ごとの平均・σ と ±kσ の帯（判定しないときは upper/lower が null）。 */
export interface DashboardStat {
  mean: number;
  sd: number;
  upper: number | null;
  lower: number | null;
  n: number;
}
export interface DashboardDay {
  date: string;
  qty: number;
  hours: number;
  cost_jpy: number;
  productivity: number;
  cost_per_unit_jpy: number;
  revenue_jpy: number | null;
  cost_ratio: number | null;
  anomaly: boolean;
  anomaly_reason: string | null;
  anomalies: DashboardAnomaly[];
}
export interface Dashboard {
  days: DashboardDay[];
  total_qty: number;
  total_cost_jpy: number;
  total_hours: number;
  total_revenue_jpy: number | null;
  /** 返品・訂正を引かない数量（平均単位原価・平均生産性の分母。TP-BH15-07・TP-BH16-02） */
  total_picked_qty?: number;
  avg_productivity: number;
  avg_cost_per_unit_jpy: number;
  avg_cost_ratio: number | null;
  anomaly_days: string[];
  /** 日付が読めない行の数（平均・ばらつきと外れの判定に入れていない） */
  undated_days?: number;
  /** ありえない出荷日（9999-12-31 など）。undated_days に数え、判定に入れていない（TP-BH14-04） */
  implausible_dates?: string[];
  stats: Partial<Record<DashboardMetric, DashboardStat>>;
  k_sigma: number;
  /** ±kσ で判定できる最小日数（有効日がこれ未満の指標は判定しない） */
  min_days: number;
  ratio: number | null;
  date_from: string | null;
  date_to: string | null;
  excluded_duplicate_imports: number;
  /** 計算から外したもの（壊れた値の売上など）の注記（TP-BH9-07） */
  warnings?: string[];
}
/** 売上の1日分。保存済みの金額が壊れた値なら amount_jpy は null で non_finite が付く（TP-BH9-07）。 */
export interface RevenueRow extends NonFiniteFlags {
  date: string;
  amount_jpy: number | null;
}
/** W7: 売上 CSV 取込の結果。 */
export interface RevenueUpload {
  rows_read: number;
  inserted: number;
  updated: number;
  skipped: { line: number; reason: string }[];
  duplicate_dates: string[];
  encoding: string | null;
  date_column: string | null;
  amount_column: string | null;
}
export interface FloorLayout {
  io_x: number | null;
  io_y: number | null;
  locations: Location[];
}
export interface HeatCell {
  location_id: string;
  code: string;
  x: number | null;
  y: number | null;
  io_distance: number;
  frequency: number;
  rank: string;
}
export type HeatmapMode = "optimized" | "current";
export interface Heatmap {
  cells: HeatCell[];
  max_frequency: number;
  /** W9: optimized=提案の置き方 / current=今の置き方（出荷データの棚番） */
  mode: HeatmapMode;
  io_x: number | null;
  io_y: number | null;
}

// --------------------------------------------------------------------------
// W2 段4 需要予測（api/app/schemas_forecast.py を写す）
// --------------------------------------------------------------------------
export type ServiceLevel = 90 | 95 | 98;
export type ForecastStatus = "danger" | "order" | "excess" | "ok" | "unknown";

export interface OnOrder {
  /** 今の予測開始週から何週後か（過ぎたものは0以下） */
  week_offset: number;
  qty: number;
  /** 入荷の週（月曜）。保存した時に API が付ける（TP-BH17-05）。古い行は null */
  arrival_week?: string | null;
}

export interface ForecastItemParamsIn {
  item_name?: string | null;
  on_hand: number | null;
  on_order: OnOrder[];
  lead_time_weeks: number;
  lot_size: number;
  unit_price_jpy: number | null;
  sec_per_unit: number | null;
}

export interface ForecastItem {
  item_code: string;
  item_name: string | null;
  uom: string | null;
  has_params: boolean;
  has_shipments: boolean;
  total_qty: number;
  last_ship_date: string | null;
  on_hand: number | null;
  on_hand_source: "params" | "inventory" | "none";
  params_on_hand: number | null;
  latest_inventory_date: string | null;
  latest_inventory_qty: number | null;
  on_order: OnOrder[];
  /** 入荷の週になった・過ぎた入荷予定（予測に入れていない） */
  on_order_past?: OnOrder[];
  lead_time_weeks: number;
  lot_size: number;
  unit_price_jpy: number | null;
  sec_per_unit: number | null;
  updated_at: string | null;
}

export interface InventoryImport {
  filename: string | null;
  encoding: string;
  rows_read: number;
  imported: number;
  inserted: number;
  updated: number;
  items: number;
  stockout_rows: number;
  date_from: string | null;
  date_to: string | null;
  mapping: Record<string, string | null>;
  skipped: number;
  skipped_rows: { row: number; reason: string }[];
}

export interface Promo {
  id: string;
  center_id: string;
  item_code: string | null;
  week_start: string;
  intensity: number;
  note: string | null;
  created_at: string | null;
  rounded_from: string | null;
}

export interface ForecastRunRequest {
  service_level?: ServiceLevel;
  horizon_weeks?: number;
  backtest_weeks?: number;
  date_from?: string | null;
  date_to?: string | null;
  item_codes?: string[] | null;
  max_items?: number;
}

/** 需要予測の改善率（FVA）で比べた相手（TP-BH10-06）。 */
export type FvaBaseline = "snaive" | "ma8" | "mixed";

export interface ForecastItemSummary {
  item_code: string;
  item_name: string | null;
  uom: string;
  abc_rank: string | null;
  pattern: string;
  pattern_label: string;
  method: string;
  method_label: string;
  wape: number | null;
  fva: number | null;
  /** TP-BH10-06: FVA で比べた相手（snaive＝前年の同じ週、ma8＝直近8週の平均）。 */
  fva_baseline?: FvaBaseline | null;
  next4_qty: number;
  on_hand: number | null;
  weeks_of_cover: number | null;
  stockout_week: string | null;
  reorder_point: number;
  safety_stock: number;
  order_qty: number;
  status: ForecastStatus;
  status_label: string;
  masked_weeks: number;
  capped_weeks: number;
  warnings: string[];
}

export interface ForecastRun {
  as_of_week: string;
  history_weeks: number;
  service_level: number;
  horizon_weeks: number;
  weeks: string[];
  items: ForecastItemSummary[];
  weekly_qty: number[];
  weekly_labor_hours: number[];
  weekly_person_days: number[];
  status_counts: Record<ForecastStatus, number>;
  weighted_wape: number | null;
  avg_fva: number | null;
  /** TP-BH10-06: avg_fva で比べた相手（品目で違えば mixed）。 */
  fva_baseline?: FvaBaseline | null;
  truncated_items: number;
  warnings: string[];
  /** TP-BH8-04: 予測期間のうちに欠品予測週がある品目数（欠品のおそれ＋発注準備のうち欠品予定あり）。 */
  stockout_items?: number;
}

export interface ForecastHistoryPoint {
  week: string;
  qty: number;
  used_value: number | null;
  masked: boolean;
  reason: string;
  promo: number;
  holiday: string;
}

export interface ForecastPoint {
  week: string;
  qty: number;
  lo80: number;
  hi80: number;
  promo: number;
  projected_stock: number | null;
  holiday: string;
}

export interface ForecastBacktest {
  method: string;
  label: string;
  /** 検証週の実績の合計がマイナス（返品が多い）品目は測れないので null（TP-BH12-12） */
  wape: number | null;
  bias: number | null;
}

export interface ForecastItemDetail extends ForecastItemSummary {
  as_of_week: string;
  service_level: number;
  history: ForecastHistoryPoint[];
  forecast: ForecastPoint[];
  backtest: ForecastBacktest[];
  backtest_available: boolean;
  backtest_window: { week: string; actual: number | null; predicted: number }[];
  params: ForecastItem;
  labor_hours: number[];
  sec_per_unit: number;
  adi: number | null;
  cv2: number;
  sigma: number;
  promo_coef: number;
  position: number;
  lead_time_weeks: number;
  lot_size: number;
}

export interface ForecastReport {
  center_name: string;
  client_name: string | null;
  as_of_week: string;
  service_level: number;
  is_demo: boolean;
  headline: string[];
  risks: ForecastItemSummary[];
  orders: ForecastItemSummary[];
  excess: ForecastItemSummary[];
  labor_plan: { week: string; qty: number; hours: number; person_days: number }[];
  accuracy: {
    weighted_wape: number | null;
    avg_fva: number | null;
    fva_baseline?: FvaBaseline | null;
    method_counts: Record<string, number>;
  };
  notes: string[];
  item_count: number;
  status_counts: Record<string, number>;
  /** 品目が多くてレポートから外した品目数（0 なら全品目。TP-BH6-04） */
  truncated_items?: number;
  warnings?: string[];
  /** TP-BH8-04: 13週のうちに欠品予測週がある品目数。 */
  stockout_items?: number;
}

// --------------------------------------------------------------------------
// 受講管理（段1・W3）— /api/learning/*（api/app/schemas_learning.py を写す）
// 認証なしの名簿方式。受講者リンクは /learn/{assignment_id}。
// --------------------------------------------------------------------------
export type AssignmentStatus = "completed" | "in_progress" | "not_started" | "overdue";
export type ReminderStyle = "line" | "mail";

export interface ManualOption {
  id: string;
  title: string;
  created_at: string;
  has_quiz: boolean;
  question_count: number;
}

export interface Learner {
  id: string;
  name: string;
  team: string | null;
  code: string | null;
  email: string | null;
  active: boolean;
  created_at: string;
  assigned: number;
  completed: number;
}

export interface LearnerInput {
  name: string;
  team?: string | null;
  code?: string | null;
  email?: string | null;
  active?: boolean;
}

export interface LearnerImport {
  filename: string | null;
  encoding: string;
  rows_read: number;
  created: number;
  updated: number;
  skipped: { row: number; reason: string }[];
  mapping: Record<string, string | null>;
  /** 班の列が無い など、取り込み方の知らせ（TP-BH5-13） */
  notes?: string[];
}

export interface LearningTeam {
  /** null = 班なし */
  team: string | null;
  label: string;
  learners: number;
}

export interface AssignRequest {
  manual_id: string;
  learner_ids?: string[];
  team?: string | null;
  all_active?: boolean;
  due_date?: string | null;
}

export interface AssignResult {
  created: number;
  already: number;
  assignment_ids: string[];
}

export interface LearningAssignment {
  id: string;
  manual_id: string;
  manual_title: string;
  learner_id: string;
  learner_name: string;
  team: string | null;
  code: string | null;
  active: boolean;
  due_date: string | null;
  assigned_at: string;
  viewed_at: string | null;
  completed_at: string | null;
  best_score: number | null;
  best_total: number | null;
  certificate_no: string | null;
  status: AssignmentStatus;
  has_quiz: boolean;
  /** /learn/{id}（画面の origin を前に付けて使う） */
  link: string;
}

export interface LearnerView {
  assignment_id: string;
  learner_name: string;
  team: string | null;
  manual_id: string;
  manual_title: string;
  due_date: string | null;
  status: AssignmentStatus;
  viewed_at: string | null;
  completed_at: string | null;
  has_quiz: boolean;
  question_count: number;
  best_score: number | null;
  best_total: number | null;
  certificate_no: string | null;
  pass_rate: number;
  notice: string;
}

/** 受講者用のクイズ（正解・解説は含まない）。 */
export interface LearnerQuizQuestion {
  question: string;
  choices: string[];
}

export interface QuizQuestionResult {
  correct: boolean;
  selected: number;
  answer_index: number;
  explanation: string;
}

export interface QuizResult {
  score: number;
  total: number;
  passed: boolean;
  pass_rate: number;
  results: QuizQuestionResult[];
  completed: boolean;
  certificate_no: string | null;
  best_score: number | null;
  best_total: number | null;
}

export interface LearningCertificate {
  assignment_id: string;
  learner_name: string;
  team: string | null;
  manual_title: string;
  completed_on: string | null;
  has_quiz: boolean;
  score: number | null;
  total: number | null;
  certificate_no: string;
}

export interface TeamSummary {
  team: string;
  assigned: number;
  completed: number;
  in_progress: number;
  not_started: number;
  overdue: number;
  /** 0〜1 */
  completion_rate: number;
  /** 0〜100（点数なしは null） */
  avg_score: number | null;
}

export interface ReminderDraftRequest {
  manual_id?: string | null;
  team?: string | null;
  overdue_only: boolean;
  style: ReminderStyle;
  base_url?: string | null;
}

export interface ReminderDraftItem {
  assignment_id: string;
  learner_name: string;
  team: string | null;
  manual_title: string;
  email: string | null;
  style: ReminderStyle;
  message: string;
  status: string;
  reused: boolean;
}

export interface ReminderDraftResult {
  drafts: ReminderDraftItem[];
  created: number;
  skipped_same_day: number;
  notice: string;
}

// --------------------------------------------------------------------------
// AI に質問（出典つき）— /api/qa/*
// --------------------------------------------------------------------------
export interface QaCitation {
  /** AI に渡した候補の番号（C1〜） */
  id: string;
  manual_id: string;
  manual_title: string;
  step_id?: string | null;
  step_no?: string | null;
  step_title?: string | null;
  /** 動画の秒（文書から作ったマニュアルは null） */
  t?: number | null;
  /** 飛び先（/manuals/{id}?t=秒#step-{id}） */
  url: string;
}

export type QaMode = "ai" | "search_only" | "not_found";

export interface QaUsage {
  used: number;
  limit: number;
  remaining: number;
}

export interface QaAnswer extends QaUsage {
  question: string;
  mode: QaMode;
  found: boolean;
  answer?: string | null;
  citations: QaCitation[];
  related: QaCitation[];
  message?: string | null;
  log_id: string;
}

export interface QaLogRow {
  id: string;
  question: string;
  answer?: string | null;
  found: boolean;
  mode: QaMode | "error";
  citations: QaCitation[];
  created_at: string;
}

// --------------------------------------------------------------------------
// 文書からマニュアル — /api/documents/import・/api/manuals/{id}/source
// --------------------------------------------------------------------------
export interface DocImportResponse {
  job_id: string;
  format: string;
  filename: string;
}

export interface SourcePage {
  no: number;
  label: string;
  image_url?: string | null;
  text?: string | null;
}

export interface SourceStepMark {
  step_id: string;
  pages: number[];
  needs_review: boolean;
  note?: string | null;
  /** 「要確認」を外した人（外していなければ null） */
  reviewed_by?: string | null;
}

export interface ManualSource {
  manual_id: string;
  source_kind: SourceKind;
  filename?: string | null;
  format?: string | null;
  /** ai＝AI で切り出し / rule＝AI を使わない決まりで切り出し */
  structured_by?: "ai" | "rule" | null;
  pages: SourcePage[];
  steps: SourceStepMark[];
  warnings: string[];
}

// --------------------------------------------------------------------------
// 検索の記録— GET /api/insights/search（管理者だけ・自分の会社の分だけ）
// --------------------------------------------------------------------------
export interface InsightRow {
  query: string;
  count: number;
  zero_count: number;
  last_at?: string | null;
}

export interface SearchInsights {
  days: number;
  search_total: number;
  search_zero_total: number;
  qa_not_found_total: number;
  top_queries: InsightRow[];
  zero_result_queries: InsightRow[];
  qa_not_found: InsightRow[];
}
