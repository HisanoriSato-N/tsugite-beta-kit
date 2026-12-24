"""W2 段4 需要予測の API（prefix ``/forecast``。設計書 §5）。

    GET    /api/forecast/centers/{cid}/items ..................... 品目＋在庫・発注パラメータ
    PUT    /api/forecast/centers/{cid}/items/{item_code} ......... パラメータ保存（upsert）
    DELETE /api/forecast/centers/{cid}/items/{item_code} ......... パラメータ削除（204・冪等）
    POST   /api/forecast/centers/{cid}/inventory ................. 在庫CSV取込（UTF-8/CP932）
    GET    /api/forecast/centers/{cid}/inventory ................. 在庫の取込値
    GET    /api/forecast/centers/{cid}/promos .................... 販促一覧
    POST   /api/forecast/centers/{cid}/promos .................... 販促追加（月曜へ丸める）
    DELETE /api/forecast/promos/{pid} ............................ 販促削除（204・冪等）
    POST   /api/forecast/centers/{cid}/run ....................... 全品目の予測
    GET    /api/forecast/centers/{cid}/items/{item_code}/detail .. 品目詳細（グラフ用）

item_code は {item_code:path} で受ける。Starlette は %2F を「/」に戻してから経路を照合するため、
「AB/12」のような商品コードが普通のパス引数では 404（英語の Not Found）になる。
    GET    /api/forecast/centers/{cid}/report .................... 荷主向け提案レポート

計算は ``engines/forecast.py``（純粋関数）。結果は保存せず都度計算する（棚最適化などと同じ）。
外部 API・LLM は使わない。
"""
from __future__ import annotations

import math
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import tenancy
from ..db import (
    Activity,
    Center,
    ForecastItemParams,
    InventorySnapshot,
    PromoEvent,
    Shipment,
    ShipmentLine,
    get_db,
)
from ..engines import forecast as fe
from ..engines import wms as wms_engine
from ..engines.jp_holidays import holiday_label
from ..schemas_forecast import (
    BacktestOut,
    BacktestPointOut,
    ForecastAccuracyOut,
    ForecastItemDetailOut,
    ForecastItemOut,
    ForecastItemParamsIn,
    ForecastItemSummaryOut,
    ForecastPointOut,
    ForecastReportOut,
    ForecastRunIn,
    ForecastRunOut,
    HistoryPointOut,
    InventoryImportOut,
    InventoryRowOut,
    LaborWeekOut,
    OnOrderOut,
    PromoIn,
    PromoOut,
    SkippedRowOut,
)
from ..text_clean import clean_code
from . import ops_shared
from .ops_shared import active_import_filter, get_center, parse_date_param, shipment_records

router = APIRouter(prefix="/forecast", tags=["forecast"])

_INVENTORY_MAX_ROWS = 200_000
_NO_ITEM_MSG = "この品目の出荷データがありません"
# 荷主向けレポートで予測する品目数の上限（1品目およそ5ミリ秒。1,000品目で約5秒。TP-BH6-04）
REPORT_MAX_ITEMS = 1000
_UOM_TO_PICK = {"PL": "PICK-PALLET", "CS": "PICK-CASE", "BL": "PICK-CASE", "PC": "PICK-PIECE"}


def _today() -> date:
    """日本時間の今日（サーバーは UTC。予測から外す「先の出荷日」の基準。TP-BH4-06）。"""
    return datetime.now(timezone(timedelta(hours=9))).date()


def _service_level(v: int) -> int:
    if v not in fe.Z_SERVICE:
        raise HTTPException(status_code=422, detail="サービス水準は 90・95・98 のどれかにしてください")
    return v


# --------------------------------------------------------------------------
# 読み出しの部品
# --------------------------------------------------------------------------
def _params_rows(db: Session, cid: uuid.UUID) -> dict[str, ForecastItemParams]:
    return {
        r.item_code: r
        for r in db.execute(
            select(ForecastItemParams).where(ForecastItemParams.center_id == cid)
        ).scalars()
    }


