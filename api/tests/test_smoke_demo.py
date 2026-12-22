"""E2E スモークテスト（W11・設計書 §13）。

サンプル投入 → 全 ops 機能を TestClient で順に呼び、各段で「200/201 であること」と
「中身が空でないこと」を確かめる。外部 API は呼ばない（``_HAVE_ANTHROPIC=False``・
``GOOGLE_MAPS_API_KEY`` 未設定で ``distance_source="haversine"``）。

- ``test_smoke_demo_seed_through_ops``（W1〜）: 段1を ``POST /api/ops/demo-seed`` にした本線。
  以降の項目（W2〜W9）は実装コミットごとにここへ段を足す（未実装の段は書かない）。
- ``test_smoke_sample_through_all_ops_features``（W11）: 公開 API だけで小さな架空センターを
  組み立てる版。行数・外れ日を手で決められるので、細かい値の確認用に残す。
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import text

from tests.helpers import _make_manual_with_timed_steps, _put_quiz
from tests.test_cascade import _counts

# 架空のサンプル（数値はすべて架空）。品目・棚・店舗は小さく保ち、数秒で回るようにする。
_ITEMS = [
    # code, name, 1日の基準数量, 荷姿, ラッピング
    ("A-101", "缶コーヒー", 120, "ケース", False),
    ("C-310", "ミネラルウォーター", 90, "ケース", False),
    ("D-402", "ギフトセット", 30, "ケース", True),
    ("E-515", "ティッシュ", 40, "ケース", False),
    ("F-620", "文具セット", 6, "バラ", False),
    ("I-951", "ペットシーツ", 8, "パレット", False),
]
_STORES = ["S1", "S2", "S3"]
# 現配置はわざと非効率（多い A-101・C-310 を遠い棚に、少ない F-620 を近い棚に置く）
_CURRENT_LOC = {
    "A-101": "B-04", "C-310": "B-03", "D-402": "A-03",
    "E-515": "A-04", "F-620": "A-01", "I-951": "A-02",
}
_LOCATIONS = [  # code, x, y, storage_type
    ("A-01", 60, 360, "case"), ("A-02", 80, 360, "case"),
    ("A-03", 100, 360, "case"), ("A-04", 120, 360, "case"),
    ("B-01", 200, 200, "case"), ("B-02", 220, 200, "case"),
    ("B-03", 240, 200, "case"), ("B-04", 260, 200, "case"),
]
_IO = (40, 380)
_START = date(2026, 7, 13)   # 月曜
_WEEKDAYS = 10               # 2週ぶんの平日
_LOW_REVENUE_DAY = 6         # この日だけ売上を 55% に落とす（原価率が上に外れる日）


def _business_days() -> list[date]:
    days, d = [], _START
    while len(days) < _WEEKDAYS:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def _sample_wms_csv() -> bytes:
    """決定論的な出荷明細 CSV（日付×店舗で伝票を束ねる）。"""
    lines = ["伝票番号,出荷日,店舗,商品コード,商品名,数量,荷姿,ロケーション,備考"]
    for d in _business_days():
        ymd = d.strftime("%Y%m%d")
        for si, store in enumerate(_STORES):
            for code, name, base, uom, wrap in _ITEMS:
                qty = max(1, round(base / len(_STORES)) + si)
                note = "ラッピング" if wrap else ""
                lines.append(
                    f"S{ymd}-{store},{ymd},{store},{code},{name},{qty},{uom},"
                    f"{_CURRENT_LOC[code]},{note}"
                )
    return ("\n".join(lines) + "\n").encode("utf-8")


def _seed_sample_center(client) -> tuple[str, dict[str, str]]:
    """サンプルセンター1件（費目・作業・棚・フロア・出荷・売上）を公開 API で作る。"""
    r = client.post("/api/ops/centers",
                    json={"name": "サンプル物流センター（架空）", "hourly_rate_jpy": 1200})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    for kind, name, amt in [
        ("labor", "人件費", 3_600_000), ("space", "地代家賃", 900_000),
        ("equipment", "フォークリフト", 250_000), ("material", "梱包資材", 120_000),
        ("overhead", "本社管理費", 400_000),
    ]:
        r = client.post(f"/api/ops/centers/{cid}/cost-pools",
                        json={"kind": kind, "name": name, "amount_jpy": amt})
        assert r.status_code == 201, r.text
    act_ids: dict[str, str] = {}
    for code, name, net, strain in [
        ("PICK-PALLET", "パレットピッキング", 90, "heavy"),
        ("PICK-CASE", "ケースピッキング", 20, "normal"),
        ("PICK-PIECE", "バラピッキング", 8, "light"),
        ("SPLIT", "小分け", 15, "normal"), ("WRAP", "ラッピング", 45, "light"),
        ("INSERT", "封入", 6, "light"), ("INSPECT", "検品", 5, "light"),
        ("PACK", "梱包", 30, "normal"),
    ]:
        r = client.post(f"/api/ops/centers/{cid}/activities",
                        json={"code": code, "name": name, "net_sec": net, "strain": strain})
        assert r.status_code == 201, r.text
        assert r.json()["std_sec"] > net
        act_ids[code] = r.json()["id"]
    loc_ids: dict[str, str] = {}
    for code, _x, _y, st in _LOCATIONS:
        r = client.post(f"/api/ops/centers/{cid}/locations",
                        json={"code": code, "storage_type": st, "capacity": 1})
        assert r.status_code == 201, r.text
        loc_ids[code] = r.json()["id"]
    r = client.put(f"/api/ops/centers/{cid}/floor", json={
        "io_x": _IO[0], "io_y": _IO[1],
        "locations": [{"id": loc_ids[c], "x": x, "y": y} for c, x, y, _ in _LOCATIONS],
    })
    assert r.status_code == 200, r.text
    r = client.post(f"/api/ops/centers/{cid}/wms-imports",
                    files={"file": ("sample.csv", _sample_wms_csv(), "text/csv")})
    assert r.status_code == 201, r.text
    return cid, {"act": act_ids, "loc": loc_ids, "import_id": r.json()["id"]}


def test_smoke_sample_through_all_ops_features(client, monkeypatch):
    import app.routers.ops as ops_router
    from app import config

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)
    monkeypatch.setattr(config.settings, "GOOGLE_MAPS_API_KEY", None, raising=False)
    monkeypatch.setattr(ops_router.settings, "GOOGLE_MAPS_API_KEY", None, raising=False)

    # 1. サンプル投入（W1 までは公開 API で組み立てる）
    cid, ids = _seed_sample_center(client)
    assert any(c["id"] == cid for c in client.get("/api/ops/centers").json())
    assert client.get(f"/api/ops/centers/{cid}").json()["name"].endswith("（架空）")

    # 2. 取込の中身（行数・対応づけ・作業量・ABC）
    imp = client.get(f"/api/ops/wms-imports/{ids['import_id']}")
    assert imp.status_code == 200, imp.text
    imp = imp.json()
    expected_rows = _WEEKDAYS * len(_STORES) * len(_ITEMS)
    assert imp["row_count"] == expected_rows
    assert imp["mapped_by"] == "heuristic"
    assert imp["mapping"]["location_code"] == "ロケーション"
    assert imp["summary"]["total_sec"] > 0
    assert imp["summary"]["missing_codes"] == []
    assert imp["abc"] and imp["abc"][0]["item_code"] == "A-101"
    assert len(client.get(f"/api/ops/centers/{cid}/wms-imports").json()) == 1

    # 3. 標準時間マスタ（一覧・更新・マニュアルから作成）
    acts = client.get(f"/api/ops/centers/{cid}/activities").json()
    assert len(acts) == 8
    r = client.patch(f"/api/ops/activities/{ids['act']['INSPECT']}", json={"net_sec": 6})
    assert r.status_code == 200 and r.json()["std_sec"] > 6
    manual_id = _make_manual_with_timed_steps(client)
    r = client.post(f"/api/ops/centers/{cid}/activities/from-manual/{manual_id}")
    assert r.status_code == 201, r.text
    assert r.json()["source_manual_id"] == str(manual_id)

    # 4. 費目と時間単価（フルコスト）
    pools = client.get(f"/api/ops/centers/{cid}/cost-pools").json()
    assert len(pools) == 5
    rate = client.get(f"/api/ops/centers/{cid}/charge-rate")
    assert rate.status_code == 200, rate.text
    rate = rate.json()
    assert rate["full_rate_jpy"] > rate["labor_rate_jpy"] > 0
    assert rate["indirect_pool_jpy"] == 900_000 + 250_000 + 120_000 + 400_000

    # 5. 見積（作成 → 取得 → 一覧）
    r = client.post(f"/api/ops/centers/{cid}/quotes", json={
        "customer": "サンプル商事（架空）",
        "pack_mix": {"pallet": 0.1, "case": 0.6, "piece": 0.3},
        "split_unit": 5, "wrap": True, "insert_count": 1, "inspect": "sample",
        "pack": True, "monthly_qty": 20000,
        "storage_units": 40, "storage_unit_price_jpy": 4000,
        "shipping_jpy_per_unit": 120, "sga_pct": 0.1, "margin_pct": 0.15,
        "cargo_value_per_unit_jpy": 1500,
    })
    assert r.status_code == 201, r.text
    q = r.json()
    assert q["missing_codes"] == []
    assert q["lines"] and q["total_jpy"] > 0
    got = client.get(f"/api/ops/quotes/{q['id']}")
    assert got.status_code == 200
    assert got.json()["per_unit_price_jpy"] == q["per_unit_price_jpy"]
    assert len(client.get(f"/api/ops/centers/{cid}/quotes").json()) == 1

    # 6. 日次ダッシュボード（売上なし → 売上を入れて原価率と外れ日）
    dash = client.get(f"/api/ops/centers/{cid}/dashboard")
    assert dash.status_code == 200, dash.text
    days = dash.json()["days"]
    assert len(days) == _WEEKDAYS
    assert all(d["cost_jpy"] > 0 and d["productivity"] > 0 for d in days)
    rows = []
    for i, d in enumerate(days):
        factor = 0.55 if i == _LOW_REVENUE_DAY else 1.0
        rows.append({"date": d["date"], "amount_jpy": round(d["cost_jpy"] / 0.62 * factor)})
    r = client.put(f"/api/ops/centers/{cid}/revenue", json={"rows": rows})
    assert r.status_code == 200 and len(r.json()) == _WEEKDAYS
    assert len(client.get(f"/api/ops/centers/{cid}/revenue").json()) == _WEEKDAYS
    dash = client.get(f"/api/ops/centers/{cid}/dashboard").json()
    assert dash["avg_cost_ratio"] is not None
    low_day = days[_LOW_REVENUE_DAY]["date"]
    assert dash["anomaly_days"] == [low_day]

    # 7. 棚の並べ替え（現配置つき）・動線ヒートマップ・フロア
    loc_dist = {
        l["code"]: l["io_distance"]
        for l in client.get(f"/api/ops/centers/{cid}/locations").json()
    }
    current = {code: loc_dist[loc] for code, loc in _CURRENT_LOC.items()}
    r = client.post(f"/api/ops/centers/{cid}/slotting", json={"current": current})
    assert r.status_code == 200, r.text
    slot = r.json()
    assert slot["item_count"] == len(_ITEMS)
    assert slot["reduction_pct"] > 0
    assert slot["recommended_moves"], "非効率な現配置なのに推奨移動が出ていない"
    near = min(slot["placements"], key=lambda p: p["io_distance"])
    assert near["item_code"] == "A-101"
    heat = client.get(f"/api/ops/centers/{cid}/heatmap")
    assert heat.status_code == 200, heat.text
    heat = heat.json()
    assert len(heat["cells"]) == len(_LOCATIONS) and heat["max_frequency"] > 0
    assert (heat["io_x"], heat["io_y"]) == _IO
    floor = client.get(f"/api/ops/centers/{cid}/floor").json()
    assert len(floor["locations"]) == len(_LOCATIONS)
    r = client.patch(f"/api/ops/locations/{ids['loc']['B-04']}", json={"hazard_flags": "flammable"})
    assert r.status_code == 200, r.text

    # 8. 配送ルート（サンプル店舗3件・外部 API なし）
    r = client.post("/api/ops/route-optimize", json={
        "stops": [
            {"name": "センター", "lat": 35.86, "lng": 139.80},
            {"name": "S1", "lat": 35.90, "lng": 139.85},
            {"name": "S2", "lat": 35.83, "lng": 139.90},
            {"name": "S3", "lat": 35.80, "lng": 139.78},
        ],
        "vehicles": 1,
    })
    assert r.status_code == 200, r.text
    route = r.json()
    assert route["distance_source"] == "haversine"
    assert route["stop_count"] == 3 and route["total_distance_km"] > 0

    # 9. 後片付け系（DELETE は 204・冪等）
    for path in [
        f"/api/ops/cost-pools/{pools[0]['id']}",
        f"/api/ops/activities/{ids['act']['SPLIT']}",
        f"/api/ops/locations/{ids['loc']['A-01']}",
    ]:
        assert client.delete(path).status_code == 204
        assert client.delete(path).status_code == 204

    # 10. センター削除 → 全子テーブル0件（FK ON）
    assert any(_counts(client, cid).values())
    assert client.delete(f"/api/ops/centers/{cid}").status_code == 204
    assert not any(_counts(client, cid).values()), _counts(client, cid)
    with client.engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM centers")).scalar_one() == 0


def test_smoke_demo_seed_through_ops(client, monkeypatch):
    """設計書 §13 の本線（W1 時点で実装済みの段だけ）。"""
    import app.routers.ops as ops_router
    from app import config
    from app.engines import demo

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)
    monkeypatch.setattr(config.settings, "GOOGLE_MAPS_API_KEY", None, raising=False)
    monkeypatch.setattr(ops_router.settings, "GOOGLE_MAPS_API_KEY", None, raising=False)

    # 1. サンプル投入 → もう一度は 200・件数同じ
    r = client.post("/api/ops/demo-seed", json={})
    assert r.status_code == 201, r.text
    seed = r.json()
    cid = seed["center"]["id"]
    r = client.post("/api/ops/demo-seed", json={})
    assert r.status_code == 200 and r.json()["counts"] == seed["counts"]

    # 2. 準備状況（出荷 5,000 行以上・104週・売上あり）
    rd = client.get(f"/api/ops/centers/{cid}/readiness").json()
    assert rd["shipment_lines"] >= 5000 and rd["ship_weeks"] == 104 and rd["revenue_days"] > 0

    # 3. 見積（作成 → 取得（code あり）→ 内訳書 → 削除）（W4）
    r = client.post(f"/api/ops/centers/{cid}/quotes", json={
        "customer": "サンプル商事（架空）",
        "pack_mix": {"pallet": 0.1, "case": 0.6, "piece": 0.3},
        "split_unit": 5, "wrap": True, "insert_count": 1, "inspect": "sample",
        "pack": True, "monthly_qty": 20000,
    })
    assert r.status_code == 201, r.text
    q = r.json()
    assert q["missing_codes"] == [] and q["total_jpy"] > 0
    got = client.get(f"/api/ops/quotes/{q['id']}")
    assert got.status_code == 200
    assert got.json()["lines"] == q["lines"] and all(l["code"] for l in q["lines"])
    doc = client.get(f"/api/ops/quotes/{q['id']}/document")
    assert doc.status_code == 200, doc.text
    assert doc.json()["lines"] and doc.json()["total_jpy"] == q["total_jpy"]
    tmp = client.post(f"/api/ops/centers/{cid}/quotes", json={
        "pack_mix": {"case": 1.0}, "monthly_qty": 100,
    }).json()
    assert client.delete(f"/api/ops/quotes/{tmp['id']}").status_code == 204
    assert client.get(f"/api/ops/quotes/{tmp['id']}").status_code == 404

    # 4. 時間単価・費目別配賦（allocations あり、注記なし）・費目の PATCH（W5）
    rate = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    assert rate["full_rate_jpy"] > rate["labor_rate_jpy"] > 0
    assert rate["notes"] == []
    assert {a["method"] for a in rate["allocations"]} >= {"labor", "time", "driver"}
    assert len(rate["per_activity"]) == 8
    space = next(a for a in rate["allocations"] if a["basis"] == "area")
    r = client.patch(f"/api/ops/cost-pools/{space['pool_id']}",
                     json={"amount_jpy": space["monthly_jpy"] * 2})
    assert r.status_code == 200, r.text
    after = client.get(f"/api/ops/centers/{cid}/charge-rate").json()
    before_case = next(a for a in rate["per_activity"] if a["code"] == "PICK-CASE")
    after_case = next(a for a in after["per_activity"] if a["code"] == "PICK-CASE")
    assert after_case["surcharge_jpy"] > before_case["surcharge_jpy"]

    # 6. 日次ダッシュボード（仕込んだ外れ日が出る）
    dash = client.get(f"/api/ops/centers/{cid}/dashboard").json()
    planted = demo.build_demo_dataset().anomaly_dates
    for d in planted["low_revenue"] + planted["low_shipment"]:
        assert d in dash["anomaly_days"], d

    # 8. センター横断の ABC（行数基準で A が1件以上）（W8）
    abc = client.get(f"/api/ops/centers/{cid}/abc", params={"basis": "lines"})
    assert abc.status_code == 200, abc.text
    abc = abc.json()
    assert abc["item_count"] == 10 and abc["total_lines"] >= 5000
    assert next(s for s in abc["summary"] if s["rank"] == "A")["items"] >= 1
    assert sum(sum(v.values()) for v in abc["cross"].values()) == 10

    # 9. 棚の並べ替え（現配置は取込の location_code から）・ヒートマップ・フロア
    loc_dist = {
        l["code"]: l["io_distance"]
        for l in client.get(f"/api/ops/centers/{cid}/locations").json()
    }
    current = {it["code"]: loc_dist[it["current_location"]]
               for it in demo.build_demo_dataset().items}
    slot = client.post(f"/api/ops/centers/{cid}/slotting", json={"current": current}).json()
    assert slot["recommended_moves"] and slot["reduction_pct"] > 0
    heat = client.get(f"/api/ops/centers/{cid}/heatmap").json()
    assert heat["max_frequency"] > 0
    assert len(client.get(f"/api/ops/centers/{cid}/floor").json()["locations"]) == 24

    # 10. 配送ルート（サンプル店舗3件・外部 API なし）
    r = client.post("/api/ops/route-optimize", json={
        "stops": [
            {"name": "センター", "lat": 35.86, "lng": 139.80},
            {"name": "S1", "lat": 35.90, "lng": 139.85},
            {"name": "S2", "lat": 35.83, "lng": 139.90},
            {"name": "S3", "lat": 35.80, "lng": 139.78},
        ],
        "vehicles": 1,
    })
    assert r.status_code == 200 and r.json()["distance_source"] == "haversine"

    # 11. 需要予測（W2）: 一覧 → 予測 → 品目詳細 → パラメータ保存 → 販促 → 在庫CSV → レポート
    items = client.get(f"/api/forecast/centers/{cid}/items").json()
    assert len(items) == 10 and all(i["has_params"] for i in items)
    run = client.post(f"/api/forecast/centers/{cid}/run", json={"service_level": 95}).json()
    assert len(run["items"]) == 10 and run["status_counts"]["unknown"] == 0
    assert len(run["weekly_person_days"]) == 13 and run["weekly_person_days"][0] > 0
    code = run["items"][0]["item_code"]
    d = client.get(f"/api/forecast/centers/{cid}/items/{code}/detail").json()
    assert len(d["history"]) == 104 and len(d["forecast"]) == 13 and d["backtest"]
    r = client.put(f"/api/forecast/centers/{cid}/items/{code}",
                   json={"on_hand": 0, "lead_time_weeks": 2, "lot_size": 10})
    assert r.status_code == 200
    run2 = client.post(f"/api/forecast/centers/{cid}/run", json={}).json()
    assert next(i for i in run2["items"] if i["item_code"] == code)["status"] == "danger"
    pr = client.post(f"/api/forecast/centers/{cid}/promos",
                     json={"item_code": code, "week_start": run["weeks"][1], "intensity": 100})
    assert pr.status_code == 201
    assert client.delete(f"/api/forecast/promos/{pr.json()['id']}").status_code == 204
    inv = f"日付,商品コード,在庫数\n{run['as_of_week']},{code},10\n".encode("utf-8")
    assert client.post(f"/api/forecast/centers/{cid}/inventory",
                       files={"file": ("inv.csv", inv, "text/csv")}).status_code == 201
    rep = client.get(f"/api/forecast/centers/{cid}/report?client_name=サンプル食品（架空）").json()
    assert rep["is_demo"] and len(rep["headline"]) == 3 and rep["risks"]

    # 12. 受講（W3）: quiz.json を置いたマニュアル → 受講者2名（班2つ）→ 割当 → view → quiz
    #     （1名合格・1名不合格）→ 修了証（合格者のみ）→ 班別集計 → 催促（不合格者1件、同日2回目は skip）
    import app.routers.learning as learning_router

    monkeypatch.setattr(learning_router, "_today", lambda: date(2026, 10, 25))
    mid = _make_manual_with_timed_steps(client)
    _put_quiz(client, mid)
    lids = [
        client.post("/api/learning/learners", json={"name": n, "team": t}).json()["id"]
        for n, t in [("受講者A（架空）", "1班"), ("受講者B（架空）", "2班")]
    ]
    asg = client.post("/api/learning/assignments",
                      json={"manual_id": str(mid), "learner_ids": lids, "due_date": "2026-10-31"})
    assert asg.status_code == 201 and asg.json()["created"] == 2
    aid_ok, aid_ng = asg.json()["assignment_ids"]
    for aid in (aid_ok, aid_ng):
        assert client.post(f"/api/learning/assignments/{aid}/view").json()["status"] == "in_progress"
    ok = client.post(f"/api/learning/assignments/{aid_ok}/quiz", json={"answers": [0] * 5}).json()
    ng = client.post(f"/api/learning/assignments/{aid_ng}/quiz", json={"answers": [1] * 5}).json()
    assert ok["passed"] and ok["certificate_no"] and not ng["passed"]
    assert client.get(f"/api/learning/assignments/{aid_ok}/certificate").status_code == 200
    assert client.get(f"/api/learning/assignments/{aid_ng}/certificate").status_code == 400
    summ = {s["team"]: s for s in client.get(f"/api/learning/summary?manual_id={mid}").json()}
    assert summ["1班"]["completion_rate"] == 1.0 and summ["2班"]["completion_rate"] == 0.0
    rem = client.post("/api/learning/reminders/draft", json={"manual_id": str(mid), "style": "line"}).json()
    assert rem["created"] == 1 and rem["drafts"][0]["assignment_id"] == aid_ng
    rem2 = client.post("/api/learning/reminders/draft", json={"manual_id": str(mid), "style": "line"}).json()
    assert (rem2["created"], rem2["skipped_same_day"]) == (0, 1)

    # 13. センター削除 → 全子テーブル0件（FK ON）
    assert any(_counts(client, cid).values())
    assert client.delete(f"/api/ops/centers/{cid}").status_code == 204
    assert not any(_counts(client, cid).values()), _counts(client, cid)
