"""Pydantic v2 request/response models for the LogiManual API."""
from __future__ import annotations

import math
import uuid
from .utc_time import UtcDateTime
from typing import Annotated, Any, ClassVar, Dict, List, Literal, Optional

from pydantic import (
    AliasChoices, BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator,
)

from .engines.dashboard import REVENUE_MAX_JPY
from .text_clean import clean_code as _clean_code
from .engines.slotting import MAX_UNIT_VOLUME as _MAX_UNIT_VOLUME
from .engines.standard_time import allowance_warning as _allowance_warning

ORM = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------
# 修正 O3: 読み出し時の非有限値（inf・-inf・NaN）
# --------------------------------------------------------------------------
def _has_non_finite(v: Any) -> bool:
    """値（入れ子の dict・list も）に inf・-inf・NaN が入っているか。"""
    if isinstance(v, float):
        return not math.isfinite(v)
    if isinstance(v, dict):
        return any(_has_non_finite(x) for x in v.values())
    if isinstance(v, (list, tuple)):
        return any(_has_non_finite(x) for x in v)
    return False


class NonFiniteSafeOut(BaseModel):
    """修正 O3: 応答の数に inf・-inf・NaN があれば null にして、警告を付ける。

    O1・TP-BH6-07・TP-BH7-12 より前に保存された行には非有限値が残っていることがある。
    そのまま返すと JSON にできず一覧が毎回 500 になるため、読み出しで null に置き換え、
    ``non_finite``・``non_finite_fields``（項目名。明細は ``lines[0].amount_jpy``）・
    ``non_finite_warning``（日本語）を返す。DB の値は自動では直さない（正しい値は人が決める）。
    入れ子の NonFiniteSafeOut（見積の明細）は、その子の項目名も親にまとめる。
    """
    non_finite: bool = False
    non_finite_fields: List[str] = []
    non_finite_warning: Optional[str] = None

    _nf_labels: ClassVar[Dict[str, str]] = {}
    _nf_what: ClassVar[str] = "この行"
    _nf_fix: ClassVar[str] = "正しい値を入れ直してください。"

    @model_validator(mode="after")
    def _scrub_non_finite(self):  # noqa: ANN202
        # 応答の検証で dict から作り直されることがある（FastAPI の response_model）。そのときは
        # 値はもう null なので、前に付けた項目名を引き継ぐ。
        bad: List[str] = list(self.non_finite_fields)
        for name in type(self).model_fields:
            if name in ("non_finite", "non_finite_fields", "non_finite_warning"):
                continue
            v = getattr(self, name)
            if isinstance(v, NonFiniteSafeOut):
                bad += [f"{name}.{f}" for f in v.non_finite_fields]
            elif isinstance(v, list) and any(isinstance(x, NonFiniteSafeOut) for x in v):
                for i, x in enumerate(v):
                    if isinstance(x, NonFiniteSafeOut):
                        bad += [f"{name}[{i}].{f}" for f in x.non_finite_fields]
            elif _has_non_finite(v):
                self.__dict__[name] = None
                bad.append(name)
        bad = list(dict.fromkeys(bad))
        if not bad:
            return self
        self.__dict__["non_finite"] = True
        self.__dict__["non_finite_fields"] = bad
        self._after_non_finite(bad)
        labels: List[str] = []
        for f in bad:
            key = f.split("[")[0] + ("." + f.split(".", 1)[1] if "[" in f else "")
            label = self._nf_labels.get(key, self._nf_labels.get(f.split("[")[0].split(".")[0], f))
            if label not in labels:
                labels.append(label)
        self.__dict__["non_finite_warning"] = (
            f"数値の異常：{self._nf_what}の{'・'.join(labels)}が壊れた値（無限大など）で"
            f"保存されていたため、空欄で表示しています。{self._nf_fix}"
        )
        return self

    def _after_non_finite(self, bad: List[str]) -> None:
        """null にしたあとで、ほかの項目を合わせる（子クラスで上書き）。"""


# --------------------------------------------------------------------------
# Projects
# --------------------------------------------------------------------------
class ProjectCreate(BaseModel):
    name: str = Field(min_length=1)


class ProjectOut(BaseModel):
    model_config = ORM
    id: uuid.UUID
    name: str
    created_at: UtcDateTime


# --------------------------------------------------------------------------
# Uploads
# --------------------------------------------------------------------------
class UploadInitRequest(BaseModel):
    filename: str = Field(min_length=1)
    size_bytes: int = Field(ge=0)
    project_id: Optional[uuid.UUID] = None


class UploadInitResponse(BaseModel):
    upload_id: str
    video_id: uuid.UUID
    # "chunked" = local staged-chunk flow (default, unchanged).
    # "s3_multipart" = browser PUTs parts directly to S3/R2 via presigned URLs.
    mode: Literal["chunked", "s3_multipart"] = "chunked"
    s3_upload_id: Optional[str] = None
    storage_key: Optional[str] = None
    part_size: Optional[int] = None


class ChunkResponse(BaseModel):
    upload_id: str
    index: int
    received_bytes: int
    total_received_bytes: int


class PresignPartResponse(BaseModel):
    part_number: int
    url: str


class CompletedPart(BaseModel):
    part_number: int
    etag: str


class UploadCompleteRequest(BaseModel):
    s3_upload_id: Optional[str] = None
    parts: Optional[List[CompletedPart]] = None


class UploadCompleteResponse(BaseModel):
    video_id: uuid.UUID


# --------------------------------------------------------------------------
# Jobs
# --------------------------------------------------------------------------
class JobCreate(BaseModel):
    video_id: uuid.UUID
    youtube_url: Optional[str] = None
    manual_type: Literal["auto", "screen", "fieldwork"] = "auto"
    # アップロード時の入力（完成したマニュアルに引き継ぐ）
    title: Optional[str] = Field(default=None, max_length=200)
    folder_site: Optional[str] = Field(default=None, max_length=120)
    folder_process: Optional[str] = Field(default=None, max_length=120)
    tags: Optional[List[str]] = None
    worker_name: Optional[str] = Field(default=None, max_length=120)


class JobCreateResponse(BaseModel):
    job_id: uuid.UUID


class JobErrorOut(BaseModel):
    """Failure detail for a job: concise summary + full diagnostic report."""
    job_id: uuid.UUID
    status: str
    error: Optional[str] = None
    report: Optional[str] = None


class JobOut(BaseModel):
    model_config = ORM
    id: uuid.UUID
    video_id: uuid.UUID
    status: str
    progress_pct: int
    stage_detail: Optional[str] = None
    error: Optional[str] = None
    # Resolved from the manuals table (manuals.job_id) once the manual exists,
    # so the web can navigate to /manuals/{id} on completion.
    manual_id: Optional[uuid.UUID] = None
    created_at: UtcDateTime
    updated_at: UtcDateTime


# --------------------------------------------------------------------------
# Manuals (nested read model)
# --------------------------------------------------------------------------
class AnnotationOut(BaseModel):
    model_config = ORM
    id: uuid.UUID
    marker_no: Optional[int] = None
    target_label: Optional[str] = None
    x: Optional[int] = None
    y: Optional[int] = None
    bbox_x1: Optional[int] = None
    bbox_y1: Optional[int] = None
    bbox_x2: Optional[int] = None
    bbox_y2: Optional[int] = None
    source: Optional[str] = None
    kind: str
    verified: bool


class FrameOut(BaseModel):
    model_config = ORM
    id: uuid.UUID
    timestamp_sec: float
    storage_key_raw: str
    storage_key_annotated: Optional[str] = None
    sharpness_score: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    # URLs resolved via the storage backend at serialization time.
    raw_url: Optional[str] = None
    annotated_url: Optional[str] = None
    annotations: List[AnnotationOut] = []


