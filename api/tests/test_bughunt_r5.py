"""バグ報告 第5回（TP-BH5）の再現テスト。docs/TEST_PLAN.md §18。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・人名はすべて架空。
外部 API（Anthropic・Google）は呼ばない（WMS の列対応はキーワード一致）。
"""
from __future__ import annotations

import time
from datetime import date, timedelta

import pytest

from app.engines import cost as ce
from app.engines import forecast as fe
from app.engines import learning as le
from app.engines import quote as qe
from app.engines import slotting as se

from tests.helpers import _make_center

TODAY = date(2026, 10, 26)


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router
    from app.engines import ship_dates

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)
    monkeypatch.setattr(ship_dates, "today_jst", lambda: TODAY)


def _upload_wms(client, cid, csv: str, *, name="s.csv"):
    return client.post(
        f"/api/ops/centers/{cid}/wms-imports",
        files={"file": (name, csv.encode("utf-8"), "text/csv")},
    )


WMS_HEAD = "伝票番号,出荷日,店舗コード,商品コード,商品名,数量,荷姿,ロケーション\n"


# --------------------------------------------------------------------------
# TP-BH5-01: 9999/12/31 が1行あると準備状況の最終出荷日がその日になり、直近90日・直近13週が1日だけ
# --------------------------------------------------------------------------
def test_tp_bh5_01_readiness_ignores_far_future_ship_date(client):
    r = client.post("/api/ops/demo-seed")
    assert r.status_code == 201, r.text
    cid = r.json()["center"]["id"]
    before = client.get(f"/api/ops/centers/{cid}/readiness").json()
    up = _upload_wms(client, cid, WMS_HEAD + "X1,9999/12/31,S1,A-101,缶コーヒー,1,CS,A-01\n")
    assert up.status_code == 201, up.text
    rd = client.get(f"/api/ops/centers/{cid}/readiness").json()
    assert rd["last_ship_date"] == before["last_ship_date"] == "2026-10-16"
    assert rd["ship_weeks"] == before["ship_weeks"]
    assert rd["ship_days"] == before["ship_days"]
    assert rd["ignored_ship_dates"] == 1
    # 画面の「直近13週」「直近90日」と同じ期間で読むと、2年分のサンプルの直近期間が出る
    last = date.fromisoformat(rd["last_ship_date"])
    abc = client.get(f"/api/ops/centers/{cid}/abc", params={
        "date_from": (last - timedelta(weeks=13) + timedelta(days=1)).isoformat(),
        "date_to": last.isoformat()}).json()
    assert abc["item_count"] > 1
    dash = client.get(f"/api/ops/centers/{cid}/dashboard", params={
        "date_from": (last - timedelta(days=89)).isoformat(), "date_to": last.isoformat()})
    assert dash.status_code == 200, dash.text
    assert len(dash.json()["days"]) > 1


def test_tp_bh5_01b_readiness_ignores_very_old_ship_date(client):
    cid = _make_center(client)
    csv = WMS_HEAD + "".join(
        f"D{i},2026-07-{i:02d},S1,J1,お茶,1,CS,A-01\n" for i in range(1, 11)
    ) + "X1,1900/01/01,S1,J1,お茶,1,CS,A-01\n"
    assert _upload_wms(client, cid, csv).status_code == 201
    rd = client.get(f"/api/ops/centers/{cid}/readiness").json()
    assert rd["first_ship_date"] == "2026-07-01"
    assert rd["last_ship_date"] == "2026-07-10"
    assert rd["ship_days"] == 10
    assert rd["ignored_ship_dates"] == 1


# --------------------------------------------------------------------------
# TP-BH5-03: 9999/12/31 が1行で月の処理回数が数万分の1になり、振り分けの上乗せが数万倍になる
# --------------------------------------------------------------------------
@pytest.mark.parametrize("bad", ["9999-12-31", "1900-01-01"])
def test_tp_bh5_03_monthly_volumes_ignore_implausible_days(bad):
    by_date = [{"date": f"2026-10-{d:02d}"} for d in range(1, 31)]
    good = {"by_date": by_date, "by_activity": [{"code": "PACK", "occurrences": 3000}]}
    bad_wl = {"by_date": by_date + [{"date": bad}], "by_activity": good["by_activity"]}
    want = ce.monthly_volumes(good, today=TODAY)
    assert want["PACK"] == pytest.approx(3040.0)
    assert ce.monthly_volumes(bad_wl, today=TODAY) == want


