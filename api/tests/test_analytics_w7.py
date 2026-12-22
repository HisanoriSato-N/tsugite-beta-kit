"""W7: 段2 異常検知 ±2σ・期間フィルタ・重複取込対策・売上 CSV のテスト。設計書 §9。"""
from __future__ import annotations

import uuid

import pytest

from app.engines import dashboard as dash

from tests.helpers import _make_center


def _day(date, qty=100, sec=3600, cost=1200):
    return {"date": date, "qty": qty, "sec": sec, "cost": cost}


# --------------------------------------------------------------------------
# engine: ±kσ の判定
# --------------------------------------------------------------------------
def _cpu_days():
    # 単位原価 1・3・5 円/個（平均 3、標本σ 2）。生産性は全日 100個/時（σ=0）。
    return [_day("2026-07-01", cost=100), _day("2026-07-02", cost=300), _day("2026-07-03", cost=500)]


def test_exactly_on_boundary_is_not_outlier():
    d = dash.build_dashboard(_cpu_days(), k_sigma=1.0)   # 帯は 1〜5。ちょうど 5 は外れにしない
    assert d["stats"]["cost_per_unit_jpy"] == {"mean": 3.0, "sd": 2.0, "upper": 5.0, "lower": 1.0, "n": 3}
    assert d["anomaly_days"] == []
    assert all(day["anomalies"] == [] for day in d["days"])


def test_both_sides_direction_and_bad_info():
    d = dash.build_dashboard(_cpu_days(), k_sigma=0.99)
    by = {x["date"]: x for x in d["days"]}
    high = by["2026-07-03"]["anomalies"]
    assert len(high) == 1 and high[0]["metric"] == "cost_per_unit_jpy"
    assert high[0]["direction"] == "high" and high[0]["bad"] is True and high[0]["rule"] == "sigma"
    assert high[0]["z"] == 1.0 and high[0]["mean"] == 3.0 and high[0]["sd"] == 2.0
    low = by["2026-07-01"]["anomalies"]
    assert low[0]["direction"] == "low" and low[0]["bad"] is False   # 原価が低いのは良い向き
    assert by["2026-07-01"]["anomaly"] is False                     # info だけの日は異常にしない
    assert d["anomaly_days"] == ["2026-07-03"]
    assert "単位原価が高い" in by["2026-07-03"]["anomaly_reason"]
    assert "+1.0σ" in by["2026-07-03"]["anomaly_reason"]


def test_productivity_low_is_bad_high_is_info():
    days = [_day("2026-07-01", sec=7200), _day("2026-07-02", sec=3600), _day("2026-07-03", sec=2400)]
    # 生産性 50・100・150（平均 100、σ 50）。原価は同じなので単位原価は σ=0。
    d = dash.build_dashboard(days, k_sigma=0.9)
    by = {x["date"]: x for x in d["days"]}
    assert by["2026-07-01"]["anomaly"] is True
    assert by["2026-07-01"]["anomalies"][0]["direction"] == "low"
    assert "生産性が低い" in by["2026-07-01"]["anomaly_reason"]
    assert by["2026-07-03"]["anomalies"][0]["direction"] == "high"
    assert by["2026-07-03"]["anomalies"][0]["bad"] is False
    assert by["2026-07-03"]["anomaly"] is False
    assert d["stats"]["cost_per_unit_jpy"]["upper"] is None   # σ=0 は判定しない


def test_cost_ratio_high_is_bad():
    days = [_day(f"2026-07-{i:02d}") for i in range(1, 11)]
    rev = {f"2026-07-{i:02d}": 2000 for i in range(1, 11)}
    rev["2026-07-05"] = 1100              # 原価率 0.6 → 約 1.09 に跳ねる
    d = dash.build_dashboard(days, revenue_by_date=rev)
    by = {x["date"]: x for x in d["days"]}
    assert d["anomaly_days"] == ["2026-07-05"]
    a = by["2026-07-05"]["anomalies"][0]
    assert a["metric"] == "cost_ratio" and a["direction"] == "high" and a["bad"] is True
    assert a["z"] > 2
    assert "原価率が高い" in by["2026-07-05"]["anomaly_reason"]
    assert d["k_sigma"] == 2.0 and d["ratio"] is None


