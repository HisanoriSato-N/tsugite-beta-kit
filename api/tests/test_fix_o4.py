"""修正 O4（見積の total_jpy と内訳書の月の総額が数円〜数千円ずれる）の再現テスト。docs/TEST_PLAN.md §29。

規則（どこでも同じ）: 月の総額 = 1個あたり見積単価を銭まで四捨五入 × 月の出荷数、円未満を四捨五入。
見積の作成・取得・一覧・内訳書（total_jpy と shown.total）で一致することを、複数の入力で確かめる。
数値・品目はすべて架空。外部 API（Anthropic・Google）は呼ばない。
"""
from __future__ import annotations

import random
import uuid
from decimal import ROUND_HALF_UP, Decimal

import pytest

from app.engines import quote as qe

from tests.helpers import _make_center


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)


def _rule(price: float, qty: float) -> float:
    """テスト側で独立に書いた規則（銭まで四捨五入 → × 数量 → 円未満を四捨五入）。"""
    sen = Decimal(repr(float(price))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return float((sen * Decimal(repr(float(qty)))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _quote_and_doc(rate, qty, sga, margin, *, occ=1.0, storage_units=0.0, storage_price=0.0,
                   shipping=0.0):
    line = qe.PricedLine(code="PACK", label="梱包", occurrences=occ, unit_rate_jpy=rate)
    res = qe.compute_quote([line], monthly_qty=qty, storage_units=storage_units,
                           storage_unit_price_jpy=storage_price, shipping_jpy_per_unit=shipping,
                           sga_pct=sga, margin_pct=margin)
    fields = {
        "monthly_qty": qty, "storage_units": storage_units, "storage_unit_price_jpy": storage_price,
        "shipping_jpy_per_unit": shipping, "sga_pct": sga, "margin_pct": margin,
        "per_unit_cost_jpy": res.per_unit_cost_jpy, "per_unit_price_jpy": res.per_unit_price_jpy,
        "total_jpy": res.total_jpy,
    }
    lines = [{"code": "PACK", "label": "梱包", "occurrences": occ, "unit_rate_jpy": rate,
              "planned_sec": 0, "amount_jpy": line.amount_jpy}]
    return res, qe.build_document(fields, lines)


# O4-01: 報告の例。見積の総額と内訳書の総額が 14 円ずれていた
def test_o4_01_reported_example_quote_and_document_agree():
    res, doc = _quote_and_doc(10.2345, 10_000, 0.10, 0.10)
    assert res.per_unit_price_jpy == 12.2814
    assert res.total_jpy == 122_800 == _rule(12.2814, 10_000)
    assert doc["total_jpy"] == doc["shown"]["total"] == res.total_jpy
    assert doc["shown"]["price"] == 12.28
    # 総額が一致するので「数円ちがうことがある」の注記は出さない
    assert not any("表示した1個あたり見積単価" in n for n in doc["rounding_notes"])


# O4-02: 共通の計算関数そのもの。銭・円とも四捨五入（偶数への丸めや浮動小数の誤差で下がらない）
@pytest.mark.parametrize("price, qty, total", [
    (1.005, 1000, 1010),       # 1.005 → 1.01（round(1.005, 2) は 1.0 になる）
    (12.345, 100, 1235),       # 12.345 → 12.35
    (0.25, 10, 3),             # 2.5 円 → 3 円（round(2.5) は 2）
    (0.25, 2, 1),              # 0.5 円 → 1 円
    (2.675, 1, 3),             # 2.675 → 2.68 → 3 円
    (12.2814, 10_000, 122_800),
    (119.0958, 30_000, 3_573_000),
    (0.0, 1000, 0),
    (99.995, 0, 0),
])
def test_o4_02_monthly_total_rule(price, qty, total):
    assert qe.monthly_total_jpy(price, qty) == total == _rule(price, qty)
    assert qe.price_to_sen(1.005) == 1.01 and qe.price_to_sen(12.2814) == 12.28


# O4-03: 多数の入力で、見積の総額・内訳書の総額・表示の単価 × 数量が同じ
def test_o4_03_many_inputs_quote_document_and_shown_agree():
    rnd = random.Random(404)
    for _ in range(3000):
        qty = rnd.choice([1, 3, 7, 100, 999, 30_000, 123_457, 1_000_000, 987_654_321])
        res, doc = _quote_and_doc(
            round(rnd.uniform(0.01, 500), 4), qty, rnd.choice([0, 0.1, 0.123, 0.08]),
            rnd.choice([0, 0.15, 0.2, 0.333]), occ=rnd.choice([0.1, 0.5, 1.0, 3.0]),
            storage_units=rnd.choice([0, 7, 10]), storage_price=rnd.choice([0, 4321, 5000.5]),
            shipping=rnd.choice([0, 12.345, 123.45, 1000.0]))
        expect = _rule(res.per_unit_price_jpy, qty)
        s = doc["shown"]
        assert res.total_jpy == expect, (res, qty)
        assert doc["total_jpy"] == s["total"] == expect, (doc["total_jpy"], s, qty)
        assert s["total"] == _rule(s["price"], qty)
        assert s["price"] == qe.price_to_sen(res.per_unit_price_jpy)


# O4-04: 内訳書は保存値 total_jpy（直す前の式で保存した古い見積）があっても規則で出す
def test_o4_04_document_ignores_old_saved_total():
    lines = [{"code": "PACK", "label": "梱包", "occurrences": 1.0, "unit_rate_jpy": 10.2345,
              "planned_sec": 0, "amount_jpy": 10.2345}]
    doc = qe.build_document({"monthly_qty": 10_000, "sga_pct": 0.1, "margin_pct": 0.1,
                             "per_unit_cost_jpy": 10.2345, "per_unit_price_jpy": 12.2814,
                             "total_jpy": 122_814.0}, lines)
    assert doc["total_jpy"] == doc["shown"]["total"] == 122_800


# --------------------------------------------------------------------------
# API: 作成・取得・一覧・内訳書で同じ総額
# --------------------------------------------------------------------------
_BODIES = [
    {"pack_mix": {"case": 0.5, "piece": 0.5}, "split_unit": 5, "wrap": True, "insert_count": 1,
     "inspect": "sample", "pack": True, "monthly_qty": 30_000, "storage_units": 10,
     "storage_unit_price_jpy": 5_000, "sga_pct": 0.10, "margin_pct": 0.15,
     "cargo_value_per_unit_jpy": 1_000},
    {"pack_mix": {"pallet": 0.1, "case": 0.3, "piece": 0.6}, "insert_count": 3, "inspect": "all",
     "monthly_qty": 12_345, "storage_units": 7, "storage_unit_price_jpy": 4_321,
     "shipping_jpy_per_unit": 123.45, "sga_pct": 0.12, "margin_pct": 0.08},
    {"pack_mix": {"piece": 1.0}, "wrap": True, "monthly_qty": 777, "storage_units": 3,
     "storage_unit_price_jpy": 1_000, "shipping_jpy_per_unit": 12.345, "sga_pct": 0.123,
     "margin_pct": 0.2},
    {"pack_mix": {"case": 1.0}, "monthly_qty": 987_654, "shipping_jpy_per_unit": 33.333,
     "sga_pct": 0.1, "margin_pct": 0.1},
]


@pytest.fixture()
def demo_center(client):
    r = client.post("/api/ops/demo-seed")
    assert r.status_code in (200, 201), r.text
    return r.json()["center"]["id"]


@pytest.mark.parametrize("body", _BODIES)
def test_o4_05_api_create_get_list_document_agree(client, demo_center, body):
    q = client.post(f"/api/ops/centers/{demo_center}/quotes", json=body)
    assert q.status_code == 201, q.text
    q = q.json()
    qty = body["monthly_qty"]
    expect = _rule(q["per_unit_price_jpy"], qty)
    assert q["total_jpy"] == expect
    got = client.get(f"/api/ops/quotes/{q['id']}").json()
    rows = {x["id"]: x for x in client.get(f"/api/ops/centers/{demo_center}/quotes").json()}
    d = client.get(f"/api/ops/quotes/{q['id']}/document")
    assert d.status_code == 200, d.text
    doc = d.json()
    assert got["total_jpy"] == rows[q["id"]]["total_jpy"] == expect
    assert doc["total_jpy"] == doc["shown"]["total"] == doc["quote"]["total_jpy"] == expect
    assert doc["shown"]["total"] == _rule(doc["shown"]["price"], qty)


def test_o4_06_api_old_saved_total_is_shown_by_the_rule(client):
    """直す前の式（丸める前の単価 × 数量）で保存した見積も、読み出しは規則の総額。DB は書き換えない。"""
    from app.db import Quote, QuoteLine

    cid = _make_center(client)
    with client.SessionLocal() as db:
        row = Quote(center_id=uuid.UUID(cid), customer="古い見積", per_unit_cost_jpy=10.2345,
                    per_unit_price_jpy=12.2814, total_jpy=122_814.0, margin_pct=0.1,
                    monthly_qty=10_000.0, sheet_json={"sga_pct": 0.1}, missing_codes=[])
        row.lines.append(QuoteLine(label="梱包", code="PACK", line_no=1, occurrences=1.0,
                                   unit_rate_jpy=10.2345, planned_sec=0.0, amount_jpy=10.2345))
        db.add(row)
        db.commit()
        qid = str(row.id)
    got = client.get(f"/api/ops/quotes/{qid}").json()
    rows = {x["id"]: x for x in client.get(f"/api/ops/centers/{cid}/quotes").json()}
    doc = client.get(f"/api/ops/quotes/{qid}/document").json()
    assert got["total_jpy"] == rows[qid]["total_jpy"] == 122_800
    assert doc["total_jpy"] == doc["shown"]["total"] == 122_800
    with client.SessionLocal() as db:
        assert db.get(Quote, uuid.UUID(qid)).total_jpy == 122_814.0
