"""バグ報告 第2回（TP-BH2）の再現テスト。docs/TEST_PLAN.md §14。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・人名はすべて架空。
外部 API（Anthropic・Google）は呼ばない（WMS の列対応はキーワード一致）。
"""
from __future__ import annotations

import math
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.engines import forecast as fe
from app.engines import slotting as se

from tests.helpers import _make_center, _make_manual_with_video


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


def _days(start: date, end: date, weekdays=range(7)):
    d = start
    while d <= end:
        if d.weekday() in weekdays:
            yield d
        d += timedelta(days=1)


# --------------------------------------------------------------------------
# TP-BH2-01: 予測 API の「いま◯週」は途中までの最終週を外した数（画面はこの数を出す）
# --------------------------------------------------------------------------
def test_tp_bh2_01_short_history_message_counts_full_weeks(client):
    cid = _make_center(client, name="短い期間（架空）")
    rows = [f"{d.isoformat()},A,10" for d in _days(date(2026, 8, 31), date(2026, 10, 21), range(5))]
    _upload_wms(client, cid, "出荷日,商品コード,数量\n" + "\n".join(rows) + "\n")
    r = client.post(f"/api/forecast/centers/{cid}/run", json={})
    assert r.status_code == 400
    msg = r.json()["detail"]
    assert "8週より短い" in msg and "いま 7 週" in msg and "あと 1 週" in msg


# --------------------------------------------------------------------------
# TP-BH2-06: 前年同週が取れない間は、snaive をバックテストの候補・FVA の基準にしない
# --------------------------------------------------------------------------
def test_tp_bh2_06_snaive_not_baseline_without_last_year():
    weeks = [date(2026, 1, 5) + timedelta(weeks=i) for i in range(60)]
    qty = [100 + 20 * math.sin(2 * math.pi * i / 52) for i in range(60)]
    it = fe.forecast_item(fe.ItemSeries("A", None, "PC", weeks, qty))
    assert "snaive" not in [b["method"] for b in it.backtest]
    assert it.method == "ma8"
    assert it.fva == 0.0


def test_tp_bh2_06b_snaive_still_used_with_full_last_year():
    n = 104
    weeks = [date(2024, 1, 1) + timedelta(weeks=i) for i in range(n)]
    qty = [100 + 40 * math.sin(2 * math.pi * i / 52) for i in range(n)]
    it = fe.forecast_item(fe.ItemSeries("A", None, "PC", weeks, qty))
    assert "snaive" in [b["method"] for b in it.backtest]


# --------------------------------------------------------------------------
# TP-BH2-07: たまの日曜出荷で、そろった最終週を落とさない
# --------------------------------------------------------------------------
def test_tp_bh2_07_rare_sunday_does_not_drop_full_last_week():
    start = date(2026, 1, 5)
    recs = [{"ship_date": d.isoformat(), "item_code": "A", "qty": 100}
            for d in _days(start, start + timedelta(weeks=20) - timedelta(days=1), range(6))]
    recs.append({"ship_date": "2026-01-11", "item_code": "A", "qty": 1})
    weeks, _ = fe.weekly_series(recs, drop_partial_last_week=True)
    assert len(weeks) == 20 and weeks[-1] == date(2026, 5, 18)


def test_tp_bh2_07b_partial_last_week_still_dropped():
    start = date(2026, 1, 5)
    recs = [{"ship_date": d.isoformat(), "item_code": "A", "qty": 100}
            for d in _days(start, date(2026, 5, 20), range(6))]   # 最終週は水曜まで
    recs.append({"ship_date": "2026-01-11", "item_code": "A", "qty": 1})
    weeks, _ = fe.weekly_series(recs, drop_partial_last_week=True)
    assert weeks[-1] == date(2026, 5, 11)


# --------------------------------------------------------------------------
# TP-BH2-08: date_from が週の途中なら、日数の足りない最初の週を学習に入れない
# --------------------------------------------------------------------------
def test_tp_bh2_08_partial_first_week_from_date_from_is_dropped():
    start = date(2026, 1, 5)
    recs = [{"ship_date": d.isoformat(), "item_code": "A", "qty": 100}
            for d in _days(start, start + timedelta(weeks=20) - timedelta(days=1), range(6))]
    weeks, s = fe.weekly_series(recs, date_from=date(2026, 1, 7), drop_partial_last_week=True)
    assert weeks[0] == date(2026, 1, 12)
    assert s["A"].qty[0] == 600 and min(s["A"].qty) == 600
    # 月曜から絞るなら最初の週はそのまま
    weeks2, _ = fe.weekly_series(recs, date_from=date(2026, 1, 12), drop_partial_last_week=True)
    assert weeks2[0] == date(2026, 1, 12)


