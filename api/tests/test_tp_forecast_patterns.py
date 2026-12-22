"""テストプラン TP-FC（需要予測エンジンの境界・数値の妥当性）。docs/TEST_PLAN.md §3。

既存の test_forecast_engine.py で足りない「0件・1件・データ不足・極端値・欠品のみ・間欠需要・
新商品・52週未満」の境界と、既知の系列での手法選択・安全在庫・発注量・判定の数値を確かめる。
数値はすべて架空。
"""
from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from app.engines import forecast as fe

START = date(2024, 1, 1)  # 月曜
Z = fe.Z_SERVICE


def _series(qty, *, code="X-1", stockout=None, promo=None, future_promo=None, uom="CS"):
    weeks = [START + timedelta(weeks=i) for i in range(len(qty))]
    return fe.ItemSeries(
        item_code=code, item_name=code, uom=uom, weeks=weeks, qty=[float(q) for q in qty],
        promo=list(promo or []), stockout=list(stockout or []),
        future_promo=list(future_promo or []),
    )


def _methods(it):
    return {b["method"] for b in it.backtest}


def _finite(it):
    vals = list(it.forecast) + list(it.lo80) + list(it.hi80) + [it.sigma, it.plan.safety_stock,
                                                                 it.plan.reorder_point, it.plan.order_qty]
    return all(math.isfinite(v) for v in vals)


# --------------------------------------------------------------------------
# TP-FC-01〜05: 履歴の長さで使える手法が変わる（52週未満・60週・70週）
# --------------------------------------------------------------------------
def test_tp_fc_01_constant_series_picks_moving_average_and_zero_sigma():
    """一定（毎週10）の30週: 安定・移動平均8週・ずれ0・σ0・予測は10のまま。"""
    it = fe.forecast_item(_series([10] * 30), fe.ItemParams(on_hand=100))
    assert it.classification.type == "smooth" and it.classification.cv2 == 0.0
    assert it.method == "ma8" and it.wape == 0.0 and it.sigma == 0.0
    assert it.forecast == [10.0] * 13
    assert it.lo80 == it.forecast == it.hi80          # σ=0 なら区間の幅0
    assert it.backtest_available is True


@pytest.mark.parametrize("weeks, snaive, hw", [
    (40, False, False),    # 52週未満: 前年同週・HW は候補に入らない
    (59, False, False),    # 有効59週: 前年同週の条件（60）に1足りない
    (60, False, False),    # 60週: 有効週は足りるが、検証の最初の週の前年同週（−53）がまだ無い（TP-BH2-06）
    (65, False, False),    # 65週: end=52。−53 週がまだ無い
    (66, True, False),     # 66週: end=53。検証の全週で前年同週が取れる → 候補に入る
    (69, True, False),     # 69週: HW（70）に1足りない
    (70, True, True),      # 70週: HW も候補
])
def test_tp_fc_02_candidate_methods_by_history_length(weeks, snaive, hw):
    qty = [100 + 30 * math.cos(2 * math.pi * t / 52) for t in range(weeks)]
    it = fe.forecast_item(_series(qty), fe.ItemParams(on_hand=1000))
    m = _methods(it)
    assert "ma8" in m and "regression" in m and "sba" not in m
    assert ("snaive" in m) is snaive
    assert ("holt_winters" in m) is hw


def test_tp_fc_03_under_52_weeks_has_no_seasonal_baseline_fva_uses_ma8():
    """52週未満は前年同週が無いので、FVA の基準は移動平均8週になる。"""
    qty = [50 + (t % 4) * 5 for t in range(30)]
    it = fe.forecast_item(_series(qty), fe.ItemParams(on_hand=100))
    ma8 = next(b for b in it.backtest if b["method"] == "ma8")
    best = it.backtest[0]
    expected = 0.0 if ma8["wape"] == 0 else round(1 - best["wape"] / ma8["wape"], 4)
    assert it.fva == pytest.approx(expected, abs=1e-4)


