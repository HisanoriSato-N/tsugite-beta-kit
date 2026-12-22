"""バグ報告 第10回（TP-BH10）の再現テスト。docs/TEST_PLAN.md §32。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目はすべて架空。
外部 API（Anthropic・Google）は呼ばない。画面側（01・02・05・06）は web/tests/bughunt_r10.test.mjs。
"""
from __future__ import annotations

import json
import math
import uuid
from datetime import date, timedelta

import pytest

from app.engines import forecast as fe
from app.engines import wms

from tests.helpers import _make_center

TODAY = date(2026, 10, 26)
INF = float("inf")


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router
    from app.engines import ship_dates

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)
    monkeypatch.setattr(ship_dates, "today_jst", lambda: TODAY)


def _upload(client, cid, csv: str, *, name="s.csv"):
    return client.post(
        f"/api/ops/centers/{cid}/wms-imports",
        files={"file": (name, csv.encode("utf-8"), "text/csv")},
    )


def _ok(client, url):
    r = client.get(url)
    assert r.status_code == 200, (url, r.text[:300])
    return r.json()


# --------------------------------------------------------------------------
# TP-BH10-03: 取り込まなかった行の行番号が、空行・改行入りの欄があるとファイルの行とずれる
# --------------------------------------------------------------------------
@pytest.mark.parametrize("csv,want", [
    # 報告1: 空欄だけの行と空行のあと
    ("出荷日,商品コード,数量\n2026-01-05,A-1,1\n,,\n\n2026-01-06,B-2,abc\n", [5]),
    # 報告2: 空行が2つ
    ("出荷日,商品コード,数量\n2026-10-01,A,1\n\n\n2026-10-01,B,abc\n", [5]),
    # 見出しの前の空行
    ("\n\n出荷日,商品コード,数量\n2026-10-01,B,abc\n", [4]),
    # 引用符の中に改行がある欄（2〜3行目が1件）
    ('出荷日,商品コード,商品名,数量\n2026-10-01,A,"お\n茶",1\n2026-10-01,B,水,abc\n', [4]),
    # 改行が CRLF
    ("出荷日,商品コード,数量\r\n2026-10-01,A,x\r\n\r\n2026-10-01,B,abc\r\n", [2, 4]),
])
def test_tp_bh10_03_skipped_line_is_file_line(csv, want):
    headers, rows, _enc, _d, lines = wms.parse_delimited_lines(csv.encode("utf-8"))
    assert len(lines) == len(rows)
    mapping = wms.heuristic_mapping(headers)
    skipped: list = []
    wms.apply_mapping(rows, mapping, skipped=skipped, lines=lines)
    assert [s["line"] for s in skipped] == want, skipped
    # 従来の parse_delimited は変わらない（他の取込が使う）
    h2, r2, _e, _d2 = wms.parse_delimited(csv.encode("utf-8"))
    assert h2 == headers and r2 == rows


def test_tp_bh10_03b_api_reports_file_line(client):
    cid = _make_center(client)
    r = _upload(client, cid, "出荷日,商品コード,数量\n2026-10-01,A,1\n\n\n2026-10-01,B,abc\n")
    assert r.status_code == 201, r.text
    assert [s["line"] for s in r.json()["skipped"]] == [5]
    assert "abc" in r.json()["skipped"][0]["reason"]


# --------------------------------------------------------------------------
# TP-BH10-04: 期間の外にある壊れた売上の日でも、ダッシュボードに警告が出る
# --------------------------------------------------------------------------
def _insert_revenue(client, cid, d, amount):
    from app.db import DailyRevenue

    with client.SessionLocal() as db:
        db.add(DailyRevenue(center_id=uuid.UUID(cid), date=d, amount_jpy=amount))
        db.commit()