class StepOut(BaseModel):
    model_config = ORM
    id: uuid.UUID
    order_idx: int
    step_no: Optional[str] = None
    title: str
    description_md: Optional[str] = None
    timestamp_sec: Optional[float] = None
    youtube_url: Optional[str] = None
    is_critical: bool
    safety_warning: Optional[str] = None
    op_box_md: Optional[str] = None
    frames: List[FrameOut] = []


class SectionOut(BaseModel):
    model_config = ORM
    id: uuid.UUID
    order_idx: int
    kind: Optional[str] = None
    title: str
    body_md: Optional[str] = None
    steps: List[StepOut] = []


class GlossaryTermOut(BaseModel):
    model_config = ORM
    id: uuid.UUID
    term: str
    definition: str


class ManualOut(BaseModel):
    model_config = ORM
    id: uuid.UUID
    job_id: uuid.UUID
    title: str
    doc_number: Optional[str] = None
    manual_type: str
    language: str
    version: str
    created_at: UtcDateTime
    sections: List[SectionOut] = []
    glossary: List[GlossaryTermOut] = []
    # ---- プラットフォーム化 ----
    status: str = "published"
    status_label: str = "公開"
    revision: int = 1
    reviewed_revision: Optional[int] = None
    folder_site: Optional[str] = None
    folder_process: Optional[str] = None
    tags: Optional[List[str]] = None  # 返すときは必ず list（_serialize_manual）
    worker_name: Optional[str] = None
    updated_at: Optional[UtcDateTime] = None
    has_tenant: bool = False
    can_edit: bool = True
    # video（動画から作成）/ document（文書から作成）
    source_kind: str = "video"


class ManualVideoOut(BaseModel):
    """Source-video playback info for the web viewer.

    ``url`` is the storage backend URL: a presigned GET URL for S3 (supports
    HTTP Range for <video> seeking) or the relative ``/api/media/{key}`` path
    for the local backend (the web client prepends its API base).
    """
    url: str
    content_type: Optional[str] = None
    duration_sec: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None


# --------------------------------------------------------------------------
# Captions / Quiz / Translation (storage-artifact-backed)
# --------------------------------------------------------------------------
class CaptionSegment(BaseModel):
    start: float
    end: float
    text: str


class CaptionsOut(BaseModel):
    segments: List[CaptionSegment] = []


class QuizQuestion(BaseModel):
    question: str
    choices: List[str]
    answer_index: int
    explanation: str = ""


class QuizOut(BaseModel):
    questions: List[QuizQuestion] = []


class AnalysisStepOut(BaseModel):
    """Per-step timing/cost measured from the source video."""

    step_no: Optional[str] = None
    title: str = ""
    start_sec: Optional[float] = None
    duration_sec: Optional[float] = None
    share_pct: Optional[float] = None
    cost_jpy: Optional[int] = None
    is_critical: bool = False
    is_bottleneck: bool = False


class AnalysisSuggestionOut(BaseModel):
    """One AI improvement suggestion — speed (ECRS 時短) or quality (品質)."""

    kind: str = "speed"
    kind_ja: str = "時短"
    target_step_no: Optional[str] = None
    category: str = "simplify"
    category_ja: str = ""
    title: str
    proposal: str = ""
    expected_savings_sec: float = 0
    expected_effect: Optional[str] = None
    difficulty: str = "medium"
    difficulty_ja: str = ""
    rationale: str = ""
    caution: Optional[str] = None


class GapOut(BaseModel):
    """抜けていそうな工程の知らせ1件（gaps.json）。"""

    id: str
    after_step_no: Optional[str] = None
    after_title: Optional[str] = None
    before_step_no: Optional[str] = None
    before_title: Optional[str] = None
    missing: str
    why: str = ""
    is_safety: bool = False
    resolved: bool = False


class GapsOut(BaseModel):
    items: List[GapOut] = []


class GapPatch(BaseModel):
    resolved: bool


class AnalysisOut(BaseModel):
    """Work time/cost analysis + AI kaizen suggestions (work_analysis.json)."""

    version: int = 1
    total_cycle_sec: Optional[float] = None
    hourly_rate_jpy: int = 1200
    total_cost_jpy: Optional[int] = None
    steps: List[AnalysisStepOut] = []
    suggestions: List[AnalysisSuggestionOut] = []
    # ok / empty (tried, nothing usable) / llm_unavailable。None = 旧アーティファクト。
    suggestions_status: Optional[str] = None
    expected_savings_sec_total: float = 0
    expected_cycle_after_sec: Optional[float] = None
    expected_savings_cost_jpy: Optional[int] = None
    generated_by: Optional[str] = None


class TranslatedStep(BaseModel):
    step_no: Optional[str] = None
    title: str
    description_md: Optional[str] = None
    op_box_md: Optional[str] = None
    safety_warning: Optional[str] = None


class TranslatedSection(BaseModel):
    title: str
    body_md: Optional[str] = None
    steps: List[TranslatedStep] = []


class TranslatedGlossaryTerm(BaseModel):
    term: str
    definition: str


class TranslationOut(BaseModel):
    lang: str
    title: str
    sections: List[TranslatedSection] = []
    glossary: List[TranslatedGlossaryTerm] = []
    # 翻訳した時の日本語の版。今の版と違えば stale=True（「日本語が変わったので翻訳し直し」）
    source_revision: int = 1
    current_revision: int = 1
    stale: bool = False


