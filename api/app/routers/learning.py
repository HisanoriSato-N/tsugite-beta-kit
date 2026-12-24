"""W3 段1 e-learning 受講管理の API（prefix ``/learning``。設計書 §6）。

認証なしの名簿方式。受講者リンク（割当 ID）を知っていれば誰でも回答できる。
社外に配る前にログインの仕組みが必要（画面と設計書に明記）。

    GET    /api/learning/manual-options?q= .................. マニュアル選択（最大100件・クイズの有無）
    POST   /api/learning/learners ........................... 受講者の追加（社員番号の重複は 409）
    GET    /api/learning/learners?team=&active= ............. 名簿
    PATCH  /api/learning/learners/{lid} ..................... 受講者の変更
    DELETE /api/learning/learners/{lid} ..................... 受講者の削除（割当・記録も消える。204・冪等）
    POST   /api/learning/learners/import .................... 名簿 CSV（UTF-8/CP932）
    GET    /api/learning/teams .............................. 班の一覧（在籍者数）
    POST   /api/learning/assignments ........................ 割当（個人・班・全員。重複は already）
    GET    /api/learning/assignments?manual_id=&team=&status=  割当一覧
    GET    /api/learning/assignments/{aid} .................. 受講者用の表示
    DELETE /api/learning/assignments/{aid} .................. 割当の削除（204・冪等）
    GET    /api/learning/assignments/{aid}/quiz ............. 受講者用クイズ（正解・解説なし）
    POST   /api/learning/assignments/{aid}/view ............. 閲覧完了（クイズなしなら修了）
    POST   /api/learning/assignments/{aid}/quiz ............. 回答・サーバー採点（合格で修了）
    GET    /api/learning/assignments/{aid}/certificate ...... 修了証のデータ
    GET    /api/learning/progress?manual_id= ................ マニュアル別の個人の進み具合
    GET    /api/learning/summary?manual_id=&team= ........... 班別の受講率
    GET    /api/learning/pending?manual_id=&overdue_only= ... 未修了の一覧
    POST   /api/learning/reminders/draft .................... 催促文面の作成（送信しない）
    GET    /api/learning/reminders?assignment_id= ........... 作成済みの文面

計算は ``engines/learning.py``（純粋関数）。「今日」は ``_today()`` で取り、エンジンへ渡す
（テストでは monkeypatch）。外部送信（メール・LINE）はしない。催促の status は常に「未接続(skip)」。
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import config
from ..auth import require_manager, require_user, visible_manual_filter
from .. import tenancy
from ..db import AppUser
from ..db import (
    Learner,
    LearningAssignment,
    LearningAttempt,
    LearningReminder,
    Manual,
    get_db,
)
from ..engines import learning as le
from ..engines import wms as wms_engine
from ..schemas_learning import (
    AssignIn,
    AssignmentOut,
    AssignmentStatus,
    AssignResultOut,
    CertificateOut,
    LearnerImportOut,
    LearnerIn,
    LearnerOut,
    LearnerPatch,
    LearnerQuizOut,
    LearnerQuizQuestionOut,
    LearnerViewOut,
    ManualOptionOut,
    QuizAnswerIn,
    QuizQuestionResultOut,
    QuizResultOut,
    ReminderDraftIn,
    ReminderDraftItemOut,
    ReminderDraftOut,
    ReminderOut,
    SkippedLearnerRowOut,
    TeamOut,
    TeamSummaryOut,
)
from ..storage import get_storage, output_quiz_key
from .manuals import _read_json_artifact
from . import ops_shared
from .ops_shared import parse_date_param

router = APIRouter(prefix="/learning", tags=["learning"])
# ログイン必須化：管理側（受講者・割り当て・進み具合・催促）は auth.require_manager。
# 受講者リンク /learn/{割当ID} が使う5つ（割当1件・クイズの取得と送信・視聴の記録・修了証）だけ、ログインなしで使える。
_MANAGER = [Depends(require_manager)]

REMINDER_STATUS = "未接続(skip)"
_LINK_INVALID = "このリンクは無効です"
_MANUAL_NOT_FOUND = "マニュアルが見つかりません"
_LEARNER_NOT_FOUND = "受講者が見つかりません"
_CODE_DUP = "この社員番号はすでに登録されています"
_IMPORT_MAX_ROWS = 5000


_JST = timezone(timedelta(hours=9), "JST")   # ops_quotes._JST と同じ


def _today() -> date:
    """「今日」（日本時間）。テストでは monkeypatch で固定する。

    サーバー（Railway）は UTC なので date.today() だと日本時間 0:00〜8:59 が前日になり、
    修了証番号の修了日・期限切れの判定が1日ずれる（TP-BH2-14）。見積番号（ops_quotes）と同じく JST で決める。
    """
    return _now().astimezone(_JST).date()


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------
# クイズの読み出し（outputs/{manual_id}/quiz.json。無い・壊れているは「クイズなし」）
# --------------------------------------------------------------------------
def _valid_question(q: object) -> bool:
    if not isinstance(q, dict):
        return False
    choices = q.get("choices")
    ai = q.get("answer_index")
    return (
        isinstance(q.get("question"), str) and bool(q["question"].strip())
        and isinstance(choices, list) and len(choices) >= 2
        and isinstance(ai, int) and not isinstance(ai, bool) and 0 <= ai < len(choices)
    )


class _QuizCache:
    """1リクエストの中で同じマニュアルのクイズを何度も読まないための入れ物。"""

    def __init__(self) -> None:
        self._storage = get_storage()
        self._cache: dict[uuid.UUID, list[dict]] = {}

    def questions(self, manual_id: uuid.UUID) -> list[dict]:
        if manual_id not in self._cache:
            data = _read_json_artifact(self._storage, output_quiz_key(str(manual_id)))
            raw = (data or {}).get("questions") if isinstance(data, dict) else None
            self._cache[manual_id] = [q for q in (raw or []) if _valid_question(q)]
        return self._cache[manual_id]

    def has_quiz(self, manual_id: uuid.UUID) -> bool:
        return bool(self.questions(manual_id))


# --------------------------------------------------------------------------
# 読み出しの部品
# --------------------------------------------------------------------------
def _get_learner(db: Session, lid: uuid.UUID) -> Learner:
    """自分の会社の受講者。他社・会社の無い古い行は 404。管理の入口だけで使う。"""
    lr = db.get(Learner, lid)
    if lr is None or lr.tenant_id != tenancy.require_tenant(db):
        raise HTTPException(status_code=404, detail=_LEARNER_NOT_FOUND)
    return lr


def _get_manual(db: Session, mid: uuid.UUID) -> Manual:
    """自分の会社のマニュアル。管理の入口だけで使う。"""
    return tenancy.own_manual(db, mid, f"{_MANUAL_NOT_FOUND}。一覧から選び直してください")


def _get_assignment(db: Session, aid: uuid.UUID) -> tuple[LearningAssignment, Learner, Manual]:
    row = db.execute(
        select(LearningAssignment, Learner, Manual)
        .join(Learner, Learner.id == LearningAssignment.learner_id)
        .join(Manual, Manual.id == LearningAssignment.manual_id)
        .where(LearningAssignment.id == aid)
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail=_LINK_INVALID)
    return row[0], row[1], row[2]


def _status_dict(a: LearningAssignment) -> dict:
    return {"completed_at": a.completed_at, "viewed_at": a.viewed_at, "due_date": a.due_date,
            "answered": a.best_total is not None}


def _status(a: LearningAssignment) -> AssignmentStatus:
    return le.assignment_status(_status_dict(a), today=_today())


def _link(aid: uuid.UUID, base: str = "") -> str:
    return f"{base}/learn/{aid}"


def _assignment_out(a: LearningAssignment, lr: Learner, m: Manual, quiz: _QuizCache) -> AssignmentOut:
    return AssignmentOut(
        id=a.id, manual_id=a.manual_id, manual_title=m.title, learner_id=lr.id,
        learner_name=lr.name, team=lr.team, code=lr.code, active=lr.active,
        due_date=a.due_date, assigned_at=a.assigned_at, viewed_at=a.viewed_at,
        completed_at=a.completed_at, best_score=a.best_score, best_total=a.best_total,
        certificate_no=a.certificate_no, status=_status(a), has_quiz=quiz.has_quiz(a.manual_id),
        link=_link(a.id),
    )


def _assignment_rows(
    db: Session,
    *,
    manual_id: Optional[uuid.UUID] = None,
    team: Optional[str] = None,
    active_only: bool = False,
) -> list[tuple[LearningAssignment, Learner, Manual]]:
    q = (
        select(LearningAssignment, Learner, Manual)
        .join(Learner, Learner.id == LearningAssignment.learner_id)
        .join(Manual, Manual.id == LearningAssignment.manual_id)
        .where(tenancy.learner_filter(db))  # 自分の会社の受講者の割り当てだけ
    )
    if manual_id is not None:
        q = q.where(LearningAssignment.manual_id == manual_id)
    if team is not None:
        q = _team_filter(q, team)
    if active_only:
        q = q.where(Learner.active.is_(True))
    q = q.order_by(Learner.team, Learner.name, Manual.title, LearningAssignment.assigned_at)
    return [(r[0], r[1], r[2]) for r in db.execute(q).all()]


def _team_filter(q, team: str):
    """班で絞る。「（班なし）」は班が空の人。"""
    if team == le.NO_TEAM_LABEL:
        return q.where((Learner.team.is_(None)) | (Learner.team == ""))
    return q.where(Learner.team == team)


def _learner_out(lr: Learner, counts: dict[uuid.UUID, tuple[int, int]]) -> LearnerOut:
    assigned, completed = counts.get(lr.id, (0, 0))
    return LearnerOut(
        id=lr.id, name=lr.name, team=lr.team, code=lr.code, email=lr.email,
        active=lr.active, created_at=lr.created_at, assigned=assigned, completed=completed,
    )


def _assignment_counts(db: Session) -> dict[uuid.UUID, tuple[int, int]]:
    rows = db.execute(
        select(
            LearningAssignment.learner_id,
            func.count(LearningAssignment.id),
            func.count(LearningAssignment.completed_at),
        ).where(LearningAssignment.learner_id.in_(tenancy.own_learner_ids(db)))
        .group_by(LearningAssignment.learner_id)
    ).all()
    return {r[0]: (int(r[1]), int(r[2])) for r in rows}


def _code_taken(db: Session, code: Optional[str], *, exclude: Optional[uuid.UUID] = None) -> bool:
    if not code:
        return False
    # 社員番号は会社の中で重ならない（他社の番号とは比べない。他社の存在を漏らさない）
    q = select(Learner.id).where(Learner.code == code).where(tenancy.learner_filter(db))
    if exclude is not None:
        q = q.where(Learner.id != exclude)
    return db.execute(q).first() is not None


def _commit_or_409(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=_CODE_DUP) from None


def _complete(a: LearningAssignment) -> None:
    """修了にする（修了証番号は修了日＋割当 ID から決まる）。すでに修了なら何もしない。"""
    if a.completed_at is not None:
        return
    a.completed_at = _now()
    a.certificate_no = le.certificate_no(a.id, _today())


def _view_out(a: LearningAssignment, lr: Learner, m: Manual, quiz: _QuizCache) -> LearnerViewOut:
    qs = quiz.questions(a.manual_id)
    return LearnerViewOut(
        assignment_id=a.id, learner_name=lr.name, team=lr.team, manual_id=m.id,
        manual_title=m.title, due_date=a.due_date, status=_status(a), viewed_at=a.viewed_at,
        completed_at=a.completed_at, has_quiz=bool(qs), question_count=len(qs),
        best_score=a.best_score, best_total=a.best_total, certificate_no=a.certificate_no,
        pass_rate=le.PASS_RATE,
    )


# --------------------------------------------------------------------------
# マニュアル選択
# --------------------------------------------------------------------------
@router.get("/manual-options", response_model=list[ManualOptionOut])
def manual_options(q: Optional[str] = Query(default=None, max_length=100),
                   db: Session = Depends(get_db),
                   user: AppUser = Depends(require_user)) -> list[ManualOptionOut]:
    """割当に使うマニュアルの候補（新しい順・最大100件）。q はタイトルの部分一致。

    会社のマニュアルは同じ会社の人にだけ出す（ログインなしは会社の無いものだけ）。
    """
    stmt = (
        select(Manual)
        .where(visible_manual_filter(user))
        .order_by(Manual.created_at.desc(), Manual.title)
        .limit(100)
    )
    if q and q.strip():
        # 「%」「_」も文字そのものとして探す（LIKE のワイルドカードにしない。TP-BH2-18）
        stmt = stmt.where(Manual.title.contains(q.strip(), autoescape=True))
    quiz = _QuizCache()
    out = []
    for m in db.execute(stmt).scalars():
        n = len(quiz.questions(m.id))
        out.append(ManualOptionOut(id=m.id, title=m.title, created_at=m.created_at,
                                   has_quiz=n > 0, question_count=n))
    return out


# --------------------------------------------------------------------------
# 名簿
# --------------------------------------------------------------------------
@router.post("/learners", dependencies=_MANAGER, response_model=LearnerOut, status_code=201)
def create_learner(body: LearnerIn, db: Session = Depends(get_db)) -> LearnerOut:
    if _code_taken(db, body.code):
        raise HTTPException(status_code=409, detail=_CODE_DUP)
    lr = Learner(name=body.name, team=body.team, code=body.code, email=body.email, active=body.active,
                 tenant_id=tenancy.require_tenant(db))
    db.add(lr)
    _commit_or_409(db)
    db.refresh(lr)
    return _learner_out(lr, {})


@router.get("/learners", dependencies=_MANAGER, response_model=list[LearnerOut])
def list_learners(
    team: Optional[str] = Query(default=None, max_length=50),
    active: Optional[bool] = None,
    db: Session = Depends(get_db),
) -> list[LearnerOut]:
    q = select(Learner).where(tenancy.learner_filter(db))  # 自分の会社の名簿だけ
    if team:
        q = _team_filter(q, team)
    if active is not None:
        q = q.where(Learner.active.is_(active))
    q = q.order_by(Learner.team, Learner.name, Learner.created_at)
    counts = _assignment_counts(db)
    return [_learner_out(lr, counts) for lr in db.execute(q).scalars()]


@router.patch("/learners/{learner_id}", dependencies=_MANAGER, response_model=LearnerOut)
def patch_learner(learner_id: uuid.UUID, body: LearnerPatch, db: Session = Depends(get_db)) -> LearnerOut:
    lr = _get_learner(db, learner_id)
    fields = body.model_fields_set
    if "code" in fields and _code_taken(db, body.code, exclude=lr.id):
        raise HTTPException(status_code=409, detail=_CODE_DUP)
    if "name" in fields and body.name is not None:
        lr.name = body.name
    for f in ("team", "code", "email"):
        if f in fields:
            setattr(lr, f, getattr(body, f))
    if "active" in fields and body.active is not None:
        lr.active = body.active
    _commit_or_409(db)
    db.refresh(lr)
    return _learner_out(lr, _assignment_counts(db))


@router.delete("/learners/{learner_id}", dependencies=_MANAGER, status_code=204)
def delete_learner(learner_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    """受講者を消す。割当・受講記録・催促文面も FK の CASCADE で消える。無くても 204。"""
    # 他社の受講者は「無いもの」と同じ（何も消さない・204）
    db.execute(delete(Learner).where(Learner.id == learner_id).where(tenancy.learner_filter(db)))
    db.commit()
    return Response(status_code=204)


@router.post("/learners/import", dependencies=_MANAGER, response_model=LearnerImportOut)
async def import_learners(file: UploadFile = File(...), db: Session = Depends(get_db)) -> LearnerImportOut:
    """名簿 CSV（氏名・班・社員番号・メール）を取り込む。

    社員番号が名簿にある人は上書き（updated）、ない人は追加（created）。ただし名簿にない番号でも、
    同じ氏名・同じ班で社員番号が空の人が1人だけいれば、その人に番号を付けて更新（updated）する。
    社員番号がない行は、同じ氏名・同じ班の人（社員番号の有無を問わない）がすでにいれば飛ばす（二重登録を防ぐ）。
    班の列がない CSV では班で絞らず氏名だけで照合する。同じ氏名が1人ならその人を更新（メール・社員番号を足す）、
    2人以上なら飛ばす（TP-BH17-06）。班の列がある行で社員番号がなく、同じ氏名・同じ班の人がちょうど1人なら、
    メールが違うときだけその人のメールを足す（TP-BH19-07）。同じファイルの前の行が追加・更新した人に
    もう一度当たった行は、黙って上書きせず理由つきで飛ばす（TP-BH19-06）。
    """
    data = await ops_shared.read_upload_limited(file, ops_shared.LEARNER_CSV_MAX_BYTES)  # TP-BH12-09
    headers, rows, encoding, _delim = wms_engine.parse_delimited(data)
    if not headers:
        raise HTTPException(status_code=400, detail="ファイルを読めませんでした。CSV を選んでください")
    mapping = le.map_learner_columns(headers)
    if not mapping["name"]:
        raise HTTPException(
            status_code=400,
            detail="氏名の列が見つかりません。1行目の見出しを「氏名,班,社員番号,メール」にしてください",
        )
    if len(rows) > _IMPORT_MAX_ROWS:
        raise HTTPException(status_code=400, detail=f"行が多すぎます（{_IMPORT_MAX_ROWS:,}行まで）。分けて取り込んでください")
    # メールに当てた列に @ を含む値がなければ外す（「メール配信: 可」で全員が飛ばされない。TP-BH15-09）
    mapping, email_notes = le.check_email_column(rows, mapping)
    good, skipped = le.normalize_learner_rows(rows, mapping)

    existing = list(db.execute(select(Learner).where(tenancy.learner_filter(db))).scalars())
    by_code = {lr.code: lr for lr in existing if lr.code}
    # 社員番号の有無に関係なく、同じ氏名・同じ班の人を照合に入れる（社員番号つきで登録済みの人を
    # 社員番号なしの行で二重登録しない。TP-BH2-13）
    by_name_team = {(lr.name, lr.team or ""): lr for lr in existing}
    # 社員番号が空の人（同じ氏名・班ごと）。番号つきの行で、その番号が名簿になく、同じ氏名・班で
    # 番号が空の人がちょうど1人なら、その人に番号を付けて更新する（TP-BH3-08。番号なしで取り込んだ
    # 名簿のあとに番号つきの名簿を入れても二重にしない）。2人以上なら決められないので新しい人にする。
    codeless: dict[tuple[str, str], list[Learner]] = {}
    for lr in existing:
        if not lr.code:
            codeless.setdefault((lr.name, lr.team or ""), []).append(lr)
    # 班の列がない CSV（「氏名,メール」など）では班が分からないので、班で絞らず氏名だけで照合する。
    # 「班なし」として照合すると、A班の田中さんと一致せず全員が二重に登録される（TP-BH17-06）。
    # 同じ氏名がちょうど1人ならその人を更新し、2人以上なら決められないので飛ばす（新しく足さない）。
    no_team_col = not mapping.get("team")
    by_name: dict[str, list[Learner]] = {}
    for lr in existing:
        by_name.setdefault(lr.name, []).append(lr)
    # 班・社員番号のない照合（氏名だけ・氏名＋班）で、このファイルの前の行がすでに追加・更新した人。
    # その人を「登録済みの人」として2行目でもう一度更新すると、1人目のメールが黙って書き換わる
    # （TP-BH19-06）。ファイルの中で同じ人に2回当たったら、理由つきで飛ばす。
    touched: set[int] = set()
    in_file_dup = "ファイルの中で同じ氏名が2回あります。班か社員番号の列を入れてください"
    # 同じ氏名・同じ班の人（社員番号の有無を問わない）。班の列がある行でちょうど1人なら、
    # その人のメールを足す（TP-BH19-07。案内どおり班の列を入れても必ず飛ばされていた）。
    name_team_all: dict[tuple[str, str], list[Learner]] = {}
    for lr in existing:
        name_team_all.setdefault((lr.name, lr.team or ""), []).append(lr)
    created = updated = 0
    for g in good:
        if no_team_col and (not g["code"] or g["code"] not in by_code):
            same_name = by_name.get(g["name"], [])
            if g["code"]:
                same_name = [x for x in same_name if not x.code]
            if any(id(x) in touched for x in same_name):
                skipped.append({"row": g["row"], "reason": in_file_dup})
                continue
            if len(same_name) >= 2:
                skipped.append({"row": g["row"], "reason": "同じ氏名の人が2人以上いて、どの人か決められません。"
                                "班の列を入れて取り込んでください"})
                continue
            if len(same_name) == 1:
                lr = same_name[0]
                changed = False
                if g["code"]:
                    lr.code = g["code"]
                    by_code[g["code"]] = lr
                    changed = True
                if g["email"] is not None and g["email"] != lr.email:
                    lr.email = g["email"]
                    changed = True
                if changed:
                    updated += 1
                    touched.add(id(lr))
                else:
                    skipped.append({"row": g["row"], "reason": "同じ氏名の人がすでに登録されています"})
                continue
        if g["code"]:
            lr = by_code.get(g["code"])
            if lr is None:
                same = codeless.get((g["name"], g["team"] or ""), [])
                if len(same) == 1:
                    lr = same.pop()
                    lr.code = g["code"]
                    by_code[g["code"]] = lr
            if lr is not None:
                lr.name = g["name"]
                if g["team"] is not None:
                    lr.team = g["team"]
                if g["email"] is not None:
                    lr.email = g["email"]
                by_name_team.setdefault((lr.name, lr.team or ""), lr)
                updated += 1
                continue
        else:
            key = (g["name"], g["team"] or "")
            if key in by_name_team:
                same = name_team_all.get(key, [])
                if any(id(x) in touched for x in same):
                    skipped.append({"row": g["row"], "reason": in_file_dup})
                    continue
                if len(same) == 1 and g["email"] is not None and g["email"] != same[0].email:
                    same[0].email = g["email"]
                    touched.add(id(same[0]))
                    updated += 1
                    continue
                if len(same) >= 2:
                    skipped.append({"row": g["row"], "reason": "同じ氏名・班の人が2人以上いて、どの人か決められません。"
                                    "社員番号の列を入れるか、名簿の［編集］で直してください"})
                    continue
                skipped.append({"row": g["row"], "reason": "同じ氏名・班の人がすでに登録されています"})
                continue
        lr = Learner(name=g["name"], team=g["team"], code=g["code"], email=g["email"], active=True,
                     tenant_id=tenancy.require_tenant(db))
        db.add(lr)
        if g["code"]:
            by_code[g["code"]] = lr
        else:
            codeless.setdefault((g["name"], g["team"] or ""), []).append(lr)
        by_name_team.setdefault((g["name"], g["team"] or ""), lr)
        name_team_all.setdefault((g["name"], g["team"] or ""), []).append(lr)
        by_name.setdefault(g["name"], []).append(lr)
        touched.add(id(lr))
        created += 1
    _commit_or_409(db)
    skipped.sort(key=lambda s: s["row"])
    return LearnerImportOut(
        filename=file.filename, encoding=encoding, rows_read=len(rows), created=created,
        updated=updated, skipped=[SkippedLearnerRowOut(**s) for s in skipped[:100]], mapping=mapping,
        notes=le.learner_import_notes(mapping) + email_notes,
    )


@router.get("/teams", dependencies=_MANAGER, response_model=list[TeamOut])
def list_teams(
    include_inactive: bool = False, db: Session = Depends(get_db),
) -> list[TeamOut]:
    """班の一覧（在籍中の人数）。班が空の人は「（班なし）」。

    include_inactive=True なら休止中の人も数える（名簿の絞り込み用。全員休止の班も出す。TP-BH4-03）。
    """
    q = select(Learner.team, func.count(Learner.id)).where(tenancy.learner_filter(db))
    if not include_inactive:
        q = q.where(Learner.active.is_(True))
    rows = db.execute(q.group_by(Learner.team)).all()
    merged: dict[Optional[str], int] = {}
    for team, n in rows:
        key = (team or "").strip() or None
        merged[key] = merged.get(key, 0) + int(n)
    keys = sorted(merged, key=lambda k: (k is None, k or ""))
    return [TeamOut(team=k, label=le.team_label(k), learners=merged[k]) for k in keys]


# --------------------------------------------------------------------------
# 割当
# --------------------------------------------------------------------------
@router.post("/assignments", dependencies=_MANAGER, response_model=AssignResultOut, status_code=201)
def assign(
    body: AssignIn, db: Session = Depends(get_db), user: AppUser = Depends(require_user)
) -> AssignResultOut:
    """マニュアルを人に割り当てる（個人・班ごと・在籍中の全員を組み合わせ可）。

    すでに割り当て済みの人は already に数え、期限も変えない（何回押しても同じ結果）。
    割り当てられるのは自分の会社のマニュアルだけ（受講者リンクから他社の下書きが見えないように。
    選択肢 /manual-options と同じ範囲）。
    """
    manual = db.get(Manual, body.manual_id)
    if manual is None or manual.tenant_id is None or manual.tenant_id != user.tenant_id:
        raise HTTPException(status_code=404, detail=_MANUAL_NOT_FOUND)
    due = parse_date_param(body.due_date)
    targets: dict[uuid.UUID, None] = {}
    if body.learner_ids:
        found = set(db.execute(select(Learner.id).where(Learner.id.in_(body.learner_ids))
                               .where(tenancy.learner_filter(db))).scalars())  # 他社の人は「見つからない」
        missing = [i for i in body.learner_ids if i not in found]
        if missing:
            raise HTTPException(status_code=404, detail=f"{_LEARNER_NOT_FOUND}（{len(missing)}人）。名簿を読み直してください")
        for i in body.learner_ids:
            targets[i] = None
    if body.team:
        q = _team_filter(select(Learner.id).where(Learner.active.is_(True))
                         .where(tenancy.learner_filter(db)), body.team)
        for i in db.execute(q).scalars():
            targets[i] = None
    if body.all_active:
        for i in db.execute(select(Learner.id).where(Learner.active.is_(True))
                            .where(tenancy.learner_filter(db))).scalars():
            targets[i] = None
    if not targets:
        raise HTTPException(status_code=400, detail="割り当てる人を選んでください")

    existing = {
        a.learner_id: a
        for a in db.execute(
            select(LearningAssignment).where(LearningAssignment.manual_id == body.manual_id)
            .where(LearningAssignment.learner_id.in_(list(targets)))
        ).scalars()
    }
    ids: list[uuid.UUID] = []
    created = already = 0
    for lid in targets:
        a = existing.get(lid)
        if a is not None:
            already += 1
            ids.append(a.id)
            continue
        a = LearningAssignment(id=uuid.uuid4(), manual_id=body.manual_id, learner_id=lid,
                               due_date=due.isoformat() if due else None)
        db.add(a)
        ids.append(a.id)
        created += 1
    db.commit()
    return AssignResultOut(created=created, already=already, assignment_ids=ids)


@router.get("/assignments", dependencies=_MANAGER, response_model=list[AssignmentOut])
def list_assignments(
    manual_id: Optional[uuid.UUID] = None,
    team: Optional[str] = Query(default=None, max_length=50),
    status: Optional[AssignmentStatus] = None,
    db: Session = Depends(get_db),
) -> list[AssignmentOut]:
    if manual_id is not None:
        _get_manual(db, manual_id)  # 他社のマニュアルで絞ろうとしたら 404
    quiz = _QuizCache()
    out = [_assignment_out(a, lr, m, quiz)
           for a, lr, m in _assignment_rows(db, manual_id=manual_id, team=team or None)]
    return [o for o in out if status is None or o.status == status]


@router.get("/assignments/{assignment_id}", response_model=LearnerViewOut)
def get_assignment(assignment_id: uuid.UUID, db: Session = Depends(get_db)) -> LearnerViewOut:
    """受講者用の表示（割当リンクで開くページ）。"""
    a, lr, m = _get_assignment(db, assignment_id)
    return _view_out(a, lr, m, _QuizCache())


@router.delete("/assignments/{assignment_id}", dependencies=_MANAGER, status_code=204)
def delete_assignment(assignment_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    """割当を消す（受講記録・催促文面も消える）。無くても 204。"""
    # 他社の割り当ては「無いもの」と同じ（何も消さない・204）
    db.execute(delete(LearningAssignment).where(LearningAssignment.id == assignment_id)
               .where(LearningAssignment.learner_id.in_(tenancy.own_learner_ids(db))))
    db.commit()
    return Response(status_code=204)


@router.get("/assignments/{assignment_id}/quiz", response_model=LearnerQuizOut)
def get_learner_quiz(assignment_id: uuid.UUID, db: Session = Depends(get_db)) -> LearnerQuizOut:
    """受講者用のクイズ。正解と解説は含めない（採点はサーバー側）。"""
    a, _lr, _m = _get_assignment(db, assignment_id)
    qs = _QuizCache().questions(a.manual_id)
    return LearnerQuizOut(questions=[
        LearnerQuizQuestionOut(question=q["question"], choices=[str(c) for c in q["choices"]])
        for q in qs
    ])


@router.post("/assignments/{assignment_id}/view", response_model=LearnerViewOut)
def mark_viewed(assignment_id: uuid.UUID, db: Session = Depends(get_db)) -> LearnerViewOut:
    """「読み終えた」を記録する。クイズがないマニュアルは、これで修了になる。"""
    a, lr, m = _get_assignment(db, assignment_id)
    quiz = _QuizCache()
    if a.viewed_at is None:
        a.viewed_at = _now()
    db.add(LearningAttempt(assignment_id=a.id, kind="view"))
    if le.completion_rule(quiz.has_quiz(a.manual_id), viewed=True, passed_any=a.completed_at is not None):
        _complete(a)
    db.commit()
    db.refresh(a)
    return _view_out(a, lr, m, quiz)


@router.post("/assignments/{assignment_id}/quiz", response_model=QuizResultOut)
def answer_quiz(assignment_id: uuid.UUID, body: QuizAnswerIn, db: Session = Depends(get_db)) -> QuizResultOut:
    """クイズの回答をサーバーで採点する。80%以上で合格・修了。何回でも受け直せる（最高点を残す）。"""
    a, _lr, _m = _get_assignment(db, assignment_id)
    qs = _QuizCache().questions(a.manual_id)
    if not qs:
        raise HTTPException(status_code=400, detail="このマニュアルにはクイズがありません。「読み終えた」を押すと修了します")
    if len(body.answers) != len(qs) or any(x < 0 for x in body.answers):
        raise HTTPException(status_code=400, detail="すべての問題に答えてください")
    if any(x >= len(q["choices"]) for q, x in zip(qs, body.answers)):
        raise HTTPException(status_code=400, detail="選択肢にない答えがあります。もう一度選んでください")
    try:
        g = le.grade(qs, body.answers)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    db.add(LearningAttempt(assignment_id=a.id, kind="quiz", score=g.score, total=g.total,
                           passed=g.passed, answers_json=list(body.answers)))
    if le.better_score(a.best_score, a.best_total, g.score, g.total):
        a.best_score, a.best_total = g.score, g.total
    # 「読み終えた」記録（viewed_at）は view API だけが付ける。回答しただけでは付けない
    # （本文を読まずに答えた人が、管理画面で「読んだ人」に見えないように。TP-BH11-01）
    if le.completion_rule(True, viewed=a.viewed_at is not None,
                          passed_any=g.passed or a.completed_at is not None):
        _complete(a)
    db.commit()
    db.refresh(a)
    return QuizResultOut(
        score=g.score, total=g.total, passed=g.passed, pass_rate=le.PASS_RATE,
        results=[QuizQuestionResultOut(correct=r.correct, selected=r.selected,
                                       answer_index=r.answer_index, explanation=r.explanation)
                 for r in g.results],
        completed=a.completed_at is not None, certificate_no=a.certificate_no,
        best_score=a.best_score, best_total=a.best_total,
    )


@router.get("/assignments/{assignment_id}/certificate", response_model=CertificateOut)
def certificate(assignment_id: uuid.UUID, db: Session = Depends(get_db)) -> CertificateOut:
    a, lr, m = _get_assignment(db, assignment_id)
    if a.completed_at is None or not a.certificate_no:
        raise HTTPException(status_code=400, detail="まだ修了していません。受講ページで受講を終えてください")
    return CertificateOut(
        assignment_id=a.id, learner_name=lr.name, team=lr.team, manual_title=m.title,
        completed_on=le.certificate_date(a.certificate_no), has_quiz=_QuizCache().has_quiz(a.manual_id),
        score=a.best_score, total=a.best_total, certificate_no=a.certificate_no,
    )


# --------------------------------------------------------------------------
# 進み具合・集計
# --------------------------------------------------------------------------
@router.get("/progress", dependencies=_MANAGER, response_model=list[AssignmentOut])
def progress(manual_id: uuid.UUID, db: Session = Depends(get_db)) -> list[AssignmentOut]:
    """1つのマニュアルの、個人ごとの進み具合。"""
    _get_manual(db, manual_id)
    quiz = _QuizCache()
    return [_assignment_out(a, lr, m, quiz) for a, lr, m in _assignment_rows(db, manual_id=manual_id)]


@router.get("/summary", dependencies=_MANAGER, response_model=list[TeamSummaryOut])
def summary(
    manual_id: Optional[uuid.UUID] = None,
    team: Optional[str] = Query(default=None, max_length=50),
    db: Session = Depends(get_db),
) -> list[TeamSummaryOut]:
    """班別の受講率（割当・修了・受講中・未着手・期限切れ・平均点）。"""
    if manual_id is not None:
        _get_manual(db, manual_id)  # 他社のマニュアルで絞ろうとしたら 404
    rows = [
        {"team": lr.team, **_status_dict(a), "best_score": a.best_score, "best_total": a.best_total}
        for a, lr, _m in _assignment_rows(db, manual_id=manual_id, team=team or None)
    ]
    return [TeamSummaryOut(**s) for s in le.summarize_by_team(rows, today=_today())]


def _pending(
    db: Session, *, manual_id: Optional[uuid.UUID], team: Optional[str], overdue_only: bool,
) -> list[tuple[LearningAssignment, Learner, Manual]]:
    """未修了の割当（在籍中の人だけ）。overdue_only なら期限切れだけ。"""
    out = []
    today = _today()
    for a, lr, m in _assignment_rows(db, manual_id=manual_id, team=team, active_only=True):
        st = le.assignment_status(_status_dict(a), today=today)
        if st == "completed" or (overdue_only and st != "overdue"):
            continue
        out.append((a, lr, m))
    return out


@router.get("/pending", dependencies=_MANAGER, response_model=list[AssignmentOut])
def pending(
    manual_id: Optional[uuid.UUID] = None,
    team: Optional[str] = Query(default=None, max_length=50),
    overdue_only: bool = False,
    db: Session = Depends(get_db),
) -> list[AssignmentOut]:
    """未修了の一覧（在籍中の人だけ。休止中の人は出さない）。"""
    if manual_id is not None:
        _get_manual(db, manual_id)  # 他社のマニュアルで絞ろうとしたら 404
    quiz = _QuizCache()
    return [_assignment_out(a, lr, m, quiz)
            for a, lr, m in _pending(db, manual_id=manual_id, team=team or None, overdue_only=overdue_only)]


# --------------------------------------------------------------------------
# 催促（送信しない）
# --------------------------------------------------------------------------
@router.post("/reminders/draft", dependencies=_MANAGER, response_model=ReminderDraftOut)
def draft_reminders(body: ReminderDraftIn, db: Session = Depends(get_db)) -> ReminderDraftOut:
    """未修了の人への催促文面を作って記録する。送信はしない（status は「未接続(skip)」）。

    同じ割当・同じ日・同じ形式の文面は二重に作らず、作成済みの文面をそのまま返す
    （skipped_same_day に数える）。リンクは base_url → 設定 WEB_BASE_URL → 相対パスの順。
    ただし使い回すのは、今の名前・マニュアル名・期限・リンク（base_url）で作った文面が前と同じ
    ときだけ（TP-BH4-08）。名前を直した・別の URL で開いた等で違うときは、その日の行を新しい
    文面に書き換えて返す（created に数える。UNIQUE(assignment_id, created_on, style) は保つ）。
    """
    if body.manual_id is not None:
        _get_manual(db, body.manual_id)
    base = body.base_url or (config.settings.WEB_BASE_URL or "").rstrip("/")
    today = _today()
    today_s = today.isoformat()
    rows = _pending(db, manual_id=body.manual_id, team=body.team, overdue_only=body.overdue_only)
    existing = {
        r.assignment_id: r
        for r in db.execute(
            select(LearningReminder).where(LearningReminder.created_on == today_s)
            .where(LearningReminder.style == body.style)
            .where(LearningReminder.assignment_id.in_([a.id for a, _lr, _m in rows]))
        ).scalars()
    } if rows else {}
    drafts: list[ReminderDraftItemOut] = []
    created = skipped = 0
    for a, lr, m in rows:
        prev = existing.get(a.id)
        message = le.reminder_message(
            learner_name=lr.name, manual_title=m.title, due_date=a.due_date,
            link=_link(a.id, base), style=body.style,
            overdue=le.assignment_status(_status_dict(a), today=today) == "overdue",
        )
        if prev is not None and prev.message == message:
            skipped += 1
            reused = True
        elif prev is not None:
            prev.message = message   # 名前・リンクなどが変わった: 今日の行を新しい文面にする
            created += 1
            reused = False
        else:
            db.add(LearningReminder(assignment_id=a.id, style=body.style, message=message,
                                    status=REMINDER_STATUS, created_on=today_s))
            created += 1
            reused = False
        drafts.append(ReminderDraftItemOut(
            assignment_id=a.id, learner_name=lr.name, team=lr.team, manual_title=m.title,
            email=lr.email, style=body.style, message=message, status=REMINDER_STATUS, reused=reused,
        ))
    db.commit()
    return ReminderDraftOut(drafts=drafts, created=created, skipped_same_day=skipped)


@router.get("/reminders", dependencies=_MANAGER, response_model=list[ReminderOut])
def list_reminders(assignment_id: Optional[uuid.UUID] = None, db: Session = Depends(get_db)) -> list[ReminderOut]:
    """作成済みの催促文面（新しい順・最大500件）。"""
    if assignment_id is not None:
        tenancy.own_assignment(db, assignment_id)  # 他社の割り当てで絞ろうとしたら 404
    q = (
        select(LearningReminder, Learner.name, Manual.title)
        .join(LearningAssignment, LearningAssignment.id == LearningReminder.assignment_id)
        .join(Learner, Learner.id == LearningAssignment.learner_id)
        .join(Manual, Manual.id == LearningAssignment.manual_id)
        .where(tenancy.learner_filter(db))  # 自分の会社の受講者の催促だけ
        .order_by(LearningReminder.created_at.desc(), LearningReminder.id)
        .limit(500)
    )
    if assignment_id is not None:
        q = q.where(LearningReminder.assignment_id == assignment_id)
    return [
        ReminderOut(id=r.id, assignment_id=r.assignment_id, learner_name=name, manual_title=title,
                    style=r.style, message=r.message, status=r.status, created_on=r.created_on,
                    created_at=r.created_at)
        for r, name, title in db.execute(q).all()
    ]
