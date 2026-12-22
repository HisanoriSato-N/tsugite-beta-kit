"""需要予測 API（W2・routers/forecast.py）のテスト。

出荷データは WMS 取込（ヒューリスティックの列対応。LLM は呼ばない）かサンプル投入で作る。
数値はすべて架空。
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.helpers import _import_wms_sample, _make_center

NO_CENTER = "00000000-0000-0000-0000-000000000000"


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)


def _weekly_csv(weeks: int = 30, start: date = date(2026, 1, 5)) -> bytes:
    """2品目×weeks週の出荷（A1 は毎週 100 前後、B2 は2週おきに 20）。"""
    lines = ["伝票番号,出荷日,商品コード,商品名,数量,荷姿"]
    for t in range(weeks):
        d = start + timedelta(weeks=t, days=t % 3)
        ymd = d.strftime("%Y%m%d")
        lines.append(f"D{t:03d}A,{ymd},A1,缶コーヒー（架空）,{100 + (t % 5) * 3},ケース")
        if t % 3 == 0:
            lines.append(f"D{t:03d}B,{ymd},B2,洗剤（架空）,20,バラ")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _center_with_history(client, weeks: int = 30) -> str:
    cid = _make_center(client, name="予測テストセンター")
    r = client.post(f"/api/ops/centers/{cid}/wms-imports",
                    files={"file": ("ship.csv", _weekly_csv(weeks), "text/csv")})
    assert r.status_code == 201, r.text
    return cid


def test_404_for_unknown_center(client):
    for method, path in [
        ("get", f"/api/forecast/centers/{NO_CENTER}/items"),
        ("get", f"/api/forecast/centers/{NO_CENTER}/promos"),
        ("get", f"/api/forecast/centers/{NO_CENTER}/inventory"),
        ("post", f"/api/forecast/centers/{NO_CENTER}/run"),
        ("get", f"/api/forecast/centers/{NO_CENTER}/report"),
        ("get", f"/api/forecast/centers/{NO_CENTER}/items/A1/detail"),
    ]:
        r = getattr(client, method)(path)
        assert r.status_code == 404, (path, r.text)
        assert "センター" in r.json()["detail"]
    r = client.put(f"/api/forecast/centers/{NO_CENTER}/items/A1", json={})
    assert r.status_code == 404


def test_400_without_shipments_and_short_history(client):
    cid = _make_center(client)
    r = client.post(f"/api/forecast/centers/{cid}/run", json={})
    assert r.status_code == 400
    assert "出荷データがありません" in r.json()["detail"]
    assert client.get(f"/api/forecast/centers/{cid}/report").status_code == 400
    r = client.get(f"/api/forecast/centers/{cid}/items/A1/detail")
    assert r.status_code == 404 and r.json()["detail"] == "この品目の出荷データがありません"

    _import_wms_sample(client, cid)   # 1日分だけ → 1週
    r = client.post(f"/api/forecast/centers/{cid}/run", json={})
    assert r.status_code == 400
    assert "8週より短い" in r.json()["detail"]


def test_run_shape_and_validation(client):
    cid = _center_with_history(client)
    r = client.post(f"/api/forecast/centers/{cid}/run", json={"service_level": 95})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["history_weeks"] == 30 and len(body["weeks"]) == 13
    assert body["as_of_week"] == "2026-08-03"   # 最終実績週（7/27）の翌週の月曜
    assert {i["item_code"] for i in body["items"]} == {"A1", "B2"}
    assert len(body["weekly_labor_hours"]) == 13 and body["weekly_labor_hours"][0] > 0
    # 在庫未入力 → 判定は「要確認」
    assert body["status_counts"]["unknown"] == 2
    a1 = next(i for i in body["items"] if i["item_code"] == "A1")
    assert a1["status"] == "unknown" and a1["status_label"].startswith("要確認")
    assert a1["pattern"] == "smooth" and a1["pattern_label"] == "安定"
    assert a1["uom"] == "CS" and a1["abc_rank"] == "A"
    b2 = next(i for i in body["items"] if i["item_code"] == "B2")
    assert b2["pattern"] in ("intermittent", "lumpy") and b2["uom"] == "PC"

    # 形の誤りは 422、意味の誤りは 400
    assert client.post(f"/api/forecast/centers/{cid}/run",
                       json={"service_level": 99}).status_code == 422
    assert client.post(f"/api/forecast/centers/{cid}/run",
                       json={"horizon_weeks": 2}).status_code == 422
    r = client.post(f"/api/forecast/centers/{cid}/run", json={"date_from": "2026/01/01"})
    assert r.status_code == 400 and "2026-10-25 の形" in r.json()["detail"]
    r = client.post(f"/api/forecast/centers/{cid}/run",
                    json={"date_from": "2026-06-01", "date_to": "2026-05-01"})
    assert r.status_code == 400
    # 期間を絞る → 履歴の週数が減る
    r = client.post(f"/api/forecast/centers/{cid}/run", json={"date_from": "2026-03-02"})
    assert r.status_code == 200 and r.json()["history_weeks"] == 22


def test_params_put_is_reflected_in_run(client):
    cid = _center_with_history(client)
    items = client.get(f"/api/forecast/centers/{cid}/items").json()
    assert [i["item_code"] for i in items] == ["A1", "B2"]
    assert items[0]["has_params"] is False and items[0]["lead_time_weeks"] == 2
    assert items[0]["has_shipments"] and items[0]["total_qty"] > 0

    r = client.put(f"/api/forecast/centers/{cid}/items/A1", json={
        "on_hand": 50, "on_order": [{"week_offset": 3, "qty": 200}],
        "lead_time_weeks": 1, "lot_size": 24, "unit_price_jpy": 2400, "sec_per_unit": 50,
    })
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["has_params"] and out["on_hand"] == 50 and out["on_hand_source"] == "params"
    # TP-BH17-05: 入荷の週（保存した時の予測開始週＋3週）も返す
    assert [(o["week_offset"], o["qty"]) for o in out["on_order"]] == [(3, 200.0)]
    assert out["on_order"][0]["arrival_week"] is not None and out["on_order_past"] == []

    run = client.post(f"/api/forecast/centers/{cid}/run", json={}).json()
    a1 = next(i for i in run["items"] if i["item_code"] == "A1")
    assert a1["on_hand"] == 50 and a1["status"] == "danger"
    assert a1["order_qty"] > 0 and a1["order_qty"] % 24 == 0
    assert a1["stockout_week"] == run["weeks"][0]

    r = client.put(f"/api/forecast/centers/{cid}/items/A1", json={"on_hand": 100000})
    assert r.json()["lot_size"] == 1 and r.json()["on_order"] == []
    run = client.post(f"/api/forecast/centers/{cid}/run", json={}).json()
    assert next(i for i in run["items"] if i["item_code"] == "A1")["status"] == "excess"

    # 入力検証
    assert client.put(f"/api/forecast/centers/{cid}/items/A1",
                      json={"lot_size": 0}).status_code == 422
    assert client.put(f"/api/forecast/centers/{cid}/items/A1",
                      json={"on_order": [{"week_offset": 0, "qty": 1}]}).status_code == 422
    # 削除は 204・冪等。消すと既定値に戻る
    assert client.delete(f"/api/forecast/centers/{cid}/items/A1").status_code == 204
    assert client.delete(f"/api/forecast/centers/{cid}/items/A1").status_code == 204
    items = client.get(f"/api/forecast/centers/{cid}/items").json()
    assert items[0]["has_params"] is False and items[0]["on_hand"] is None
    # パラメータだけの品目（出荷なし）も一覧に出る
    client.put(f"/api/forecast/centers/{cid}/items/NEW-1", json={"item_name": "新商品", "on_hand": 5})
    items = client.get(f"/api/forecast/centers/{cid}/items").json()
    new = next(i for i in items if i["item_code"] == "NEW-1")
    assert new["has_shipments"] is False and new["item_name"] == "新商品"


def test_inventory_csv_utf8_with_stockout_and_cp932(client):
    cid = _center_with_history(client)
    csv = (
        "在庫日,商品コード,商品名,在庫数,欠品フラグ\n"
        "2026-07-20,A1,缶コーヒー,0,1\n"
        "2026-07-27,A1,缶コーヒー,800,\n"
        "2026-07-27,B2,洗剤,30,\n"
        "不明,B2,洗剤,1,\n"
    ).encode("utf-8")
    r = client.post(f"/api/forecast/centers/{cid}/inventory",
                    files={"file": ("inv.csv", csv, "text/csv")})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["imported"] == 3 and body["inserted"] == 3 and body["items"] == 2
    assert body["stockout_rows"] == 1 and body["skipped"] == 1
    assert body["mapping"]["stockout"] == "欠品フラグ"
    assert body["date_from"] == "2026-07-20" and body["date_to"] == "2026-07-27"

    # 最新の在庫が手持ちに使われ、欠品週は学習から外れる
    items = {i["item_code"]: i for i in client.get(f"/api/forecast/centers/{cid}/items").json()}
    assert items["A1"]["on_hand"] == 800 and items["A1"]["on_hand_source"] == "inventory"
    run = client.post(f"/api/forecast/centers/{cid}/run", json={}).json()
    a1 = next(i for i in run["items"] if i["item_code"] == "A1")
    assert a1["masked_weeks"] == 1 and a1["status"] != "unknown"

    # CP932・欠品列なし・TSV。同じ品目×日付は上書き
    tsv = "日付\t品番\t在庫\n2026/07/27\tA1\t750\n".encode("cp932")
    r = client.post(f"/api/forecast/centers/{cid}/inventory",
                    files={"file": ("inv.tsv", tsv, "text/plain")})
    assert r.status_code == 201, r.text
    assert r.json()["updated"] == 1 and r.json()["inserted"] == 0
    assert r.json()["mapping"]["stockout"] is None
    rows = client.get(f"/api/forecast/centers/{cid}/inventory?item_code=A1").json()
    assert rows[0] == {"item_code": "A1", "date": "2026-07-27", "on_hand": 750.0,
                       "stockout": False, "source": "csv"}
    assert len(client.get(f"/api/forecast/centers/{cid}/inventory?date_to=2026-07-21").json()) == 1
    assert client.get(f"/api/forecast/centers/{cid}/inventory?date_to=7/21").status_code == 400

    # 列が見つからない → 400
    bad = "日付,名前,数\n2026-07-27,x,1\n".encode("utf-8")
    r = client.post(f"/api/forecast/centers/{cid}/inventory",
                    files={"file": ("bad.csv", bad, "text/csv")})
    assert r.status_code == 400
    assert "日付・商品コード・在庫数の列が見つかりません" in r.json()["detail"]
    # 列はあるが読める行がない → 400
    empty = "日付,商品コード,在庫数\nx,A1,1\n".encode("utf-8")
    r = client.post(f"/api/forecast/centers/{cid}/inventory",
                    files={"file": ("e.csv", empty, "text/csv")})
    assert r.status_code == 400


def test_promos_add_round_and_delete(client):
    cid = _center_with_history(client)
    r = client.post(f"/api/forecast/centers/{cid}/promos",
                    json={"item_code": "A1", "week_start": "2026-08-12", "intensity": 150,
                          "note": "チラシ"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["week_start"] == "2026-08-10" and p["rounded_from"] == "2026-08-12"
    r = client.post(f"/api/forecast/centers/{cid}/promos",
                    json={"item_code": "", "week_start": "2026-08-17"})
    assert r.status_code == 201
    assert r.json()["item_code"] is None and r.json()["rounded_from"] is None
    assert r.json()["intensity"] == 100
    assert client.post(f"/api/forecast/centers/{cid}/promos",
                       json={"week_start": "8/17"}).status_code == 400
    assert client.post(f"/api/forecast/centers/{cid}/promos",
                       json={"week_start": "2026-08-17", "intensity": -1}).status_code == 422
    promos = client.get(f"/api/forecast/centers/{cid}/promos").json()
    assert [x["week_start"] for x in promos] == ["2026-08-10", "2026-08-17"]

    # 予測期間内の販促は詳細の forecast[].promo に出る
    d = client.get(f"/api/forecast/centers/{cid}/items/A1/detail").json()
    promo_by_week = {f["week"]: f["promo"] for f in d["forecast"]}
    assert promo_by_week["2026-08-10"] == 150 and promo_by_week["2026-08-17"] == 100

    assert client.delete(f"/api/forecast/promos/{p['id']}").status_code == 204
    assert client.delete(f"/api/forecast/promos/{p['id']}").status_code == 204
    assert len(client.get(f"/api/forecast/centers/{cid}/promos").json()) == 1


def test_detail_shape(client):
    cid = _center_with_history(client)
    client.put(f"/api/forecast/centers/{cid}/items/A1", json={"on_hand": 500, "lot_size": 10})
    r = client.get(f"/api/forecast/centers/{cid}/items/A1/detail?service_level=98&horizon_weeks=8")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["item_code"] == "A1" and d["service_level"] == 98
    assert len(d["history"]) == 30 and len(d["forecast"]) == 8
    assert {"week", "qty", "used_value", "masked", "reason", "promo", "holiday"} <= set(d["history"][0])
    assert all(f["lo80"] <= f["qty"] <= f["hi80"] for f in d["forecast"])
    assert d["forecast"][0]["projected_stock"] is not None
    assert d["backtest_available"] and d["backtest"] and len(d["backtest_window"]) == 13
    assert d["backtest"][0]["method"] == d["method"]
    assert d["params"]["on_hand"] == 500 and d["params"]["lot_size"] == 10
    assert len(d["labor_hours"]) == 8 and d["sec_per_unit"] == 60.0
    assert any("60秒" in w for w in d["warnings"])
    assert d["adi"] == 1.0
    assert client.get(f"/api/forecast/centers/{cid}/items/NOPE/detail").status_code == 404
    assert client.get(
        f"/api/forecast/centers/{cid}/items/A1/detail?service_level=50"
    ).status_code == 422


def test_sec_per_unit_from_standard_time(client):
    cid = _center_with_history(client)
    for code, sec in [("PICK-CASE", 20), ("PACK", 30)]:
        client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": code, "code": code, "std_sec": sec})
    d = client.get(f"/api/forecast/centers/{cid}/items/A1/detail").json()
    assert d["sec_per_unit"] == 50.0   # ケース品 → PICK-CASE 20秒 ＋ PACK 30秒
    assert not any("60秒" in w for w in d["warnings"])
    d = client.get(f"/api/forecast/centers/{cid}/items/B2/detail").json()
    assert d["sec_per_unit"] == 30.0   # バラ品 → PICK-PIECE は未登録なので PACK だけ


def test_report_shape(client):
    cid = _center_with_history(client)
    client.put(f"/api/forecast/centers/{cid}/items/A1", json={"on_hand": 10, "lot_size": 10})
    client.put(f"/api/forecast/centers/{cid}/items/B2", json={"on_hand": 5000})
    r = client.get(f"/api/forecast/centers/{cid}/report?client_name=サンプル商事（架空）")
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["client_name"] == "サンプル商事（架空）" and rep["center_name"] == "予測テストセンター"
    assert rep["is_demo"] is False and len(rep["headline"]) == 3
    # TP-BH8-04: 数は「13週のうちに欠品の予定がある品目」（欠品のおそれはその内数）
    assert "欠品の予定がある品目が1つ" in rep["headline"][0] and "うち1つは今すぐ" in rep["headline"][0]
    assert [x["item_code"] for x in rep["risks"]] == ["A1"]
    assert [x["item_code"] for x in rep["excess"]] == ["B2"]
    assert len(rep["labor_plan"]) == 13 and rep["item_count"] == 2
    assert rep["accuracy"]["method_counts"] and rep["notes"]


def test_demo_seed_then_run_gives_status_for_all_items(client):
    seed = client.post("/api/ops/demo-seed", json={}).json()
    cid = seed["center"]["id"]
    assert seed["counts"]["forecast_params"] == 10
    assert seed["counts"]["inventory_snapshots"] > 900
    assert seed["counts"]["promo_events"] > 10
    rd = client.get(f"/api/ops/centers/{cid}/readiness").json()
    assert rd["forecast_params"] == 10 and rd["promo_events"] == seed["counts"]["promo_events"]

    r = client.post(f"/api/forecast/centers/{cid}/run", json={})
    assert r.status_code == 200, r.text
    run = r.json()
    assert len(run["items"]) == 10 and run["history_weeks"] == 104
    assert run["status_counts"]["unknown"] == 0
    assert all(i["status"] in ("danger", "order", "excess", "ok") for i in run["items"])
    assert not any("60秒" in w for w in run["warnings"])
    assert run["weighted_wape"] is not None and run["avg_fva"] is not None
    # サンプルの欠品週（在庫0・欠品フラグ）が学習から外れている
    a101 = next(i for i in run["items"] if i["item_code"] == "A-101")
    assert a101["masked_weeks"] == 2
    rep = client.get(f"/api/forecast/centers/{cid}/report").json()
    assert rep["is_demo"] is True and rep["notes"][0].startswith("このレポートは架空")
    # 2回目のサンプル投入で件数は増えない
    again = client.post("/api/ops/demo-seed", json={}).json()
    assert again["counts"] == seed["counts"]