class StepPatch(BaseModel):
    """Editable step fields; all optional so callers send only what changes."""
    title: Optional[str] = Field(default=None, min_length=1)
    description_md: Optional[str] = None
    is_critical: Optional[bool] = None
    order_idx: Optional[int] = None
    # 並べ替えでセクションをまたぐとき、移る先のセクション（同じマニュアルの中だけ）
    section_id: Optional[uuid.UUID] = None
    safety_warning: Optional[str] = None
    op_box_md: Optional[str] = None
    # 文書から作った手順に、あとで撮った動画（URL）とその秒を結び付ける
    youtube_url: Optional[str] = Field(default=None, max_length=500)
    timestamp_sec: Optional[float] = Field(default=None, ge=0, le=86400)

    @field_validator("youtube_url")
    @classmethod
    def _video_url(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = v.strip()
        if not v:
            return None
        if not (v.startswith("https://") or v.startswith("http://") or v.startswith("/")):
            raise ValueError("動画の URL は https:// から始まる形で入れてください")
        return v


# ==========================================================================
# 物流ABC 見積もりエンジン マスタ（P0: ②標準時間 / ③フルコスト / ①見積もり）
# ==========================================================================
class CenterCreate(BaseModel):
    name: str = Field(min_length=1)
    # 上限は編集（CenterPatch）と同じ 10万円。上限なしだと大きな値で保存が 500 になる（TP-BH10-09）
    hourly_rate_jpy: int = Field(default=1200, ge=0, le=100000)


class CenterOut(BaseModel):
    model_config = ORM
    id: uuid.UUID
    name: str
    hourly_rate_jpy: int
    created_at: UtcDateTime
    demo_seed_version: Optional[str] = None   # W1: サンプルセンターの中身の版（通常は None）

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_demo(self) -> bool:
        """サンプル投入で作った架空センターか（画面に「架空のサンプル」と出す）。"""
        return self.demo_seed_version is not None


# TP-BH3-06: 費目の金額・振り分けの数値は有限の値だけ（allow_inf_nan=False）と現実的な上限。
# Infinity を保存すると一覧・時間単価の応答を JSON にできず毎回 500 になり、画面から直せない
# （schemas_forecast と同じ考え方）。上限は1センター・1か月の値として十分大きい桁。
COST_AMOUNT_MAX_JPY = 1e12      # 費目1件の金額（1兆円）
DRIVER_MAX = 1e12               # 面積・稼働時間・使用量・人数・売上・処理回数


class ActivityDrivers(BaseModel):
    """W5: 費目を作業へ振り分けるための数値（すべて任意・月あたり）。

    面積（㎡）・機械の稼働時間（時）・資材の使用量・人数・売上（円）・月の処理回数。
    月の処理回数が無ければ直近の WMS 取込の実績から出す（ops_shared.cost_context）。
    """
    area_m2: Optional[float] = Field(default=None, ge=0, le=DRIVER_MAX, allow_inf_nan=False)
    runtime_h: Optional[float] = Field(default=None, ge=0, le=DRIVER_MAX, allow_inf_nan=False)
    usage: Optional[float] = Field(default=None, ge=0, le=DRIVER_MAX, allow_inf_nan=False)
    headcount: Optional[float] = Field(default=None, ge=0, le=DRIVER_MAX, allow_inf_nan=False)
    revenue_jpy: Optional[float] = Field(default=None, ge=0, le=DRIVER_MAX, allow_inf_nan=False)
    monthly_volume: Optional[float] = Field(default=None, ge=0, le=DRIVER_MAX, allow_inf_nan=False)


# 作業1回の秒の上限（1日＝86,400秒の10倍。物流の1作業でこれを超えることはない）と、
# 1回あたり資材費の上限（10億円。見積の単価の上限 QUOTE と同じ桁）。TP-BH7-11
ACTIVITY_SEC_MAX = 864_000.0
ACTIVITY_MATERIAL_MAX = 1e9


class ActivityCreate(BaseModel):
    name: str = Field(min_length=1)
    code: Optional[str] = None
    uom: str = "オーダー"
    strain: Literal["light", "normal", "heavy", "cold"] = "normal"
    # net_sec + strain を渡せば std_sec/allowance はサーバが導出。std_sec 直接指定も可。
    # TP-BH7-11: Infinity・NaN・大きすぎる値は 422（inf のまま保存すると作業一覧・時間単価が毎回 500）
    net_sec: float = Field(default=0.0, ge=0, le=ACTIVITY_SEC_MAX, allow_inf_nan=False)
    # W6: 100% 超は入力ミスとして 422。16〜30% の外は保存し allowance_warning で知らせる。
    allowance_pct: Optional[float] = Field(default=None, ge=0, le=1.0, allow_inf_nan=False)
    std_sec: Optional[float] = Field(default=None, ge=0, le=ACTIVITY_SEC_MAX, allow_inf_nan=False)
    material_cost_jpy: float = Field(default=0.0, ge=0, le=ACTIVITY_MATERIAL_MAX, allow_inf_nan=False)
    source_manual_id: Optional[uuid.UUID] = None
    drivers: Optional[ActivityDrivers] = None  # W5


class ActivityPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1)
    code: Optional[str] = None
    uom: Optional[str] = None
    strain: Optional[Literal["light", "normal", "heavy", "cold"]] = None
    net_sec: Optional[float] = Field(default=None, ge=0, le=ACTIVITY_SEC_MAX, allow_inf_nan=False)
    allowance_pct: Optional[float] = Field(default=None, ge=0, le=1.0, allow_inf_nan=False)  # W6: le=1.0
    std_sec: Optional[float] = Field(default=None, ge=0, le=ACTIVITY_SEC_MAX, allow_inf_nan=False)
    material_cost_jpy: Optional[float] = Field(default=None, ge=0, le=ACTIVITY_MATERIAL_MAX,
                                               allow_inf_nan=False)
    # W5: 渡すと丸ごと置き換える（null で全部消す）。省略なら変えない。
    drivers: Optional[ActivityDrivers] = None
    # TP-BH8-01: 同じセンターのほかの作業が使っているコードに変えるとき、true ならその作業から
    # コードを外して付け替える。false（既定）なら 409 で止める（見積・原価は同じコードの先の作業
    # しか使わないため、黙って重ねると新しい作業が一度も使われない）。
    replace_code: bool = False


class ActivityOut(NonFiniteSafeOut):
    model_config = ORM
    # 修正 O3: 非有限値は null（non_finite_warning で知らせる）
    _nf_labels: ClassVar[Dict[str, str]] = {
        "net_sec": "正味時間", "allowance_pct": "余裕率", "std_sec": "標準時間",
        "material_cost_jpy": "資材費", "cv": "ばらつき", "drivers": "振り分けの数値",
        "observations": "実測", "rating": "レイティング",
    }
    _nf_what: ClassVar[str] = "この作業"
    _nf_fix: ClassVar[str] = "［編集］で正しい値を入れ直してください。"
    id: uuid.UUID
    center_id: uuid.UUID
    code: Optional[str] = None
    name: str
    uom: str
    strain: str
    net_sec: Optional[float]
    allowance_pct: Optional[float]
    std_sec: Optional[float]
    material_cost_jpy: Optional[float]
    source_manual_id: Optional[uuid.UUID] = None
    sample_n: Optional[int] = None
    cv: Optional[float] = None
    # W5: 振り分けの数値（driver_json）。未入力は null。
    drivers: Optional[Dict[str, float]] = Field(
        default=None, validation_alias=AliasChoices("driver_json", "drivers")
    )
    # W6: 実測（秒の配列）・レイティング係数・必要観測数・観測日時。実測なしは null。
    observations: Optional[List[float]] = Field(
        default=None, validation_alias=AliasChoices("observations_json", "observations")
    )
    rating: Optional[float] = None
    required_n: Optional[int] = None
    observed_at: Optional[UtcDateTime] = None
    created_at: UtcDateTime
    # 修正 O2: 既存 DB に同じセンター・同じコードの作業が残っているとき true と警告文
    # （自動では直さない）。新しく作る・変えるときは 409 なので、新しい重複はできない。
    code_duplicate: bool = False
    code_warning: Optional[str] = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def allowance_warning(self) -> Optional[str]:
        """W6: 余裕率が目安（16〜30%）の外なら注意の文（保存は止めない）。O3: 壊れた値は null。"""
        if self.allowance_pct is None:
            return None
        return _allowance_warning(self.allowance_pct)


class CenterPatch(BaseModel):
    """W6: センターの名前・時給の部分更新。送った項目だけ変える。"""
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    hourly_rate_jpy: Optional[int] = Field(default=None, ge=0, le=100000)


OBSERVATION_MAX_SEC = 86400.0   # 実測1回の上限（秒）


class ObservationIn(BaseModel):
    """W6: 実測（ストップウォッチ・動画）から標準時間を作る入力。"""
    # O1: 各観測値も有限だけ（Infinity・NaN は 422）。0 以下・上限超えは下の検証で 422
    samples_sec: List[Annotated[float, Field(allow_inf_nan=False)]] = Field(min_length=1, max_length=500)
    rating: float = Field(default=1.0, ge=0.5, le=1.5, allow_inf_nan=False)   # 1.0 = 普通の速さ
    allowance_pct: Optional[float] = Field(default=None, ge=0, le=1.0, allow_inf_nan=False)  # None = 作業強度から
    # 相対精度 a（5% 既定）。0.1% 未満は 422（小さすぎると必要観測数が桁あふれして 500。TP-BH8-07）
    rel_precision: float = Field(default=0.05, ge=0.001, le=0.5, allow_inf_nan=False)
    apply: bool = True                                           # False = 計算だけ（保存しない）

    @field_validator("samples_sec")
    @classmethod
    def _positive(cls, v: List[float]) -> List[float]:
        bad = [x for x in v if not (x > 0) or x != x or x == float("inf")]
        if bad:
            raise ValueError("観測値は 0 より大きい秒数で入力してください")
        # 1回の作業は1日（86400秒）まで。大きすぎる値は分散の2乗が桁あふれして 500 になる（TP-BH2-15）
        if any(x > OBSERVATION_MAX_SEC for x in v):
            raise ValueError("観測値は 1回 86400 秒（1日）までで入力してください")
        return v


