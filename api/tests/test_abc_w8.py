"""W8: 段3 ABC 分析のセンター横断化のテスト。設計書 §10。"""
from __future__ import annotations

import pytest

from app.engines import wms as wms_engine

from tests.helpers import _make_center


def _rec(code, qty, date="2026-07-01", name=None):
    return {"item_code": code, "item_name": name or f"品{code}", "qty": qty, "ship_date": date}


# --------------------------------------------------------------------------
# engine
# --------------------------------------------------------------------------
def test_lines_basis_ranks_frequent_items_higher():
    # X は1行で大量（まとめ買い）、Y・Z は少量を何度も。
    recs = [_rec("X", 1000)] + [_rec("Y", 5) for _ in range(6)] + [_rec("Z", 2) for _ in range(3)]
    by_qty = wms_engine.compute_abc_center(recs, basis="qty")
    by_lines = wms_engine.compute_abc_center(recs, basis="lines")
    assert [r["item_code"] for r in by_qty["rows"]] == ["X", "Y", "Z"]
    assert [r["item_code"] for r in by_lines["rows"]] == ["Y", "Z", "X"]
    x_lines = next(r for r in by_lines["rows"] if r["item_code"] == "X")
    assert x_lines["lines"] == 1 and x_lines["rank"] == "C" and x_lines["rank_qty"] == "A"
    assert x_lines["rank_lines"] == "C"
    assert by_lines["total_lines"] == 10 and by_lines["total_qty"] == 1036
    # 数量 A・回数 C の「まとめ買い品」が 3×3 表に入る
    assert by_lines["cross"]["A"]["C"] == 1


def test_ties_sorted_by_code_and_first_item_is_always_a():
    recs = [_rec("B2", 10), _rec("A1", 10), _rec("C3", 10)]
    out = wms_engine.compute_abc_center(recs)
    assert [r["item_code"] for r in out["rows"]] == ["A1", "B2", "C3"]
    assert [r["rank"] for r in out["rows"]] == ["A", "A", "C"]   # 累積 1/3・2/3（≤70%）・1
    # 1品目で 70% を超えても先頭は A（取りこぼし防止）
    big = wms_engine.compute_abc_center([_rec("P", 95), _rec("Q", 5)])
    assert [r["rank"] for r in big["rows"]] == ["A", "C"]


def test_boundary_70_percent_is_a():
    out = wms_engine.compute_abc_center([_rec("A", 70), _rec("B", 20), _rec("C", 10)])
    assert [r["rank"] for r in out["rows"]] == ["A", "B", "C"]
    assert [r["cum_share"] for r in out["rows"]] == [0.7, 0.9, 1.0]


def test_single_item_is_a_and_pareto_ends_at_one():
    out = wms_engine.compute_abc_center([_rec("ONLY", 3), _rec("ONLY", 4)], basis="lines")
    assert out["item_count"] == 1
    row = out["rows"][0]
    assert row["rank"] == "A" and row["lines"] == 2 and row["qty"] == 7 and row["cum_share"] == 1.0
    assert out["pareto"][0] == {"x": 0.0, "y": 0.0} and out["pareto"][-1] == {"x": 1.0, "y": 1.0}


def test_all_zero_is_all_c():
    out = wms_engine.compute_abc_center([_rec("A", 0), _rec("B", 0)])
    assert [r["rank"] for r in out["rows"]] == ["C", "C"]
    assert all(r["share"] == 0 and r["lines"] == 0 for r in out["rows"])
    assert out["pareto"] == []
    assert {s["rank"]: s["items"] for s in out["summary"]} == {"A": 0, "B": 0, "C": 2}


def test_cross_sums_to_item_count_and_summary():
    recs = [_rec(f"I{i:02d}", (i % 7) + 1) for i in range(40)] + [_rec("I03", 9) for _ in range(5)]
    for basis in ("qty", "lines"):
        out = wms_engine.compute_abc_center(recs, basis=basis)
        assert sum(sum(v.values()) for v in out["cross"].values()) == out["item_count"] == 40
        assert sum(s["items"] for s in out["summary"]) == 40
        assert abs(sum(s["share"] for s in out["summary"]) - 1.0) < 1e-3
        assert out["pareto"][-1] == {"x": 1.0, "y": 1.0}
        ys = [p["y"] for p in out["pareto"]]
        assert ys == sorted(ys)


def test_top_limits_rows_only_and_pareto_thinned():
    recs = [_rec(f"K{i:04d}", i + 1) for i in range(500)]
    out = wms_engine.compute_abc_center(recs, top=10)
    assert len(out["rows"]) == 10 and out["item_count"] == 500
    assert sum(s["items"] for s in out["summary"]) == 500
    assert len(out["pareto"]) <= 202 and out["pareto"][-1] == {"x": 1.0, "y": 1.0}