def test_tp_bh10_04_dashboard_warns_only_broken_days_in_period(client):
    cid = _make_center(client)
    r = _upload(client, cid, "伝票番号,出荷日,商品コード,商品名,数量\nD001,2026-01-10,J1,お茶,10\n")
    assert r.status_code == 201, r.text
    _insert_revenue(client, cid, "2025-06-02", INF)
    _insert_revenue(client, cid, "2026-01-10", 5000.0)
    base = f"/api/ops/centers/{cid}/dashboard"
    out = _ok(client, base + "?date_from=2026-01-01&date_to=2026-01-31")
    assert not any("2025-06-02" in w for w in out["warnings"]), out["warnings"]
    assert not any("売上が壊れた値" in w for w in out["warnings"]), out["warnings"]
    # 期間に入るとき・期間を決めないときは出す
    for q in ("?date_from=2025-06-01&date_to=2025-06-30", "?date_to=2025-06-02",
              "?date_from=2025-06-02", ""):
        out = _ok(client, base + q)
        assert any("2025-06-02" in w for w in out["warnings"]), (q, out["warnings"])


# --------------------------------------------------------------------------
# TP-BH10-06: 前年のデータがない品目でも「前年の同じ週より ◯% 改善」と出す
# --------------------------------------------------------------------------
def _series(code: str, n: int, *, season: bool = False) -> fe.ItemSeries:
    weeks = [date(2024, 1, 1) + timedelta(weeks=i) for i in range(n)]
    qty = [round(20 + (8 * math.sin(2 * math.pi * i / 52) if season else 0) + (i % 3), 2)
           for i in range(n)]
    return fe.ItemSeries(item_code=code, item_name=code, uom="CS", weeks=weeks, qty=qty,
                         stockout=[False] * n)


def test_tp_bh10_06_fva_baseline_is_ma8_without_last_year():
    it = fe.forecast_item(_series("SHORT", 30))
    assert it.fva is not None
    assert "snaive" not in {r["method"] for r in it.backtest}
    assert it.fva_baseline == "ma8"
    long_it = fe.forecast_item(_series("LONG", 80, season=True))
    assert "snaive" in {r["method"] for r in long_it.backtest}
    assert long_it.fva is not None and long_it.fva_baseline == "snaive"
    # 改善率がないとき（バックテストなし）は比べた相手もない
    tiny = fe.forecast_item(_series("TINY", 10))
    assert tiny.fva is None and tiny.fva_baseline is None


def test_tp_bh10_06b_run_and_report_tell_baseline():
    def run_of(series):
        return fe.run_forecast({s.item_code: s for s in series}, service_level=95)

    short = run_of([_series("S1", 30), _series("S2", 30)])
    assert short.fva_baseline == "ma8"
    rep = fe.build_report(short, center_name="架空DC", client_name=None, service_level=95)
    assert rep["accuracy"]["fva_baseline"] == "ma8"
    long_ = run_of([_series("L1", 80, season=True)])
    assert long_.fva_baseline == "snaive"
    # 品目ごとの相手が混ざる。80週と30週の系列は週がそろわないので、80週に前半ゼロの品目を足す
    mixed_s = _series("M2", 80)
    mixed_s.qty[:50] = [0.0] * 50
    mixed = run_of([_series("M1", 80, season=True), mixed_s])
    kinds = {it.item_code: it.fva_baseline for it in mixed.items}
    assert kinds == {"M1": "snaive", "M2": "ma8"}
    assert mixed.fva_baseline == "mixed"
    rep = fe.build_report(mixed, center_name="架空DC", client_name=None, service_level=95)
    assert rep["accuracy"]["fva_baseline"] == "mixed"


