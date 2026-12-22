"""バグ報告 第13回（TP-BH13）の再現テスト。docs/TEST_PLAN.md §35。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目はすべて架空。
外部 API（Anthropic・Google）は呼ばない。画面側（01・02・03・08）は web/tests/bughunt_r13.test.mjs。
"""
from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import date, timedelta

import pytest
from sqlalchemy import event

from app.engines import forecast as fe
from app.engines import wms

from tests.helpers import _make_center

INF = float("inf")


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)


def _upload(client, cid, csv: str, *, name="s.csv"):
    r = client.post(
        f"/api/ops/centers/{cid}/wms-imports",
        files={"file": (name, csv.encode("utf-8"), "text/csv")},
    )
    assert r.status_code == 201, r.text
    return r.json()


def _act(client, cid, **vals) -> str:
    from app.db import Activity

    base = {"name": "作業", "code": "PICK-PIECE", "net_sec": 5.0, "std_sec": 6.0,
            "allowance_pct": 0.2, "material_cost_jpy": 0.0}
    base.update(vals)
    with client.SessionLocal() as db:
        a = Activity(center_id=uuid.UUID(cid), **base)
        db.add(a)
        db.commit()
        return str(a.id)


def _finite(obj) -> bool:
    try:
        json.dumps(obj, allow_nan=False)
        return True
    except ValueError:
        return False