def test_missing_code_and_bad_args():
    out = wms_engine.compute_abc_center([{"item_code": None, "qty": 2}, {"item_code": " ", "qty": 1}])
    # 商品コードが空の行は構成比に入れず、件数で返す（TP-BH16-03。棚最適化・需要予測と同じ母数）
    assert out["rows"] == [] and out["no_code_lines"] == 2 and out["no_code_qty"] == 3
    assert wms_engine.compute_abc_center([])["rows"] == []
    with pytest.raises(ValueError):
        wms_engine.compute_abc_center([], basis="amount")
    with pytest.raises(ValueError):
        wms_engine.compute_abc_center([], a_cut=0.9, b_cut=0.7)


def test_legacy_compute_abc_unchanged():
    rows = wms_engine.compute_abc([_rec("P", 95), _rec("Q", 5)])
    # 取込ごとの表もセンター全体と同じ規則（先頭は必ず A。TP-BH12-01 で ["C", "C"] から変更）
    assert [r["rank"] for r in rows] == ["A", "C"]
    assert set(rows[0]) == {"item_code", "item_name", "qty", "share", "cum_share", "rank"}


# --------------------------------------------------------------------------
# api
# --------------------------------------------------------------------------
_WMS1 = (
    "伝票番号,出荷日,商品コード,商品名,数量,荷姿\n"
    "D001,20260701,J1,お茶,100,ケース\n"
    "D002,20260702,J2,水,5,バラ\n"
    "D003,20260702,J2,水,5,バラ\n"
    "D004,20260703,J2,水,5,バラ\n"
).encode("utf-8")
_WMS2 = (
    "伝票番号,出荷日,商品コード,商品名,数量,荷姿\n"
    "E001,20260801,J3,菓子,8,バラ\n"
    "E002,20260802,J1,お茶,10,ケース\n"
).encode("utf-8")


def _setup(client):
    cid = _make_center(client)
    url = f"/api/ops/centers/{cid}/wms-imports"
    for name, data in (("a.csv", _WMS1), ("b.csv", _WMS2)):
        r = client.post(url, files={"file": (name, data, "text/csv")})
        assert r.status_code == 201, r.text
    return cid


def test_center_abc_spans_all_imports(client):
    cid = _setup(client)
    r = client.get(f"/api/ops/centers/{cid}/abc")
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["basis"] == "qty" and b["item_count"] == 3
    assert b["total_qty"] == 133 and b["total_lines"] == 6
    assert [x["item_code"] for x in b["rows"]] == ["J1", "J2", "J3"]
    j1 = b["rows"][0]
    assert j1["qty"] == 110 and j1["lines"] == 2 and j1["rank"] == "A"
    assert (b["first_date"], b["last_date"]) == ("2026-07-01", "2026-08-02")
    assert b["date_from"] is None and b["excluded_duplicate_imports"] == 0
    lines = client.get(f"/api/ops/centers/{cid}/abc", params={"basis": "lines"}).json()
    assert [x["item_code"] for x in lines["rows"]] == ["J2", "J1", "J3"]
    assert lines["rows"][0]["rank"] == "A" and lines["rows"][0]["rank_qty"] == "C"
    assert lines["cross"]["C"]["A"] == 1   # 数量は少ないが回数の多い品


def test_center_abc_period_filter(client):
    cid = _setup(client)
    url = f"/api/ops/centers/{cid}/abc"
    july = client.get(url, params={"date_from": "2026-07-01", "date_to": "2026-07-31"}).json()
    assert july["item_count"] == 2 and july["total_qty"] == 115
    assert (july["date_from"], july["date_to"]) == ("2026-07-01", "2026-07-31")
    aug = client.get(url, params={"date_from": "2026-08-02"}).json()
    assert [x["item_code"] for x in aug["rows"]] == ["J1"] and aug["total_qty"] == 10
    top = client.get(url, params={"top": 1}).json()
    assert len(top["rows"]) == 1 and top["item_count"] == 3


def test_center_abc_excludes_duplicate_imports(client):
    cid = _setup(client)
    r = client.post(f"/api/ops/centers/{cid}/wms-imports?allow_duplicate=true",
                    files={"file": ("a2.csv", _WMS1, "text/csv")})
    assert r.status_code == 201 and r.json()["is_duplicate"] is True
    b = client.get(f"/api/ops/centers/{cid}/abc").json()
    assert b["total_qty"] == 133 and b["total_lines"] == 6
    assert b["excluded_duplicate_imports"] == 1


def test_center_abc_empty_and_errors(client):
    cid = _make_center(client)
    url = f"/api/ops/centers/{cid}/abc"
    empty = client.get(url)
    assert empty.status_code == 200
    e = empty.json()
    assert e["rows"] == [] and e["item_count"] == 0 and e["pareto"] == []
    assert e["first_date"] is None
    assert client.get("/api/ops/centers/00000000-0000-0000-0000-000000000000/abc").status_code == 404
    for params, status in (
        ({"date_from": "2026/07/01"}, 400),
        ({"date_from": "2026-08-01", "date_to": "2026-07-01"}, 400),
        ({"basis": "amount"}, 422),
        ({"top": 0}, 422),
        ({"top": 5001}, 422),
    ):
        r = client.get(url, params=params)
        assert r.status_code == status, (params, r.text)
        if status == 400:
            assert r.json()["detail"]