def _inventory_index(db: Session, cid: uuid.UUID):
    """(最新の在庫 {品目: (日付, 数)}, 欠品日 {品目: [日付]})。在庫0以下か欠品フラグを欠品とする。

    今日＋14日より先・1990年より前の日付の行（取込の対策より前に保存された打ち間違い）は、
    最新の在庫にも欠品日にも使わない（TP-BH6-08）。
    """
    today = _today()
    latest: dict[str, tuple[str, float]] = {}
    stockouts: dict[str, list[date]] = {}
    rows = db.execute(
        select(InventorySnapshot.item_code, InventorySnapshot.date,
               InventorySnapshot.on_hand, InventorySnapshot.stockout)
        .where(InventorySnapshot.center_id == cid)
    ).all()
    for code, d, qty, so in rows:
        if not fe.inventory_date_ok(fe.parse_iso(d), today=today):
            continue
        if code not in latest or d > latest[code][0]:
            latest[code] = (d, float(qty or 0.0))
        if so or (qty is not None and qty <= 0):
            dd = fe.parse_iso(d)
            if dd is not None:
                stockouts.setdefault(code, []).append(dd)
    return latest, stockouts


def _promo_list(db: Session, cid: uuid.UUID) -> list[tuple[Optional[str], date, float]]:
    out = []
    for p in db.execute(select(PromoEvent).where(PromoEvent.center_id == cid)).scalars():
        d = fe.parse_iso(p.week_start)
        if d is not None:
            out.append((p.item_code, d, float(p.intensity or 0.0)))
    return out


_FORECAST_CODES = frozenset(set(_UOM_TO_PICK.values()) | {"PACK"})


def _std_sec_by_code(db: Session, cid: uuid.UUID, broken: Optional[list[str]] = None) -> dict[str, float]:
    """作業コード → 標準時間（秒）。

    壊れた値（inf・NaN。O1 より前に保存された値）の作業は入れない。入れると必要人時が inf になり、
    予測・詳細・レポートが毎回 500 になる（JSON にできない）。外した作業のうち予測で使うコードは
    ``broken`` に入れて知らせる（WMS 取込の broken_codes と同じ扱い。TP-BH13-05）。
    """
    out: dict[str, float] = {}
    seen: set[str] = set()
    # 同じコードが複数あれば先に作った方（見積の ops_shared.cost_context と同じ。TP-BH8-01）
    for a in db.execute(select(Activity).where(Activity.center_id == cid)
                        .order_by(Activity.created_at)).scalars():
        if not a.code or a.code in seen or a.std_sec is None:
            continue
        seen.add(a.code)
        try:
            v = float(a.std_sec)
        except (TypeError, ValueError):
            v = math.nan
        if not math.isfinite(v):
            if broken is not None and a.code in _FORECAST_CODES:
                broken.append(a.code)
            continue
        out[a.code] = v
    if broken is not None:
        broken.sort()
    return out


def _broken_std_warning(codes: list[str]) -> str:
    return (f"数値の異常：作業 {'・'.join(codes)} の標準時間が壊れた値です。必要人時の計算に入れていません。"
            "作業の［編集］で標準時間を入れ直してください。")


def _sec_per_unit(uom: str, row: Optional[ForecastItemParams], std: dict[str, float]) -> Optional[float]:
    """1単位の作業秒: パラメータ → 荷姿のピッキング＋PACK の標準時間 → None（=60秒で計算）。"""
    if row is not None and row.sec_per_unit is not None and row.sec_per_unit > 0:
        return float(row.sec_per_unit)
    parts = [std[c] for c in (_UOM_TO_PICK.get(uom, "PICK-PIECE"), "PACK") if c in std]
    return round(sum(parts), 4) if parts else None


def _as_of_from_series(series: dict) -> Optional[date]:
    """予測開始週（最後の週の次の週。全品目で週の並びは同じ。engines.forecast.run_forecast の as_of_week）。"""
    for s in series.values():
        if s.weeks:
            return s.weeks[-1] + timedelta(weeks=1)
    return None


def _current_as_of(db: Session, center_id: uuid.UUID) -> Optional[date]:
    """期間を指定しない予測の予測開始週（入荷予定の「◯週後」の基準。出荷がなければ None）。"""
    records = shipment_records(db, center_id, None, None)
    records, _, _ = fe.drop_future_rows(records, today=_today())
    records, _, _ = fe.drop_old_rows(records, today=_today())
    _, series = fe.weekly_series(records, drop_partial_last_week=True)
    return _as_of_from_series(series)


