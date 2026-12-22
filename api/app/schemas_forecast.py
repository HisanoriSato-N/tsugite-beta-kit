"""W2 需要予測の入出力スキーマ（Pydantic v2）。schemas.py が大きいので分けた（設計書 §1.4）。

日付はすべて 'YYYY-MM-DD' 文字列（週は月曜の日付）。
"""
from __future__ import annotations

import uuid
from .utc_time import UtcDateTime
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------
# 品目パラメータ
# --------------------------------------------------------------------------
# 入力の上限（TP-BH2-14）。Python の json は Infinity・NaN を読め、Field(ge=0) は inf を通すので、
# そのまま保存すると応答の JSON 化で 500 になり、その後の品目一覧も 500 になり続ける。
# 有限の値だけを受け（allow_inf_nan=False）、現実的な上限を超えたら 422 にして保存しない。
LOT_SIZE_MIN = 0.001     # 発注単位の下限（engines.forecast.LOT_SIZE_MIN と同じ）
QTY_MAX = 1e12            # 個数（在庫・入荷予定・発注単位）
PRICE_MAX_JPY = 1e10      # 単価（円）
SEC_PER_UNIT_MAX = 86400  # 1個あたりの秒（1日まで）


class OnOrderIn(BaseModel):
    week_offset: int = Field(ge=1, le=52)   # 何週後に入るか（1=来週）
    qty: float = Field(ge=0, le=QTY_MAX, allow_inf_nan=False)


class OnOrderOut(BaseModel):
    week_offset: int                       # 今の予測開始週から何週後か（過ぎたものは0以下）
    qty: float
    arrival_week: Optional[str] = None     # 入荷の週（月曜）。対策前に保存した行は None（TP-BH17-05）


class ForecastItemParamsIn(BaseModel):
    item_name: Optional[str] = Field(default=None, max_length=200)
    on_hand: Optional[float] = Field(default=None, ge=0, le=QTY_MAX, allow_inf_nan=False)
    on_order: List[OnOrderIn] = Field(default_factory=list, max_length=52)
    lead_time_weeks: int = Field(default=2, ge=0, le=52)
    # 下限 0.001（TP-BH15-04。とても小さい値だと予測の計算が無限大になる）
    lot_size: float = Field(default=1, ge=LOT_SIZE_MIN, le=QTY_MAX, allow_inf_nan=False)
    unit_price_jpy: Optional[float] = Field(default=None, ge=0, le=PRICE_MAX_JPY, allow_inf_nan=False)
    sec_per_unit: Optional[float] = Field(default=None, ge=0, le=SEC_PER_UNIT_MAX, allow_inf_nan=False)


class ForecastItemOut(BaseModel):
    """品目と、その在庫・発注パラメータ（未登録なら既定値）。"""
    item_code: str
    item_name: Optional[str] = None
    uom: Optional[str] = None
    has_params: bool = False
    has_shipments: bool = False
    total_qty: float = 0.0                     # 出荷実績の合計
    last_ship_date: Optional[str] = None
    on_hand: Optional[float] = None            # 予測に使う手持ち在庫（パラメータ → 在庫CSVの最新値）
    on_hand_source: Literal["params", "inventory", "none"] = "none"
    params_on_hand: Optional[float] = None     # パラメータに入れた値（NULL=在庫CSVを使う）
    latest_inventory_date: Optional[str] = None
    latest_inventory_qty: Optional[float] = None
    on_order: List[OnOrderOut] = []
    on_order_past: List[OnOrderOut] = []       # 入荷の週になった・過ぎた入荷予定（予測に入れない）
    lead_time_weeks: int = 2
    lot_size: float = 1.0
    unit_price_jpy: Optional[float] = None
    sec_per_unit: Optional[float] = None
    updated_at: Optional[UtcDateTime] = None


# --------------------------------------------------------------------------
# 在庫CSV・販促
# --------------------------------------------------------------------------
class SkippedRowOut(BaseModel):
    row: int
    reason: str


class InventoryImportOut(BaseModel):
    filename: Optional[str] = None
    encoding: str
    rows_read: int
    imported: int                 # 保存した行（品目×日付。後勝ちで重複をまとめた後）
    inserted: int
    updated: int
    items: int
    stockout_rows: int
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    mapping: Dict[str, Optional[str]] = {}
    skipped: int = 0
    skipped_rows: List[SkippedRowOut] = []   # 先頭20件


class InventoryRowOut(BaseModel):
    item_code: str
    date: str
    on_hand: float
    stockout: bool
    source: Optional[str] = None


class PromoIn(BaseModel):
    item_code: Optional[str] = Field(default=None, max_length=100)   # 空=全品目
    week_start: str
    intensity: float = Field(default=100, ge=0, le=10000)
    note: Optional[str] = Field(default=None, max_length=200)


