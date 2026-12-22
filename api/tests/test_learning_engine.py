"""W3 受講管理エンジン（engines/learning.py）の単体テスト。設計書 §6 のテスト観点。"""
from __future__ import annotations

import uuid
from datetime import date

import pytest

from app.engines import learning as le

TODAY = date(2026, 10, 25)


def _qs(n: int) -> list[dict]:
    return [
        {"question": f"Q{i}", "choices": ["A", "B", "C"], "answer_index": i % 3, "explanation": f"E{i}"}
        for i in range(n)
    ]


def _right(qs, k: int) -> list[int]:
    """先頭 k 問を正解、残りを不正解にした回答。"""
    return [q["answer_index"] if i < k else (q["answer_index"] + 1) % 3 for i, q in enumerate(qs)]


# --------------------------------------------------------------------------
# 採点
# --------------------------------------------------------------------------
@pytest.mark.parametrize("n,k,passed", [(5, 4, True), (5, 3, False), (10, 10, True), (10, 8, True),
                                        (10, 7, False), (3, 2, False), (3, 3, True)])
def test_grade_pass_boundary(n, k, passed):
    qs = _qs(n)
    g = le.grade(qs, _right(qs, k))
    assert (g.score, g.total, g.passed) == (k, n, passed)
    assert [r.correct for r in g.results] == [i < k for i in range(n)]
    assert g.results[0].explanation == "E0" and g.results[0].answer_index == qs[0]["answer_index"]


def test_grade_zero_questions_not_passed():
    g = le.grade([], [])
    assert (g.score, g.total, g.passed) == (0, 0, False)


def test_grade_length_mismatch_raises():
    with pytest.raises(ValueError):
        le.grade(_qs(3), [0, 1])


def test_is_passed_has_no_float_error():
    assert le.is_passed(4, 5) and le.is_passed(8, 10) and not le.is_passed(79, 100)
    assert not le.is_passed(0, 0)


def test_better_score():
    assert le.better_score(None, None, 0, 5)
    assert le.better_score(3, 5, 4, 5)
    assert not le.better_score(4, 5, 3, 5)
    assert not le.better_score(4, 5, 4, 5)


# --------------------------------------------------------------------------
# 修了・状態
# --------------------------------------------------------------------------
def test_completion_rule():
    assert le.completion_rule(False, viewed=True, passed_any=False)
    assert not le.completion_rule(False, viewed=False, passed_any=False)
    assert not le.completion_rule(True, viewed=True, passed_any=False)
    assert le.completion_rule(True, viewed=False, passed_any=True)


def test_certificate_no_is_deterministic():
    aid = uuid.UUID("1a2b3c4d-0000-4000-8000-000000000000")
    n1 = le.certificate_no(aid, date(2026, 10, 25))
    assert n1 == "LM-20261025-1A2B3C"
    assert le.certificate_no(str(aid), date(2026, 10, 25)) == n1
    assert le.certificate_date(n1) == "2026-10-25"
    assert le.certificate_date("xx") is None and le.certificate_date(None) is None


@pytest.mark.parametrize("row,expected", [
    ({"completed_at": "x", "due_date": "2026-10-01"}, "completed"),
    ({"due_date": "2026-10-24"}, "overdue"),
    ({"due_date": "2026-10-24", "viewed_at": "x"}, "overdue"),
    ({"due_date": "2026-10-25"}, "not_started"),          # 期限ちょうどは期限内
    ({"due_date": "2026-10-25", "viewed_at": "x"}, "in_progress"),
    ({"due_date": None}, "not_started"),                  # 期限なし
    ({"due_date": None, "viewed_at": "x"}, "in_progress"),
    ({"due_date": "壊れた値"}, "not_started"),
])
def test_assignment_status(row, expected):
    assert le.assignment_status(row, today=TODAY) == expected


