"""SQLAlchemy engine/session and ORM models mapped 1:1 to db/schema.sql.

Column names, types, defaults and CHECK-constrained value sets match the
canonical schema. The schema itself is owned by db/schema.sql (applied at
DB init); these models simply mirror it for read/write.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Generator

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    create_engine,
    func,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
    sessionmaker,
)

from .config import settings

engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


class Base(DeclarativeBase):
    pass


def _uuid_col(**kwargs) -> Mapped[uuid.UUID]:
    # as_uuid=True yields python uuid.UUID objects; default mirrors gen_random_uuid().
    return mapped_column(Uuid(), default=uuid.uuid4, **kwargs)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    videos: Mapped[list["Video"]] = relationship(back_populates="project")


class Video(Base):
    __tablename__ = "videos"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("projects.id", ondelete="CASCADE")
    )
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    duration_sec: Mapped[float | None] = mapped_column(Double)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    fps: Mapped[float | None] = mapped_column(Double)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="uploading")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    project: Mapped["Project | None"] = relationship(back_populates="videos")
    jobs: Mapped[list["Job"]] = relationship(back_populates="video")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    video_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("videos.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, default="queued")
    progress_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stage_detail: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    # アップロード時に入れた題名・フォルダ・タグ・作業者・会社（manual 完成時に引き継ぐ）
    meta_json: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    video: Mapped["Video"] = relationship(back_populates="jobs")
    manuals: Mapped[list["Manual"]] = relationship(back_populates="job")


class Manual(Base):
    __tablename__ = "manuals"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    doc_number: Mapped[str | None] = mapped_column(Text)
    manual_type: Mapped[str] = mapped_column(Text, nullable=False, default="fieldwork")
    language: Mapped[str] = mapped_column(Text, nullable=False, default="ja")
    version: Mapped[str] = mapped_column(Text, nullable=False, default="v1.0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # ---- プラットフォーム化（db/migrations/016_platform.sql）----
    # 会社（テナント）。NULL = 導入前からあるマニュアル（共有URLで誰でも開ける従来の扱い）
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("tenants.id", ondelete="SET NULL")
    )
    folder_site: Mapped[str | None] = mapped_column(Text)      # フォルダ1段目：現場（拠点・ライン）
    folder_process: Mapped[str | None] = mapped_column(Text)   # フォルダ2段目：工程
    tags: Mapped[list | None] = mapped_column(JSON)            # ["設備:シーラー", "言語:vi", ...]
    worker_name: Mapped[str | None] = mapped_column(Text)      # 作業者（ベテラン名）
    # draft（下書き）→ reviewed（確認済み）→ published（公開＝共有URLで誰でも開ける）
    status: Mapped[str] = mapped_column(Text, nullable=False, default="published")
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    reviewed_revision: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    search_doc: Mapped[list | None] = mapped_column(JSON)      # 横断検索の索引（正規化済み）
    search_rev: Mapped[int | None] = mapped_column(Integer)    # 索引を作ったときの revision
    meta_adopted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # ---- 文書からマニュアル（db/migrations/017_qa_and_documents.sql）----
    # video（動画から作成）/ document（PDF・Word・Excel・PowerPoint から作成）
    source_kind: Mapped[str] = mapped_column(Text, nullable=False, default="video")
    # 元の文書の情報（形式・ページ数・ページ画像・手順ごとの元のページと要確認の印）
    source_meta: Mapped[dict | None] = mapped_column(JSON)

    job: Mapped["Job"] = relationship(back_populates="manuals")
    sections: Mapped[list["ManualSection"]] = relationship(
        back_populates="manual", order_by="ManualSection.order_idx"
    )
    glossary_terms: Mapped[list["GlossaryTerm"]] = relationship(back_populates="manual")


class ManualSection(Base):
    __tablename__ = "manual_sections"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    manual_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("manuals.id", ondelete="CASCADE"), nullable=False
    )
    order_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body_md: Mapped[str | None] = mapped_column(Text)

    manual: Mapped["Manual"] = relationship(back_populates="sections")
    steps: Mapped[list["ManualStep"]] = relationship(
        back_populates="section", order_by="ManualStep.order_idx"
    )


class ManualStep(Base):
    __tablename__ = "manual_steps"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    section_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("manual_sections.id", ondelete="CASCADE"), nullable=False
    )
    order_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    step_no: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description_md: Mapped[str | None] = mapped_column(Text)
    timestamp_sec: Mapped[float | None] = mapped_column(Double)
    youtube_url: Mapped[str | None] = mapped_column(Text)
    is_critical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    safety_warning: Mapped[str | None] = mapped_column(Text)
    op_box_md: Mapped[str | None] = mapped_column(Text)

    section: Mapped["ManualSection"] = relationship(back_populates="steps")
    frames: Mapped[list["Frame"]] = relationship(back_populates="step")


class Frame(Base):
    __tablename__ = "frames"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    step_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("manual_steps.id", ondelete="CASCADE"), nullable=False
    )
    timestamp_sec: Mapped[float] = mapped_column(Double, nullable=False)
    storage_key_raw: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key_annotated: Mapped[str | None] = mapped_column(Text)
    sharpness_score: Mapped[float | None] = mapped_column(Double)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)

    step: Mapped["ManualStep"] = relationship(back_populates="frames")
    annotations: Mapped[list["Annotation"]] = relationship(back_populates="frame")


class Annotation(Base):
    __tablename__ = "annotations"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    frame_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("frames.id", ondelete="CASCADE"), nullable=False
    )
    marker_no: Mapped[int | None] = mapped_column(Integer)
    target_label: Mapped[str | None] = mapped_column(Text)
    x: Mapped[int | None] = mapped_column(Integer)
    y: Mapped[int | None] = mapped_column(Integer)
    bbox_x1: Mapped[int | None] = mapped_column(Integer)
    bbox_y1: Mapped[int | None] = mapped_column(Integer)
    bbox_x2: Mapped[int | None] = mapped_column(Integer)
    bbox_y2: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text, nullable=False, default="marker")
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    frame: Mapped["Frame"] = relationship(back_populates="annotations")


class GlossaryTerm(Base):
    __tablename__ = "glossary_terms"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    manual_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("manuals.id", ondelete="CASCADE"), nullable=False
    )
    term: Mapped[str] = mapped_column(Text, nullable=False)
    definition: Mapped[str] = mapped_column(Text, nullable=False)

    manual: Mapped["Manual"] = relationship(back_populates="glossary_terms")


# =====================================================================
# プラットフォーム化：会社・利用者・版・対話の直し・確認チェック
# =====================================================================
class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    # 1日の「AIに質問」の上限（NULL = 既定値 QA_DAILY_LIMIT）
    qa_daily_limit: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AppUser(Base):
    __tablename__ = "app_users"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    # admin（管理者）/ editor（作る人）/ reviewer（確認する人）/ viewer（見る人）
    role: Mapped[str] = mapped_column(Text, nullable=False, default="viewer")
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("app_users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ManualRevision(Base):
    """保存のたびに残す、直す前の中身（元に戻す・誰がいつ何を直したかの記録）。"""
    __tablename__ = "manual_revisions"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    manual_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("manuals.id", ondelete="CASCADE"), nullable=False
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)   # この中身の版
    snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)                   # 何を直したか
    author_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("app_users.id", ondelete="SET NULL")
    )
    author_name: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class EditProposal(Base):
    """対話で直す：AI（または人）が出した変更案。人が「反映」を押すまで本体は変えない。"""
    __tablename__ = "edit_proposals"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    manual_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("manuals.id", ondelete="CASCADE"), nullable=False
    )
    target_kind: Mapped[str] = mapped_column(Text, nullable=False)   # step / section / glossary / manual
    target_id: Mapped[uuid.UUID | None] = mapped_column(Uuid())
    instruction: Mapped[str] = mapped_column(Text, nullable=False)
    before_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    after_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text)
    base_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    # proposed（提案中）/ applied（反映済み）/ rejected（見送り）
    status: Mapped[str] = mapped_column(Text, nullable=False, default="proposed")
    applied_revision: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(Text, nullable=False, default="ai")  # ai / rule
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("app_users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class QaLog(Base):
    """AIに質問の記録。質問・答え・出典・見つからなかったか。後で「検索の記録」に使う。"""
    __tablename__ = "qa_logs"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("app_users.id", ondelete="SET NULL")
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str | None] = mapped_column(Text)
    citations: Mapped[list | None] = mapped_column(JSON)
    found: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # ai（AIが答えた）/ search_only（AIなしで候補だけ）/ not_found（見当たらない）/ error
    mode: Mapped[str] = mapped_column(Text, nullable=False, default="ai")
    candidate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SearchLog(Base):
    """横断検索の言葉の記録。会社ごと。管理者の「検索の記録」画面で使う。"""
    __tablename__ = "search_logs"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("app_users.id", ondelete="SET NULL")
    )
    query: Mapped[str] = mapped_column(Text, nullable=False)
    normalized: Mapped[str] = mapped_column(Text, nullable=False)
    result_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class StepCheck(Base):
    """作業者ごとの「確認済み」チェック（習熟度の集計に使う）。"""
    __tablename__ = "step_checks"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    manual_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("manuals.id", ondelete="CASCADE"), nullable=False
    )
    step_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("manual_steps.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("app_users.id", ondelete="CASCADE"), nullable=False
    )
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (UniqueConstraint("user_id", "step_id"),)


# =====================================================================
# 物流ABC 見積もりエンジン マスタ（P0）— db/schema.sql の対応ブロックをミラー
# =====================================================================
class Center(Base):
    __tablename__ = "centers"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    hourly_rate_jpy: Mapped[int] = mapped_column(Integer, nullable=False, default=1200)
    layout_json: Mapped[dict | None] = mapped_column(JSON)
    # W1: サンプル投入で作った架空センターの目印（中身の版）。NULL = 通常のセンター。
    demo_seed_version: Mapped[str | None] = mapped_column(Text)
    # migration 019: センターの会社。下の表はすべて center_id からたどる（app/tenancy.py）。
    # NULL = 会社の無い古い行（誰にも見せない。運用者が claim-ops-legacy で引き取る）。
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    activities: Mapped[list["Activity"]] = relationship(
        back_populates="center", cascade="all, delete-orphan"
    )
    cost_pools: Mapped[list["CostPool"]] = relationship(
        back_populates="center", cascade="all, delete-orphan"
    )


class Activity(Base):
    __tablename__ = "activities"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    center_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("centers.id", ondelete="CASCADE"), nullable=False
    )
    code: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    uom: Mapped[str] = mapped_column(Text, nullable=False, default="オーダー")
    strain: Mapped[str] = mapped_column(Text, nullable=False, default="normal")
    net_sec: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    allowance_pct: Mapped[float] = mapped_column(Double, nullable=False, default=0.20)
    std_sec: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    material_cost_jpy: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    source_manual_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("manuals.id", ondelete="SET NULL")
    )
    sample_n: Mapped[int | None] = mapped_column(Integer)
    cv: Mapped[float | None] = mapped_column(Double)
    # W5: 費目を振り分ける数値（area_m2・runtime_h・usage・headcount・revenue_jpy・monthly_volume）
    driver_json: Mapped[dict | None] = mapped_column(JSON)
    # W6: 実測（秒の配列）・レイティング係数・必要観測数・観測日時。実測なしは NULL。
    observations_json: Mapped[list | None] = mapped_column(JSON)
    rating: Mapped[float | None] = mapped_column(Double)
    required_n: Mapped[int | None] = mapped_column(Integer)
    observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    center: Mapped["Center"] = relationship(back_populates="activities")


class CostPool(Base):
    __tablename__ = "cost_pools"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    center_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("centers.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    amount_jpy: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    period: Mapped[str | None] = mapped_column(Text)
    alloc_basis: Mapped[str] = mapped_column(Text, nullable=False, default="time")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    center: Mapped["Center"] = relationship(back_populates="cost_pools")


class Quote(Base):
    __tablename__ = "quotes"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    center_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("centers.id", ondelete="CASCADE"), nullable=False
    )
    customer: Mapped[str | None] = mapped_column(Text)
    sheet_json: Mapped[dict | None] = mapped_column(JSON)
    per_unit_cost_jpy: Mapped[float | None] = mapped_column(Double)
    per_unit_price_jpy: Mapped[float | None] = mapped_column(Double)
    total_jpy: Mapped[float | None] = mapped_column(Double)
    margin_pct: Mapped[float | None] = mapped_column(Double)
    cost_ratio: Mapped[float | None] = mapped_column(Double)
    monthly_qty: Mapped[float | None] = mapped_column(Double)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # W4: 未登録で見積から外した作業コード（旧行は NULL → [] として返す）。
    missing_codes: Mapped[list | None] = mapped_column(JSON)

    # W4: 明細は作成時の順（line_no）で返す。旧行（line_no NULL）は id 順。
    lines: Mapped[list["QuoteLine"]] = relationship(
        back_populates="quote",
        cascade="all, delete-orphan",
        order_by="[QuoteLine.line_no, QuoteLine.id]",
    )


class QuoteLine(Base):
    __tablename__ = "quote_lines"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    quote_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("quotes.id", ondelete="CASCADE"), nullable=False
    )
    activity_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("activities.id", ondelete="SET NULL")
    )
    label: Mapped[str] = mapped_column(Text, nullable=False)
    occurrences: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    unit_rate_jpy: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    planned_sec: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    amount_jpy: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    # W4: 明細の作業コード（PICK-CASE など）と並び順（1始まり）。旧行は NULL。
    code: Mapped[str | None] = mapped_column(Text)
    line_no: Mapped[int | None] = mapped_column(Integer)
    # TP-BH20-04: 見積を作ったときの作業の標準時間（秒）。旧行は NULL（内訳書は予定秒 ÷ 回数）。
    std_sec: Mapped[float | None] = mapped_column(Double)

    quote: Mapped["Quote"] = relationship(back_populates="lines")


# =====================================================================
# ④ WMS連携（AI柔軟マッピング）— db/schema.sql の対応ブロックをミラー
# =====================================================================
class WmsImport(Base):
    __tablename__ = "wms_imports"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    center_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("centers.id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[str | None] = mapped_column(Text)
    encoding: Mapped[str | None] = mapped_column(Text)
    delimiter: Mapped[str | None] = mapped_column(Text)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="done")
    mapped_by: Mapped[str | None] = mapped_column(Text)
    mapping_json: Mapped[dict | None] = mapped_column(JSON)
    summary_json: Mapped[dict | None] = mapped_column(JSON)
    # W7: 取込ファイルの SHA-256（旧行は NULL）。同じセンターに同じ値があれば二重取込。
    file_sha256: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    shipments: Mapped[list["Shipment"]] = relationship(
        back_populates="wms_import", cascade="all, delete-orphan"
    )


class Shipment(Base):
    __tablename__ = "shipments"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    import_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("wms_imports.id", ondelete="CASCADE"), nullable=False
    )
    center_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("centers.id", ondelete="CASCADE"), nullable=False
    )
    ship_date: Mapped[str | None] = mapped_column(Text)
    order_no: Mapped[str | None] = mapped_column(Text)
    store_code: Mapped[str | None] = mapped_column(Text)
    carrier_code: Mapped[str | None] = mapped_column(Text)
    # W8: センターの出荷を期間で読む索引（migration 013）
    __table_args__ = (Index("idx_shipments_center_date", "center_id", "ship_date"),)

    wms_import: Mapped["WmsImport"] = relationship(back_populates="shipments")
    lines: Mapped[list["ShipmentLine"]] = relationship(
        back_populates="shipment", cascade="all, delete-orphan"
    )


class ShipmentLine(Base):
    __tablename__ = "shipment_lines"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False
    )
    item_code: Mapped[str | None] = mapped_column(Text)
    item_name: Mapped[str | None] = mapped_column(Text)
    qty: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    uom: Mapped[str | None] = mapped_column(Text)
    wrap_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    insert_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    split_unit: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    location_code: Mapped[str | None] = mapped_column(Text)
    worker_code: Mapped[str | None] = mapped_column(Text)
    lot: Mapped[str | None] = mapped_column(Text)
    expiry: Mapped[str | None] = mapped_column(Text)
    # W8: 品目ごとの集計の索引（migration 013）
    __table_args__ = (Index("idx_shipment_lines_item", "item_code"),)

    shipment: Mapped["Shipment"] = relationship(back_populates="lines")


class Location(Base):
    __tablename__ = "locations"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    center_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("centers.id", ondelete="CASCADE"), nullable=False
    )
    code: Mapped[str] = mapped_column(Text, nullable=False)
    zone: Mapped[str | None] = mapped_column(Text)
    aisle: Mapped[str | None] = mapped_column(Text)
    bay: Mapped[str | None] = mapped_column(Text)
    level: Mapped[int | None] = mapped_column(Integer)
    position: Mapped[int | None] = mapped_column(Integer)
    storage_type: Mapped[str] = mapped_column(Text, nullable=False, default="case")
    io_distance: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    hazard_flags: Mapped[str | None] = mapped_column(Text)
    x: Mapped[float | None] = mapped_column(Double)
    y: Mapped[float | None] = mapped_column(Double)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DailyRevenue(Base):
    __tablename__ = "daily_revenues"
    # schema.sql・005_revenue.sql・_DDL の UNIQUE (center_id, date) と同じ（TP-BH2-12）
    __table_args__ = (UniqueConstraint("center_id", "date"),)

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    center_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("centers.id", ondelete="CASCADE"), nullable=False
    )
    date: Mapped[str] = mapped_column(Text, nullable=False)
    amount_jpy: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)



# =====================================================================
# W2 段4 需要予測 — db/migrations/008_forecast.sql をミラー
# =====================================================================
class ForecastItemParams(Base):
    __tablename__ = "forecast_item_params"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    center_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("centers.id", ondelete="CASCADE"), nullable=False
    )
    item_code: Mapped[str] = mapped_column(Text, nullable=False)
    item_name: Mapped[str | None] = mapped_column(Text)
    on_hand: Mapped[float | None] = mapped_column(Double)
    on_order_json: Mapped[list | None] = mapped_column(JSON)
    lead_time_weeks: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    lot_size: Mapped[float] = mapped_column(Double, nullable=False, default=1.0)
    unit_price_jpy: Mapped[float | None] = mapped_column(Double)
    sec_per_unit: Mapped[float | None] = mapped_column(Double)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (UniqueConstraint("center_id", "item_code"),)


class InventorySnapshot(Base):
    __tablename__ = "inventory_snapshots"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    center_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("centers.id", ondelete="CASCADE"), nullable=False
    )
    item_code: Mapped[str] = mapped_column(Text, nullable=False)
    date: Mapped[str] = mapped_column(Text, nullable=False)
    on_hand: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    stockout: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("center_id", "item_code", "date"),)


class PromoEvent(Base):
    __tablename__ = "promo_events"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    center_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("centers.id", ondelete="CASCADE"), nullable=False
    )
    item_code: Mapped[str | None] = mapped_column(Text)
    week_start: Mapped[str] = mapped_column(Text, nullable=False)
    intensity: Mapped[float] = mapped_column(Double, nullable=False, default=100.0)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# =====================================================================
# W9 段3 棚並べ替えの精度 — db/migrations/014_item_master.sql をミラー
# =====================================================================
class ItemMaster(Base):
    __tablename__ = "item_masters"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    center_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("centers.id", ondelete="CASCADE"), nullable=False
    )
    item_code: Mapped[str] = mapped_column(Text, nullable=False)
    item_name: Mapped[str | None] = mapped_column(Text)
    unit_volume: Mapped[float | None] = mapped_column(Double)   # 未登録は NULL（COI では 1.0）
    hazard_flags: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("center_id", "item_code"),
        Index("idx_item_masters_center", "center_id"),
    )


# =====================================================================
# W3 段1 e-learning 受講管理（名簿方式）— db/migrations/009_learning.sql をミラー
# 削除は FK の ON DELETE CASCADE に任せる（relationship は持たない。ルーターは
# delete() 文で消すので、ORM が子の外部キーを NULL にしようとして失敗することはない）。
# =====================================================================
class Learner(Base):
    __tablename__ = "learners"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    team: Mapped[str | None] = mapped_column(Text)
    code: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # migration 019: 受講者の会社。割り当て・回答・催促は learner_id からたどる。
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(), ForeignKey("tenants.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        # 社員番号は会社の中で重ならない（他社が同じ番号を使える。重複のエラーで他社の存在を漏らさない）
        Index("uq_learners_tenant_code", "tenant_id", "code", unique=True),
        Index("idx_learners_tenant", "tenant_id"),
        Index("idx_learners_team", "team"),
    )


class LearningAssignment(Base):
    __tablename__ = "learning_assignments"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    manual_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("manuals.id", ondelete="CASCADE"), nullable=False
    )
    learner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("learners.id", ondelete="CASCADE"), nullable=False
    )
    due_date: Mapped[str | None] = mapped_column(Text)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    viewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    best_score: Mapped[int | None] = mapped_column(Integer)
    best_total: Mapped[int | None] = mapped_column(Integer)
    certificate_no: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (UniqueConstraint("manual_id", "learner_id"),)


class LearningAttempt(Base):
    __tablename__ = "learning_attempts"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("learning_assignments.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)  # 'view' | 'quiz'
    score: Mapped[int | None] = mapped_column(Integer)
    total: Mapped[int | None] = mapped_column(Integer)
    passed: Mapped[bool | None] = mapped_column(Boolean)
    answers_json: Mapped[list | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class LearningReminder(Base):
    __tablename__ = "learning_reminders"

    id: Mapped[uuid.UUID] = _uuid_col(primary_key=True)
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("learning_assignments.id", ondelete="CASCADE"), nullable=False
    )
    style: Mapped[str] = mapped_column(Text, nullable=False, default="line")  # 'line' | 'mail'
    message: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="未接続(skip)")
    created_on: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (UniqueConstraint("assignment_id", "created_on", "style"),)


def get_db() -> Generator:
    """FastAPI dependency yielding a session, closed after the request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# --------------------------------------------------------------------------