def test_tp_bh5_03b_allocation_unit_cost_unchanged_by_future_row():
    def unit(vol):
        acts = [ce.ActivityDriver(key="PACK", code="PACK", name="包装", std_sec=30.0,
                                  monthly_volume=vol, drivers={"area_m2": 100.0})]
        pools = [{"kind": "labor", "name": "人件費", "amount_jpy": 1_000_000, "alloc_basis": "time"},
                 {"kind": "space", "name": "家賃", "amount_jpy": 300_000, "alloc_basis": "area"}]
        return ce.allocate(1200, pools, acts).per_activity["PACK"]["unit_cost_jpy"]

    by_date = [{"date": f"2026-10-{d:02d}"} for d in range(1, 31)]
    wl = {"by_date": by_date + [{"date": "9999-12-31"}],
          "by_activity": [{"code": "PACK", "occurrences": 3000}]}
    vol = ce.monthly_volumes(wl, today=TODAY)["PACK"]
    assert vol == pytest.approx(3040.0)
    assert unit(vol) < 1000   # 9,584,674円のような桁違いにならない


# --------------------------------------------------------------------------
# TP-BH5-04 / 11: 9999/12/31・1900/1/1 が1行で棚最適化の集計日数が数百万日になり、推奨が0件
# --------------------------------------------------------------------------
@pytest.mark.parametrize("bad", ["9999-12-31", "1900-01-01"])
def test_tp_bh5_04_period_days_ignore_implausible_days(bad):
    recs = [{"ship_date": f"2026-10-{d:02d}"} for d in range(1, 31)] + [{"ship_date": bad}]
    assert se.period_days_of(recs, today=TODAY) == 30
    items = [se.SlotItem(code="X", frequency=300.0), se.SlotItem(code="Y", frequency=1.0)]
    locs = [se.SlotLocation(id="1", code="L1", io_distance=1.0),
            se.SlotLocation(id="2", code="L2", io_distance=50.0)]
    out = se.build_proposal(items, locs, current={"X": 50.0, "Y": 1.0}, horizon_days=30,
                            period_days=se.period_days_of(recs, today=TODAY))
    mv = next(m for m in out["moves"] if m["item_code"] == "X")
    assert mv["net_benefit_jpy"] == pytest.approx(4600.0)
    # TP-BH7-09: X を L1 へ入れるには Y をどかす必要があるので、Y も同じ組で推奨する
    assert [m["item_code"] for m in out["recommended_moves"]] == ["X", "Y"]
    assert out["recommended_moves"][0]["group_size"] == 2


@pytest.mark.parametrize("bad", ["9999/12/31", "1900/01/01"])
def test_tp_bh5_11_slotting_api_keeps_recommendation(client, bad):
    cid = _make_center(client)
    for i in range(10):
        r = client.post(f"/api/ops/centers/{cid}/locations",
                        json={"code": f"L{i}", "io_distance": 1 + 5 * i})
        assert r.status_code == 201, r.text
    rows = []
    for d in range(1, 29):
        for k in range(10):
            rows.append(f"H{d}-{k},2026-07-{d:02d},S1,HOT,売れ筋,1,PC,L9\n")
        rows.append(f"C{d},2026-07-{d:02d},S1,COLD,定番,1,PC,L0\n")
    csv = WMS_HEAD + "".join(rows) + f"X1,{bad},S1,COLD,定番,1,PC,L0\n"
    assert _upload_wms(client, cid, csv).status_code == 201
    s = client.post(f"/api/ops/centers/{cid}/slotting", json={})
    assert s.status_code == 200, s.text
    body = s.json()
    assert body["period_days"] == 28
    hot = next(m for m in body["moves"] if m["item_code"] == "HOT")
    assert hot["recommend"] is True and hot["net_benefit_jpy"] > 0
    assert any("ありえない日付" in w for w in body["warnings"])


# --------------------------------------------------------------------------
# TP-BH5-05: 需要予測の ABC がマイナスの品目で合計を縮め、上位の品目が C になる
# --------------------------------------------------------------------------
def test_tp_bh5_05_forecast_abc_clips_negative_items():
    weeks = [date(2026, 1, 5) + timedelta(weeks=i) for i in range(20)]
    series = {
        code: fe.ItemSeries(item_code=code, item_name=None, uom="PC", weeks=list(weeks), qty=[q] * 20)
        for code, q in (("A", 100.0), ("B", 30.0), ("C", 20.0), ("D", -50.0))
    }
    assert fe.abc_ranks(series) == {"A": "A", "B": "B", "C": "C", "D": "C"}


# --------------------------------------------------------------------------
# TP-BH5-06: 見積内訳書の明細行の合計が小計と1銭ずれ、しかも「一致」の注記が出る
# --------------------------------------------------------------------------
def quote_engine_note_free(doc):
    """端数を動かした注記（ROUNDING_NOTE）が無いこと。総額の注記（TP-BH7-06）は別。"""
    return qe.ROUNDING_NOTE not in doc["rounding_notes"]


