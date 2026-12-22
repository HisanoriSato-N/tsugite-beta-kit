"""バグ報告 第1回（TP-BH1）の再現テスト。docs/TEST_PLAN.md §13。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値はすべて架空。
外部 API（Anthropic・Google）は呼ばない（WMS の列対応はキーワード一致）。
"""
from __future__ import annotations

import statistics
from datetime import date, datetime, timedelta, timezone

import pytest

from app.engines import dashboard as dash
from app.engines import forecast as fe
from app.engines import learning as le
from app.engines import quote as quote_engine
from app.engines import wms as wms_engine

from tests.helpers import _make_center


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)


def _upload_wms(client, cid, csv: str, *, name="s.csv", allow_duplicate=False):
    url = f"/api/ops/centers/{cid}/wms-imports"
    if allow_duplicate:
        url += "?allow_duplicate=true"
    r = client.post(url, files={"file": (name, csv.encode("utf-8"), "text/csv")})
    assert r.status_code == 201, r.text
    return r.json()


def _weekly_rows(code: str, weeks: int, *, fmt=lambda d: d.strftime("%Y%m%d"),
                 start=date(2026, 1, 5), qty=100) -> list[str]:
    return [f"{fmt(start + timedelta(weeks=t))},{code},{qty}" for t in range(weeks)]


# --------------------------------------------------------------------------
# TP-BH1-03: 見積番号の日付と作成日は日本時間でそろえる
# --------------------------------------------------------------------------
def test_tp_bh1_03_quote_no_uses_japan_date(client):
    from app.db import Quote

    cid = _make_center(client, name="見積（架空）")
    r = client.post(f"/api/ops/centers/{cid}/quotes", json={"monthly_qty": 1000, "pack_mix": {"case": 1.0}})
    assert r.status_code == 201, r.text
    qid = r.json()["id"]
    # 2026-10-26 02:22（日本時間）＝ 2026-10-25 17:22（UTC）に作った見積
    with client.SessionLocal() as db:
        q = db.get(Quote, __import__("uuid").UUID(qid))
        q.created_at = datetime(2026, 10, 25, 17, 22, 1, tzinfo=timezone.utc)
        db.commit()
    d = client.get(f"/api/ops/quotes/{qid}/document").json()
    assert d["quote_no"].startswith("Q-20261026-")
    assert d["quote_date"] == "2026/10/26"


# --------------------------------------------------------------------------
# TP-BH1-05: 直近の検証週がすべて欠品週ならバックテストしない
# --------------------------------------------------------------------------
def test_tp_bh1_05_all_masked_backtest_window_is_not_perfect():
    weeks = [date(2026, 1, 5) + timedelta(weeks=i) for i in range(40)]
    qty = [100.0 + (i % 5) * 10 for i in range(40)]
    s = fe.ItemSeries("X", None, "PC", weeks, qty, stockout=[i >= 27 for i in range(40)])
    it = fe.forecast_item(s, fe.ItemParams(on_hand=100))
    assert it.backtest_available is False
    assert it.wape is None and it.fva is None
    live = [qty[i] for i in range(27)]
    assert it.sigma == pytest.approx(statistics.stdev(live), abs=1e-3)
    assert it.plan.safety_stock > 0
    assert fe.WARN_FEW_ACTUALS in it.warnings


# --------------------------------------------------------------------------
# TP-BH1-06: 途中までの最終週は外す（週休2日の現場は金曜まででそろっている扱い）
# --------------------------------------------------------------------------
def _daily(start: date, days: int, per_day: float, weekdays=range(7)):
    out = []
    for i in range(days):
        d = start + timedelta(days=i)
        if d.weekday() in weekdays:
            out.append({"ship_date": d.isoformat(), "item_code": "A", "qty": per_day})
    return out


def test_tp_bh1_06_partial_last_week_is_dropped():
    start = date(2026, 1, 5)  # 月曜
    recs = _daily(start, 39 * 7 + 3, 100 / 7)  # 39週＋月〜水
    weeks_all, _ = fe.weekly_series(recs)   # 既定（エンジン単体）は従来どおり最終週も数える
    assert len(weeks_all) == 40
    weeks, series = fe.weekly_series(recs, drop_partial_last_week=True)
    assert len(weeks) == 39 and weeks[-1] == start + timedelta(weeks=38)
    it = fe.forecast_item(series["A"])
    assert it.forecast[0] == pytest.approx(100.0, abs=0.01)
    assert it.forecast_weeks[0] == date(2026, 10, 5)