def test_tp_fc_04_short_history_between_8_and_17_weeks_no_backtest():
    """8〜16週（13+4 未満）: バックテストなし・移動平均8週・確かさは要確認。"""
    for n in (8, 12, 16):
        run = fe.run_forecast({"A": _series([20] * n)}, {"A": fe.ItemParams(on_hand=100)})
        it = run.items[0]
        assert it.backtest_available is False and it.method == "ma8"
        assert fe.WARN_SHORT in it.warnings and it.wape is None and it.fva is None
        assert it.forecast == [20.0] * 13
    # ちょうど17週（B+4）ならバックテストする
    it = fe.forecast_item(_series([20] * 17), fe.ItemParams(on_hand=100))
    assert it.backtest_available is True


def test_tp_fc_05_seven_weeks_is_error_eight_is_ok():
    with pytest.raises(fe.ForecastInputError):
        fe.run_forecast({"A": _series([5] * 7)})
    assert fe.run_forecast({"A": _series([5] * 8)}).history_weeks == 8


# --------------------------------------------------------------------------
# TP-FC-06〜09: 0件・1件・全0・欠品のみ
# --------------------------------------------------------------------------
def test_tp_fc_06_zero_records_gives_empty_series():
    weeks, series = fe.weekly_series([])
    assert weeks == [] and series == {}
    # 日付が読めない・品目コード空の行だけでも 0件
    weeks, series = fe.weekly_series([{"ship_date": "不明", "item_code": "A", "qty": 1},
                                      {"ship_date": "2026-01-05", "item_code": " ", "qty": 1}])
    assert series == {}


def test_tp_fc_07_single_record_is_one_week():
    weeks, series = fe.weekly_series([{"ship_date": "2026-01-07", "item_code": "A", "qty": 3}])
    assert weeks == [date(2026, 1, 5)] and series["A"].qty == [3.0]
    with pytest.raises(fe.ForecastInputError, match="8週より短い"):
        fe.run_forecast(series)


def test_tp_fc_08_all_zero_after_launch_never_crashes():
    """発売後に一度出て以降すべて0: 例外なし・予測は0以上・有限。"""
    it = fe.forecast_item(_series([5] + [0] * 29), fe.ItemParams(on_hand=10))
    assert _finite(it) and min(it.forecast) >= 0


def test_tp_fc_09_stockout_only_series_masks_everything_and_is_finite():
    """全週が欠品: 学習に使える週0 → バックテストなし・例外なし。"""
    n = 20
    it = fe.forecast_item(_series([3] * n, stockout=[True] * n), fe.ItemParams(on_hand=0))
    assert it.clean.stockout_weeks == n and all(it.clean.mask)
    assert it.classification.n_live == 0 and it.backtest_available is False
    assert fe.WARN_SHORT in it.warnings
    assert _finite(it) and min(it.forecast) >= 0


# --------------------------------------------------------------------------
# TP-FC-10〜12: 新商品・間欠・極端値
# --------------------------------------------------------------------------
def test_tp_fc_10_new_product_pre_launch_weeks_masked():
    """発売前20週は0（発売前）→ マスク。発売後30週で学習し、予測は発売後の水準。"""
    qty = [0] * 20 + [40] * 30
    it = fe.forecast_item(_series(qty), fe.ItemParams(on_hand=200))
    assert it.clean.reasons[:20] == ["発売前"] * 20 and it.clean.reasons[20] == ""
    assert it.classification.n_live == 30 and it.classification.type == "smooth"
    assert it.forecast == [40.0] * 13


def test_tp_fc_11_intermittent_short_series_classified_and_limited_methods():
    """0,0,0,20 の繰り返し48週 → とびとび。候補は移動平均8週と SBA だけ。

    先頭の0×3週は「発売前」でマスクされ、SBA の間隔の初期値が1になるため、短い系列では
    SBA が上振れして移動平均8週が選ばれることがある（どちらでも可。値は有限・0以上）。
    """
    qty = [0, 0, 0, 20] * 12
    it = fe.forecast_item(_series(qty), fe.ItemParams(on_hand=100))
    assert it.classification.type == "intermittent"
    # 有効45週 ÷ 出荷あり12週 = 3.75
    assert it.classification.adi == pytest.approx(3.75)
    assert _methods(it) == {"ma8", "sba"}             # 回帰・HW は smooth/erratic のみ
    assert it.method in ("ma8", "sba") and _finite(it)


