"""バグ報告 第16回（TP-BH16）の再現テスト。docs/TEST_PLAN.md §38。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目はすべて架空。
外部 API（Anthropic・Google）は呼ばない。画面側（01・02・06・07）は web/tests/bughunt_r16.test.mjs。
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.engines import cost
from app.engines import forecast as fe
from app.engines import slotting
from app.engines import wms

from tests.helpers import _make_center


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)


def _recs(pairs):
    return [{"item_code": c, "item_name": None, "qty": q, "ship_date": "2026-10-01"} for c, q in pairs]


def _slot_ranks(records, basis="qty"):
    freqs = slotting.item_frequencies(records, basis=basis)
    items = [slotting.SlotItem(code=c, frequency=f) for c, (f, _n) in freqs.items()]
    slotting.rank_items(items)
    return {i.code: i.rank for i in items}


def _series(pairs):
    weeks = [date(2026, 9, 7) + timedelta(weeks=k) for k in range(4)]
    out = {}
    for code, q in pairs:
        out[code] = fe.ItemSeries(item_code=code, item_name=None, uom="PC", weeks=weeks,
                                  qty=[0.0, 0.0, 0.0, float(q)])
    return out


# --------------------------------------------------------------------------
# TP-BH16-03: ABC 分析だけ商品コードが空の行を『(不明)』として構成比に入れ、ランクが画面ごとに違う
# --------------------------------------------------------------------------
_MIXED = [("A", 40), ("B", 25), ("C", 25), (None, 10)]


def test_tp_bh16_03_abc_matches_slotting_and_forecast():
    out = wms.compute_abc_center(_recs(_MIXED), basis="qty")
    abc = {r["item_code"]: r["rank"] for r in out["rows"]}
    assert "(不明)" not in abc
    slot = _slot_ranks(_recs(_MIXED))
    assert abc == slot == {"A": "A", "B": "B", "C": "C"}
    # 需要予測も同じ母数（weekly_series は空のコードを外す）
    recs = [{"item_code": c, "item_name": None, "qty": q, "ship_date": "2026-10-01", "uom": "PC"}
            for c, q in _MIXED]
    _w, series = fe.weekly_series(recs)
    assert set(series) == {"A", "B", "C"}
    assert fe.abc_ranks(series) == abc
    # 構成比の合計は空のコードを除いた 90 個で 100%
    assert out["total_qty"] == 90 and out["item_count"] == 3
    assert out["rows"][-1]["cum_share"] == 1.0
    # 外した行は件数で知らせる
    assert out["no_code_lines"] == 1 and out["no_code_qty"] == 10


def test_tp_bh16_03b_import_table_same_rule():
    rows = wms.compute_abc(_recs(_MIXED))
    assert [(r["item_code"], r["rank"]) for r in rows] == [("A", "A"), ("B", "B"), ("C", "C")]


def test_tp_bh16_03c_api_warns_about_blank_codes(client):
    cid = _make_center(client)
    csv = ("伝票番号,出荷日,商品コード,数量,荷姿\n"
           "D1,2026-10-01,A,40,バラ\nD2,2026-10-01,B,25,バラ\n"
           "D3,2026-10-01,C,25,バラ\nD4,2026-10-01,,10,バラ\n")
    r = client.post(f"/api/ops/centers/{cid}/wms-imports",
                    files={"file": ("s.csv", csv.encode("utf-8"), "text/csv")})
    assert r.status_code == 201, r.text
    out = client.get(f"/api/ops/centers/{cid}/abc").json()
    assert {x["item_code"]: x["rank"] for x in out["rows"]} == {"A": "A", "B": "B", "C": "C"}
    assert out["no_code_lines"] == 1
    assert any("商品コードが空" in w and "1行" in w for w in out["warnings"])


# --------------------------------------------------------------------------
# TP-BH16-04: 出荷の合計が0以下のとき、棚最適化・需要予測は全品目 A、ABC 分析は全品目 C
# --------------------------------------------------------------------------
def test_tp_bh16_04_nonpositive_total_is_all_c_everywhere():
    recs = _recs([("A", -5), ("B", -3)])
    abc = {r["item_code"]: r["rank"] for r in wms.compute_abc_center(recs)["rows"]}
    assert abc == {"A": "C", "B": "C"}
    assert _slot_ranks(recs, basis="qty") == {"A": "C", "B": "C"}
    assert _slot_ranks(recs, basis="lines") == {"A": "C", "B": "C"}
    assert fe.abc_ranks(_series([("A", -5), ("B", -3)])) == {"A": "C", "B": "C"}
    assert fe.abc_ranks(_series([("A", 0), ("B", 0)])) == {"A": "C", "B": "C"}


def test_tp_bh16_04b_positive_total_unchanged():
    recs = _recs([("A", 60), ("B", 25), ("C", 15)])
    assert _slot_ranks(recs) == {"A": "A", "B": "B", "C": "C"}
    assert fe.abc_ranks(_series([("A", 60), ("B", 25), ("C", 15)])) == {"A": "A", "B": "B", "C": "C"}


# --------------------------------------------------------------------------
# TP-BH16-05: 月の処理回数が 0.05 未満だと注記が「月0回」
# --------------------------------------------------------------------------
def test_tp_bh16_05_small_volume_not_zero():
    note = cost.low_volume_note("WRAP", 0.04, ["地代"])
    assert "月0回" not in note
    assert "月0.04回" in note
    assert "月0.012回" in cost.low_volume_note("WRAP", 0.0123, ["地代"])
    assert "月0.5回" in cost.low_volume_note("WRAP", 0.5, ["地代"])
    assert "月0.12回" in cost.low_volume_note("WRAP", 0.123, ["地代"])
    # とても小さい値も0とは書かない
    tiny = cost.low_volume_note("WRAP", 1e-9, ["地代"])
    assert "月0回" not in tiny and "未満" in tiny


def test_tp_bh16_05b_existing_format_kept():
    assert "月2.5回" in cost.low_volume_note("WRAP", 2.5, ["地代"])
    assert "月3回" in cost.low_volume_note("WRAP", 3.0, ["地代"])
    assert "月1,234回" in cost.low_volume_note("WRAP", 1234.0, ["地代"])
    assert "月0回" in cost.low_volume_note("WRAP", 0, ["地代"])