def test_tp_bh1_06b_weekday_only_center_keeps_friday_week():
    start = date(2026, 1, 5)
    recs = _daily(start, 39 * 7 - 2, 20, weekdays=range(5))  # 月〜金だけ。最後は金曜
    weeks, _ = fe.weekly_series(recs, drop_partial_last_week=True)
    assert len(weeks) == 39


def test_tp_bh1_06c_forecast_api_drops_partial_week(client):
    cid = _make_center(client, name="途中の週（架空）")
    start = date(2026, 1, 5)
    rows = [f"{(start + timedelta(days=i)).isoformat()},A,10" for i in range(20 * 7 + 3)]
    _upload_wms(client, cid, "出荷日,商品コード,数量\n" + "\n".join(rows) + "\n")
    run = client.post(f"/api/forecast/centers/{cid}/run", json={}).json()
    assert run["history_weeks"] == 20
    assert run["as_of_week"] == (start + timedelta(weeks=20)).isoformat()
    assert run["items"][0]["next4_qty"] == pytest.approx(280.0)


# --------------------------------------------------------------------------
# TP-BH1-07: 日数が少なく ±kσ で判定できないときは、判定しないと明示する
# --------------------------------------------------------------------------
def _cpu_days(values):
    return [{"date": f"2026-07-{i + 1:02d}", "qty": 100, "sec": 3600, "cost": v * 100}
            for i, v in enumerate(values)]


def test_tp_bh1_07_too_few_days_is_not_judged_and_says_so():
    out = dash.build_dashboard(_cpu_days([100, 100, 100, 100, 1000]))
    st = out["stats"]["cost_per_unit_jpy"]
    assert st["upper"] is None and st["lower"] is None
    assert out["min_days"] == 6 and st["n"] == 5
    out6 = dash.build_dashboard(_cpu_days([100, 100, 100, 100, 100, 1000]))
    assert out6["anomaly_days"] == ["2026-07-06"]
    assert dash.min_days_for(1.5) == 5 and dash.min_days_for(3.0) == 11


# --------------------------------------------------------------------------
# TP-BH1-08: 内訳書の表示行の合計が小計・合計と一致する
# --------------------------------------------------------------------------
def test_tp_bh1_08_shown_rows_add_up():
    lines = [{"code": c, "label": c, "occurrences": 1.0, "unit_rate_jpy": 1.0004, "planned_sec": 1,
              "amount_jpy": 1.0004} for c in "ABC"]
    d = quote_engine.build_document({"monthly_qty": 1000}, lines)
    shown = [x["monthly_amount_jpy"] for x in d["shown"]["lines"]]
    # TP-BH11-03 で変更: 月の金額は「表示の1個あたり金額（銭）× 数量」。1.00 × 1000 = 1,000 円が3行、
    # 小計は 作業の小計 ¥3.00 × 1000 = 3,000 円（以前は丸める前の 3.0012 × 1000 = 3,001 円）
    assert sum(shown) == d["monthly_work_jpy"] == round(3.00 * 1000)
    assert all(abs(s - x["amount_per_unit_jpy"] * 1000) < 1 for s, x in zip(shown, d["shown"]["lines"]))
    # 端数を動かす行があるとき（1個あたり金額を配ったとき）は注記が入る
    moved = quote_engine.build_document({"monthly_qty": 1000}, [
        {"code": c, "label": c, "occurrences": 1.0, "unit_rate_jpy": 1.005, "planned_sec": 1,
         "amount_jpy": 1.005} for c in "ABC"])
    assert sum(x["amount_per_unit_jpy"] for x in moved["shown"]["lines"]) == pytest.approx(3.02)
    assert quote_engine.ROUNDING_NOTE in moved["rounding_notes"]

    one = [{"code": "W", "label": "W", "occurrences": 1.0, "unit_rate_jpy": 10.004, "planned_sec": 1,
            "amount_jpy": 10.004}]
    d2 = quote_engine.build_document({"monthly_qty": 1, "storage_units": 1,
                                      "storage_unit_price_jpy": 10.004}, one)
    s = d2["shown"]
    assert round(s["work"] + s["storage"] + s["shipping"], 2) == s["cost"]
    assert round(s["cost"] + s["sga"] + s["margin"], 2) == s["price"]
    assert sum(x["amount_per_unit_jpy"] for x in s["lines"]) == pytest.approx(s["work"])


