"""需要予測エンジン（W2 段4「先を読む」）。純 Python・決定論・DB/LLM/時刻を使わない。

WMS の出荷明細から品目ごとの週次系列を作り、次の手順で13週先までを予測し、在庫の判定と
必要人時まで出す。提案資料モック ``mock/engine.js``（テスト済み）を移植したもの。

1. 週次集計（ISO 週・月曜始まり）。出荷のない週は0で埋める。
2. 前処理（クレンジング）: 発売前の週・欠品週はマスク（学習に使わない）。まとめ出荷
   （前後4週の中央値の3倍超の単発の山）は 2×中央値 に抑える。
3. 売れ方の分類: Syntetos-Boylan（2005）の ADI（平均需要間隔）と CV²（出荷あり週の変動係数の
   2乗）で smooth / erratic / intermittent / lumpy に分ける。閾値 ADI=1.32・CV²=0.49。
4. 予測手法: 前年同週・移動平均8週・Holt-Winters（加法・周期52）・回帰（年周期フーリエ＋
   年末年始/GW/お盆＋販促）・Croston-SBA（Syntetos-Boylan の偏り補正 (1−α/2)）。
   直近13週を隠したバックテストで WAPE（予測のずれ）最小の手法を採用する。
5. 前年同週（使えなければ移動平均8週。fva_baseline で返す）の当て方に比べた改善 FVA（Forecast Value Added）= 1 − WAPE採用 ÷ WAPE基準。
6. 80% 予測区間 = 予測 ∓ 1.2816·σ·√(1 + h/B)（σ はバックテスト残差の RMSE、B はバックテスト週数。
   表示する週数 H に左右されない。TP-BH8-06）。
7. 在庫: 安全在庫 SS = z·σ·√LT、発注点 ROP = リードタイム中の予測合計 + SS
   （定期発注・発注点方式の教科書式。z はサービス水準 90/95/98% の正規分布片側値）。
   在庫推移・欠品予測週・在庫週数・推奨発注量（発注単位で切り上げ）・判定を出す。
8. 人時 = 予測数量 × 1単位の作業秒 ÷ 3600（標準時間は JIS Z 8141 の定義で作業マスタにある値）。

数値は架空のサンプルでも実データでも同じ式で動く。外部 API は一切呼ばない。
"""
from __future__ import annotations

import math
import re
import statistics
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable, Dict, Iterable, List, Literal, Optional, Sequence, Tuple

from . import ship_dates
from .jp_holidays import holiday_flags

# --------------------------------------------------------------------------
# 定数
# --------------------------------------------------------------------------
H_DEFAULT = 13                                       # 予測する週数
B_DEFAULT = 13                                       # バックテストで隠す週数
Z_SERVICE = {90: 1.2816, 95: 1.6449, 98: 2.0537}     # サービス水準 → 正規分布の片側 z
Z_80 = 1.2816                                        # 80% 予測区間（両側 10%）
ADI_CUT, CV2_CUT = 1.32, 0.49                        # Syntetos-Boylan の閾値
SBA_ALPHA = 0.15                                     # JS 版と同じ値（テスト済み値を優先）
MIN_HISTORY_WEEKS = 8                                # これ未満の期間は予測しない
REVIEW_WEEKS = 2                                     # 発注の見直し間隔（週）
EXCESS_WEEKS = 16.0                                  # 在庫週数がこれを超えたら在庫過多
DEFAULT_SEC_PER_UNIT = 60.0                          # 標準時間が無いときの1単位の作業秒
ABC_WEEKS = 26                                       # ABC と品目の絞り込みに使う直近週数
SEASON = 52                                          # 年周期（週）

PATTERN_LABELS = {
    "smooth": "安定",
    "erratic": "ばらつき大",
    "intermittent": "とびとび",
    "lumpy": "とびとび・ばらつき大",
}
STATUS_LABELS = {
    "danger": "欠品のおそれ",
    "order": "発注準備",
    "excess": "在庫過多",
    "ok": "問題なし",
    "unknown": "要確認（在庫が未入力）",
}
STATUS_KEYS = ("danger", "order", "excess", "ok", "unknown")

NO_HISTORY_MSG = "出荷データがありません。WMSデータを取り込むか、サンプルデータを入れてください"
WARN_SHORT = "データが短いため予測の確かさは要確認"
WARN_DEFAULT_SEC = "標準時間が未登録のため1個60秒で計算"
WARN_FEW_ACTUALS = "直近の検証週がほとんど欠品週のため、予測のずれを測れません（要確認）"
# 検証週の実績の合計がマイナス（返品が出荷より多い）だと WAPE（÷Σ実績）の符号が逆になり、
# 外れた手法ほど「よく当たる」に見える。ずれの%は出さず、誤差の量で手法を選ぶ（TP-BH12-12）
WARN_NEGATIVE_ACTUALS = "検証週の実績の合計がマイナス（返品が多い）のため、予測のずれの%を出せません（要確認）"
WARN_ABC_PARTIAL_PRICE = (
    "単価が一部の品目にしかありません。ABC は単価のない品目を1円として計算しているため、"
    "単価を入れた品目が上位に出やすくなっています（全品目に単価を入れるか、入れないでください）"
)
# 発注単位の下限（TP-BH15-04）。1e-320 のような値だと 必要量÷発注単位 が無限大になり、予測全体が 500 になった。
# 保存済みの値がこれより小さい（または有限でない）品目は発注単位1で計算し、その品目だけ注意を出す。
LOT_SIZE_MIN = 0.001
WARN_BAD_LOT = "発注単位が小さすぎるか壊れた値のため、発注単位1で計算しました。品目の設定で発注単位を入れ直してください"
MIN_BACKTEST_ACTUALS = 4                             # 検証週の有効実績がこれ未満ならバックテストしない

PatternType = Literal["smooth", "erratic", "intermittent", "lumpy"]
StatusType = Literal["danger", "order", "excess", "ok", "unknown"]


class ForecastInputError(ValueError):
    """予測できない入力（出荷なし・期間が短い）。ルーターで 400 にする。"""


# --------------------------------------------------------------------------
# 週・日付
# --------------------------------------------------------------------------
def week_start(d: date) -> date:
    """その日を含む週の月曜（ISO 週・月曜始まり）。"""
    return d - timedelta(days=d.weekday())


