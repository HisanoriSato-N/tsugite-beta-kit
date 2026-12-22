"""バグ報告 第17回（TP-BH17）の再現テスト。docs/TEST_PLAN.md §39。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目・氏名はすべて架空。
外部 API（Anthropic・Google）は呼ばない。画面側（01・02・03・07・08）は web/tests/bughunt_r17.test.mjs。
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.engines import cost
from app.engines import quote as qe
from app.engines import wms

from tests.helpers import _make_center


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)


# --------------------------------------------------------------------------
# TP-BH17-03: 結果画面と内訳書で端数を寄せる欄が逆（内訳書側の規則を固定する）
# 画面（web/lib/format.quoteShownParts）は、ここで確かめた内訳書の値と同じになる（web TP-BH17-03）。
# --------------------------------------------------------------------------
def test_tp_bh17_03_document_fixes_work_and_fills_storage_shipping():
    # 報告の例1: 作業 1.004・保管 1.004・配送 1.004 → 内訳書は 作業 1.00・保管 1.01・配送 1.00・明細 1.00
    work_s = qe.price_to_sen(1.004)
    cost_s = qe.price_to_sen(3.012)
    assert (work_s, cost_s) == (1.0, 3.01)
    assert qe.allocate_rounded([1.004, 1.004], cost_s - work_s, 2) == [1.01, 1.0]
    assert qe.allocate_rounded([1.004], work_s, 2) == [1.0]
    # 報告の例2: 作業 3.0049・保管 1.0048 → 作業 3.00・保管 1.01
    work_s = qe.price_to_sen(3.0049)
    cost_s = qe.price_to_sen(4.0097)
    assert (work_s, cost_s) == (3.0, 4.01)
    assert qe.allocate_rounded([1.0048, 0.0], cost_s - work_s, 2) == [1.01, 0.0]


# --------------------------------------------------------------------------
# TP-BH17-04: 月99.5〜99.99回が『月100回』と出て『目安は月100回以上』と食い違う
# --------------------------------------------------------------------------
@pytest.mark.parametrize("vol, shown", [(99.6, "月99.6回"), (99.5, "月99.5回"), (99.99, "月99.9回"),
                                        (99.95, "月99.9回"), (10.0, "月10回"), (57.25, "月57.2回")])
def test_tp_bh17_04_below_threshold_never_shows_threshold(vol, shown):
    note = cost.low_volume_note("ラッピング", vol, ["地代家賃"])
    assert shown in note, note
    assert "月100回。" not in note
    assert "目安は月100回以上" in note


def test_tp_bh17_04b_allocate_note_matches_judgement():
    # allocate を通しても、判定（100 未満）と表示が合う
    acts = [
        cost.ActivityDriver(key="c", code="PICK-CASE", name="ケースピッキング", std_sec=24.0,
                            monthly_volume=9000.0, drivers={"area_m2": 490.0}),
        cost.ActivityDriver(key="w", code="WRAP", name="ラッピング", std_sec=60.0,
                            monthly_volume=99.6, drivers={"area_m2": 10.0}),
    ]
    pools = [
        {"kind": "labor", "name": "人件費", "amount_jpy": 225_000.0, "alloc_basis": "time"},
        {"kind": "space", "name": "地代家賃", "amount_jpy": 56_250.0, "alloc_basis": "area"},
    ]
    al = cost.allocate(1200, pools, acts)
    assert al.per_activity["w"]["low_volume"] is True
    notes = [n for n in al.notes if cost.LOW_VOLUME_NOTE in n]
    assert len(notes) == 1 and "月99.6回" in notes[0], al.notes
    # 1回以上・10回未満・100回以上の書き方は今までどおり
    assert "月2.5回" in cost.low_volume_note("WRAP", 2.5, ["地代"])
    assert "月3回" in cost.low_volume_note("WRAP", 3.0, ["地代"])
    assert "月1,234回" in cost.low_volume_note("WRAP", 1234.0, ["地代"])


# --------------------------------------------------------------------------
# TP-BH17-05: 入荷予定の「◯週後」が相対のまま保存され、週が進むと入荷が先へずれる
# --------------------------------------------------------------------------
def _ship_csv(start: date, days: int, qty: int = 20, code: str = "C-310") -> bytes:
    lines = ["伝票番号,出荷日,商品コード,商品名,数量"]
    for i in range(days):
        d = start + timedelta(days=i)
        lines.append(f"S{start:%m%d}{i:03d},{d:%Y-%m-%d},{code},カップ麺（架空）,{qty}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _import(client, cid, data):
    r = client.post(f"/api/ops/centers/{cid}/wms-imports", files={"file": ("s.csv", data, "text/csv")})
    assert r.status_code == 201, r.text


def _detail(client, cid, code="C-310"):
    r = client.get(f"/api/forecast/centers/{cid}/items/{code}/detail")
    assert r.status_code == 200, r.text
    return r.json()


_START = date(2026, 4, 6)   # 月曜。20週分の毎日の出荷（今日より十分前）


def _center_with_orders(client, orders):
    cid = _make_center(client, name="入荷予定テスト")
    _import(client, cid, _ship_csv(_START, 7 * 20))
    r = client.put(f"/api/forecast/centers/{cid}/items/C-310",
                   json={"on_hand": 0, "lead_time_weeks": 2, "lot_size": 1, "on_order": orders})
    assert r.status_code == 200, r.text
    return cid, r.json()


def test_tp_bh17_05_arrival_stays_on_its_week_after_more_shipments(client):
    cid, saved = _center_with_orders(client, [{"week_offset": 1, "qty": 5000}])
    d0 = _detail(client, cid)
    as_of = date.fromisoformat(d0["as_of_week"])
    assert as_of == _START + timedelta(weeks=20)
    arrival = as_of + timedelta(weeks=1)
    # 保存した時点で、入荷の週（日付）を持つ
    assert saved["on_order"] == [{"week_offset": 1, "qty": 5000.0, "arrival_week": arrival.isoformat()}]
    stock0 = [f["projected_stock"] for f in d0["forecast"]]
    assert stock0[1] - stock0[0] > 4000   # 来週（h=1）に入る

    # 2週分の出荷を足す → 予測開始週が2週進む。入荷の週はもう過ぎた
    _import(client, cid, _ship_csv(as_of, 14))
    d2 = _detail(client, cid)
    assert date.fromisoformat(d2["as_of_week"]) == as_of + timedelta(weeks=2)
    stock2 = [f["projected_stock"] for f in d2["forecast"]]
    # 過ぎた入荷予定は、先の週へずらして入れない（どの週でも 5000 が足されない）
    assert all(b - a < 1000 for a, b in zip([0.0] + stock2, stock2)), stock2
    assert d2["params"]["on_order"] == []
    assert d2["params"]["on_order_past"] == [
        {"week_offset": -1, "qty": 5000.0, "arrival_week": arrival.isoformat()}]
    assert any("入荷予定" in w and arrival.isoformat() in w for w in d2["warnings"]), d2["warnings"]


def test_tp_bh17_05b_future_arrival_is_recounted_from_new_start(client):
    cid, _ = _center_with_orders(client, [{"week_offset": 3, "qty": 5000}])
    as_of = date.fromisoformat(_detail(client, cid)["as_of_week"])
    _import(client, cid, _ship_csv(as_of, 7))   # 1週分足す
    d = _detail(client, cid)
    assert date.fromisoformat(d["as_of_week"]) == as_of + timedelta(weeks=1)
    # 3週後に入れた入荷は、新しい予測開始週からは2週後
    arrival = as_of + timedelta(weeks=3)
    assert d["params"]["on_order"] == [{"week_offset": 2, "qty": 5000.0, "arrival_week": arrival.isoformat()}]
    stock = [f["projected_stock"] for f in d["forecast"]]
    assert stock[2] - stock[1] > 4000, stock
    assert not any("入荷予定" in w for w in d["warnings"]), d["warnings"]
    # 一覧も今の週数で返す
    items = {i["item_code"]: i for i in client.get(f"/api/forecast/centers/{cid}/items").json()}
    assert items["C-310"]["on_order"][0]["week_offset"] == 2


def test_tp_bh17_05c_arrival_week_reached_is_not_counted_and_noticed(client):
    cid, _ = _center_with_orders(client, [{"week_offset": 1, "qty": 5000}])
    as_of = date.fromisoformat(_detail(client, cid)["as_of_week"])
    _import(client, cid, _ship_csv(as_of, 7))   # 1週分足す → 入荷の週が予測開始週になる
    d = _detail(client, cid)
    assert d["params"]["on_order"] == []
    assert [o["arrival_week"] for o in d["params"]["on_order_past"]] == [(as_of + timedelta(weeks=1)).isoformat()]
    run = client.post(f"/api/forecast/centers/{cid}/run", json={}).json()
    assert any("入荷予定" in w for w in run["warnings"]), run["warnings"]


def test_tp_bh17_05d_old_rows_without_week_keep_old_meaning(client):
    # 対策前に保存した入荷予定（基準の週なし）は、今までどおり「予測開始週から◯週後」
    from app.db import ForecastItemParams

    cid, _ = _center_with_orders(client, [])
    with client.SessionLocal() as db:
        row = db.query(ForecastItemParams).filter_by(item_code="C-310").one()
        row.on_order_json = [{"week_offset": 2, "qty": 5000}]
        db.commit()
    d = _detail(client, cid)
    assert d["params"]["on_order"] == [{"week_offset": 2, "qty": 5000.0, "arrival_week": None}]
    stock = [f["projected_stock"] for f in d["forecast"]]
    assert stock[2] - stock[1] > 4000


# --------------------------------------------------------------------------
# TP-BH17-06: 名簿 CSV に「班」の列がないと、登録済みの人が全員もう一度追加される
# --------------------------------------------------------------------------
def _up(client, text):
    r = client.post("/api/learning/learners/import",
                    files={"file": ("r.csv", text.encode("utf-8"), "text/csv")})
    assert r.status_code == 200, r.text
    return r.json()


def _roster(client):
    return sorted((x["name"], x["team"], x["code"], x["email"])
                  for x in client.get("/api/learning/learners").json())


def test_tp_bh17_06_no_team_column_updates_same_name(client):
    r = _up(client, "氏名,班\n田中 太郎,A班\n鈴木 花子,B班\n")
    assert r["created"] == 2
    r = _up(client, "氏名,メール\n田中 太郎,tanaka@example.com\n鈴木 花子,suzuki@example.com\n")
    assert (r["created"], r["updated"]) == (0, 2), r
    assert _roster(client) == [
        ("田中 太郎", "A班", None, "tanaka@example.com"),
        ("鈴木 花子", "B班", None, "suzuki@example.com"),
    ]
    # 番号だけの CSV（班の列なし）でも二重にしない。番号を付ける
    r = _up(client, "氏名,社員番号\n田中 太郎,001\n")
    assert (r["created"], r["updated"]) == (0, 1), r
    assert ("田中 太郎", "A班", "001", "tanaka@example.com") in _roster(client)
    assert len(_roster(client)) == 2


def test_tp_bh17_06b_no_team_column_ambiguous_name_is_skipped(client):
    _up(client, "氏名,班\n佐藤 一郎,A班\n佐藤 一郎,B班\n")
    r = _up(client, "氏名,メール\n佐藤 一郎,sato@example.com\n山本 次郎,yama@example.com\n")
    # 同じ氏名が2人いると、どちらか決められないので飛ばす（新しく足さない）。名簿にない人は追加
    assert r["created"] == 1 and r["updated"] == 0, r
    assert [s["row"] for s in r["skipped"]] == [2]
    assert "班" in r["skipped"][0]["reason"]
    assert len(_roster(client)) == 3
    # 班の列がある CSV は今までどおり（同じ氏名・同じ班なら飛ばす、別の班なら別の人）
    r = _up(client, "氏名,班\n佐藤 一郎,A班\n佐藤 一郎,C班\n")
    assert r["created"] == 1 and len(r["skipped"]) == 1


def test_tp_bh17_06c_no_team_column_same_name_only_is_not_duplicated(client):
    _up(client, "氏名,班\n田中 太郎,A班\n")
    r = _up(client, "氏名\n田中 太郎\n")
    assert r["created"] == 0 and len(r["skipped"]) == 1, r
    assert len(_roster(client)) == 1


# --------------------------------------------------------------------------
# TP-BH17-09: ABC の「出荷数の合計」が返品のマイナスをそのまま引き、構成比の母数と合わない
# --------------------------------------------------------------------------
def _rec(code, qty):
    return {"item_code": code, "item_name": None, "qty": qty, "ship_date": "2026-10-01"}


def test_tp_bh17_09_total_qty_matches_share_denominator():
    recs = [_rec("P", 10), _rec("Q", 3), _rec("Q", 1), _rec("Z", 0), _rec("N", 5), _rec("N", -20)]
    out = wms.compute_abc_center(recs)
    assert out["total_qty"] == 14.0
    p = next(r for r in out["rows"] if r["item_code"] == "P")
    assert p["share"] == round(10 / out["total_qty"], 4)
    # 差し引き（返品を引いた数）は別の項目
    assert out["net_qty"] == -1.0


def test_tp_bh17_09b_api_returns_both(client):
    cid = _make_center(client, name="ABC返品")
    csv = ("伝票番号,出荷日,商品コード,商品名,数量\n"
           "1,2026-10-01,P,品P,10\n2,2026-10-01,Q,品Q,3\n3,2026-10-02,Q,品Q,1\n"
           "4,2026-10-02,N,品N,5\n5,2026-10-03,N,品N,-20\n").encode("utf-8")
    _import(client, cid, csv)
    out = client.get(f"/api/ops/centers/{cid}/abc").json()
    assert out["total_qty"] == 14.0 and out["net_qty"] == -1.0, out
    # 返品がなければ同じ
    cid2 = _make_center(client, name="ABC返品なし")
    _import(client, cid2, "伝票番号,出荷日,商品コード,商品名,数量\n1,2026-10-01,P,品P,10\n".encode("utf-8"))
    out2 = client.get(f"/api/ops/centers/{cid2}/abc").json()
    assert out2["total_qty"] == out2["net_qty"] == 10.0