def test_tp_bh5_06_document_lines_match_subtotal():
    doc = qe.build_document({"monthly_qty": 1000}, [
        {"code": "PACK", "label": "包装", "occurrences": 1, "unit_rate_jpy": 19.945,
         "planned_sec": 45, "amount_jpy": 19.945},
    ])
    shown = doc["shown"]
    assert round(sum(l["amount_per_unit_jpy"] for l in shown["lines"]), 2) == shown["work"]
    assert quote_engine_note_free(doc)


def test_tp_bh5_06b_allocate_rounded_matches_round_for_many_values():
    bad = []
    for n in range(0, 200000, 7):
        v = n / 10000.0
        out = qe.allocate_rounded([v], v, 2)
        if out[0] != round(v, 2):
            bad.append(v)
    assert bad == []


# --------------------------------------------------------------------------
# TP-BH5-07: 同じ伝票番号が別の日にもあると、2日目以降が最初の日の出荷として保存される
# --------------------------------------------------------------------------
def test_tp_bh5_07_same_order_no_on_different_days(client):
    cid = _make_center(client)
    csv = "伝票番号,出荷日,商品コード,数量\nD001,2026-07-01,J1,10\nD001,2026-07-10,J2,5\n"
    assert _upload_wms(client, cid, csv).status_code == 201
    got = client.get(f"/api/ops/centers/{cid}/abc", params={"date_from": "2026-07-10"}).json()
    assert [r["item_code"] for r in got["rows"]] == ["J2"]
    allp = client.get(f"/api/ops/centers/{cid}/abc").json()
    assert (allp["first_date"], allp["last_date"]) == ("2026-07-01", "2026-07-10")
    rd = client.get(f"/api/ops/centers/{cid}/readiness").json()
    assert rd["ship_days"] == 2


