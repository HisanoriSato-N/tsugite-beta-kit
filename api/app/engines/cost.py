"""物流ABC フルコスト原価エンジン。

物流ABCの標準手順「集める→振り分ける→割る」に沿い、費目（原価プール）を
労務ドライバで配賦して時間あたり総原価（チャージレート）を出す。

    間接費率 = Σ(間接費目) ÷ Σ(労務費目)          （労務時間割＝人件費割）
    チャージレート(円/時) = 平均時給 × (1 + 間接費率)
    アクティビティ単価 = 標準時間(時) × チャージレート + 資材費

労務費目が無い場合は間接費を配賦できないため間接費率0（＝直接時給のまま）。
資材費はアクティビティ個別（material_cost_jpy）で持ち二重計上しない。

W5 で費目別配賦 ``allocate()`` を足した（alloc_basis・period を反映）。``charge_rate`` と
``activity_unit_cost`` は互換のため残す（全費目が作業時間基準なら両者の単価は完全一致）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date as _date
from typing import Iterable, Literal, Mapping, Optional

from . import ship_dates

# 間接費率の分子に入れる費目（労務以外）。material も施設共通の消耗品費として
# 間接に含める（アクティビティ個別の資材費とは別レイヤ）。
_INDIRECT_KINDS = {"space", "equipment", "material", "overhead"}


@dataclass
class ChargeRate:
    labor_rate_jpy: float      # 直接時給（円/時）
    overhead_ratio: float      # 間接費率
    full_rate_jpy: float       # フルコスト時間単価（円/時）
    labor_pool_jpy: float      # 労務費目の合計（配賦の分母）
    indirect_pool_jpy: float   # 間接費目の合計（配賦の分子）


def charge_rate(hourly_rate_jpy: float, cost_pools: Iterable[Mapping]) -> ChargeRate:
    """平均時給と費目一覧からフルコストの時間単価を算出する。

    cost_pools は ``{"kind": str, "amount_jpy": float}`` を持つ dict/ORM 相当の
    反復可能。kind は labor/space/equipment/material/overhead。
    """
    labor = 0.0
    indirect = 0.0
    for p in cost_pools:
        kind = p["kind"] if isinstance(p, Mapping) else getattr(p, "kind", "")
        amt = p["amount_jpy"] if isinstance(p, Mapping) else getattr(p, "amount_jpy", 0.0)
        amt = float(amt or 0.0)
        if not math.isfinite(amt):
            continue  # 壊れた値（inf・NaN）の費目は計算から外す（TP-BH9-07。allocate と同じ）
        if kind == "labor":
            labor += amt
        elif kind in _INDIRECT_KINDS:
            indirect += amt
    ratio = (indirect / labor) if labor > 0 else 0.0
    base = float(hourly_rate_jpy or 0.0)
    return ChargeRate(
        labor_rate_jpy=round(base, 2),
        overhead_ratio=round(ratio, 4),
        full_rate_jpy=round(base * (1.0 + ratio), 2),
        labor_pool_jpy=round(labor, 2),
        indirect_pool_jpy=round(indirect, 2),
    )


def activity_unit_cost(std_sec: float, full_rate_jpy: float, material_cost_jpy: float = 0.0) -> float:
    """1処理あたりのフルコスト単価（円）。標準時間×時間単価＋資材費。"""
    labor = max(0.0, float(std_sec)) / 3600.0 * max(0.0, float(full_rate_jpy))
    return round(labor + max(0.0, float(material_cost_jpy)), 4)


# ==========================================================================
# W5: 費目別配賦（物流ABC「集める→振り分ける→割る」の「振り分ける」）
# ==========================================================================
# 設計書 §7。費目ごとに alloc_basis（配賦の基準）どおり各作業へ振り分ける。
#
#   1. 全費目を月額にそろえる（monthly_amount）。
#   2. 労務費（kind=labor）は配賦の分母。基準は見ない。
#   3. basis=time の間接費は時間単価へ上乗せ:
#        時間上乗せ率 = Σ(time 基準の間接費＋代替分) ÷ Σ労務費（労務費0なら0）
#        時間単価     = 時給 × (1 + 時間上乗せ率)
#   4. basis≠time の費目は各作業のドライバー値 d_a の比で配賦:
#        配賦額_a = 月額 × d_a ÷ Σd、1回あたり上乗せ_a = 配賦額_a ÷ 月の処理回数_a
#   5. Σd=0、またはドライバー値>0 の作業に月の処理回数がない → その費目は時間基準へ回す
#      （fallback_time）。注記で知らせる。
#   6. 作業の単価 = 標準時間(時) × 時間単価 + Σ上乗せ + 資材費
#   7. 全費目が time（または代替）のとき、単価は既存 activity_unit_cost と完全一致する。
# 配賦の基準 → driver_json のキー
BASIS_DRIVER_KEY = {
    "area": "area_m2",
    "runtime": "runtime_h",
    "usage": "usage",
    "headcount": "headcount",
    "revenue": "revenue_jpy",
}
# 画面・注記で使う言い方（専門用語を避ける）
BASIS_LABEL = {
    "time": "作業時間",
    "area": "面積",
    "runtime": "稼働時間",
    "usage": "使用量",
    "headcount": "人数",
    "revenue": "売上",
}
_DRIVER_NOTE_LABEL = {
    "area": "棚の面積",
    "runtime": "機械の稼働時間",
    "usage": "資材の使用量",
    "headcount": "作業の人数",
    "revenue": "作業ごとの売上",
}
# M1: 作業へ直接振り分けた費目の基準回数（月の処理回数）がこれ未満なら、1回あたりの上乗せが
# 大きく出るので注記する（例: 地代家賃 ¥1,125/月 ÷ 18回 = ¥62.5/回）。月100回 ≒ 平日1日5回。
LOW_VOLUME_THRESHOLD = 100
LOW_VOLUME_NOTE = "基準の回数が少ないため単価が高く出ています"

DRIVER_KEYS = ("area_m2", "runtime_h", "usage", "headcount", "revenue_jpy", "monthly_volume")

# 期間 → 月額への倍率。日額は working_days（既定22日）を掛ける。
PERIOD_FACTOR = {
    None: 1.0, "": 1.0, "monthly": 1.0, "月": 1.0, "月額": 1.0,
    "annual": 1.0 / 12.0, "年": 1.0 / 12.0, "年額": 1.0 / 12.0,
    "weekly": 52.0 / 12.0, "週": 52.0 / 12.0, "週額": 52.0 / 12.0,
}
_DAILY = {"daily", "日", "日額"}
DEFAULT_WORKING_DAYS = 22
DAYS_PER_MONTH = 30.4  # 取込期間の日数 → 月数（365.25 ÷ 12 ≒ 30.4）


def period_known(period: Optional[str]) -> bool:
    """period が月額換算できる既知の値か。"""
    p = period.strip() if isinstance(period, str) else period
    return p in PERIOD_FACTOR or p in _DAILY


def monthly_amount(
    amount_jpy: float, period: Optional[str], *, working_days: int = DEFAULT_WORKING_DAYS
) -> float:
    """費目を月額にそろえる。

    年額 ÷12、週額 ×52/12、日額 ×稼働日数（既定22日）。知らない period は月額とみなす
    （呼び出し側 ``allocate`` が注記で知らせる）。全費目が同じ period なら比率は変わらない。
    """
    amt = max(0.0, float(amount_jpy or 0.0))
    p = period.strip() if isinstance(period, str) else period
    if p in _DAILY:
        return amt * float(working_days)
    return amt * PERIOD_FACTOR.get(p, 1.0)


@dataclass
class ActivityDriver:
    """配賦の入力になる作業1件。

    key: 結果を引くための一意キー（ルーターは作業 ID を渡す）。code は表示・見積の突き合わせ用。
    monthly_volume: 月の処理回数（driver_json.monthly_volume → WMS 実績 → None）。
    drivers: driver_json の数値（area_m2・runtime_h・usage・headcount・revenue_jpy）。
    """

    key: str
    code: Optional[str]
    name: str
    std_sec: float
    material_cost_jpy: float = 0.0
    monthly_volume: Optional[float] = None
    drivers: Mapping[str, float] = field(default_factory=dict)


@dataclass
class PoolAllocation:
    pool_id: Optional[str]
    pool_name: str
    kind: str
    basis: str
    monthly_jpy: float
    method: Literal["labor", "time", "driver", "fallback_time"]
    note: Optional[str]
    shares: list = field(default_factory=list)  # [{key, code, name, driver_value, share, monthly_jpy, per_occurrence_jpy}]


@dataclass
class Allocation:
    hourly_rate_jpy: float
    labor_monthly_jpy: float
    indirect_monthly_jpy: float
    time_overhead_ratio: float
    time_rate_jpy: float
    pools: list
    per_activity: dict  # key → {code, name, std_sec, monthly_volume, time_cost_jpy, surcharge_jpy, material_jpy, unit_cost_jpy, low_volume, low_volume_note}
    notes: list


def _field(p, name: str, default=None):
    if isinstance(p, Mapping):
        return p.get(name, default)
    return getattr(p, name, default)


def _finite_amount(v) -> bool:
    try:
        return math.isfinite(float(v or 0.0))
    except (TypeError, ValueError):
        return True  # 数でない値は monthly_amount が従来どおり扱う


def _num(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    return f if f > 0 else 0.0


def allocate(
    hourly_rate_jpy: float,
    pools: Iterable,
    activities: list,
    *,
    working_days: int = DEFAULT_WORKING_DAYS,
) -> Allocation:
    """費目を基準どおりに各作業へ振り分け、作業ごとのフルコスト単価を返す（式は上のコメント）。

    pools は kind・name・amount_jpy・period・alloc_basis（任意で id）を持つ dict/ORM 相当。
    kind が labor/space/equipment/material/overhead 以外の費目は既存 charge_rate と同じく無視する。
    """
    base = float(hourly_rate_jpy or 0.0)
    labor = 0.0
    indirect = 0.0
    time_indirect = 0.0
    notes: list[str] = []
    out_pools: list[PoolAllocation] = []
    surcharge: dict[str, float] = {a.key: 0.0 for a in activities}
    low_volume: dict[str, list[str]] = {}  # M1: key → 少ない回数で割った費目名
    time_pools: list[PoolAllocation] = []

    for p in pools:
        kind = _field(p, "kind", "") or ""
        if kind != "labor" and kind not in _INDIRECT_KINDS:
            continue
        name = str(_field(p, "name", "") or "")
        period = _field(p, "period")
        basis = str(_field(p, "alloc_basis", "time") or "time")
        pid = _field(p, "id")
        if not _finite_amount(_field(p, "amount_jpy", 0.0)):
            # 対策前に保存された inf・NaN の金額。入れると時間単価・単価がすべて inf・NaN になり
            # 応答が JSON にできない。計算から外して知らせる（TP-BH9-07）。
            notes.append(f"『{name}』の金額が壊れた値（無限大など）のため、計算から外しました。"
                         "費目の［編集］で正しい金額を入れ直してください")
            continue
        monthly = monthly_amount(_field(p, "amount_jpy", 0.0), period, working_days=working_days)
        if not period_known(period):
            notes.append(f"『{name}』の期間「{period}」が読めないため、月額とみなしました")

        if kind == "labor":
            labor += monthly
            out_pools.append(PoolAllocation(
                str(pid) if pid is not None else None, name, kind, basis,
                round(monthly, 2), "labor", None))
            continue

        indirect += monthly
        dkey = BASIS_DRIVER_KEY.get(basis)
        if dkey is None:  # time（または知らない基準）
            pa = PoolAllocation(str(pid) if pid is not None else None, name, kind, basis,
                                round(monthly, 2), "time", None)
            time_indirect += monthly
            out_pools.append(pa)
            time_pools.append(pa)
            continue

        values = [(a, _num(a.drivers.get(dkey) if a.drivers else 0.0)) for a in activities]
        total = sum(v for _, v in values)
        lacking = [a for a, v in values if v > 0 and not (a.monthly_volume and a.monthly_volume > 0)]
        if total <= 0 or lacking:
            if total <= 0:
                note = (f"『{name}』は{_DRIVER_NOTE_LABEL[basis]}が未入力のため、"
                        "作業時間で配賦しました")
            else:
                names = "・".join(a.code or a.name for a in lacking)
                note = (f"『{name}』は月の処理回数がわからない作業（{names}）があるため、"
                        "作業時間で配賦しました")
            notes.append(note)
            pa = PoolAllocation(str(pid) if pid is not None else None, name, kind, basis,
                                round(monthly, 2), "fallback_time", note)
            time_indirect += monthly
            out_pools.append(pa)
            time_pools.append(pa)
            continue

        shares = []
        for a, v in values:
            if v <= 0:
                continue
            share = v / total
            amt = monthly * share
            per = amt / float(a.monthly_volume)
            surcharge[a.key] += per
            if float(a.monthly_volume) < LOW_VOLUME_THRESHOLD:
                low_volume.setdefault(a.key, []).append(name)
            shares.append({
                "key": a.key, "code": a.code, "name": a.name,
                "driver_value": v, "share": round(share, 4),
                "monthly_jpy": round(amt, 2), "per_occurrence_jpy": round(per, 4),
            })
        out_pools.append(PoolAllocation(str(pid) if pid is not None else None, name, kind, basis,
                                        round(monthly, 2), "driver", None, shares))

    ratio = (time_indirect / labor) if labor > 0 else 0.0
    time_rate = round(base * (1.0 + ratio), 2)

    # 時間基準の費目の内訳（参考表示）: 1回あたり = 標準時間(時) × 時給 × 月額 ÷ 労務費
    for pa in time_pools:
        if labor <= 0:
            continue
        for a in activities:
            per = max(0.0, float(a.std_sec)) / 3600.0 * base * pa.monthly_jpy / labor
            vol = a.monthly_volume if a.monthly_volume and a.monthly_volume > 0 else None
            pa.shares.append({
                "key": a.key, "code": a.code, "name": a.name, "driver_value": None, "share": None,
                "monthly_jpy": round(per * vol, 2) if vol else None,
                "per_occurrence_jpy": round(per, 4),
            })

    low_notes: dict[str, str] = {}
    for a in activities:
        if a.key in low_volume:
            low_notes[a.key] = low_volume_note(a.name or a.code or "", a.monthly_volume, low_volume[a.key])
            notes.append(low_notes[a.key])

    per_activity: dict[str, dict] = {}
    for a in activities:
        sur = surcharge.get(a.key, 0.0)
        base_cost = activity_unit_cost(a.std_sec, time_rate, a.material_cost_jpy)
        time_cost = round(max(0.0, float(a.std_sec)) / 3600.0 * max(0.0, time_rate), 4)
        per_activity[a.key] = {
            "code": a.code, "name": a.name, "std_sec": float(a.std_sec),
            "monthly_volume": a.monthly_volume,
            "time_cost_jpy": time_cost,
            "surcharge_jpy": round(sur, 4),
            "material_jpy": round(max(0.0, float(a.material_cost_jpy or 0.0)), 4),
            "unit_cost_jpy": round(base_cost + sur, 4) if sur else base_cost,
            "low_volume": a.key in low_volume,
            "low_volume_note": low_notes.get(a.key),
        }

    return Allocation(
        hourly_rate_jpy=round(base, 2),
        labor_monthly_jpy=round(labor, 2),
        indirect_monthly_jpy=round(indirect, 2),
        time_overhead_ratio=round(ratio, 4),
        time_rate_jpy=time_rate,
        pools=out_pools,
        per_activity=per_activity,
        notes=notes,
    )


def low_volume_note(name: str, monthly_volume, pools: list[str]) -> str:
    """M1: 基準の回数が少ない作業の注記（画面にそのまま出す）。"""
    vol = float(monthly_volume or 0.0)
    if 0 < vol < 0.001:
        shown = "0.001回未満"
    elif 0 < vol < 1:
        # 1回未満は有効数字2桁（0.04 を「月0回」と出さない。TP-BH16-05）
        digits = 1 - math.floor(math.log10(vol))
        shown = f"{vol:.{digits}f}".rstrip("0").rstrip(".") + "回"
    elif vol < LOW_VOLUME_THRESHOLD:
        # 目安より少ない回数は小数1桁で切り捨てる（99.6 を四捨五入で「月100回」と出すと
        # 「目安は月100回以上」を満たして見え、注記の理由が分からない。TP-BH17-04）
        t = math.floor(vol * 10 + 1e-9) / 10
        shown = f"{t:,.1f}".rstrip("0").rstrip(".") + "回"
    else:
        shown = f"{vol:,.0f}回"
    names = "・".join(f"『{p}』" for p in dict.fromkeys(pools))
    return (f"{name}は{LOW_VOLUME_NOTE}（月{shown}。{names}を少ない回数で割っています。"
            f"目安は月{LOW_VOLUME_THRESHOLD}回以上）")


def monthly_volumes(workload: Mapping, *, today: Optional[_date] = None) -> dict:
    """WMS 取込の集計（compute_workload の戻り値）から、作業コード別の月の処理回数を出す。

    月の処理回数 = 取込期間の延べ回数 ÷ 月数。月数 = 初日〜最終日の稼働日数 ÷ 月の稼働日数
    （月の稼働日数 = 30.4 × 稼働曜日数 ÷ 7。平日は常に稼働、土日は出荷があれば稼働。TP-BH11-05）。
    土日にも出荷がある取込は 7曜日なので (最終日 − 初日 + 1) ÷ 30.4 と同じ。
    日付が読めない取込（「(日付なし)」だけ等）は空 dict（＝処理回数なし → 代替配賦）。
    9999/12/31（日付なしの代わり）・1900/1/1・遠い未来の打ち間違いなど、ありえない日
    （``ship_dates.plausible_bounds``: 今日＋14日より後、1990年より前など）は月数の計算に入れない。
    1行でも入ると月数が約9万5千か月になり、1回あたりの上乗せが数万倍になるため（TP-BH5-03）。
    today が None なら日本時間の今日。
    """
    days: list[_date] = []
    for d in workload.get("by_date") or []:
        day = ship_dates.parse_day(d.get("date"))
        if day is not None:
            days.append(day)
    days, _ignored = ship_dates.split_plausible(days, today=today)
    if not days:
        return {}
    # TP-BH11-05: 稼働日で数える（平日だけの現場の1日・1週間分の取込で、端で切れた週末の分だけ
    # 回数が約4割多く出ないように）。月の稼働日数 = 30.4 × 稼働曜日数 ÷ 7（平日だけ ≒ 21.7日）
    weekdays = ship_dates.work_weekdays(days)
    work_days = ship_dates.count_work_days(min(days), max(days), weekdays)
    months = work_days / (DAYS_PER_MONTH * len(weekdays) / 7.0)
    out: dict[str, float] = {}
    for a in workload.get("by_activity") or []:
        code = a.get("code")
        occ = _num(a.get("occurrences"))
        if code and occ > 0:
            out[code] = out.get(code, 0.0) + occ / months
    return {k: round(v, 4) for k, v in out.items()}
