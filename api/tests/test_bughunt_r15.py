"""バグ報告 第15回（TP-BH15）の再現テスト。docs/TEST_PLAN.md §37。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目はすべて架空。
外部 API（Anthropic・Google）は呼ばない。画面側（01・02・04 の入力欄）は web/tests/bughunt_r15.test.mjs。
"""
from __future__ import annotations

import math
import uuid

import pytest

from app.engines import forecast as fe
from app.engines import wms

from tests.helpers import _make_center


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)


def _upload(client, cid, csv, *, name="s.csv"):
    data = csv if isinstance(csv, bytes) else csv.encode("utf-8")
    return client.post(
        f"/api/ops/centers/{cid}/wms-imports",
        files={"file": (name, data, "text/csv")},
    )


# --------------------------------------------------------------------------
# TP-BH15-03: 取込のあとに作業を登録すると、月の処理回数が空のまま（見積・ダッシュボードが約1/4）
# --------------------------------------------------------------------------
_CSV30 = "出荷日,伝票番号,商品コード,数量,単位\n" + "\n".join(
    f"2026-01-{d:02d},S{d},A-1,10,CS" for d in range(1, 31)
)


def _pool(client, cid, kind, amt, basis="time", name=None):
    r = client.post(f"/api/ops/centers/{cid}/cost-pools", json={
        "kind": kind, "name": name or kind, "amount_jpy": amt, "alloc_basis": basis})
    assert r.status_code == 201, r.text


def _acts(client, cid):
    for body in ({"name": "梱包", "code": "PACK", "std_sec": 36, "drivers": {"area_m2": 10}},
                 {"name": "ケース", "code": "PICK-CASE", "std_sec": 36}):
        r = client.post(f"/api/ops/centers/{cid}/activities", json=body)
        assert r.status_code == 201, r.text


def _center(client, *, import_first: bool, name: str):
    cid = _make_center(client, name=name)
    _pool(client, cid, "labor", 100000)
    _pool(client, cid, "space", 30400, basis="area", name="地代家賃")
    if import_first:
        assert _upload(client, cid, _CSV30).status_code == 201
        _acts(client, cid)
    else:
        _acts(client, cid)
        assert _upload(client, cid, _CSV30).status_code == 201
    return cid


def _snapshot(client, cid):
    rate = client.get(f"/api/ops/centers/{cid}/charge-rate")
    assert rate.status_code == 200, rate.text
    rate = rate.json()
    per = {a["code"]: (a["monthly_volume"], a["surcharge_jpy"]) for a in rate["per_activity"]}
    q = client.post(f"/api/ops/centers/{cid}/quotes", json={"pack_mix": {"case": 1.0}, "monthly_qty": 300})
    assert q.status_code in (200, 201), q.text
    d = client.get(f"/api/ops/centers/{cid}/dashboard")
    assert d.status_code == 200, d.text
    return per, rate["notes"], q.json()["per_unit_cost_jpy"], d.json()["total_cost_jpy"]


def test_tp_bh15_03_volumes_do_not_depend_on_registration_order(client):
    after = _snapshot(client, _center(client, import_first=True, name="取込が先"))
    before = _snapshot(client, _center(client, import_first=False, name="作業が先"))
    per_a, notes_a, unit_a, dash_a = after
    per_b, _notes_b, unit_b, dash_b = before
    assert per_a["PACK"][0] is not None and per_a["PACK"][0] > 0, per_a
    assert per_a == per_b
    assert per_a["PACK"][1] > 0
    assert not any("処理回数がわからない" in n for n in notes_a), notes_a
    assert unit_a == unit_b
    assert dash_a == dash_b


def test_tp_bh15_03b_volumes_follow_activity_added_later(client):
    """作業を足すと、すでにある取込の明細から数え直す（取込の時の集計に無かったコードでも）。"""
    from app.routers import ops_shared

    cid = _make_center(client)
    assert _upload(client, cid, _CSV30).status_code == 201
    with client.SessionLocal() as db:
        vol = ops_shared.latest_import_volumes(db, uuid.UUID(cid))
    # 取込の時は作業が未登録でも、明細から PICK-CASE・PACK の回数を数える
    assert vol.get("PICK-CASE", 0) > 0 and vol.get("PACK", 0) > 0, vol