def test_sigma_zero_and_single_day_not_judged():
    one = dash.build_dashboard([_day("2026-07-01")])
    assert one["stats"]["productivity"] == {"mean": 100.0, "sd": 0.0, "upper": None, "lower": None, "n": 1}
    assert one["days"][0]["anomalies"] == []
    same = dash.build_dashboard([_day("2026-07-01"), _day("2026-07-02")], ratio=1.25)
    assert same["anomaly_days"] == []


def test_ratio_none_vs_legacy_ratio():
    days = [_day("2026-07-01", cost=1200), _day("2026-07-02", cost=1200), _day("2026-07-03", cost=1600)]
    # 単位原価 12・12・16（平均 13.33）。±2σ の帯には収まる。16 > 13.33×1.1 で倍率判定には掛かる。
    assert dash.build_dashboard(days)["anomaly_days"] == []
    d = dash.build_dashboard(days, ratio=1.1)
    assert d["anomaly_days"] == ["2026-07-03"]
    a = d["days"][2]["anomalies"][0]
    assert a["rule"] == "ratio" and a["threshold"] == round(13.3333 * 1.1, 2)
    assert d["ratio"] == 1.1


def test_filter_days_inclusive_and_drops_undated():
    rows = [_day("2026-07-01"), _day("2026-07-02"), _day("2026-07-03"), _day("(日付なし)")]
    got = [r["date"] for r in dash.filter_days(rows, "2026-07-02", "2026-07-03")]
    assert got == ["2026-07-02", "2026-07-03"]
    assert [r["date"] for r in dash.filter_days(rows, None, "2026-07-01")] == ["2026-07-01"]
    assert len(dash.filter_days(rows, None, None)) == 4


@pytest.mark.parametrize("v,ok", [
    ("2026-10-25", True), ("2026-02-29", False), ("2028-02-29", True),
    ("2026-1-5", False), ("20261025", False), ("", False), (None, False),
])
def test_validate_iso_date(v, ok):
    assert dash.validate_iso_date(v) is ok


def test_parse_revenue_rows_amounts_dates_and_dups():
    rows = [
        {"日付": "2026-10-01", "売上": "1,234"},
        {"日付": "2026/10/2", "売上": "¥5000"},
        {"日付": "2026年10月3日", "売上": "７０００円"},
        {"日付": "20261004", "売上": "100"},
        {"日付": "2026-02-30", "売上": "100"},
        {"日付": "2026-10-05", "売上": "abc"},
        {"日付": "2026-10-06", "売上": "-5"},
        {"日付": "2026-10-01", "売上": "66"},
    ]
    mapping = dash.map_revenue_columns(["日付", "売上"])
    assert mapping == {"date": "日付", "amount": "売上"}
    good, skipped, dups = dash.parse_revenue_rows(rows, mapping)
    assert [(g["date"], g["amount_jpy"]) for g in good] == [
        ("2026-10-01", 1234), ("2026-10-02", 5000), ("2026-10-03", 7000),
        ("2026-10-04", 100), ("2026-10-01", 66),
    ]
    assert [s["line"] for s in skipped] == [6, 7, 8]
    assert "日付が読めません" in skipped[0]["reason"]
    assert "数字ではありません" in skipped[1]["reason"]
    assert "マイナス" in skipped[2]["reason"]
    assert dups == ["2026-10-01"]
    assert dash.sum_by_date(good)["2026-10-01"] == 1300


def test_map_revenue_columns_aliases():
    assert dash.map_revenue_columns(["計上日", "請求金額", "備考"]) == {"date": "計上日", "amount": "請求金額"}
    assert dash.map_revenue_columns(["date", "amount"]) == {"date": "date", "amount": "amount"}
    assert dash.map_revenue_columns(["商品", "数量"]) == {"date": None, "amount": None}


# --------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------
_WMS = (
    "伝票番号,出荷日,商品コード,商品名,数量,荷姿\n"
    "D001,20260714,J1,お茶,10,ケース\n"
    "D002,20260715,J1,お茶,20,ケース\n"
    "D003,20260716,J2,水,30,ケース\n"
).encode("utf-8")


def _setup(client):
    cid = _make_center(client)
    client.post(f"/api/ops/centers/{cid}/activities",
                json={"name": "ケース", "code": "PICK-CASE", "std_sec": 30})
    r = client.post(f"/api/ops/centers/{cid}/wms-imports", files={"file": ("w.csv", _WMS, "text/csv")})
    assert r.status_code == 201, r.text
    return cid, r.json()


