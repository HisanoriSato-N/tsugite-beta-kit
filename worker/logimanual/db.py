"""SQLAlchemy engine/session + ORM models matching db/schema.sql exactly.

Table & column names are the canonical contract shared with api/web. The worker
never issues DDL; the schema is owned by db/schema.sql.
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Iterator, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Integer,
    Text,
    create_engine,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
    sessionmaker,
)

from .config import settings


class Base(DeclarativeBase):
    pass


def _uuid_pk():
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


# --------------------------------------------------------------------------- #
# ORM models
# --------------------------------------------------------------------------- #
class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped["DateTime"] = mapped_column(DateTime(timezone=True), server_default=func.now())

    videos: Mapped[list["Video"]] = relationship(back_populates="project")


class Video(Base):
    __tablename__ = "videos"

    id: Mapped[uuid.UUID] = _uuid_pk()
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE")
    )
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[Optional[int]] = mapped_column(BigInteger)
    duration_sec: Mapped[Optional[float]] = mapped_column(Double)
    width: Mapped[Optional[int]] = mapped_column(Integer)
    height: Mapped[Optional[int]] = mapped_column(Integer)
    fps: Mapped[Optional[float]] = mapped_column(Double)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="uploading")
    created_at: Mapped["DateTime"] = mapped_column(DateTime(timezone=True), server_default=func.now())

    project: Mapped[Optional[Project]] = relationship(back_populates="videos")
    jobs: Mapped[list["Job"]] = relationship(back_populates="video")

    __table_args__ = (
        CheckConstraint("status IN ('uploading','uploaded','failed')", name="videos_status_chk"),
    )


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    video_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("videos.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, default="queued")
    progress_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stage_detail: Mapped[Optional[str]] = mapped_column(Text)
    error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped["DateTime"] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped["DateTime"] = mapped_column(DateTime(timezone=True), server_default=func.now())

    video: Mapped[Video] = relationship(back_populates="jobs")
    manuals: Mapped[list["Manual"]] = relationship(back_populates="job")

    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','extracting','transcribing','structuring',"
            "'annotating','verifying','rendering','done','failed')",
            name="jobs_status_chk",
        ),
    )


class Manual(Base):
    __tablename__ = "manuals"

    id: Mapped[uuid.UUID] = _uuid_pk()
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    doc_number: Mapped[Optional[str]] = mapped_column(Text)
    manual_type: Mapped[str] = mapped_column(Text, nullable=False, default="fieldwork")
    language: Mapped[str] = mapped_column(Text, nullable=False, default="ja")
    version: Mapped[str] = mapped_column(Text, nullable=False, default="v1.0")
    created_at: Mapped["DateTime"] = mapped_column(DateTime(timezone=True), server_default=func.now())

    job: Mapped[Job] = relationship(back_populates="manuals")
    sections: Mapped[list["ManualSection"]] = relationship(
        back_populates="manual", order_by="ManualSection.order_idx"
    )
    glossary: Mapped[list["GlossaryTerm"]] = relationship(back_populates="manual")

    __table_args__ = (
        CheckConstraint("manual_type IN ('screen','fieldwork')", name="manuals_type_chk"),
    )


class ManualSection(Base):
    __tablename__ = "manual_sections"

    id: Mapped[uuid.UUID] = _uuid_pk()
    manual_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("manuals.id", ondelete="CASCADE"), nullable=False
    )
    order_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[Optional[str]] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body_md: Mapped[Optional[str]] = mapped_column(Text)

    manual: Mapped[Manual] = relationship(back_populates="sections")
    steps: Mapped[list["ManualStep"]] = relationship(
        back_populates="section", order_by="ManualStep.order_idx"
    )


class ManualStep(Base):
    __tablename__ = "manual_steps"

    id: Mapped[uuid.UUID] = _uuid_pk()
    section_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("manual_sections.id", ondelete="CASCADE"), nullable=False
    )
    order_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    step_no: Mapped[Optional[str]] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description_md: Mapped[Optional[str]] = mapped_column(Text)
    timestamp_sec: Mapped[Optional[float]] = mapped_column(Double)
    youtube_url: Mapped[Optional[str]] = mapped_column(Text)
    is_critical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    safety_warning: Mapped[Optional[str]] = mapped_column(Text)
    op_box_md: Mapped[Optional[str]] = mapped_column(Text)

    section: Mapped[ManualSection] = relationship(back_populates="steps")
    frames: Mapped[list["Frame"]] = relationship(back_populates="step")


class Frame(Base):
    __tablename__ = "frames"

    id: Mapped[uuid.UUID] = _uuid_pk()
    step_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("manual_steps.id", ondelete="CASCADE"), nullable=False
    )
    timestamp_sec: Mapped[float] = mapped_column(Double, nullable=False)
    storage_key_raw: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key_annotated: Mapped[Optional[str]] = mapped_column(Text)
    sharpness_score: Mapped[Optional[float]] = mapped_column(Double)
    width: Mapped[Optional[int]] = mapped_column(Integer)
    height: Mapped[Optional[int]] = mapped_column(Integer)

    step: Mapped[ManualStep] = relationship(back_populates="frames")
    annotations: Mapped[list["Annotation"]] = relationship(back_populates="frame")


class Annotation(Base):
    __tablename__ = "annotations"

    id: Mapped[uuid.UUID] = _uuid_pk()
    frame_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("frames.id", ondelete="CASCADE"), nullable=False
    )
    marker_no: Mapped[Optional[int]] = mapped_column(Integer)
    target_label: Mapped[Optional[str]] = mapped_column(Text)
    x: Mapped[Optional[int]] = mapped_column(Integer)
    y: Mapped[Optional[int]] = mapped_column(Integer)
    bbox_x1: Mapped[Optional[int]] = mapped_column(Integer)
    bbox_y1: Mapped[Optional[int]] = mapped_column(Integer)
    bbox_x2: Mapped[Optional[int]] = mapped_column(Integer)
    bbox_y2: Mapped[Optional[int]] = mapped_column(Integer)
    source: Mapped[Optional[str]] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text, nullable=False, default="marker")
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    frame: Mapped[Frame] = relationship(back_populates="annotations")

    __table_args__ = (
        CheckConstraint("source IN ('ocr','llm')", name="annotations_source_chk"),
        CheckConstraint("kind IN ('marker','danger','mask')", name="annotations_kind_chk"),
    )


class GlossaryTerm(Base):
    __tablename__ = "glossary_terms"

    id: Mapped[uuid.UUID] = _uuid_pk()
    manual_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("manuals.id", ondelete="CASCADE"), nullable=False
    )
    term: Mapped[str] = mapped_column(Text, nullable=False)
    definition: Mapped[str] = mapped_column(Text, nullable=False)

    manual: Mapped[Manual] = relationship(back_populates="glossary")


# --------------------------------------------------------------------------- #
# Engine / session helpers
# --------------------------------------------------------------------------- #
_engine = None
_SessionLocal = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(settings.database_url, pool_pre_ping=True, future=True)
    return _engine


def get_sessionmaker() -> sessionmaker:
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    return _SessionLocal


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope: commit on success, rollback on error."""
    session = get_sessionmaker()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
