"""段2 分析系の追加 API（W7。設計書 §9・§1.4）。

ops.py の肥大化を止めるため、W7 以降の分析まわりの新エンドポイントはここに置く。

    POST   /api/ops/centers/{cid}/revenue/upload?on_duplicate=error|sum ... 売上 CSV 取込
    DELETE /api/ops/centers/{cid}/revenue/{date} ......................... 売上を1日消す
    DELETE /api/ops/centers/{cid}/revenue?date_from=&date_to= ............ 売上を期間で消す
    DELETE /api/ops/wms-imports/{iid} .................................... WMS 取込を消す
    GET    /api/ops/centers/{cid}/abc?basis=qty|lines&date_from=&date_to=&top= ... W8 センター横断 ABC
    GET    /api/ops/centers/{cid}/items ......................................... W9 品目マスタ一覧
    PUT    /api/ops/centers/{cid}/items ......................................... W9 品目マスタ一括 upsert
    POST   /api/ops/centers/{cid}/items/upload .................................. W9 品目マスタ CSV
    DELETE /api/ops/centers/{cid}/items/{item_code} ............................. W9 品目マスタ1件削除

DELETE は 204・冪等（対象がなくても 204）。
"""
from __future__ import annotations

import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy import case, delete, func, select
from sqlalchemy.orm import Session

from .. import tenancy
from ..db import DailyRevenue, ItemMaster, Shipment, ShipmentLine, WmsImport, get_db
from ..engines import dashboard as dashboard_engine
from ..engines import ship_dates
from ..engines import slotting as slotting_engine
from ..engines import wms as wms_engine
from ..schemas import (
    AbcCenterOut,
    ItemMasterOut,
    ItemMasterPut,
    ItemMasterSkippedOut,
    ItemMasterUploadOut,
    RevenueSkippedOut,
    RevenueUploadOut,
)
from ..text_clean import clean_code
from . import ops_shared
from .ops_shared import (
    DATE_FORMAT_MSG,
    DUPLICATE_STATUS,
    get_center,
    item_master_map,
    parse_date_param,
    shipment_records,
)

router = APIRouter(prefix="/ops", tags=["ops"])

_REVENUE_MAX_ROWS = 100_000


def _dup_message(dups: list[str]) -> str:
    head = dups[0]
    rest = f" ほか{len(dups) - 1}件" if len(dups) > 1 else ""
    return (
        f"同じ日付が2回あります: {head}{rest}。"
        "1日1行にするか、「同じ日付は合計する」を選んでください"
    )