def test_tp_fc_11a_long_intermittent_picks_sba_with_known_value():
    """20,0,0,0,0 の繰り返し105週 → SBA。間隔 p は 1 から α=0.15 で 5 へ近づく（20回更新）。

    予測 = (1−α/2)·z/p、z=20、p = 5 − 4·0.85^20 ≈ 4.845 → 約 3.82。
    """
    qty = [20, 0, 0, 0, 0] * 21
    it = fe.forecast_item(_series(qty), fe.ItemParams(on_hand=100))
    assert it.classification.type == "intermittent" and it.method == "sba"
    a = fe.SBA_ALPHA
    p = 5 - 4 * (1 - a) ** 20
    assert it.forecast[0] == pytest.approx((1 - a / 2) * 20 / p, abs=0.01)
    assert len(set(it.forecast)) == 1                 # 一定値


def test_tp_fc_11b_lumpy_series_uses_intermittent_methods():
    qty = [0, 0, 80, 0, 5, 0, 0, 0, 40, 0, 0, 2] * 4
    it = fe.forecast_item(_series(qty), fe.ItemParams(on_hand=100))
    assert it.classification.type == "lumpy"
    assert it.method in ("sba", "ma8") and "regression" not in _methods(it)


def test_tp_fc_12_extreme_values_stay_finite_and_non_negative():
    """1e9 の外れ値・大きな振れ幅でも NaN/inf にならない。lo は0未満にならない。"""
    qty = [10] * 25 + [1e9] + [10] * 25
    it = fe.forecast_item(_series(qty), fe.ItemParams(on_hand=10))
    assert _finite(it)
    assert all(v >= 0 for v in it.lo80) and all(l <= f <= h for l, f, h in zip(it.lo80, it.forecast, it.hi80))


def test_tp_fc_12b_negative_shipments_returns_do_not_make_negative_forecast():
    qty = [10, -5] * 15
    it = fe.forecast_item(_series(qty), fe.ItemParams(on_hand=10))
    assert _finite(it) and min(it.forecast) >= 0


# --------------------------------------------------------------------------
# TP-FC-13〜18: 既知の系列で安全在庫・発注点・発注量・判定（手計算）
# --------------------------------------------------------------------------
@pytest.mark.parametrize("on_hand, lt, lot, status, order, so_week", [
    # 一定 10/週・σ=0（安全在庫0）。ROP=10·LT、見直し2週=20。
    (100, 2, 1, "order", 0.0, 10),       # 13週以内（index 10）に欠品 → 発注準備（今週は不要）
    (150, 2, 1, "ok", 0.0, None),        # 13週もつ・在庫週数 15 → 問題なし
    (25, 2, 1, "danger", 15.0, 2),       # 25→15→5→−5（3週目に欠品, index 2 < LT+2=4）
    (45, 2, 1, "order", 0.0, 4),         # 欠品は index 4（= LT+2）→ 発注準備（今週は不要）
    (35, 2, 1, "danger", 5.0, 3),        # 欠品 index 3 < LT+2。need = 20+20−35 = 5
    (35, 2, 12, "danger", 12.0, 3),      # 発注単位12で切り上げ
    (200, 2, 1, "excess", 0.0, None),    # 在庫週数 20 > 16 → 在庫過多
    (160, 2, 1, "ok", 0.0, None),        # 在庫週数 16（ちょうど）は過多にしない
    (0, 0, 1, "danger", 20.0, 0),        # LT0: ROP=0、見直し2週分=20
])
def test_tp_fc_13_inventory_plan_on_constant_series(on_hand, lt, lot, status, order, so_week):
    it = fe.forecast_item(_series([10] * 30),
                          fe.ItemParams(on_hand=on_hand, lead_time_weeks=lt, lot_size=lot))
    assert it.sigma == 0.0 and it.plan.safety_stock == 0.0
    assert it.plan.reorder_point == pytest.approx(10.0 * lt)
    assert it.plan.status == status
    assert it.plan.order_qty == pytest.approx(order)
    assert it.plan.stockout_week_index == so_week


@pytest.mark.parametrize("lt", [1, 2, 4, 9])
def test_tp_fc_14_safety_stock_formula_z_sigma_sqrt_lt(lt):
    f = [10.0] * 13
    for sl in (90, 95, 98):
        plan = fe.inventory_plan(f, fe.ItemParams(on_hand=1000, lead_time_weeks=lt),
                                 z=Z[sl], sigma=4.0)
        assert plan.safety_stock == pytest.approx(round(Z[sl] * 4.0 * math.sqrt(lt), 2))
        assert plan.reorder_point == pytest.approx(round(10 * min(lt, 13) + Z[sl] * 4 * math.sqrt(lt), 2))