def parse_iso(value) -> Optional[date]:
    """'YYYY-MM-DD'（先頭10文字）を date にする。読めなければ None。"""
    if value is None:
        return None
    if isinstance(value, date):
        return value
    s = str(value).strip()[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


_DATE_RE = re.compile(r"^\s*(\d{4})\D(\d{1,2})\D(\d{1,2})")


def parse_loose_date(value) -> Optional[date]:
    """CSV の日付（2026-10-05 / 2026/10/5 / 20261005 / 2026年10月5日）を date にする。"""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    m = _DATE_RE.match(s)
    try:
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        digits = re.sub(r"\D", "", s)
        if len(digits) >= 8:
            return date(int(digits[0:4]), int(digits[4:6]), int(digits[6:8]))
    except ValueError:
        return None
    return None


def future_weeks(weeks: Sequence[date], horizon: int) -> List[date]:
    """最終実績週の翌週から horizon 週分の月曜。"""
    if not weeks:
        return []
    last = weeks[-1]
    return [last + timedelta(weeks=i + 1) for i in range(horizon)]


# --------------------------------------------------------------------------
# 週次系列
# --------------------------------------------------------------------------
@dataclass
class ItemSeries:
    """1品目の週次系列（weeks は実績期間の各週の月曜）。"""

    item_code: str
    item_name: Optional[str]
    uom: str
    weeks: List[date]
    qty: List[float]
    promo: List[float] = field(default_factory=list)          # 過去の販促強度（週合計）
    stockout: List[bool] = field(default_factory=list)        # 在庫0または欠品フラグのあった週
    future_promo: List[float] = field(default_factory=list)   # 予測期間の販促予定（長さ=horizon）

    def __post_init__(self) -> None:
        n = len(self.qty)
        if len(self.promo) != n:
            self.promo = (list(self.promo) + [0.0] * n)[:n]
        if len(self.stockout) != n:
            self.stockout = (list(self.stockout) + [False] * n)[:n]


@dataclass
class ItemParams:
    """品目の在庫・発注パラメータ（forecast_item_params の値）。"""

    on_hand: Optional[float] = None
    on_order: List[Tuple[int, float]] = field(default_factory=list)   # (何週後か 1=来週, 数量)
    lead_time_weeks: int = 2
    lot_size: float = 1.0
    unit_price_jpy: Optional[float] = None
    sec_per_unit: Optional[float] = None


def weekly_series(
    records: Iterable[dict], *, date_from: Optional[date] = None, date_to: Optional[date] = None,
    drop_partial_last_week: bool = False,
) -> Tuple[List[date], Dict[str, ItemSeries]]:
    """出荷明細（ship_date, item_code, item_name, qty, uom）を ISO 週（月曜始まり）×品目で合計する。

    期間は全品目共通の最小〜最大週。出荷のない週は0で埋める。最多の uom を品目の荷姿とする。
    日付が読めない行・品目コードが空の行は数えない。date_from / date_to は両端を含む。
    1990年より前の出荷日（``ship_dates.MIN_PLAUSIBLE_DATE``。Excel の空の日付の 1900/1/1 など）は
    数えない（TP-BH5-12。全品目共通の最初の週が1900年になり、6,600週の系列と「間欠」の判定になるため）。

    途中までの最終週は外す（drop_partial_last_week=True のとき。予測 API は True で呼ぶ）: 最終出荷日が、それより前の
    週に出荷のあった曜日のうち最も遅い曜日（毎日動く現場なら日曜、週休2日なら金曜）より前なら、
    最終週は日数が足りない。そのまま1週分として数えると、例えば水曜までの週は約3/7 になり、
    予測（移動平均など）・在庫推移・発注量が下に偏る。外した後の最終週の翌月曜から予測する。
    「いつもの最終曜日」の決め方と、date_from が週の途中のときの最初の週の扱いは
    trim_partial_weeks を参照（TP-BH2-07・08）。
    """
    by_item: Dict[str, Dict[date, float]] = {}
    names: Dict[str, Optional[str]] = {}
    uoms: Dict[str, Dict[str, int]] = {}
    order: List[str] = []
    ship_days: set = set()
    for r in records:
        d = parse_iso(r.get("ship_date"))
        code = (r.get("item_code") or "").strip() if r.get("item_code") is not None else ""
        if d is None or not code:
            continue
        if d < ship_dates.MIN_PLAUSIBLE_DATE:
            continue   # 1900/1/1・0001/01/01（空の日付の代わり）で系列が1900年から始まるのを防ぐ（TP-BH5-12）
        if date_from is not None and d < date_from:
            continue
        if date_to is not None and d > date_to:
            continue
        if code not in by_item:
            by_item[code] = {}
            order.append(code)
        ship_days.add(d)
        w = week_start(d)
        by_item[code][w] = by_item[code].get(w, 0.0) + float(r.get("qty") or 0.0)
        if r.get("item_name") and not names.get(code):
            names[code] = r.get("item_name")
        u = (r.get("uom") or "PC").strip() or "PC"
        uoms.setdefault(code, {})
        uoms[code][u] = uoms[code].get(u, 0) + 1
    if not by_item:
        return [], {}
    first = min(min(v) for v in by_item.values())
    last = max(max(v) for v in by_item.values())
    if drop_partial_last_week:
        first, last = trim_partial_weeks(ship_days, first, last, date_from=date_from)
        if last < first:
            return [], {}
    n = (last - first).days // 7 + 1
    weeks = [first + timedelta(weeks=i) for i in range(n)]
    series: Dict[str, ItemSeries] = {}
    for code in sorted(order):
        cells = by_item[code]
        if not any(first <= w <= last for w in cells):
            continue   # 途中までの最初・最終週にしか出荷がない品目は、まだ予測しない
        counts = uoms.get(code, {"PC": 1})
        uom = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        series[code] = ItemSeries(
            item_code=code, item_name=names.get(code), uom=uom, weeks=list(weeks),
            qty=[round(cells.get(w, 0.0), 6) for w in weeks],
        )
    return weeks, series


# 今日より先の出荷日を何日まで認めるか（出荷予定を前もって取り込む現場の分。TP-BH4-06）
FUTURE_GRACE_DAYS = ship_dates.FUTURE_GRACE_DAYS


def drop_future_rows(
    records: Iterable[dict], *, today: date, grace_days: int = FUTURE_GRACE_DAYS,
) -> Tuple[List[dict], int, Optional[str]]:
    """出荷日が今日より大きく先（today + grace_days より後）の行を、予測の系列から外す（TP-BH4-06）。

    根拠: WMS は日付なしの代わりに「9999/12/31」を入れることがあり、未来の打ち間違い（2062/10/05）も
    混ざる。そのまま週次系列に入れると、最終週が遠い未来になって予測の週（最終週＋1週…）の計算が
    日付の上限を超えて 500 になる、または全品目の「今週」が未来に飛んで予測が0・判定が unknown になる。
    出荷予定を少し前もって取り込む現場があるので、grace_days（既定14日）までは残す。
    戻り値は (残す行, 外した行数, 外した日付の例＝いちばん先の日)。日付が読めない行はそのまま残す
    （weekly_series が数えない）。
    """
    limit = today + timedelta(days=int(grace_days))
    kept: List[dict] = []
    dropped = 0
    latest: Optional[date] = None
    for r in records:
        d = parse_iso(r.get("ship_date"))
        if d is not None and d > limit:
            dropped += 1
            latest = d if latest is None or d > latest else latest
            continue
        kept.append(r)
    return kept, dropped, latest.isoformat() if latest else None


def future_rows_warning(dropped: int, example: Optional[str]) -> str:
    """drop_future_rows で外した行の知らせ（画面にそのまま出す）。"""
    ex = f"（例 {example}）" if example else ""
    return f"出荷日が先の日付になっている行を {dropped} 行、予測から外しました{ex}。日付を確かめてください"


def drop_old_rows(
    records: Iterable[dict], *, today: date,
) -> Tuple[List[dict], int, Optional[str]]:
    """ありえない古い出荷日の行を、予測の系列から外す（TP-BH5-12。未来側の drop_future_rows と対）。

    根拠: Excel の空の日付は 1900/1/1、システムの初期値は 0001/01/01 で入ることがある。1行でも
    残すと全品目共通の最初の週がその年になり、系列が数千〜10万週になって売れ方が「間欠」に変わり、
    品目詳細の history も数千点になる。外すのは ``ship_dates.plausible_bounds`` の下限
    （1990-01-01 と「最新の出荷日 − 約10年」の遅い方）より前の行。drop_future_rows の後に呼ぶ。
    戻り値は (残す行, 外した行数, 外した日付の例＝いちばん古い日)。日付が読めない行はそのまま残す。
    """
    rows = list(records)
    days = [d for d in (parse_iso(r.get("ship_date")) for r in rows) if d is not None]
    lo, _hi = ship_dates.plausible_bounds(days, today=today)
    kept: List[dict] = []
    dropped = 0
    oldest: Optional[date] = None
    for r in rows:
        d = parse_iso(r.get("ship_date"))
        if d is not None and d < lo:
            dropped += 1
            oldest = d if oldest is None or d < oldest else oldest
            continue
        kept.append(r)
    return kept, dropped, oldest.isoformat() if oldest else None


def old_rows_warning(dropped: int, example: Optional[str]) -> str:
    """drop_old_rows で外した行の知らせ（画面にそのまま出す）。"""
    ex = f"（例 {example}）" if example else ""
    return f"出荷日がありえない古い日付になっている行を {dropped} 行、予測から外しました{ex}。日付を確かめてください"


def usual_last_weekday(ship_days: Iterable[date], before_week: date) -> Optional[int]:
    """before_week より前の週ごとに「その週の最後の出荷曜日」を取り、最も多い曜日を返す（同数なら遅い方）。

    根拠: 1回だけの日曜出荷などで「最も遅い曜日」を使うと、月〜土でそろった最終週まで
    「途中まで」と判定して落としてしまう（TP-BH2-07）。週ごとの最終曜日の最頻値なら、
    たまの休日出荷に引っ張られず、ふだんの締めの曜日（毎日動く現場なら日曜、週休2日なら金曜）になる。
    出荷のある週が無ければ None。
    """
    last_by_week: Dict[date, int] = {}
    for d in ship_days:
        w = week_start(d)
        if w < before_week:
            last_by_week[w] = max(last_by_week.get(w, -1), d.weekday())
    if not last_by_week:
        return None
    counts: Dict[int, int] = {}
    for wd in last_by_week.values():
        counts[wd] = counts.get(wd, 0) + 1
    return max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]


def trim_partial_weeks(
    ship_days: Iterable[date], first: date, last: date, *, date_from: Optional[date] = None,
) -> Tuple[date, date]:
    """途中までの最初の週・最終週を外した (最初の週, 最終週) を返す（月曜の日付。外しすぎると last < first）。

    - 最終週: 最終出荷日の曜日が、それより前の週の「いつもの最終曜日」（usual_last_weekday）より
      前なら、最終週は日数が足りないので外す。
    - 最初の週: date_from が月曜でなく、最初の週が date_from の週と同じなら、その週は月曜〜date_from の
      前日が抜けていて日数が足りない（例: 水曜から → 約2/3）。学習に入れると回帰・季節性・CV²・σ が
      下に引っ張られるので外す（TP-BH2-08）。期間を絞らないとき（発売週）は外さない（clean の発売前マスクで扱う）。
    """
    days = sorted(set(ship_days))
    if date_from is not None and date_from.weekday() != 0 and first == week_start(date_from):
        first = first + timedelta(weeks=1)
    if last > first and days:
        usual = usual_last_weekday([d for d in days if week_start(d) >= first], last)
        if usual is not None and days[-1].weekday() < usual:
            last = last - timedelta(weeks=1)
    return first, last