def _on_order_split(
    row: Optional[ForecastItemParams], as_of: Optional[date],
) -> tuple[list[tuple[int, float, Optional[str]]], list[tuple[int, float, Optional[str]]]]:
    """入荷予定を (今の予測開始週から何週後, 数量, 入荷の週) に直し、まだ先のものと過ぎたものに分ける。

    保存するときに入荷の週（arrival_week = 保存した時の予測開始週 + ◯週）を持たせ、予測のたびに
    今の予測開始週から数え直す（TP-BH17-05。相対の週数のままだと、出荷を取り込んで週が進むたびに
    入荷が先へずれ、いつまでも届かない）。入荷の週が予測開始週かそれより前（0週後以下）になったものは
    「過ぎた」として予測に入れず、知らせる（届いた分は在庫CSVの手持ちに入るので、二重に数えない）。
    入荷の週を持たない古い行は、今までどおり week_offset をそのまま使う。
    """
    future: list[tuple[int, float, Optional[str]]] = []
    past: list[tuple[int, float, Optional[str]]] = []
    for o in (row.on_order_json if row is not None else None) or []:
        try:
            w = int(o.get("week_offset"))
            q = float(o.get("qty") or 0.0)
        except (TypeError, ValueError, AttributeError):
            continue
        arrival: Optional[date] = None
        raw = o.get("arrival_week")
        if isinstance(raw, str):
            try:
                arrival = date.fromisoformat(raw)
            except ValueError:
                arrival = None
        if arrival is not None and as_of is not None:
            w = (arrival - as_of).days // 7
            if w < 1:
                past.append((w, q, arrival.isoformat()))
                continue
        future.append((w, q, arrival.isoformat() if arrival is not None else None))
    return future, past


def _on_order(row: Optional[ForecastItemParams], as_of: Optional[date] = None) -> list[tuple[int, float]]:
    return [(w, q) for w, q, _a in _on_order_split(row, as_of)[0]]


def _past_on_order_warning(past: list[tuple[int, float, Optional[str]]]) -> str:
    parts = "・".join(f"{a}の週に{q:,.0f}" for _w, q, a in past)
    return (f"入荷予定（{parts}）は予定の週になったか過ぎたため、予測に入れていません。"
            "届いていれば在庫CSVを取り込み、まだなら入荷予定を入れ直してください")


def _item_params(row: Optional[ForecastItemParams], latest: Optional[tuple[str, float]],
                 as_of: Optional[date] = None) -> fe.ItemParams:
    if row is not None and row.on_hand is not None:
        on_hand: Optional[float] = float(row.on_hand)
    elif latest is not None:
        on_hand = latest[1]
    else:
        on_hand = None
    return fe.ItemParams(
        on_hand=on_hand,
        on_order=_on_order(row, as_of),
        lead_time_weeks=int(row.lead_time_weeks) if row is not None else 2,
        lot_size=float(row.lot_size) if row is not None and row.lot_size else 1.0,
        unit_price_jpy=row.unit_price_jpy if row is not None else None,
        sec_per_unit=row.sec_per_unit if row is not None else None,
    )


def _item_out(
    code: str, *, row: Optional[ForecastItemParams], latest: Optional[tuple[str, float]],
    name: Optional[str] = None, uom: Optional[str] = None, total: float = 0.0,
    last: Optional[str] = None, has_shipments: bool = False, as_of: Optional[date] = None,
) -> ForecastItemOut:
    if row is not None and row.on_hand is not None:
        on_hand, src = float(row.on_hand), "params"
    elif latest is not None:
        on_hand, src = latest[1], "inventory"
    else:
        on_hand, src = None, "none"
    future, past = _on_order_split(row, as_of)
    return ForecastItemOut(
        item_code=code,
        item_name=(row.item_name if row is not None and row.item_name else name),
        uom=uom,
        has_params=row is not None,
        has_shipments=has_shipments,
        total_qty=round(total, 2),
        last_ship_date=last,
        on_hand=on_hand,
        on_hand_source=src,
        params_on_hand=row.on_hand if row is not None else None,
        latest_inventory_date=latest[0] if latest else None,
        latest_inventory_qty=latest[1] if latest else None,
        on_order=[OnOrderOut(week_offset=w, qty=q, arrival_week=a) for w, q, a in future],
        on_order_past=[OnOrderOut(week_offset=w, qty=q, arrival_week=a) for w, q, a in past],
        lead_time_weeks=int(row.lead_time_weeks) if row is not None else 2,
        lot_size=float(row.lot_size) if row is not None else 1.0,
        unit_price_jpy=row.unit_price_jpy if row is not None else None,
        sec_per_unit=row.sec_per_unit if row is not None else None,
        updated_at=row.updated_at if row is not None else None,
    )