def test_tp_fc_15_service_level_raises_safety_stock_monotonically():
    qty = [100 + (7 * t) % 23 for t in range(40)]   # ばらつきあり → σ>0
    ss = [fe.forecast_item(_series(qty), fe.ItemParams(on_hand=50), service_level=sl).plan.safety_stock
          for sl in (90, 95, 98)]
    assert ss[0] < ss[1] < ss[2]


def test_tp_fc_16_on_order_beyond_horizon_counts_in_position_only():
    f = [10.0] * 13
    plan = fe.inventory_plan(f, fe.ItemParams(on_hand=15, on_order=[(20, 500)], lead_time_weeks=2),
                             z=Z[95], sigma=0.0)
    assert plan.position == 515                       # ポジションには入る
    assert plan.projected[1] == -5.0                  # 予測期間内の在庫推移には入らない
    assert plan.order_qty == 0


def test_tp_fc_17_lot_size_zero_or_negative_treated_as_one():
    f = [7.0] * 13
    for lot in (0, -3):
        plan = fe.inventory_plan(f, fe.ItemParams(on_hand=0, lead_time_weeks=1, lot_size=lot),
                                 z=Z[95], sigma=0.0)
        assert plan.order_qty == 21.0


def test_tp_fc_18_unknown_on_hand_never_suggests_order():
    it = fe.forecast_item(_series([10] * 30), fe.ItemParams(on_hand=None, lead_time_weeks=2))
    assert it.plan.status == "unknown" and it.plan.order_qty == 0 and it.plan.projected == []
    assert it.plan.reorder_point == 20.0


# --------------------------------------------------------------------------
# TP-FC-19〜21: 人時・販促・期間フィルタ
# --------------------------------------------------------------------------
def test_tp_fc_19_labor_hours_equals_forecast_times_seconds():
    run = fe.run_forecast({"A": _series([36] * 30), "B": _series([72] * 30, code="B")},
                          {"A": fe.ItemParams(on_hand=999), "B": fe.ItemParams(on_hand=999)},
                          sec_per_unit_by_code={"A": 100.0, "B": 50.0})
    # 36×100 + 72×50 = 7200 秒 = 2 時間/週、人日 = 0.25
    assert run.weekly_labor_hours[0] == pytest.approx(2.0)
    assert run.weekly_person_days[0] == pytest.approx(0.25)
    assert run.weekly_qty[0] == pytest.approx(108.0)
    assert fe.WARN_DEFAULT_SEC not in " ".join(run.warnings)


def test_tp_fc_20_future_promo_ignored_when_no_promo_effect():
    """過去に販促が無い品目は、予定を入れても予測は上がらない（係数は学べない）。"""
    base = fe.forecast_item(_series([30] * 30), fe.ItemParams(on_hand=100))
    with_plan = fe.forecast_item(_series([30] * 30, future_promo=[100] * 13), fe.ItemParams(on_hand=100))
    assert with_plan.forecast == pytest.approx(base.forecast, abs=0.5)


def test_tp_fc_21_weekly_series_date_filter_inclusive():
    recs = [{"ship_date": f"2026-01-{d:02d}", "item_code": "A", "qty": 1} for d in (5, 12, 19, 26)]
    weeks, s = fe.weekly_series(recs, date_from=date(2026, 1, 12), date_to=date(2026, 1, 19))
    assert weeks == [date(2026, 1, 12), date(2026, 1, 19)] and s["A"].qty == [1.0, 1.0]


def test_tp_fc_22_many_items_truncated_and_status_counts_sum():
    series = {f"I{i:03d}": _series([i + 1] * 20, code=f"I{i:03d}") for i in range(30)}
    run = fe.run_forecast(series, {k: fe.ItemParams(on_hand=0) for k in series}, max_items=10)
    assert len(run.items) == 10 and run.truncated_items == 20
    assert sum(run.status_counts.values()) == 10
    assert {it.item_code for it in run.items} == {f"I{i:03d}" for i in range(20, 30)}