def test_dashboard_period_and_params(client):
    cid, _ = _setup(client)
    base = f"/api/ops/centers/{cid}/dashboard"
    body = client.get(base).json()
    assert [d["date"] for d in body["days"]] == ["2026-07-14", "2026-07-15", "2026-07-16"]
    assert body["k_sigma"] == 2.0 and body["ratio"] is None
    assert set(body["stats"]) == {"cost_per_unit_jpy", "productivity", "cost_ratio"}
    r = client.get(base, params={"date_from": "2026-07-15", "date_to": "2026-07-16",
                                 "k_sigma": 1.5, "ratio": 1.25})
    assert r.status_code == 200, r.text
    b = r.json()
    assert [d["date"] for d in b["days"]] == ["2026-07-15", "2026-07-16"]
    assert b["total_qty"] == 50 and b["date_from"] == "2026-07-15" and b["date_to"] == "2026-07-16"
    assert b["k_sigma"] == 1.5 and b["ratio"] == 1.25


@pytest.mark.parametrize("params,status", [
    ({"date_from": "2026/07/15"}, 400),
    ({"date_to": "2026-13-01"}, 400),
    ({"date_from": "2026-07-16", "date_to": "2026-07-15"}, 400),
    ({"k_sigma": 0.1}, 422),
    ({"k_sigma": 6}, 422),
    ({"ratio": 1.0}, 422),
])
def test_dashboard_bad_params(client, params, status):
    cid, _ = _setup(client)
    r = client.get(f"/api/ops/centers/{cid}/dashboard", params=params)
    assert r.status_code == status, r.text
    if status == 400:
        assert r.json()["detail"]


def test_same_file_twice_is_409_and_allow_duplicate_not_counted(client):
    cid, first = _setup(client)
    assert first["file_sha256"] and first["is_duplicate"] is False
    url = f"/api/ops/centers/{cid}/wms-imports"
    r = client.post(url, files={"file": ("w2.csv", _WMS, "text/csv")})
    assert r.status_code == 409
    assert "取り込み済み" in r.json()["detail"]
    r = client.post(url + "?allow_duplicate=true", files={"file": ("w2.csv", _WMS, "text/csv")})
    assert r.status_code == 201, r.text
    dup = r.json()
    assert dup["status"] == "duplicate" and dup["is_duplicate"] is True
    # 記録は残るが、ダッシュボード・出荷明細の集計は2倍にならない
    imps = client.get(url).json()
    assert len(imps) == 2
    dash_body = client.get(f"/api/ops/centers/{cid}/dashboard").json()
    assert dash_body["total_qty"] == 60
    assert dash_body["excluded_duplicate_imports"] == 1
    from app.routers.ops_shared import active_import_ids, shipment_records

    with client.SessionLocal() as db:
        assert len(shipment_records(db, uuid.UUID(cid))) == 3
        assert active_import_ids(db, uuid.UUID(cid)) == [uuid.UUID(first["id"])]
    # 重複扱いの取込があっても、さらに同じファイルは 409（重複でない元があるため）
    assert client.post(url, files={"file": ("w3.csv", _WMS, "text/csv")}).status_code == 409


def test_delete_wms_import_removes_shipments_and_is_idempotent(client):
    from sqlalchemy import func, select

    from app.db import Shipment, ShipmentLine, WmsImport

    cid, first = _setup(client)
    r = client.delete(f"/api/ops/wms-imports/{first['id']}")
    assert r.status_code == 204
    with client.SessionLocal() as db:
        assert db.execute(select(func.count()).select_from(WmsImport)).scalar() == 0
        assert db.execute(select(func.count()).select_from(Shipment)).scalar() == 0
        assert db.execute(select(func.count()).select_from(ShipmentLine)).scalar() == 0
    assert client.delete(f"/api/ops/wms-imports/{first['id']}").status_code == 204
    assert client.get(f"/api/ops/centers/{cid}/dashboard").json()["days"] == []
    # 消した後なら同じファイルをもう一度取り込める
    r = client.post(f"/api/ops/centers/{cid}/wms-imports", files={"file": ("w.csv", _WMS, "text/csv")})
    assert r.status_code == 201