# --------------------------------------------------------------------------
# TP-BH2-09: 実測から作るとき、保存済みの余裕率を使う
# --------------------------------------------------------------------------
def test_tp_bh2_09_observation_keeps_saved_allowance(client):
    cid = _make_center(client, name="余裕率（架空）")
    a = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "検品", "code": "INSPECT", "net_sec": 10, "strain": "normal"}).json()
    r = client.patch(f"/api/ops/activities/{a['id']}", json={"allowance_pct": 0.25})
    assert r.status_code == 200 and r.json()["allowance_pct"] == pytest.approx(0.25)
    r = client.post(f"/api/ops/activities/{a['id']}/observations",
                    json={"samples_sec": [10, 10, 10], "apply": True})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["allowance_pct"] == pytest.approx(0.25)
    assert out["activity"]["allowance_pct"] == pytest.approx(0.25)
    assert out["activity"]["std_sec"] == pytest.approx(12.5)
    # 明示すればその値
    r = client.post(f"/api/ops/activities/{a['id']}/observations",
                    json={"samples_sec": [10, 10, 10], "allowance_pct": 0.1, "apply": False})
    assert r.json()["allowance_pct"] == pytest.approx(0.1)


# --------------------------------------------------------------------------
# TP-BH2-10: 棚が足りないとき、素朴配置は最適配置で置けた品目と同じ組で比べる
# --------------------------------------------------------------------------
def test_tp_bh2_10_baseline_uses_same_items_when_slots_short():
    items = [se.SlotItem("A", frequency=1), se.SlotItem("B", frequency=1), se.SlotItem("C", frequency=100)]
    locs = [se.SlotLocation("1", "L1", io_distance=1), se.SlotLocation("2", "L2", io_distance=10)]
    p = se.build_proposal(items, locs)
    assert p["travel_optimized"] == pytest.approx(110)       # C@L1 + A@L2
    assert p["travel_baseline"] == pytest.approx(1 + 100 * 10)  # コード順 A@L1, C@L2
    assert p["reduction_pct"] == pytest.approx(round((1001 - 110) / 1001, 4))


# --------------------------------------------------------------------------
# TP-BH2-11: 品目マスタ CSV に無い列（容積・危険物区分）は登録済みの値を消さない
# --------------------------------------------------------------------------
def test_tp_bh2_11_missing_columns_keep_registered_values(client):
    cid = _make_center(client, name="品目マスタ（架空）")
    r = client.put(f"/api/ops/centers/{cid}/items",
                   json={"rows": [{"item_code": "SKU1", "unit_volume": 0.02, "hazard_flags": "flammable"}]})
    assert r.status_code == 200, r.text

    def up(csv: str):
        r = client.post(f"/api/ops/centers/{cid}/items/upload",
                        files={"file": ("m.csv", csv.encode("utf-8"), "text/csv")})
        assert r.status_code in (200, 201), r.text
        return {x["item_code"]: x for x in client.get(f"/api/ops/centers/{cid}/items").json()}

    items = up("商品コード,危険物区分\nSKU1,flammable\n")
    assert items["SKU1"]["unit_volume"] == pytest.approx(0.02)
    items = up("商品コード,容積\nSKU1,0.05\n")
    assert items["SKU1"]["unit_volume"] == pytest.approx(0.05)
    assert items["SKU1"]["hazard_flags"] == "flammable"
    # 列はあるがセルが空 → 「容積なし」
    items = up("商品コード,容積\nSKU1,\n")
    assert items["SKU1"]["unit_volume"] is None
    # PUT は従来どおり送った値で上書き
    r = client.put(f"/api/ops/centers/{cid}/items", json={"rows": [{"item_code": "SKU1"}]})
    assert r.status_code == 200
    items = {x["item_code"]: x for x in r.json()}
    assert items["SKU1"]["hazard_flags"] in (None, "")