@router.post(
    "/centers/{center_id}/revenue/upload", response_model=RevenueUploadOut, status_code=201
)
async def upload_revenue(
    center_id: uuid.UUID,
    file: UploadFile = File(...),
    on_duplicate: Literal["error", "sum"] = Query("error"),
    db: Session = Depends(get_db),
) -> RevenueUploadOut:
    """売上 CSV（日付・売上/請求額。UTF-8 / CP932、カンマ / タブ）を取り込む。

    既にある日付は上書き（UNIQUE(center_id, date) の upsert）。ファイルの中で同じ日付が
    2回以上あれば 400（``on_duplicate=sum`` なら合計して取り込む）。読めない行は飛ばして
    行番号と理由を返す。
    """
    get_center(db, center_id)
    data = await ops_shared.read_upload_limited(file, ops_shared.REVENUE_CSV_MAX_BYTES)  # TP-BH12-09
    headers, rows, encoding, _delim = wms_engine.parse_delimited(data)
    if not headers:
        raise HTTPException(status_code=400, detail="ファイルを読めませんでした。CSV か TSV を選んでください")
    mapping = dashboard_engine.map_revenue_columns(headers)
    if not (mapping["date"] and mapping["amount"]):
        raise HTTPException(
            status_code=400,
            detail="日付と金額の列が見つかりません。見出しを「日付,売上」にしてください",
        )
    if len(rows) > _REVENUE_MAX_ROWS:
        raise HTTPException(
            status_code=400,
            detail=f"行が多すぎます（{_REVENUE_MAX_ROWS:,}行まで）。期間を分けて取り込んでください",
        )
    good, skipped, dups = dashboard_engine.parse_revenue_rows(rows, mapping)
    if dups and on_duplicate == "error":
        raise HTTPException(status_code=400, detail=_dup_message(dups))
    if not good:
        raise HTTPException(
            status_code=400,
            detail="取り込める行がありませんでした。日付と金額の中身を確かめてください",
        )
    amounts = dashboard_engine.sum_by_date(good)
    over = dashboard_engine.too_large_sums(amounts)
    if over:
        rest = f" ほか{len(over) - 1}件" if len(over) > 1 else ""
        raise HTTPException(
            status_code=400,
            detail=f"合計した金額が大きすぎます（1日1兆円まで）: {over[0]}{rest}。金額を確かめてください",
        )
    existing = {
        r.date: r
        for r in db.execute(
            select(DailyRevenue).where(DailyRevenue.center_id == center_id)
            .where(DailyRevenue.date.in_(list(amounts)))
        ).scalars()
    }
    inserted = updated = 0
    for d, amt in sorted(amounts.items()):
        row = existing.get(d)
        if row is None:
            db.add(DailyRevenue(center_id=center_id, date=d, amount_jpy=amt))
            inserted += 1
        else:
            row.amount_jpy = amt
            updated += 1
    db.commit()
    return RevenueUploadOut(
        rows_read=len(rows), inserted=inserted, updated=updated,
        skipped=[RevenueSkippedOut(**x) for x in skipped],
        duplicate_dates=dups, encoding=encoding,
        date_column=mapping["date"], amount_column=mapping["amount"],
    )


@router.delete("/centers/{center_id}/revenue/{day}", status_code=204, response_model=None)
def delete_revenue_day(
    center_id: uuid.UUID, day: str, db: Session = Depends(get_db)
) -> None:
    """売上を1日分消す（無くても 204）。"""
    if not dashboard_engine.validate_iso_date(day):
        raise HTTPException(status_code=400, detail=DATE_FORMAT_MSG)
    get_center(db, center_id)
    db.execute(
        delete(DailyRevenue).where(DailyRevenue.center_id == center_id)
        .where(DailyRevenue.date == day)
    )
    db.commit()