def _shipment_items(db: Session, cid: uuid.UUID, code: Optional[str] = None) -> dict[str, dict]:
    """出荷実績の品目別まとめ {品目: {name, uom, total, last}}（荷姿は行数の多いもの）。"""
    q = (
        select(ShipmentLine.item_code, ShipmentLine.uom, func.count(),
               func.sum(ShipmentLine.qty), func.max(Shipment.ship_date),
               func.max(ShipmentLine.item_name))
        .join(Shipment, ShipmentLine.shipment_id == Shipment.id)
        .where(Shipment.center_id == cid)
        .where(active_import_filter(cid))   # W7: 重複取込を外す
        .where(ShipmentLine.item_code.is_not(None))
        .group_by(ShipmentLine.item_code, ShipmentLine.uom)
    )
    if code is not None:
        q = q.where(ShipmentLine.item_code == code)
    out: dict[str, dict] = {}
    for item, uom, n, total, last, name in db.execute(q).all():
        e = out.setdefault(item, {"name": None, "uom": None, "n": -1, "total": 0.0, "last": None})
        e["total"] += float(total or 0.0)
        if last and (e["last"] is None or last > e["last"]):
            e["last"] = last
        if name and not e["name"]:
            e["name"] = name
        if n > e["n"]:
            e["n"], e["uom"] = n, uom
    return out


# --------------------------------------------------------------------------
# 予測の本体（run / detail / report で共通）
# --------------------------------------------------------------------------
def _compute(
    db: Session, center: Center, *, service_level: int, horizon: int, backtest: int = 13,
    date_from: Optional[date] = None, date_to: Optional[date] = None,
    item_codes: Optional[list[str]] = None, max_items: int = 200,
    missing_item_status: int = 400,
):
    cid = center.id
    records = shipment_records(db, cid, date_from, date_to)
    # 今日より大きく先の出荷日（9999/12/31・打ち間違い）は系列に入れない（500・予測0を防ぐ。TP-BH4-06）
    records, future_dropped, future_example = fe.drop_future_rows(records, today=_today())
    # ありえない古い出荷日（1900/1/1・0001/01/01）も系列に入れない（TP-BH5-12）
    records, old_dropped, old_example = fe.drop_old_rows(records, today=_today())
    # 途中までの最終週は外す（水曜までの週を1週分と数えると予測が下に偏る。TP-BH1-06）
    _, series = fe.weekly_series(records, date_from=date_from, date_to=date_to,
                                 drop_partial_last_week=True)
    if item_codes is not None and missing_item_status == 404:
        if not any(c in series for c in item_codes):
            raise HTTPException(status_code=404, detail=_NO_ITEM_MSG)
    rows = _params_rows(db, cid)
    latest, stockouts = _inventory_index(db, cid)
    series = fe.attach_signals(series, horizon=horizon, stockout_dates=stockouts,
                               promos=_promo_list(db, cid))
    as_of = _as_of_from_series(series)
    params = {c: _item_params(rows.get(c), latest.get(c), as_of) for c in series}
    broken_std: list[str] = []
    std = _std_sec_by_code(db, cid, broken_std)
    sec_map = {}
    for c, s in series.items():
        v = _sec_per_unit(s.uom, rows.get(c), std)
        if v is not None:
            sec_map[c] = v
    try:
        run = fe.run_forecast(
            series, params, service_level=service_level, horizon=horizon,
            backtest_weeks=backtest, max_items=max_items, item_codes=item_codes,
            sec_per_unit_by_code=sec_map,
        )
    except fe.ForecastInputError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if future_dropped:
        run.warnings.append(fe.future_rows_warning(future_dropped, future_example))
    if old_dropped:
        run.warnings.append(fe.old_rows_warning(old_dropped, old_example))
    if broken_std:
        msg = _broken_std_warning(broken_std)
        run.warnings.append(msg)
    # 入荷の週になった・過ぎた入荷予定は予測に入れていないことを知らせる（TP-BH17-05）
    past_codes: list[str] = []
    for it in run.items:
        past = _on_order_split(rows.get(it.item_code), as_of)[1]
        if past:
            it.warnings.append(_past_on_order_warning(past))
            past_codes.append(it.item_code)
    if past_codes:
        shown = "・".join(past_codes[:5]) + ("ほか" if len(past_codes) > 5 else "")
        run.warnings.append(
            f"入荷予定の週になったか過ぎた品目があります（{shown}。{len(past_codes)}品目）。予測には入れていません。"
            "届いていれば在庫CSVを取り込み、まだなら品目の設定で入荷予定を入れ直してください")
    return run, rows, latest