# --------------------------------------------------------------------------
# TP-BH2-12: 売上の一括保存で同じ日付が2回あれば 400。ORM にも UNIQUE をそろえる
# --------------------------------------------------------------------------
def test_tp_bh2_12_revenue_duplicate_date_is_400(client):
    cid = _make_center(client, name="売上（架空）")
    r = client.put(f"/api/ops/centers/{cid}/revenue",
                   json={"rows": [{"date": "2026-10-01", "amount_jpy": 100},
                                  {"date": "2026-10-01", "amount_jpy": 200}]})
    assert r.status_code == 400 and "同じ日付が2回" in r.json()["detail"]
    assert client.get(f"/api/ops/centers/{cid}/revenue").json() == []
    r = client.put(f"/api/ops/centers/{cid}/revenue",
                   json={"rows": [{"date": "2026-10-01", "amount_jpy": 100}]})
    assert r.status_code == 200
    r = client.put(f"/api/ops/centers/{cid}/revenue",
                   json={"rows": [{"date": "2026-10-01", "amount_jpy": 300}]})
    assert [x["amount_jpy"] for x in r.json()] == [300]


def _schema_uniques() -> dict[str, set[tuple[str, ...]]]:
    sql = (Path(__file__).resolve().parents[2] / "db" / "schema.sql").read_text(encoding="utf-8")
    sql = "\n".join(line.split("--", 1)[0] for line in sql.splitlines())
    out: dict[str, set[tuple[str, ...]]] = {}
    for m in re.finditer(r"CREATE TABLE IF NOT EXISTS\s+(\w+)\s*\((.*?)\n\);", sql, re.S | re.I):
        for u in re.finditer(r"^\s*UNIQUE\s*\(([^)]*)\)", m.group(2), re.M | re.I):
            cols = tuple(c.strip() for c in u.group(1).split(","))
            out.setdefault(m.group(1), set()).add(cols)
    return out


def test_tp_bh2_12b_orm_unique_constraints_match_schema_sql():
    from sqlalchemy import UniqueConstraint

    from app.db import Base

    want = _schema_uniques()
    assert ("center_id", "date") in want["daily_revenues"]
    for table, uniques in want.items():
        t = Base.metadata.tables.get(table)
        assert t is not None, table
        have = {tuple(c.name for c in con.columns) for con in t.constraints
                if isinstance(con, UniqueConstraint)}
        assert uniques <= have, f"{table}: schema.sql {uniques} / ORM {have}"


# --------------------------------------------------------------------------
# TP-BH2-13: 社員番号のない名簿行は、社員番号つきの同じ人とも照合する
# --------------------------------------------------------------------------
def test_tp_bh2_13_codeless_row_matches_coded_learner(client):
    r = client.post("/api/learning/learners", json={"name": "山田太郎", "team": "A班", "code": "001"})
    assert r.status_code == 201
    csv = "氏名,班\n山田太郎,A班\n"
    r = client.post("/api/learning/learners/import", files={"file": ("r.csv", csv.encode("utf-8"), "text/csv")})
    assert r.status_code in (200, 201), r.text
    body = r.json()
    assert body["created"] == 0 and len(body["skipped"]) == 1
    assert "同じ氏名・班" in body["skipped"][0]["reason"]
    names = [x for x in client.get("/api/learning/learners").json() if x["name"] == "山田太郎"]
    assert len(names) == 1
    # 同じファイルの中で、社員番号つきで追加した人の後に番号なしの同じ人が来ても二重にしない
    csv = "氏名,班,社員番号\n佐藤花子,B班,002\n佐藤花子,B班,\n"
    body = client.post("/api/learning/learners/import",
                       files={"file": ("r.csv", csv.encode("utf-8"), "text/csv")}).json()
    assert body["created"] == 1 and len(body["skipped"]) == 1


