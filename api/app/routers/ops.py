"""物流ABC 見積もりエンジン API（P0）。

センター（テナント）配下に、②標準時間を持つアクティビティ・③費目（原価プール）・
①見積もりを扱う。計算はすべて app.engines の決定論的モジュールに委譲する。

    /api/ops/centers ...................... センターCRUD
    /api/ops/centers/{cid}/activities ..... アクティビティ（標準時間マスタ）
    /api/ops/centers/{cid}/cost-pools ..... 費目（フルコスト配賦の入力）
    /api/ops/centers/{cid}/charge-rate .... フルコスト時間単価と費目別配賦の内訳（W5）
    /api/ops/centers/{cid}/quotes ......... 見積もり（診断シート→原価・総額）

新しいエンドポイントはこのファイルに足さない（設計書 §1.4）。共有部品は ops_shared.py、
W1 のサンプル投入・準備状況は ops_demo.py、W7 の売上 CSV・削除は ops_analytics.py。
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..config import settings
from .. import tenancy
from ..db import (
    Activity,
    Center,
    CostPool,
    DailyRevenue,
    Job,
    Location,
    Manual,
    ManualSection,
    Quote,
    QuoteLine,
    Video,
    WmsImport,
    get_db,
)
from ..engines import dashboard as dashboard_engine
from ..engines import quote as quote_engine
from ..engines import route as route_engine
from ..engines import ship_dates
from ..engines import slotting as slotting_engine
from ..engines import standard_time as st_engine
from ..engines import wms as wms_engine
from ..schemas import (
    IO_DISTANCE_MAX,
    AbcRowOut,
    ActivityCreate,
    ActivityOut,
    ActivityPatch,
    CenterCreate,
    CenterOut,
    ChargeRateOut,
    CostPoolCreate,
    CostPoolOut,
    DashboardOut,
    FloorLayoutOut,
    FloorLayoutRequest,
    HeatmapOut,
    LocationCreate,
    LocationOut,
    LocationPatch,
    QuoteLineOut,
    QuoteOut,
    QuoteRequest,
    RevenuePut,
    RevenueRowOut,
    RouteOut,
    RouteRequest,
    SlottingOut,
    SlottingRequest,
    WmsImportOut,
    WmsSkippedOut,
    WmsSummaryOut,
)
from ..storage import get_storage, wms_source_key
from .ops_costing import charge_rate_out as _charge_rate_out
from .ops_quotes import _jst as _to_jst
from .ops_shared import (
    DUPLICATE_STATUS,
    activity_code_warnings,
    clean_activity_code,
    ensure_activity_code_free,
    item_master_map,
    parse_date_param,
    shipment_day_records,
    shipment_records,
    slot_items,
    slot_locations,
    take_activity_code,
)
from .ops_shared import cost_context as _cost_context
from .ops_shared import get_center as _get_center
from .ops_shared import import_shipment_records as _import_shipment_records
from .ops_shared import persist_shipments as _persist_shipments
from .ops_shared import read_upload_limited as _read_upload_limited
from .ops_shared import WMS_CSV_MAX_BYTES as _WMS_CSV_MAX_BYTES
from .ops_shared import quote_rows_to_out as _quote_rows_to_out

log = logging.getLogger("logimanual.api.ops")

# Lazy-import probe so tests import without the anthropic SDK installed.
try:  # pragma: no cover - import-time probe only
    import anthropic as _anthropic_probe  # type: ignore  # noqa: F401

    _HAVE_ANTHROPIC = True
except Exception:  # pragma: no cover
    _HAVE_ANTHROPIC = False

# 1リクエストで処理する最大行数（メモリ/時間の上限。超過分は切り捨てて通知）。
_WMS_MAX_ROWS = 50000

router = APIRouter(prefix="/ops", tags=["ops"])


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _resolve_std(payload) -> tuple[float, float, float]:
    """(net_sec, allowance_pct, std_sec) を確定する。

    - std_sec 明示 → それを優先（allowance は指定 or strain 由来）
    - net_sec + strain → 標準時間式で導出
    """
    strain = getattr(payload, "strain", None) or "normal"
    allowance = payload.allowance_pct
    if allowance is None:
        allowance = st_engine.allowance_for_strain(strain)
    net = float(payload.net_sec or 0.0)
    if payload.std_sec is not None:
        std = float(payload.std_sec)
    else:
        std = st_engine.standard_time(net, allowance)
    return net, float(allowance), std


# --------------------------------------------------------------------------
# centers
# --------------------------------------------------------------------------
@router.post("/centers", response_model=CenterOut, status_code=201)
def create_center(body: CenterCreate, db: Session = Depends(get_db)) -> CenterOut:
    center = Center(name=body.name, hourly_rate_jpy=body.hourly_rate_jpy,
                    tenant_id=tenancy.require_tenant(db))  # 作った人の会社のセンター
    db.add(center)
    db.commit()
    db.refresh(center)
    return CenterOut.model_validate(center)


@router.get("/centers", response_model=list[CenterOut])
def list_centers(db: Session = Depends(get_db)) -> list[CenterOut]:
    rows = db.execute(
        select(Center).where(Center.tenant_id == tenancy.require_tenant(db))  # 自分の会社だけ
        .order_by(Center.created_at.desc())
    ).scalars().all()
    return [CenterOut.model_validate(c) for c in rows]


@router.get("/centers/{center_id}", response_model=CenterOut)
def get_center(center_id: uuid.UUID, db: Session = Depends(get_db)) -> CenterOut:
    return CenterOut.model_validate(_get_center(db, center_id))


@router.delete("/centers/{center_id}", status_code=204, response_model=None)
def delete_center(center_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    """センターを削除する（配下の活動/費目/見積もり/WMS/棚も FK CASCADE で削除）。"""
    center = db.get(Center, center_id)
    if center is not None and tenancy.in_own_center(db, center.id):  # 他社のセンターは「無いもの」と同じ
        db.delete(center)
        db.commit()


# --------------------------------------------------------------------------
# activities（標準時間マスタ）
# --------------------------------------------------------------------------
@router.get("/centers/{center_id}/activities", response_model=list[ActivityOut])
def list_activities(center_id: uuid.UUID, db: Session = Depends(get_db)) -> list[ActivityOut]:
    _get_center(db, center_id)
    rows = db.execute(
        select(Activity).where(Activity.center_id == center_id).order_by(Activity.created_at)
    ).scalars().all()
    return _activities_out(db, center_id, rows)


def _activities_out(db: Session, center_id: uuid.UUID, rows) -> list[ActivityOut]:
    """修正 O2: 既存 DB に同じコードの作業が残っていれば code_duplicate・code_warning を付ける。"""
    warnings = activity_code_warnings(db, center_id)
    out = []
    for a in rows:
        o = ActivityOut.model_validate(a)
        if a.id in warnings:
            o = o.model_copy(update={"code_duplicate": True, "code_warning": warnings[a.id]})
        out.append(o)
    return out


@router.post("/centers/{center_id}/activities", response_model=ActivityOut, status_code=201)
def create_activity(
    center_id: uuid.UUID, body: ActivityCreate, db: Session = Depends(get_db)
) -> ActivityOut:
    _get_center(db, center_id)
    # 修正 O2: 前後の空白を取り、同じセンターで使用中のコードなら 409（空白だけはコードなし）。
    # PostgreSQL ではセンターの行を押さえ、同時の作成でも重ならないようにする。
    code = clean_activity_code(body.code)   # TP-BH11-10: NUL・制御文字も取り除いてから重複を確かめる
    if code is not None:
        db.get(Center, center_id, with_for_update=True)
        ensure_activity_code_free(db, center_id, code)
    net, allowance, std = _resolve_std(body)
    activity = Activity(
        center_id=center_id,
        code=code,
        name=body.name,
        uom=body.uom,
        strain=body.strain,
        net_sec=net,
        allowance_pct=allowance,
        std_sec=std,
        material_cost_jpy=body.material_cost_jpy,
        # 元のマニュアルは自分の会社のものだけ（他社・会社なしは 404）
        source_manual_id=(tenancy.own_manual(db, body.source_manual_id).id
                          if body.source_manual_id is not None else None),
        driver_json=(body.drivers.model_dump(exclude_none=True) or None) if body.drivers else None,
    )
    db.add(activity)
    db.commit()
    db.refresh(activity)
    return _activities_out(db, center_id, [activity])[0]


def _finite(v) -> bool:
    return v is not None and math.isfinite(float(v))


def _changed(before, after) -> bool:
    """保存してある値から動いたか（浮動小数の誤差は同じとみなす。壊れた値・None からは「動いた」）。"""
    if before is None or after is None:
        return before is not after
    b, a = float(before), float(after)
    if not (math.isfinite(b) and math.isfinite(a)):
        return not (b == a)
    return abs(b - a) > 1e-9 * max(1.0, abs(b))


@router.patch("/activities/{activity_id}", response_model=ActivityOut)
def patch_activity(
    activity_id: uuid.UUID, body: ActivityPatch, db: Session = Depends(get_db)
) -> ActivityOut:
    activity = tenancy.owned_via_center(
        db, db.get(Activity, activity_id), "作業が見つかりません。画面を読み込み直してください。"
    )
    data = body.model_dump(exclude_unset=True)
    data.pop("replace_code", None)
    if "code" in data:
        new_code = clean_activity_code(data["code"])   # TP-BH11-10
        data["code"] = new_code
        if new_code is not None and new_code != activity.code:
            db.get(Center, activity.center_id, with_for_update=True)  # 修正 O2: 同時の付け替えを止める
            take_activity_code(db, activity, new_code, replace=body.replace_code)
        activity.code = new_code  # TP-BH8-01: null（空欄）はコードを外す
    for field in ("name", "uom", "strain", "material_cost_jpy"):
        if field in data and data[field] is not None:
            setattr(activity, field, data[field])
    if "drivers" in data:  # W5: 丸ごと置き換え（null は全部消す）
        activity.driver_json = (
            body.drivers.model_dump(exclude_none=True) or None if body.drivers else None
        )
    # 標準時間の再導出: net_sec/allowance が実際に動いたときだけ std を更新
    # （ただし std_sec 明示指定があればそれを優先）。今と同じ値が送られただけなら出し直さない。
    # 標準時間を直接入れた作業（net_sec=0）で名前だけ直すと、画面が今の net_sec=0 を送るため
    # std_sec が 0 秒になっていた（TP-BH11-04）。
    old_net, old_allow = activity.net_sec, activity.allowance_pct
    if "net_sec" in data and data["net_sec"] is not None:
        activity.net_sec = float(data["net_sec"])
    if "allowance_pct" in data and data["allowance_pct"] is not None:
        activity.allowance_pct = float(data["allowance_pct"])
    elif "strain" in data and data["strain"] is not None:
        activity.allowance_pct = st_engine.allowance_for_strain(data["strain"])
    if data.get("std_sec") is not None:
        activity.std_sec = float(data["std_sec"])
    elif (not _changed(old_net, activity.net_sec) and _changed(old_allow, activity.allowance_pct)
          and not (_finite(activity.net_sec) and float(activity.net_sec) > 0)
          and _finite(activity.std_sec) and float(activity.std_sec) > 0
          and _finite(old_allow) and _finite(activity.allowance_pct)):
        # 正味時間が分からない（net_sec=0 で標準時間を直接入れた）作業で余裕率だけ動いたとき。
        # 正味 ×（1＋余裕率）で出し直すと 0 秒になり、見積・工数が 0 円になる。今の標準時間を
        # 余裕率の比で直す: std ÷（1＋旧余裕率）×（1＋新余裕率）（TP-BH12-03）
        base = float(activity.std_sec) / (1.0 + max(0.0, float(old_allow)))
        activity.std_sec = round(base * (1.0 + max(0.0, float(activity.allowance_pct))), 3)
    elif (_changed(old_net, activity.net_sec) or _changed(old_allow, activity.allowance_pct)
          or ({"net_sec", "allowance_pct", "strain"} & set(data.keys())
              and not _finite(activity.std_sec))):  # 壊れた標準時間は送られた値で直す
        activity.std_sec = st_engine.standard_time(activity.net_sec, activity.allowance_pct)
    db.commit()
    db.refresh(activity)
    return _activities_out(db, activity.center_id, [activity])[0]


@router.delete("/activities/{activity_id}", status_code=204, response_model=None)
def delete_activity(activity_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    activity = db.get(Activity, activity_id)
    if activity is not None and tenancy.in_own_center(db, activity.center_id):
        db.delete(activity)
        db.commit()


@router.post(
    "/centers/{center_id}/activities/from-manual/{manual_id}",
    response_model=ActivityOut,
    status_code=201,
)
def seed_activity_from_manual(
    center_id: uuid.UUID, manual_id: uuid.UUID, db: Session = Depends(get_db)
) -> ActivityOut:
    """既存マニュアルを「標準時間を持つアクティビティ」として取り込む。

    正味時間は動画のタイムスタンプから決定論的に推定（作業スパン＝動画長 −
    最初のステップ開始）。余裕率は normal(20%) 既定で std_sec を導出する。
    """
    _get_center(db, center_id)
    tenancy.own_manual(db, manual_id, "manual not found")  # 自分の会社のマニュアルだけ
    stmt = (
        select(Manual)
        .where(Manual.id == manual_id)
        .options(selectinload(Manual.sections).selectinload(ManualSection.steps))
    )
    manual = db.execute(stmt).scalar_one_or_none()
    if manual is None:
        raise HTTPException(status_code=404, detail="manual not found")

    starts: list[float] = []
    for section in manual.sections:
        for step in section.steps:
            ts = step.timestamp_sec
            if isinstance(ts, (int, float)):
                starts.append(float(ts))
    starts.sort()

    duration = None
    job = db.get(Job, manual.job_id)
    if job is not None:
        video = db.get(Video, job.video_id)
        if video is not None and isinstance(video.duration_sec, (int, float)):
            duration = float(video.duration_sec)

    if duration is not None and starts:
        net = max(0.0, duration - starts[0])
    elif len(starts) >= 2:
        net = max(0.0, starts[-1] - starts[0])
    else:
        net = 0.0

    allowance = st_engine.DEFAULT_ALLOWANCE_PCT
    activity = Activity(
        center_id=center_id,
        code=None,
        name=manual.title,
        uom="オーダー",
        strain="normal",
        net_sec=round(net, 3),
        allowance_pct=allowance,
        std_sec=st_engine.standard_time(net, allowance),
        material_cost_jpy=0.0,
        source_manual_id=manual.id,
    )
    db.add(activity)
    db.commit()
    db.refresh(activity)
    return ActivityOut.model_validate(activity)


# --------------------------------------------------------------------------
# cost pools（費目）＋ charge rate
# --------------------------------------------------------------------------
@router.get("/centers/{center_id}/cost-pools", response_model=list[CostPoolOut])
def list_cost_pools(center_id: uuid.UUID, db: Session = Depends(get_db)) -> list[CostPoolOut]:
    _get_center(db, center_id)
    rows = db.execute(
        select(CostPool).where(CostPool.center_id == center_id).order_by(CostPool.created_at)
    ).scalars().all()
    return [CostPoolOut.model_validate(p) for p in rows]


@router.post("/centers/{center_id}/cost-pools", response_model=CostPoolOut, status_code=201)
def create_cost_pool(
    center_id: uuid.UUID, body: CostPoolCreate, db: Session = Depends(get_db)
) -> CostPoolOut:
    _get_center(db, center_id)
    pool = CostPool(
        center_id=center_id,
        kind=body.kind,
        name=body.name,
        amount_jpy=body.amount_jpy,
        period=body.period,
        alloc_basis=body.alloc_basis,
    )
    db.add(pool)
    db.commit()
    db.refresh(pool)
    return CostPoolOut.model_validate(pool)


@router.delete("/cost-pools/{pool_id}", status_code=204, response_model=None)
def delete_cost_pool(pool_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    pool = db.get(CostPool, pool_id)
    if pool is not None and tenancy.in_own_center(db, pool.center_id):
        db.delete(pool)
        db.commit()


@router.get("/centers/{center_id}/charge-rate", response_model=ChargeRateOut)
def get_charge_rate(center_id: uuid.UUID, db: Session = Depends(get_db)) -> ChargeRateOut:
    """時間単価と費目別配賦の内訳（W5。組み立ては ops_costing.charge_rate_out）。"""
    center = _get_center(db, center_id)
    return _charge_rate_out(db, center)


# --------------------------------------------------------------------------
# quotes（見積もり）
# --------------------------------------------------------------------------
def _price_lines(
    db: Session, center: Center, sheet: dict, *, broken: list[str] | None = None,
) -> tuple[list[quote_engine.PricedLine], list[str], list[str]]:
    """診断シートを展開し、センターのアクティビティ単価で価格付けする。

    W5: 単価は費目別配賦の結果（ops_shared.cost_context）。振り分けの数値が無ければ従来と同じ値。
    M1: 3つ目の戻り値は、使った作業のうち基準の回数が少なく単価が高く出ている作業の注記。
    ``broken`` を渡すと、使った作業のうち標準時間・資材費が壊れた値（inf など）の作業コードを入れる
    （TP-BH13-11）。
    """
    ctx = _cost_context(db, center)
    by_code: dict[str, Activity] = ctx.by_code
    broken_all = set(ctx.broken_codes())

    priced: list[quote_engine.PricedLine] = []
    missing: list[str] = []
    notes: list[str] = []
    for spec in quote_engine.expand_sheet(sheet):
        act = by_code.get(spec.code)
        if act is None:
            missing.append(spec.code)
            continue
        if broken is not None and spec.code in broken_all and spec.code not in broken:
            broken.append(spec.code)
        unit_rate = ctx.unit_cost(act)
        low = ctx.allocation.per_activity[str(act.id)].get("low_volume_note")
        if low and low not in notes:
            notes.append(low)
        priced.append(
            quote_engine.PricedLine(
                code=spec.code,
                label=act.name or spec.label,
                occurrences=spec.occurrences,
                unit_rate_jpy=unit_rate,
                std_sec=act.std_sec,
                activity_id=str(act.id),
            )
        )
    return priced, missing, notes


def _result_to_out(
    center_id: uuid.UUID,
    customer: str | None,
    result: quote_engine.QuoteResult,
    *,
    quote_id: uuid.UUID | None = None,
    created_at=None,
    notes: list[str] | None = None,
) -> QuoteOut:
    return QuoteOut(
        id=quote_id,
        center_id=center_id,
        customer=customer,
        per_unit_cost_jpy=result.per_unit_cost_jpy,
        per_unit_price_jpy=result.per_unit_price_jpy,
        total_jpy=result.total_jpy,
        monthly_qty=result.monthly_qty,
        margin_pct=result.margin_pct,
        sga_pct=result.sga_pct,
        work_cost_per_unit_jpy=result.work_cost_per_unit_jpy,
        storage_per_unit_jpy=result.storage_per_unit_jpy,
        shipping_per_unit_jpy=result.shipping_per_unit_jpy,
        cost_ratio=result.cost_ratio,
        cost_ratio_ok=result.cost_ratio_ok,
        cost_ratio_band=quote_engine.cost_ratio_band(result.cost_ratio),
        lines=[
            QuoteLineOut(
                activity_id=uuid.UUID(l.activity_id) if l.activity_id else None,
                code=l.code,
                label=l.label,
                occurrences=l.occurrences,
                unit_rate_jpy=l.unit_rate_jpy,
                planned_sec=l.planned_sec,
                amount_jpy=l.amount_jpy,
                std_sec=l.std_sec,
            )
            for l in result.lines
        ],
        missing_codes=result.missing_codes,
        created_at=created_at,
        notes=list(notes or []),
    )


@router.post("/centers/{center_id}/quotes", response_model=QuoteOut, status_code=201)
def create_quote(
    center_id: uuid.UUID, body: QuoteRequest, db: Session = Depends(get_db)
) -> QuoteOut:
    center = _get_center(db, center_id)
    sheet = body.model_dump()
    # W4: 意味の誤りは 400（形の誤りは QuoteRequest で 422）。
    mix_error = quote_engine.validate_pack_mix(sheet.get("pack_mix") or {})
    if mix_error:
        raise HTTPException(status_code=400, detail=mix_error)
    if body.monthly_qty <= 0:
        raise HTTPException(status_code=400, detail="月の出荷数を入力してください")
    broken: list[str] = []
    priced, missing, price_notes = _price_lines(db, center, sheet, broken=broken)
    if broken:
        # 原因は作業の値。「出荷数・保管・配送を確かめて」と返すと、入力を直しても作れない（TP-BH13-11）
        codes = "・".join(sorted(broken))
        raise HTTPException(
            status_code=400,
            detail=(f"作業 {codes} の標準時間か資材費が壊れた値（無限大など）のため、見積を計算できません。"
                    "作業の［編集］で標準時間を入れ直してください"),
        )
    result = quote_engine.compute_quote(
        priced,
        monthly_qty=body.monthly_qty,
        storage_units=body.storage_units,
        storage_unit_price_jpy=body.storage_unit_price_jpy,
        shipping_jpy_per_unit=body.shipping_jpy_per_unit,
        sga_pct=body.sga_pct,
        margin_pct=body.margin_pct,
        cargo_value_per_unit_jpy=body.cargo_value_per_unit_jpy,
        missing_codes=missing,
    )
    # 合計が有限でなければ保存しない（保存すると以後の見積履歴が JSON にできず 500。TP-BH6-07）
    if not all(math.isfinite(v) for v in (
        result.per_unit_cost_jpy, result.per_unit_price_jpy, result.total_jpy,
        *(l.amount_jpy for l in result.lines),
    )) or (result.cost_ratio is not None and not math.isfinite(result.cost_ratio)):
        raise HTTPException(
            status_code=400,
            detail="金額が大きすぎて計算できません。出荷数・保管・配送の数字を確かめてください",
        )

    quote = Quote(
        center_id=center_id,
        customer=body.customer,
        sheet_json=sheet,
        per_unit_cost_jpy=result.per_unit_cost_jpy,
        per_unit_price_jpy=result.per_unit_price_jpy,
        total_jpy=result.total_jpy,
        margin_pct=result.margin_pct,
        cost_ratio=result.cost_ratio,
        monthly_qty=result.monthly_qty,
        missing_codes=list(result.missing_codes),
    )
    for i, l in enumerate(result.lines, start=1):
        quote.lines.append(
            QuoteLine(
                activity_id=uuid.UUID(l.activity_id) if l.activity_id else None,
                code=l.code,
                line_no=i,
                label=l.label,
                occurrences=l.occurrences,
                unit_rate_jpy=l.unit_rate_jpy,
                planned_sec=l.planned_sec,
                amount_jpy=l.amount_jpy,
                std_sec=l.std_sec,
            )
        )
    db.add(quote)
    db.commit()
    db.refresh(quote)
    return _result_to_out(
        center_id, body.customer, result, quote_id=quote.id, created_at=quote.created_at,
        notes=price_notes,
    )


@router.get("/centers/{center_id}/quotes", response_model=list[QuoteOut])
def list_quotes(center_id: uuid.UUID, db: Session = Depends(get_db)) -> list[QuoteOut]:
    _get_center(db, center_id)
    rows = db.execute(
        select(Quote)
        .where(Quote.center_id == center_id)
        .order_by(Quote.created_at.desc())
        .options(selectinload(Quote.lines))
    ).scalars().all()
    return _quote_rows_to_out(db, list(rows))


@router.get("/quotes/{quote_id}", response_model=QuoteOut)
def get_quote(quote_id: uuid.UUID, db: Session = Depends(get_db)) -> QuoteOut:
    quote = db.execute(
        select(Quote).where(Quote.id == quote_id).options(selectinload(Quote.lines))
    ).scalar_one_or_none()
    tenancy.owned_via_center(db, quote, "見積もりが見つかりません")
    return _quote_rows_to_out(db, [quote])[0]


# --------------------------------------------------------------------------
# ④ WMS連携（AI柔軟マッピング）
# --------------------------------------------------------------------------
def _wms_propose_mapping(headers: list[str], sample_rows: list[dict]) -> tuple[dict, str]:
    """列マッピングを推定する。

    LLM（Claude）が使える場合は ヘッダ＋サンプル行 を見せて対応付けさせ、
    取りこぼしはヒューリスティックで補完する。LLM未設定/失敗時は完全に
    ヒューリスティックへフォールバックする（鍵無しでも動く＝graceful degrade）。
    戻り値: (mapping, "llm" | "heuristic")
    """
    llm_ready = _HAVE_ANTHROPIC and bool(settings.ANTHROPIC_API_KEY)
    if not llm_ready:
        return wms_engine.heuristic_mapping(headers), "heuristic"
    try:
        import anthropic

        client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)
        lines = ["ヘッダ: " + " | ".join(headers)]
        for i, row in enumerate(sample_rows[:8], 1):
            lines.append(f"行{i}: " + " | ".join(str(row.get(h, "")) for h in headers))
        user = "次のCSVの列を正準フィールドに対応付けてください。\n\n" + "\n".join(lines)
        resp = client.messages.create(
            model=settings.ANTHROPIC_MODEL,
            max_tokens=1024,
            system=wms_engine.mapping_instruction(),
            tools=[{
                "name": "emit_mapping",
                "description": "正準フィールド → 元列名 の対応を返す",
                "input_schema": wms_engine.mapping_tool_schema(),
            }],
            tool_choice={"type": "tool", "name": "emit_mapping"},
            messages=[{"role": "user", "content": user}],
        )
        raw = None
        for block in resp.content:
            if getattr(block, "type", None) == "tool_use":
                raw = block.input
                break
        if isinstance(raw, dict):
            mapping = wms_engine.normalize_llm_mapping(raw, headers)
            if not any(mapping.values()):
                return wms_engine.heuristic_mapping(headers), "heuristic"
            heur = wms_engine.heuristic_mapping(headers)
            for k, v in mapping.items():
                if v is None and heur.get(k):
                    mapping[k] = heur[k]
            return mapping, "llm"
    except Exception:  # noqa: BLE001 - degrade to heuristic on any LLM error
        log.warning("WMS LLM mapping failed; using heuristic", exc_info=True)
    return wms_engine.heuristic_mapping(headers), "heuristic"


def _json_finite(obj) -> bool:
    """obj を JSON にできる（inf・NaN を含まない）か。"""
    try:
        json.dumps(obj, allow_nan=False)
        return True
    except (TypeError, ValueError):
        return False


_BROKEN_SUMMARY_WARNING = (
    "数値の異常：この取込の集計に壊れた値（無限大など）が入っているため、集計を出していません。"
    "作業の標準時間・資材費を直してから、取込を消して入れ直してください。"
)


def _broken_activity_warning(codes: list[str]) -> str:
    return (f"数値の異常：作業 {'・'.join(codes)} の標準時間か資材費が壊れた値（無限大など）のため、"
            "原価に入れていません。作業の［編集］で正しい値を入れ直してから、取り込み直してください。")


def _wms_import_out(imp: WmsImport, *, preview: list | None = None) -> WmsImportOut:
    summary_json = imp.summary_json or {}
    workload = summary_json.get("workload")
    abc = summary_json.get("abc") or []
    warnings: list[str] = []
    # 対策前（TP-BH10-07）に保存された inf 入りの集計は出さない。出すと応答を JSON にできず、
    # 一覧が毎回 500 になって画面から取込を消せない。
    if workload and not _json_finite(workload):
        workload = None
        warnings.append(_BROKEN_SUMMARY_WARNING)
    if not _json_finite(abc):
        abc = []
    if workload and workload.get("broken_codes"):
        warnings.append(_broken_activity_warning(list(workload["broken_codes"])))
    skipped = summary_json.get("skipped") or []
    skipped_count = summary_json.get("skipped_count")
    if not isinstance(skipped_count, int):
        skipped_count = len(skipped)
    return WmsImportOut(
        id=imp.id, center_id=imp.center_id, filename=imp.filename,
        encoding=imp.encoding, delimiter=imp.delimiter, row_count=imp.row_count,
        status=imp.status, mapped_by=imp.mapped_by, mapping=imp.mapping_json or {},
        summary=WmsSummaryOut.model_validate(workload) if workload else None,
        abc=[AbcRowOut.model_validate(x) for x in abc],
        preview=list(preview or []),
        created_at=imp.created_at,
        file_sha256=imp.file_sha256,
        is_duplicate=imp.status == DUPLICATE_STATUS,
        # 先頭 WMS_SKIPPED_MAX 件だけ返す（対策前に全件を保存した取込も。TP-BH10-08）
        skipped=[WmsSkippedOut.model_validate(x) for x in skipped[: wms_engine.WMS_SKIPPED_MAX]],
        skipped_count=skipped_count,
        warnings=warnings,
    )


@router.post("/centers/{center_id}/wms-imports", response_model=WmsImportOut, status_code=201)
async def import_wms(
    center_id: uuid.UUID,
    file: UploadFile = File(...),
    allow_duplicate: bool = Query(False),
    db: Session = Depends(get_db),
) -> WmsImportOut:
    """任意WMSの出荷書き出し（CSV/TSV/テキスト）を取り込み、AIで列を対応付けて
    正規化・集計する。②で登録済みの標準時間に紐付けて延べ工数・原価とABCを返す。

    W7: バイト列の SHA-256 を保存する。同じセンターに同じファイル（重複扱いでない取込）が
    あれば 409。``allow_duplicate=true`` なら status='duplicate' で記録だけ残し、集計から外す。
    """
    center = _get_center(db, center_id)
    # 大きさの上限を超えたら解釈する前に 413（ほかの CSV 取込と同じ。TP-BH15-05）
    data = await _read_upload_limited(file, _WMS_CSV_MAX_BYTES)
    sha = hashlib.sha256(data).hexdigest()
    prev = db.execute(
        select(WmsImport).where(WmsImport.center_id == center_id)
        .where(WmsImport.file_sha256 == sha)
        .where(WmsImport.status != DUPLICATE_STATUS)
        .order_by(WmsImport.created_at)
    ).scalars().first()
    if prev is not None and not allow_duplicate:
        # 取込日時は日本時間に直してから日付にする（created_at は UTC で返る。TP-BH3-07）
        prev_at = _to_jst(prev.created_at)
        when = prev_at.strftime("%Y-%m-%d") if prev_at else "以前"
        raise HTTPException(
            status_code=409,
            detail=f"同じファイルを {when} に取り込み済みです。二重に数えないよう取り込みませんでした。",
        )
    # 行番号はファイルの実際の行（空行・改行入りの欄も数える。TP-BH10-03）
    # 上限より1行多く読んだところで止める（打ち切ったかがわかる。全行を dict にしない。TP-BH15-05）
    headers, rows, encoding, delimiter, lines = wms_engine.parse_delimited_lines(
        data, max_rows=_WMS_MAX_ROWS
    )
    if not headers:
        raise HTTPException(status_code=400, detail="ファイルを解釈できませんでした（空 or 非対応形式）")

    truncated = len(rows) > _WMS_MAX_ROWS
    rows = rows[:_WMS_MAX_ROWS]
    lines = lines[:_WMS_MAX_ROWS]
    mapping, mapped_by = _wms_propose_mapping(headers, rows)
    if not (mapping.get("item_code") and mapping.get("qty")):
        raise HTTPException(
            status_code=400,
            detail="商品コードと数量の列が見つかりません。見出しを「出荷日,商品コード,数量」にしてください",
        )
    # 数量が読めない・有限でない・大きすぎる行は保存せず、行番号と理由を返す（TP-BH9-06・08）。
    skipped: list[dict] = []
    records = wms_engine.apply_mapping(rows, mapping, skipped=skipped, lines=lines)

    # W5: 単価は費目別配賦（上乗せ分は資材費に足して渡す。エンジンは変えない）。
    # 壊れた値（inf・NaN）の作業は workload_inputs に入らない。未登録（missing）とは分けて知らせる
    # （TP-BH10-07）。
    ctx = _cost_context(db, center)
    workload = wms_engine.compute_workload(
        records, ctx.workload_inputs(), ctx.allocation.time_rate_jpy
    )
    broken = [c for c in ctx.broken_codes() if c in set(workload.get("missing_codes") or [])]
    if broken:
        workload["missing_codes"] = [c for c in workload["missing_codes"] if c not in broken]
        workload["broken_codes"] = broken
    abc = wms_engine.compute_abc(records)
    if not _json_finite(workload):
        # 時間単価などが壊れていても保存しない（本番 Postgres の JSONB は Infinity を受け付けない）
        raise HTTPException(
            status_code=400,
            detail="数値の異常：時間単価か作業の値が壊れていて集計できません。費目と作業の値を直してください",
        )

    imp = WmsImport(
        center_id=center_id, filename=file.filename, encoding=encoding,
        delimiter=delimiter, row_count=len(records),
        status=DUPLICATE_STATUS if prev is not None else "done",
        mapped_by=mapped_by, mapping_json=mapping,
        summary_json={"workload": workload, "abc": abc, "truncated": truncated,
                      "skipped": skipped[: wms_engine.WMS_SKIPPED_MAX],
                      "skipped_count": len(skipped)},
        file_sha256=sha,
    )
    db.add(imp)
    db.flush()
    _persist_shipments(db, imp.id, center_id, records)
    try:
        ext = (
            file.filename.rsplit(".", 1)[-1]
            if file.filename and "." in file.filename else "csv"
        )
        get_storage().save_bytes(wms_source_key(str(imp.id), ext), data)
    except Exception:  # noqa: BLE001 - raw archival is best-effort
        log.warning("WMS raw file store failed", exc_info=True)
    db.commit()
    db.refresh(imp)
    return _wms_import_out(imp, preview=records[:10])


@router.get("/centers/{center_id}/wms-imports", response_model=list[WmsImportOut])
def list_wms_imports(center_id: uuid.UUID, db: Session = Depends(get_db)) -> list[WmsImportOut]:
    _get_center(db, center_id)
    rows = db.execute(
        select(WmsImport).where(WmsImport.center_id == center_id).order_by(WmsImport.created_at.desc())
    ).scalars().all()
    return [_wms_import_out(i) for i in rows]


@router.get("/wms-imports/{import_id}", response_model=WmsImportOut)
def get_wms_import(import_id: uuid.UUID, db: Session = Depends(get_db)) -> WmsImportOut:
    imp = tenancy.owned_via_center(db, db.get(WmsImport, import_id), "取込が見つかりません")
    return _wms_import_out(imp)


# --------------------------------------------------------------------------
# ⑤ ロケーション最適化（スロッティング）
# --------------------------------------------------------------------------
@router.get("/centers/{center_id}/locations", response_model=list[LocationOut])
def list_locations(center_id: uuid.UUID, db: Session = Depends(get_db)) -> list[LocationOut]:
    _get_center(db, center_id)
    rows = db.execute(
        select(Location).where(Location.center_id == center_id).order_by(Location.io_distance)
    ).scalars().all()
    return [LocationOut.model_validate(x) for x in rows]


@router.post("/centers/{center_id}/locations", response_model=LocationOut, status_code=201)
def create_location(
    center_id: uuid.UUID, body: LocationCreate, db: Session = Depends(get_db)
) -> LocationOut:
    _get_center(db, center_id)
    loc = Location(center_id=center_id, **body.model_dump())
    db.add(loc)
    db.commit()
    db.refresh(loc)
    return LocationOut.model_validate(loc)


@router.patch("/locations/{location_id}", response_model=LocationOut)
def patch_location(
    location_id: uuid.UUID, body: LocationPatch, db: Session = Depends(get_db)
) -> LocationOut:
    loc = tenancy.owned_via_center(db, db.get(Location, location_id), "棚が見つかりません")
    for field_name, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(loc, field_name, value)
    db.commit()
    db.refresh(loc)
    return LocationOut.model_validate(loc)


@router.delete("/locations/{location_id}", status_code=204, response_model=None)
def delete_location(location_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    loc = db.get(Location, location_id)
    if loc is not None and tenancy.in_own_center(db, loc.center_id):
        db.delete(loc)
        db.commit()


@router.post("/centers/{center_id}/slotting", response_model=SlottingOut)
def compute_slotting(
    center_id: uuid.UUID, body: SlottingRequest, db: Session = Depends(get_db)
) -> SlottingOut:
    """出荷実績（WMS取込）とロケーションから、COIに基づく最適配置と移動削減を算出する。

    ハード制約（危険物）を満たしつつ高頻度品を出荷口近くへ配置し、期待移動量の削減率、
    および現配置があれば純便益>0 のリスロッティング移動を返す。

    W9（設計書 §11）:
      - 現配置: ``current`` の指定が最優先（request）。無ければ出荷明細の棚番の最頻値から自動で
        作る（wms。``auto_current=False`` で止める）。どちらも無ければ none（従来どおり）。
      - 現配置があれば比較の基準は「現配置」、無ければ「品目コード順の素朴配置」。
      - 頻度の基準（qty=出荷数 / lines=出荷回数）と期間（出荷日・両端を含む）を選べる。
      - 品目マスタの容積を COI の分子に、危険物区分を棚との照合に使う（未登録は 1.0・区分なし）。
      - 移し替えの損得は、頻度を集計日数（暦日）で割った1日あたりの回数 × 効果を見る日数で出す。
    """
    center = _get_center(db, center_id)
    f = parse_date_param(body.date_from)
    t = parse_date_param(body.date_to)
    if f and t and f > t:
        raise HTTPException(status_code=400, detail="開始日が終了日より後になっています。期間を直してください")

    locs, locations = slot_locations(db, center_id)
    if not locs:
        raise HTTPException(status_code=400, detail="ロケーションが未登録です。先に棚を登録してください。")

    # 出荷頻度は WMS 取込実績（shipment_lines。重複取込は除く）から商品別に集計。
    records = shipment_records(db, center_id, date_from=f, date_to=t)
    freqs = slotting_engine.item_frequencies(records, basis=body.frequency_basis)
    if not freqs:
        if f or t:
            raise HTTPException(
                status_code=400,
                detail="指定した期間に出荷実績がありません。期間を広げてください。",
            )
        raise HTTPException(
            status_code=400,
            detail="出荷実績がありません。先にWMSデータを取り込んでください。",
        )

    items, volume_items = slot_items(
        freqs, item_master_map(db, center_id), slotting_engine.item_storage_types(records)
    )
    today = ship_dates.today_jst()
    # 日数は「指定した期間 ∩ 実際に出荷がある期間」（TP-BH6-06）。期間を指定したときは、
    # 絞る前の出荷日で「実際に出荷がある期間」を決める
    span = shipment_day_records(db, center_id) if (f or t) else None
    period_days = slotting_engine.period_days_of(
        records, f.isoformat() if f else None, t.isoformat() if t else None, today=today,
        span_records=span,
    )
    # TP-BH11-06: 1日あたりの回数と効果を見る日数は稼働日でそろえる（平日だけの短い期間で効果を多めに出さない）
    work_days, week_days = slotting_engine.period_work_days_of(
        records, f.isoformat() if f else None, t.isoformat() if t else None, today=today,
        span_records=span,
    )
    # 9999/12/31・1900/1/1 などありえない出荷日は集計日数に入れず、知らせる（TP-BH5-04・11）
    _, ignored_days = slotting_engine.ignored_ship_days(records, today=today)
    warnings = [ship_dates.ignored_dates_warning(ignored_days)] if ignored_days else []

    current = None
    source = "none"
    derived = None
    if body.current:
        current = body.current
        source = "request"
    elif body.auto_current:
        derived = slotting_engine.derive_current_placement(records, locations)
        if derived.current:
            current = derived.current
            source = "wms"

    proposal = slotting_engine.build_proposal(
        items, locations,
        current=current,
        hourly_rate_jpy=center.hourly_rate_jpy,
        sec_per_distance=body.sec_per_distance,
        move_cost_jpy=body.move_cost_jpy,
        horizon_days=body.horizon_days,
        compare_with_current=source != "none",
        period_days=period_days,
        period_work_days=work_days,
        work_days_per_week=week_days,
    )
    unmatched = derived.unmatched if derived is not None else []
    proposal.update(
        current_source=source,
        current_matched=(
            derived.matched if derived is not None
            else (proposal["current_covered"] if source == "request" else 0)
        ),
        current_unmatched=unmatched[:200],
        current_unmatched_count=len(unmatched),
        current_missing=derived.missing if derived is not None else 0,
        volume_source="master" if volume_items else "default",
        volume_items=volume_items,
        warnings=warnings + proposal.get("warnings", []),
        params={
            "frequency_basis": body.frequency_basis,
            "date_from": f.isoformat() if f else None,
            "date_to": t.isoformat() if t else None,
            "sec_per_distance": body.sec_per_distance,
            "move_cost_jpy": body.move_cost_jpy,
            "horizon_days": body.horizon_days,
            "hourly_rate_jpy": float(center.hourly_rate_jpy),
            "auto_current": body.auto_current,
            "period_days": period_days,
            "period_work_days": work_days,
            "work_days_per_week": week_days,
        },
    )
    return SlottingOut.model_validate(proposal)


# --------------------------------------------------------------------------
# ⑤ フロアマップ座標（I/O点からの距離で io_distance を再計算）
# --------------------------------------------------------------------------
def _floor_out(db: Session, center: Center) -> FloorLayoutOut:
    io = (center.layout_json or {}).get("io") or {}
    locs = db.execute(
        select(Location).where(Location.center_id == center.id).order_by(Location.io_distance)
    ).scalars().all()
    return FloorLayoutOut(
        io_x=io.get("x"), io_y=io.get("y"),
        locations=[LocationOut.model_validate(x) for x in locs],
    )


@router.get("/centers/{center_id}/floor", response_model=FloorLayoutOut)
def get_floor(center_id: uuid.UUID, db: Session = Depends(get_db)) -> FloorLayoutOut:
    return _floor_out(db, _get_center(db, center_id))


@router.put("/centers/{center_id}/floor", response_model=FloorLayoutOut)
def save_floor(
    center_id: uuid.UUID, body: FloorLayoutRequest, db: Session = Depends(get_db)
) -> FloorLayoutOut:
    """棚の座標とI/O点を保存し、各棚の io_distance をユークリッド距離で再計算する。"""
    center = _get_center(db, center_id)
    by_id = {str(loc.id): loc for loc in db.execute(
        select(Location).where(Location.center_id == center_id)
    ).scalars().all()}
    # 先に全部の距離を計算し、有限で上限内かを確かめてから保存する（TP-BH7-12。inf を保存すると
    # 棚一覧・フロア・棚最適化が毎回 500 になる）
    planned = []
    for pos in body.locations:
        loc = by_id.get(str(pos.id))
        if loc is None:
            continue
        dist = round(math.hypot(pos.x - body.io_x, pos.y - body.io_y), 3)
        if not math.isfinite(dist) or dist > IO_DISTANCE_MAX:
            raise HTTPException(
                status_code=400,
                detail=f"棚 {loc.code} の出入口からの距離が大きすぎます。座標を直してください",
            )
        planned.append((loc, pos, dist))
    for loc, pos, dist in planned:
        loc.x = pos.x
        loc.y = pos.y
        loc.io_distance = dist
    center.layout_json = {"io": {"x": body.io_x, "y": body.io_y}}
    db.commit()
    db.refresh(center)
    return _floor_out(db, center)


# --------------------------------------------------------------------------
# ⑦ 動線ヒートマップ（出荷頻度 × ロケーションの空間ヒート）
# --------------------------------------------------------------------------
@router.get("/centers/{center_id}/heatmap", response_model=HeatmapOut)
def get_heatmap(
    center_id: uuid.UUID,
    mode: Literal["optimized", "current"] = Query("optimized"),
    db: Session = Depends(get_db),
) -> HeatmapOut:
    """各ロケーションの出荷頻度（出荷数）を空間ヒートとして返す。

    mode=optimized（既定）: 最適配置（品目マスタの容積・区分を反映）を前提にした頻度。
    mode=current（W9）: 出荷明細の棚番（最頻値）で決めた今の置き方の頻度。同じ棚に複数品目が
    あれば合計し、ランクはその棚で一番よく出る品目のもの。現状と提案を見比べるために使う。
    """
    center = _get_center(db, center_id)
    locs, slot_locs = slot_locations(db, center_id)
    records = shipment_records(db, center_id)
    freqs = slotting_engine.item_frequencies(records, basis="qty")
    items, _ = slot_items(
        freqs, item_master_map(db, center_id), slotting_engine.item_storage_types(records)
    )
    slotting_engine.rank_items(items)

    by_loc: dict[str, tuple[float, str]] = {}
    if mode == "current":
        derived = slotting_engine.derive_current_placement(records, slot_locs)
        loc_id = {l.code: str(l.id) for l in locs}
        best: dict[str, float] = {}
        for it in items:
            code = derived.location_by_item.get(it.code)
            if code is None:
                continue
            lid = loc_id[code]
            total, rank = by_loc.get(lid, (0.0, ""))
            if it.frequency > best.get(lid, -1.0):
                best[lid] = it.frequency
                rank = it.rank
            by_loc[lid] = (total + it.frequency, rank)
    else:
        placements, _ = slotting_engine.assign(items, slot_locs)
        for p in placements:
            total, rank = by_loc.get(p["location_id"], (0.0, p["rank"]))
            by_loc[p["location_id"]] = (total + p["frequency"], rank)

    io = (center.layout_json or {}).get("io") or {}
    cells = []
    max_f = 0.0
    for l in locs:
        f, rank = by_loc.get(str(l.id), (0.0, ""))
        max_f = max(max_f, f)
        cells.append({
            "location_id": str(l.id), "code": l.code, "x": l.x, "y": l.y,
            "io_distance": float(l.io_distance), "frequency": float(f), "rank": rank,
        })
    return HeatmapOut(
        cells=cells, max_frequency=max_f, io_x=io.get("x"), io_y=io.get("y"), mode=mode,
    )


# --------------------------------------------------------------------------
# ⑧ 配送ルート最適化（ハバサイン + 最近傍 + 2-opt。外部API不使用）
# --------------------------------------------------------------------------
@router.post("/route-optimize", response_model=RouteOut)
def route_optimize(body: RouteRequest) -> RouteOut:
    stops = [route_engine.Stop(name=s.name, lat=s.lat, lng=s.lng) for s in body.stops]
    depot = min(max(0, body.depot_index), len(stops) - 1)

    # Google Maps キーがあれば実道路の距離・所要時間を使う。現行の Routes API を
    # 優先し、旧 Distance Matrix API → 直線距離（ハバサイン）の順にフォールバック。
    matrix = duration = None
    source = "haversine"
    key = settings.GOOGLE_MAPS_API_KEY
    if key:
        gm = route_engine.routes_api_matrix(stops, key)
        if gm is not None:
            matrix, duration = gm
            source = "google_routes"
        else:
            gm = route_engine.google_distance_matrix(stops, key)
            if gm is not None:
                matrix, duration = gm
                source = "google_legacy"

    result = route_engine.optimize(
        stops,
        depot_index=depot,
        vehicles=body.vehicles,
        speed_kmph=body.speed_kmph,
        service_min_per_stop=body.service_min_per_stop,
        matrix=matrix,
        duration_matrix=duration,
        distance_source=source,
    )
    return RouteOut.model_validate(result)


# --------------------------------------------------------------------------
# ⑨ 日次オペレーション・ダッシュボード（WMS実績横断 + 異常検知）
# --------------------------------------------------------------------------
def _period(date_from: Optional[str], date_to: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """期間クエリを 'YYYY-MM-DD' にそろえる（不正は 400、開始＞終了も 400）。"""
    f = parse_date_param(date_from)
    t = parse_date_param(date_to)
    if f and t and f > t:
        raise HTTPException(status_code=400, detail="開始日が終了日より後になっています。期間を直してください")
    return (f.isoformat() if f else None, t.isoformat() if t else None)


def _shipment_records(db: Session, import_ids: list) -> tuple[list[dict], set]:
    """取込の出荷明細を正規化レコードに戻す（TP-BH14-02。本体は ops_shared.import_shipment_records）。"""
    return _import_shipment_records(db, import_ids)


@router.get("/centers/{center_id}/dashboard", response_model=DashboardOut)
def get_dashboard(
    center_id: uuid.UUID,
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    k_sigma: float = Query(2.0, ge=0.5, le=5.0, allow_inf_nan=False),
    ratio: Optional[float] = Query(None, ge=1.01, le=5.0, allow_inf_nan=False),
    db: Session = Depends(get_db),
) -> DashboardOut:
    """WMS取込の日別実績を横断集計し、生産性・単位原価・原価率と、平均±kσ の外れを返す。

    W7: 既定は ±2σ・倍率判定なし（旧版は 1.5σ＋1.25倍）。期間は両端を含む。
    重複取込（status='duplicate'）は集計しない。
    原価・時間は保存した出荷明細から今の作業・時給で出し直す（TP-BH14-02）。
    """
    center = _get_center(db, center_id)
    f, t = _period(date_from, date_to)
    imports = db.execute(
        select(WmsImport).where(WmsImport.center_id == center_id)
    ).scalars().all()
    rows: list[dict] = []
    broken_imports = 0
    live_ids = [imp.id for imp in imports if imp.status != DUPLICATE_STATUS]
    excluded = len(imports) - len(live_ids)
    # 原価・時間は、保存した出荷明細から「今の」作業・時給で出し直す（TP-BH14-02）。取込の時の
    # summary_json を使うと、あとで作業を登録しても時給を変えても原価が変わらなかった。
    records, with_lines = _shipment_records(db, live_ids)
    ctx = _cost_context(db, center)
    current = wms_engine.compute_workload(records, ctx.workload_inputs(), ctx.allocation.time_rate_jpy)
    if _json_finite(current.get("by_date", [])):
        rows.extend(current.get("by_date", []))
    else:
        broken_imports += len(with_lines)
    missing = list(current.get("missing_codes") or [])
    broken_codes = [c for c in ctx.broken_codes() if c in set(missing)]
    missing = [c for c in missing if c not in broken_codes]
    for imp in imports:
        if imp.status == DUPLICATE_STATUS or imp.id in with_lines:
            continue
        # 明細が残っていない取込（対策前の古い取込など）は、取り込んだ時の集計を使う
        workload = (imp.summary_json or {}).get("workload") or {}
        if not _json_finite(workload.get("by_date", [])):
            # 対策前に保存された inf 入りの集計は外して知らせる（TP-BH10-07）
            broken_imports += 1
            continue
        for d in workload.get("by_date", []):
            rows.append(d)
    merged = dashboard_engine.merge_daily(rows)
    daily = dashboard_engine.filter_days(list(merged.values()), f, t)
    revenue: dict[str, float] = {}
    broken: list[str] = []
    for r in db.execute(
        select(DailyRevenue).where(DailyRevenue.center_id == center_id)
    ).scalars().all():
        amt = float(r.amount_jpy) if r.amount_jpy is not None else math.nan
        # 対策前に保存された inf・NaN の売上は計算から外して知らせる（TP-BH9-07。O3 と同じ考え方）
        if not math.isfinite(amt):
            # 警告は選んだ期間の日だけ（期間の外の日は計算に入らない。TP-BH10-04）
            if (f is None or r.date >= f) and (t is None or r.date <= t):
                broken.append(r.date)
            continue
        revenue[r.date] = amt
    result = dashboard_engine.build_dashboard(
        daily, revenue_by_date=revenue, k_sigma=k_sigma, ratio=ratio
    )
    warnings: list[str] = []
    if broken:
        days = "・".join(sorted(broken)[:5]) + (f" ほか{len(broken) - 5}日" if len(broken) > 5 else "")
        warnings.append(
            f"数値の異常：{days} の売上が壊れた値（無限大など）で保存されていたため、"
            "物流費率の計算から外しています。売上を入れ直してください。"
        )
    if broken_imports:
        warnings.append(
            f"数値の異常：取込 {broken_imports} 件の集計に壊れた値（無限大など）があるため、集計から外しています。"
            "WMS の画面でその取込を消して、入れ直してください。"
        )
    if missing:
        warnings.append(
            f"標準時間が未登録のため原価に入っていない作業があります：{', '.join(missing)}"
            "（見積もり画面②で登録すると反映されます）"
        )
    if broken_codes:
        warnings.append(
            f"数値の異常：作業 {'・'.join(broken_codes)} の標準時間か資材費が壊れた値（無限大など）のため、"
            "原価に入れていません。作業の［編集］で正しい値を入れ直してください。"
        )
    if result.get("implausible_dates"):
        warnings.append(
            ship_dates.ignored_dates_warning(
                [d for d in (ship_dates.parse_day(x) for x in result["implausible_dates"]) if d],
                what="平均と外れの判定",
            )
        )
    result.update(date_from=f, date_to=t, excluded_duplicate_imports=excluded, warnings=warnings)
    return DashboardOut.model_validate(result)


@router.get("/centers/{center_id}/revenue", response_model=list[RevenueRowOut])
def list_revenue(
    center_id: uuid.UUID,
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> list[RevenueRowOut]:
    """日次売上の一覧（W7: 期間で絞れる。両端を含む）。"""
    _get_center(db, center_id)
    f, t = _period(date_from, date_to)
    q = select(DailyRevenue).where(DailyRevenue.center_id == center_id)
    if f:
        q = q.where(DailyRevenue.date >= f)
    if t:
        q = q.where(DailyRevenue.date <= t)
    rows = db.execute(q.order_by(DailyRevenue.date)).scalars().all()
    return [RevenueRowOut(date=r.date, amount_jpy=r.amount_jpy) for r in rows]


@router.put("/centers/{center_id}/revenue", response_model=list[RevenueRowOut])
def put_revenue(
    center_id: uuid.UUID, body: RevenuePut, db: Session = Depends(get_db)
) -> list[RevenueRowOut]:
    """日次売上/請求を upsert する（原価率＝原価÷売上 の算出に使う）。

    本文の中に同じ日付が2回あれば 400（保存しない）。そのまま足すと UNIQUE (center_id, date) に
    当たって 500 になる（TP-BH2-12）。
    """
    _get_center(db, center_id)
    seen: set[str] = set()
    dups: list[str] = []
    for row in body.rows:
        if row.date in seen and row.date not in dups:
            dups.append(row.date)
        seen.add(row.date)
    if dups:
        rest = f" ほか{len(dups) - 1}件" if len(dups) > 1 else ""
        raise HTTPException(
            status_code=400,
            detail=f"同じ日付が2回あります: {dups[0]}{rest}。1日1行にしてください",
        )
    existing = {
        r.date: r
        for r in db.execute(
            select(DailyRevenue).where(DailyRevenue.center_id == center_id)
        ).scalars().all()
    }
    for row in body.rows:
        if row.date in existing:
            existing[row.date].amount_jpy = row.amount_jpy
        else:
            db.add(DailyRevenue(center_id=center_id, date=row.date, amount_jpy=row.amount_jpy))
    db.commit()
    rows = db.execute(
        select(DailyRevenue).where(DailyRevenue.center_id == center_id).order_by(DailyRevenue.date)
    ).scalars().all()
    return [RevenueRowOut(date=r.date, amount_jpy=r.amount_jpy) for r in rows]
