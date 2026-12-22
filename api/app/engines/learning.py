"""段1 e-learning 受講管理の計算（純粋関数。設計書 §6 W3）。

DB・設定・LLM・時刻は使わない。「今日」は呼び出し側（ルーター）が引数で渡す。

根拠と決めごと:
- 合格ラインは 80%（既存の画面部品 ``ComprehensionQuiz`` の ``PASS_RATE = 0.8`` と同じ）。
  採点はサーバー側で行い、受講者に返す設問には正解・解説を含めない（ルーター側）。
- 修了の条件: クイズがあるマニュアルは「合格」で修了、クイズがないマニュアルは
  「閲覧完了（読み終えた）」で修了。ANTHROPIC_API_KEY がない環境ではクイズが
  作られないため、閲覧完了で修了になる。
- 受講状態: 修了済み → completed、期限 < 今日 で未修了 → overdue、閲覧済み → in_progress、
  それ以外 → not_started。期限ちょうど（== 今日）は期限内。
- 修了証番号は「LM-修了日8桁-割当IDの先頭6桁（大文字）」。同じ入力なら同じ番号（決定論）。
- 催促文面は作るだけで送信しない（外部送信は承認が必要なため、記録＋文面生成まで）。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Iterable, List, Literal, Mapping, Optional, Sequence

PASS_RATE = 0.8
NO_TEAM_LABEL = "（班なし）"
DEFAULT_MINUTES = 5

Status = Literal["completed", "in_progress", "not_started", "overdue"]
Style = Literal["line", "mail"]

_WEEKDAY_JA = "月火水木金土日"


# --------------------------------------------------------------------------
# 採点
# --------------------------------------------------------------------------
@dataclass
class QuestionResult:
    correct: bool
    selected: int
    answer_index: int
    explanation: str = ""


@dataclass
class GradeResult:
    score: int
    total: int
    passed: bool
    results: List[QuestionResult] = field(default_factory=list)


def grade(questions: Sequence[Mapping], answers: Sequence[int]) -> GradeResult:
    """サーバー側採点。

    score = 正解と一致した設問の数、total = 設問数。
    passed = total > 0 かつ score / total ≥ 0.8（80%）。例: 4/5 = 80% は合格、3/5 = 60% は不合格。
    設問0件は採点できないので passed=False。
    answers の長さが設問数と違うときは ValueError（「すべての問題に答えてください」）。
    設問ごとに {correct, selected, answer_index, explanation} を返す。
    """
    if len(answers) != len(questions):
        raise ValueError("すべての問題に答えてください")
    results: List[QuestionResult] = []
    score = 0
    for q, a in zip(questions, answers):
        try:
            key = int(q.get("answer_index", -1))
        except (TypeError, ValueError):
            key = -1
        ok = int(a) == key and key >= 0
        score += 1 if ok else 0
        results.append(QuestionResult(
            correct=ok, selected=int(a), answer_index=key,
            explanation=str(q.get("explanation") or ""),
        ))
    total = len(questions)
    return GradeResult(score=score, total=total, passed=is_passed(score, total), results=results)


def is_passed(score: int, total: int) -> bool:
    """score / total ≥ 0.8 なら合格。total が0なら不合格。

    浮動小数の誤差で 4/5 が 0.79999… にならないよう、整数で score * 10 ≥ total * 8 と比べる。
    """
    if total <= 0:
        return False
    return score * 10 >= total * round(PASS_RATE * 10)


def better_score(best_score: Optional[int], best_total: Optional[int],
                 score: int, total: int) -> bool:
    """新しい点数が、これまでの最高点より良いか（割合で比べる。同率なら設問の多い方）。"""
    if best_score is None or not best_total:
        return True
    if total <= 0:
        return False
    # score/total > best_score/best_total を整数で比べる
    lhs, rhs = score * best_total, best_score * total
    return lhs > rhs or (lhs == rhs and total > best_total)


# --------------------------------------------------------------------------
# 修了・状態
# --------------------------------------------------------------------------
def completion_rule(has_quiz: bool, viewed: bool, passed_any: bool) -> bool:
    """修了したか。クイズありは合格で修了、クイズなしは閲覧完了で修了。"""
    return bool(passed_any) if has_quiz else bool(viewed)


def certificate_no(assignment_id: str | uuid.UUID, completed_on: date) -> str:
    """修了証番号 "LM-20261025-1A2B3C"（修了日＋割当IDの先頭6桁を大文字）。決定論。"""
    hex_id = uuid.UUID(str(assignment_id)).hex
    return f"LM-{completed_on.strftime('%Y%m%d')}-{hex_id[:6].upper()}"


def certificate_date(cert_no: Optional[str]) -> Optional[str]:
    """修了証番号から修了日（YYYY-MM-DD）を取り出す。読めなければ None。"""
    if not cert_no:
        return None
    parts = cert_no.split("-")
    if len(parts) < 3 or len(parts[1]) != 8 or not parts[1].isdigit():
        return None
    d = parts[1]
    try:
        return date(int(d[:4]), int(d[4:6]), int(d[6:])).isoformat()
    except ValueError:
        return None


def _due(a: Mapping) -> Optional[date]:
    v = a.get("due_date")
    if not v:
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def assignment_status(a: Mapping, *, today: date) -> Status:
    """受講状態。

    修了済み（completed_at あり）→ completed、期限 < today かつ未修了 → overdue、
    閲覧済み（viewed_at あり）か確認テストに答えた（answered）→ in_progress、それ以外 → not_started。
    期限ちょうど（== today）は期限内。期限なしは期限切れにならない。
    回答しても viewed_at は付けない（TP-BH11-01）ので、答えただけの人も answered で受講中にする。
    """
    if a.get("completed_at"):
        return "completed"
    due = _due(a)
    if due is not None and due < today:
        return "overdue"
    if a.get("viewed_at") or a.get("answered"):
        return "in_progress"
    return "not_started"


def team_label(team: Optional[str]) -> str:
    t = (team or "").strip()
    return t if t else NO_TEAM_LABEL


def summarize_by_team(rows: Iterable[Mapping], *, today: date) -> List[dict]:
    """班ごとの受講率。

    返す値（班ごと）: 割当数・修了数・受講中・未着手・期限切れ・修了率・平均点。
    - 修了率 = 修了数 / 割当数（割当0は 0.0）。小数4桁で丸める。
    - 平均点 = 点数のある割当の (最高点 / 設問数) の平均を 0〜100 の点で（小数1桁）。点数なしは None。
      マニュアルごとに設問数が違っても比べられるよう、素点ではなく割合で平均する。
    - 班が空の受講者は「（班なし）」にまとめ、一覧の最後に置く。それ以外は班名の順。
    """
    groups: dict[str, dict] = {}
    for r in rows:
        label = team_label(r.get("team"))
        g = groups.setdefault(label, {
            "team": label, "assigned": 0, "completed": 0, "in_progress": 0,
            "not_started": 0, "overdue": 0, "_scores": [],
        })
        g["assigned"] += 1
        g[assignment_status(r, today=today)] += 1
        s, t = r.get("best_score"), r.get("best_total")
        if s is not None and t:
            g["_scores"].append(100.0 * float(s) / float(t))
    out: List[dict] = []
    for label in sorted(groups, key=lambda k: (k == NO_TEAM_LABEL, k)):
        g = groups[label]
        scores = g.pop("_scores")
        g["completion_rate"] = round(g["completed"] / g["assigned"], 4) if g["assigned"] else 0.0
        g["avg_score"] = round(sum(scores) / len(scores), 1) if scores else None
        out.append(g)
    return out


# --------------------------------------------------------------------------
# 催促文面（送信しない）
# --------------------------------------------------------------------------
def due_label(due_date: Optional[str]) -> Optional[str]:
    """'2026-10-31' → '10月31日（土）'。読めなければ元の文字列、空なら None。"""
    if not due_date:
        return None
    try:
        d = date.fromisoformat(str(due_date)[:10])
    except ValueError:
        return str(due_date)
    return f"{d.month}月{d.day}日（{_WEEKDAY_JA[d.weekday()]}）"


def reminder_message(
    *,
    learner_name: str,
    manual_title: str,
    due_date: Optional[str],
    link: str,
    style: Style,
    overdue: bool,
    minutes: int = DEFAULT_MINUTES,
) -> str:
    """催促文面を作る（送信しない）。

    LINE は短く親しみやすく、メールは件名＋本文のていねいな形（社内 CS 基準の2版）。
    どちらにも期限（なければ「お手すきのときに」）・受講リンク・所要時間の目安を必ず入れる。
    期限切れのときは、責める言い方を避けて「期限が過ぎています」と事実だけを伝える。
    """
    name = (learner_name or "").strip() or "受講者"
    title = (manual_title or "").strip() or "作業マニュアル"
    due = due_label(due_date)
    if style == "line":
        if overdue and due:
            lead = f"『{title}』の受講期限（{due}）が過ぎています。"
            ask = "お手すきのときに、下のリンクから見てください"
        else:
            lead = f"『{title}』の受講がまだのようです。"
            ask = f"{due}までに、下のリンクから見てください" if due else "お手すきのときに、下のリンクから見てください"
        return (
            f"{name}さん、おつかれさまです。\n"
            f"{lead}\n"
            f"{ask}（{minutes}分ほどで終わります）。\n"
            f"{link}\n"
            "わからないことがあれば、センターの担当者に声をかけてください。"
        )

    if overdue and due:
        subject = f"【受講期限が過ぎています】{title}（期限 {due}）"
        intro = f"作業マニュアル『{title}』の受講期限（{due}）が過ぎています。お手数ですが、受講をお願いします。"
    else:
        subject = f"【受講のお願い】{title}" + (f"（期限 {due}）" if due else "")
        intro = f"作業マニュアル『{title}』の受講をお願いします。"
    return (
        f"件名：{subject}\n"
        "\n"
        f"{name} 様\n"
        "\n"
        "おつかれさまです。センター管理者です。\n"
        f"{intro}\n"
        "作業の手順と安全の注意点を、みんなでそろえるための受講です。\n"
        "\n"
        f"■ 期限：{due or '特になし（お早めにお願いします）'}\n"
        f"■ 所要時間：{minutes}分ほど\n"
        f"■ 受講ページ：{link}\n"
        "\n"
        "ページを開いて最後まで読み、「読み終えた」を押すと記録されます。\n"
        "確認テストがある場合は、8割以上の正解で修了です。\n"
        "\n"
        "ご不明な点は、センター管理者までご連絡ください。\n"
        "よろしくお願いいたします。"
    )


# --------------------------------------------------------------------------
# 名簿 CSV
# --------------------------------------------------------------------------
_LEARNER_COLS = {
    "name": ("氏名", "名前", "お名前", "name", "氏名(漢字)", "社員名", "作業者名"),
    "team": ("班", "チーム", "所属", "グループ", "team", "group", "部署"),
    "code": ("社員番号", "従業員番号", "番号", "コード", "code", "id", "社員id", "社員コード"),
    "email": ("メール", "メールアドレス", "email", "e-mail", "mail"),
}


def _key(h: str) -> str:
    return h.strip().lower().replace(" ", "").replace("　", "")


# 社員番号の部分一致から外す見出しの語（「電話番号」「郵便番号」などに「番号」が含まれるため）。
_CODE_EXCLUDE = ("電話", "携帯", "tel", "fax", "ファックス", "郵便", "〒", "内線", "口座", "免許",
                 "保険", "マイナンバー", "個人番号", "車両", "ロッカー")
# 班の部分一致から外す見出しの語（「所属コード」「部署番号」など。班には名前の列を使う。TP-BH15-08）。
_TEAM_EXCLUDE = ("コード", "番号", "code", "id", "ｺｰﾄﾞ", "no.", "cd")
# メールの部分一致から外す見出しの語（「メール配信」「メール送信可否」などはアドレスの列ではない。TP-BH15-09）。
_EMAIL_EXCLUDE = ("配信", "送信", "受信", "通知", "可否", "要否", "許可", "希望", "有無", "フラグ", "flag",
                  "設定", "種別", "区分", "登録日", "日時")
# 部分一致に使う語（「番号」「コード」「id」のような短い語は他の項目名に含まれやすいので使わない）。
_CODE_PARTIAL = ("社員番号", "従業員番号", "社員コード", "従業員コード", "社員id", "職員番号", "スタッフ番号")


def map_learner_columns(headers: Sequence[str]) -> dict[str, Optional[str]]:
    """名簿 CSV の見出し → 項目（name・team・code・email）。見つからない項目は None。

    完全一致を優先し、なければ「見出しに語を含む」で探す（例:「氏名（漢字）」）。
    社員番号（code）の部分一致は「社員番号」「従業員番号」などの語だけで探し、電話・FAX・郵便
    などを含む見出しは使わない（「電話番号」が別名「番号」に当たり、電話番号を社員番号として
    保存して、代表番号を共有する2人目が重複で飛ばされる・別人を上書きするのを防ぐ）。
    社員番号の列が無い CSV では code は None。
    班の部分一致は「コード」「番号」「ID」を含む見出しを使わない（「所属コード,所属名」なら所属名。TP-BH15-08）。
    メールの部分一致は「配信」「可否」「通知」などを含む見出しを使わない（TP-BH15-09）。
    班は「班」で始まる見出し（「班名」「班名称」。「班長」は除く）も当てる（TP-BH5-13）。
    """
    norm = {_key(h): h for h in headers}
    out: dict[str, Optional[str]] = {}
    used: set[str] = set()
    for field_, words in _LEARNER_COLS.items():
        hit = None
        for w in words:
            if _key(w) in norm and norm[_key(w)] not in used:
                hit = norm[_key(w)]
                break
        if hit is None:
            partial = _CODE_PARTIAL if field_ == "code" else words
            for h in headers:
                if h in used:
                    continue
                k = _key(h)
                if field_ == "code" and any(_key(x) in k for x in _CODE_EXCLUDE):
                    continue
                if field_ == "team" and any(_key(x) in k for x in _TEAM_EXCLUDE):
                    continue
                if field_ == "email" and any(_key(x) in k for x in _EMAIL_EXCLUDE):
                    continue
                if any(_key(w) in k for w in partial if len(_key(w)) >= 2):
                    hit = h
                    break
                # 「班名」「班名称」など「班」で始まる見出しも班の列（1文字の「班」は部分一致に
                # 使わないため、そのままでは当たらない。TP-BH5-13）。「班長」は人の名前なので外す
                if field_ == "team" and k.startswith("班") and "長" not in k:
                    hit = h
                    break
        out[field_] = hit
        if hit:
            used.add(hit)
    return out


TEAM_COLUMN_MISSING_NOTE = (
    "班の列が見つからなかったので、全員を班なしで取り込みました。班を入れるときは、見出しを「班」にしてください"
)


def learner_import_notes(mapping: Mapping[str, Optional[str]]) -> list[str]:
    """名簿の取り込み結果に出す知らせ（班の列が無いと、全員が「（班なし）」に入るため。TP-BH5-13）。"""
    return [] if mapping.get("team") else [TEAM_COLUMN_MISSING_NOTE]


EMAIL_COLUMN_DROPPED_NOTE = (
    "「{col}」の列にメールアドレス（@ を含む値）がなかったので、メールは空で取り込みました。"
    "メールを入れるときは、見出しを「メールアドレス」にしてください"
)


def check_email_column(
    rows: Sequence[Mapping[str, str]], mapping: Mapping[str, Optional[str]]
) -> tuple[dict[str, Optional[str]], list[str]]:
    """メールに当てた列に @ を含む値が1つもなければ、メールの列ではないとみなして外す（TP-BH15-09）。

    「メール配信: 可/不可」のような列を当てると、全員が「メールの形が正しくありません」で
    飛ばされていた。外したときは知らせ（notes）を返す。@ を含む値が1つでもあれば従来どおり
    （形の違う行だけ飛ばす。TP-BH12-10）。
    """
    out = dict(mapping)
    col = out.get("email")
    if not col:
        return out, []
    if any("@" in (r.get(col) or "") for r in rows):
        return out, []
    if not any((r.get(col) or "").strip() for r in rows):
        return out, []   # 列が空なだけなら、そのまま（メールなしで取り込む）
    out["email"] = None
    return out, [EMAIL_COLUMN_DROPPED_NOTE.format(col=col)]


# 名簿の文字数の上限（schemas_learning.LearnerIn と同じ値）: (項目, 表示名, 上限)
LEARNER_TEXT_LIMITS = (("team", "班", 50), ("code", "社員番号", 50), ("email", "メール", 200))


def normalize_learner_rows(
    rows: Sequence[Mapping[str, str]], mapping: Mapping[str, Optional[str]]
) -> tuple[list[dict], list[dict]]:
    """名簿 CSV の行を整える。返り値は (取り込む行, 飛ばした行[{row, reason}])。

    - 行番号は見出しを1行目として数える（空行は読み込み時に除くため、ずれることがある）。
    - 氏名が空の行は飛ばす。
    - 同じ社員番号がファイル内に2回以上あれば、取り込んだ行のあとの行を飛ばす（飛ばした行の番号は数えない）。
    - 前後の空白は取り除く。空の班・社員番号・メールは None。
    - 長さは API（LearnerIn）と同じ: 班・社員番号は50文字、メールは200文字まで。超えた行は理由を
      つけて飛ばす（保存すると班の絞り込み team=（Query max_length=50）が 422 になり使えないため）。
      氏名は100文字で切る（従来どおり）。
    """
    good: list[dict] = []
    skipped: list[dict] = []
    seen_codes: set[str] = set()

    def get(r: Mapping[str, str], f: str) -> Optional[str]:
        col = mapping.get(f)
        if not col:
            return None
        v = (r.get(col) or "").strip()
        return v or None

    for i, r in enumerate(rows):
        line = i + 2
        name = get(r, "name")
        if not name:
            skipped.append({"row": line, "reason": "氏名が空です"})
            continue
        too_long = next((f"{label}は{limit}文字までです（{len(v)}文字）"
                         for f, label, limit in LEARNER_TEXT_LIMITS
                         if (v := get(r, f)) is not None and len(v) > limit), None)
        if too_long:
            skipped.append({"row": line, "reason": too_long})
            continue
        code = get(r, "code")
        if code is not None:
            if code in seen_codes:
                skipped.append({"row": line, "reason": f"社員番号 {code} がファイルの中で重複しています"})
                continue
        email = get(r, "email")
        if email is not None and "@" not in email:
            skipped.append({"row": line, "reason": "メールの形が正しくありません"})
            continue
        # 番号を「使用済み」にするのは、この行を取り込むと決まってから。飛ばした行の番号で、
        # 下に足した正しい行まで「重複」として飛ばさない（TP-BH12-10）
        if code is not None:
            seen_codes.add(code)
        good.append({"row": line, "name": name[:100], "team": get(r, "team"),
                     "code": code, "email": email})
    return good, skipped