class PromoOut(BaseModel):
    id: uuid.UUID
    center_id: uuid.UUID
    item_code: Optional[str] = None
    week_start: str
    intensity: float
    note: Optional[str] = None
    created_at: Optional[UtcDateTime] = None
    rounded_from: Optional[str] = None   # 月曜以外を入れたとき、元の日付


# --------------------------------------------------------------------------
# 予測
# --------------------------------------------------------------------------
class ForecastRunIn(BaseModel):
    service_level: Literal[90, 95, 98] = 95
    horizon_weeks: int = Field(default=13, ge=4, le=26)
    backtest_weeks: int = Field(default=13, ge=4, le=26)
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    item_codes: Optional[List[str]] = Field(default=None, max_length=500)
    max_items: int = Field(default=200, ge=1, le=500)


class ForecastItemSummaryOut(BaseModel):
    item_code: str
    item_name: Optional[str] = None
    uom: str
    abc_rank: Optional[str] = None
    pattern: str
    pattern_label: str
    method: str
    method_label: str
    wape: Optional[float] = None
    fva: Optional[float] = None
    fva_baseline: Optional[str] = None   # FVA の比べた相手 snaive（前年の同じ週）/ ma8（直近8週の平均）
    next4_qty: float
    on_hand: Optional[float] = None
    weeks_of_cover: Optional[float] = None
    stockout_week: Optional[str] = None
    reorder_point: float
    safety_stock: float
    order_qty: float
    status: str
    status_label: str
    masked_weeks: int        # 欠品で学習から外した週
    capped_weeks: int        # まとめ出荷を抑えた週
    warnings: List[str] = []


class HistoryPointOut(BaseModel):
    week: str
    qty: float
    used_value: Optional[float] = None
    masked: bool
    reason: str
    promo: float
    holiday: str = ""


class ForecastPointOut(BaseModel):
    week: str
    qty: float
    lo80: float
    hi80: float
    promo: float
    projected_stock: Optional[float] = None
    holiday: str = ""


class BacktestOut(BaseModel):
    method: str
    label: str
    # 検証週の実績の合計がマイナスの品目は測れないので null（TP-BH12-12）
    wape: Optional[float] = None
    bias: Optional[float] = None


class BacktestPointOut(BaseModel):
    week: str
    actual: Optional[float] = None
    predicted: float


class ForecastItemDetailOut(ForecastItemSummaryOut):
    as_of_week: str
    service_level: int
    history: List[HistoryPointOut]
    forecast: List[ForecastPointOut]
    backtest: List[BacktestOut]
    backtest_available: bool
    backtest_window: List[BacktestPointOut]
    params: ForecastItemOut
    labor_hours: List[float]
    sec_per_unit: float
    adi: Optional[float] = None
    cv2: float
    sigma: float
    promo_coef: float
    position: float
    lead_time_weeks: int
    lot_size: float


class ForecastRunOut(BaseModel):
    as_of_week: str                 # 予測開始週（最終実績週の翌週の月曜）
    history_weeks: int
    service_level: int
    horizon_weeks: int
    weeks: List[str]                # 予測期間の各週の月曜
    items: List[ForecastItemSummaryOut]
    weekly_qty: List[float]
    weekly_labor_hours: List[float]
    weekly_person_days: List[float]
    status_counts: Dict[str, int]   # danger/order/excess/ok/unknown
    weighted_wape: Optional[float] = None
    avg_fva: Optional[float] = None
    fva_baseline: Optional[str] = None   # snaive / ma8 / mixed（品目で違う）/ None（TP-BH10-06）
    truncated_items: int = 0
    warnings: List[str] = []
    # 予測期間のうちに欠品予測週がある品目数（欠品のおそれ＋発注準備のうち欠品予定あり。TP-BH8-04）
    stockout_items: int = 0


class LaborWeekOut(BaseModel):
    week: str
    qty: float
    hours: float
    person_days: float


class ForecastAccuracyOut(BaseModel):
    weighted_wape: Optional[float] = None
    avg_fva: Optional[float] = None
    fva_baseline: Optional[str] = None   # snaive / ma8 / mixed / None（TP-BH10-06）
    method_counts: Dict[str, int] = {}


class ForecastReportOut(BaseModel):
    center_name: str
    client_name: Optional[str] = None
    as_of_week: str
    service_level: int
    is_demo: bool = False
    headline: List[str]
    risks: List[ForecastItemSummaryOut]
    orders: List[ForecastItemSummaryOut]
    excess: List[ForecastItemSummaryOut]
    labor_plan: List[LaborWeekOut]
    accuracy: ForecastAccuracyOut
    notes: List[str]
    item_count: int = 0
    status_counts: Dict[str, int] = {}
    # 予測から外した品目数（品目が REPORT_MAX_ITEMS を超えたとき）と予測の警告（TP-BH6-04）
    truncated_items: int = 0
    warnings: List[str] = []
    stockout_items: int = 0   # 予測期間のうちに欠品予測週がある品目数（TP-BH8-04）