def attach_signals(
    series: Dict[str, ItemSeries],
    *,
    horizon: int,
    stockout_dates: Optional[Dict[str, Iterable[date]]] = None,
    promos: Optional[Iterable[Tuple[Optional[str], date, float]]] = None,
) -> Dict[str, ItemSeries]:
    """在庫スナップショットの欠品日と販促予定を系列に重ねた新しい系列を返す（元は変えない）。

    - stockout_dates: {品目: [在庫0または欠品フラグの日]}。その日を含む週を欠品週にする。
    - promos: [(品目 or None=全品目, 週の月曜, 強さ)]。実績期間内は promo、予測期間内は
      future_promo に週ごとに合計する。期間外は無視。
    """
    out: Dict[str, ItemSeries] = {}
    promo_list = list(promos or [])
    for code, s in series.items():
        idx = {w: i for i, w in enumerate(s.weeks)}
        fut = {w: i for i, w in enumerate(future_weeks(s.weeks, horizon))}
        so = [False] * len(s.weeks)
        for d in (stockout_dates or {}).get(code, []):
            i = idx.get(week_start(d))
            if i is not None:
                so[i] = True
        promo = [0.0] * len(s.weeks)
        fpromo = [0.0] * horizon
        for item, w, intensity in promo_list:
            if item is not None and item != code:
                continue
            ws = week_start(w)
            if ws in idx:
                promo[idx[ws]] += float(intensity)
            elif ws in fut:
                fpromo[fut[ws]] += float(intensity)
        out[code] = replace(s, promo=promo, stockout=so, future_promo=fpromo)
    return out


# --------------------------------------------------------------------------
# 前処理・分類
# --------------------------------------------------------------------------
@dataclass
class CleanResult:
    values: List[Optional[float]]   # 学習に使う値（発売前は None、まとめ出荷は抑制後）
    mask: List[bool]                # True = 学習に使わない週
    reasons: List[str]              # "発売前" / "欠品" / "まとめ出荷を抑制" / ""
    capped: int
    stockout_weeks: int