class ObservationOut(BaseModel):
    """W6: 実測の計算結果。apply=True のとき activity に更新後の作業が入る。"""
    activity: Optional[ActivityOut] = None
    net_sec: float
    mean_sec: float
    stdev_sec: float
    cv: float
    sample_n: int
    required_n: int
    sufficient: bool
    allowance_pct: float
    std_sec: float
    warnings: List[str] = Field(default_factory=list)


AllocBasis = Literal["time", "area", "runtime", "usage", "headcount", "revenue"]


class CostPoolCreate(BaseModel):
    kind: Literal["labor", "space", "equipment", "material", "overhead"]
    name: str = Field(min_length=1)
    amount_jpy: float = Field(default=0.0, ge=0, le=COST_AMOUNT_MAX_JPY, allow_inf_nan=False)
    period: Optional[str] = None
    alloc_basis: AllocBasis = "time"


class CostPoolOut(NonFiniteSafeOut):
    """費目（出力用）。O3 と同じく、保存済みの金額が inf・NaN なら null と警告で返す（TP-BH9-07）。

    CostPoolCreate の金額が有限値だけになる前（origin/main は ge=0 だけ）に保存された行が残りうる。
    """
    model_config = ORM
    _nf_labels: ClassVar[Dict[str, str]] = {"amount_jpy": "金額"}
    _nf_what: ClassVar[str] = "この費目"
    _nf_fix: ClassVar[str] = "［編集］で正しい金額を入れ直してください。計算からは外しています。"
    id: uuid.UUID
    center_id: uuid.UUID
    kind: str
    name: str
    amount_jpy: Optional[float]
    period: Optional[str] = None
    alloc_basis: str
    created_at: UtcDateTime


class CostPoolPatch(BaseModel):
    """W5: 費目の部分更新。送った項目だけ変える（period は null で消せる）。

    period は monthly/annual/weekly/daily を推奨（画面で選ばせる）。既存互換で自由文字列も受け、
    知らない値は月額とみなして charge-rate の notes で知らせる。
    """
    kind: Optional[Literal["labor", "space", "equipment", "material", "overhead"]] = None
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    amount_jpy: Optional[float] = Field(default=None, ge=0, le=COST_AMOUNT_MAX_JPY, allow_inf_nan=False)
    period: Optional[str] = Field(default=None, max_length=20)
    alloc_basis: Optional[AllocBasis] = None


class AllocationShareOut(BaseModel):
    """費目1件を作業1件へ振り分けた額。時間基準の費目は driver_value・share が null。"""
    activity_id: Optional[str] = None
    code: Optional[str] = None
    name: str
    driver_value: Optional[float] = None
    share: Optional[float] = None
    monthly_jpy: Optional[float] = None
    per_occurrence_jpy: float


class PoolAllocationOut(BaseModel):
    """費目1件の振り分け方。method: labor=人件費（分母）/ time=時間単価に上乗せ /
    driver=作業へ直接 / fallback_time=数値が足りず時間で代替。"""
    pool_id: Optional[str] = None
    pool_name: str
    kind: str
    basis: str
    basis_label: str
    monthly_jpy: float
    method: Literal["labor", "time", "driver", "fallback_time"]
    note: Optional[str] = None
    shares: List[AllocationShareOut] = Field(default_factory=list)


class ActivityCostOut(NonFiniteSafeOut):
    """作業ごとの単価（時間分・上乗せ分・資材費・合計）。O3: 壊れた値（無限大など）は null。"""
    _nf_labels: ClassVar[Dict[str, str]] = {
        "std_sec": "標準時間", "monthly_volume": "月の回数", "time_cost_jpy": "時間分",
        "surcharge_jpy": "上乗せ分", "material_jpy": "資材費", "unit_cost_jpy": "単価",
    }
    _nf_what: ClassVar[str] = "この作業"
    _nf_fix: ClassVar[str] = "作業の一覧の［編集］で正しい値を入れ直してください。"
    activity_id: str
    code: Optional[str] = None
    name: str
    std_sec: Optional[float]
    monthly_volume: Optional[float] = None
    time_cost_jpy: Optional[float]
    surcharge_jpy: Optional[float]
    material_jpy: Optional[float]
    unit_cost_jpy: Optional[float]
    # M1: 作業へ直接振り分けた費目を、月100回未満の基準回数で割っている（単価が高く出る）
    low_volume: bool = False


class ChargeRateOut(BaseModel):
    """フルコストの時間単価（円/時）と配賦の内訳。

    W5: full_rate_jpy は「時間単価」（時給 ×（1＋時間上乗せ率））。作業へ直接振り分けた費目は
    per_activity の surcharge_jpy に入る。overhead_ratio は従来どおり 全間接費 ÷ 人件費（月額）。
    """
    hourly_rate_jpy: int
    labor_rate_jpy: float
    overhead_ratio: float
    full_rate_jpy: float
    labor_pool_jpy: float
    indirect_pool_jpy: float
    time_overhead_ratio: float = 0
    allocations: List[PoolAllocationOut] = Field(default_factory=list)
    per_activity: List[ActivityCostOut] = Field(default_factory=list)
    notes: List[str] = Field(default_factory=list)


class PackMix(BaseModel):
    # 荷姿ごとの割合（0〜1）。合計 1±0.01 の検証は create_quote で 400（W4）。
    pallet: float = Field(default=0.0, ge=0, le=1.0)
    case: float = Field(default=0.0, ge=0, le=1.0)
    piece: float = Field(default=0.0, ge=0, le=1.0)


# 見積の入力の上限（TP-BH6-07）。どれも現場ではありえない大きさで、合計が有限に収まる値。
QUOTE_QTY_MAX = 1e9              # 月の出荷数（10億個/月）
QUOTE_STORAGE_UNITS_MAX = 1e7    # 保管数量（1,000万 坪・パレット）
QUOTE_PRICE_MAX_JPY = 1e9        # 保管単価・1個あたり配送費・貨物単価（10億円）


class QuoteRequest(BaseModel):
    """見積もり診断シート。営業が顧客の出荷スタイルを入力する。

    W4: 形の誤り（範囲外）は 422。意味の誤り（荷姿合計≠100%・出荷数0）は create_quote で 400。
    """
    customer: Optional[str] = Field(default=None, max_length=200)
    pack_mix: PackMix = Field(default_factory=PackMix)
    split_unit: int = Field(default=0, ge=0, le=1000)  # 「5個で1」等。0=小分け無し
    wrap: bool = False
    insert_count: int = Field(default=0, ge=0, le=50)  # 封入点数
    inspect: Literal["all", "sample", "none"] = "none"
    pack: bool = True
    # TP-BH6-07: 数は有限の値だけ（allow_inf_nan=False）と現実的な上限。上限が無いと
    # 保管 1e200 × 1e200 が inf になり、Quote 行が total_jpy=inf のまま保存されて、
    # 以後そのセンターの見積履歴（GET /quotes）が毎回 500 になる。
    monthly_qty: float = Field(default=0.0, ge=0, le=QUOTE_QTY_MAX, allow_inf_nan=False)  # 個/月
    storage_units: float = Field(default=0.0, ge=0, le=QUOTE_STORAGE_UNITS_MAX,
                                 allow_inf_nan=False)  # 保管数量（坪 or パレット）
    storage_unit_price_jpy: float = Field(default=0.0, ge=0, le=QUOTE_PRICE_MAX_JPY, allow_inf_nan=False)
    shipping_jpy_per_unit: float = Field(default=0.0, ge=0, le=QUOTE_PRICE_MAX_JPY, allow_inf_nan=False)
    sga_pct: float = Field(default=0.0, ge=0, le=1.0, allow_inf_nan=False)   # 販管費率（0〜100%）
    margin_pct: float = Field(default=0.0, ge=0, le=1.0, allow_inf_nan=False)  # 目標利益率（0〜100%）
    cargo_value_per_unit_jpy: Optional[float] = Field(default=None, ge=0, le=QUOTE_PRICE_MAX_JPY,
                                                      allow_inf_nan=False)