# TP-BH8-08: 保存の手前で文字の NUL を取り除く（本番 Postgres は NUL を入れられず 500 になる）
# --------------------------------------------------------------------------
from sqlalchemy import event as _sa_event  # noqa: E402
from sqlalchemy import inspect as _sa_inspect  # noqa: E402
from sqlalchemy.orm import Session as _Session  # noqa: E402

from .text_clean import strip_nul as _strip_nul  # noqa: E402


@_sa_event.listens_for(_Session, "before_flush")
def _strip_nul_before_flush(session, _flush_context, _instances) -> None:  # noqa: ANN001
    """新しく足す行・変えた行の文字の列（JSON の中も）から NUL を消す。

    取込（CSV）は app.engines.wms.parse_delimited で先に消しているが、JSON の本文など
    ほかの入口も同じ扱いにするための最後の守り。SQLite と Postgres で結果がそろう。
    """
    for obj in list(session.new) + list(session.dirty):
        try:
            mapper = _sa_inspect(obj).mapper
        except Exception:  # noqa: BLE001 - ORM 以外は触らない
            continue
        for attr in mapper.column_attrs:
            key = attr.key
            val = obj.__dict__.get(key)
            if val is None or not isinstance(val, (str, dict, list)):
                continue
            cleaned = _strip_nul(val)
            if cleaned is not val:
                setattr(obj, key, cleaned)