@pytest.fixture()
def pg_like_nul(client):
    """psycopg2 と同じく、SQL の引数の文字に NUL があれば ValueError にする。"""
    def _check(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        seq = parameters if executemany else [parameters]
        for ps in seq:
            vals = ps.values() if isinstance(ps, dict) else (ps or ())
            for v in vals:
                if isinstance(v, str) and "\x00" in v:
                    raise ValueError("A string literal cannot contain NUL (0x00) characters.")

    event.listen(client.engine, "before_cursor_execute", _check)
    yield client
    event.remove(client.engine, "before_cursor_execute", _check)


# --------------------------------------------------------------------------
# TP-BH13-04: 要点のピーク人日（Python の :.1f）と人員計画の表（画面の toFixed(1)）が 0.1 ずれる
# --------------------------------------------------------------------------
def test_tp_bh13_04_peak_person_days_same_rounding_as_table():
    weeks = [date(2026, 7, 20) + timedelta(weeks=i) for i in range(20)]
    s = fe.ItemSeries(item_code="A1", item_name="A1", uom="PC", weeks=weeks,
                      qty=[12.0 + (i % 5) for i in range(20)])
    run = fe.run_forecast({"A1": s}, {"A1": fe.ItemParams(on_hand=100000)}, service_level=95)
    hours = [10.0] + [2.0] * 12
    run = replace(run, weekly_labor_hours=hours, weekly_person_days=[round(h / 8, 2) for h in hours])
    rep = fe.build_report(run, center_name="架空DC", client_name=None, service_level=95)
    peak = [h for h in rep["headline"] if "いちばん多いのは" in h]
    assert peak, rep["headline"]
    assert rep["labor_plan"][0]["person_days"] == 1.25
    # 表は toFixed(1) で「1.3」。要点も同じ「1.3 人日」
    assert "の週で 1.3 人日です" in peak[0], peak[0]


@pytest.mark.parametrize("v,shown", [(1.25, "1.3"), (2.25, "2.3"), (1.15, "1.1"), (0.05, "0.1"),
                                     (0.35, "0.3"), (12.95, "12.9"), (3.0, "3.0")])
def test_tp_bh13_04b_fixed1_matches_js_tofixed(v, shown):
    # 右辺は node の (v).toFixed(1) の結果（2進数の値そのものを、ちょうど半分なら切り上げ）
    assert fe._fixed1(v) == shown


# --------------------------------------------------------------------------
# TP-BH13-05: 壊れた標準時間（inf）の作業が1件あると、需要予測（一覧・詳細・レポート）が 500
# --------------------------------------------------------------------------
def _daily_csv(days=200, start=date(2026, 3, 1)) -> str:
    lines = ["伝票番号,出荷日,商品コード,商品名,数量,荷姿"]
    for i in range(days):
        d = start + timedelta(days=i)
        lines.append(f"D{i:04d},{d.strftime('%Y%m%d')},A,架空品,{5 + i % 7},バラ")
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("code", ["PICK-PIECE", "PACK"])
def test_tp_bh13_05_forecast_with_broken_std_is_200(client, code):
    cid = _make_center(client)
    _act(client, cid, name="壊れた作業", code=code, std_sec=INF)
    other = "PACK" if code == "PICK-PIECE" else "PICK-PIECE"
    _act(client, cid, name="正しい作業", code=other, std_sec=4.0)
    _upload(client, cid, _daily_csv())
    run = client.post(f"/api/forecast/centers/{cid}/run", json={})
    assert run.status_code == 200, run.text
    body = run.json()
    assert _finite(body)
    assert any(w.startswith("数値の異常：作業 ") and code in w and "標準時間が壊れた値" in w
               for w in body["warnings"]), body["warnings"]
    # 壊れた作業は外し、正しい作業の秒だけで必要人時を出す
    assert sum(body["weekly_labor_hours"]) > 0
    det = client.get(f"/api/forecast/centers/{cid}/items/A/detail")
    assert det.status_code == 200, det.text
    d = det.json()
    assert d["sec_per_unit"] == 4.0
    assert any(code in w for w in d["warnings"]), d["warnings"]
    rep = client.get(f"/api/forecast/centers/{cid}/report")
    assert rep.status_code == 200, rep.text
    assert any(code in w for w in rep.json()["warnings"])


def test_tp_bh13_05b_no_warning_when_std_is_finite(client):
    cid = _make_center(client)
    _act(client, cid, code="PICK-PIECE", std_sec=6.0)
    _act(client, cid, name="ほかの壊れた作業", code="OTHER", std_sec=INF)
    _upload(client, cid, _daily_csv())
    body = client.post(f"/api/forecast/centers/{cid}/run", json={}).json()
    # 予測で使わない作業（OTHER）は知らせない
    assert not any("標準時間が壊れた値" in w for w in body["warnings"]), body["warnings"]


# --------------------------------------------------------------------------
# TP-BH13-06: 保存済みの余裕率が inf の作業で、観測から標準時間を出すと 500・inf を保存
# --------------------------------------------------------------------------
@pytest.mark.parametrize("apply", [False, True])
def test_tp_bh13_06_observation_with_broken_saved_allowance(client, apply):
    from app.db import Activity

    cid = _make_center(client)
    aid = _act(client, cid, code="PICK-CASE", allowance_pct=INF, std_sec=12.0)
    r = client.post(f"/api/ops/activities/{aid}/observations",
                    json={"samples_sec": [10, 11, 12], "apply": apply})
    assert r.status_code == 200, r.text
    body = r.json()
    assert _finite(body)
    assert 0 <= body["allowance_pct"] <= 1.0
    assert body["std_sec"] > 0
    assert any("余裕率が壊れた値" in w for w in body["warnings"]), body["warnings"]
    with client.SessionLocal() as db:
        a = db.get(Activity, uuid.UUID(aid))
        assert a.std_sec == (body["std_sec"] if apply else 12.0)
        assert _finite([a.std_sec, a.allowance_pct]) == apply


def test_tp_bh13_06b_saved_finite_allowance_still_used(client):
    cid = _make_center(client)
    aid = _act(client, cid, code="PICK-CASE", allowance_pct=0.3)
    body = client.post(f"/api/ops/activities/{aid}/observations",
                       json={"samples_sec": [10, 10, 10], "apply": False}).json()
    assert body["allowance_pct"] == 0.3
    assert not any("余裕率が壊れた値" in w for w in body["warnings"])


# --------------------------------------------------------------------------
# TP-BH13-07: 受講者の社員番号の NUL（本番は 500・NUL だけの番号は「」で保存され2人目が 409）
# --------------------------------------------------------------------------
def test_tp_bh13_07_learner_code_nul_only_is_none(client):
    r1 = client.post("/api/learning/learners", json={"name": "山田", "code": "\u0000"})
    assert r1.status_code == 201, r1.text
    assert r1.json()["code"] is None
    r2 = client.post("/api/learning/learners", json={"name": "佐藤", "code": "\u0000"})
    assert r2.status_code == 201, r2.text
    assert r2.json()["code"] is None


def test_tp_bh13_07b_learner_nul_with_pg_like_check(pg_like_nul):
    client = pg_like_nul
    r = client.post("/api/learning/learners",
                    json={"name": "山田", "code": "E01\u0000", "team": "\u0000A班", "email": "a@x.example\u0000"})
    assert r.status_code == 201, r.text
    lr = r.json()
    assert (lr["code"], lr["team"], lr["email"]) == ("E01", "A班", "a@x.example")
    # 同じ番号（NUL を足しただけ）は使用済み
    dup = client.post("/api/learning/learners", json={"name": "佐藤", "code": "\u0000E01"})
    assert dup.status_code == 409, dup.text
    other = client.post("/api/learning/learners", json={"name": "鈴木", "code": "E02"}).json()
    p = client.patch(f"/api/learning/learners/{other['id']}", json={"code": "E01\u0000"})
    assert p.status_code == 409, p.text
    p = client.patch(f"/api/learning/learners/{other['id']}", json={"code": "E03\u0000", "team": "\u0000"})
    assert p.status_code == 200, p.text
    assert (p.json()["code"], p.json()["team"]) == ("E03", None)


# --------------------------------------------------------------------------
# TP-BH13-09: ABC 分析の「集計した期間」に 9999/12/31・1900/1/1 が出る
# --------------------------------------------------------------------------
def test_tp_bh13_09_abc_period_ignores_implausible_dates(client):
    cid = _make_center(client)
    csv = ("出荷日,商品コード,数量\n2026-10-01,A,5\n2026-10-02,B,3\n"
           "9999-12-31,A,1\n1900-01-01,B,1\n")
    _upload(client, cid, csv)
    r = client.get(f"/api/ops/centers/{cid}/abc")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["first_date"], body["last_date"]) == ("2026-10-01", "2026-10-02")
    assert any("ありえない日付" in w and "9999-12-31" in w for w in body["warnings"]), body
    ready = client.get(f"/api/ops/centers/{cid}/readiness").json()
    assert ready["ignored_ship_dates"] == 2