class QuoteLineOut(NonFiniteSafeOut):
    # 修正 O3: 非有限値は null（親の QuoteOut の non_finite_fields に lines[i].項目 でまとまる）
    _nf_labels: ClassVar[Dict[str, str]] = {
        "occurrences": "回数", "unit_rate_jpy": "単価", "planned_sec": "時間", "amount_jpy": "金額",
        "std_sec": "1回の標準時間",
    }
    _nf_what: ClassVar[str] = "この明細"
    _nf_fix: ClassVar[str] = "条件を確かめて、見積を作り直してください。"
    activity_id: Optional[uuid.UUID] = None
    code: Optional[str] = None
    label: str
    occurrences: Optional[float]
    unit_rate_jpy: Optional[float]
    planned_sec: Optional[float]
    amount_jpy: Optional[float]
    # TP-BH20-04: 見積を作ったときの1回の標準時間（秒）。列を足す前の明細は null
    std_sec: Optional[float] = None


class QuoteOut(NonFiniteSafeOut):
    # 修正 O3: 非有限値は null。物流費率が壊れていれば区分・判定も null
    _nf_labels: ClassVar[Dict[str, str]] = {
        "per_unit_cost_jpy": "1個あたり原価", "per_unit_price_jpy": "見積単価",
        "total_jpy": "月間総額", "monthly_qty": "月の出荷数", "margin_pct": "利益率",
        "sga_pct": "販管費率", "work_cost_per_unit_jpy": "作業原価",
        "storage_per_unit_jpy": "保管費", "shipping_per_unit_jpy": "配送費",
        "cost_ratio": "物流費率", "lines.occurrences": "明細の回数",
        "lines.unit_rate_jpy": "明細の単価", "lines.planned_sec": "明細の時間",
        "lines.amount_jpy": "明細の金額", "lines.std_sec": "明細の1回の標準時間",
    }
    _nf_what: ClassVar[str] = "この見積"
    _nf_fix: ClassVar[str] = "条件を確かめて、見積を作り直してください。"
    id: Optional[uuid.UUID] = None
    center_id: uuid.UUID
    customer: Optional[str] = None
    per_unit_cost_jpy: Optional[float]
    per_unit_price_jpy: Optional[float]
    total_jpy: Optional[float]
    monthly_qty: Optional[float]
    margin_pct: Optional[float]
    sga_pct: Optional[float]
    work_cost_per_unit_jpy: Optional[float]
    storage_per_unit_jpy: Optional[float]
    shipping_per_unit_jpy: Optional[float]
    cost_ratio: Optional[float] = None
    cost_ratio_ok: Optional[bool] = None
    # W4: 物流費率の3区分（JILS 目安 3〜8%）。貨物単価が未入力なら None。
    cost_ratio_band: Optional[Literal["low", "ok", "high"]] = None
    lines: List[QuoteLineOut] = []
    missing_codes: List[str] = []
    created_at: Optional[UtcDateTime] = None
    # M1: 見積に使った作業の注意（基準の回数が少なく単価が高く出ている等）。作成時の応答だけに入る
    # （保存はしない。取得・一覧では空）。
    notes: List[str] = []

    def _after_non_finite(self, bad: List[str]) -> None:
        if "cost_ratio" in bad:
            self.__dict__["cost_ratio_ok"] = None
            self.__dict__["cost_ratio_band"] = None


# --------------------------------------------------------------------------
# W4 見積内訳書（routers/ops_quotes.py）
# --------------------------------------------------------------------------
class QuoteConditionsOut(BaseModel):
    """内訳書の「見積の前提」。保存済みの診断シートを写す（旧データも通すため範囲検証なし）。"""
    pallet: float = 0.0
    case: float = 0.0
    piece: float = 0.0
    split_unit: int = 0
    wrap: bool = False
    insert_count: int = 0
    inspect: str = "none"
    pack: bool = True
    storage_units: float = 0.0
    storage_unit_price_jpy: float = 0.0
    shipping_jpy_per_unit: float = 0.0
    cargo_value_per_unit_jpy: Optional[float] = None


class QuoteDocumentLineOut(BaseModel):
    line_no: int
    code: Optional[str] = None
    label: str
    occurrences_per_unit: float       # 1個あたり回数
    std_sec: float                    # 1回の標準時間（秒）
    unit_rate_jpy: float              # 1回の単価
    amount_per_unit_jpy: float        # 1個あたり金額
    monthly_occurrences: float        # 月の回数
    monthly_amount_jpy: float         # 月の金額


class QuoteShownLineOut(BaseModel):
    """内訳書の作業1行の表示値（行の合計が小計と一致するよう端数を配った値。画面はこちらを出す）。"""
    line_no: int
    amount_per_unit_jpy: float = 0.0   # 1個あたり金額（銭まで）
    monthly_amount_jpy: float = 0.0    # 月の金額（円まで）


class QuoteShownOut(BaseModel):
    """内訳書の 1個あたり合計表の表示値（銭まで。作業＋保管＋配送＝原価、原価＋販管費＋利益＝単価）。"""
    work: float = 0.0
    storage: float = 0.0
    shipping: float = 0.0
    cost: float = 0.0
    sga: float = 0.0
    margin: float = 0.0
    price: float = 0.0
    # 月の総額 = round(price × 月の出荷数)（円まで。表示の単価 × 数量で検算して合う値。TP-BH7-06・10）
    total: float = 0.0
    lines: List[QuoteShownLineOut] = []


class QuoteDocumentOut(BaseModel):
    quote: QuoteOut
    quote_no: str                     # "Q-20261025-1A2B3C"（日本時間の作成日＋id先頭6桁）
    quote_date: str = ""              # 作成日 "2026/10/25"（見積番号と同じ日本時間の日付）
    center_name: str
    customer: Optional[str] = None
    conditions: QuoteConditionsOut
    lines: List[QuoteDocumentLineOut] = []
    monthly_qty: float
    work_cost_per_unit_jpy: float
    storage_per_unit_jpy: float
    shipping_per_unit_jpy: float
    per_unit_cost_jpy: float
    sga_pct: float
    margin_pct: float
    sga_amount_per_unit_jpy: float
    margin_amount_per_unit_jpy: float
    per_unit_price_jpy: float
    total_jpy: float
    monthly_storage_jpy: float
    monthly_shipping_jpy: float
    monthly_work_jpy: float = 0.0     # 作業の月額小計（= 表示行の月の金額の合計）
    shown: QuoteShownOut = QuoteShownOut()
    cost_ratio: Optional[float] = None
    cost_ratio_band: Optional[Literal["low", "ok", "high"]] = None
    cost_ratio_message: str
    notes: List[str] = []


# ==========================================================================
# ④ WMS連携（AI柔軟マッピング）
# ==========================================================================
class WmsSummaryDate(BaseModel):
    date: str
    qty: float
    # ピッキングが起きた数量（数量が0より大きい行の合計。返品を引かない。TP-BH15-06）。古い取込は None
    picked_qty: Optional[float] = None
    sec: float
    cost: float


class WmsSummaryActivity(BaseModel):
    code: str
    label: str
    occurrences: float
    sec: float
    cost: float


class WmsSummaryOut(BaseModel):
    total_qty: float = 0
    total_sec: float = 0
    total_hours: float = 0
    total_cost_jpy: float = 0
    by_date: List[WmsSummaryDate] = []
    by_activity: List[WmsSummaryActivity] = []
    missing_codes: List[str] = []
    # 標準時間・資材費が壊れた値（無限大など）のため原価に入れなかった作業コード（TP-BH10-07）
    broken_codes: List[str] = []


class AbcRowOut(BaseModel):
    item_code: str
    item_name: Optional[str] = None
    qty: float
    share: float
    cum_share: float
    rank: str


class WmsSkippedOut(BaseModel):
    """WMS 取込で保存しなかった行（TP-BH9-06・08）。line は見出しを1行目とした行番号。"""
    line: int
    reason: str