def test_tp_bh15_03c_duplicate_import_is_not_the_latest(client):
    cid = _make_center(client)
    assert _upload(client, cid, _CSV30).status_code == 201
    from app.routers import ops_shared

    with client.SessionLocal() as db:
        one = ops_shared.latest_import_volumes(db, uuid.UUID(cid))
    r = client.post(
        f"/api/ops/centers/{cid}/wms-imports", params={"allow_duplicate": "true"},
        files={"file": ("s.csv", _CSV30.encode("utf-8"), "text/csv")},
    )
    assert r.status_code == 201, r.text
    with client.SessionLocal() as db:
        two = ops_shared.latest_import_volumes(db, uuid.UUID(cid))
    assert one == two


# --------------------------------------------------------------------------
# TP-BH15-04: 発注単位にとても小さい正の数（1e-320）で予測全体が 500
# --------------------------------------------------------------------------
@pytest.mark.parametrize("lot", [1e-320, 1e-12, 0.0009])
def test_tp_bh15_04_tiny_lot_size_is_422(client, lot):
    cid = _make_center(client)
    r = client.put(f"/api/forecast/centers/{cid}/items/A", json={
        "on_hand": 0, "lot_size": lot, "lead_time_weeks": 2})
    assert r.status_code == 422, r.text


def test_tp_bh15_04b_min_lot_size_is_ok(client):
    cid = _make_center(client)
    r = client.put(f"/api/forecast/centers/{cid}/items/A", json={
        "on_hand": 0, "lot_size": fe.LOT_SIZE_MIN, "lead_time_weeks": 2})
    assert r.status_code == 200, r.text


def test_tp_bh15_04c_engine_does_not_overflow():
    p = fe.ItemParams(on_hand=0.0, lead_time_weeks=2, lot_size=1e-320)
    plan = fe.inventory_plan([10.0] * 13, p, z=1.65, sigma=1.0)
    assert math.isfinite(plan.order_qty) and plan.order_qty > 0
    p2 = fe.ItemParams(on_hand=0.0, lead_time_weeks=2, lot_size=float("inf"))
    assert math.isfinite(fe.inventory_plan([10.0] * 13, p2, z=1.65, sigma=1.0).order_qty)


def test_tp_bh15_04d_saved_tiny_lot_does_not_stop_the_run(client):
    r = client.post("/api/ops/demo-seed", json={})
    assert r.status_code in (200, 201), r.text
    cid = r.json()["center"]["id"]
    items = client.get(f"/api/forecast/centers/{cid}/items").json()
    code = items[0]["item_code"]
    from app.db import ForecastItemParams

    with client.SessionLocal() as db:
        row = db.query(ForecastItemParams).filter_by(center_id=uuid.UUID(cid), item_code=code).first()
        if row is None:
            row = ForecastItemParams(center_id=uuid.UUID(cid), item_code=code, on_order_json=[])
            db.add(row)
        # 対策より前に保存された値（API の入力チェックを通らない値）を直接入れる
        row.on_hand, row.lead_time_weeks, row.lot_size = 0, 2, 1e-320
        db.commit()
    run = client.post(f"/api/forecast/centers/{cid}/run", json={})
    assert run.status_code == 200, run.text
    assert any("発注単位" in w for w in run.json()["warnings"]), run.json()["warnings"]
    det = client.get(f"/api/forecast/centers/{cid}/items/{code}/detail")
    assert det.status_code == 200, det.text
    assert any("発注単位" in w for w in det.json()["warnings"]), det.json()["warnings"]
    rep = client.get(f"/api/forecast/centers/{cid}/report")
    assert rep.status_code == 200, rep.text


# --------------------------------------------------------------------------
# TP-BH15-05: WMS 取込だけ大きさの上限がなく、全行を読んでから 5万行で切る
# --------------------------------------------------------------------------
def test_tp_bh15_05_wms_upload_too_large_is_413(client, monkeypatch):
    cid = _make_center(client)

    def boom(*a, **k):  # 解釈する前に止まること
        raise AssertionError("parse_delimited_lines が呼ばれた")

    monkeypatch.setattr(wms, "parse_delimited_lines", boom)
    line = b"2026-01-01,S1,A-1,10,CS\n"
    # 報告の例: 100万行・約31MB（上限は ops_shared.WMS_CSV_MAX_BYTES）
    n = 31 * 1024 * 1024 // len(line)
    data = b"\xe5\x87\xba\xe8\x8d\xb7\xe6\x97\xa5,\xe4\xbc\x9d\xe7\xa5\xa8\xe7\x95\xaa\xe5\x8f\xb7,A,B,C\n" + line * n
    r = _upload(client, cid, data)
    assert r.status_code == 413, r.text[:200]
    assert "分けて" in r.json()["detail"]


