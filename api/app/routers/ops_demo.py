"""W1: サンプル投入（架空センター）とデータ準備状況の API。

    POST /api/ops/demo-seed ................ サンプルセンターを作る（冪等。既にあれば足りない分を補う）
    GET  /api/ops/centers/{cid}/readiness .. 各機能で使うデータの件数（画面の「準備状況」）

中身は ``engines/demo.build_demo_dataset()`` が決定論的に作る（数値はすべて架空）。
出荷は通常の WMS 取込と同じ形（wms_imports＋shipments＋shipment_lines、集計は
``wms_engine.compute_workload`` / ``compute_abc``）で保存するので、ダッシュボード・
棚最適化・ヒートマップなど既存の経路がそのまま動く。

冪等の仕組み（ensure 方式）: ``demo_seed_version IS NOT NULL`` のセンターがあれば作り直さず、
作業は code（W5: 振り分けの数値が空なら補う）、費目は name、棚は code、出荷は ``mapped_by='sample'`` の取込の有無、売上は日付、
需要予測（W2）の品目パラメータは品目、在庫は品目×日付、販促は品目×週、品目マスタ（W9）は品目で判定して
足りない分だけ補う。最後に ``demo_seed_version`` を現在の版に更新する。
"""
from __future__ import annotations

import uuid
from datetime import date

from ..auth import require_role
from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import tenancy
from ..db import (
    Activity,
    Center,
    CostPool,
    DailyRevenue,
    ForecastItemParams,
    InventorySnapshot,
    ItemMaster,
    Location,
    PromoEvent,
    Quote,
    Shipment,
    ShipmentLine,
    WmsImport,
    get_db,
)
from ..engines import cost as cost_engine
from ..engines import demo as demo_engine
from ..engines import ship_dates
from ..engines import wms as wms_engine
from ..schemas import CenterOut, DemoSeedIn, DemoSeedOut, ReadinessOut
from .ops_shared import (
    active_import_filter,
    charge_rate,
    cost_context,
    get_center,
    persist_shipments,
)

router = APIRouter(prefix="/ops", tags=["ops"])


# --------------------------------------------------------------------------
# 準備状況
# --------------------------------------------------------------------------
def _count(db: Session, model, center_id: uuid.UUID) -> int:
    return int(db.execute(
        select(func.count()).select_from(model).where(model.center_id == center_id)
    ).scalar_one())


def _readiness(db: Session, center: Center) -> ReadinessOut:
    cid = center.id
    # 出荷の件数・日・週は、集計に入る取込だけで数える（重複取込 status='duplicate' は外す）。
    # ダッシュボード・ABC・予測・棚最適化と同じ数え方（TP-BH2-17）。
    active = active_import_filter(cid)
    shipment_count = int(db.execute(
        select(func.count()).select_from(Shipment)
        .where(Shipment.center_id == cid).where(active)
    ).scalar_one())
    line_count = int(db.execute(
        select(func.count())
        .select_from(ShipmentLine)
        .join(Shipment, ShipmentLine.shipment_id == Shipment.id)
        .where(Shipment.center_id == cid)
        .where(active)
    ).scalar_one())
    dates = [
        d for (d,) in db.execute(
            select(Shipment.ship_date).where(Shipment.center_id == cid)
            .where(active)
            .where(Shipment.ship_date.is_not(None)).distinct()
        ).all()
    ]
    parsed: list[date] = []
    for d in dates:
        day = ship_dates.parse_day(d)
        if day is not None:
            parsed.append(day)   # 「(日付なし)」など日付でない値は日・週に数えない
    # 9999/12/31・1900/1/1 などありえない出荷日は数えない（需要予測の drop_future_rows と同じ
    # 「今日＋14日」の上限。画面の「直近90日」「直近13週」はこの最終日から数える。TP-BH5-01）
    kept, ignored = ship_dates.split_plausible(parsed, today=ship_dates.today_jst())
    weeks: set[tuple[int, int]] = set()
    for day in kept:
        iso = day.isocalendar()
        weeks.add((iso[0], iso[1]))
    valid = sorted({day.isoformat() for day in kept})
    return ReadinessOut(
        center_id=cid,
        is_demo=center.demo_seed_version is not None,
        activities=_count(db, Activity, cid),
        cost_pools=_count(db, CostPool, cid),
        locations=_count(db, Location, cid),
        quotes=_count(db, Quote, cid),
        wms_imports=_count(db, WmsImport, cid),
        shipments=shipment_count,
        shipment_lines=line_count,
        ship_days=len(valid),
        ship_weeks=len(weeks),
        first_ship_date=valid[0] if valid else None,
        last_ship_date=valid[-1] if valid else None,
        ignored_ship_dates=len(ignored),
        revenue_days=_count(db, DailyRevenue, cid),
        forecast_params=_count(db, ForecastItemParams, cid),
        inventory_snapshots=_count(db, InventorySnapshot, cid),
        promo_events=_count(db, PromoEvent, cid),
        item_masters=_count(db, ItemMaster, cid),
    )


