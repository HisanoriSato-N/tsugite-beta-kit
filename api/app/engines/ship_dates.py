"""出荷日の「ありえる範囲」（TP-BH5-01・03・04・11・12）。純Python・外部 API なし。

WMS の出荷日には、日付なしの代わりの「9999/12/31」、Excel の空の日付によく出る「1900/1/1」、
未来の打ち間違い（2062年）などが混ざる。1行でも入ると、最初〜最後の日で数える値
（準備状況の最終出荷日・週数、月の処理回数の月数、棚最適化の集計日数、需要予測の週次系列）が
桁違いになる。そこで、次の範囲の外の日は「数えない日」として扱う。

    上限 = 今日 + FUTURE_GRACE_DAYS（14日。出荷予定を少し前もって取り込む現場の分。TP-BH4-06 と同じ）
    下限 = max(MIN_PLAUSIBLE_DATE（1990-01-01）, 範囲内の最終日 − PAST_WINDOW_DAYS（約10年）)

根拠: 下限の 1990 年は、WMS の電子データが現場で使われ始めた時期より前で、1900/1/1・0001/01/01
のような「空の日付の代わり」を確実に外せる値。約10年の窓は、需要予測・ABC・棚最適化が見る期間
（最長2年程度）より十分長く、ふつうの取込の過去分は外さない。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Iterable, List, Optional, Tuple

FUTURE_GRACE_DAYS = 14
MIN_PLAUSIBLE_DATE = date(1990, 1, 1)
PAST_WINDOW_DAYS = 3653   # 約10年


def today_jst() -> date:
    """日本時間の今日（サーバーは UTC で動くため）。"""
    return datetime.now(timezone(timedelta(hours=9))).date()


def parse_day(v) -> Optional[date]:
    """'YYYY-MM-DD'（date も可）を date に。読めない値（'(日付なし)' など）は None。"""
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None


def plausible_bounds(days: Iterable[date], *, today: Optional[date] = None) -> Tuple[date, date]:
    """出荷日として数える範囲（下限, 上限。両端を含む）。

    上限は today + FUTURE_GRACE_DAYS。下限は 1990-01-01 と「上限以内の最終日 − 約10年」の遅い方。
    today が None なら日本時間の今日。
    """
    hi = (today or today_jst()) + timedelta(days=FUTURE_GRACE_DAYS)
    latest = max((d for d in days if MIN_PLAUSIBLE_DATE <= d <= hi), default=None)
    lo = MIN_PLAUSIBLE_DATE
    if latest is not None:
        lo = max(lo, latest - timedelta(days=PAST_WINDOW_DAYS))
    return lo, hi


def split_plausible(
    days: Iterable[date], *, today: Optional[date] = None,
) -> Tuple[List[date], List[date]]:
    """日付の列を（数える日, 外す日）に分ける。順番は入力のまま。"""
    ds = list(days)
    lo, hi = plausible_bounds(ds, today=today)
    keep = [d for d in ds if lo <= d <= hi]
    out = [d for d in ds if not (lo <= d <= hi)]
    return keep, out


def ignored_dates_warning(ignored: List[date], *, what: str = "集計") -> str:
    """外した日の知らせ（画面にそのまま出す）。"""
    ex = "・".join(sorted({d.isoformat() for d in ignored})[:3])
    return (f"出荷日がありえない日付（{ex}）の行を、{what}の日数から外しました。"
            "日付を確かめてください")


# --------------------------------------------------------------------------
# 稼働日の数え方（TP-BH11-05・06）
# --------------------------------------------------------------------------
# 平日（月〜金）はいつも稼働日。土曜・日曜は、出荷のあった日に1日でも土曜（日曜）があれば稼働日とする。
# 短い取込（1日分・月〜金の1週間分）を暦日で数えると、端で切れた週末の分だけ1日あたりが多く出る
# （1日100回・平日だけの現場で、1週間分 500回 ÷ 5暦日 × 30.4日 = 3,040回。実際は約2,170回）。
# 稼働日で数え、月（30.4日）・効果を見る日数も同じ稼働日の割合（稼働曜日数 ÷ 7）で直す。
# 土日も出荷がある現場は 7曜日なので、従来の暦日の数え方と同じ値になる。
def work_weekdays(days: Iterable[date]) -> frozenset:
    """稼働する曜日（date.weekday() の 0=月〜6=日）。平日は常に入り、土日は出荷があれば入る。"""
    wd = set(range(5))
    for d in days:
        if d.weekday() >= 5:
            wd.add(d.weekday())
    return frozenset(wd)


def count_work_days(lo: date, hi: date, weekdays: frozenset) -> int:
    """lo〜hi（両端を含む）のうち、稼働する曜日の日数。hi < lo なら 0。"""
    if hi < lo:
        return 0
    total = (hi - lo).days + 1
    full, rest = divmod(total, 7)
    n = full * len(weekdays)
    for i in range(rest):
        if (lo + timedelta(days=full * 7 + i)).weekday() in weekdays:
            n += 1
    return n
