"""センター削除のカスケード検証（W11）。

本番 Postgres では ``ON DELETE CASCADE`` で配下がすべて消える。SQLite テストは既定で
FK を無視するため、以前は削除漏れ（孤児行）を見逃していた。conftest で
``PRAGMA foreign_keys=ON`` を有効にしたうえで、センター1件に全子テーブルの行を作り、
``DELETE /api/ops/centers/{cid}`` 後にどのテーブルにも該当行が残らないことを確かめる。

新しい子テーブルを足した項目（W2 の forecast_item_params・inventory_snapshots・
promo_events、W3 の learning_*、W9 の item_masters など）は、``CENTER_CHILD_TABLES`` に
追記し、``_fill_all_children`` で1行以上作る。``test_child_table_list_covers_orm`` が
追記漏れを検出する。
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.helpers import _make_center, _make_manual_with_timed_steps

# {テーブル名: センターに辿るための SQL（:cid で該当行数を数える）}
CENTER_CHILD_TABLES: dict[str, str] = {
    "activities": "SELECT COUNT(*) FROM activities WHERE center_id = :cid",
    "cost_pools": "SELECT COUNT(*) FROM cost_pools WHERE center_id = :cid",
    "quotes": "SELECT COUNT(*) FROM quotes WHERE center_id = :cid",
    "quote_lines": (
        "SELECT COUNT(*) FROM quote_lines WHERE quote_id IN "
        "(SELECT id FROM quotes WHERE center_id = :cid)"
    ),
    "wms_imports": "SELECT COUNT(*) FROM wms_imports WHERE center_id = :cid",
    "shipments": "SELECT COUNT(*) FROM shipments WHERE center_id = :cid",
    "shipment_lines": (
        "SELECT COUNT(*) FROM shipment_lines WHERE shipment_id IN "
        "(SELECT id FROM shipments WHERE center_id = :cid)"
    ),
    "locations": "SELECT COUNT(*) FROM locations WHERE center_id = :cid",
    "daily_revenues": "SELECT COUNT(*) FROM daily_revenues WHERE center_id = :cid",
    # W2 需要予測
    "forecast_item_params": "SELECT COUNT(*) FROM forecast_item_params WHERE center_id = :cid",
    "inventory_snapshots": "SELECT COUNT(*) FROM inventory_snapshots WHERE center_id = :cid",
    "promo_events": "SELECT COUNT(*) FROM promo_events WHERE center_id = :cid",
    # W9 品目マスタ
    "item_masters": "SELECT COUNT(*) FROM item_masters WHERE center_id = :cid",
}

# 削除後の孤児チェック（親が消えたのに子が残っていないか）。センター ID を使わずに数える。
ORPHAN_CHECKS: dict[str, str] = {
    "quote_lines": "SELECT COUNT(*) FROM quote_lines WHERE quote_id NOT IN (SELECT id FROM quotes)",
    "shipment_lines": (
        "SELECT COUNT(*) FROM shipment_lines WHERE shipment_id NOT IN (SELECT id FROM shipments)"
    ),
    "shipments": (
        "SELECT COUNT(*) FROM shipments WHERE import_id NOT IN (SELECT id FROM wms_imports)"
    ),
}

_WMS_CSV = (
    "伝票番号,出荷日,商品コード,商品名,数量,荷姿,備考\n"
    "D001,20260716,J1,お茶,10,ケース,ラッピング\n"
    "D001,20260716,J2,水,24,バラ,\n"
    "D002,20260717,J1,お茶,2,パレット,\n"
).encode("utf-8")


def _hex(cid: str) -> str:
    """SQLAlchemy の Uuid() は SQLite に 32桁の16進（ハイフンなし）で保存する。"""
    return uuid.UUID(cid).hex


def _counts(client, cid: str) -> dict[str, int]:
    with client.engine.connect() as conn:
        return {
            t: conn.execute(text(sql), {"cid": _hex(cid)}).scalar_one()
            for t, sql in CENTER_CHILD_TABLES.items()
        }


def _fill_all_children(client, cid: str) -> None:
    """センター配下の全子テーブルに1行以上を、公開 API だけで作る。"""
    for kind, amt in [("labor", 100000), ("overhead", 50000)]:
        r = client.post(f"/api/ops/centers/{cid}/cost-pools",
                        json={"kind": kind, "name": kind, "amount_jpy": amt})
        assert r.status_code == 201, r.text
    for code, sec in [("PICK-CASE", 20), ("PACK", 30), ("WRAP", 45)]:
        r = client.post(f"/api/ops/centers/{cid}/activities",
                        json={"name": code, "code": code, "std_sec": sec})
        assert r.status_code == 201, r.text
    r = client.post(f"/api/ops/centers/{cid}/quotes", json={
        "customer": "サンプル商事（架空）", "pack_mix": {"case": 1.0},
        "wrap": True, "pack": True, "monthly_qty": 1000,
    })
    assert r.status_code == 201, r.text
    assert r.json()["lines"], "見積明細（quote_lines）が作られていない"
    r = client.post(f"/api/ops/centers/{cid}/wms-imports",
                    files={"file": ("s.csv", _WMS_CSV, "text/csv")})
    assert r.status_code == 201, r.text
    for code, d in [("A-01", 1), ("Z-99", 10)]:
        r = client.post(f"/api/ops/centers/{cid}/locations",
                        json={"code": code, "io_distance": d})
        assert r.status_code == 201, r.text
    r = client.put(f"/api/ops/centers/{cid}/revenue",
                   json={"rows": [{"date": "2026-07-16", "amount_jpy": 4000}]})
    assert r.status_code == 200, r.text
    # W2: 品目パラメータ・在庫CSV・販促
    r = client.put(f"/api/forecast/centers/{cid}/items/J1",
                   json={"on_hand": 100, "lead_time_weeks": 2, "lot_size": 10})
    assert r.status_code == 200, r.text
    inv = "日付,商品コード,在庫数\n2026-07-16,J1,80\n2026-07-17,J2,0\n".encode("utf-8")
    r = client.post(f"/api/forecast/centers/{cid}/inventory",
                    files={"file": ("inv.csv", inv, "text/csv")})
    assert r.status_code == 201, r.text
    r = client.post(f"/api/forecast/centers/{cid}/promos",
                    json={"item_code": "J1", "week_start": "2026-07-13", "intensity": 100})
    assert r.status_code == 201, r.text
    # W9: 品目マスタ（容積）
    r = client.put(f"/api/ops/centers/{cid}/items",
                   json={"rows": [{"item_code": "J1", "unit_volume": 0.02}]})
    assert r.status_code == 200, r.text


def test_sqlite_foreign_keys_are_enforced(client):
    with client.engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar_one() == 1


def test_orphan_insert_is_rejected(client):
    """存在しないセンターを指す行は FK 違反で入らない（本番 Postgres と同じ挙動）。"""
    from app.db import Location

    with client.SessionLocal() as db:
        db.add(Location(center_id=uuid.uuid4(), code="X-01"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_child_table_list_covers_orm():
    """centers を FK で（直接・間接に）参照する ORM テーブルは、すべて検証対象に入っている。"""
    from app.db import Base

    refs: dict[str, set[str]] = {
        t.name: {fk.column.table.name for fk in t.foreign_keys}
        for t in Base.metadata.sorted_tables
    }
    under_center: set[str] = set()
    changed = True
    while changed:
        changed = False
        for name, parents in refs.items():
            if name in under_center:
                continue
            if "centers" in parents or parents & under_center:
                under_center.add(name)
                changed = True
    missing = under_center - set(CENTER_CHILD_TABLES)
    assert not missing, f"CENTER_CHILD_TABLES に足りないテーブル: {sorted(missing)}"


def test_center_delete_cascades_all_child_tables(client):
    cid = _make_center(client, name="削除テスト用センター")
    other = _make_center(client, name="残すセンター")
    _fill_all_children(client, cid)
    _fill_all_children(client, other)

    before = _counts(client, cid)
    empty = [t for t, n in before.items() if n == 0]
    assert not empty, f"事前データが作られていないテーブル: {empty}"
    other_before = _counts(client, other)

    assert client.delete(f"/api/ops/centers/{cid}").status_code == 204
    after = _counts(client, cid)
    leftover = {t: n for t, n in after.items() if n}
    assert not leftover, f"センター削除後に残った行: {leftover}"

    # 別センターの行は1件も消えない
    assert _counts(client, other) == other_before
    with client.engine.connect() as conn:
        for t, sql in ORPHAN_CHECKS.items():
            assert conn.execute(text(sql)).scalar_one() == 0, f"{t} に孤児行"

    # 冪等: もう一度消しても 204、親は 404
    assert client.delete(f"/api/ops/centers/{cid}").status_code == 204
    assert client.get(f"/api/ops/centers/{cid}").status_code == 404


def test_activity_delete_sets_quote_line_activity_null(client):
    """見積明細が参照する作業を消すと、明細は残り activity_id だけ NULL になる（ON DELETE SET NULL）。"""
    cid = _make_center(client)
    _fill_all_children(client, cid)
    q = client.get(f"/api/ops/centers/{cid}/quotes").json()[0]
    aid = next(line["activity_id"] for line in q["lines"] if line["activity_id"])
    assert client.delete(f"/api/ops/activities/{aid}").status_code == 204
    with client.engine.connect() as conn:
        n_ref = conn.execute(
            text("SELECT COUNT(*) FROM quote_lines WHERE activity_id = :a"), {"a": _hex(aid)}
        ).scalar_one()
        n_lines = conn.execute(
            text("SELECT COUNT(*) FROM quote_lines WHERE quote_id = :q"), {"q": _hex(q["id"])}
        ).scalar_one()
    assert n_ref == 0
    assert n_lines == len(q["lines"])


def test_manual_delete_keeps_activity_and_clears_source(client):
    """元マニュアルを消しても標準時間マスタは残り、source_manual_id が NULL になる。"""
    from app.db import Activity

    cid = _make_center(client)
    manual_id = _make_manual_with_timed_steps(client)
    r = client.post(f"/api/ops/centers/{cid}/activities/from-manual/{manual_id}")
    assert r.status_code == 201, r.text
    aid = uuid.UUID(r.json()["id"])
    # マニュアル削除 API はまだ無い（W10）。ORM の Manual.sections は cascade 未設定で
    # db.delete(manual) だと manual_id を NULL にしようとして失敗するため、DB の FK に任せて消す。
    with client.engine.begin() as conn:
        conn.execute(text("DELETE FROM manuals WHERE id = :m"), {"m": manual_id.hex})
    with client.SessionLocal() as db:
        act = db.get(Activity, aid)
        assert act is not None
        assert act.source_manual_id is None