# --------------------------------------------------------------------------
# TP-BH5-08: 売上の一括保存に Infinity を送ると保存され、以後の一覧が 500
# --------------------------------------------------------------------------
@pytest.mark.parametrize("val", ["Infinity", "NaN", "1e300"])
def test_tp_bh5_08_revenue_put_rejects_non_finite(client, val):
    cid = _make_center(client)
    r = client.put(f"/api/ops/centers/{cid}/revenue",
                   content='{"rows":[{"date":"2026-07-01","amount_jpy":%s}]}' % val,
                   headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text
    g = client.get(f"/api/ops/centers/{cid}/revenue")
    assert g.status_code == 200 and g.json() == []


def test_tp_bh5_08b_revenue_csv_sum_overflow_is_not_saved(client):
    cid = _make_center(client)
    for body in ("日付,売上\n2026-07-01,1e308\n2026-07-01,1e308\n",
                 "日付,売上\n2026-07-01,900000000000\n2026-07-01,900000000000\n"):
        r = client.post(f"/api/ops/centers/{cid}/revenue/upload", params={"on_duplicate": "sum"},
                        files={"file": ("r.csv", body.encode(), "text/csv")})
        assert r.status_code == 400, r.text
    g = client.get(f"/api/ops/centers/{cid}/revenue")
    assert g.status_code == 200 and g.json() == []


# --------------------------------------------------------------------------
# TP-BH5-09: 棚最適化の現配置に Infinity・NaN を送ると 500
# --------------------------------------------------------------------------
@pytest.mark.parametrize("val", ["Infinity", "NaN", "-1"])
def test_tp_bh5_09_slotting_current_must_be_finite(client, val):
    cid = _make_center(client)
    for i in range(2):
        client.post(f"/api/ops/centers/{cid}/locations", json={"code": f"L{i}", "io_distance": i + 1})
    assert _upload_wms(client, cid, "伝票番号,出荷日,商品コード,数量\nD1,2026-07-01,J1,3\nD2,2026-07-01,J2,1\n"
                       ).status_code == 201
    r = client.post(f"/api/ops/centers/{cid}/slotting",
                    content='{"current":{"J1":%s,"J2":1}}' % val,
                    headers={"content-type": "application/json"})
    assert r.status_code == 422, r.text


# --------------------------------------------------------------------------
# TP-BH5-10: 区分つきの品目が多いと最大マッチングが再帰の上限を超えて 500・200品目で36秒
# --------------------------------------------------------------------------
def test_tp_bh5_10_many_hazard_items_assign_quickly():
    n = 1100
    items = [se.SlotItem(code=f"F{i:04d}", frequency=float(n - i), hazard=frozenset({"flammable"}))
             for i in range(n)]
    locs = [se.SlotLocation(id="1", code="FL", io_distance=5.0, capacity=n,
                            hazard=frozenset({"flammable"})),
            se.SlotLocation(id="2", code="N1", io_distance=1.0)]
    t0 = time.perf_counter()
    placements, unplaced = se.assign(items, locs)
    assert time.perf_counter() - t0 < 5.0
    assert len(placements) == n and unplaced == []


def test_tp_bh5_10b_hazard_yield_rule_unchanged():
    # TP-BH3-03 の規則（区分なしの品目は、区分つきの品目が使う棚を譲る）はそのまま
    items = [se.SlotItem(code="N", frequency=10.0),
             se.SlotItem(code="H", frequency=1.0, hazard=frozenset({"flammable"}))]
    locs = [se.SlotLocation(id="1", code="FL", io_distance=1.0, hazard=frozenset({"flammable"})),
            se.SlotLocation(id="2", code="N1", io_distance=2.0)]
    placements, unplaced = se.assign(items, locs)
    assert {p["item_code"]: p["location_code"] for p in placements} == {"N": "N1", "H": "FL"}
    assert unplaced == []


# --------------------------------------------------------------------------
# TP-BH5-12: 1900/1/1 の行が1行で需要予測の系列が1900年から始まる
# --------------------------------------------------------------------------
def _daily(code, weeks, start=date(2025, 1, 6)):
    return [{"ship_date": (start + timedelta(days=d)).isoformat(), "item_code": code, "qty": 5}
            for d in range(weeks * 7)]


@pytest.mark.parametrize("bad", ["1900-01-01", "0001-01-01"])
def test_tp_bh5_12_weekly_series_ignores_very_old_rows(bad):
    recs = _daily("A", 40) + _daily("B", 40)
    w0, s0 = fe.weekly_series(recs)
    w1, s1 = fe.weekly_series(recs + [{"ship_date": bad, "item_code": "B", "qty": 1}])
    assert len(w1) == len(w0) == 40
    assert s1["B"].qty == s0["B"].qty


def test_tp_bh5_12b_drop_old_rows_window_and_warning():
    recs = _daily("A", 10) + [{"ship_date": "2012-03-01", "item_code": "A", "qty": 1},
                              {"ship_date": "1900-01-01", "item_code": "A", "qty": 1}]
    kept, dropped, ex = fe.drop_old_rows(recs, today=TODAY)
    assert dropped == 2 and ex == "1900-01-01"
    assert len(kept) == 70
    assert "古い日付" in fe.old_rows_warning(dropped, ex)


def test_tp_bh5_12c_forecast_api_warns_old_rows(client):
    cid = _make_center(client)
    start = date(2026, 1, 5)
    rows = [f"D{d}-{c},{(start + timedelta(days=d)).isoformat()},{c},5\n"
            for d in range(7 * 30) for c in ("A", "B")]
    csv = "伝票番号,出荷日,商品コード,数量\n" + "".join(rows) + "X1,1900-01-01,B,1\n"
    assert _upload_wms(client, cid, csv).status_code == 201
    run = client.post(f"/api/forecast/centers/{cid}/run", json={})
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["history_weeks"] < 40
    assert any("古い日付" in w for w in body["warnings"])
    patterns = {it["item_code"]: it["pattern"] for it in body["items"]}
    assert patterns["A"] == patterns["B"]


# --------------------------------------------------------------------------
# TP-BH5-13: 名簿の見出しが「班名」だと班の列として読まない
# --------------------------------------------------------------------------
@pytest.mark.parametrize("head", ["班名", "班名称", "所属班", "班"])
def test_tp_bh5_13_team_header_variants(head):
    assert le.map_learner_columns(["氏名", head, "社員番号", "メール"])["team"] == head


def test_tp_bh5_13b_import_tells_when_team_column_missing(client):
    r = client.post("/api/learning/learners/import",
                    files={"file": ("m.csv", "氏名,社員番号\n山田 太郎,E1\n".encode(), "text/csv")})
    assert r.status_code == 200, r.text
    assert any("班の列" in n for n in r.json()["notes"])
    ok = client.post("/api/learning/learners/import",
                     files={"file": ("m.csv", "氏名,班名,社員番号\n山田 花子,A班,E2\n".encode(), "text/csv")})
    body = ok.json()
    assert body["mapping"]["team"] == "班名" and body["notes"] == []


# --------------------------------------------------------------------------
# TP-BH5-14: 品目マスタの「温度区分」「商品区分」を危険物区分として読む
# --------------------------------------------------------------------------
@pytest.mark.parametrize("head", ["温度区分", "商品区分", "保管区分", "区分"])
def test_tp_bh5_14_category_columns_are_not_hazard(head):
    got = se.map_item_master_columns(["商品コード", "商品名", "容積", head])
    assert got["hazard_flags"] is None


@pytest.mark.parametrize("head", ["危険物区分", "危険物", "危険物フラグ", "hazard", "hazard_flags"])
def test_tp_bh5_14b_hazard_columns_still_found(head):
    assert se.map_item_master_columns(["商品コード", head])["hazard_flags"] == head