@router.get("/centers/{center_id}/readiness", response_model=ReadinessOut)
def get_readiness(center_id: uuid.UUID, db: Session = Depends(get_db)) -> ReadinessOut:
    """そのセンターに、各画面で使うデータがどれだけ入っているかを返す。"""
    return _readiness(db, get_center(db, center_id))


# --------------------------------------------------------------------------
# サンプル投入
# --------------------------------------------------------------------------
def _find_demo_center(db: Session) -> Center | None:
    """自分の会社のサンプルセンター（他社のサンプルを補ったり消したりしない）。"""
    return db.execute(
        select(Center)
        .where(Center.demo_seed_version.is_not(None))
        .where(Center.tenant_id == tenancy.require_tenant(db))
        .order_by(Center.created_at)
        .limit(1)
    ).scalars().first()


def _ensure(db: Session, center: Center, ds: demo_engine.DemoDataset) -> None:
    """足りない部分だけ補う（作業=code、費目=name、棚=code、出荷=sample 取込、売上=日付）。"""
    cid = center.id
    have_acts = {
        a.code for a in db.execute(select(Activity).where(Activity.center_id == cid)).scalars()
        if a.code
    }
    for a in ds.activities:
        if a["code"] in have_acts:
            continue
        db.add(Activity(center_id=cid, **a))
    # W5: 古い版のサンプル作業に振り分けの数値を補う（入力済みの作業は触らない）。
    drivers_by_code = {a["code"]: a.get("driver_json") for a in ds.activities}
    for act in db.execute(select(Activity).where(Activity.center_id == cid)).scalars():
        if act.code in have_acts and act.driver_json is None and drivers_by_code.get(act.code):
            act.driver_json = dict(drivers_by_code[act.code])

    have_pools = {
        p.name for p in db.execute(select(CostPool).where(CostPool.center_id == cid)).scalars()
    }
    for p in ds.cost_pools:
        if p["name"] in have_pools:
            continue
        db.add(CostPool(center_id=cid, **p))

    have_locs = {
        loc.code for loc in db.execute(select(Location).where(Location.center_id == cid)).scalars()
    }
    for loc in ds.locations:
        if loc["code"] in have_locs:
            continue
        db.add(Location(center_id=cid, **loc))
    if not center.layout_json:
        center.layout_json = ds.center["layout_json"]
    db.flush()

    has_sample_import = db.execute(
        select(func.count()).select_from(WmsImport)
        .where(WmsImport.center_id == cid)
        .where(WmsImport.mapped_by == demo_engine.DEMO_MAPPED_BY)
    ).scalar_one() > 0
    if not has_sample_import:
        records = ds.shipment_records
        # W5: 取込前なので、月の処理回数はこれから入れる出荷そのものから出す（通常の取込は直近の取込）。
        plain = charge_rate(db, center)
        first = cost_context(db, center, volumes={})
        volumes = cost_engine.monthly_volumes(
            wms_engine.compute_workload(records, first.workload_inputs(), plain.full_rate_jpy)
        )
        ctx = cost_context(db, center, volumes=volumes)
        workload = wms_engine.compute_workload(
            records, ctx.workload_inputs(), ctx.allocation.time_rate_jpy
        )
        abc = wms_engine.compute_abc(records)
        imp = WmsImport(
            center_id=cid, filename=demo_engine.DEMO_IMPORT_FILENAME, encoding="utf-8",
            delimiter=",", row_count=len(records), status="done",
            mapped_by=demo_engine.DEMO_MAPPED_BY, mapping_json={},
            summary_json={"workload": workload, "abc": abc, "truncated": False},
        )
        db.add(imp)
        db.flush()
        persist_shipments(db, imp.id, cid, records)

    have_rev = {
        r.date for r in db.execute(
            select(DailyRevenue).where(DailyRevenue.center_id == cid)
        ).scalars()
    }
    for row in ds.revenue_rows:
        if row["date"] in have_rev:
            continue
        db.add(DailyRevenue(center_id=cid, date=row["date"], amount_jpy=row["amount_jpy"]))

    _ensure_forecast(db, center, ds)
    _ensure_item_masters(db, center, ds)
    center.demo_seed_version = demo_engine.SEED_VERSION