class WmsImportOut(BaseModel):
    id: uuid.UUID
    center_id: uuid.UUID
    filename: Optional[str] = None
    encoding: Optional[str] = None
    delimiter: Optional[str] = None
    row_count: int = 0
    status: str = "done"
    mapped_by: Optional[str] = None                 # llm / heuristic
    mapping: Dict[str, Optional[str]] = {}          # 正準フィールド → 元列名
    summary: Optional[WmsSummaryOut] = None
    abc: List[AbcRowOut] = []
    preview: List[Dict[str, Any]] = []              # 正規化後の先頭数行（作成時のみ）
    created_at: Optional[UtcDateTime] = None
    file_sha256: Optional[str] = None               # W7: 取込ファイルの SHA-256（旧行は None）
    is_duplicate: bool = False                      # W7: status='duplicate'（集計に入れない）
    skipped: List[WmsSkippedOut] = []               # 数量が読めない・大きすぎて保存しなかった行（先頭 50 件）
    skipped_count: int = 0                          # 保存しなかった行の総数（TP-BH10-08）
    warnings: List[str] = []                        # 壊れた値の作業・集計の知らせ（TP-BH10-07）


# ==========================================================================
# ⑤ ロケーション最適化（スロッティング）
# ==========================================================================
# 棚の I/O 距離の上限（現配置の CURRENT_IO_MAX と同じ 10億）と、フロアマップの座標の上限（±1億）。
# 座標が ±1億なら I/O 点からの距離は最大 √2×2億 ≒ 2.83億で、I/O 距離の上限に収まる（TP-BH7-12）。
IO_DISTANCE_MAX = 1e9
FLOOR_COORD_MAX = 1e8
# 1つの棚に置ける品目数の上限（TP-BH14-06）。棚最適化は capacity の数だけ枠を並べるので、上限なしだと
# 20億を1件入れるだけで棚最適化・ヒートマップが止まる。現場の棚1つに1,000品目を超えることはない。
LOCATION_CAPACITY_MAX = 1000
# 段・列の番号の上限（本番 Postgres の INTEGER〔約21億〕に収める。TP-BH14-06）
LOCATION_INDEX_MAX = 1_000_000


class LocationCreate(BaseModel):
    code: str = Field(min_length=1)
    zone: Optional[str] = None
    aisle: Optional[str] = None
    bay: Optional[str] = None
    level: Optional[int] = Field(default=None, ge=-LOCATION_INDEX_MAX, le=LOCATION_INDEX_MAX)
    position: Optional[int] = Field(default=None, ge=-LOCATION_INDEX_MAX, le=LOCATION_INDEX_MAX)
    storage_type: Literal["pallet", "case", "piece"] = "case"
    # TP-BH7-12: Infinity・大きすぎる値は 422（inf のまま保存すると棚一覧・フロアが毎回 500）
    io_distance: float = Field(default=0.0, ge=0, le=IO_DISTANCE_MAX, allow_inf_nan=False)
    capacity: int = Field(default=1, ge=1, le=LOCATION_CAPACITY_MAX)
    hazard_flags: Optional[str] = None


class LocationPatch(BaseModel):
    code: Optional[str] = Field(default=None, min_length=1)
    zone: Optional[str] = None
    aisle: Optional[str] = None
    bay: Optional[str] = None
    level: Optional[int] = Field(default=None, ge=-LOCATION_INDEX_MAX, le=LOCATION_INDEX_MAX)
    position: Optional[int] = Field(default=None, ge=-LOCATION_INDEX_MAX, le=LOCATION_INDEX_MAX)
    storage_type: Optional[Literal["pallet", "case", "piece"]] = None
    io_distance: Optional[float] = Field(default=None, ge=0, le=IO_DISTANCE_MAX, allow_inf_nan=False)
    capacity: Optional[int] = Field(default=None, ge=1, le=LOCATION_CAPACITY_MAX)
    hazard_flags: Optional[str] = None


class LocationOut(NonFiniteSafeOut):
    model_config = ORM
    # 修正 O3: 非有限値は null（non_finite_warning で知らせる）
    _nf_labels: ClassVar[Dict[str, str]] = {
        "io_distance": "出入口からの距離", "x": "横の位置", "y": "縦の位置",
    }
    _nf_what: ClassVar[str] = "この棚"
    _nf_fix: ClassVar[str] = "［編集］か配置図で正しい値を入れ直してください。"
    id: uuid.UUID
    center_id: uuid.UUID
    code: str
    zone: Optional[str] = None
    aisle: Optional[str] = None
    bay: Optional[str] = None
    level: Optional[int] = None
    position: Optional[int] = None
    storage_type: str
    io_distance: Optional[float]
    capacity: int
    hazard_flags: Optional[str] = None
    x: Optional[float] = None
    y: Optional[float] = None
    created_at: UtcDateTime


# 現配置の I/O 距離の上限（棚の io_distance と同じ単位。現実的な倉庫の距離を十分に超える値）
CURRENT_IO_MAX = 1e9


class SlottingRequest(BaseModel):
    """スロッティング最適化の条件。頻度はWMS取込実績から自動集計する。

    W9: current を渡さなければ、出荷明細の棚番（location_code）から現配置を自動で作る
    （auto_current=False で止められる）。頻度の基準・期間・秒/距離・移し替え費用・期間日数を指定できる。
    """
    # 現配置 item_code → 現I/O距離（指定があれば最優先）。0 以上の有限の数だけ（Infinity・NaN は 422。TP-BH5-09）
    current: Optional[Dict[str, Annotated[float, Field(ge=0, le=CURRENT_IO_MAX, allow_inf_nan=False)]]] = None
    auto_current: bool = True                        # W9: 未指定なら location_code から自動で作る
    frequency_basis: Literal["qty", "lines"] = "qty"  # W9: 互換のため既定は従来の qty（出荷数）
    date_from: Optional[str] = None                  # W9: 出荷日の期間（両端を含む）
    date_to: Optional[str] = None
    sec_per_distance: float = Field(default=1.0, ge=0, le=60)  # I/O距離1あたりの歩行秒
    move_cost_jpy: float = Field(default=300.0, ge=0, le=10_000_000)  # 1品の再配置コスト
    horizon_days: int = Field(default=30, ge=1, le=365)


class PlacementOut(BaseModel):
    item_code: str
    item_name: Optional[str] = None
    rank: str = ""
    frequency: float = 0
    location_id: Optional[str] = None
    location_code: str
    io_distance: float


class SlottingUnplacedOut(BaseModel):
    item_code: str
    item_name: Optional[str] = None
    rank: str = ""
    # 置く棚の種類（pallet/case/piece）。その種類の棚が足りずに置けなかった品目で入る（TP-BH4-01）
    storage_type: Optional[str] = None
    # 置けなかった理由（区分が合う棚がない・棚が足りない。TP-BH15-11）
    reason: Optional[str] = None


class SlottingMoveOut(BaseModel):
    item_code: str
    item_name: Optional[str] = None
    from_io: float
    to_io: float
    to_location: str
    saved_sec: float
    saved_cost_jpy: float
    net_benefit_jpy: float
    recommend: bool
    # TP-BH7-09: 入れ替えでつながる移し替えの組（どかす品目も同じ組）。推奨は組の得で決める
    group_size: int = 1
    group_net_benefit_jpy: Optional[float] = None    # 組の純便益（どかす品目の損・全員分の移し替え費用を引いた値）
    blocked: bool = False                            # 移す先の棚が、動かない品目で埋まっている


class SlottingUnmatchedOut(BaseModel):
    item_code: str
    location_code: str


