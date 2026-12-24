"""AIに質問（出典つき）。

流れ（RAG。新しい部品は足さない）:
  1. その会社の「公開」マニュアルだけを対象に、今の横断検索の索引（search_doc）から
     質問に近い手順を集める（文字の2文字組みの重なりで点を付ける。ベクトルDBは使わない）
  2. 点の高い手順だけ（既定6件）を Claude に渡し、その中身だけで答えを作らせる
  3. 答えには必ず出典（マニュアル名・手順番号・動画の秒数）。出典の無い答えは返さない
     （AI が「見つかった」と言っても、渡した候補にない出典しか無ければ「見当たりません」にする）
  4. 候補が1件も無ければ AI を呼ばずに「マニュアルに見当たりません」と返す（費用0）

ほかの会社のマニュアルは、候補を集める段階で入らない（tenant_id で絞る）。
ベクトルDB を足さない理由は docs/QA_AND_DOC_IMPORT.md に書いた。
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from . import platform_core as pc
from .config import settings
from .db import AppUser, Manual, ManualSection, ManualStep, QaLog, Tenant
from .text_norm import normalize

log = logging.getLogger("logimanual.api.qa")

MAX_QUESTION = 300
TOP_K = 6
DEFAULT_DAILY_LIMIT = 200
NOT_FOUND_ANSWER = "マニュアルに見当たりません。"
JST = timezone(timedelta(hours=9))

# 質問の中で意味の薄い言葉（ひらがなのまとまりのうち、これだけのもの）
_STOP_HIRA = {
    "は", "が", "を", "に", "で", "と", "の", "へ", "や", "も", "か", "な", "ね", "よ",
    "って", "には", "では", "とは", "から", "まで", "ので", "のに", "けど", "です", "ます",
    "ですか", "ますか", "でしょう", "でしょうか", "ください", "どう", "どうやって", "どの",
    "どれ", "どこ", "なに", "なん", "いつ", "だれ", "する", "して", "した", "しますか",
    "すれば", "いい", "よい", "ですか", "とき", "ときは", "ある", "あります", "いる", "なる",
    "ための", "について", "おしえて", "教えて",
}
_KANJI = re.compile(r"[一-鿿々〆ヵヶ]")
_KATA = re.compile(r"[゠-ヿｦ-ﾟ]")
_HIRA = re.compile(r"[぀-ゟ]")
_ALNUM = re.compile(r"[0-9a-zA-Z]")


def _script(ch: str) -> str:
    if _KANJI.match(ch):
        return "kanji"
    if _KATA.match(ch) or ch == "ー":
        return "kata"
    if _HIRA.match(ch):
        return "hira"
    if _ALNUM.match(ch):
        return "alnum"
    return "other"


_HEAD_PARTICLES = sorted(["は", "が", "を", "に", "で", "と", "の", "へ", "や", "も", "って", "には", "では", "とは",
                          "から", "まで"], key=len, reverse=True)
_TAIL_WORDS = sorted(_STOP_HIRA | {"り", "る", "れ", "ろ", "い", "う", "く", "け", "す", "た", "て", "め", "み", "ん",
                                   "ますか", "ません", "ました", "れば", "ったら", "たら", "ない", "なら", "べき"},
                     key=len, reverse=True)


def _strip_hira(text: str) -> str:
    """ひらがなのまとまりの前後の助詞・言い終わり・送りがなを落とす（「はどこに」→「」、「ねじ」→「ねじ」）。"""
    changed = True
    while text and changed:
        changed = False
        for w in _HEAD_PARTICLES:
            if text.startswith(w) and len(text) > len(w):
                text, changed = text[len(w):], True
                break
        for w in _TAIL_WORDS:
            if text.endswith(w):
                text, changed = text[: -len(w)], True
                break
    return text


def query_terms(question: str) -> list[str]:
    """質問を、同じ種類の文字のまとまりに分け、意味のあるまとまりだけを正規化して返す。

    例：「シーラーの温度は？」→ ["しーらー", "温度"]（カタカナはひらがなにそろう）
    """
    s = unicodedata.normalize("NFKC", question or "")
    runs: list[tuple[str, str]] = []
    for ch in s:
        kind = _script(ch)
        if kind == "kata" and ch == "ー" and runs and runs[-1][0] == "hira":
            kind = "hira"  # ひらがなの後ろの長音はひらがなのまとまりに付ける
        if runs and runs[-1][0] == kind:
            runs[-1] = (kind, runs[-1][1] + ch)
        else:
            runs.append((kind, ch))
    out: list[str] = []
    for kind, text in runs:
        if kind == "other":
            continue
        if kind == "hira":
            text = _strip_hira(text)
            if len(text) < 2 or text in _STOP_HIRA:
                continue
        n = normalize(text)
        if n and n not in out:
            out.append(n)
    return out


def grams(term: str) -> list[str]:
    """1つのまとまりを2文字組みに（1文字のまとまりはそのまま）。英数字は語のまま。"""
    if not term:
        return []
    if term.isascii():
        return [term]
    if len(term) <= 2:
        return [term]
    return [term[i:i + 2] for i in range(len(term) - 1)]


@dataclass
class Candidate:
    cid: str
    manual_id: str
    manual_title: str
    step_id: str | None
    step_no: str | None
    step_title: str | None
    t: float | None
    score: float
    text: str  # AI に渡す中身（手順の題名・説明・注意・操作・当たった字幕）
    matched: list[str] = field(default_factory=list)

    def link(self) -> str:
        url = f"/manuals/{self.manual_id}"
        if self.t is not None:
            url += f"?t={int(self.t)}"
        if self.step_id:
            url += f"#step-{self.step_id}"
        return url

    def citation(self) -> dict:
        return {
            "id": self.cid,
            "manual_id": self.manual_id,
            "manual_title": self.manual_title,
            "step_id": self.step_id,
            "step_no": self.step_no,
            "step_title": self.step_title,
            "t": self.t,
            "url": self.link(),
        }


def scoped_manuals(db: Session, tenant_id: uuid.UUID) -> list[Manual]:
    """答えに使ってよいマニュアル：その会社の、公開になっているものだけ。"""
    return list(
        db.execute(
            select(Manual)
            .where(Manual.tenant_id == tenant_id, Manual.status == "published")
            .options(selectinload(Manual.sections).selectinload(ManualSection.steps))
        ).scalars().all()
    )


def _step_text(step: ManualStep, captions: list[str]) -> str:
    parts = [f"題名：{step.title}"]
    if step.description_md:
        parts.append(f"説明：{step.description_md}")
    if step.safety_warning:
        parts.append(f"注意：{step.safety_warning}")
    if step.op_box_md:
        parts.append(f"操作：{step.op_box_md}")
    if step.is_critical:
        parts.append("急所（★）の手順")
    for c in captions[:3]:
        parts.append(f"動画の言葉：{c}")
    return "\n".join(parts)[:1500]


def find_candidates(db: Session, tenant_id: uuid.UUID, question: str, k: int = TOP_K) -> list[Candidate]:
    """質問に近い手順を、その会社の公開マニュアルだけから集めて点の高い順に返す。"""
    terms = query_terms(question)
    qgrams = sorted({g for t in terms for g in grams(t)})
    if not qgrams:
        return []
    manuals = scoped_manuals(db, tenant_id)
    # 索引を読み、手順（または手順の無い箇所はマニュアル）ごとに文字をまとめる
    units: list[dict] = []
    for m in manuals:
        doc = pc.ensure_search_index(db, m)
        by_key: dict[str | None, dict] = {}
        for e in doc:
            key = e.get("step_id")
            u = by_key.setdefault(key, {
                "manual": m, "step_id": key, "step_no": e.get("step_no"), "norm": [], "captions": [],
                "caption_t": None,
            })
            u["norm"].append(e.get("norm") or "")
            if e.get("kind") == "caption":
                u["captions"].append(e)
        units.extend(by_key.values())
    if not units:
        return []
    for u in units:
        u["joined"] = " ".join(u["norm"])
    n = len(units)
    df = {g: sum(1 for u in units if g in u["joined"]) for g in qgrams}
    idf = {g: math.log(1 + n / (1 + df[g])) for g in qgrams}
    total = sum(idf.values()) or 1.0
    scored: list[tuple[float, dict, list[str]]] = []
    for u in units:
        hit = [g for g in qgrams if g in u["joined"]]
        if not hit:
            continue
        cover = sum(idf[g] for g in hit) / total
        # まとまりがそのまま入っていれば少し上げる（2文字組みが離れて当たっただけのものより上へ）
        whole = sum(1 for t in terms if len(t) > 1 and t in u["joined"])
        score = cover + 0.15 * whole
        if cover < 0.34:
            continue
        scored.append((score, u, hit))
    scored.sort(key=lambda x: (-x[0], str(x[1]["manual"].title)))
    out: list[Candidate] = []
    steps_by_id = {
        str(st.id): st for m in manuals for s in m.sections for st in s.steps
    }
    for score, u, hit in scored:
        if len(out) >= k:
            break
        m: Manual = u["manual"]
        step = steps_by_id.get(u["step_id"]) if u["step_id"] else None
        cap_hits = [c for c in u["captions"] if any(g in (c.get("norm") or "") for g in hit)]
        t = None
        if cap_hits and cap_hits[0].get("t") is not None:
            t = float(cap_hits[0]["t"])
        elif step is not None and step.timestamp_sec is not None:
            t = float(step.timestamp_sec)
        if step is not None:
            text = _step_text(step, [c.get("text") or "" for c in cap_hits])
            step_no, step_title = step.step_no or u["step_no"], step.title
        else:
            text = "\n".join(x for x in u["norm"] if x)[:1200]
            step_no, step_title = None, None
        out.append(Candidate(
            cid=f"C{len(out) + 1}", manual_id=str(m.id), manual_title=m.title,
            step_id=str(step.id) if step is not None else None, step_no=step_no, step_title=step_title,
            t=t, score=round(score, 3), text=text, matched=hit,
        ))
    return out


# --------------------------------------------------------------------------
# AI で答えを作る
# --------------------------------------------------------------------------
_ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean", "description": "渡した手順の中に答えがあれば true。無ければ false"},
        "answer": {"type": "string", "description": "答え（日本語・3文以内・やさしい言葉）。found=false なら空文字"},
        "citations": {
            "type": "array",
            "items": {"type": "string"},
            "description": "答えの根拠にした手順の id（C1 など）。found=true なら1つ以上",
        },
    },
    "required": ["found", "answer", "citations"],
}

_SYSTEM = (
    "あなたは現場の作業マニュアルの案内係です。利用者の質問に、渡した手順（C1・C2…）の中身だけで答えます。"
    "手順に書かれていないこと（数値・道具・順番・安全の判断）は、推測で書きません。"
    "答えが手順の中に無いときは found=false にします。"
    "答えは新人や日本語が母語でない作業者にも分かる、短くやさしい言葉で、3文以内にします。"
    "根拠にした手順の id を citations に必ず入れます。"
    "答えは必ず emit_answer の道具で返します。"
)


def qa_model() -> str:
    return os.getenv("QA_MODEL", "") or settings.ANTHROPIC_MODEL


@dataclass
class AiResult:
    found: bool
    answer: str
    citations: list[str]
    input_tokens: int | None = None
    output_tokens: int | None = None


def ai_answer(question: str, candidates: list[Candidate]) -> AiResult:
    """Claude に答えを作らせる。キーが無い・呼べないときは RuntimeError。"""
    if not settings.ANTHROPIC_API_KEY:
        raise RuntimeError("no_key")
    import anthropic  # lazy import

    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
    payload = {
        "question": question,
        "steps": [
            {"id": c.cid, "manual": c.manual_title, "step_no": c.step_no, "content": c.text}
            for c in candidates
        ],
    }
    resp = client.messages.create(
        model=qa_model(),
        max_tokens=800,
        system=_SYSTEM,
        tools=[{"name": "emit_answer", "description": "質問への答え", "input_schema": _ANSWER_SCHEMA}],
        # 新しいモデルでは tool_choice の強制（tool/any）が使えないため auto にし、指示で道具を使わせる
        tool_choice={"type": "auto"},
        messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
    )
    usage = getattr(resp, "usage", None)
    for block in getattr(resp, "content", []) or []:
        if getattr(block, "type", None) == "tool_use":
            inp = getattr(block, "input", None)
            if isinstance(inp, dict):
                return AiResult(
                    found=bool(inp.get("found")),
                    answer=str(inp.get("answer") or "").strip(),
                    citations=[str(x) for x in (inp.get("citations") or [])],
                    input_tokens=getattr(usage, "input_tokens", None),
                    output_tokens=getattr(usage, "output_tokens", None),
                )
    raise RuntimeError("AI から使える答えが返りませんでした")


# 試験で差し替える（本物の AI を呼ばずに確かめるため）
AnswerFn = Callable[[str, list[Candidate]], AiResult]
_answer_fn: AnswerFn = ai_answer


def set_answer_fn(fn: AnswerFn | None) -> None:
    global _answer_fn
    _answer_fn = fn or ai_answer


# --------------------------------------------------------------------------
# 上限
# --------------------------------------------------------------------------
def daily_limit(db: Session, tenant_id: uuid.UUID) -> int:
    t = db.get(Tenant, tenant_id)
    if t is not None and t.qa_daily_limit is not None:
        return max(0, int(t.qa_daily_limit))
    try:
        return max(0, int(os.getenv("QA_DAILY_LIMIT", str(DEFAULT_DAILY_LIMIT))))
    except ValueError:
        return DEFAULT_DAILY_LIMIT


def today_start_utc(now: datetime | None = None) -> datetime:
    """日本時間の今日0時（UTC で返す）。上限は日本時間の1日で数える。"""
    now = now or datetime.now(timezone.utc)
    jst = now.astimezone(JST)
    start = jst.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(timezone.utc)


def used_today(db: Session, tenant_id: uuid.UUID) -> int:
    start = today_start_utc()
    # SQLite（試験）は tz なしで保存されるため、tz を外した値でも比べる
    return int(db.execute(
        select(func.count(QaLog.id)).where(
            QaLog.tenant_id == tenant_id,
            QaLog.created_at >= (start if db.bind is None or db.bind.dialect.name == "postgresql"
                                 else start.replace(tzinfo=None)),
        )
    ).scalar_one())


# --------------------------------------------------------------------------
# 1問を処理する
# --------------------------------------------------------------------------
def ask(db: Session, user: AppUser, question: str) -> dict:
    q = " ".join((question or "").split())[:MAX_QUESTION]
    candidates = find_candidates(db, user.tenant_id, q)
    result: dict[str, Any] = {
        "question": q, "mode": "not_found", "found": False, "answer": NOT_FOUND_ANSWER,
        "citations": [], "related": [], "message": None,
    }
    model = None
    tokens_in = tokens_out = None
    if candidates:
        try:
            r = _answer_fn(q, candidates)
            model = qa_model()
            tokens_in, tokens_out = r.input_tokens, r.output_tokens
            by_id = {c.cid: c for c in candidates}
            cited = [by_id[x] for x in dict.fromkeys(r.citations) if x in by_id]
            if r.found and cited and r.answer:
                result.update(mode="ai", found=True, answer=r.answer,
                              citations=[c.citation() for c in cited])
            else:
                # 見つからない／出典が候補に無い答えは出さない（作り話を防ぐ）
                result.update(mode="not_found", found=False, answer=NOT_FOUND_ANSWER)
                result["related"] = [c.citation() for c in candidates[:3]]
        except RuntimeError as exc:
            no_key = str(exc) == "no_key"
            if not no_key:
                log.warning("qa ai failed: %s", exc)
            result.update(
                mode="search_only", found=False, answer=None,
                related=[c.citation() for c in candidates[:3]],
                message=("AI の答えは今は使えません（設定がありません）。近い手順を出します。" if no_key
                         else "AI の答えを作れませんでした。近い手順を出します。"),
            )
        except Exception:  # noqa: BLE001 - AI の不具合で画面を止めない
            log.warning("qa ai failed", exc_info=True)
            result.update(mode="search_only", found=False, answer=None,
                          related=[c.citation() for c in candidates[:3]],
                          message="AI の答えを作れませんでした。近い手順を出します。")
    row = QaLog(
        tenant_id=user.tenant_id, user_id=user.id, question=q,
        answer=result["answer"], citations=result["citations"] or None, found=result["found"],
        mode=result["mode"], candidate_count=len(candidates), model=model,
        input_tokens=tokens_in, output_tokens=tokens_out,
    )
    db.add(row)
    db.commit()
    result["log_id"] = str(row.id)
    return result
