"""W3 段1 受講管理の入出力スキーマ（Pydantic v2）。schemas.py が大きいので分けた（設計書 §1.4）。

日付は 'YYYY-MM-DD' 文字列。受講者リンクは割当 ID（/learn/{assignment_id}）。
認証なしの名簿方式なので、受講者用の出力（LearnerViewOut・LearnerQuizOut）には
正解・解説・他人の情報を含めない。
"""
from __future__ import annotations

import uuid
from .utc_time import UtcDateTime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from .text_clean import clean_code

AssignmentStatus = Literal["completed", "in_progress", "not_started", "overdue"]
ReminderStyle = Literal["line", "mail"]

NOTICE = (
    "この受講管理はログインなしの名簿方式です。受講リンクを知っている人は誰でも回答できます。"
)


def _blank_to_none(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    v = str(v).strip()
    return v or None


def _clean_to_none(v: Optional[str]) -> Optional[str]:
    """受講者の班・社員番号・メール: NUL・制御文字を取り除いてから空なら None（番号なし）。

    NUL が残ると本番の Postgres では社員番号の重複の確かめ（SELECT）が 500 になり、NUL だけの番号は
    空の番号「」で保存されて2人目が 409 になる（TP-BH13-07。text_clean.clean_code と同じ）。
    """
    if v is None:
        return None
    return clean_code(v) or None


# --------------------------------------------------------------------------
# マニュアル選択
# --------------------------------------------------------------------------
class ManualOptionOut(BaseModel):
    id: uuid.UUID
    title: str
    created_at: UtcDateTime
    has_quiz: bool
    question_count: int = 0


# --------------------------------------------------------------------------
# 名簿
# --------------------------------------------------------------------------
class LearnerIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    team: Optional[str] = Field(default=None, max_length=50)
    code: Optional[str] = Field(default=None, max_length=50)
    email: Optional[str] = Field(default=None, max_length=200)
    active: bool = True

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("氏名を入れてください")
        return v

    @field_validator("team", "code", "email")
    @classmethod
    def _blank(cls, v: Optional[str]) -> Optional[str]:
        return _clean_to_none(v)

    @field_validator("email")
    @classmethod
    def _email(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and "@" not in v:
            raise ValueError("メールの形が正しくありません")
        return v


class LearnerPatch(BaseModel):
    """送った項目だけ変える。班・社員番号・メールは空文字で消せる。"""
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    team: Optional[str] = Field(default=None, max_length=50)
    code: Optional[str] = Field(default=None, max_length=50)
    email: Optional[str] = Field(default=None, max_length=200)
    active: Optional[bool] = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = v.strip()
        if not v:
            raise ValueError("氏名を入れてください")
        return v

    @field_validator("team", "code", "email")
    @classmethod
    def _blank(cls, v: Optional[str]) -> Optional[str]:
        return _clean_to_none(v)

    @field_validator("email")
    @classmethod
    def _email(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and "@" not in v:
            raise ValueError("メールの形が正しくありません")
        return v


class LearnerOut(BaseModel):
    id: uuid.UUID
    name: str
    team: Optional[str] = None
    code: Optional[str] = None
    email: Optional[str] = None
    active: bool
    created_at: UtcDateTime
    assigned: int = 0
    completed: int = 0


class SkippedLearnerRowOut(BaseModel):
    row: int
    reason: str


class LearnerImportOut(BaseModel):
    filename: Optional[str] = None
    encoding: str
    rows_read: int
    created: int
    updated: int
    skipped: List[SkippedLearnerRowOut]
    mapping: dict
    notes: List[str] = []      # 班の列が無い など、取り込み方の知らせ（TP-BH5-13）


class TeamOut(BaseModel):
    team: Optional[str] = None   # None = 班なし
    label: str
    learners: int


# --------------------------------------------------------------------------
# 割当
# --------------------------------------------------------------------------
class AssignIn(BaseModel):
    manual_id: uuid.UUID
    learner_ids: List[uuid.UUID] = Field(default_factory=list, max_length=2000)
    team: Optional[str] = Field(default=None, max_length=50)
    all_active: bool = False
    due_date: Optional[str] = Field(default=None, max_length=10)

    @field_validator("team", "due_date")
    @classmethod
    def _blank(cls, v: Optional[str]) -> Optional[str]:
        return _blank_to_none(v)


class AssignResultOut(BaseModel):
    created: int
    already: int
    assignment_ids: List[uuid.UUID]


class AssignmentOut(BaseModel):
    id: uuid.UUID
    manual_id: uuid.UUID
    manual_title: str
    learner_id: uuid.UUID
    learner_name: str
    team: Optional[str] = None
    code: Optional[str] = None
    active: bool = True
    due_date: Optional[str] = None
    assigned_at: UtcDateTime
    viewed_at: Optional[UtcDateTime] = None
    completed_at: Optional[UtcDateTime] = None
    best_score: Optional[int] = None
    best_total: Optional[int] = None
    certificate_no: Optional[str] = None
    status: AssignmentStatus
    has_quiz: bool
    link: str               # /learn/{id}（画面の origin を前に付けて使う）


class LearnerViewOut(BaseModel):
    """受講者用（割当リンクで開くページ）。他人の情報・正解は含めない。"""
    assignment_id: uuid.UUID
    learner_name: str
    team: Optional[str] = None
    manual_id: uuid.UUID
    manual_title: str
    due_date: Optional[str] = None
    status: AssignmentStatus
    viewed_at: Optional[UtcDateTime] = None
    completed_at: Optional[UtcDateTime] = None
    has_quiz: bool
    question_count: int = 0
    best_score: Optional[int] = None
    best_total: Optional[int] = None
    certificate_no: Optional[str] = None
    pass_rate: float
    notice: str = NOTICE


class LearnerQuizQuestionOut(BaseModel):
    question: str
    choices: List[str]


class LearnerQuizOut(BaseModel):
    questions: List[LearnerQuizQuestionOut]


class QuizAnswerIn(BaseModel):
    answers: List[int] = Field(max_length=200)


class QuizQuestionResultOut(BaseModel):
    correct: bool
    selected: int
    answer_index: int
    explanation: str = ""


class QuizResultOut(BaseModel):
    score: int
    total: int
    passed: bool
    pass_rate: float
    results: List[QuizQuestionResultOut]
    completed: bool
    certificate_no: Optional[str] = None
    best_score: Optional[int] = None
    best_total: Optional[int] = None


class CertificateOut(BaseModel):
    assignment_id: uuid.UUID
    learner_name: str
    team: Optional[str] = None
    manual_title: str
    completed_on: Optional[str] = None
    has_quiz: bool
    score: Optional[int] = None
    total: Optional[int] = None
    certificate_no: str


# --------------------------------------------------------------------------
# 集計・催促
# --------------------------------------------------------------------------
class TeamSummaryOut(BaseModel):
    team: str
    assigned: int
    completed: int
    in_progress: int
    not_started: int
    overdue: int
    completion_rate: float     # 0〜1
    avg_score: Optional[float] = None   # 0〜100（点数なしは None）


class ReminderDraftIn(BaseModel):
    manual_id: Optional[uuid.UUID] = None
    team: Optional[str] = Field(default=None, max_length=50)
    overdue_only: bool = False
    style: ReminderStyle = "line"
    base_url: Optional[str] = Field(default=None, max_length=300)

    @field_validator("team")
    @classmethod
    def _blank(cls, v: Optional[str]) -> Optional[str]:
        return _blank_to_none(v)

    @field_validator("base_url")
    @classmethod
    def _base(cls, v: Optional[str]) -> Optional[str]:
        v = _blank_to_none(v)
        if v is None:
            return None
        if not (v.startswith("http://") or v.startswith("https://")):
            raise ValueError("リンクの頭は http:// か https:// にしてください")
        return v.rstrip("/")


class ReminderDraftItemOut(BaseModel):
    assignment_id: uuid.UUID
    learner_name: str
    team: Optional[str] = None
    manual_title: str
    email: Optional[str] = None
    style: ReminderStyle
    message: str
    status: str
    reused: bool          # 今日すでに作った文面をそのまま返した


class ReminderDraftOut(BaseModel):
    drafts: List[ReminderDraftItemOut]
    created: int
    skipped_same_day: int
    notice: str = "送信はしません。文面をコピーして、いつもの方法で送ってください。"


class ReminderOut(BaseModel):
    id: uuid.UUID
    assignment_id: uuid.UUID
    learner_name: str
    manual_title: str
    style: ReminderStyle
    message: str
    status: str
    created_on: str
    created_at: UtcDateTime