def _summary(it: fe.ItemForecast) -> ForecastItemSummaryOut:
    sw = it.stockout_week
    return ForecastItemSummaryOut(
        item_code=it.item_code, item_name=it.item_name, uom=it.uom, abc_rank=it.abc_rank,
        pattern=it.classification.type,
        pattern_label=fe.PATTERN_LABELS[it.classification.type],
        method=it.method, method_label=it.method_label,
        wape=it.wape, fva=it.fva, fva_baseline=it.fva_baseline, next4_qty=it.next4_qty,
        on_hand=it.params.on_hand, weeks_of_cover=it.plan.weeks_of_cover,
        stockout_week=sw.isoformat() if sw else None,
        reorder_point=it.plan.reorder_point, safety_stock=it.plan.safety_stock,
        order_qty=it.plan.order_qty, status=it.plan.status,
        status_label=fe.STATUS_LABELS[it.plan.status],
        masked_weeks=it.clean.stockout_weeks, capped_weeks=it.clean.capped,
        warnings=list(it.warnings),
    )


# --------------------------------------------------------------------------
# 品目パラメータ
# --------------------------------------------------------------------------
@router.get("/centers/{center_id}/items", response_model=list[ForecastItemOut])
def list_items(center_id: uuid.UUID, db: Session = Depends(get_db)) -> list[ForecastItemOut]:
    """出荷実績のある品目＋パラメータだけ登録した品目（パラメータ未登録は既定値で返す）。"""
    get_center(db, center_id)
    ship = _shipment_items(db, center_id)
    rows = _params_rows(db, center_id)
    latest, _ = _inventory_index(db, center_id)
    codes = sorted(set(ship) | set(rows), key=lambda c: (-ship.get(c, {}).get("total", 0.0), c))
    as_of = _current_as_of(db, center_id) if any(r.on_order_json for r in rows.values()) else None
    return [
        _item_out(c, row=rows.get(c), latest=latest.get(c), name=ship.get(c, {}).get("name"),
                  uom=ship.get(c, {}).get("uom"), total=ship.get(c, {}).get("total", 0.0),
                  last=ship.get(c, {}).get("last"), has_shipments=c in ship, as_of=as_of)
        for c in codes
    ]


@router.put("/centers/{center_id}/items/{item_code:path}", response_model=ForecastItemOut)
def put_item(
    center_id: uuid.UUID, item_code: str, body: ForecastItemParamsIn, db: Session = Depends(get_db)
) -> ForecastItemOut:
    """品目の在庫・入荷予定・リードタイム・発注単位・単価・作業秒を保存する（upsert）。"""
    get_center(db, center_id)
    # NUL・制御文字を先に取り除いてから既存の行を探す（"A1\x00" は A1 の更新。TP-BH12-08）
    code = clean_code(item_code)
    if not code:
        raise HTTPException(status_code=400, detail="商品コードを入れてください")
    row = db.execute(
        select(ForecastItemParams).where(ForecastItemParams.center_id == center_id)
        .where(ForecastItemParams.item_code == code)
    ).scalars().first()
    if row is None:
        row = ForecastItemParams(center_id=center_id, item_code=code)
        db.add(row)
    row.item_name = body.item_name or row.item_name
    row.on_hand = body.on_hand
    # 入荷予定は、保存した時の予測開始週から数えた「入荷の週」も持つ（TP-BH17-05）。出荷がまだなく
    # 予測開始週が決まらないときは、今までどおり週数だけ（予測開始週から◯週後）
    as_of = _current_as_of(db, center_id) if body.on_order else None
    row.on_order_json = [
        {"week_offset": o.week_offset, "qty": o.qty,
         **({"arrival_week": (as_of + timedelta(weeks=o.week_offset)).isoformat()} if as_of else {})}
        for o in body.on_order
    ]
    row.lead_time_weeks = body.lead_time_weeks
    row.lot_size = body.lot_size
    row.unit_price_jpy = body.unit_price_jpy
    row.sec_per_unit = body.sec_per_unit
    row.updated_at = func.now()
    db.commit()
    db.refresh(row)
    ship = _shipment_items(db, center_id, code).get(code, {})
    latest, _ = _inventory_index(db, center_id)
    return _item_out(code, row=row, latest=latest.get(code), name=ship.get("name"),
                     uom=ship.get("uom"), total=ship.get("total", 0.0), last=ship.get("last"),
                     has_shipments=bool(ship), as_of=as_of)