def _upper_median(a: List[float]) -> float:
    """JS 版と同じ中央値（並べて len//2 番目。偶数個なら上側）。"""
    if not a:
        return 0.0
    b = sorted(a)
    return b[len(b) // 2]


def clean(s: ItemSeries) -> CleanResult:
    """前処理。①最初に出荷があった週より前は「発売前」でマスク。②欠品週はマスク（学習に使わない）。

    ③まとめ出荷の抑制: 0の週が3割以下の品目で、前後4週（マスク除く）の中央値 m が5超、
    当週が 3m 超、前後の週が 2m 以下、販促なし、前年同週がないか前年同週の3倍超 → 2m に置き換える。
    欠品週は需要が出荷に表れない（打ち切られた需要）ので、学習に入れると予測が下に偏る。
    「0の週が3割以下か」は学習に使う週（発売前でも欠品週でもない週）だけで数える。欠品週の出荷0を
    数えると、欠品が多い品目ほど「とびとびの品目」と見なされ、山が抑えられず予測と発注量が
    ふくらむ（TP-BH8-05）。
    """
    q = s.qty
    n = len(q)
    first_pos = next((i for i, v in enumerate(q) if v > 0), None)
    pre = [first_pos is not None and i < first_pos for i in range(n)]
    so = s.stockout

    def ok(i: int) -> bool:
        return 0 <= i < n and not pre[i] and not so[i]

    live = [i for i in range(n) if ok(i)]
    zeros = sum(1 for i in live if q[i] == 0)
    sparse = zeros > len(live) * 0.3
    values: List[Optional[float]] = []
    mask: List[bool] = []
    reasons: List[str] = []
    capped = 0
    for t in range(n):
        if pre[t]:
            values.append(None)
            mask.append(True)
            reasons.append("発売前")
            continue
        if so[t]:
            values.append(q[t])
            mask.append(True)
            reasons.append("欠品")
            continue
        nb = [q[t + k] for k in range(-4, 5) if k and ok(t + k)]
        local = _upper_median(nb)
        ly = q[t - SEASON] if ok(t - SEASON) else None
        lone = not (ok(t - 1) and q[t - 1] > 2 * local) and not (ok(t + 1) and q[t + 1] > 2 * local)
        if (not sparse and lone and s.promo[t] == 0 and local > 5 and q[t] > 3 * local
                and (ly is None or q[t] > 3 * ly)):
            capped += 1
            values.append(float(round(2 * local)))
            mask.append(False)
            reasons.append("まとめ出荷を抑制")
            continue
        values.append(q[t])
        mask.append(False)
        reasons.append("")
    return CleanResult(values=values, mask=mask, reasons=reasons, capped=capped,
                       stockout_weeks=sum(1 for x in so if x))


@dataclass
class Classification:
    adi: float          # 平均需要間隔（出荷あり週が無いと inf）
    cv2: float
    type: PatternType
    n_live: int         # 学習に使える週数


def classify(c: CleanResult) -> Classification:
    """ADI = 有効週数 ÷ 出荷あり週数、CV² = 出荷あり週の標本分散 ÷ 平均²（Syntetos-Boylan 2005）。

    ADI<1.32 かつ CV²<0.49 → smooth、ADI<1.32 → erratic、CV²<0.49 → intermittent、他 → lumpy。
    境界（ちょうど 1.32・0.49）は「以上」側（intermittent / erratic）に入る。
    """
    v = [float(x) for x, m in zip(c.values, c.mask) if not m and x is not None]
    nz = [x for x in v if x > 0]
    adi = len(v) / len(nz) if nz else math.inf
    mean = sum(nz) / (len(nz) or 1)
    cv2 = (sum((x - mean) ** 2 for x in nz) / (len(nz) - 1) / (mean * mean)
           if len(nz) > 1 and mean > 0 else 0.0)
    if adi < ADI_CUT:
        typ: PatternType = "smooth" if cv2 < CV2_CUT else "erratic"
    else:
        typ = "intermittent" if cv2 < CV2_CUT else "lumpy"
    return Classification(adi=adi, cv2=cv2, type=typ, n_live=len(v))


# --------------------------------------------------------------------------
# 予測手法
# fit(values, mask, weeks_all, promo_all, end, ctx) は「学習終端 end（含まない）までのデータ」で
# 当てはめ、(h, 将来の販促強度) -> 予測値 の関数を返す。h は1始まり（h=1 が end の週）。
# weeks_all / promo_all は実績＋予測期間の長さを持つ。
# --------------------------------------------------------------------------
Fitted = Callable[[int, Optional[float]], float]


def _valid(values, mask, i: int, end: int) -> Optional[float]:
    if 0 <= i < end and not mask[i] and values[i] is not None:
        return float(values[i])
    return None


def fit_snaive(values, mask, weeks, promo, end, ctx) -> Fitted:
    """前年同週: y[end+h−1−52]。マスクなら −53、−51 の順に代わりを探す。無ければ0。"""

    def f(h: int, _p: Optional[float] = None) -> float:
        target = end + h - 1
        for lag in (SEASON, SEASON + 1, SEASON - 1):
            v = _valid(values, mask, target - lag, end)
            if v is not None:
                return v
        return 0.0

    return f


def fit_ma8(values, mask, weeks, promo, end, ctx) -> Fitted:
    """移動平均8週: 学習終端から遡って有効な8週の平均（一定値）。"""
    v: List[float] = []
    i = end - 1
    while i >= 0 and len(v) < 8:
        x = _valid(values, mask, i, end)
        if x is not None:
            v.append(x)
        i -= 1
    m = sum(v) / (len(v) or 1)
    return lambda h, _p=None: m


def fit_holt_winters(values, mask, weeks, promo, end, ctx) -> Fitted:
    """Holt-Winters（加法・周期52）。

    初期値 L = 最初の1周期の平均、S_i = y_i − L、T = 0。グリッド α∈{0.1,0.2,0.35} × γ∈{0.1,0.3}
    × β∈{0,0.02} で2周期目以降の一歩先 SSE 最小を採用。マスク週は L←L+T だけ進めて更新しない。
    予測 = max(0, L + h·T + S_{(end+h−1) mod 52})。
    """
    P = SEASON
    start = next((i for i in range(end) if not mask[i] and values[i] is not None), None)
    if start is None:
        return lambda h, _p=None: 0.0
    first = [float(values[i]) for i in range(start, min(start + P, end))
             if not mask[i] and values[i] is not None]
    if not first:
        return lambda h, _p=None: 0.0
    best = None
    for a in (0.1, 0.2, 0.35):
        for g in (0.1, 0.3):
            for b in (0.0, 0.02):
                L = sum(first) / len(first)
                T = 0.0
                S = [0.0] * P
                for i in range(start, start + P):
                    y = _valid(values, mask, i, end)
                    S[i % P] = (y if y is not None else L) - L
                sse = 0.0
                for i in range(start + P, end):
                    if mask[i] or values[i] is None:
                        L = L + T
                        continue
                    y = float(values[i])
                    fc = L + T + S[i % P]
                    e = y - fc
                    sse += e * e
                    ln = a * (y - S[i % P]) + (1 - a) * (L + T)
                    T = b * (ln - L) + (1 - b) * T
                    S[i % P] = g * (y - ln) + (1 - g) * S[i % P]
                    L = ln
                if best is None or sse < best[0]:
                    best = (sse, L, T, list(S))
    _, L, T, S = best  # type: ignore[misc]
    return lambda h, _p=None: max(0.0, L + T * h + S[(end + h - 1) % P])


def _features(week: date, t: int, ad: float, K: int) -> List[float]:
    """回帰の特徴量 [1, t/52, sin/cos(2πk·d/365.25)(k=1..K), 販促/100, 年末年始, GW, お盆]。"""
    d = (week - date(week.year, 1, 1)).days
    s = 2 * math.pi * d / 365.25
    f = [1.0, t / 52.0]
    for k in range(1, K + 1):
        f.append(math.sin(k * s))
        f.append(math.cos(k * s))
    hol = holiday_flags(week)
    f.extend([ad / 100.0, float(hol["ny"]), float(hol["gw"]), float(hol["obon"])])
    return f


def solve_linear(A: List[List[float]], b: List[float]) -> List[float]:
    """部分ピボット付きガウス消去で A·x = b を解く（ピボットが0なら 1e-9 で代用し NaN を出さない）。"""
    n = len(b)
    M = [list(A[i]) + [b[i]] for i in range(n)]
    for i in range(n):
        p = i
        for k in range(i + 1, n):
            if abs(M[k][i]) > abs(M[p][i]):
                p = k
        M[i], M[p] = M[p], M[i]
        piv = M[i][i] or 1e-9
        for k in range(i + 1, n):
            fct = M[k][i] / piv
            if fct == 0:
                continue
            for j in range(i, n + 1):
                M[k][j] -= fct * M[i][j]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        s = M[i][n]
        for j in range(i + 1, n):
            s -= M[i][j] * x[j]
        x[i] = s / (M[i][i] or 1e-9)
    return x


def fit_regression(values, mask, weeks, promo, end, ctx) -> Fitted:
    """回帰（年周期フーリエ＋祝日週＋販促）。

    特徴量 [1, t/52, sin(2πk·d/365.25), cos(…)(k=1..K), 販促/100, ny, gw, obon]。K=3（有効週≥70）／0。
    正規方程式 (XᵀX + 0.5·I')w = Xᵀy（切片以外に小さなリッジ 0.5）をガウス消去で解く。
    予測は max(0, x·w)。販促係数 promo_coef = w_販促/100 を ctx に書く。
    """
    K = 3 if ctx.get("live", 0) >= 70 else 0
    X: List[List[float]] = []
    Y: List[float] = []
    for i in range(min(end, len(values))):
        if mask[i] or values[i] is None:
            continue
        X.append(_features(weeks[i], i, float(promo[i] if i < len(promo) else 0.0), K))
        Y.append(float(values[i]))
    if not X:
        ctx["promo_coef"] = 0.0
        return lambda h, _p=None: 0.0
    p = len(X[0])
    A = [[0.0] * p for _ in range(p)]
    bvec = [0.0] * p
    for row, y in zip(X, Y):
        for i in range(p):
            bvec[i] += row[i] * y
            ri = row[i]
            if ri == 0:
                continue
            Ai = A[i]
            for j in range(p):
                Ai[j] += ri * row[j]
    for i in range(1, p):
        A[i][i] += 0.5
    w = solve_linear(A, bvec)
    ctx["promo_coef"] = w[2 + 2 * K] / 100.0

    def f(h: int, ad: Optional[float] = None) -> float:
        i = end + h - 1
        a = ad if ad is not None else (promo[i] if i < len(promo) else 0.0)
        x = _features(weeks[i], i, float(a or 0.0), K)
        return max(0.0, sum(xi * wi for xi, wi in zip(x, w)))

    return f


def fit_sba(values, mask, weeks, promo, end, ctx) -> Fitted:
    """Croston-SBA: 出荷あり週のサイズ z と間隔 p を α=0.15 で指数平滑。予測 (1−α/2)·z/p（一定値）。

    Croston（1972）の z/p は間欠需要で上に偏るため、Syntetos-Boylan（2005）の補正 (1−α/2) を掛ける。
    """
    a = SBA_ALPHA
    z: Optional[float] = None
    p: Optional[float] = None
    q = 1
    for i in range(min(end, len(values))):
        if mask[i] or values[i] is None:
            continue
        v = float(values[i])
        if v > 0:
            if z is None:
                z, p = v, float(q)
            else:
                z = a * v + (1 - a) * z
                p = a * q + (1 - a) * p  # type: ignore[operator]
            q = 1
        else:
            q += 1
    fc = 0.0 if z is None else (1 - a / 2) * z / p  # type: ignore[operator]
    return lambda h, _p=None: fc


@dataclass(frozen=True)
class Method:
    key: str
    label: str
    fit: Callable[..., Fitted]
    usable: Callable[[dict], bool]


_SMOOTHISH = ("smooth", "erratic")
_INTERMITTENT = ("intermittent", "lumpy")

# 並び順＝同点時の優先順（設計書 §5）。
METHODS: Dict[str, Method] = {
    "ma8": Method("ma8", "直近8週の平均", fit_ma8, lambda c: c["live"] >= 4),
    "snaive": Method("snaive", "前年の同じ週", fit_snaive, lambda c: c["live"] >= 60),
    "sba": Method("sba", "とびとび需要の平均（Croston-SBA）", fit_sba,
                  lambda c: c["type"] in _INTERMITTENT),
    "regression": Method("regression", "季節・祝日・販促の回帰", fit_regression,
                         lambda c: c["live"] >= 12 and c["type"] in _SMOOTHISH),
    "holt_winters": Method("holt_winters", "季節つき指数平滑（Holt-Winters）", fit_holt_winters,
                           lambda c: c["live"] >= 70 and c["type"] in _SMOOTHISH),
}
METHOD_LABELS = {k: m.label for k, m in METHODS.items()}


def wape(actual: Sequence[Optional[float]], fc: Sequence[float]) -> Tuple[float, float]:
    """予測のずれ WAPE = Σ|実績−予測| ÷ Σ実績（マスク週=None は除外）、偏り = Σ(予測−実績) ÷ Σ実績。

    Σ実績=0 のときは誤差0なら0、それ以外は1（偏りは0）。
    """
    e = s = b = 0.0
    for a, f in zip(actual, fc):
        if a is None:
            continue
        e += abs(a - f)
        b += f - a
        s += a
    if s:
        return e / s, b / s
    return (0.0 if e == 0 else 1.0), 0.0


# --------------------------------------------------------------------------
# 在庫
# --------------------------------------------------------------------------
@dataclass
class InventoryPlan:
    safety_stock: float
    reorder_point: float
    position: float                      # 在庫ポジション = 手持ち + 入荷予定合計
    projected: List[float]               # 予測在庫（各週末）。手持ち不明なら空
    stockout_week_index: Optional[int]   # 初めて在庫がマイナスになる週（0=予測開始週）
    weeks_of_cover: Optional[float]      # 在庫週数（平均0なら None）
    order_qty: float
    status: StatusType


def lot_size_ok(lot) -> bool:
    """発注単位が計算に使える値か（有限で LOT_SIZE_MIN 以上。TP-BH15-04）。"""
    try:
        v = float(lot)
    except (TypeError, ValueError):
        return False
    return math.isfinite(v) and v >= LOT_SIZE_MIN


def inventory_plan(
    f: Sequence[float], p: ItemParams, *, z: float, sigma: float,
    review_weeks: int = REVIEW_WEEKS, excess_weeks: float = EXCESS_WEEKS,
) -> InventoryPlan:
    """安全在庫・発注点・在庫推移・在庫週数・推奨発注量・判定（設計書 §5 の式）。

    - 安全在庫 SS = z·σ·√LT、発注点 ROP = Σ_{h<LT} f_h + SS。
    - 在庫推移 st_h = st_{h−1} + 入荷_h − f_h（h=0 が今週。st_{−1} = 手持ち）。欠品予測週 = 初めて st_h<0 の週。
      入荷_h は week_offset=h の入荷予定（1=来週。今週 h=0 に入る入荷予定はない）。
    - 在庫週数 = (手持ち + 入荷予定合計) ÷ 平均(f_0..f_7)。平均0なら None。
    - 推奨発注量 = ⌈max(0, ROP + Σ_{h=LT}^{LT+review−1} f_h − 在庫ポジション) ÷ 発注単位⌉ × 発注単位。
    - 判定: 手持ち不明 → unknown ／ 欠品予測週 < LT+2 → danger ／ 推奨発注量>0 または欠品予測週あり
      → order ／ 在庫週数 > 16（予測が0で在庫だけある場合を含む）→ excess ／ それ以外 ok。
    - リードタイム＋見直し期間が予測週数 H を超えるときは、足りない週を最後の予測週の値で埋めて
      発注点・発注量を出す（H 週で打ち切ると LT=13・20・26 がどれも同じ発注点になり過小になる）。
      在庫推移・欠品予測週は予測期間 H 週だけ。
    """
    H = len(f)
    lt = max(0, int(p.lead_time_weeks))
    need_weeks = lt + max(0, int(review_weeks))
    f_ext = list(f) + [float(f[-1]) if H else 0.0] * max(0, need_weeks - H)
    lot = float(p.lot_size) if lot_size_ok(p.lot_size) else 1.0
    ss = z * sigma * math.sqrt(lt)
    rop = sum(f_ext[:lt]) + ss
    on_order_total = sum(float(q) for _, q in p.on_order)
    # 入荷予定の week_offset は「◯週後」（1=来週）。予測の最初の週 h=0 は今週（予測 API は途中までの
    # 週を外すので、予測開始週＝今週）なので、week_offset=w は h=w に入れる（TP-BH3-04）。
    # w−1 に入れると「1週後」が今週に入り、今週末の欠品を見逃す。h=H 以降は期間の外（ポジションだけ）。
    arrivals = [0.0] * H
    for w, q in p.on_order:
        if 1 <= int(w) < H:
            arrivals[int(w)] += float(q)
    if p.on_hand is None:
        return InventoryPlan(
            safety_stock=round(ss, 2), reorder_point=round(rop, 2),
            position=round(on_order_total, 2), projected=[], stockout_week_index=None,
            weeks_of_cover=None, order_qty=0.0, status="unknown",
        )
    position = float(p.on_hand) + on_order_total
    st = float(p.on_hand)
    projected: List[float] = []
    so_week: Optional[int] = None
    for h in range(H):
        st = st + arrivals[h] - f[h]
        projected.append(round(st, 2))
        if st < 0 and so_week is None:
            so_week = h
    head = list(f[:8])
    avg = sum(head) / len(head) if head else 0.0
    cover = position / avg if avg > 0 else None
    review = sum(f_ext[lt:lt + review_weeks])
    need = max(0.0, rop + review - position)
    ratio = need / lot
    if need <= 0:
        order = 0.0
    elif math.isfinite(ratio):
        order = math.ceil(ratio - 1e-9) * lot
    else:  # 必要量そのものが大きすぎる（無限大）とき。丸めずに返す（TP-BH15-04）
        order = need
    if so_week is not None and so_week < lt + 2:
        status: StatusType = "danger"
    elif order > 0 or so_week is not None:
        status = "order"
    elif (cover is not None and cover > excess_weeks) or (cover is None and position > 0):
        status = "excess"
    else:
        status = "ok"
    return InventoryPlan(
        safety_stock=round(ss, 2), reorder_point=round(rop, 2), position=round(position, 2),
        projected=projected, stockout_week_index=so_week,
        weeks_of_cover=None if cover is None else round(cover, 2),
        order_qty=round(order, 4), status=status,
    )


# --------------------------------------------------------------------------
# 1品目の予測
# --------------------------------------------------------------------------
@dataclass
class ItemForecast:
    item_code: str
    item_name: Optional[str]
    uom: str
    classification: Classification
    clean: CleanResult
    method: str
    method_label: str
    backtest: List[dict]                 # [{method, label, wape, bias}]（WAPE 昇順）
    backtest_available: bool
    backtest_window: List[dict]          # [{week, actual, predicted}]（採用手法）
    backtest_actual_sum: float
    wape: Optional[float]
    fva: Optional[float]
    sigma: float
    promo_coef: float
    weeks: List[date]                    # 実績期間
    forecast_weeks: List[date]           # 予測期間
    forecast: List[float]
    lo80: List[float]
    hi80: List[float]
    future_promo: List[float]
    plan: InventoryPlan
    sec_per_unit: float
    labor_hours: List[float]
    abc_rank: Optional[str] = None
    params: ItemParams = field(default_factory=ItemParams)
    warnings: List[str] = field(default_factory=list)
    raw_qty: List[float] = field(default_factory=list)        # 実績（抑制前）
    history_promo: List[float] = field(default_factory=list)  # 実績期間の販促強度
    # FVA で比べた相手（"snaive"＝前年の同じ週、"ma8"＝直近8週の平均。FVA が無ければ None。TP-BH10-06）
    fva_baseline: Optional[str] = None

    @property
    def next4_qty(self) -> float:
        return round(sum(self.forecast[:4]), 2)

    @property
    def stockout_week(self) -> Optional[date]:
        i = self.plan.stockout_week_index
        return self.forecast_weeks[i] if i is not None and i < len(self.forecast_weeks) else None


def forecast_item(
    s: ItemSeries, p: Optional[ItemParams] = None, *, service_level: int = 95,
    horizon: int = H_DEFAULT, backtest_weeks: int = B_DEFAULT, review_weeks: int = REVIEW_WEEKS,
    excess_weeks: float = EXCESS_WEEKS, sec_per_unit: float = DEFAULT_SEC_PER_UNIT,
) -> ItemForecast:
    """1品目を予測する（前処理 → 分類 → バックテストで手法選択 → 全データで当て直し → 在庫判定）。

    - バックテスト: 直近 B 週を隠し（end=N−B）、使える手法すべてで B 週を予測し WAPE 最小を採用
      （同点は METHODS の順）。有効週が B+4 未満ならバックテストせず、intermittent/lumpy は SBA、
      それ以外は移動平均8週。warnings に「データが短いため予測の確かさは要確認」。
      検証週の有効実績（欠品週でない週）が4週未満のときもバックテストしない（wape=None、
      warnings に WARN_FEW_ACTUALS）。
    - 販促の上乗せ（回帰以外を採用したとき）: 回帰が使える品目なら f_h += max(0, promo_coef)·販促予定_h。
    - FVA = 1 − WAPE採用 ÷ WAPE基準（基準は前年同週、使えなければ移動平均8週。基準が0なら0）。
      前年同週は、検証の最初の週の前年同週（−52・−53 週）が発売後にあるとき（end−53 ≥ 最初の出荷週）
      だけバックテストの候補・FVA の基準にする。無い週を0と予測すると基準が悪く出て FVA が過大になる。
    - σ = バックテスト残差の RMSE（バックテストなしは有効週の標本標準偏差）。
    - 80% 予測区間 lo/hi = f_h ∓ 1.2816·σ·√(1 + h/B)（h は0始まり。lo は0未満にしない）。
      幅の伸びの基準は σ を測ったバックテストの週数 B。表示する週数 H を基準にすると、同じ週の
      区間が13週表示と26週表示で変わる（TP-BH8-06）。既定は H=B=13 なので既定の値は変わらない。
    """
    p = p or ItemParams()
    z = Z_SERVICE.get(int(service_level), Z_SERVICE[95])
    H = int(horizon)
    B = int(backtest_weeks)
    N = len(s.qty)
    fweeks = future_weeks(s.weeks, H)
    weeks_all = list(s.weeks) + fweeks
    fpromo = (list(s.future_promo) + [0.0] * H)[:H]
    promo_all = list(s.promo) + fpromo
    warnings: List[str] = []

    c = clean(s)
    cls = classify(c)
    ctx = {"live": cls.n_live, "type": cls.type}
    values, mask = c.values, c.mask

    results: List[dict] = []
    backtest_available = cls.n_live >= B + 4 and N > B
    act: List[Optional[float]] = []
    few_actuals = False
    if backtest_available:
        end = N - B
        act = [None if mask[i] or values[i] is None else float(values[i]) for i in range(end, N)]
        if sum(1 for a in act if a is not None) < min(MIN_BACKTEST_ACTUALS, B):
            # 検証週がほぼ欠品週（マスク）だと Σ実績=0・誤差0 で全手法 WAPE=0 になり、
            # 「ずれ0%」・σ=0・安全在庫0 と誤って出る。測れないものは測れないと返す。
            backtest_available = False
            few_actuals = True
            act = []
    if backtest_available:
        first_live = next((i for i, v in enumerate(values) if v is not None), N)
        for key, m in METHODS.items():
            if not m.usable(ctx):
                continue
            if key == "snaive" and end - (SEASON + 1) < first_live:
                # 検証の最初の週の前年同週（−52・−53）がまだ無い。無い週を0と予測した WAPE は
                # 実力より悪く、FVA の基準にすると改善率が大きく出すぎる（TP-BH2-06）。
                continue
            fn = m.fit(values, mask, weeks_all, promo_all, end, dict(ctx))
            fc = [fn(h + 1, None) for h in range(B)]
            if any(not math.isfinite(v) for v in fc):
                continue
            w, b = wape(act, fc)
            err = sum(abs(a - f) for a, f in zip(act, fc) if a is not None)
            results.append({"method": key, "label": m.label, "wape": w, "bias": b, "fc": fc,
                            "err": err})
        if sum(a for a in act if a is not None) < 0:
            # Σ実績 < 0: WAPE・偏りの符号が逆になるので測れないもの（None）とし、誤差の絶対量の
            # 小さい順で選ぶ。FVA も出さない（TP-BH12-12）
            for r in results:
                r["wape"] = None
                r["bias"] = None
            results.sort(key=lambda r: r["err"])  # 安定ソート＝同点は METHODS の順
            if results:
                warnings.append(WARN_NEGATIVE_ACTUALS)
        else:
            results.sort(key=lambda r: r["wape"])  # 安定ソート＝同点は METHODS の順
    if results:
        best_key = results[0]["method"]
    else:
        best_key = "sba" if cls.type in _INTERMITTENT else "ma8"
        if backtest_available:
            backtest_available = False
        warnings.append(WARN_FEW_ACTUALS if few_actuals else WARN_SHORT)

    best = next((r for r in results if r["method"] == best_key), None)
    naive = next((r for r in results if r["method"] == "snaive"), None) or \
        next((r for r in results if r["method"] == "ma8"), None)
    if best is None or best["wape"] is None:
        fva: Optional[float] = None
    elif naive is not None and naive["wape"] is not None and naive["wape"] > 0:
        fva = 1 - best["wape"] / naive["wape"]
    else:
        fva = 0.0
    # 比べた相手。前年同週が使えない品目（データが60週未満など）は直近8週の平均と比べている。
    # 画面が「前年の同じ週より」と書かないよう返す（TP-BH10-06）
    fva_baseline = naive["method"] if (fva is not None and naive is not None) else None

    ctx_all = dict(ctx)
    fn_all = METHODS[best_key].fit(values, mask, weeks_all, promo_all, N, ctx_all)
    if best_key == "regression":
        promo_coef = float(ctx_all.get("promo_coef", 0.0))
    elif METHODS["regression"].usable(ctx):
        ctx_reg = dict(ctx)
        fit_regression(values, mask, weeks_all, promo_all, N, ctx_reg)
        promo_coef = max(0.0, float(ctx_reg.get("promo_coef", 0.0)))
    else:
        promo_coef = 0.0

    if best_key == "regression":
        f = [fn_all(h + 1, fpromo[h]) for h in range(H)]
    else:
        f = [max(0.0, fn_all(h + 1, None) + promo_coef * fpromo[h]) for h in range(H)]

    if best is not None:
        errs = [a - fc for a, fc in zip(act, best["fc"]) if a is not None]
        sigma = math.sqrt(sum(e * e for e in errs) / max(1, len(errs)))
    else:
        live_v = [float(v) for v, m in zip(values, mask) if not m and v is not None]
        sigma = statistics.stdev(live_v) if len(live_v) >= 2 else 0.0

    Bw = max(1, B)
    lo = [max(0.0, v - Z_80 * sigma * math.sqrt(1 + h / Bw)) for h, v in enumerate(f)]
    hi = [v + Z_80 * sigma * math.sqrt(1 + h / Bw) for h, v in enumerate(f)]
    plan = inventory_plan(f, p, z=z, sigma=sigma, review_weeks=review_weeks,
                          excess_weeks=excess_weeks)
    if p.lot_size is not None and not lot_size_ok(p.lot_size):
        warnings.append(WARN_BAD_LOT)
    sec = float(sec_per_unit)
    labor = [round(v * sec / 3600.0, 3) for v in f]

    window: List[dict] = []
    if best is not None:
        end = N - B
        for i in range(B):
            window.append({
                "week": s.weeks[end + i], "actual": act[i],
                "predicted": round(best["fc"][i], 2),
            })

    return ItemForecast(
        item_code=s.item_code, item_name=s.item_name, uom=s.uom,
        classification=cls, clean=c,
        method=best_key, method_label=METHODS[best_key].label,
        backtest=[{"method": r["method"], "label": r["label"],
                   "wape": None if r["wape"] is None else round(r["wape"], 4),
                   "bias": None if r["bias"] is None else round(r["bias"], 4)} for r in results],
        backtest_available=backtest_available,
        backtest_window=window,
        backtest_actual_sum=round(sum(a for a in act if a is not None), 4) if best else 0.0,
        wape=None if best is None or best["wape"] is None else round(best["wape"], 4),
        fva=None if fva is None else round(fva, 4),
        sigma=round(sigma, 4), promo_coef=round(promo_coef, 4),
        weeks=list(s.weeks), forecast_weeks=fweeks,
        forecast=[round(v, 2) for v in f], lo80=[round(v, 2) for v in lo],
        hi80=[round(v, 2) for v in hi], future_promo=fpromo,
        plan=plan, sec_per_unit=sec, labor_hours=labor, params=p, warnings=warnings,
        raw_qty=list(s.qty), history_promo=list(s.promo), fva_baseline=fva_baseline,
    )


# --------------------------------------------------------------------------
# 全品目
# --------------------------------------------------------------------------
_ABC_EPS = 1e-9  # 累積構成比の浮動小数の誤差（wms._ABC_EPS と同じ値）


def _recent_qty(s: ItemSeries, weeks: int = ABC_WEEKS) -> float:
    return sum(s.qty[-weeks:])


def abc_ranks(
    series: Dict[str, ItemSeries], prices: Optional[Dict[str, Optional[float]]] = None,
    *, weeks: int = ABC_WEEKS,
) -> Dict[str, str]:
    """金額基準の ABC（直近26週の数量 × 単価、単価不明は1）。累積70%まで A、90%まで B、残り C。

    先頭（最大）の品目は必ず A（パレート分析の慣例。JS 版と同じ）。
    0未満の値は0として数える（TP-BH5-05）。
    単価が一部の品目にしかないと、円と個を同じ累積比に混ぜることになる（設計書の「単価不明は1」
    のまま）。run_forecast は WARN_ABC_PARTIAL_PRICE で知らせる。
    境目は「累積構成比 ≤ 0.7 + 1e-9」のように誤差の余裕を入れて比べる（wms._abc_assign・
    slotting.rank_items と同じ）。余裕がないと、ちょうど70%の品目が単価19.9円のときだけ
    0.7000000000000001 となって B に落ちる（全品目に同じ単価を掛けても構成比は同じなのに。TP-BH6-05）。
    """
    prices = prices or {}
    # 0未満（返品の差し引きでマイナスの品目）は0として数える。そのまま足すと合計が縮み、上位の品目の
    # 累積が早く100%に届いて B の品目が C になる（TP-BH5-05。wms._abc_assign・slotting.rank_items と同じ）
    vals = [(code, max(0.0, _recent_qty(s, weeks) * (prices.get(code) or 1.0)))
            for code, s in series.items()]
    vals.sort(key=lambda kv: -kv[1])
    tot = sum(v for _, v in vals)
    out: Dict[str, str] = {}
    if tot <= 0:
        # 合計が0以下は全品目 C（wms._abc_assign・slotting.rank_items と同じ。TP-BH16-04）
        return {code: "C" for code, _ in vals}
    cum = 0.0
    for code, v in vals:
        cum += v
        r = cum / tot
        out[code] = "A" if r <= 0.7 + _ABC_EPS else ("B" if r <= 0.9 + _ABC_EPS else "C")
    if vals:
        out[vals[0][0]] = "A"
    return out


@dataclass
class RunResult:
    as_of_week: date
    history_weeks: int
    weeks: List[date]
    items: List[ItemForecast]
    weekly_qty: List[float]
    weekly_labor_hours: List[float]
    weekly_person_days: List[float]
    status_counts: Dict[str, int]
    weighted_wape: Optional[float]
    avg_fva: Optional[float]
    truncated_items: int
    warnings: List[str]
    stockout_items: int = 0   # 予測期間（H 週）のうちに欠品予測週がある品目数（danger＋order の一部）
    # avg_fva で比べた相手: "snaive"・"ma8"・品目で違えば "mixed"・FVA が無ければ None（TP-BH10-06）
    fva_baseline: Optional[str] = None


def run_forecast(
    series: Dict[str, ItemSeries], params: Optional[Dict[str, ItemParams]] = None, *,
    service_level: int = 95, horizon: int = H_DEFAULT, backtest_weeks: int = B_DEFAULT,
    max_items: int = 200, item_codes: Optional[Sequence[str]] = None,
    sec_per_unit_by_code: Optional[Dict[str, float]] = None,
) -> RunResult:
    """全品目を予測し、ABC・週別合計数量・週別人時・判定別件数を返す。

    - 品目数は直近26週の出荷数上位 max_items に絞る（純 Python の計算量対策）。
    - ABC は絞り込み前の全品目で付ける。item_codes を渡すとその品目だけ予測する（詳細画面用）。
    - 1単位の作業秒は sec_per_unit_by_code（品目パラメータか標準時間から呼び出し側で決める）。
      無い品目は60秒で計算し、warnings に「標準時間が未登録のため1個60秒で計算」。
    - 人時 = Σ_品目 f_h × 作業秒 ÷ 3600、人日 = 人時 ÷ 8。
    - 数量加重のずれ = Σ_品目 WAPE_i·Σ実績_i ÷ Σ実績（= 全品目まとめた WAPE）。
    出荷なし・期間が8週未満は ForecastInputError。
    """
    params = params or {}
    sec_map = sec_per_unit_by_code or {}
    if not series:
        raise ForecastInputError(NO_HISTORY_MSG)
    any_s = next(iter(series.values()))
    n = len(any_s.weeks)
    if n < MIN_HISTORY_WEEKS:
        raise ForecastInputError(
            f"期間が8週より短いため予測できません（いま {n} 週。あと {MIN_HISTORY_WEEKS - n} 週分の出荷データが必要です）"
        )
    prices = {c: (params.get(c).unit_price_jpy if params.get(c) else None) for c in series}
    abc = abc_ranks(series, prices)
    priced = sum(1 for c in series if (prices.get(c) or 0) > 0)
    partial_price = 0 < priced < len(series)
    codes = [c for c in series if item_codes is None or c in set(item_codes)]
    codes.sort(key=lambda c: (-_recent_qty(series[c]), c))
    truncated = max(0, len(codes) - max_items)
    codes = codes[:max_items]

    items: List[ItemForecast] = []
    default_sec_items = 0
    for code in codes:
        sec = sec_map.get(code)
        if sec is None or sec <= 0:
            sec = DEFAULT_SEC_PER_UNIT
            default_sec = True
        else:
            default_sec = False
        it = forecast_item(series[code], params.get(code), service_level=service_level,
                           horizon=horizon, backtest_weeks=backtest_weeks, sec_per_unit=sec)
        it.abc_rank = abc.get(code)
        if default_sec:
            it.warnings.append(WARN_DEFAULT_SEC)
            default_sec_items += 1
        items.append(it)

    H = int(horizon)
    weekly_qty = [round(sum(it.forecast[h] for it in items), 2) for h in range(H)]
    weekly_hours = [round(sum(it.labor_hours[h] for it in items), 2) for h in range(H)]
    weekly_days = [round(h / 8.0, 2) for h in weekly_hours]
    counts = {k: 0 for k in STATUS_KEYS}
    for it in items:
        counts[it.plan.status] += 1
    tot_act = sum(it.backtest_actual_sum for it in items if it.wape is not None)
    weighted = (sum(it.wape * it.backtest_actual_sum for it in items if it.wape is not None) / tot_act
                if tot_act > 0 else None)
    fvas = [it.fva for it in items if it.fva is not None]
    warnings: List[str] = []
    if default_sec_items:
        warnings.append(f"{WARN_DEFAULT_SEC}した品目があります（{default_sec_items}品目）")
    short = sum(1 for it in items if WARN_SHORT in it.warnings)
    if short:
        warnings.append(f"{WARN_SHORT}の品目があります（{short}品目）")
    few = sum(1 for it in items if WARN_FEW_ACTUALS in it.warnings)
    if few:
        warnings.append(f"直近の検証週がほとんど欠品週で、予測のずれを測れない品目があります（{few}品目）")
    bad_lot = sum(1 for it in items if WARN_BAD_LOT in it.warnings)
    if bad_lot:
        warnings.append(f"発注単位が小さすぎるか壊れた値の品目があります（{bad_lot}品目）。発注単位1で計算しました")
    if partial_price:
        warnings.append(WARN_ABC_PARTIAL_PRICE)
    if truncated:
        warnings.append(f"品目が多いため、直近26週の出荷数が多い {len(items)} 品目だけ予測しました")
    if counts["unknown"]:
        warnings.append(f"在庫が未入力の品目があります（{counts['unknown']}品目）。在庫CSVを取り込むと判定できます")
    return RunResult(
        as_of_week=any_s.weeks[-1] + timedelta(weeks=1),
        history_weeks=n,
        weeks=future_weeks(any_s.weeks, H),
        items=items,
        weekly_qty=weekly_qty,
        weekly_labor_hours=weekly_hours,
        weekly_person_days=weekly_days,
        status_counts=counts,
        weighted_wape=None if weighted is None else round(weighted, 4),
        avg_fva=round(sum(fvas) / len(fvas), 4) if fvas else None,
        truncated_items=truncated,
        warnings=warnings,
        stockout_items=sum(1 for it in items if it.plan.stockout_week_index is not None),
        fva_baseline=run_fva_baseline(items),
    )


def run_fva_baseline(items: Sequence[ItemForecast]) -> Optional[str]:
    """FVA を出した品目の比べた相手をまとめる（すべて同じならそれ、違えば "mixed"）。"""
    kinds = {it.fva_baseline for it in items if it.fva is not None and it.fva_baseline}
    if not kinds:
        return None
    return next(iter(kinds)) if len(kinds) == 1 else "mixed"


# --------------------------------------------------------------------------
# 荷主向け提案レポート（テンプレートで決定論的に作る。LLM 不使用）
# --------------------------------------------------------------------------
def _md(d: date) -> str:
    return f"{d.month}/{d.day}"


def _fixed1(v: float) -> str:
    """小数1桁の文字（画面の JS ``toFixed(1)`` と同じ丸め。TP-BH13-04）。

    Python の書式 ``:.1f`` は偶数への丸めで 1.25 を「1.2」にするが、画面の人員計画の表は
    toFixed(1) で「1.3」と出す。toFixed は2進数の値そのものを、ちょうど半分なら0から遠い方へ丸める
    ので、Decimal(float)（2進数の値そのもの）を ROUND_HALF_UP で丸める。
    """
    if not math.isfinite(v):
        return f"{v:.1f}"
    return str(Decimal(v).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def build_report(
    run: RunResult, *, center_name: str, client_name: Optional[str], service_level: int,
    is_demo: bool = False,
) -> dict:
    """荷主向け提案レポートの文面と表を作る。

    headline は要点（在庫未入力・欠品の予定・発注準備・人員）。欠品の数は H 週のうちに欠品予測週が
    ある品目（stockout_items。表の「欠品しそうな週」と同じ）で、欠品のおそれ（danger）はその内数。
    在庫が未入力の品目があれば先に知らせ、判定できない品目を「ありません」に含めない。
    risks は欠品予測週の早い順、
    orders は推奨発注量つき（欠品予測週の早い順→発注量の多い順）、excess は在庫週数の多い順。

    品目を絞って予測した（run.truncated_items > 0）ときは、見出しの欠品・人員の文に「出荷数の多い
    N品目のうち」と付け、注記の先頭に抜けた品目数を書く。知らせずに出すと、絞った外の品目の欠品の
    おそれが無いことにされ、人員も一部の品目の合計になるため（TP-BH6-04）。予測の警告（run.warnings。
    ありえない出荷日の行を外した等）も注記に入れる。
    """
    H = len(run.weeks)
    truncated = int(getattr(run, "truncated_items", 0) or 0)
    scope = f"（出荷数の多い {len(run.items)} 品目のうち）" if truncated else ""
    risks = sorted([it for it in run.items if it.plan.status == "danger"],
                   key=lambda it: (it.plan.stockout_week_index if it.plan.stockout_week_index
                                   is not None else 999, it.item_code))
    orders = sorted([it for it in run.items if it.plan.status == "order"],
                    key=lambda it: (it.plan.stockout_week_index if it.plan.stockout_week_index
                                    is not None else 999, -it.plan.order_qty, it.item_code))
    excess = sorted([it for it in run.items if it.plan.status == "excess"],
                    key=lambda it: (-(it.plan.weeks_of_cover if it.plan.weeks_of_cover is not None
                                      else math.inf), it.item_code))
    headline: List[str] = []
    unknown = sum(1 for it in run.items if it.plan.status == "unknown")
    known = len(run.items) - unknown
    # 在庫が未入力の品目は欠品・発注を判定できない。先に知らせ、判定できた品目だけの話は範囲を
    # 書いてから「ありません」と言う（全部未入力なら言い切らない。TP-BH8-03）。
    if unknown:
        headline.append(
            f"在庫が未入力の品目が{scope}{unknown}つあり、欠品・発注は判定できていません"
            "（在庫CSVを取り込むと判定できます）"
        )
    among = "在庫が入っている品目には" if unknown else ""
    # 欠品の数は、表に出す欠品予定（欠品のおそれ＋発注のご提案の「欠品しそうな週」）と同じ
    # 「H 週のうちに欠品予測週がある品目」で数える。今すぐ手を打たないと間に合わないもの
    # （欠品予測週 < リードタイム＋2 = 欠品のおそれ）はその内数（TP-BH8-04）。
    stockouts = sorted([it for it in run.items if it.plan.stockout_week_index is not None],
                       key=lambda it: (it.plan.stockout_week_index, it.item_code))
    if known:
        if stockouts:
            # 「早いものは」は欠品週がいちばん早い品目（欠品のおそれかどうかは問わない）。
            # リードタイムの短い品目は先に欠品しても「発注」になるため、risks から選ぶと
            # いちばん早い欠品を言い漏らす（TP-BH9-02）。
            first = stockouts[0]
            when = _md(first.stockout_week) if first.stockout_week else "近く"
            urgent = (f"うち{len(risks)}つは今すぐ手を打たないと間に合いません。" if risks
                      else "どれも発注で間に合います。")
            headline.append(
                f"{H}週のうちに欠品の予定がある品目が{scope}{len(stockouts)}つあります"
                f"（{urgent}早いものは {when} の週。{first.item_name or first.item_code}）"
            )
        else:
            headline.append(f"{among}{H}週のうちに欠品の予定がある品目は{scope}ありません")
        if orders:
            headline.append(f"{len(orders)}品目で発注の準備が必要です（推奨発注量は下の表）")
        elif excess:
            headline.append(f"在庫が多すぎる品目が{len(excess)}つあります（在庫週数が16週超）")
        else:
            headline.append(f"{among}いま発注を急ぐ品目はありません")
    if run.weekly_person_days:
        peak = max(range(H), key=lambda h: run.weekly_person_days[h])
        avg = sum(run.weekly_person_days) / H
        headline.append(
            f"必要な人員は{scope}週あたり平均 {_fixed1(avg)} 人日、いちばん多いのは "
            f"{_md(run.weeks[peak])} の週で {_fixed1(run.weekly_person_days[peak])} 人日です"
        )
    method_counts: Dict[str, int] = {}
    for it in run.items:
        method_counts[it.method_label] = method_counts.get(it.method_label, 0) + 1
    notes = [
        f"予測のずれは過去{B_DEFAULT}週で検証した値で、将来を保証するものではありません。",
        f"欠品を許す割合は {100 - int(service_level)}%（サービス水準 {int(service_level)}%）で安全在庫を計算しています。",
        "在庫・入荷予定・リードタイムは入力値をもとにしています。最新の値か確認してください。",
        "必要人時は「予測数量 × 1単位の作業時間（標準時間）」で、1人日＝8時間として換算しています。",
    ]
    for w in getattr(run, "warnings", None) or []:
        if w not in notes:
            notes.append(w)
    if truncated:
        notes.insert(0, (
            f"品目が多いため、直近26週の出荷数が多い {len(run.items)} 品目だけでレポートを作りました。"
            f"残りの {truncated} 品目は、欠品のおそれ・発注・在庫過多・人員計画に入っていません。"
        ))
    if is_demo:
        notes.insert(0, "このレポートは架空のサンプルデータで作成しています。")
    return {
        "center_name": center_name,
        "client_name": client_name,
        "as_of_week": run.as_of_week,
        "service_level": int(service_level),
        "is_demo": is_demo,
        "headline": headline,
        "risks": risks,
        "orders": orders,
        "excess": excess,
        "labor_plan": [
            {"week": run.weeks[h].isoformat(), "qty": run.weekly_qty[h],
             "hours": run.weekly_labor_hours[h], "person_days": run.weekly_person_days[h]}
            for h in range(H)
        ],
        "accuracy": {
            "weighted_wape": run.weighted_wape,
            "avg_fva": run.avg_fva,
            "fva_baseline": run.fva_baseline,
            "method_counts": method_counts,
        },
        "notes": notes,
        "truncated_items": truncated,
        "stockout_items": len(stockouts),
    }


# --------------------------------------------------------------------------
# 在庫CSV
# --------------------------------------------------------------------------
_INV_KEYS: Dict[str, List[str]] = {
    "date": ["日付", "在庫日", "棚卸日", "date", "day"],
    "stockout": ["欠品フラグ", "欠品", "stockout", "stock_out", "shortage"],
    "item_code": ["商品コード", "品番", "sku", "item_code", "item", "code", "商品"],
    "on_hand": ["在庫数", "在庫", "on_hand", "onhand", "stock", "inventory", "qty", "数量"],
}
_TRUE_WORDS = {"1", "true", "t", "yes", "y", "○", "◯", "〇", "欠品", "有", "有り", "あり", "✓", "✔"}
# 欠品でないと読める値（在庫数が空のときの理由を分けるのに使う）
_FALSE_WORDS = {"0", "false", "f", "no", "n", "×", "✕", "-", "無", "無し", "なし"}


def _flag_text(value) -> str:
    """欠品フラグを比べる形にする。全角の「１」「ＴＲＵＥ」は NFKC で半角に直す（TP-BH18-07）。"""
    return unicodedata.normalize("NFKC", str(value if value is not None else "")).strip().lower()


def _is_count_header(low: str) -> bool:
    """「欠品数」「欠品数量」「欠品個数」「shortage_qty」など数量の列か（欠品フラグの列にしない）。"""
    return low.endswith(("数", "数量", "qty", "quantity", "count")) or "個数" in low


def map_inventory_columns(headers: Sequence[str]) -> Dict[str, Optional[str]]:
    """在庫CSVの見出しから 日付・商品コード・在庫数・欠品フラグ の列を決める。

    1回目は完全一致、2回目は部分一致（小文字化）。一度使った列は他に使わない。
    商品コードは「商品名」「name」を含む列には当てない。
    欠品フラグは「〜数」「〜数量」など数量の列には当てない（TP-BH7-15）。「欠品数」を
    フラグとして読むと、値がちょうど 1 の行だけ欠品になり（在庫100でも学習から外れる）、
    2 以上の行は欠品にならない。
    """
    norm = [(h, str(h).strip().lower()) for h in headers]
    used: set = set()
    out: Dict[str, Optional[str]] = {k: None for k in _INV_KEYS}
    for exact in (True, False):
        for field_name, keys in _INV_KEYS.items():
            if out[field_name] is not None:
                continue
            for k in keys:
                hit = None
                for h, low in norm:
                    if h in used:
                        continue
                    if field_name == "item_code" and ("名" in low or "name" in low):
                        continue
                    if field_name == "stockout" and _is_count_header(low):
                        continue
                    if (low == k) if exact else (k in low):
                        hit = h
                        break
                if hit is not None:
                    out[field_name] = hit
                    used.add(hit)
                    break
    return out


def _num(value) -> Optional[float]:
    s = str(value if value is not None else "").replace(",", "").replace("，", "").strip()
    if not s:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def inventory_date_ok(d: Optional[date], *, today: Optional[date] = None) -> bool:
    """在庫の日付として使える日か（MIN_PLAUSIBLE_DATE 以上、今日＋FUTURE_GRACE_DAYS 以下）。

    出荷日の drop_future_rows / drop_old_rows と同じ範囲（TP-BH6-08）。打ち間違いの 2062-10-20 の
    在庫行が1行でもあると、日付の文字列がいちばん大きいその行が「最新の在庫」になり、正しい日付で
    取り込み直しても手持ち在庫がその行の値のまま変わらなかったため。today が None なら日本時間の今日。
    """
    if d is None:
        return False
    hi = (today or ship_dates.today_jst()) + timedelta(days=FUTURE_GRACE_DAYS)
    return ship_dates.MIN_PLAUSIBLE_DATE <= d <= hi


def normalize_inventory_rows(
    rows: Sequence[dict], mapping: Dict[str, Optional[str]], *, today: Optional[date] = None,
) -> Tuple[List[dict], List[dict]]:
    """在庫CSVの行 → (正常行 [{date, item_code, on_hand, stockout}], スキップ理由 [{row, reason}])。

    行番号は見出しを1行目とした番号。欠品フラグは 1・true・○・欠品 などを真とする。在庫数が空で
    欠品フラグが真なら在庫0とみなす。同じ品目×日付は後勝ち。
    日付が今日＋14日より先、または 1990-01-01 より前の行は、理由をつけて飛ばす（TP-BH6-08）。
    """
    dc, ic, qc, sc = mapping.get("date"), mapping.get("item_code"), mapping.get("on_hand"), \
        mapping.get("stockout")
    today = today or ship_dates.today_jst()
    limit = today + timedelta(days=FUTURE_GRACE_DAYS)
    good: Dict[Tuple[str, str], dict] = {}
    skipped: List[dict] = []
    for n, r in enumerate(rows, start=2):
        d = parse_loose_date(r.get(dc)) if dc else None
        if d is None:
            skipped.append({"row": n, "reason": "日付が読めません"})
            continue
        if d > limit:
            skipped.append({"row": n, "reason": f"日付が先すぎます（{d.isoformat()}。今日から{FUTURE_GRACE_DAYS}日先まで）"})
            continue
        if d < ship_dates.MIN_PLAUSIBLE_DATE:
            skipped.append({"row": n, "reason": f"日付が古すぎます（{d.isoformat()}）"})
            continue
        code = str(r.get(ic) or "").strip() if ic else ""
        if not code:
            skipped.append({"row": n, "reason": "商品コードが空です"})
            continue
        so_raw = _flag_text(r.get(sc)) if sc else ""
        stockout = so_raw in _TRUE_WORDS
        qty = _num(r.get(qc)) if qc else None
        if qty is None:
            if stockout:
                qty = 0.0
            elif so_raw and so_raw not in _FALSE_WORDS and not str(r.get(qc) or "").strip():
                # 在庫数が空で、欠品フラグが読めない値のときは、読めないのはフラグのほう（TP-BH18-07）
                shown = str(r.get(sc) or "").strip()[:20]
                skipped.append({"row": n, "reason": f"欠品フラグが読めません（{shown}。1・あり・〇 などで入れてください）"})
                continue
            else:
                skipped.append({"row": n, "reason": "在庫数が数字ではありません"})
                continue
        good[(code, d.isoformat())] = {
            "date": d.isoformat(), "item_code": code, "on_hand": max(0.0, qty),
            "stockout": stockout,
        }
    return list(good.values()), skipped