def test_tp_bh15_05b_parser_stops_at_max_rows():
    data = ("出荷日,商品コード,数量\n" + "2026-01-01,A,1\n" * 1000).encode("utf-8")
    headers, rows, _enc, _d, lines = wms.parse_delimited_lines(data, max_rows=10)
    assert headers == ["出荷日", "商品コード", "数量"]
    # 打ち切りがわかるよう、上限より1行だけ多く読む
    assert len(rows) == 11 and len(lines) == 11
    full = wms.parse_delimited_lines(data)
    assert len(full[1]) == 1000
    assert rows == full[1][:11] and lines == full[4][:11]


def test_tp_bh15_05c_truncated_flag_still_set(client, monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_WMS_MAX_ROWS", 5)
    cid = _make_center(client)
    r = _upload(client, cid, _CSV30)
    assert r.status_code == 201, r.text
    from app.db import WmsImport

    with client.SessionLocal() as db:
        imp = db.query(WmsImport).filter(WmsImport.center_id == uuid.UUID(cid)).one()
        assert imp.summary_json["truncated"] is True
        assert imp.summary_json["workload"]["total_qty"] == 50


# --------------------------------------------------------------------------
# TP-BH15-06: 返品のマイナス数量を出荷数から引くのに原価からは引かず、返品の日が外れ日になる
# --------------------------------------------------------------------------
from datetime import date as _date

from app.engines import dashboard as dash
from app.engines import learning as le
from app.engines import slotting as sl

_ACTS15 = {
    "PICK-PIECE": {"std_sec": 10, "material_cost_jpy": 0, "name": "ピース"},
    "PACK": {"std_sec": 20, "material_cost_jpy": 10, "name": "梱包"},
}


def _recs_with_return():
    recs = [{"ship_date": f"2026-10-{d:02d}", "qty": 100.0, "uom": "PC"} for d in range(1, 11)]
    recs.append({"ship_date": "2026-10-10", "qty": -90.0, "uom": "PC"})
    return recs


def test_tp_bh15_06_return_rows_do_not_inflate_unit_cost():
    wl = wms.compute_workload(_recs_with_return(), _ACTS15, 1800)
    d10 = next(d for d in wl["by_date"] if d["date"] == "2026-10-10")
    assert d10["qty"] == 10          # 差し引きの数量はそのまま
    assert d10["picked_qty"] == 100  # ピッキングが起きた数量
    out = dash.build_dashboard(dash.merge_daily(wl["by_date"]).values(), today=_date(2026, 10, 26))
    day = {d["date"]: d for d in out["days"]}
    assert day["2026-10-10"]["cost_per_unit_jpy"] == 25.0
    assert day["2026-10-10"]["productivity"] == 120.0
    assert out["anomaly_days"] == []
    assert out["stats"]["cost_per_unit_jpy"]["mean"] == 25.0
    assert day["2026-10-10"]["qty"] == 10


def test_tp_bh15_06b_old_summary_without_picked_qty_still_works():
    rows = [{"date": "2026-10-01", "qty": 100, "sec": 3000, "cost": 2500}]
    out = dash.build_dashboard(dash.merge_daily(rows).values(), today=_date(2026, 10, 26))
    assert out["days"][0]["cost_per_unit_jpy"] == 25.0


def test_tp_bh15_06c_dashboard_api_with_return(client):
    cid = _make_center(client, rate=1800)
    for body in ({"name": "ピース", "code": "PICK-PIECE", "std_sec": 10},
                 {"name": "梱包", "code": "PACK", "std_sec": 20, "material_cost_jpy": 10}):
        assert client.post(f"/api/ops/centers/{cid}/activities", json=body).status_code == 201
    lines = [f"2026-10-{d:02d},S{d},A-1,100,PC" for d in range(1, 11)] + ["2026-10-10,R1,A-1,-90,PC"]
    assert _upload(client, cid, "出荷日,伝票番号,商品コード,数量,単位\n" + "\n".join(lines)).status_code == 201
    body = client.get(f"/api/ops/centers/{cid}/dashboard").json()
    day = {d["date"]: d for d in body["days"]}
    cpu = {d["cost_per_unit_jpy"] for d in body["days"]}
    assert len(cpu) == 1, cpu   # 返品の日も同じ単位原価
    assert body["anomaly_days"] == []
    assert day["2026-10-10"]["qty"] == 10


# --------------------------------------------------------------------------
# TP-BH15-07: 『平均単位原価』『平均生産性』が日ごとの値の単純平均で、総額から検算すると合わない
# --------------------------------------------------------------------------
def test_tp_bh15_07_averages_come_from_totals():
    rows = [
        {"date": "2026-10-01", "qty": 1000, "sec": 36000, "cost": 10000},
        {"date": "2026-10-02", "qty": 10, "sec": 3600, "cost": 1000},
    ]
    out = dash.build_dashboard(rows, today=_date(2026, 10, 26))
    assert out["total_qty"] == 1010 and out["total_cost_jpy"] == 11000
    assert out["avg_cost_per_unit_jpy"] == round(11000 / 1010, 2)   # 10.89
    assert out["avg_productivity"] == round(1010 / 11, 2)           # 91.82
    # ±2σ の帯に使う日ごとの平均は別（stats.mean）
    assert out["stats"]["cost_per_unit_jpy"]["mean"] == 55.0


def test_tp_bh15_07b_cost_ratio_from_totals_of_days_with_revenue():
    rows = [
        {"date": "2026-10-01", "qty": 100, "sec": 3600, "cost": 1000},
        {"date": "2026-10-02", "qty": 100, "sec": 3600, "cost": 3000},
        {"date": "2026-10-03", "qty": 100, "sec": 3600, "cost": 5000},   # 売上なしの日
    ]
    out = dash.build_dashboard(rows, revenue_by_date={"2026-10-01": 10000, "2026-10-02": 5000},
                               today=_date(2026, 10, 26))
    # 売上がある日の原価の合計 ÷ 売上の合計（4000 ÷ 15000）。日ごとの平均（0.1 と 0.6 → 0.35）ではない
    assert out["avg_cost_ratio"] == round(4000 / 15000, 4)
    assert out["stats"]["cost_ratio"]["mean"] == 0.35


def test_tp_bh15_07c_no_qty_gives_zero():
    out = dash.build_dashboard([], today=_date(2026, 10, 26))
    assert out["avg_cost_per_unit_jpy"] == 0 and out["avg_productivity"] == 0
    assert out["avg_cost_ratio"] is None


# --------------------------------------------------------------------------
# TP-BH15-08: 名簿 CSV で「所属コード」と「所属名」の両方があると、班に所属コードが入る
# --------------------------------------------------------------------------
@pytest.mark.parametrize("headers, team", [
    (["社員番号", "氏名", "所属コード", "所属名"], "所属名"),
    (["社員番号", "氏名", "部署コード", "部署名"], "部署名"),
    (["氏名", "所属番号", "所属"], "所属"),
    (["氏名", "所属ID", "所属名称"], "所属名称"),
    (["氏名", "チームコード"], None),
])
def test_tp_bh15_08_team_skips_code_columns(headers, team):
    m = le.map_learner_columns(headers)
    assert m["team"] == team, m
    assert m["name"] == "氏名"


def test_tp_bh15_08b_import_uses_team_name(client):
    csv = "社員番号,氏名,所属コード,所属名\nE1,山田,T01,出荷1班\nE2,佐藤,T02,入荷班\n"
    r = client.post("/api/learning/learners/import",
                    files={"file": ("r.csv", csv.encode("utf-8"), "text/csv")})
    assert r.status_code == 200, r.text
    assert r.json()["mapping"]["team"] == "所属名"
    teams = {t["label"] for t in client.get("/api/learning/teams").json()}
    assert teams == {"出荷1班", "入荷班"}, teams


# --------------------------------------------------------------------------
# TP-BH15-09: 名簿 CSV に「メール配信」などの列があると、全員が「メールの形が正しくありません」
# --------------------------------------------------------------------------
@pytest.mark.parametrize("head", ["メール配信", "メール送信可否", "メール通知"])
def test_tp_bh15_09_mail_flag_column_is_not_email(client, head):
    csv = f"氏名,班,{head}\n山田,A班,可\n佐藤,B班,不可\n"
    r = client.post("/api/learning/learners/import",
                    files={"file": ("r.csv", csv.encode("utf-8"), "text/csv")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == 2 and body["skipped"] == [], body
    assert body["mapping"]["email"] is None


def test_tp_bh15_09b_email_column_without_at_is_dropped_with_note(client):
    csv = "氏名,班,メール\n山田,A班,あり\n佐藤,B班,なし\n"
    r = client.post("/api/learning/learners/import",
                    files={"file": ("r.csv", csv.encode("utf-8"), "text/csv")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == 2 and body["skipped"] == [], body
    assert body["mapping"]["email"] is None
    assert any("メール" in n and "空" in n for n in body["notes"]), body["notes"]


def test_tp_bh15_09c_real_email_column_kept():
    rows = [{"氏名": "山田", "メールアドレス": "y@x.jp"}, {"氏名": "佐藤", "メールアドレス": "sato"}]
    m, notes = le.check_email_column(rows, le.map_learner_columns(["氏名", "メールアドレス"]))
    assert m["email"] == "メールアドレス" and notes == []
    good, skipped = le.normalize_learner_rows(rows, m)
    assert [g["email"] for g in good] == ["y@x.jp"]
    assert skipped[0]["reason"] == "メールの形が正しくありません"


# --------------------------------------------------------------------------
# TP-BH15-10: 売上 CSV の「売上件数」を金額として取り込む
# --------------------------------------------------------------------------
@pytest.mark.parametrize("headers, amount", [
    (["日付", "売上件数", "売上金額（税込）"], "売上金額（税込）"),
    (["日付", "売上数量", "売上"], "売上"),
    (["日付", "売上個数", "売上高（円）"], "売上高（円）"),
    (["日付", "件数", "請求額"], "請求額"),
    (["日付", "売上件数"], None),
    (["日付", "売上（円）"], "売上（円）"),
])
def test_tp_bh15_10_revenue_amount_skips_count_headers(headers, amount):
    assert dash.map_revenue_columns(headers) == {"date": "日付", "amount": amount}


# --------------------------------------------------------------------------
# TP-BH15-11: 危険物区分の照合が大文字・小文字を区別し、「Flammable」がどの棚にも置けない
# --------------------------------------------------------------------------
def test_tp_bh15_11_flags_ignore_case():
    assert sl.parse_flags("Flammable, COLD") == sl.parse_flags("flammable,cold")


def test_tp_bh15_11b_slotting_places_mixed_case(client):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/locations",
                    json={"code": "A-01", "io_distance": 1, "storage_type": "piece",
                          "hazard_flags": "flammable"})
    assert r.status_code == 201, r.text
    assert _upload(client, cid, "出荷日,伝票番号,商品コード,数量,単位\n2026-10-01,S1,X1,5,PC\n").status_code == 201
    r = client.put(f"/api/ops/centers/{cid}/items",
                   json={"rows": [{"item_code": "X1", "hazard_flags": "Flammable"}]})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/ops/centers/{cid}/slotting", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [p["item_code"] for p in body["placements"]] == ["X1"], body["unplaced"]


def test_tp_bh15_11c_unplaced_reason():
    items = [sl.SlotItem(code="H1", name=None, frequency=5, volume=1, hazard=frozenset({"toxic"})),
             sl.SlotItem(code="N1", name=None, frequency=4, volume=1),
             sl.SlotItem(code="N2", name=None, frequency=3, volume=1)]
    locs = [sl.SlotLocation(id="1", code="A-01", io_distance=1, capacity=1)]
    out = sl.build_proposal(items, locs)
    reasons = {u["item_code"]: u["reason"] for u in out["unplaced"]}
    assert "区分" in reasons["H1"] and "toxic" in reasons["H1"]
    assert "足りません" in reasons["N2"]