def test_tp_bh1_08b_document_api_returns_shown_values(client):
    cid = _make_center(client, name="端数（架空）")
    for code, sec in [("PICK-CASE", 20), ("PACK", 30)]:
        assert client.post(f"/api/ops/centers/{cid}/activities",
                           json={"name": code, "code": code, "std_sec": sec}).status_code == 201
    q = client.post(f"/api/ops/centers/{cid}/quotes",
                    json={"monthly_qty": 3333, "pack_mix": {"case": 1.0}, "storage_units": 7,
                          "storage_unit_price_jpy": 4321, "shipping_jpy_per_unit": 123.45,
                          "sga_pct": 0.12, "margin_pct": 0.08}).json()
    d = client.get(f"/api/ops/quotes/{q['id']}/document").json()
    s = d["shown"]
    assert [x["line_no"] for x in s["lines"]] == [l["line_no"] for l in d["lines"]]
    assert sum(x["monthly_amount_jpy"] for x in s["lines"]) == d["monthly_work_jpy"]
    assert round(sum(x["amount_per_unit_jpy"] for x in s["lines"]), 2) == s["work"]
    assert round(s["work"] + s["storage"] + s["shipping"], 2) == s["cost"]
    assert round(s["cost"] + s["sga"] + s["margin"], 2) == s["price"]


# --------------------------------------------------------------------------
# TP-BH1-10: 単価が一部の品目にしかないときは注意を出す（ABC の式は設計どおり「単価不明は1」）
# --------------------------------------------------------------------------
def test_tp_bh1_10_partial_prices_warns():
    weeks = [date(2026, 1, 5) + timedelta(weeks=i) for i in range(26)]
    series = {
        "P": fe.ItemSeries("P", None, "PC", weeks, [0.0] * 25 + [10.0]),
        "Q": fe.ItemSeries("Q", None, "PC", weeks, [400.0] * 26),
    }
    run = fe.run_forecast(series, {"P": fe.ItemParams(unit_price_jpy=5000)})
    assert fe.WARN_ABC_PARTIAL_PRICE in run.warnings
    run_all = fe.run_forecast(series, {"P": fe.ItemParams(unit_price_jpy=5000),
                                       "Q": fe.ItemParams(unit_price_jpy=1)})
    assert fe.WARN_ABC_PARTIAL_PRICE not in run_all.warnings
    assert fe.WARN_ABC_PARTIAL_PRICE not in fe.run_forecast(series).warnings


# --------------------------------------------------------------------------
# TP-BH1-12: スラッシュ区切り・ゼロ埋めなしの出荷日を 'YYYY-MM-DD' にそろえる
# --------------------------------------------------------------------------
def test_tp_bh1_12_wms_slash_dates_are_normalized(client):
    assert wms_engine.parse_date("2026/1/5") == "2026-01-05"
    assert wms_engine.parse_date("2026/1/5 9:30") == "2026-01-05"
    assert wms_engine.parse_date("2026年1月5日") == "2026-01-05"
    assert wms_engine.parse_date("２０２６／１／５") == "2026-01-05"
    assert wms_engine.parse_date("20260105") == "2026-01-05"
    assert wms_engine.parse_date("not a date") == "not a date"   # 読めない値は従来どおり原文
    cid = _make_center(client, name="スラッシュ日付（架空）")
    rows = _weekly_rows("J1", 20, fmt=lambda d: f"{d.year}/{d.month}/{d.day}", qty=10)
    _upload_wms(client, cid, "出荷日,商品コード,数量\n" + "\n".join(rows) + "\n")
    r = client.post(f"/api/forecast/centers/{cid}/run", json={})
    assert r.status_code == 200, r.text
    abc = client.get(f"/api/ops/centers/{cid}/abc?date_from=2026-01-01&date_to=2026-12-31").json()
    assert abc["item_count"] == 1


# --------------------------------------------------------------------------
# TP-BH1-13: リードタイム＋見直し期間が予測週数を超えても発注点が小さくならない
# --------------------------------------------------------------------------
@pytest.mark.parametrize("lt", [13, 20, 26])
def test_tp_bh1_13_long_lead_time_extends_forecast(lt):
    plan = fe.inventory_plan([10.0] * 13, fe.ItemParams(on_hand=0, lead_time_weeks=lt), z=1.6449, sigma=0)
    assert plan.reorder_point == 10 * lt
    assert plan.order_qty == 10 * (lt + fe.REVIEW_WEEKS)