def test_tp_bh10_06c_api_returns_baseline(client):
    cid = _make_center(client)
    start = date(2026, 3, 2)
    lines = ["伝票番号,出荷日,商品コード,商品名,数量"]
    for w in range(30):
        d = start + timedelta(weeks=w)
        lines.append(f"D{w:03d},{d.isoformat()},K1,お茶,{20 + w % 3}")
    assert _upload(client, cid, "\n".join(lines) + "\n").status_code == 201
    r = client.post(f"/api/forecast/centers/{cid}/run", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["fva_baseline"] == "ma8"
    assert all(it["fva_baseline"] in ("ma8", None) for it in body["items"])
    rep = client.get(f"/api/forecast/centers/{cid}/report")
    assert rep.status_code == 200, rep.text
    assert rep.json()["accuracy"]["fva_baseline"] == "ma8"


# --------------------------------------------------------------------------
# TP-BH10-07: 古い壊れた値（無限大など）の作業が1件でもあると、WMS 取込が 500 になる
# --------------------------------------------------------------------------
def _act(client, cid, **vals) -> str:
    from app.db import Activity

    base = {"name": "壊れた作業", "code": "PICK-CASE", "net_sec": 10.0, "std_sec": 12.0,
            "allowance_pct": 0.2, "material_cost_jpy": 0.0}
    base.update(vals)
    with client.SessionLocal() as db:
        a = Activity(center_id=uuid.UUID(cid), **base)
        db.add(a)
        db.commit()
        return str(a.id)


def _all_finite(obj) -> bool:
    try:
        json.dumps(obj, allow_nan=False)
        return True
    except ValueError:
        return False


@pytest.mark.parametrize("bad", [{"std_sec": INF}, {"material_cost_jpy": INF},
                                 {"std_sec": -INF}])
def test_tp_bh10_07_import_with_broken_activity_is_201(client, bad):
    cid = _make_center(client)
    _act(client, cid, **bad)
    _act(client, cid, name="バラ", code="PICK-PIECE", std_sec=6.0, net_sec=5.0)
    csv = "出荷日,商品コード,数量,荷姿\n2026-10-01,A,5,CS\n2026-10-01,B,3,PC\n"
    r = _upload(client, cid, csv)
    assert r.status_code == 201, r.text
    body = r.json()
    s = body["summary"]
    assert _all_finite(s)
    assert s["broken_codes"] == ["PICK-CASE"]
    assert "PICK-CASE" not in s["missing_codes"]
    codes = {a["code"]: a for a in s["by_activity"]}
    assert "PICK-CASE" not in codes and codes["PICK-PIECE"]["cost"] > 0
    assert any(w.startswith("数値の異常：") and "PICK-CASE" in w for w in body["warnings"]), body
    from app.db import WmsImport

    with client.SessionLocal() as db:
        imp = db.get(WmsImport, uuid.UUID(body["id"]))
        assert _all_finite(imp.summary_json)
    for url in (f"/api/ops/centers/{cid}/wms-imports", f"/api/ops/centers/{cid}/dashboard",
                f"/api/ops/wms-imports/{body['id']}", f"/api/ops/centers/{cid}/abc"):
        _ok(client, url)
    lst = _ok(client, f"/api/ops/centers/{cid}/wms-imports")
    assert lst[0]["summary"]["broken_codes"] == ["PICK-CASE"]


def test_tp_bh10_07b_saved_broken_summary_reads_200(client):
    """対策前に保存された inf 入りの集計（SQLite では保存できていた）も、一覧・ダッシュボードが 200。"""
    from app.db import WmsImport

    cid = _make_center(client)
    with client.SessionLocal() as db:
        imp = WmsImport(
            center_id=uuid.UUID(cid), filename="old.csv", row_count=1, status="done",
            mapping_json={}, summary_json={
                "workload": {"total_qty": 5.0, "total_sec": INF, "total_hours": INF,
                             "total_cost_jpy": INF,
                             "by_date": [{"date": "2026-10-01", "qty": 5.0, "sec": INF, "cost": INF}],
                             "by_activity": [{"code": "PICK-CASE", "label": "ケース", "occurrences": 5.0,
                                              "sec": INF, "cost": INF}],
                             "missing_codes": []},
                "abc": [], "skipped": []},
        )
        db.add(imp)
        db.commit()
        iid = str(imp.id)
    lst = _ok(client, f"/api/ops/centers/{cid}/wms-imports")
    assert lst[0]["summary"] is None
    assert any(w.startswith("数値の異常：") for w in lst[0]["warnings"])
    _ok(client, f"/api/ops/wms-imports/{iid}")
    dash = _ok(client, f"/api/ops/centers/{cid}/dashboard")
    assert any("取込" in w and "壊れた値" in w for w in dash["warnings"]), dash["warnings"]
    assert _all_finite(dash)
    # 画面から消せる
    assert client.delete(f"/api/ops/wms-imports/{iid}").status_code in (200, 204)


# --------------------------------------------------------------------------
# TP-BH10-08: 取り込まなかった行の一覧に上限がなく、取込一覧を開くたびに数MB返る
# --------------------------------------------------------------------------
def test_tp_bh10_08_skipped_is_capped_with_count(client):
    cid = _make_center(client)
    n = 500
    body = "\n".join(f"2026-10-01,A{i},約12〜13個" for i in range(n))
    r = _upload(client, cid, "出荷日,商品コード,数量\n" + body + "\n")
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["row_count"] == 0
    assert out["skipped_count"] == n
    assert len(out["skipped"]) == wms.WMS_SKIPPED_MAX <= 50
    assert out["skipped"][0]["line"] == 2
    from app.db import WmsImport

    with client.SessionLocal() as db:
        imp = db.get(WmsImport, uuid.UUID(out["id"]))
        assert len(imp.summary_json["skipped"]) == wms.WMS_SKIPPED_MAX
        assert imp.summary_json["skipped_count"] == n
    lst = _ok(client, f"/api/ops/centers/{cid}/wms-imports")
    assert len(lst[0]["skipped"]) <= wms.WMS_SKIPPED_MAX and lst[0]["skipped_count"] == n
    # 飛ばした行がない取込は 0
    ok = _upload(client, cid, "出荷日,商品コード,数量\n2026-10-02,B,1\n", name="ok.csv")
    assert ok.json()["skipped_count"] == 0 and ok.json()["skipped"] == []


def test_tp_bh10_08b_old_saved_long_skipped_is_trimmed_on_read(client):
    from app.db import WmsImport

    cid = _make_center(client)
    with client.SessionLocal() as db:
        db.add(WmsImport(center_id=uuid.UUID(cid), filename="old.csv", row_count=0, status="done",
                         mapping_json={}, summary_json={
                             "workload": None, "abc": [],
                             "skipped": [{"line": i + 2, "reason": "数量が数字ではありません（x）"}
                                         for i in range(300)]}))
        db.commit()
    lst = _ok(client, f"/api/ops/centers/{cid}/wms-imports")
    assert len(lst[0]["skipped"]) == wms.WMS_SKIPPED_MAX and lst[0]["skipped_count"] == 300


# --------------------------------------------------------------------------
# TP-BH10-09: センター作成の時給に上限がなく、大きな値で 500 になる
# --------------------------------------------------------------------------
@pytest.mark.parametrize("rate", [100001, 5_000_000, 2_147_483_648, 10 ** 20])
def test_tp_bh10_09_center_create_rate_over_limit_is_422(client, rate):
    r = client.post("/api/ops/centers", json={"name": "x", "hourly_rate_jpy": rate})
    assert r.status_code == 422, r.text


def test_tp_bh10_09b_center_create_rate_at_limit_is_201(client):
    r = client.post("/api/ops/centers", json={"name": "x", "hourly_rate_jpy": 100000})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    # 作成と編集の上限が同じ
    assert client.patch(f"/api/ops/centers/{cid}", json={"hourly_rate_jpy": 100000}).status_code == 200
    assert client.patch(f"/api/ops/centers/{cid}", json={"hourly_rate_jpy": 100001}).status_code == 422
