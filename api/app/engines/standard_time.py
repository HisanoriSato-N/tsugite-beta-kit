"""IE標準時間エンジン（JIS Z 8141:5502 準拠）。

    標準時間 = 正味時間 × (1 + 余裕率)
    正味時間 = 観測時間の代表値 × レイティング係数

余裕率は4区分（作業/職場/人的/疲労）で構成し、疲労余裕だけを作業強度で
可変にする（軽〜中作業=15〜20%、重量物・冷凍庫内など高負荷=20〜30%）。

動画/ストップウォッチの反復観測からは、変動係数CVで必要観測数を機械判定し
「サンプル十分性」を返す（n = (z·s / (a·x̄))²）。すべて純粋関数。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional

# 余裕率の既定内訳（作業4% + 職場4% + 人的4% + 疲労）。疲労のみ作業強度で可変。
_BASE_ALLOWANCE = 0.04 + 0.04 + 0.04  # 0.12（作業強度に依らない固定部分）
_FATIGUE_BY_STRAIN = {
    "light": 0.04,   # 軽作業      → 合計 0.16
    "normal": 0.08,  # 中作業      → 合計 0.20（既定）
    "heavy": 0.16,   # 重量物      → 合計 0.28
    "cold": 0.18,    # 冷凍庫内等  → 合計 0.30
}
DEFAULT_ALLOWANCE_PCT = _BASE_ALLOWANCE + _FATIGUE_BY_STRAIN["normal"]  # 0.20


def allowance_for_strain(strain: str) -> float:
    """作業強度から余裕率を返す（未知値は normal 相当にフォールバック）。"""
    return round(_BASE_ALLOWANCE + _FATIGUE_BY_STRAIN.get(strain, _FATIGUE_BY_STRAIN["normal"]), 4)


def standard_time(net_sec: float, allowance_pct: float) -> float:
    """正味時間と余裕率から見積用の標準時間（秒）を返す。"""
    net = max(0.0, float(net_sec))
    allow = max(0.0, float(allowance_pct))
    return round(net * (1.0 + allow), 3)


def target_time(net_sec: float, min_alpha_pct: float = 0.05) -> float:
    """改善目標値（正味＋最小α）。余裕込み標準時間とは別に保持し、
    余裕の既得権化を防ぐ（改善対象に標準時間そのものを使わないIE実務）。"""
    return round(max(0.0, float(net_sec)) * (1.0 + max(0.0, float(min_alpha_pct))), 3)


# 必要観測数の下限。1回だけでは標本標準偏差 s が出せず、n = (z·s/(a·x̄))² を計算できない
# （s=0 と置くと「1回で十分」と誤判定する。TP-BH7-07・13）。ばらつきを測るには最低2回要る。
MIN_OBSERVATIONS = 2

# 必要観測数の上限（頭打ち）。相対精度 a をごく小さくすると n = (z·s/(a·x̄))² が桁あふれ
# （OverflowError）するか、DB の INTEGER（上限 約21億）に入らない値になる（TP-BH8-07）。
# 100万回は現場で測れる回数を大きく超えるので、これ以上の差は「足りない」の判定に影響しない。
REQUIRED_N_MAX = 1_000_000
# 相対精度の下限（API の入力検証で使う）。0.1% より細かい精度は実測で意味を持たない。
REL_PRECISION_MIN = 0.001


@dataclass
class Observation:
    """反復観測の集計結果と、標準時間設定に足る観測数かの判定。"""

    net_sec: float          # 正味時間 = 平均観測時間 × レイティング係数
    mean_sec: float         # 生の平均観測時間
    stdev_sec: float        # 標本標準偏差
    cv: float               # 変動係数 = stdev / mean
    sample_n: int           # 実観測数
    required_n: int         # 95%信頼・相対精度 a で必要な観測数
    sufficient: bool        # sample_n >= required_n


def observe(
    observations: List[float],
    *,
    rating: float = 1.0,
    rel_precision: float = 0.05,
    z: float = 1.96,
) -> Optional[Observation]:
    """反復サイクルの観測時間列から正味時間と観測十分性を算出する。

    - 正味時間 = 平均観測時間 × レイティング係数
    - 必要観測数 n = (z · s / (a · x̄))²（a=相対精度, z=1.96で95%信頼）
    - 必要観測数は REQUIRED_N_MAX（100万回）で頭打ち（桁あふれ・INTEGER 列に入らない値を防ぐ。
      TP-BH8-07）。
    - 必要観測数は少なくとも MIN_OBSERVATIONS（2回）。1回だけではばらつき s が分からないので、
      その回の値が正しいかを判定できない（sufficient=False。TP-BH7-07・13）。
    観測が空、または平均が0のときは None（判定不能）。
    """
    vals = [float(v) for v in observations if isinstance(v, (int, float)) and v > 0]
    if not vals:
        return None
    n = len(vals)
    mean = sum(vals) / n
    if mean <= 0:
        return None
    if n >= 2:
        var = sum((v - mean) ** 2 for v in vals) / (n - 1)  # 標本分散
        stdev = math.sqrt(var)
    else:
        stdev = 0.0
    cv = stdev / mean if mean else 0.0
    required: float = 1
    if stdev > 0 and rel_precision > 0:
        ratio = z * stdev / (rel_precision * mean)
        # 2乗する前に上限と比べる（float の ** は桁あふれで OverflowError になる）
        if not math.isfinite(ratio) or ratio > math.sqrt(REQUIRED_N_MAX):
            required = REQUIRED_N_MAX
        else:
            required = math.ceil(ratio * ratio)
    required = min(REQUIRED_N_MAX, max(MIN_OBSERVATIONS, int(required)))
    return Observation(
        net_sec=round(mean * float(rating), 3),
        mean_sec=round(mean, 3),
        stdev_sec=round(stdev, 3),
        cv=round(cv, 4),
        sample_n=n,
        required_n=int(required),
        sufficient=n >= int(required),
    )


# 余裕率の目安（JIS Z 8141 の余裕の考え方に沿い、物流の実務で使われる範囲）。
# 下限 16% = 軽作業（作業4% + 職場4% + 人的4% + 疲労4%）、上限 30% = 冷凍庫内など高負荷。
ALLOWANCE_MIN, ALLOWANCE_MAX = 0.16, 0.30


def allowance_warning(allowance_pct: float) -> Optional[str]:
    """余裕率が目安（16〜30%）の外なら日本語の注意を返す。範囲内なら None。

    根拠: 標準時間 = 正味時間 × (1 + 余裕率)（JIS Z 8141:5502）。余裕率は作業・職場・人的・
    疲労の4区分の合計で、軽作業 16% 〜 高負荷 30% が目安（本モジュールの _FATIGUE_BY_STRAIN）。
    目安の外でも保存は止めない（現場の事情で外れることがあるため、確認を促すだけ）。
    浮動小数の誤差で境界値（0.16・0.30）を外と判定しないよう、% の小数2桁で比べる。
    """
    pct = round(float(allowance_pct) * 100, 2)
    lo, hi = round(ALLOWANCE_MIN * 100, 2), round(ALLOWANCE_MAX * 100, 2)
    shown = f"{pct:g}"
    if pct < lo:
        return (
            f"余裕率 {shown}% は目安（16〜30%）より低めです。"
            "疲労や準備の時間が入っているか確認してください"
        )
    if pct > hi:
        return (
            f"余裕率 {shown}% は目安（16〜30%）より高めです。"
            "手待ちやムダな動きが含まれていないか確認してください"
        )
    return None


def observation_warnings(obs: Observation, allowance_pct: float) -> List[str]:
    """観測結果と余裕率から、画面に出す注意の一覧を作る（純関数）。

    - 余裕率が 16〜30% の外 → allowance_warning() の文
    - 観測数が必要数に足りない → 「あと n 回測ると確かになります」
      （必要観測数 n = ⌈(z·s / (a·x̄))²⌉。z=1.96 で 95% 信頼、a = 相対精度）
    - 観測が1回だけ → ばらつきが分からず判定できないので「あと n 回以上測ってください」
    """
    out: List[str] = []
    w = allowance_warning(allowance_pct)
    if w:
        out.append(w)
    if not obs.sufficient:
        more = obs.required_n - obs.sample_n
        if obs.sample_n < MIN_OBSERVATIONS:
            out.append(
                f"観測が {obs.sample_n} 回だけなので、ばらつきが分からず回数が足りているか判定できません。"
                f"あと {more} 回以上測ってください"
            )
            return out
        out.append(
            f"観測が {obs.sample_n} 回で、必要な {obs.required_n} 回に足りません。"
            f"あと {more} 回測ると確かになります"
        )
    return out