def test_summarize_by_team():
    rows = [
        {"team": "A班", "completed_at": "x", "best_score": 4, "best_total": 5},
        {"team": "A班", "viewed_at": "x"},
        {"team": "A班", "due_date": "2026-10-01"},
        {"team": "B班", "completed_at": "x", "best_score": 10, "best_total": 10},
        {"team": "B班", "completed_at": "x", "best_score": 3, "best_total": 5},
        {"team": None},
        {"team": "  "},
    ]
    out = le.summarize_by_team(rows, today=TODAY)
    assert [o["team"] for o in out] == ["A班", "B班", le.NO_TEAM_LABEL]
    a, b, none = out
    assert (a["assigned"], a["completed"], a["in_progress"], a["not_started"], a["overdue"]) == (3, 1, 1, 0, 1)
    assert a["completion_rate"] == round(1 / 3, 4) and a["avg_score"] == 80.0
    assert b["completion_rate"] == 1.0 and b["avg_score"] == 80.0   # (100 + 60) / 2
    assert none["assigned"] == 2 and none["completion_rate"] == 0.0 and none["avg_score"] is None


def test_summarize_by_team_empty():
    assert le.summarize_by_team([], today=TODAY) == []


# --------------------------------------------------------------------------
# 催促文面
# --------------------------------------------------------------------------
@pytest.mark.parametrize("style", ["line", "mail"])
@pytest.mark.parametrize("overdue", [False, True])
def test_reminder_message_has_due_and_link(style, overdue):
    link = "https://example.test/learn/abc"
    msg = le.reminder_message(learner_name="山田", manual_title="ピッキング手順",
                              due_date="2026-10-31", link=link, style=style, overdue=overdue)
    assert link in msg and "10月31日（土）" in msg and "ピッキング手順" in msg and "5分" in msg
    if style == "mail":
        assert msg.startswith("件名：") and "山田 様" in msg and "センター管理者" in msg
    else:
        assert msg.startswith("山田さん") and "件名" not in msg
    if overdue:
        assert "過ぎています" in msg


@pytest.mark.parametrize("style", ["line", "mail"])
def test_reminder_message_without_due(style):
    msg = le.reminder_message(learner_name="", manual_title="", due_date=None,
                              link="/learn/x", style=style, overdue=False)
    assert "/learn/x" in msg and "None" not in msg


def test_due_label():
    assert le.due_label("2026-10-25") == "10月25日（日）"
    assert le.due_label(None) is None
    assert le.due_label("来週") == "来週"


# --------------------------------------------------------------------------
# 名簿 CSV
# --------------------------------------------------------------------------
def test_map_learner_columns():
    m = le.map_learner_columns(["社員番号", "氏名（漢字）", "班", "メールアドレス"])
    assert m == {"name": "氏名（漢字）", "team": "班", "code": "社員番号", "email": "メールアドレス"}
    assert le.map_learner_columns(["商品", "数量"])["name"] is None


def test_normalize_learner_rows():
    mapping = {"name": "氏名", "team": "班", "code": "社員番号", "email": "メール"}
    rows = [
        {"氏名": " 山田 ", "班": "A班", "社員番号": "001", "メール": ""},
        {"氏名": "", "班": "A班", "社員番号": "002", "メール": ""},
        {"氏名": "佐藤", "班": "", "社員番号": "001", "メール": ""},
        {"氏名": "鈴木", "班": "B班", "社員番号": "", "メール": "bad"},
        {"氏名": "高橋", "班": "B班", "社員番号": "", "メール": "t@example.test"},
    ]
    good, skipped = le.normalize_learner_rows(rows, mapping)
    assert [g["name"] for g in good] == ["山田", "高橋"]
    assert good[0]["team"] == "A班" and good[0]["code"] == "001" and good[0]["email"] is None
    assert good[1]["code"] is None and good[1]["email"] == "t@example.test"
    assert [s["row"] for s in skipped] == [3, 4, 5]
