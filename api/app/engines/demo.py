"""サンプルデータ（架空の物流センター1件分）を決定論的に作るエンジン（W1）。

初めて使う人が「サンプルデータを入れて試す」1クリックで、見積もり・WMS取込・ABC・
棚最適化・フロア/動線・日次ダッシュボード・（後続 W2 の）需要予測まで中身ありで見られる
ようにするための入力一式を返す。DB・設定・時刻・LLM は使わない純粋関数。乱数は
``random.Random(seed)`` だけを使うので、同じ引数なら毎回まったく同じ結果になる。

数値はすべて架空。画面とレポートには「架空のサンプル」と出す。

根拠（式の出どころ）:
- 標準時間 = 正味時間 ×（1 + 余裕率）。余裕率は作業強度から決める（JIS Z 8141 の
  標準時間の定義、``standard_time.allowance_for_strain``）。
- 費目は物流ABC（JILS「物流ABC準拠による物流コスト算定・効率化マニュアル」）の
  人件費・スペース費・設備費・資材費・間接費の5区分。
- 需要は「基準量 × トレンド × 季節（年周期の cos）× 祝日係数 × 販促」に雑音を掛けた
  週次系列。提案資料モック（``mock/engine.js`` の SAMPLE_SKUS）と同じ考え方で、
  間欠品（Syntetos-Boylan の分類で intermittent / lumpy になる品）、まとめ出荷、
  欠品週（出荷が需要の 20〜50% に落ちる週）を含める。需要予測（W2）のクレンジングと
  分類の検証に使える。
- 週の数量は平日に [0.24, 0.20, 0.20, 0.18, 0.18] で配分（月曜が多い一般的な形）。
- 需要予測（W2）の在庫・発注パラメータは ``mock/engine.js`` の SAMPLE_SKUS（stock・onOrder・lt・
  lot・price・secPerCase・plan）と同じ値。在庫スナップショットは毎週月曜の値で、欠品週は在庫0・
  欠品フラグあり、それ以外は「その週から3週分の出荷 ×1.0」の決定論的な値（乱数を使わないので、
  既存の出荷・売上の値は変わらない）。最終週の値は手持ち在庫と同じにする。
- 売上は「その日の原価 ÷ 0.62」（原価率 約62%）に ±3% の揺らぎ。決まった2日だけ売上を
  55% に落とし（原価率が上に外れる日）、1日だけケース品（と M1 でバラにした C-310・E-515）の出荷を 25% に落とす
  （人手のかかる作業の比率が上がり、生産性が下に外れる日）。日次ダッシュボードの
  異常検知（平均 ± k·σ）で見つかることを確かめるための仕込み。
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional

from . import cost as cost_engine
from . import standard_time as st_engine
from . import wms as wms_engine

SEED_VERSION = "2026.10-ops5"  # 後続項目で中身を足すたびに上げる（ops2 = W2 需要予測、ops3 = W5 配賦、ops4 = W9 品目の容積、ops5 = M1 バラ出荷）
DEMO_CENTER_NAME = "サンプル物流センター（架空）"
DEMO_HOURLY_RATE_JPY = 1200
DEMO_START = date(2024, 10, 21)  # 月曜。104週＝2年分
DEMO_WEEKS = 104
DEMO_SEED = 20261024
DEMO_IO = (40.0, 380.0)
DEMO_IMPORT_FILENAME = "サンプル出荷データ（2年分・架空）.csv"
DEMO_MAPPED_BY = "sample"

WEEKDAY_SHARES = [0.24, 0.20, 0.20, 0.18, 0.18]  # 月〜金
STORES = ["S1", "S2", "S3"]
COST_RATIO = 0.62
REVENUE_JITTER = 0.03
LOW_REVENUE_FACTOR = 0.55
LOW_SHIP_FACTOR = 0.25  # 40% だと中元・歳暮期の振れ（生産性 0.87倍）に埋もれるため 25%

# 標準アクティビティ（code, 名前, 単位, 正味秒, 作業強度）。
_ACTIVITIES = [
    ("PICK-PALLET", "パレットピッキング", "パレット", 90.0, "heavy"),
    ("PICK-CASE", "ケースピッキング", "ケース", 20.0, "normal"),
    ("PICK-PIECE", "バラピッキング", "個", 8.0, "light"),
    ("SPLIT", "小分け", "個", 15.0, "normal"),
    ("WRAP", "ラッピング", "個", 45.0, "light"),
    ("INSERT", "封入", "枚", 6.0, "light"),
    ("INSPECT", "検品", "個", 5.0, "light"),
    ("PACK", "梱包", "個", 30.0, "normal"),
]

# 費目（月額・架空）。alloc_basis は配賦の基準（W5 で実際に反映）。
# W5 で金額を 1/16 にした（比率は同じ → 全部を作業時間で配賦したときの時間単価は W1 と同じ）。
# サンプルの出荷量（月およそ 2 万回の作業）に対して W1 の金額（人件費 360 万円）は大きすぎ、
# 費目を作業へ直接振り分けると 1 回あたりの単価が実態から外れるため。人件費 22.5 万円 ≒ 標準時間
# から出る月の労務費（約 22 万円）。本社管理費は作業時間で配賦する例として time にした
# （人数も driver_json に入れてあるので、基準を「人数」に変えれば作業へ直接振り分けになる）。
_COST_POOLS = [
    ("labor", "人件費", 225_000.0, "time"),
    ("space", "地代家賃", 56_250.0, "area"),
    ("equipment", "フォークリフト", 15_625.0, "runtime"),
    ("material", "梱包資材", 7_500.0, "usage"),
    ("overhead", "本社管理費", 25_000.0, "time"),
]

# W5: 作業ごとの振り分けの数値（月あたり・架空）。面積㎡・フォークリフト稼働時間・資材使用量・人数。
# 月の処理回数はサンプル出荷から計算されるので入れない。SPLIT・INSPECT はサンプル出荷に出てこない
# （処理回数がない）ので数値を入れない（入れると「処理回数がわからない」で時間配賦に戻る）。
_DRIVERS: Dict[str, Dict[str, float]] = {
    "PICK-PALLET": {"area_m2": 120.0, "runtime_h": 40.0, "headcount": 0.3},
    "PICK-CASE": {"area_m2": 300.0, "headcount": 0.8},
    "PICK-PIECE": {"area_m2": 10.0, "headcount": 0.05},
    "WRAP": {"area_m2": 20.0, "usage": 350.0, "headcount": 0.1},
    "INSERT": {"area_m2": 10.0, "usage": 350.0, "headcount": 0.05},
    "PACK": {"area_m2": 40.0, "usage": 10_000.0, "headcount": 0.7},
}

# 品目（mock/engine.js の SAMPLE_SKUS と同じ形。数値は架空）。
#   base: 週の基準量、trend: 週あたりの伸び率、amp: 季節の振れ幅、peak: 山の日（年初からの日数）
#   noise: 雑音の大きさ、promo: 販促の回数（×2回）、ad_lift: 販促の効き、hol: 祝日係数
#   stockout: 欠品週（0始まりの週番号）、intermittent: 出荷がある週の確率、bulk: まとめ出荷
#   launch: 発売週（それまでは0）、gift: ギフト季節（中元・歳暮）だけ伸びる
_SKUS: List[Dict] = [
    dict(code="A-101", name="缶コーヒー 微糖 24缶", price=2400, base=420, trend=0.0012, amp=0.25,
         peak=30, noise=0.08, promo=5, ad_lift=1.6, hol=(-0.25, 0.1, -0.1), stockout=[40, 41]),
    dict(code="B-205", name="鍋つゆ 寄せ鍋 12袋", price=3600, base=260, trend=0.0008, amp=0.85,
         peak=5, noise=0.10, promo=3, ad_lift=1.2, hol=(0.35, -0.2, -0.3), stockout=[62]),
    dict(code="C-310", name="カップ麺 しょうゆ 12食", price=1800, base=680, trend=0.0025, amp=0.12,
         peak=20, noise=0.07, promo=6, ad_lift=1.0, hol=(0.2, 0.05, 0.05), stockout=[]),
    dict(code="D-402", name="ギフトセット 和菓子詰合せ", price=4500, base=40, trend=0.0, amp=0.0,
         peak=0, noise=0.15, promo=0, ad_lift=0.0, hol=(0.0, 0.0, 0.0), stockout=[9], gift=True),
    dict(code="E-515", name="日焼け止め ジェル 48個", price=9600, base=150, trend=0.0, amp=1.0,
         peak=190, noise=0.12, promo=2, ad_lift=0.9, hol=(-0.2, 0.3, 0.1), stockout=[86]),
    dict(code="F-620", name="補修部品 ノズル交換キット", price=12000, base=6, trend=0.0, amp=0.0,
         peak=0, noise=0.5, promo=0, ad_lift=0.0, hol=(-0.5, -0.3, -0.3), stockout=[],
         intermittent=0.35),
    dict(code="G-733", name="業務用 洗剤 18L", price=15000, base=30, trend=0.0, amp=0.1,
         peak=60, noise=0.6, promo=0, ad_lift=0.0, hol=(-0.4, -0.2, -0.2), stockout=[],
         intermittent=0.45),
    dict(code="H-840", name="新商品 プロテインバー 36本", price=7200, base=180, trend=0.02, amp=0.0,
         peak=0, noise=0.12, promo=1, ad_lift=1.2, hol=(0.0, 0.0, 0.0), stockout=[], launch=84),
    dict(code="I-951", name="防災用 保存水 2L×6", price=1500, base=120, trend=0.0, amp=0.15,
         peak=245, noise=0.35, promo=0, ad_lift=0.0, hol=(0.0, 0.0, 0.0), stockout=[],
         bulk=[(33, 4.5), (70, 3.5)]),
    dict(code="J-060", name="ドッグフード 成犬用 4袋", price=5200, base=300, trend=0.0015, amp=0.05,
         peak=100, noise=0.07, promo=4, ad_lift=1.4, hol=(0.1, 0.0, 0.0), stockout=[97, 98]),
]

# 需要予測（W2）: 在庫・入荷予定・リードタイム・発注単位・1個の作業秒・販促予定（mock/engine.js と同値）。
#   on_order: [(何週後か 1=来週, 数量)]、plan: [(予測期間の何週目か 0始まり, 販促の強さ)]
_FORECAST_PARAMS: Dict[str, Dict] = {
    "A-101": dict(stock=1500, on_order=[(1, 600)], lt=2, lot=50, sec=56, plan=[(4, 120)]),
    "B-205": dict(stock=1100, on_order=[], lt=3, lot=40, sec=56, plan=[(6, 150)]),
    "C-310": dict(stock=2400, on_order=[(2, 1500)], lt=2, lot=100, sec=48, plan=[]),
    "D-402": dict(stock=260, on_order=[], lt=4, lot=20, sec=160, plan=[]),
    "E-515": dict(stock=1500, on_order=[], lt=6, lot=30, sec=64, plan=[]),
    "F-620": dict(stock=30, on_order=[], lt=5, lot=2, sec=240, plan=[]),
    "G-733": dict(stock=260, on_order=[], lt=3, lot=6, sec=180, plan=[]),
    "H-840": dict(stock=700, on_order=[(1, 480)], lt=3, lot=24, sec=56, plan=[(3, 80)]),
    "I-951": dict(stock=3200, on_order=[], lt=2, lot=60, sec=72, plan=[]),
    "J-060": dict(stock=380, on_order=[(2, 400)], lt=2, lot=40, sec=60, plan=[(5, 150)]),
}

# 荷姿（基本は CS）。D-402 はラッピング＋チラシ封入1枚。
# M1: バラ（PC）が F-620（月約18回）だけだと、面積で振り分ける地代家賃をその回数で割るため
# バラピッキングの単価が1回 ¥65 と非現実的になった。店舗へ個で出す C-310（カップ麺）・E-515
# （日焼け止め）もバラにし、バラ 月約4,100回・ケース 月約5,200回と同じくらい出るようにした。
_PIECE_M1 = {"C-310", "E-515"}
_UOM = {"F-620": "PC", "I-951": "PL", **{c: "PC" for c in _PIECE_M1}}
_WRAP = {"D-402"}
_INSERT = {"D-402": 1}

# 現配置は「わざと非効率」（出荷の多い A-101 を遠い B 区画、C-310 をバラ棚のいちばん奥 C-06、
# 少ない F-620 をバラ棚でいちばん近い C-01）。M1 でバラにした C-310・E-515 はバラ棚（C 区画）に置く。
# どの棚も置ける品目数（capacity=1）以内、荷姿に合う種類の棚にする（TP-BH9-01）。M1 で E-515 を
# C-02 に移したとき、ケース品の G-733 も C-02（バラ棚）にいて重なっていたので、G-733 は空いている
# ケース棚 B-03 に置く。バラ品の F-620 もケース棚 A-01 にいたので、バラ棚でいちばん出荷口に近い
# C-01 に置く（出荷の少ない品がバラ棚の一等地にいる、という「わざと非効率」はそのまま）。
_CURRENT_LOCATION = {
    "A-101": "B-08", "B-205": "B-05", "C-310": "C-06", "D-402": "A-03", "E-515": "C-02",
    "F-620": "C-01", "G-733": "B-03", "H-840": "B-06", "I-951": "P-01", "J-060": "A-04",
}


# W9: 品目マスタ（1出荷単位の保管容積 ㎥・架空）。ギフト・洗剤・保存水（パレット単位）は大きめ。
# 危険物区分はすべて無し（サンプルの危険物棚 P-02 は「置ける」側の区分なので、品目に区分を
# 付けると P-02 にしか置けなくなる。区分の動きはテストで別に確かめる）。
_ITEM_VOLUMES: Dict[str, float] = {
    "A-101": 0.012, "B-205": 0.018, "C-310": 0.030, "D-402": 0.060, "E-515": 0.015,
    "F-620": 0.002, "G-733": 0.025, "H-840": 0.010, "I-951": 0.900, "J-060": 0.020,
}


@dataclass
class DemoDataset:
    """架空センター1件分のサンプル（DB に入れる前の素の値）。"""

    center: dict
    activities: List[dict]
    cost_pools: List[dict]
    locations: List[dict]
    items: List[dict]
    shipment_records: List[dict]  # wms_engine.apply_mapping() と同じ正規化レコード
    revenue_rows: List[dict]      # {date, amount_jpy}
    weekly_demand: List[dict] = field(default_factory=list)  # 品目×週（W2 の検証用・欠品フラグ付き）
    anomaly_dates: Dict[str, List[str]] = field(default_factory=dict)  # 仕込んだ外れ日
    # W2: 需要予測の品目パラメータ・在庫スナップショット・販促（過去の実績＋予測期間の予定）
    forecast_params: List[dict] = field(default_factory=list)
    inventory_snapshots: List[dict] = field(default_factory=list)
    promo_events: List[dict] = field(default_factory=list)
    # W9: 品目マスタ [{item_code, item_name, unit_volume, hazard_flags}]（W5 の振り分けの数値は activities[].driver_json）
    item_volumes: List[dict] = field(default_factory=list)


# --------------------------------------------------------------------------
# 小さな部品
# --------------------------------------------------------------------------
def _holidays(week_start: date) -> tuple[int, int, int]:
    """その週（月〜日）に 年末年始・GW・お盆 がかかるか（1/0）。"""
    ny = gw = obon = 0
    for i in range(7):
        d = week_start + timedelta(days=i)
        k = d.month * 100 + d.day
        if 1222 <= k <= 1231 or 101 <= k <= 104:
            ny = 1
        if 428 <= k <= 506:
            gw = 1
        if 810 <= k <= 816:
            obon = 1
    return ny, gw, obon


def _day_of_year(d: date) -> int:
    return (d - date(d.year, 1, 1)).days


def _gift_season(d: date) -> float:
    """ギフト品の季節係数（中元 6/21〜7月＝6倍、歳暮 11/26〜12/24＝7倍、他は1）。"""
    m, dd = d.month, d.day
    if m == 7 or (m == 6 and dd > 20):
        return 6.0
    if (m == 12 and dd < 25) or (m == 11 and dd > 25):
        return 7.0
    return 1.0


def _locations() -> List[dict]:
    """棚24（A=I/O近く・B=中間・C=バラ・P=パレット）。io_distance = I/O点からの直線距離。"""
    io_x, io_y = DEMO_IO
    out: List[dict] = []

    def add(code: str, zone: str, x: float, y: float, st: str, hazard: Optional[str] = None):
        out.append({
            "code": code, "zone": zone, "storage_type": st, "capacity": 1,
            "hazard_flags": hazard, "x": x, "y": y,
            "io_distance": round(math.hypot(x - io_x, y - io_y), 3),
        })

    for i in range(8):
        add(f"A-{i + 1:02d}", "A", 100.0 + 50.0 * i, 340.0, "case")
    for i in range(8):
        add(f"B-{i + 1:02d}", "B", 100.0 + 50.0 * i, 200.0, "case")
    for i in range(6):
        add(f"C-{i + 1:02d}", "C", 100.0 + 50.0 * i, 80.0, "piece")
    add("P-01", "P", 560.0, 340.0, "pallet")
    add("P-02", "H", 560.0, 120.0, "pallet", "flammable")
    return out


def _weekly_series(sku: dict, idx: int, rng: random.Random, start: date, weeks: int) -> List[dict]:
    """1品目の週次出荷（mock/engine.js の makeSample と同じ式）。"""
    promo_weeks: set[int] = set()
    span = max(1, weeks - 8)
    for _ in range(int(sku.get("promo", 0)) * 2):
        promo_weeks.add(4 + int(rng.random() * span))
    ny_c, gw_c, obon_c = sku["hol"]
    rows: List[dict] = []
    for t in range(weeks):
        d = start + timedelta(weeks=t)
        ad = round(50 + rng.random() * 150) if t in promo_weeks else 0
        launch = sku.get("launch")
        if launch is not None and t < launch:
            rows.append({"item_code": sku["code"], "week": t, "week_start": d.isoformat(),
                         "qty": 0, "ad": 0, "stockout": False, "pre_launch": True,
                         "bulk": False})
            continue
        tt = t - launch if launch is not None else t
        seas = 1.0 + sku["amp"] * math.cos(2 * math.pi * (_day_of_year(d) - sku["peak"]) / 365.25)
        if sku.get("gift"):
            seas = _gift_season(d)
        ny, gw, obon = _holidays(d)
        hol = 1.0 + ny_c * ny + gw_c * gw + obon_c * obon
        mean = max(0.0, sku["base"] * (1.0 + sku["trend"] * tt) * seas * hol)
        if launch is not None:
            mean *= min(1.0, 0.35 + tt * 0.05)
        if ad:
            mean *= 1.0 + sku["ad_lift"] * ad / 400.0
        p = sku.get("intermittent")
        if p:
            if rng.random() < p:
                q = max(1, round(mean / p * math.exp(0.5 * rng.gauss(0.0, 1.0)) * 0.8))
            else:
                q = 0
        else:
            q = max(0, round(mean * (1.0 + sku["noise"] * rng.gauss(0.0, 1.0))))
        is_bulk = False
        for bt, mult in sku.get("bulk", []):
            if bt == t:
                q = round(q * mult)
                is_bulk = True
        so = False
        if t in sku.get("stockout", []):
            q = round(q * (0.2 + rng.random() * 0.3))
            so = True
        rows.append({"item_code": sku["code"], "week": t, "week_start": d.isoformat(),
                     "qty": int(q), "ad": int(ad), "stockout": so, "pre_launch": False,
                     "bulk": is_bulk})
    return rows


def _split_week(qty: int) -> List[int]:
    """週の数量を月〜金へ配分（切り捨て、端数は月曜）。"""
    parts = [int(qty * s) for s in WEEKDAY_SHARES]
    parts[0] += qty - sum(parts)
    return parts


def _split_stores(qty: int, rotate: int) -> List[tuple[str, int]]:
    """1日の数量を店舗へ配分。多い日は3店、中くらいは2店、少ない日は1店（店は日ごとに回す）。"""
    if qty >= 30:
        shares = [0.5, 0.3, 0.2]
    elif qty >= 10:
        shares = [0.6, 0.4]
    else:
        shares = [1.0]
    parts = [int(qty * s) for s in shares]
    parts[0] += qty - sum(parts)
    out = []
    for k, q in enumerate(parts):
        if q > 0:
            out.append((STORES[(rotate + k) % len(STORES)], q))
    return out


# --------------------------------------------------------------------------
# 本体
# --------------------------------------------------------------------------
def build_demo_dataset(
    *, start: date = DEMO_START, weeks: int = DEMO_WEEKS, seed: int = DEMO_SEED
) -> DemoDataset:
    """架空センター1件分のサンプルを決定論的に作る（random.Random(seed) のみ使用）。

    start は月曜日を想定（週の平日配分のため）。weeks は 1 以上。
    """
    if weeks < 1:
        raise ValueError("weeks は 1 以上にしてください")
    rng = random.Random(seed)

    activities = []
    for code, name, uom, net, strain in _ACTIVITIES:
        allowance = st_engine.allowance_for_strain(strain)
        activities.append({
            "code": code, "name": name, "uom": uom, "strain": strain, "net_sec": net,
            "allowance_pct": allowance, "std_sec": st_engine.standard_time(net, allowance),
            "material_cost_jpy": 0.0,
            "driver_json": dict(_DRIVERS[code]) if code in _DRIVERS else None,
        })
    cost_pools = [
        {"kind": k, "name": n, "amount_jpy": a, "period": None, "alloc_basis": b}
        for k, n, a, b in _COST_POOLS
    ]
    locations = _locations()
    items = [
        {"code": s["code"], "name": s["name"], "uom": _UOM.get(s["code"], "CS"),
         "unit_price_jpy": float(s["price"]), "current_location": _CURRENT_LOCATION[s["code"]]}
        for s in _SKUS
    ]

    weekly: List[dict] = []
    for i, sku in enumerate(_SKUS):
        weekly.extend(_weekly_series(sku, i, rng, start, weeks))

    # 平日の一覧と、仕込む外れ日（末尾から数えて決める。weeks が小さくても範囲内に収める）。
    business_days = [start + timedelta(weeks=t, days=d) for t in range(weeks) for d in range(5)]
    n_days = len(business_days)

    def _pick(back: int) -> str:
        return business_days[max(0, n_days - back)].isoformat()

    low_revenue = sorted({_pick(45), _pick(25)})
    low_ship = _pick(12)
    if low_ship in low_revenue:
        low_ship = business_days[-1].isoformat()

    by_item = {s["code"]: s for s in _SKUS}
    records: List[dict] = []
    for row in weekly:
        if row["qty"] <= 0:
            continue
        code = row["item_code"]
        sku = by_item[code]
        week_start = date.fromisoformat(row["week_start"])
        for d, day_qty in enumerate(_split_week(int(row["qty"]))):
            day = week_start + timedelta(days=d)
            iso = day.isoformat()
            # 外れ日の仕込みは ops4 と同じ品目に掛ける（M1 でバラにした品目も含める。需要予測の
            # 参照値と、生産性が下に外れる日の形を変えないため）。
            cut = _UOM.get(code, "CS") == "CS" or code in _PIECE_M1
            if iso == low_ship and cut and code not in _WRAP:
                day_qty = int(day_qty * LOW_SHIP_FACTOR)
            if day_qty <= 0:
                continue
            ymd = day.strftime("%Y%m%d")
            for store, q in _split_stores(day_qty, row["week"] * 5 + d + _SKUS.index(sku)):
                records.append({
                    "order_no": f"S{ymd}-{store}",
                    "ship_date": iso,
                    "store_code": store,
                    "carrier_code": None,
                    "item_code": code,
                    "item_name": sku["name"],
                    "qty": float(q),
                    "uom": _UOM.get(code, "CS"),
                    "location_code": _CURRENT_LOCATION[code],
                    "worker_code": None,
                    "lot": None,
                    "expiry": None,
                    "wrap_flag": code in _WRAP,
                    "insert_count": _INSERT.get(code, 0),
                    "split_unit": 0,
                })
    records.sort(key=lambda r: (r["ship_date"], r["order_no"], r["item_code"]))

    # 売上 = その日の原価 ÷ 0.62 ×（1 ± 3%）。原価は取込と同じ式（W5: 費目別配賦の単価 × 回数）。
    workload = demo_workload(records, activities, cost_pools)
    revenue_rows: List[dict] = []
    for d in workload["by_date"]:
        cost = float(d["cost"])
        if cost <= 0:
            continue
        amount = cost / COST_RATIO * (1.0 + rng.uniform(-REVENUE_JITTER, REVENUE_JITTER))
        if d["date"] in low_revenue:
            amount *= LOW_REVENUE_FACTOR
        revenue_rows.append({"date": d["date"], "amount_jpy": float(round(amount))})

    forecast_params, snapshots, promos = _forecast_inputs(weekly, start, weeks)

    return DemoDataset(
        center={
            "name": DEMO_CENTER_NAME,
            "hourly_rate_jpy": DEMO_HOURLY_RATE_JPY,
            "layout_json": {"io": {"x": DEMO_IO[0], "y": DEMO_IO[1]}},
        },
        activities=activities,
        cost_pools=cost_pools,
        locations=locations,
        items=items,
        shipment_records=records,
        revenue_rows=revenue_rows,
        weekly_demand=weekly,
        anomaly_dates={"low_revenue": low_revenue, "low_shipment": [low_ship]},
        forecast_params=forecast_params,
        inventory_snapshots=snapshots,
        promo_events=promos,
        item_volumes=[
            {"item_code": sk["code"], "item_name": sk["name"],
             "unit_volume": _ITEM_VOLUMES[sk["code"]], "hazard_flags": None}
            for sk in _SKUS
        ],
    )


def demo_workload(records: List[dict], activities: List[dict], cost_pools: List[dict]) -> Dict:
    """サンプル出荷の延べ工数・原価を、取込（ops_shared.cost_context）と同じ費目別配賦で出す。

    1. 回数は単価に依存しないので、まず時間単価で集計して作業ごとの月の処理回数を出す。
    2. その回数で allocate() → 作業ごとの上乗せを資材費に足して compute_workload（取込と同じ）。
    ops_demo のサンプル取込もこの値と一致する（同じ式・同じ入力）。
    """
    plain = {a["code"]: a for a in activities}
    rate = cost_engine.charge_rate(DEMO_HOURLY_RATE_JPY, cost_pools)
    volumes = cost_engine.monthly_volumes(wms_engine.compute_workload(records, plain, rate.full_rate_jpy))
    drivers = [
        cost_engine.ActivityDriver(
            key=a["code"], code=a["code"], name=a["name"], std_sec=float(a["std_sec"]),
            material_cost_jpy=float(a.get("material_cost_jpy") or 0.0),
            monthly_volume=volumes.get(a["code"]) or None, drivers=a.get("driver_json") or {},
        )
        for a in activities
    ]
    al = cost_engine.allocate(DEMO_HOURLY_RATE_JPY, cost_pools, drivers)
    by_code = {
        a["code"]: {
            "std_sec": a["std_sec"],
            "material_cost_jpy": float(a.get("material_cost_jpy") or 0.0)
            + al.per_activity[a["code"]]["surcharge_jpy"],
            "name": a["name"],
        }
        for a in activities
    }
    return wms_engine.compute_workload(records, by_code, al.time_rate_jpy)


def _forecast_inputs(weekly: List[dict], start: date, weeks: int) -> tuple[List[dict], List[dict], List[dict]]:
    """W2 用の品目パラメータ・在庫スナップショット・販促を、週次需要から決定論的に作る（乱数なし）。"""
    params: List[dict] = []
    snaps: List[dict] = []
    promos: List[dict] = []
    by_item: Dict[str, List[dict]] = {}
    for row in weekly:
        by_item.setdefault(row["item_code"], []).append(row)
    for sku in _SKUS:
        code = sku["code"]
        fp = _FORECAST_PARAMS[code]
        params.append({
            "item_code": code, "item_name": sku["name"], "on_hand": float(fp["stock"]),
            "on_order_json": [{"week_offset": w, "qty": float(q)} for w, q in fp["on_order"]],
            "lead_time_weeks": int(fp["lt"]), "lot_size": float(fp["lot"]),
            "unit_price_jpy": float(sku["price"]), "sec_per_unit": float(fp["sec"]),
        })
        rows = sorted(by_item.get(code, []), key=lambda r: r["week"])
        live = [r for r in rows if not r["pre_launch"]]
        for i, r in enumerate(live):
            if r["stockout"]:
                on_hand, so = 0.0, True
            elif i == len(live) - 1:
                on_hand, so = float(fp["stock"]), False
            else:
                ahead = sum(x["qty"] for x in live[i:i + 3])
                on_hand, so = float(max(1, round(ahead * 1.0))), False
            snaps.append({"item_code": code, "date": r["week_start"], "on_hand": on_hand,
                          "stockout": so, "source": "sample"})
            if r["ad"]:
                promos.append({"item_code": code, "week_start": r["week_start"],
                               "intensity": float(r["ad"]), "note": "過去の販促（架空）"})
        for w, a in fp["plan"]:
            ws = start + timedelta(weeks=weeks + w)
            promos.append({"item_code": code, "week_start": ws.isoformat(),
                           "intensity": float(a), "note": "販促予定（架空）"})
    return params, snaps, promos