@router.delete("/centers/{center_id}/items/{item_code:path}", status_code=204)
def delete_item(center_id: uuid.UUID, item_code: str, db: Session = Depends(get_db)) -> Response:
    """パラメータだけを消す（出荷実績・在庫は消さない）。無くても 204。"""
    if not tenancy.in_own_center(db, center_id):  # 他社のセンターは「無いもの」と同じ（何も消さない）
        return Response(status_code=204)
    row = db.execute(
        select(ForecastItemParams).where(ForecastItemParams.center_id == center_id)
        .where(ForecastItemParams.item_code == clean_code(item_code))
    ).scalars().first()
    if row is not None:
        db.delete(row)
        db.commit()
    return Response(status_code=204)


# --------------------------------------------------------------------------
# 在庫CSV
# --------------------------------------------------------------------------
@router.post("/centers/{center_id}/inventory", response_model=InventoryImportOut, status_code=201)
async def import_inventory(
    center_id: uuid.UUID, file: UploadFile = File(...), db: Session = Depends(get_db)
) -> InventoryImportOut:
    """在庫CSV（日付・商品コード・在庫数・任意で欠品フラグ）を取り込む。同じ品目×日付は上書き。"""
    get_center(db, center_id)
    data = await ops_shared.read_upload_limited(file, ops_shared.INVENTORY_CSV_MAX_BYTES)  # TP-BH12-09
    headers, rows, encoding, _delim = wms_engine.parse_delimited(data)
    if not headers:
        raise HTTPException(status_code=400, detail="ファイルを読めませんでした。CSV か TSV を選んでください")
    mapping = fe.map_inventory_columns(headers)
    if not (mapping["date"] and mapping["item_code"] and mapping["on_hand"]):
        raise HTTPException(
            status_code=400,
            detail="日付・商品コード・在庫数の列が見つかりません。見出しを「日付,商品コード,在庫数」にしてください",
        )
    if len(rows) > _INVENTORY_MAX_ROWS:
        raise HTTPException(
            status_code=400,
            detail=f"行が多すぎます（{_INVENTORY_MAX_ROWS:,}行まで）。期間を分けて取り込んでください",
        )
    good, skipped = fe.normalize_inventory_rows(rows, mapping, today=_today())
    if not good:
        raise HTTPException(
            status_code=400,
            detail="取り込める行がありませんでした。日付・商品コード・在庫数の中身を確かめてください",
        )
    codes = {g["item_code"] for g in good}
    existing = {
        (r.item_code, r.date): r
        for r in db.execute(
            select(InventorySnapshot).where(InventorySnapshot.center_id == center_id)
            .where(InventorySnapshot.item_code.in_(codes))
        ).scalars()
    }
    inserted = updated = 0
    for g in good:
        r = existing.get((g["item_code"], g["date"]))
        if r is None:
            db.add(InventorySnapshot(center_id=center_id, item_code=g["item_code"], date=g["date"],
                                     on_hand=g["on_hand"], stockout=g["stockout"], source="csv"))
            inserted += 1
        else:
            r.on_hand, r.stockout, r.source = g["on_hand"], g["stockout"], "csv"
            updated += 1
    db.commit()
    dates = sorted(g["date"] for g in good)
    return InventoryImportOut(
        filename=file.filename, encoding=encoding, rows_read=len(rows), imported=len(good),
        inserted=inserted, updated=updated, items=len(codes),
        stockout_rows=sum(1 for g in good if g["stockout"] or g["on_hand"] <= 0),
        date_from=dates[0], date_to=dates[-1], mapping=mapping, skipped=len(skipped),
        skipped_rows=[SkippedRowOut(**s) for s in skipped[:20]],
    )


@router.get("/centers/{center_id}/inventory", response_model=list[InventoryRowOut])
def list_inventory(
    center_id: uuid.UUID,
    item_code: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    limit: int = Query(2000, ge=1, le=20000),
    db: Session = Depends(get_db),
) -> list[InventoryRowOut]:
    """在庫の取込値（新しい日付順）。"""
    get_center(db, center_id)
    d_from, d_to = parse_date_param(date_from), parse_date_param(date_to)
    q = select(InventorySnapshot).where(InventorySnapshot.center_id == center_id)
    if item_code:
        q = q.where(InventorySnapshot.item_code == item_code)
    if d_from:
        q = q.where(InventorySnapshot.date >= d_from.isoformat())
    if d_to:
        q = q.where(InventorySnapshot.date <= d_to.isoformat())
    q = q.order_by(InventorySnapshot.date.desc(), InventorySnapshot.item_code).limit(limit)
    return [
        InventoryRowOut(item_code=r.item_code, date=r.date, on_hand=r.on_hand,
                        stockout=r.stockout, source=r.source)
        for r in db.execute(q).scalars()
    ]