# --------------------------------------------------------------------------
# TP-BH1-14: 商品コードに「/」を含む品目の詳細・保存・削除
# --------------------------------------------------------------------------
def test_tp_bh1_14_item_code_with_slash(client):
    cid = _make_center(client, name="スラッシュ品番（架空）")
    _upload_wms(client, cid, "出荷日,商品コード,数量\n" + "\n".join(_weekly_rows("AB/12", 20)) + "\n")
    r = client.get(f"/api/forecast/centers/{cid}/items/AB%2F12/detail")
    assert r.status_code == 200, r.text
    assert r.json()["item_code"] == "AB/12"
    r = client.put(f"/api/forecast/centers/{cid}/items/AB%2F12", json={"on_hand": 50, "lead_time_weeks": 2})
    assert r.status_code == 200, r.text
    assert client.delete(f"/api/forecast/centers/{cid}/items/AB%2F12").status_code == 204
    r = client.put(f"/api/ops/centers/{cid}/items", json={"rows": [{"item_code": "AB/12", "unit_volume": 2}]})
    assert r.status_code == 200, r.text
    assert client.delete(f"/api/ops/centers/{cid}/items/AB%2F12").status_code == 204
    items = {x["item_code"]: x for x in client.get(f"/api/ops/centers/{cid}/items").json()}
    assert items["AB/12"]["registered"] is False


# --------------------------------------------------------------------------
# TP-BH1-15: 元の取込を消したら、残った写し（duplicate）を集計に戻す
# --------------------------------------------------------------------------
def test_tp_bh1_15_deleting_original_promotes_duplicate(client):
    cid = _make_center(client, name="重複（架空）")
    csv = "出荷日,商品コード,数量\n2026-07-01,A,10\n2026-07-02,B,5\n"
    first = _upload_wms(client, cid, csv)
    dup = _upload_wms(client, cid, csv, allow_duplicate=True)
    assert dup["is_duplicate"] is True
    assert client.delete(f"/api/ops/wms-imports/{first['id']}").status_code == 204
    abc = client.get(f"/api/ops/centers/{cid}/abc").json()
    assert abc["item_count"] == 2 and abc["excluded_duplicate_imports"] == 0
    assert abc["total_qty"] == 15   # 1回分だけ数える
    left = client.get(f"/api/ops/wms-imports/{dup['id']}").json()
    assert left["is_duplicate"] is False


# --------------------------------------------------------------------------
# TP-BH1-16: 品目マスタ CSV の商品コードも WMS 取込と同じ扱い（前後の空白だけ取る）
# --------------------------------------------------------------------------
def test_tp_bh1_16_fullwidth_item_code_joins_shipments(client):
    cid = _make_center(client, name="全角コード（架空）")
    _upload_wms(client, cid, "出荷日,商品コード,数量\n2026-07-01,ＳＫＵ１,5\n")
    r = client.post(f"/api/ops/centers/{cid}/items/upload",
                    files={"file": ("m.csv", "商品コード,容積\nＳＫＵ１,3\n".encode("utf-8"), "text/csv")})
    assert r.status_code in (200, 201), r.text
    items = client.get(f"/api/ops/centers/{cid}/items").json()
    assert len(items) == 1
    assert items[0]["item_code"] == "ＳＫＵ１" and items[0]["registered"] is True
    assert items[0]["unit_volume"] == 3 and items[0]["lines"] == 1


# --------------------------------------------------------------------------
# TP-BH1-17: 名簿 CSV の「電話番号」を社員番号にしない
# --------------------------------------------------------------------------
@pytest.mark.parametrize("header", ["電話番号", "携帯番号", "FAX番号", "郵便番号", "TEL"])
def test_tp_bh1_17_phone_column_is_not_employee_code(header):
    m = le.map_learner_columns(["氏名", "班", header, "メール"])
    assert m["code"] is None and m["name"] == "氏名" and m["email"] == "メール"
    assert le.map_learner_columns(["氏名", "社員番号", "電話番号"])["code"] == "社員番号"
    assert le.map_learner_columns(["氏名", "従業員番号（社内）"])["code"] == "従業員番号（社内）"


# --------------------------------------------------------------------------
# TP-BH1-18: 名簿 CSV にも API と同じ長さ制限（班・社員番号 50 字、メール 200 字）
# --------------------------------------------------------------------------
def test_tp_bh1_18_csv_length_limits_match_api(client):
    long_team = "班" * 60
    csv = f"氏名,班,社員番号\n山田（架空）,{long_team},E1\n佐藤（架空）,A班,{'9' * 51}\n鈴木（架空）,A班,E3\n"
    r = client.post("/api/learning/learners/import", files={"file": ("r.csv", csv.encode("utf-8"), "text/csv")})
    assert r.status_code in (200, 201), r.text
    body = r.json()
    assert body["created"] == 1 and len(body["skipped"]) == 2
    assert all("文字" in x["reason"] for x in body["skipped"])
    teams = client.get("/api/learning/teams").json()
    assert all(len(t["team"] or "") <= 50 for t in teams)
    for t in teams:   # 保存された班名は必ず絞り込める
        assert client.get("/api/learning/learners", params={"team": t["team"] or ""}).status_code == 200
