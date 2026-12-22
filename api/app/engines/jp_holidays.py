"""日本の繁忙・休業期（年末年始・GW・お盆）の週判定（W2 需要予測の特徴量）。

物流の出荷は、祝日そのものより「長い休みの前後」で大きく動く（休み前の積み増し・
休み中の減少）。そこで個々の祝日表は持たず、毎年ほぼ同じ時期に来る3つの長期休暇だけを
規則で判定する。年ごとの祝日表を持たない規則ベースなので、年の更新は不要。

- 年末年始（ny）: 12/22〜12/31 または 1/1〜1/4
- GW（gw）: 4/28〜5/6
- お盆（obon）: 8/10〜8/16

その週（月曜〜日曜の7日）に1日でも入れば 1、入らなければ 0。
DB・設定・時刻は使わない純粋関数。
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Dict

# (名前, [(開始 月*100+日, 終了 月*100+日), ...])
_PERIODS = {
    "ny": [(1222, 1231), (101, 104)],
    "gw": [(428, 506)],
    "obon": [(810, 816)],
}
HOLIDAY_KEYS = ("ny", "gw", "obon")
HOLIDAY_LABELS = {"ny": "年末年始", "gw": "GW", "obon": "お盆"}


def holiday_flags(week_start: date) -> Dict[str, int]:
    """その週（week_start から7日）に繁忙・休業期が1日でも入れば1。

    week_start が月曜でなくても、その日から7日間で判定する（呼び出し側で月曜に揃える）。
    例: 2025-12-29 の週 → ny=1、2026-05-04 の週 → gw=1、2026-08-10 の週 → obon=1。
    """
    flags = {k: 0 for k in HOLIDAY_KEYS}
    for i in range(7):
        d = week_start + timedelta(days=i)
        k = d.month * 100 + d.day
        for name, spans in _PERIODS.items():
            if any(lo <= k <= hi for lo, hi in spans):
                flags[name] = 1
    return flags


def holiday_label(week_start: date) -> str:
    """画面表示用の短い名前（複数あれば「・」でつなぐ。なければ空文字）。"""
    f = holiday_flags(week_start)
    return "・".join(HOLIDAY_LABELS[k] for k in HOLIDAY_KEYS if f[k])