def _ensure_forecast(db: Session, center: Center, ds: demo_engine.DemoDataset) -> None:
    """W2: 品目パラメータ（品目）・在庫（品目×日付）・販促（品目×週）の足りない分だけ補う。"""
    cid = center.id
    have_params = {
        r.item_code for r in db.execute(
            select(ForecastItemParams).where(ForecastItemParams.center_id == cid)
        ).scalars()
    }
    for p in ds.forecast_params:
        if p["item_code"] not in have_params:
            db.add(ForecastItemParams(center_id=cid, **p))
    have_snaps = {
        (code, d) for code, d in db.execute(
            select(InventorySnapshot.item_code, InventorySnapshot.date)
            .where(InventorySnapshot.center_id == cid)
        ).all()
    }
    for snap in ds.inventory_snapshots:
        if (snap["item_code"], snap["date"]) not in have_snaps:
            db.add(InventorySnapshot(center_id=cid, **snap))
    have_promos = {
        (code, w) for code, w in db.execute(
            select(PromoEvent.item_code, PromoEvent.week_start).where(PromoEvent.center_id == cid)
        ).all()
    }
    for pr in ds.promo_events:
        if (pr["item_code"], pr["week_start"]) not in have_promos:
            db.add(PromoEvent(center_id=cid, **pr))


def _ensure_item_masters(db: Session, center: Center, ds: demo_engine.DemoDataset) -> None:
    """W9: 品目マスタ（容積・区分）の足りない品目だけ補う（登録済みの品目は触らない）。"""
    cid = center.id
    have = {
        code for (code,) in db.execute(
            select(ItemMaster.item_code).where(ItemMaster.center_id == cid)
        ).all()
    }
    for row in ds.item_volumes:
        if row["item_code"] not in have:
            db.add(ItemMaster(center_id=cid, **row))


def _counts(r: ReadinessOut) -> dict[str, int]:
    return {
        "activities": r.activities,
        "cost_pools": r.cost_pools,
        "locations": r.locations,
        "wms_imports": r.wms_imports,
        "shipments": r.shipments,
        "shipment_lines": r.shipment_lines,
        "ship_weeks": r.ship_weeks,
        "revenue_days": r.revenue_days,
        "forecast_params": r.forecast_params,
        "inventory_snapshots": r.inventory_snapshots,
        "promo_events": r.promo_events,
        "item_masters": r.item_masters,
    }


# 見本データを入れるのは管理者だけ（main.py の require_manager に加えて）
@router.post("/demo-seed", response_model=DemoSeedOut, status_code=201,
             dependencies=[Depends(require_role("admin"))])
def demo_seed(
    response: Response,
    body: DemoSeedIn | None = None,
    db: Session = Depends(get_db),
) -> DemoSeedOut:
    """架空のサンプルセンターを1件用意する（初回 201、2回目以降は既存を補って 200）。

    センター・標準時間（8作業）・費目（5）・棚（24）・2年分の出荷（週次の季節性・欠品・
    まとめ出荷・間欠品を含む）・売上を一括で入れる。``reset=true`` は既存のサンプル
    センターを削除して作り直す（配下は FK CASCADE で消える）。
    """
    body = body or DemoSeedIn()
    center = _find_demo_center(db)
    if center is not None and body.reset:
        db.delete(center)
        db.commit()
        center = None

    created = center is None
    ds = demo_engine.build_demo_dataset()
    if created:
        center = Center(
            name=ds.center["name"],
            hourly_rate_jpy=ds.center["hourly_rate_jpy"],
            layout_json=ds.center["layout_json"],
            demo_seed_version=demo_engine.SEED_VERSION,
            tenant_id=tenancy.require_tenant(db),  # 自分の会社の中だけに作る
        )
        db.add(center)
        db.flush()

    _ensure(db, center, ds)
    db.commit()
    db.refresh(center)
    if not created:
        response.status_code = 200
    readiness = _readiness(db, center)
    return DemoSeedOut(
        center=CenterOut.model_validate(center),
        created=created,
        seed_version=demo_engine.SEED_VERSION,
        counts=_counts(readiness),
    )