def test_revenue_csv_utf8_and_cp932_upsert(client):
    cid, _ = _setup(client)
    url = f"/api/ops/centers/{cid}/revenue/upload"
    csv = '日付,売上\n2026-07-14,"4,000"\n2026-07-15,¥5000\n2026-07-99,100\n'.encode("utf-8")
    r = client.post(url, files={"file": ("r.csv", csv, "text/csv")})
    assert r.status_code == 201, r.text
    b = r.json()
    assert (b["rows_read"], b["inserted"], b["updated"]) == (3, 2, 0)
    assert b["skipped"][0]["line"] == 4
    assert b["date_column"] == "日付" and b["amount_column"] == "売上"
    sjis = "計上日,請求額\n2026/7/15,6000円\n2026/7/16,7000\n".encode("cp932")
    r = client.post(url, files={"file": ("r.csv", sjis, "text/csv")})
    assert r.status_code == 201, r.text
    assert (r.json()["inserted"], r.json()["updated"]) == (1, 1)
    rows = {x["date"]: x["amount_jpy"] for x in client.get(f"/api/ops/centers/{cid}/revenue").json()}
    assert rows == {"2026-07-14": 4000, "2026-07-15": 6000, "2026-07-16": 7000}
    period = client.get(f"/api/ops/centers/{cid}/revenue",
                        params={"date_from": "2026-07-15", "date_to": "2026-07-15"}).json()
    assert [x["date"] for x in period] == ["2026-07-15"]


def test_revenue_csv_duplicate_dates_and_missing_columns(client):
    cid = _make_center(client)
    url = f"/api/ops/centers/{cid}/revenue/upload"
    csv = "日付,売上\n2026-10-01,100\n2026-10-01,50\n2026-10-02,10\n2026-10-02,1\n2026-10-03,1\n".encode()
    r = client.post(url, files={"file": ("r.csv", csv, "text/csv")})
    assert r.status_code == 400
    assert r.json()["detail"].startswith("同じ日付が2回あります: 2026-10-01 ほか1件")
    assert client.get(f"/api/ops/centers/{cid}/revenue").json() == []
    r = client.post(url + "?on_duplicate=sum", files={"file": ("r.csv", csv, "text/csv")})
    assert r.status_code == 201, r.text
    assert r.json()["duplicate_dates"] == ["2026-10-01", "2026-10-02"]
    rows = {x["date"]: x["amount_jpy"] for x in client.get(f"/api/ops/centers/{cid}/revenue").json()}
    assert rows == {"2026-10-01": 150, "2026-10-02": 11, "2026-10-03": 1}
    r = client.post(url, files={"file": ("x.csv", "商品,数量\nA,1\n".encode(), "text/csv")})
    assert r.status_code == 400 and "日付と金額の列が見つかりません" in r.json()["detail"]
    r = client.post(url + "?on_duplicate=bogus", files={"file": ("r.csv", csv, "text/csv")})
    assert r.status_code == 422
    other = str(uuid.uuid4())
    r = client.post(f"/api/ops/centers/{other}/revenue/upload", files={"file": ("r.csv", csv, "text/csv")})
    assert r.status_code == 404


def test_revenue_delete_day_and_range(client):
    cid = _make_center(client)
    rows = [{"date": f"2026-10-{d:02d}", "amount_jpy": d * 100} for d in range(1, 6)]
    assert client.put(f"/api/ops/centers/{cid}/revenue", json={"rows": rows}).status_code == 200
    base = f"/api/ops/centers/{cid}/revenue"
    assert client.delete(f"{base}/2026-10-01").status_code == 204
    assert client.delete(f"{base}/2026-10-01").status_code == 204       # 冪等
    assert client.delete(f"{base}/2026-10-1").status_code == 400
    r = client.delete(base)
    assert r.status_code == 400 and r.json()["detail"] == "消す期間を指定してください"
    assert client.delete(base, params={"date_from": "2026-10-03", "date_to": "2026-10-02"}).status_code == 400
    assert client.delete(base, params={"date_from": "2026-10-02", "date_to": "2026-10-03"}).status_code == 204
    assert [x["date"] for x in client.get(base).json()] == ["2026-10-04", "2026-10-05"]
    assert client.delete(base, params={"date_from": "2026-10-05"}).status_code == 204
    assert [x["date"] for x in client.get(base).json()] == ["2026-10-04"]


def test_revenue_put_rejects_bad_date(client):
    cid = _make_center(client)
    for bad in ("2026/10/01", "2026-02-30", "x"):
        r = client.put(f"/api/ops/centers/{cid}/revenue",
                       json={"rows": [{"date": bad, "amount_jpy": 1}]})
        assert r.status_code == 422, bad
