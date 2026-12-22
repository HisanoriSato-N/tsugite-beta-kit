"""日次オペレーション・ダッシュボード（決定論・LLM不使用）。

WMS取込の日別集計（qty/延べ工数sec/原価cost）を横断マージし、日別の
生産性（qty/時）と原価（円/個）を出す。売上/請求があれば原価率（原価÷売上）も出す。

異常検知（W7・提案資料 段2「原価率の異常検知（平均±2σ）」）:
- 指標ごとに、期間内の有効日（値が出せた日）の平均 μ と標本標準偏差 s（n−1 で割る）を出し、
  μ + k·s を超える日を「上に外れる」、μ − k·s を下回る日を「下に外れる」とする（k = k_sigma、
  既定 2）。ちょうど境界の値は外れにしない（> / < で判定）。正規分布なら ±2σ の外に出るのは
  約 4.6%（片側 約 2.3%）で、管理図（JIS Z 9020-2 シューハート管理図）の警戒線 2σ と同じ考え方。
- 向きの良し悪し: 単位原価・原価率は上が悪い（warn）／下が良い（info）。生産性は逆。
  悪い向きだけを ``anomaly`` にし、良い向きは記録だけ（info）。
- 有効日が判定できる最小日数 ``min_days_for(k)`` 未満、または s = 0（全日同じ値）のときは
  判定しない（upper/lower は None、戻り値の min_days を画面に「◯日以上で判定」と出す）。
  標本標準偏差で求めた z は、n 日の標本では最大でも (n−1)/√n にしかならない（Shiffler 1988,
  "Maximum Z scores and outliers"）。k=2 なら n≤5 では 1.79 未満で、10倍の日でも外れに
  ならない。判定できない日数で「問題なし」に見せないため、判定しないと明示する。
- ``ratio`` を渡したときだけ、従来の倍率判定（悪い向きに 平均×ratio を超える／平均÷ratio を
  下回る。旧既定 1.25 倍）も併用する。既定 None（倍率判定なし）。

旧版の既定（1.5σ・1.25倍の固定）から変えたため、同じデータでも外れ日が減ることがある。
画面から k_sigma=1.5・ratio=1.25 を選べば旧版と同じ判定に戻せる。
"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import date as _date
from typing import Dict, List, Mapping, Optional, Tuple

from . import ship_dates
from . import wms as wms_engine

# 判定する指標: (キー, 表示名, 上に外れると悪いか)
METRICS: Tuple[Tuple[str, str, bool], ...] = (
    ("cost_per_unit_jpy", "単位原価", True),
    ("productivity", "生産性", False),
    ("cost_ratio", "原価率", True),
)

_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _stdev(values: List[float], mean: float) -> float:
    """標本標準偏差（n−1 で割る。値が 2 つ未満なら 0）。"""
    if len(values) < 2:
        return 0.0
    var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return math.sqrt(var)


def validate_iso_date(value) -> bool:
    """'YYYY-MM-DD' の形で、実在する日付なら True（2026-02-30 は False）。"""
    if not isinstance(value, str) or not _ISO_RE.match(value):
        return False
    try:
        _date.fromisoformat(value)
    except ValueError:
        return False
    return True


def merge_daily(imports_by_date: List[Mapping]) -> Dict[str, Dict]:
    """複数取込の by_date（date/qty/picked_qty/sec/cost）を日付でマージ合算する。

    picked_qty（返品を引かない数量。TP-BH15-06）がない古い集計の行は qty をそのまま使う。
    """
    out: Dict[str, Dict] = {}
    for row in imports_by_date:
        date = str(row.get("date") or "(日付なし)")
        slot = out.setdefault(date, {"date": date, "qty": 0.0, "picked_qty": 0.0, "sec": 0.0, "cost": 0.0})
        qty = float(row.get("qty") or 0.0)
        picked = row.get("picked_qty")
        slot["qty"] += qty
        slot["picked_qty"] += float(picked) if picked is not None else qty
        slot["sec"] += float(row.get("sec") or 0.0)
        slot["cost"] += float(row.get("cost") or 0.0)
    return out


def filter_days(
    daily: List[Mapping], date_from: Optional[str], date_to: Optional[str]
) -> List[Mapping]:
    """期間で日別行を絞る（両端を含む。'YYYY-MM-DD' の文字列比較）。

    期間を指定したときは、日付として読めない行（'(日付なし)' など）を外す。
    どちらも None なら全行をそのまま返す。
    """
    if not date_from and not date_to:
        return list(daily)
    out: List[Mapping] = []
    for r in daily:
        d = str(r.get("date") or "")
        if not validate_iso_date(d):
            continue
        if date_from and d < date_from:
            continue
        if date_to and d > date_to:
            continue
        out.append(r)
    return out


def min_days_for(k_sigma: float) -> int:
    """±kσ で外れを判定できる最小の日数（(n−1)/√n > k となる最小の n。最低 2）。

    標本平均・標本標準偏差（n−1）で出した z の最大値は (n−1)/√n なので、これ以下の日数では
    どんな値でも k を超えない。k=1.5 → 5日、k=2 → 6日、k=3 → 11日。
    """
    k = max(0.0, float(k_sigma))
    n = 2
    while (n - 1) / math.sqrt(n) <= k:
        n += 1
    return n


def _metric_stats(values: List[float], k_sigma: float) -> Dict:
    n = len(values)
    mean = sum(values) / n if n else 0.0
    sd = _stdev(values, mean)
    min_days = min_days_for(k_sigma)
    judged = n >= min_days and sd > 0
    return {
        "mean": mean, "sd": sd, "n": n,
        "upper": mean + k_sigma * sd if judged else None,
        "lower": mean - k_sigma * sd if judged else None,
    }


def _round_stat(st: Dict, digits: int) -> Dict:
    return {
        "mean": round(st["mean"], digits),
        "sd": round(st["sd"], digits),
        "upper": round(st["upper"], digits) if st["upper"] is not None else None,
        "lower": round(st["lower"], digits) if st["lower"] is not None else None,
        "n": st["n"],
    }


def _fmt(metric: str, v: float) -> str:
    if metric == "cost_ratio":
        return f"{round(v * 100, 1)}%"
    if metric == "productivity":
        return f"{round(v, 1)}個/時"
    return f"{round(v, 1)}円/個"


def build_dashboard(
    daily: List[Mapping],
    *,
    revenue_by_date: Optional[Mapping[str, float]] = None,
    k_sigma: float = 2.0,
    ratio: Optional[float] = None,
    today: Optional[_date] = None,
) -> dict:
    """日別行に生産性・単位原価・（売上があれば）原価率と、外れ値の判定を付けて返す。

    各日の ``anomalies`` は ``[{metric, label, direction: "high"|"low", value, mean, sd, z,
    threshold, bad, rule: "sigma"|"ratio"}]``。``anomaly`` は bad が1つでもあれば True、
    ``anomaly_reason`` は bad の理由をつないだ文字列（旧版との互換）。戻り値の ``stats`` は
    指標ごとの {mean, sd, upper, lower, n}（グラフの ±kσ 帯に使う）。

    ありえない出荷日（``ship_dates.plausible_bounds`` の外。9999-12-31・1900-01-01 など）の行は、
    「(日付なし)」と同じく平均・σ・外れの判定に入れず、合計にだけ入れる（TP-BH14-04）。件数は
    ``undated_days`` に足し、日付は ``implausible_dates`` で返す。``today`` は範囲の上限の基準
    （None なら日本時間の今日）。
    """
    rev = revenue_by_date or {}
    days: List[Dict] = []
    for r in sorted(daily, key=lambda x: str(x.get("date"))):
        date = str(r.get("date"))
        qty = float(r.get("qty") or 0.0)
        # 単位原価・生産性の分母は、原価・時間と同じ「ピッキングが起きた数量」（返品を引かない）。
        # 差し引きの qty で割ると、返品のある日だけ単位原価が跳ね、外れ日になっていた（TP-BH15-06）。
        # picked_qty がない行（古い集計・直接渡した行）は qty を使う。
        picked_raw = r.get("picked_qty")
        picked = float(picked_raw) if picked_raw is not None else qty
        sec = float(r.get("sec") or 0.0)
        cost = float(r.get("cost") or 0.0)
        hours = sec / 3600.0
        productivity = round(picked / hours, 2) if hours > 0 else 0.0   # 個/時
        cost_per_unit = round(cost / picked, 2) if picked > 0 else 0.0  # 円/個
        revenue = float(rev.get(date) or 0.0)
        cost_ratio = round(cost / revenue, 4) if revenue > 0 else None  # 原価率
        days.append({
            "date": date,
            "_dated": validate_iso_date(date),
            "_day": ship_dates.parse_day(date) if validate_iso_date(date) else None,
            "qty": round(qty, 1), "picked_qty": round(picked, 1), "hours": round(hours, 2),
            "_cost_raw": cost, "_hours_raw": hours, "_picked_raw": picked, "_qty_raw": qty,
            "cost_jpy": round(cost, 0),
            "productivity": productivity, "cost_per_unit_jpy": cost_per_unit,
            "revenue_jpy": round(revenue, 0) if revenue > 0 else None,
            "cost_ratio": cost_ratio,
            # 原価0円の日（標準時間が未登録の作業だけ・返品だけ）は原価を出せなかった日。原価率の
            # 平均・σ・外れの判定と期間の原価率に入れない（単位原価・生産性と同じ。TP-BH19-04）
            "_cost_ok": cost > 0,
            "anomaly": False, "anomaly_reason": None, "anomalies": [],
        })

    # 有効日: 単位原価・生産性は 0 より大きい日、原価率は売上があり原価が0より大きい日（TP-BH19-04）。
    # 日付として読めない行（'(日付なし)' など）は、期間の指定にかかわらず有効日に入れない（TP-BH4-05）。
    # 日付なしの行は何日分かをまとめた塊なので、1日として平均・σに入れると σ がふくらみ、
    # 本当の外れ日が出なくなる。合計（数量・原価・時間）には入れ、件数は undated_days で知らせる。
    # ありえない出荷日（9999-12-31 などの「日付なしの代わり」）も、日付なしと同じ塊として扱う（TP-BH14-04）
    lo, hi = ship_dates.plausible_bounds([d["_day"] for d in days if d["_day"] is not None], today=today)
    implausible: List[str] = []
    for d in days:
        day = d.pop("_day")
        if d["_dated"] and not (lo <= day <= hi):
            d["_dated"] = False
            implausible.append(d["date"])
    dated = [d for d in days if d["_dated"]]
    valid: Dict[str, List[float]] = {
        "cost_per_unit_jpy": [d["cost_per_unit_jpy"] for d in dated if d["cost_per_unit_jpy"] > 0],
        "productivity": [d["productivity"] for d in dated if d["productivity"] > 0],
        "cost_ratio": [d["cost_ratio"] for d in dated if d["cost_ratio"] is not None and d["_cost_ok"]],
    }
    stats = {m: _metric_stats(valid[m], k_sigma) for m, _, _ in METRICS}

    for d in days:
        reasons: List[str] = []
        if not d.pop("_dated"):
            continue   # 日付なしの行は外れの判定をしない（TP-BH4-05）
        for metric, label, high_bad in METRICS:
            v = d[metric]
            if v is None or (metric != "cost_ratio" and v <= 0):
                continue
            if metric == "cost_ratio" and not d["_cost_ok"]:
                continue   # 原価を出せなかった日は原価率の判定をしない（TP-BH19-04）
            st = stats[metric]
            mean, sd = st["mean"], st["sd"]
            z = (v - mean) / sd if (st["n"] >= 2 and sd > 0) else None
            hit: Optional[Tuple[str, float, str]] = None   # (direction, threshold, rule)
            if st["upper"] is not None and v > st["upper"]:
                hit = ("high", st["upper"], "sigma")
            elif st["lower"] is not None and v < st["lower"]:
                hit = ("low", st["lower"], "sigma")
            elif ratio is not None and mean > 0:
                # 従来の倍率判定は悪い向きだけ（単位原価・原価率は上、生産性は下）。
                if high_bad and v > mean * ratio:
                    hit = ("high", mean * ratio, "ratio")
                elif not high_bad and v < mean / ratio:
                    hit = ("low", mean / ratio, "ratio")
            if hit is None:
                continue
            direction, threshold, rule = hit
            bad = (direction == "high") == high_bad
            digits = 4 if metric == "cost_ratio" else 2
            d["anomalies"].append({
                "metric": metric, "label": label, "direction": direction,
                "value": v, "mean": round(mean, digits), "sd": round(sd, digits),
                "z": round(z, 2) if z is not None else None,
                "threshold": round(threshold, digits), "bad": bad, "rule": rule,
            })
            if bad:
                word = "高い" if direction == "high" else "低い"
                ratio_txt = f"平均比 {round(v / mean, 2)}倍" if mean > 0 else ""
                z_txt = f"{'+' if z >= 0 else ''}{round(z, 1)}σ" if z is not None else ""
                detail = "・".join(t for t in (ratio_txt, z_txt) if t)
                reasons.append(f"{label}が{word}（{_fmt(metric, v)}、{detail}）")
        if reasons:
            d["anomaly"] = True
            d["anomaly_reason"] = " / ".join(reasons)

    # 総数量は丸める前の値を足してから丸める（total_picked_qty と同じ。日ごとに丸めてから足すと、
    # 返品が無いのに 2.4 と 2.5 になり、画面に「返品・訂正の 0.1 個」と出ていた。TP-BH18-05）
    total_qty = sum(d.pop("_qty_raw") for d in days)
    total_cost = sum(d["cost_jpy"] for d in days)
    total_hours = sum(d["hours"] for d in days)
    total_rev = sum(float(d["revenue_jpy"] or 0) for d in days)
    cr = valid["cost_ratio"]
    # 画面の「平均」は期間の合計から出す（総原価÷総数量・総数量÷総時間・原価÷売上）。日ごとの比の
    # 単純平均だと、出荷の少ない日が1日あるだけで5倍ずれ、横の総額から検算して合わなかった（TP-BH15-07）。
    # 数量は返品を引かない数量（TP-BH15-06）。原価率は売上があり原価が0より大きい日の原価・売上だけを足す。
    # 日ごとの平均（±kσ の帯の中心）は stats[...].mean のまま。
    raw_cost = sum(d.pop("_cost_raw") for d in days)
    raw_hours = sum(d.pop("_hours_raw") for d in days)
    raw_picked = sum(d.pop("_picked_raw") for d in days)
    rev_days = [d for d in days if d["revenue_jpy"] is not None and d["_cost_ok"]]
    rev_sum = sum(float(rev.get(d["date"]) or 0.0) for d in rev_days)
    rev_cost = sum(float(d["cost_jpy"]) for d in rev_days)
    avg_cpu = raw_cost / raw_picked if raw_picked > 0 else 0.0
    avg_prod = raw_picked / raw_hours if raw_hours > 0 else 0.0
    avg_cr = rev_cost / rev_sum if rev_sum > 0 else None
    for d in days:
        d.pop("_cost_ok", None)
    return {
        "days": days,
        "total_qty": round(total_qty, 1),
        "total_cost_jpy": round(total_cost, 0),
        "total_hours": round(total_hours, 2),
        "total_revenue_jpy": round(total_rev, 0) if total_rev > 0 else None,
        "total_picked_qty": round(raw_picked, 1),
        "avg_productivity": round(avg_prod, 2),
        "avg_cost_per_unit_jpy": round(avg_cpu, 2),
        "avg_cost_ratio": round(avg_cr, 4) if (cr and avg_cr is not None) else None,
        "anomaly_days": [d["date"] for d in days if d["anomaly"]],
        "undated_days": len(days) - len(dated),
        "implausible_dates": implausible,
        "stats": {
            "cost_per_unit_jpy": _round_stat(stats["cost_per_unit_jpy"], 2),
            "productivity": _round_stat(stats["productivity"], 2),
            "cost_ratio": _round_stat(stats["cost_ratio"], 4),
        },
        "k_sigma": k_sigma,
        "min_days": min_days_for(k_sigma),
        "ratio": ratio,
    }


# --------------------------------------------------------------------------
# 売上 CSV の正規化（W7）
# --------------------------------------------------------------------------
_REV_DATE_ALIASES = ("日付", "年月日", "売上日", "請求日", "計上日", "出荷日", "date", "day")
_REV_AMOUNT_ALIASES = (
    "売上", "売上金額", "売上高", "請求額", "請求金額", "金額", "税抜金額", "amount", "revenue",
    "sales",
)
_YMD_SEP = re.compile(r"^(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?$")


_COUNT_SUFFIX = re.compile(r"(件数|数量|個数|点数|回数|人数|数|count|qty|quantity)\s*([(（][^)）]*[)）])?$")


def _is_count_header(n: str) -> bool:
    """「売上件数」「売上数量（個）」のような数を表す見出しか（金額の列に使わない。TP-BH15-10）。"""
    return bool(_COUNT_SUFFIX.search(n))


def map_revenue_columns(headers: List[str]) -> Dict[str, Optional[str]]:
    """見出しから日付列と金額列を探す（完全一致を先に、次に部分一致）。

    金額の部分一致では件数・数量の見出し（「売上件数」「売上数量（個）」など）を使わない（TP-BH15-10）。
    """
    norm = [(h, unicodedata.normalize("NFKC", h or "").strip().lower()) for h in headers]

    def find(aliases: Tuple[str, ...], exclude: Optional[str] = None,
             skip=lambda n: False) -> Optional[str]:
        for a in aliases:
            for h, n in norm:
                if h != exclude and n == a.lower():
                    return h
        for a in aliases:
            for h, n in norm:
                if h != exclude and not skip(n) and a.lower() in n:
                    return h
        return None

    date_col = find(_REV_DATE_ALIASES)
    # 金額の部分一致では、件数・数量の列は使わない。
    # 「日付,売上件数,売上金額（税込）」で、最初の別名「売上」が「売上件数」に当たり、件数を円として
    # 取り込んでいた（TP-BH15-10。在庫 CSV の _is_count_header と同じ考え方）
    amount_col = find(_REV_AMOUNT_ALIASES, exclude=date_col, skip=_is_count_header)
    return {"date": date_col, "amount": amount_col}


def _parse_rev_date(value: str) -> Optional[str]:
    """'2026-10-01'・'2026/10/1'・'2026年10月1日'・'20261001' を 'YYYY-MM-DD' にする。

    区切りつきの年月日は先に読み、それ以外は wms_engine.parse_date（8桁の数字列）に任せる。
    実在しない日付（2026-02-30 など）や読めない値は None。
    """
    s = unicodedata.normalize("NFKC", value or "").strip()
    if not s:
        return None
    m = _YMD_SEP.match(s)
    if m:
        cand = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    else:
        cand = wms_engine.parse_date(s)
    return cand if cand and validate_iso_date(cand) else None


# 売上1日分の上限（PUT /revenue の RevenueRowIn と CSV 取込で共通。TP-BH5-08）。1日1兆円。
REVENUE_MAX_JPY = 1e12
REVENUE_TOO_LARGE_REASON = "金額が大きすぎます（1日1兆円まで）"


def _parse_amount(value: str) -> Optional[float]:
    """'1,234'・'¥1234'・'1234円'・全角数字を数値にする。読めなければ None。"""
    s = unicodedata.normalize("NFKC", value or "").strip()
    for ch in (",", "¥", "\\", "円", " "):
        s = s.replace(ch, "")
    if not s:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def parse_revenue_rows(
    rows: List[Dict], mapping: Mapping[str, Optional[str]]
) -> Tuple[List[Dict], List[Dict], List[str]]:
    """売上 CSV の行を正規化する。

    戻り値: (正常行 [{line, date, amount_jpy}], スキップ行 [{line, reason}],
    ファイル内で2回以上出た日付（昇順）)。line は見出しを1行目とした行番号（空行は数えない）。
    正常行は重複日付もそのまま含む（合計するか止めるかは呼び出し側が決める）。
    """
    date_col, amount_col = mapping.get("date"), mapping.get("amount")
    good: List[Dict] = []
    skipped: List[Dict] = []
    seen: Dict[str, int] = {}
    for i, row in enumerate(rows):
        line = i + 2
        raw_date = str(row.get(date_col, "") if date_col else "")
        raw_amt = str(row.get(amount_col, "") if amount_col else "")
        d = _parse_rev_date(raw_date)
        if d is None:
            skipped.append({"line": line, "reason": f"日付が読めません（{raw_date.strip() or '空'}）"})
            continue
        amt = _parse_amount(raw_amt)
        if amt is None:
            skipped.append({"line": line, "reason": f"金額が数字ではありません（{raw_amt.strip() or '空'}）"})
            continue
        if amt < 0:
            skipped.append({"line": line, "reason": "金額がマイナスです"})
            continue
        if amt > REVENUE_MAX_JPY:
            skipped.append({"line": line, "reason": REVENUE_TOO_LARGE_REASON})
            continue
        seen[d] = seen.get(d, 0) + 1
        good.append({"line": line, "date": d, "amount_jpy": round(amt, 2)})
    dups = sorted(d for d, n in seen.items() if n > 1)
    return good, skipped, dups


def sum_by_date(good: List[Dict]) -> Dict[str, float]:
    """正常行を日付ごとに合計する（on_duplicate=sum 用。重複がなければそのまま）。"""
    out: Dict[str, float] = {}
    for g in good:
        out[g["date"]] = round(out.get(g["date"], 0.0) + float(g["amount_jpy"]), 2)
    return out


def too_large_sums(amounts: Mapping[str, float]) -> List[str]:
    """合計したあとの金額が有限でない、または REVENUE_MAX_JPY を超える日付（昇順。TP-BH5-08）。

    1行ずつは上限内でも、on_duplicate=sum で足すと上限を超える（1e308 の2行なら inf になる）。
    そのまま保存すると一覧が JSON にできず 500 になるので、呼び出し側は保存せずに 400 にする。
    """
    return sorted(d for d, v in amounts.items() if not math.isfinite(v) or v > REVENUE_MAX_JPY)