# --------------------------------------------------------------------------
# TP-BH2-14: 受講管理の「今日」と修了日は日本時間
# --------------------------------------------------------------------------
def test_tp_bh2_14_learning_today_is_japan_date(client, monkeypatch):
    import app.routers.learning as learning_router

    # 2030-01-02 05:00（日本時間）＝ 2030-01-01 20:00（UTC）。実際の日付と重ならない日にする
    monkeypatch.setattr(learning_router, "_now",
                        lambda: datetime(2030, 1, 1, 20, 0, tzinfo=timezone.utc))
    assert learning_router._today() == date(2030, 1, 2)
    mid, _ = _make_manual_with_video(client)
    lid = client.post("/api/learning/learners", json={"name": "山田（架空）"}).json()["id"]
    a = client.post("/api/learning/assignments",
                    json={"manual_id": str(mid), "learner_ids": [lid], "due_date": "2030-01-01"}).json()
    aid = a["assignment_ids"][0]
    pending = client.get("/api/learning/pending", params={"overdue_only": True}).json()
    assert [p for p in pending if p["id"] == aid and p["status"] == "overdue"]
    v = client.post(f"/api/learning/assignments/{aid}/view").json()
    assert v["certificate_no"].startswith("LM-20300102-")


# --------------------------------------------------------------------------
# TP-BH2-15: 需要予測の品目パラメータは有限の値だけ（Infinity・大きすぎる値は 422）
# --------------------------------------------------------------------------
@pytest.mark.parametrize("body", [
    '{"on_hand": Infinity, "lead_time_weeks": 2, "lot_size": 1}',
    '{"on_hand": NaN}',
    '{"lot_size": Infinity}',
    '{"unit_price_jpy": 1e300}',
    '{"sec_per_unit": Infinity}',
    '{"on_order": [{"week_offset": 1, "qty": Infinity}]}',
])
def test_tp_bh2_15_forecast_params_reject_non_finite(client, body):
    cid = _make_center(client, name="在庫（架空）")
    r = client.put(f"/api/forecast/centers/{cid}/items/A1", content=body,
                   headers={"Content-Type": "application/json"})
    assert r.status_code == 422, r.text
    r = client.get(f"/api/forecast/centers/{cid}/items")
    assert r.status_code == 200 and r.json() == []


# --------------------------------------------------------------------------
# TP-BH2-16: 実測の秒数に上限（1回 86400 秒）。桁あふれで 500 にしない
# --------------------------------------------------------------------------
@pytest.mark.parametrize("samples", [[1e160, 1.0], [1e308, 1e308], [86400.5]])
def test_tp_bh2_16_huge_observation_is_422(client, samples):
    cid = _make_center(client, name="実測（架空）")
    a = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "検品", "code": "INSPECT", "net_sec": 10}).json()
    r = client.post(f"/api/ops/activities/{a['id']}/observations",
                    json={"samples_sec": samples, "apply": False})
    assert r.status_code == 422


def test_tp_bh2_16b_one_day_observation_is_ok(client):
    cid = _make_center(client, name="実測（架空）")
    a = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"name": "検品", "code": "INSPECT", "net_sec": 10}).json()
    r = client.post(f"/api/ops/activities/{a['id']}/observations",
                    json={"samples_sec": [86400, 86000], "apply": False})
    assert r.status_code == 200, r.text


# --------------------------------------------------------------------------
# TP-BH2-17: 準備状況は重複取込の出荷を数えない
# --------------------------------------------------------------------------
def test_tp_bh2_17_readiness_ignores_duplicate_import(client):
    cid = _make_center(client, name="重複（架空）")
    csv = "出荷日,商品コード,数量\n2026-07-01,A,10\n"
    _upload_wms(client, cid, csv)
    _upload_wms(client, cid, csv, allow_duplicate=True)
    rd = client.get(f"/api/ops/centers/{cid}/readiness").json()
    assert rd["shipments"] == 1 and rd["shipment_lines"] == 1
    assert rd["ship_days"] == 1 and rd["ship_weeks"] == 1


# --------------------------------------------------------------------------
# TP-BH2-18: マニュアル検索の「%」「_」は文字そのもの
# --------------------------------------------------------------------------
def test_tp_bh2_18_manual_search_escapes_wildcards(client):
    from app.db import Manual

    m1, _ = _make_manual_with_video(client, storage_key="videos/a/source.mp4")
    m2, _ = _make_manual_with_video(client, storage_key="videos/b/source.mp4")
    with client.SessionLocal() as db:
        db.get(Manual, m1).title = "100%検品の手順"
        db.get(Manual, m2).title = "1000個の検品"
        db.commit()
    for q, want in [("%", {str(m1)}), ("_", set()), ("100%検品", {str(m1)})]:
        got = {o["id"] for o in client.get("/api/learning/manual-options", params={"q": q}).json()}
        assert got == want, q
    assert uuid.UUID(str(m2))