@router.delete("/centers/{center_id}/revenue", status_code=204, response_model=None)
def delete_revenue_range(
    center_id: uuid.UUID,
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> None:
    """売上を期間でまとめて消す（両端を含む。片側だけの指定も可。両方なしは 400）。"""
    f = parse_date_param(date_from)
    t = parse_date_param(date_to)
    if f is None and t is None:
        raise HTTPException(status_code=400, detail="消す期間を指定してください")
    if f and t and f > t:
        raise HTTPException(status_code=400, detail="開始日が終了日より後になっています。期間を直してください")
    get_center(db, center_id)
    q = delete(DailyRevenue).where(DailyRevenue.center_id == center_id)
    if f:
        q = q.where(DailyRevenue.date >= f.isoformat())
    if t:
        q = q.where(DailyRevenue.date <= t.isoformat())
    db.execute(q)
    db.commit()


@router.delete("/wms-imports/{import_id}", status_code=204, response_model=None)
def delete_wms_import(import_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    """WMS 取込を1件消す（出荷・出荷明細も一緒に消える。無くても 204）。

    本番 Postgres は FK の ON DELETE CASCADE で消えるが、行数が多い取込でも ORM で1行ずつ
    読み込まないよう、明細 → 出荷 → 取込の順に一括 DELETE する。

    集計に入っている取込（status != 'duplicate'）を消したとき、同じファイル（file_sha256）の
    写し（重複を承知で取り込んだ status='duplicate'）が残っていれば、いちばん古い写しを 'done'
    に戻す。戻さないと、取込一覧には写しが残るのにそのファイルの出荷がどの集計にも入らない。
    戻すのは1件だけなので、残ったデータは1回分だけ数える。
    """
    imp = db.get(WmsImport, import_id)
    if imp is None or not tenancy.in_own_center(db, imp.center_id):  # 他社の取込は「無いもの」と同じ
        return None
    promote = None
    if imp.status != DUPLICATE_STATUS and imp.file_sha256:
        promote = db.execute(
            select(WmsImport).where(WmsImport.center_id == imp.center_id)
            .where(WmsImport.file_sha256 == imp.file_sha256)
            .where(WmsImport.status == DUPLICATE_STATUS)
            .where(WmsImport.id != imp.id)
            .order_by(WmsImport.created_at, WmsImport.id)
        ).scalars().first()
    ship_ids = select(Shipment.id).where(Shipment.import_id == import_id)
    db.execute(delete(ShipmentLine).where(ShipmentLine.shipment_id.in_(ship_ids)))
    db.execute(delete(Shipment).where(Shipment.import_id == import_id))
    db.execute(delete(WmsImport).where(WmsImport.id == import_id))
    if promote is not None:
        promote.status = "done"
    db.commit()


# --------------------------------------------------------------------------
# W8: センター横断の ABC（設計書 §10）
# --------------------------------------------------------------------------
@router.get("/centers/{center_id}/abc", response_model=AbcCenterOut)
def get_center_abc(
    center_id: uuid.UUID,
    basis: Literal["qty", "lines"] = Query("qty"),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    top: Optional[int] = Query(None, ge=1, le=5000),
    db: Session = Depends(get_db),
) -> AbcCenterOut:
    """センターの全取込を通した ABC（数量基準 ``qty`` / ヒット数＝出荷行数基準 ``lines``）。

    期間は出荷日で絞る（両端を含む）。重複取込（status='duplicate'）は入れない（W7 の
    ``shipment_records``）。データがなければ 200 で空（rows=[]、item_count=0）。
    top は表の行数だけを絞る（要約・パレート・3×3 は全品目で出す）。
    """
    f = parse_date_param(date_from)
    t = parse_date_param(date_to)
    if f and t and f > t:
        raise HTTPException(status_code=400, detail="開始日が終了日より後になっています。期間を直してください")
    get_center(db, center_id)
    records = shipment_records(db, center_id, date_from=f, date_to=t)
    result = wms_engine.compute_abc_center(records, basis=basis, top=top)
    dates = {r["ship_date"] for r in records if dashboard_engine.validate_iso_date(r.get("ship_date"))}
    # 9999/12/31・1900/1/1 などありえない出荷日は「集計した期間」に入れない（準備状況・棚最適化と同じ
    # ship_dates.split_plausible。TP-BH13-09）。出荷数・回数には入れたまま、知らせだけ出す
    days = [d for d in (ship_dates.parse_day(x) for x in dates) if d is not None]
    kept, ignored = ship_dates.split_plausible(days, today=ship_dates.today_jst())
    warnings: list[str] = []
    if ignored:
        ex = "・".join(sorted(d.isoformat() for d in ignored)[:3])
        warnings.append(f"出荷日がありえない日付（{ex}）の行があります。集計した期間から外しました。"
                        "日付を確かめてください")
    if result.get("no_code_lines"):
        # 棚最適化・需要予測と同じく、商品コードが空の行は構成比に入れない（TP-BH16-03）
        warnings.append(f"商品コードが空の出荷が{result['no_code_lines']:,}行"
                        f"（{result['no_code_qty']:,.0f}個）あります。ランクと構成比には入れていません")
    excluded = db.execute(
        select(func.count()).select_from(WmsImport)
        .where(WmsImport.center_id == center_id)
        .where(WmsImport.status == DUPLICATE_STATUS)
    ).scalar_one()
    result.update(
        center_id=center_id,
        date_from=f.isoformat() if f else None,
        date_to=t.isoformat() if t else None,
        first_date=min(kept).isoformat() if kept else None,
        last_date=max(kept).isoformat() if kept else None,
        excluded_duplicate_imports=int(excluded),
        warnings=warnings,
    )
    return AbcCenterOut.model_validate(result)



# --------------------------------------------------------------------------
# W9: 品目マスタ（容積・危険物区分。設計書 §11）
# --------------------------------------------------------------------------
_ITEM_MAX_ROWS = 5000


def _clean_flags(flags: Optional[str]) -> Optional[str]:
    """区分を「カンマ区切り・重複なし・昇順」にそろえる（空は None）。"""
    joined = ",".join(sorted(slotting_engine.parse_flags(flags)))
    return joined or None


def _item_list(db: Session, center_id: uuid.UUID) -> list[ItemMasterOut]:
    """出荷実績のある品目と品目マスタを合わせた一覧（出荷回数の多い順 → 商品コード順）。"""
    stats = {
        code: (int(lines or 0), float(qty or 0.0), name)
        for code, lines, qty, name in db.execute(
            # 出荷回数は数量が0より大きい行だけを数える（ABC・棚最適化の lines と同じ。返品・訂正の行は 数えない。TP-BH19-05）
            select(ShipmentLine.item_code,
                   func.coalesce(func.sum(case((ShipmentLine.qty > 0, 1), else_=0)), 0),
                   func.sum(ShipmentLine.qty),
                   func.min(ShipmentLine.item_name))
            .join(Shipment, ShipmentLine.shipment_id == Shipment.id)
            .where(Shipment.center_id == center_id)
            .where(Shipment.import_id.in_(
                select(WmsImport.id).where(WmsImport.center_id == center_id)
                .where(WmsImport.status != DUPLICATE_STATUS)
            ))
            .where(ShipmentLine.item_code.is_not(None))
            .group_by(ShipmentLine.item_code)
        ).all()
        if code
    }
    masters = item_master_map(db, center_id)
    out: list[ItemMasterOut] = []
    for code in set(stats) | set(masters):
        lines, qty, name = stats.get(code, (0, 0.0, None))
        m = masters.get(code)
        out.append(ItemMasterOut(
            item_code=code,
            item_name=(m.item_name if m is not None and m.item_name else name),
            unit_volume=m.unit_volume if m is not None else None,
            hazard_flags=m.hazard_flags if m is not None else None,
            registered=m is not None,
            lines=lines, qty=qty,
            updated_at=m.updated_at if m is not None else None,
        ))
    out.sort(key=lambda r: (-r.lines, r.item_code))
    return out


def _upsert_items(db: Session, center_id: uuid.UUID, rows: list[dict]) -> int:
    """item_code で upsert する（UNIQUE(center_id, item_code)）。更新した行の updated_at を進める。

    unit_volume・hazard_flags は行にキーがあるときだけ書く（PUT は常にキーあり＝上書き。CSV は列があるときだけ）。
    """
    masters = item_master_map(db, center_id)
    for r in rows:
        m = masters.get(r["item_code"])
        if m is None:
            m = ItemMaster(center_id=center_id, item_code=r["item_code"])
            db.add(m)
            masters[r["item_code"]] = m
        m.item_name = r.get("item_name") or m.item_name   # 品名は空で送っても消さない
        # 行にキーが無い項目（CSV にその列が無い）は登録済みの値を変えない（TP-BH2-11）。
        if "unit_volume" in r:
            m.unit_volume = r.get("unit_volume")
        if "hazard_flags" in r:
            m.hazard_flags = _clean_flags(r.get("hazard_flags"))
        m.updated_at = func.now()
    db.commit()
    return len(rows)


@router.get("/centers/{center_id}/items", response_model=list[ItemMasterOut])
def list_items(center_id: uuid.UUID, db: Session = Depends(get_db)) -> list[ItemMasterOut]:
    """品目の一覧。出荷実績のある品目と、品目マスタに登録した品目を合わせて返す。

    未登録の品目は registered=False・unit_volume=None（棚最適化では容積 1.0 として扱う）。
    """
    get_center(db, center_id)
    return _item_list(db, center_id)


@router.put("/centers/{center_id}/items", response_model=list[ItemMasterOut])
def put_items(
    center_id: uuid.UUID, body: ItemMasterPut, db: Session = Depends(get_db)
) -> list[ItemMasterOut]:
    """品目マスタをまとめて登録・更新する（商品コードで upsert。最大5000行）。

    容積・区分は送った値で上書きする（容積を空で送ると「容積なし」に戻る）。品名は空なら残す。同じ商品コードが2回あれば 400。
    """
    get_center(db, center_id)
    seen: set[str] = set()
    dups: list[str] = []
    for r in body.rows:
        if r.item_code in seen and r.item_code not in dups:
            dups.append(r.item_code)
        seen.add(r.item_code)
    if dups:
        rest = f" ほか{len(dups) - 1}件" if len(dups) > 1 else ""
        raise HTTPException(
            status_code=400,
            detail=f"同じ商品コードが2回あります: {dups[0]}{rest}。1品目1行にしてください",
        )
    _upsert_items(db, center_id, [r.model_dump() for r in body.rows])
    return _item_list(db, center_id)


@router.post(
    "/centers/{center_id}/items/upload", response_model=ItemMasterUploadOut, status_code=201
)
async def upload_items(
    center_id: uuid.UUID,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> ItemMasterUploadOut:
    """品目マスタ CSV（商品コード・商品名・容積・危険物区分。UTF-8 / CP932、カンマ / タブ）を取り込む。

    商品コードの列は必須。容積が空の行は「容積なし」、0 以下・数字でない行は飛ばして行番号を返す。
    既にある商品コードは上書き。ただし CSV に無い列（容積・危険物区分）は登録済みの値を残す。
    """
    get_center(db, center_id)
    data = await ops_shared.read_upload_limited(file, ops_shared.ITEM_CSV_MAX_BYTES)  # TP-BH12-09
    headers, rows, encoding, _delim = wms_engine.parse_delimited(data)
    if not headers:
        raise HTTPException(status_code=400, detail="ファイルを読めませんでした。CSV か TSV を選んでください")
    mapping = slotting_engine.map_item_master_columns(headers)
    if not mapping["item_code"]:
        raise HTTPException(
            status_code=400,
            detail="商品コードの列が見つかりません。見出しを「商品コード,商品名,容積,危険物区分」にしてください",
        )
    if len(rows) > _ITEM_MAX_ROWS:
        raise HTTPException(
            status_code=400,
            detail=f"行が多すぎます（{_ITEM_MAX_ROWS:,}行まで）。ファイルを分けて取り込んでください",
        )
    good, skipped = slotting_engine.parse_item_master_rows(rows, mapping)
    upserted = _upsert_items(db, center_id, good) if good else 0
    return ItemMasterUploadOut(
        rows_read=len(rows), upserted=upserted, skipped=len(skipped),
        skipped_rows=[ItemMasterSkippedOut(**x) for x in skipped[:200]],
        encoding=encoding, mapping=mapping,
    )


@router.delete("/centers/{center_id}/items/{item_code:path}", status_code=204, response_model=None)
def delete_item(center_id: uuid.UUID, item_code: str, db: Session = Depends(get_db)) -> None:
    """品目マスタを1件消す（無くても 204。出荷データは消さない）。

    商品コードに「/」を含んでも消せるよう {item_code:path} で受ける（%2F は照合前に「/」に戻る）。
    """
    get_center(db, center_id)
    db.execute(
        delete(ItemMaster).where(ItemMaster.center_id == center_id)
        .where(ItemMaster.item_code == clean_code(item_code))   # NUL は消して照合（TP-BH12-07）
    )
    db.commit()