class SlottingOut(BaseModel):
    placements: List[PlacementOut] = []
    unplaced: List[SlottingUnplacedOut] = []
    travel_baseline: float = 0
    travel_optimized: float = 0
    reduction_pct: float = 0
    moves: List[SlottingMoveOut] = []
    recommended_moves: List[SlottingMoveOut] = []
    location_count: int = 0
    item_count: int = 0
    # W9: 現配置・比較の基準・容積・使った条件
    current_source: Literal["request", "wms", "none"] = "none"
    current_matched: int = 0                         # 現配置が分かった品目数
    current_unmatched: List[SlottingUnmatchedOut] = []  # 棚マスタにない棚番（先頭200件）
    current_unmatched_count: int = 0
    current_missing: int = 0                         # 棚番が入っていない品目数
    travel_current: Optional[float] = None           # 現配置の期待移動量
    travel_naive: float = 0                          # 品目コード順の素朴配置の期待移動量
    baseline_source: Literal["current", "naive"] = "naive"
    volume_source: Literal["master", "default"] = "default"  # 品目マスタの容積を1件でも使ったか
    volume_items: int = 0                            # 容積を使った品目数
    period_days: float = 1                           # 頻度を数えた日数（移し替えの損得を1日あたりに直す）
    warnings: List[str] = []                         # ありえない出荷日を日数から外したときの知らせ（TP-BH5-11）
    params: Dict[str, Any] = {}                      # 使った条件の写し


# ==========================================================================
# ⑤ フロアマップ / ⑦ ヒートマップ / ⑧ 配送ルート / ⑨ ダッシュボード
# ==========================================================================
class FloorLocationPos(BaseModel):
    id: uuid.UUID
    x: float = Field(ge=-FLOOR_COORD_MAX, le=FLOOR_COORD_MAX, allow_inf_nan=False)
    y: float = Field(ge=-FLOOR_COORD_MAX, le=FLOOR_COORD_MAX, allow_inf_nan=False)


class FloorLayoutRequest(BaseModel):
    """フロアマップの座標一括保存。I/O点からの距離で io_distance を再計算する。

    座標と I/O 点は ±1億まで（TP-BH7-12。1e308 などは math.hypot が桁あふれして inf になる）。
    """
    io_x: float = Field(default=0.0, ge=-FLOOR_COORD_MAX, le=FLOOR_COORD_MAX, allow_inf_nan=False)
    io_y: float = Field(default=0.0, ge=-FLOOR_COORD_MAX, le=FLOOR_COORD_MAX, allow_inf_nan=False)
    locations: List[FloorLocationPos] = []


class FloorLayoutOut(BaseModel):
    io_x: Optional[float] = None
    io_y: Optional[float] = None
    locations: List[LocationOut] = []


class HeatCellOut(BaseModel):
    location_id: str
    code: str
    x: Optional[float] = None
    y: Optional[float] = None
    io_distance: float
    frequency: float
    rank: str = ""


class HeatmapOut(BaseModel):
    cells: List[HeatCellOut] = []
    max_frequency: float = 0
    mode: Literal["optimized", "current"] = "optimized"  # W9: 提案の置き方 / 今の置き方
    io_x: Optional[float] = None
    io_y: Optional[float] = None


# O1: 配送ルートの上限。速さは時速 200km（トラックの現実の上限を大きく超える）、
# 1か所の作業時間は 1440 分（1日）まで。Infinity・NaN・これを超える値は 422
# （+inf の速さは走行 0 分、+inf の作業時間は合計が inf になり JSON にできず 500）。
ROUTE_SPEED_KMPH_MAX = 200.0
ROUTE_SERVICE_MIN_MAX = 1440.0


class RouteStopIn(BaseModel):
    name: str = Field(min_length=1)
    lat: float = Field(ge=-90, le=90, allow_inf_nan=False)
    lng: float = Field(ge=-180, le=180, allow_inf_nan=False)


class RouteRequest(BaseModel):
    stops: List[RouteStopIn] = Field(min_length=1)
    depot_index: int = Field(default=0, ge=0)
    vehicles: int = Field(default=1, ge=1)
    speed_kmph: float = Field(default=30.0, gt=0, le=ROUTE_SPEED_KMPH_MAX, allow_inf_nan=False)
    service_min_per_stop: float = Field(default=5.0, ge=0, le=ROUTE_SERVICE_MIN_MAX,
                                        allow_inf_nan=False)


class RouteStopOut(BaseModel):
    name: str
    lat: float
    lng: float


class RouteVehicleOut(BaseModel):
    stops: List[RouteStopOut] = []
    order_index: List[int] = []
    distance_km: float = 0
    drive_min: float = 0
    service_min: float = 0
    time_min: float = 0
    stop_count: int = 0


class RouteOut(BaseModel):
    routes: List[RouteVehicleOut] = []
    total_distance_km: float = 0
    total_time_min: float = 0
    stop_count: int = 0
    vehicles: int = 0
    distance_source: str = "haversine"   # google（実道路）| haversine（直線・鍵なし）


class DashboardAnomalyOut(BaseModel):
    """W7: 1日・1指標の外れ（平均±kσ、または ratio 指定時の倍率判定）。"""
    metric: Literal["cost_per_unit_jpy", "productivity", "cost_ratio"]
    label: str                               # 単位原価 / 生産性 / 原価率
    direction: Literal["high", "low"]
    value: float
    mean: float
    sd: float
    z: Optional[float] = None                # (値−平均)÷σ。σ=0 なら None
    threshold: float                         # 超えた（下回った）境界の値
    bad: bool                                # True=悪い向き（warn）、False=良い向き（info）
    rule: Literal["sigma", "ratio"] = "sigma"


class DashboardStatOut(BaseModel):
    """W7: 指標ごとの平均・標本標準偏差と ±kσ の帯（判定しないときは upper/lower が None）。"""
    mean: float = 0
    sd: float = 0
    upper: Optional[float] = None
    lower: Optional[float] = None
    n: int = 0


class DashboardDayOut(BaseModel):
    date: str
    qty: float
    # 単位原価・生産性の分母（返品を引かない数量。TP-BH15-06）
    picked_qty: Optional[float] = None
    hours: float
    cost_jpy: float
    productivity: float
    cost_per_unit_jpy: float
    revenue_jpy: Optional[float] = None
    cost_ratio: Optional[float] = None       # 原価率＝原価÷売上
    anomaly: bool = False
    anomaly_reason: Optional[str] = None
    anomalies: List[DashboardAnomalyOut] = []


class DashboardOut(BaseModel):
    days: List[DashboardDayOut] = []
    total_qty: float = 0
    total_cost_jpy: float = 0
    total_hours: float = 0
    total_revenue_jpy: Optional[float] = None
    # 返品を引かない数量の合計（平均単位原価・平均生産性の分母。TP-BH15-06・07）
    total_picked_qty: float = 0
    # 期間の合計から出す平均（総原価÷総数量・総数量÷総時間・原価÷売上。TP-BH15-07）。
    # ±kσ の帯に使う日ごとの平均は stats[...].mean
    avg_productivity: float = 0
    avg_cost_per_unit_jpy: float = 0
    avg_cost_ratio: Optional[float] = None
    anomaly_days: List[str] = []
    # 日付として読めない行の数（平均・σ と外れの判定に入れていない。TP-BH4-05）
    undated_days: int = 0
    # ありえない出荷日（9999-12-31 など）。undated_days に数え、判定に入れていない（TP-BH14-04）
    implausible_dates: List[str] = []
    # W7: 判定の条件と帯
    stats: Dict[str, DashboardStatOut] = {}
    k_sigma: float = 2.0
    min_days: int = 0                    # ±kσ で判定できる最小日数（有効日がこれ未満の指標は判定しない）
    ratio: Optional[float] = None
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    excluded_duplicate_imports: int = 0      # status='duplicate' で集計から外した取込の数
    # TP-BH9-07: 計算から外したもの（壊れた値の売上など）の注記
    warnings: List[str] = []


class RevenueRow(BaseModel):
    """売上の1日分（出力用。既存データの日付が崩れていても一覧は返す）。"""
    date: str = Field(min_length=1)          # YYYY-MM-DD
    amount_jpy: float = Field(ge=0)


