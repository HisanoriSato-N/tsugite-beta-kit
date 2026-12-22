"""バグ報告 第12回（TP-BH12）の再現テスト。docs/TEST_PLAN.md §34。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目はすべて架空。
外部 API（Anthropic・Google）は呼ばない。画面側（02・05・06）は web/tests/bughunt_r12.test.mjs。
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import event

from app.engines import forecast as fe
from app.engines import learning as le
from app.engines import wms

from tests.helpers import _make_center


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
# TP-BH12-01: WMS 取込の「出荷ABC分析」が古い規則（先頭 A の保証なし）のまま
# （第12回の報告1と報告4は同じ不具合。1件として扱う）
# --------------------------------------------------------------------------
def _recs(pairs):
    return [{"item_code": c, "item_name": None, "qty": q} for c, q in pairs]


def test_tp_bh12_01_import_abc_top_item_is_a():
    recs = _recs([("A", 80), ("B", 15), ("C", 5)])
    rows = wms.compute_abc(recs)
    assert [(r["item_code"], r["rank"]) for r in rows] == [("A", "A"), ("B", "C"), ("C", "C")]
    # センター全体の ABC（compute_abc_center）と同じ順位
    center = wms.compute_abc_center(recs)["rows"]
    assert [(r["item_code"], r["rank"]) for r in rows] == [(r["item_code"], r["rank"]) for r in center]
    # 1品目だけでも A
    assert wms.compute_abc(_recs([("X", 3)]))[0]["rank"] == "A"
    # 返す項目は従来どおり
    assert set(rows[0]) == {"item_code", "item_name", "qty", "share", "cum_share", "rank"}


def test_tp_bh12_01b_import_abc_same_rules_as_center():
    # 同じ数量はコード順（読んだ順ではない）
    rows = wms.compute_abc(_recs([("Z", 10), ("M", 10), ("A", 10)]))
    assert [r["item_code"] for r in rows] == ["A", "M", "Z"]
    # 浮動小数の誤差の余裕（0.7 ちょうどは A）
    rows = wms.compute_abc(_recs([("P", 0.7), ("Q", 0.2), ("R", 0.1)]))
    assert [r["rank"] for r in rows] == ["A", "B", "C"]
    # マイナスの品目は0として数える（構成比が 0〜100% を外れない）
    rows = wms.compute_abc(_recs([("P", 90), ("N", -30), ("Q", 10)]))
    by = {r["item_code"]: r for r in rows}
    assert by["P"]["share"] == 0.9 and by["N"]["share"] == 0.0
    assert max(r["cum_share"] for r in rows) == 1.0
    assert by["N"]["qty"] == -30.0
    # 品目コードの空は数えない（センター全体・棚最適化・需要予測と同じ。TP-BH16-03）
    rows = wms.compute_abc([{"item_code": None, "qty": 2}, {"item_code": " ", "qty": 1}])
    assert rows == []


def test_tp_bh12_01c_import_screen_matches_abc_screen(client):
    cid = _make_center(client)
    csv = ("伝票番号,出荷日,商品コード,商品名,数量,荷姿\n"
           "D1,20260701,A,商品A,80,バラ\n"
           "D2,20260701,B,商品B,15,バラ\n"
           "D3,20260701,C,商品C,5,バラ\n")
    body = _upload(client, cid, csv)
    imp = {r["item_code"]: r["rank"] for r in body["abc"]}
    assert imp == {"A": "A", "B": "C", "C": "C"}
    center = {r["item_code"]: r["rank"] for r in client.get(f"/api/ops/centers/{cid}/abc").json()["rows"]}
    assert imp == center


# --------------------------------------------------------------------------
# TP-BH12-03: 標準時間を直接入れた作業で強度・余裕率を変えると、標準時間が 0 秒になる
# --------------------------------------------------------------------------
def test_tp_bh12_03_strain_change_keeps_direct_std(client):
    cid = _make_center(client)
    a = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"code": "PACK", "name": "梱包", "uom": "個", "std_sec": 30}).json()
    assert (a["net_sec"], a["allowance_pct"], a["std_sec"]) == (0.0, 0.2, 30.0)
    # 画面と同じ形: 強度だけ変える（allowance_pct は送らない）
    p = client.patch(f"/api/ops/activities/{a['id']}", json={"name": "梱包", "strain": "heavy"})
    assert p.status_code == 200, p.text
    j = p.json()
    assert j["allowance_pct"] == pytest.approx(0.28)
    # 正味時間が分からないので、余裕率の比で直す: 30 ÷ 1.2 × 1.28 = 32
    assert j["std_sec"] == pytest.approx(32.0)


def test_tp_bh12_03b_allowance_change_keeps_direct_std(client):
    cid = _make_center(client)
    a = client.post(f"/api/ops/centers/{cid}/activities",
                    json={"code": "WRAP", "name": "包装", "uom": "個", "std_sec": 30}).json()
    p = client.patch(f"/api/ops/activities/{a['id']}", json={"allowance_pct": 0.5})
    assert p.status_code == 200, p.text
    assert p.json()["std_sec"] == pytest.approx(37.5)        # 30 ÷ 1.2 × 1.5
    # 余裕率を0にしても0秒にはならない
    p = client.patch(f"/api/ops/activities/{a['id']}", json={"allowance_pct": 0})
    assert p.json()["std_sec"] == pytest.approx(25.0)        # 37.5 ÷ 1.5
    # 正味時間を入れたら、従来どおり正味 ×（1＋余裕率）で出し直す
    p = client.patch(f"/api/ops/activities/{a['id']}", json={"net_sec": 10, "allowance_pct": 0.2})
    assert p.json()["std_sec"] == pytest.approx(12.0)
    # 正味時間のある作業で強度を変えたら、正味 ×（1＋新しい余裕率）
    p = client.patch(f"/api/ops/activities/{a['id']}", json={"strain": "heavy"})
    assert p.json()["std_sec"] == pytest.approx(12.8)


# --------------------------------------------------------------------------
# TP-BH12-07: 品目マスタの一括登録で、商品コードの NUL が 500・空のコードになる
# --------------------------------------------------------------------------
def _items(client, cid):
    return {r["item_code"]: r for r in client.get(f"/api/ops/centers/{cid}/items").json()}


def test_tp_bh12_07_item_code_nul_updates_existing(client):
    cid = _make_center(client)
    r = client.put(f"/api/ops/centers/{cid}/items", json={"rows": [{"item_code": "B", "unit_volume": 1}]})
    assert r.status_code == 200, r.text
    r = client.put(f"/api/ops/centers/{cid}/items", json={"rows": [{"item_code": "B\u0000", "unit_volume": 3}]})
    assert r.status_code == 200, r.text
    items = _items(client, cid)
    assert list(items) == ["B"] and items["B"]["unit_volume"] == 3


def test_tp_bh12_07b_item_code_nul_duplicate_and_empty(client):
    cid = _make_center(client)
    r = client.put(f"/api/ops/centers/{cid}/items",
                   json={"rows": [{"item_code": "A"}, {"item_code": "A\u0000"}]})
    assert r.status_code == 400, r.text
    assert "同じ商品コード" in r.json()["detail"]
    for bad in ("\u0000", " \u0000\t", "\u0001"):
        r = client.put(f"/api/ops/centers/{cid}/items", json={"rows": [{"item_code": bad}]})
        assert r.status_code == 422, (bad, r.text)
    assert _items(client, cid) == {}


def test_tp_bh12_07c_item_code_nul_on_postgres_like(pg_like_nul):
    c = pg_like_nul
    cid = _make_center(c)
    r = c.put(f"/api/ops/centers/{cid}/items", json={"rows": [{"item_code": "K\u00001", "unit_volume": 2}]})
    assert r.status_code == 200, r.text
    assert "K1" in _items(c, cid)
    assert c.delete(f"/api/ops/centers/{cid}/items/K1%00").status_code == 204
    assert "K1" not in _items(c, cid)


# --------------------------------------------------------------------------
# TP-BH12-08: 需要予測の品目設定で、コード末尾の %00 が 500
# --------------------------------------------------------------------------
def test_tp_bh12_08_forecast_item_code_nul(client):
    cid = _make_center(client)
    r = client.put(f"/api/forecast/centers/{cid}/items/A1", json={"on_hand": 5})
    assert r.status_code == 200, r.text
    r = client.put(f"/api/forecast/centers/{cid}/items/A1%00", json={"on_hand": 9})
    assert r.status_code == 200, r.text
    assert r.json()["item_code"] == "A1"
    from app.db import ForecastItemParams

    with client.SessionLocal() as db:
        rows = db.query(ForecastItemParams).all()
        assert [(x.item_code, x.on_hand) for x in rows] == [("A1", 9)]
    r = client.put(f"/api/forecast/centers/{cid}/items/%00", json={"on_hand": 1})
    assert r.status_code == 400, r.text


def test_tp_bh12_08b_forecast_item_code_nul_on_postgres_like(pg_like_nul):
    c = pg_like_nul
    cid = _make_center(c)
    r = c.put(f"/api/forecast/centers/{cid}/items/A1%00", json={"on_hand": 4})
    assert r.status_code == 200, r.text
    assert c.delete(f"/api/forecast/centers/{cid}/items/A1%00").status_code == 204


# --------------------------------------------------------------------------
# TP-BH12-09: CSV 取込（名簿・在庫・売上・品目マスタ）にファイルの大きさの上限がない
# --------------------------------------------------------------------------
@pytest.fixture()
def no_parse(monkeypatch):
    """上限を超えたファイルは中身を読まない（parse_delimited を呼んだら失敗）。"""
    def _boom(*_a, **_k):
        raise AssertionError("大きすぎるファイルを解釈しようとした")

    monkeypatch.setattr(wms, "parse_delimited", _boom)


def test_tp_bh12_09_upload_size_limits(client, monkeypatch):
    from app.routers import ops_shared

    cid = _make_center(client)
    monkeypatch.setattr(ops_shared, "UPLOAD_CHUNK_BYTES", 64)
    big = ("氏名,班\n" + "山田,A\n" * 200).encode("utf-8")
    for name, limit_attr in [
        (f"/api/learning/learners/import", "LEARNER_CSV_MAX_BYTES"),
        (f"/api/forecast/centers/{cid}/inventory", "INVENTORY_CSV_MAX_BYTES"),
        (f"/api/ops/centers/{cid}/revenue/upload", "REVENUE_CSV_MAX_BYTES"),
        (f"/api/ops/centers/{cid}/items/upload", "ITEM_CSV_MAX_BYTES"),
    ]:
        monkeypatch.setattr(ops_shared, limit_attr, 1000)
        r = client.post(name, files={"file": ("x.csv", big, "text/csv")})
        assert r.status_code == 413, (name, r.status_code, r.text)
        assert "ファイルが大きすぎます" in r.json()["detail"]


def test_tp_bh12_09b_upload_over_limit_is_not_parsed(client, monkeypatch, no_parse):
    from app.routers import ops_shared

    monkeypatch.setattr(ops_shared, "LEARNER_CSV_MAX_BYTES", 100)
    r = client.post("/api/learning/learners/import",
                    files={"file": ("x.csv", b"a" * 101, "text/csv")})
    assert r.status_code == 413, r.text


def test_tp_bh12_09c_upload_within_limit_ok(client):
    from app.routers import ops_shared

    # 既定の上限は、行数の上限ぶんの普通のファイルが入る大きさ
    assert ops_shared.LEARNER_CSV_MAX_BYTES >= 5000 * 200
    assert ops_shared.ITEM_CSV_MAX_BYTES >= 5000 * 200
    assert ops_shared.REVENUE_CSV_MAX_BYTES >= 100_000 * 40
    assert ops_shared.INVENTORY_CSV_MAX_BYTES >= 200_000 * 40
    r = client.post("/api/learning/learners/import",
                    files={"file": ("x.csv", "氏名,班\n山田,A\n".encode("utf-8"), "text/csv")})
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 1


# --------------------------------------------------------------------------
# TP-BH12-10: メールの形で飛ばした行の社員番号が「使用済み」になり、正しい行まで飛ばされる
# --------------------------------------------------------------------------
def test_tp_bh12_10_skipped_row_code_not_reserved():
    rows = [
        {"氏名": "山田", "班": "A", "社員番号": "001", "メール": "yamada"},
        {"氏名": "山田", "班": "A", "社員番号": "001", "メール": "yamada@x.jp"},
    ]
    mapping = le.map_learner_columns(list(rows[0]))
    good, skipped = le.normalize_learner_rows(rows, mapping)
    assert [(g["code"], g["email"]) for g in good] == [("001", "yamada@x.jp")]
    assert skipped == [{"row": 2, "reason": "メールの形が正しくありません"}]
    # 取り込んだ行のあとの同じ番号は、従来どおり重複として飛ばす
    good, skipped = le.normalize_learner_rows(rows[1:] + rows[1:], mapping)
    assert len(good) == 1 and "重複" in skipped[0]["reason"]


# --------------------------------------------------------------------------
# TP-BH12-11: WMS の数量で、末尾マイナス「5-」と括弧「(5)」が +5 として読まれる
# --------------------------------------------------------------------------
@pytest.mark.parametrize("raw, qty", [
    ("5-", -5.0), ("(5)", -5.0), ("5 -", -5.0), ("1,200-", -1200.0), ("(1,200)", -1200.0),
    ("5−", -5.0), ("12.5-", -12.5), ("（5）", -5.0), ("5-個", -5.0), ("(5)個", -5.0),
    ("5", 5.0), ("-5", -5.0), ("▲5", -5.0),
])
def test_tp_bh12_11_trailing_minus_and_parens(raw, qty):
    assert wms.parse_qty(raw) == (qty, None)


@pytest.mark.parametrize("raw", ["1-2", "(5", "5)", "(5)-", "5+", "5--"])
def test_tp_bh12_11b_ambiguous_minus_is_unreadable(raw):
    q, reason = wms.parse_qty(raw)
    assert q is None and reason, (raw, q)


def test_tp_bh12_11c_import_reports_unreadable_and_negative(client):
    cid = _make_center(client)
    csv = ("伝票番号,出荷日,商品コード,商品名,数量,荷姿\n"
           "D1,20260701,A1,お茶,10,バラ\n"
           "D2,20260701,A1,お茶,4-,バラ\n"
           "D3,20260701,A1,お茶,(1),バラ\n"
           "D4,20260701,A1,お茶,(2,バラ\n")
    body = _upload(client, cid, csv)
    row = next(r for r in body["abc"] if r["item_code"] == "A1")
    assert row["qty"] == 5.0                      # 10 − 4 − 1（以前は 15 + 2 で 17）
    assert [x["line"] for x in body["skipped"]] == [5]


# --------------------------------------------------------------------------
# TP-BH12-12: 検証期間の実績の合計がマイナスだと WAPE がマイナスになり、外れた手法が選ばれる
# --------------------------------------------------------------------------
def _neg_series():
    weeks = [date(2025, 10, 6) + timedelta(weeks=i) for i in range(40)]
    qty = [-50.0 if i % 3 == 0 else 10.0 for i in range(40)]
    return fe.ItemSeries("A1", None, "PC", weeks, qty)


def test_tp_bh12_12_negative_actuals_no_negative_wape():
    it = fe.forecast_item(_neg_series())
    assert it.wape is None and it.fva is None
    assert all(b["wape"] is None for b in it.backtest)
    assert fe.WARN_NEGATIVE_ACTUALS in it.warnings
    # 手法は誤差の絶対量の小さい順に選ぶ。直す前は誤差の大きい ma8（WAPE −203%）が
    # 「いちばん当たる」として選ばれていた（sba の誤差のほうが小さい）
    assert it.method == "sba"
    assert [b["method"] for b in it.backtest][:2] == ["sba", "ma8"]


def test_tp_bh12_12b_negative_actuals_api(client):
    cid = _make_center(client)
    lines = ["伝票番号,出荷日,商品コード,商品名,数量,荷姿"]
    start = date(2025, 10, 6)
    for i in range(40):
        q = -50 if i % 3 == 0 else 10
        lines.append(f"D{i:03d},{(start + timedelta(weeks=i)).strftime('%Y%m%d')},A1,返品の多い品,{q},バラ")
    _upload(client, cid, "\n".join(lines) + "\n")
    r = client.get(f"/api/forecast/centers/{cid}/items/A1/detail")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["wape"] is None
    assert all(b["wape"] is None and b["bias"] is None for b in d["backtest"])
    run = client.post(f"/api/forecast/centers/{cid}/run", json={})
    assert run.status_code == 200, run.text
    assert run.json().get("weighted_wape") is None or run.json()["weighted_wape"] >= 0


def test_tp_bh12_12c_positive_actuals_unchanged():
    weeks = [date(2025, 10, 6) + timedelta(weeks=i) for i in range(40)]
    it = fe.forecast_item(fe.ItemSeries("P", None, "PC", weeks, [10.0 + (i % 4) for i in range(40)]))
    assert it.wape is not None and it.wape >= 0
    assert all(b["wape"] is not None for b in it.backtest)
    assert fe.WARN_NEGATIVE_ACTUALS not in it.warnings