# --------------------------------------------------------------------------
# 販促
# --------------------------------------------------------------------------
def _promo_out(p: PromoEvent, rounded_from: Optional[str] = None) -> PromoOut:
    return PromoOut(id=p.id, center_id=p.center_id, item_code=p.item_code,
                    week_start=p.week_start, intensity=p.intensity, note=p.note,
                    created_at=p.created_at, rounded_from=rounded_from)


@router.get("/centers/{center_id}/promos", response_model=list[PromoOut])
def list_promos(center_id: uuid.UUID, db: Session = Depends(get_db)) -> list[PromoOut]:
    get_center(db, center_id)
    rows = db.execute(
        select(PromoEvent).where(PromoEvent.center_id == center_id)
        .order_by(PromoEvent.week_start, PromoEvent.item_code)
    ).scalars().all()
    return [_promo_out(p) for p in rows]


@router.post("/centers/{center_id}/promos", response_model=PromoOut, status_code=201)
def create_promo(center_id: uuid.UUID, body: PromoIn, db: Session = Depends(get_db)) -> PromoOut:
    """販促を追加する（過去=実績、未来=予定）。月曜以外の日付はその週の月曜に丸めて保存する。"""
    get_center(db, center_id)
    d = parse_date_param(body.week_start)
    if d is None:
        raise HTTPException(status_code=400, detail="販促の週（日付）を入れてください")
    monday = fe.week_start(d)
    p = PromoEvent(
        center_id=center_id, item_code=(body.item_code or "").strip() or None,
        week_start=monday.isoformat(), intensity=body.intensity,
        note=(body.note or "").strip() or None,
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return _promo_out(p, rounded_from=d.isoformat() if monday != d else None)


@router.delete("/promos/{promo_id}", status_code=204)
def delete_promo(promo_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    p = db.get(PromoEvent, promo_id)
    if p is not None and tenancy.in_own_center(db, p.center_id):  # 他社の販促は「無いもの」と同じ
        db.delete(p)
        db.commit()
    return Response(status_code=204)


# --------------------------------------------------------------------------
# 予測・詳細・レポート
# --------------------------------------------------------------------------
@router.post("/centers/{center_id}/run", response_model=ForecastRunOut)
def run(center_id: uuid.UUID, body: ForecastRunIn | None = None,
        db: Session = Depends(get_db)) -> ForecastRunOut:
    """全品目（直近26週の出荷数上位 max_items）の13週予測・在庫判定・必要人時。"""
    body = body or ForecastRunIn()
    center = get_center(db, center_id)
    d_from, d_to = parse_date_param(body.date_from), parse_date_param(body.date_to)
    if d_from and d_to and d_from > d_to:
        raise HTTPException(status_code=400, detail="期間の始まりが終わりより後になっています")
    result, _, _ = _compute(
        db, center, service_level=body.service_level, horizon=body.horizon_weeks,
        backtest=body.backtest_weeks, date_from=d_from, date_to=d_to,
        item_codes=body.item_codes, max_items=body.max_items,
    )
    return ForecastRunOut(
        as_of_week=result.as_of_week.isoformat(),
        history_weeks=result.history_weeks,
        service_level=body.service_level,
        horizon_weeks=body.horizon_weeks,
        weeks=[w.isoformat() for w in result.weeks],
        items=[_summary(it) for it in result.items],
        weekly_qty=result.weekly_qty,
        weekly_labor_hours=result.weekly_labor_hours,
        weekly_person_days=result.weekly_person_days,
        status_counts=result.status_counts,
        weighted_wape=result.weighted_wape,
        avg_fva=result.avg_fva,
        fva_baseline=result.fva_baseline,
        truncated_items=result.truncated_items,
        warnings=result.warnings,
        stockout_items=result.stockout_items,
    )


@router.get("/centers/{center_id}/items/{item_code:path}/detail", response_model=ForecastItemDetailOut)
def item_detail(
    center_id: uuid.UUID,
    item_code: str,
    service_level: int = Query(95),
    horizon_weeks: int = Query(13, ge=4, le=26),
    db: Session = Depends(get_db),
) -> ForecastItemDetailOut:
    """1品目の予測詳細（実績・学習値・欠品/抑制の印・予測と80%帯・在庫の見通し・手法比較）。"""
    sl = _service_level(service_level)
    center = get_center(db, center_id)
    result, rows, latest = _compute(
        db, center, service_level=sl, horizon=horizon_weeks, item_codes=[item_code],
        max_items=1, missing_item_status=404,
    )
    if not result.items:
        raise HTTPException(status_code=404, detail=_NO_ITEM_MSG)
    it = result.items[0]
    ship = _shipment_items(db, center_id, item_code).get(item_code, {})
    params = _item_out(item_code, row=rows.get(item_code), latest=latest.get(item_code),
                       name=ship.get("name") or it.item_name, uom=ship.get("uom") or it.uom,
                       total=ship.get("total", 0.0), last=ship.get("last"), has_shipments=True,
                       as_of=result.as_of_week)
    c = it.clean
    history = [
        HistoryPointOut(
            week=w.isoformat(), qty=qty, used_value=None if c.mask[i] else c.values[i],
            masked=c.mask[i], reason=c.reasons[i], promo=promo, holiday=holiday_label(w),
        )
        for i, (w, qty, promo) in enumerate(zip(it.weeks, it.raw_qty, it.history_promo))
    ]
    proj = it.plan.projected
    forecast = [
        ForecastPointOut(
            week=w.isoformat(), qty=it.forecast[h], lo80=it.lo80[h], hi80=it.hi80[h],
            promo=it.future_promo[h], projected_stock=proj[h] if h < len(proj) else None,
            holiday=holiday_label(w),
        )
        for h, w in enumerate(it.forecast_weeks)
    ]
    base = _summary(it)
    # 品目の詳細は品目の warnings を返すので、壊れた標準時間の知らせもここに足す（TP-BH13-05）
    base.warnings.extend(w for w in result.warnings if w.startswith("数値の異常：作業 ") and w not in base.warnings)
    cls = it.classification
    return ForecastItemDetailOut(
        **base.model_dump(),
        as_of_week=result.as_of_week.isoformat(),
        service_level=sl,
        history=history,
        forecast=forecast,
        backtest=[BacktestOut(**b) for b in it.backtest],
        backtest_available=it.backtest_available,
        backtest_window=[
            BacktestPointOut(week=p["week"].isoformat(), actual=p["actual"], predicted=p["predicted"])
            for p in it.backtest_window
        ],
        params=params,
        labor_hours=it.labor_hours,
        sec_per_unit=it.sec_per_unit,
        adi=None if cls.adi == float("inf") else round(cls.adi, 4),
        cv2=round(cls.cv2, 4),
        sigma=it.sigma,
        promo_coef=it.promo_coef,
        position=it.plan.position,
        lead_time_weeks=it.params.lead_time_weeks,
        lot_size=it.params.lot_size,
    )


@router.get("/centers/{center_id}/report", response_model=ForecastReportOut)
def report(
    center_id: uuid.UUID,
    service_level: int = Query(95),
    client_name: Optional[str] = Query(None, max_length=100),
    db: Session = Depends(get_db),
) -> ForecastReportOut:
    """荷主向け提案レポート（要点3つ・欠品リスク・発注提案・在庫過多・13週の人員計画・予測の確かさ）。"""
    sl = _service_level(service_level)
    center = get_center(db, center_id)
    # レポートは全品目が対象（既定の上位200品目に絞らない。TP-BH6-04）。それでも
    # REPORT_MAX_ITEMS を超える分は、build_report が見出しと注記で抜けた品目数を知らせる
    result, _, _ = _compute(db, center, service_level=sl, horizon=fe.H_DEFAULT,
                            max_items=REPORT_MAX_ITEMS)
    rep = fe.build_report(result, center_name=center.name,
                          client_name=(client_name or "").strip() or None, service_level=sl,
                          is_demo=center.demo_seed_version is not None)
    return ForecastReportOut(
        center_name=rep["center_name"],
        client_name=rep["client_name"],
        as_of_week=rep["as_of_week"].isoformat(),
        service_level=rep["service_level"],
        is_demo=rep["is_demo"],
        headline=rep["headline"],
        risks=[_summary(it) for it in rep["risks"]],
        orders=[_summary(it) for it in rep["orders"]],
        excess=[_summary(it) for it in rep["excess"]],
        labor_plan=[LaborWeekOut(**r) for r in rep["labor_plan"]],
        accuracy=ForecastAccuracyOut(**rep["accuracy"]),
        notes=rep["notes"],
        item_count=len(result.items),
        status_counts=result.status_counts,
        truncated_items=rep["truncated_items"],
        warnings=result.warnings,
        stockout_items=rep["stockout_items"],
    )