def test_tp_bh13_09b_abc_normal_dates_no_warning(client):
    cid = _make_center(client)
    _upload(client, cid, "出荷日,商品コード,数量\n2026-10-01,A,5\n2026-10-03,B,3\n")
    body = client.get(f"/api/ops/centers/{cid}/abc").json()
    assert (body["first_date"], body["last_date"]) == ("2026-10-01", "2026-10-03")
    assert body["warnings"] == []


# --------------------------------------------------------------------------
# TP-BH13-10: WMS の数量の長音「ー」・半角「ｰ」・全角ダッシュ「—」のマイナスが +5 になる
# --------------------------------------------------------------------------
@pytest.mark.parametrize("v", ["ー5", "ｰ5", "—5", "―5", "5ー", "5ｰ", "5—", "ー5個"])
def test_tp_bh13_10_long_vowel_minus(v):
    assert wms.parse_qty(v) == (-5.0, None)


@pytest.mark.parametrize("v,q", [("5ケース", 5.0), ("ケース5", 5.0), ("5ピース", 5.0), ("－5", -5.0),
                                 ("‐5", -5.0), ("5", 5.0)])
def test_tp_bh13_10b_units_with_long_vowel_unchanged(v, q):
    assert wms.parse_qty(v) == (q, None)


def test_tp_bh13_10c_range_with_long_vowel_is_unreadable():
    qty, reason = wms.parse_qty("1ー2")
    assert qty is None and "数字ではありません" in reason


# --------------------------------------------------------------------------
# TP-BH13-11: 壊れた標準時間の作業を見積に使うと、見当違いの 400（出荷数・保管・配送を確かめて）
# --------------------------------------------------------------------------
def test_tp_bh13_11_quote_names_broken_activity(client):
    cid = _make_center(client)
    _act(client, cid, code="PICK-PIECE", std_sec=INF)
    r = client.post(f"/api/ops/centers/{cid}/quotes",
                    json={"monthly_qty": 1000, "pack_mix": {"piece": 1.0}})
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert "PICK-PIECE" in detail and "標準時間" in detail and "［編集］" in detail, detail
    assert "出荷数・保管・配送" not in detail


def test_tp_bh13_11b_quote_ok_when_broken_activity_unused(client):
    cid = _make_center(client)
    _act(client, cid, code="PICK-PIECE", std_sec=6.0)
    _act(client, cid, name="使わない壊れた作業", code="PICK-PALLET", std_sec=INF)
    r = client.post(f"/api/ops/centers/{cid}/quotes",
                    json={"monthly_qty": 1000, "pack_mix": {"piece": 1.0}})
    assert r.status_code == 201, r.text