class RevenueRowOut(NonFiniteSafeOut):
    """売上の1日分（GET・PUT /revenue の応答）。保存済みの金額が inf・NaN なら null と警告（TP-BH9-07）。

    RevenueRowIn が有限値だけになる前（origin/main は ge=0 だけ）に保存された行が残りうる。
    出力では金額の範囲を確かめない（-inf・NaN でも一覧を返し、壊れた行を直せるようにする）。
    """
    _nf_labels: ClassVar[Dict[str, str]] = {"amount_jpy": "売上"}
    _nf_what: ClassVar[str] = "この日"
    _nf_fix: ClassVar[str] = "正しい売上を入れ直してください。ダッシュボードの計算からは外しています。"
    date: str
    amount_jpy: Optional[float]


class RevenueRowIn(RevenueRow):
    """W7: 入力用。日付は 'YYYY-MM-DD' かつ実在日（違えば 422）。

    金額は 0 以上の有限の数で REVENUE_MAX_JPY（1日1兆円）まで。Infinity を保存すると、以後の
    一覧（GET /revenue）が JSON にできず毎回 500 になるため（TP-BH5-08。費目の金額と同じ考え方）。
    """
    amount_jpy: float = Field(ge=0, le=REVENUE_MAX_JPY, allow_inf_nan=False)

    @field_validator("date")
    @classmethod
    def _check_date(cls, v: str) -> str:
        from .engines.dashboard import validate_iso_date

        v = v.strip()
        if not validate_iso_date(v):
            raise ValueError("日付は 2026-10-25 の形で入力してください")
        return v


class RevenuePut(BaseModel):
    rows: List[RevenueRowIn] = []


class RevenueSkippedOut(BaseModel):
    line: int
    reason: str


class RevenueUploadOut(BaseModel):
    """W7: 売上 CSV 取込の結果。"""
    rows_read: int = 0
    inserted: int = 0
    updated: int = 0
    skipped: List[RevenueSkippedOut] = []
    duplicate_dates: List[str] = []          # ファイル内で2回以上出た日付（sum で合計した日）
    encoding: Optional[str] = None
    date_column: Optional[str] = None
    amount_column: Optional[str] = None


# --------------------------------------------------------------------------
# W8 センター横断の ABC（routers/ops_analytics.py）
# --------------------------------------------------------------------------
class AbcCenterRowOut(BaseModel):
    item_code: str
    item_name: Optional[str] = None
    qty: float = 0.0
    lines: int = 0                 # ヒット数（出荷明細の行数）
    share: float = 0.0             # basis の構成比
    cum_share: float = 0.0
    rank: str = "C"                # basis のランク
    rank_qty: str = "C"            # 数量で見たランク
    rank_lines: str = "C"          # 行数で見たランク


class AbcSummaryOut(BaseModel):
    rank: str
    items: int = 0
    item_ratio: float = 0.0        # 品目数の割合
    share: float = 0.0             # basis の構成比の合計


class AbcParetoPoint(BaseModel):
    x: float                       # 品目の累積割合
    y: float                       # 累積構成比


class AbcCenterOut(BaseModel):
    """W8: センターの全取込（重複取込を除く）を通した ABC。"""
    center_id: uuid.UUID
    basis: Literal["qty", "lines"] = "qty"
    a_cut: float = 0.70
    b_cut: float = 0.90
    date_from: Optional[str] = None            # 指定した期間（両端を含む）
    date_to: Optional[str] = None
    first_date: Optional[str] = None           # 期間内で実際に出荷があった最初・最後の日
    last_date: Optional[str] = None
    rows: List[AbcCenterRowOut] = []
    summary: List[AbcSummaryOut] = []
    pareto: List[AbcParetoPoint] = []
    cross: Dict[str, Dict[str, int]] = {}      # {数量ランク: {行数ランク: 品目数}}
    total_qty: float = 0.0                     # 構成比の母数（品目ごとに0未満を0にした合計。TP-BH17-09）
    net_qty: float = 0.0                       # 返品・訂正のマイナスを引いた差し引き
    total_lines: int = 0
    item_count: int = 0
    no_code_lines: int = 0                     # 商品コードが空で構成比に入れなかった行数（TP-BH16-03）
    no_code_qty: float = 0.0                   # その行の数量の合計
    excluded_duplicate_imports: int = 0
    warnings: List[str] = []                   # ありえない出荷日を期間から外した、など（TP-BH13-09）


# --------------------------------------------------------------------------
# W1 サンプル投入・データ準備状況（routers/ops_demo.py）
# --------------------------------------------------------------------------
class DemoSeedIn(BaseModel):
    reset: bool = False            # True: 既存のサンプルセンターを削除して作り直す


class DemoSeedOut(BaseModel):
    center: CenterOut
    created: bool                  # 今回作ったか（False = 既存のサンプルを補って返した）
    seed_version: str
    counts: Dict[str, int] = {}    # activities, cost_pools, locations, shipment_lines, revenue_days, ...


class ReadinessOut(BaseModel):
    """センターに各機能で使うデータがどれだけあるか（画面の「準備状況」表示用）。"""
    center_id: uuid.UUID
    is_demo: bool = False
    activities: int = 0
    cost_pools: int = 0
    locations: int = 0
    quotes: int = 0
    wms_imports: int = 0
    shipments: int = 0
    shipment_lines: int = 0
    ship_days: int = 0
    ship_weeks: int = 0
    first_ship_date: Optional[str] = None
    last_ship_date: Optional[str] = None
    ignored_ship_dates: int = 0      # ありえない出荷日（今日＋14日より先・1990年より前など）で数えなかった日数
    revenue_days: int = 0
    # W2 需要予測
    forecast_params: int = 0
    inventory_snapshots: int = 0
    promo_events: int = 0
    # W9 棚並べ替え: 品目マスタ（容積・危険物区分）の件数
    item_masters: int = 0


# --------------------------------------------------------------------------
# W9 品目マスタ（容積・危険物区分。routers/ops_analytics.py）
# --------------------------------------------------------------------------
class ItemMasterIn(BaseModel):
    item_code: str = Field(min_length=1, max_length=200)
    item_name: Optional[str] = Field(default=None, max_length=500)
    # 空は「容積なし」（1.0 扱い）。上限は CSV 取込（slotting._parse_volume）と同じ（TP-BH4-07）
    unit_volume: Optional[float] = Field(default=None, gt=0, le=_MAX_UNIT_VOLUME, allow_inf_nan=False)
    hazard_flags: Optional[str] = Field(default=None, max_length=200)

    @field_validator("item_code")
    @classmethod
    def _strip_code(cls, v: str) -> str:
        # NUL・制御文字も取り除いてから空・重複を確かめる（"B\x00" は既存の B の更新。TP-BH12-07）
        v = _clean_code(v)
        if not v:
            raise ValueError("商品コードを入れてください")
        return v


class ItemMasterPut(BaseModel):
    rows: List[ItemMasterIn] = Field(default_factory=list, max_length=5000)


class ItemMasterOut(BaseModel):
    """出荷実績のある品目＋品目マスタ。未登録の品目は registered=False・unit_volume=None。"""
    item_code: str
    item_name: Optional[str] = None
    unit_volume: Optional[float] = None
    hazard_flags: Optional[str] = None
    registered: bool = False
    lines: int = 0                 # 出荷回数（行数）
    qty: float = 0.0               # 出荷数
    updated_at: Optional[UtcDateTime] = None


class ItemMasterSkippedOut(BaseModel):
    line: int
    reason: str


class ItemMasterUploadOut(BaseModel):
    rows_read: int = 0
    upserted: int = 0
    skipped: int = 0
    skipped_rows: List[ItemMasterSkippedOut] = []
    encoding: Optional[str] = None
    mapping: Dict[str, Optional[str]] = {}
