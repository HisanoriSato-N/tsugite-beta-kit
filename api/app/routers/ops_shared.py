"""ops 系ルーターで共有する読み書きの部品（設計書 §1.4）。

ops.py の肥大化を止めるため、複数のルーター（ops.py・ops_demo.py・後続の ops_* や
forecast.py）が使う関数をここに置く。エンドポイントは持たない。

- ``get_center``: センターを取り出す（無ければ 404）。
- ``charge_rate``: センターのフルコスト時間単価（費目 → 間接費率 → 円/時）。全費目を時間で配賦する旧式。
- ``cost_context``: W5 の費目別配賦（基準どおりに作業へ振り分けた作業ごとの単価）。見積・WMS 取込・
  時間単価の画面はこちらを使う。
- ``persist_shipments``: 正規化済みの出荷レコードを shipments / shipment_lines に保存する。
- ``quote_rows_to_out``: 保存済みの見積を QuoteOut に戻す（W4: code・missing_codes・並び順を復元）。
- ``parse_date_param``: 'YYYY-MM-DD' のクエリ・本文を date にする（不正は 400）。W2 以降の期間指定で共通。
- ``shipment_records``: センターの出荷明細を日付つきの素の dict で読む（W2/W8/W9 共通。W7 で
  重複取込（status='duplicate'）を外した）。
- ``active_import_ids`` / ``active_import_filter``: 集計に入れる WMS 取込（W7。重複は外す）。
- ``slot_locations`` / ``item_master_map`` / ``slot_items``: 棚最適化・ヒートマップの入力（W9。
  棚マスタ → SlotLocation、品目マスタの容積・危険物区分 → SlotItem）。
"""
from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass
from datetime import date

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import (
    Activity,
    Center,
    CostPool,
    ItemMaster,
    Location,
    Quote,
    Shipment,
    ShipmentLine,
    WmsImport,
)
from ..engines import cost as cost_engine
from ..engines import dashboard as dashboard_engine
from ..engines import quote as quote_engine
from ..engines import slotting as slotting_engine
from ..engines import wms as wms_engine
from ..schemas import QuoteLineOut, QuoteOut


def get_center(db: Session, center_id: uuid.UUID) -> Center:
    center = db.get(Center, center_id)
    if center is None:
        raise HTTPException(
            status_code=404,
            detail="センターが見つかりません。センター一覧から選び直してください。",
        )
    return center


def charge_rate(db: Session, center: Center) -> cost_engine.ChargeRate:
    pools = db.execute(
        select(CostPool).where(CostPool.center_id == center.id)
    ).scalars().all()
    return cost_engine.charge_rate(center.hourly_rate_jpy, pools)


# --------------------------------------------------------------------------
# W5: 費目別配賦の入力をそろえる
# --------------------------------------------------------------------------
@dataclass
class CostContext:
    """センターの配賦結果と、見積・取込で使う「作業コード → 作業・単価」の対応。"""

    allocation: cost_engine.Allocation
    activities: list  # Activity（created_at 順）
    by_code: dict     # code → Activity（同じコードが複数あれば先に作った方）

    def unit_cost(self, activity: Activity) -> float:
        """作業1回あたりのフルコスト（時間分＋上乗せ分＋資材費）。"""
        return float(self.allocation.per_activity[str(activity.id)]["unit_cost_jpy"])

    def surcharge(self, activity: Activity) -> float:
        """作業へ直接振り分けた費目の1回あたり上乗せ額。"""
        return float(self.allocation.per_activity[str(activity.id)]["surcharge_jpy"])

    def _broken(self, a: Activity) -> bool:
        """標準時間・資材費・上乗せのどれかが壊れた値（inf・NaN。O1 より前に保存された値）か。"""
        try:
            vals = (float(a.std_sec or 0.0), float(a.material_cost_jpy or 0.0), self.surcharge(a))
        except (TypeError, ValueError, KeyError):
            return True
        return not all(math.isfinite(v) for v in vals)

    def broken_codes(self) -> list[str]:
        """計算から外した（壊れた値の）作業コード。昇順。"""
        return sorted(code for code, a in self.by_code.items() if self._broken(a))

    def workload_inputs(self) -> dict:
        """wms_engine.compute_workload に渡す by_code。エンジンは変えず、資材費に上乗せを足す。

        cost = 秒/3600 × 時間単価 + (資材費 + 上乗せ) × 回数 ＝ 単価 × 回数（設計書 §7）。
        壊れた値（inf・NaN）の作業は入れない。入れると集計が inf になり、取込が 500 になる
        （JSON にできない）。外した作業は broken_codes() で知らせる（TP-BH10-07。費目の allocate と同じ扱い）。
        """
        return {
            code: {
                "std_sec": a.std_sec,
                "material_cost_jpy": float(a.material_cost_jpy or 0.0) + self.surcharge(a),
                "name": a.name,
            }
            for code, a in self.by_code.items()
            if not self._broken(a)
        }


def import_shipment_records(db: Session, import_ids: list) -> tuple[list[dict], set]:
    """取込の出荷明細を、compute_workload に渡せる正規化レコードに戻す（TP-BH14-02・TP-BH15-03）。

    戻り値は（レコード, 明細が1行でもあった取込 ID の集合）。
    """
    if not import_ids:
        return [], set()
    q = (
        select(Shipment.import_id, Shipment.ship_date, ShipmentLine.qty, ShipmentLine.uom,
               ShipmentLine.wrap_flag, ShipmentLine.insert_count, ShipmentLine.split_unit)
        .join(ShipmentLine, ShipmentLine.shipment_id == Shipment.id)
        .where(Shipment.import_id.in_(import_ids))
    )
    records: list[dict] = []
    seen: set = set()
    for imp_id, ship_date, qty, uom, wrap, ins, split in db.execute(q):
        seen.add(imp_id)
        records.append({"ship_date": ship_date, "qty": float(qty or 0.0), "uom": uom,
                        "wrap_flag": bool(wrap), "insert_count": int(ins or 0),
                        "split_unit": int(split or 0)})
    return records, seen


class _AnyActivity(dict):
    """どの作業コードにも「秒0・資材費0」の作業を返す（回数だけ数えるため）。"""

    def get(self, key, default=None):  # noqa: D401 - dict.get と同じ使い方
        return {"std_sec": 0.0, "material_cost_jpy": 0.0, "name": key}


def latest_import_volumes(db: Session, center_id: uuid.UUID) -> dict[str, float]:
    """直近の WMS 取込（created_at が最新・重複は外す）から、作業コード別の月の処理回数を出す。

    回数は保存した出荷明細を数え直す（TP-BH15-03）。取込の時の集計（summary_json）には、その時点で
    未登録だった作業の回数が入っていないため、あとで作業を登録すると回数がわからないままになり、
    上乗せが0・見積とダッシュボードの原価が約1/4になっていた。登録の順番に関係なく同じ回数にする。
    回数は作業の秒・単価によらないので、どのコードも数える。明細のない古い取込だけ取込の時の集計。
    """
    imp = db.execute(
        select(WmsImport).where(WmsImport.center_id == center_id)
        .where(WmsImport.status != DUPLICATE_STATUS)
        .order_by(WmsImport.created_at.desc()).limit(1)
    ).scalars().first()
    if imp is None:
        return {}
    records, with_lines = import_shipment_records(db, [imp.id])
    if imp.id in with_lines:
        workload = wms_engine.compute_workload(records, _AnyActivity(), 0.0)
    else:
        workload = (imp.summary_json or {}).get("workload") or {}
    return cost_engine.monthly_volumes(workload)


def _driver_values(raw) -> dict[str, float]:
    out: dict[str, float] = {}
    if isinstance(raw, dict):
        for k in cost_engine.DRIVER_KEYS:
            v = raw.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
                out[k] = float(v)
    return out


def cost_context(
    db: Session, center: Center, *, volumes: dict[str, float] | None = None
) -> CostContext:
    """センターの費目と作業から、費目別配賦の結果を作る。

    月の処理回数: driver_json.monthly_volume → ``volumes``（渡されたとき。サンプル投入で
    取込前の出荷から出す）→ 直近の WMS 取込の実績 → なし。
    """
    pools = db.execute(
        select(CostPool).where(CostPool.center_id == center.id).order_by(CostPool.created_at)
    ).scalars().all()
    acts = db.execute(
        select(Activity).where(Activity.center_id == center.id).order_by(Activity.created_at)
    ).scalars().all()
    wms_vol = volumes if volumes is not None else latest_import_volumes(db, center.id)
    drivers = []
    by_code: dict[str, Activity] = {}
    for a in acts:
        d = _driver_values(a.driver_json)
        vol = d.get("monthly_volume") or None
        if not vol and a.code:
            vol = wms_vol.get(a.code) or None
        drivers.append(cost_engine.ActivityDriver(
            key=str(a.id), code=a.code, name=a.name, std_sec=float(a.std_sec or 0.0),
            material_cost_jpy=float(a.material_cost_jpy or 0.0), monthly_volume=vol, drivers=d,
        ))
        if a.code and a.code not in by_code:
            by_code[a.code] = a
    allocation = cost_engine.allocate(center.hourly_rate_jpy, pools, drivers)
    return CostContext(allocation=allocation, activities=list(acts), by_code=by_code)


def persist_shipments(db: Session, import_id, center_id, records: list[dict]) -> None:
    """正規化レコードを shipments/shipment_lines として永続化（（伝票番号, 出荷日）で束ねる）。

    ID はアプリ側で振り、伝票ごとの flush をやめて最後に1回だけ書く（サンプル投入の
    約1万行でも数秒に収めるため）。保存される行の中身は従来と同じ。
    伝票番号を日ごとに振り直す WMS では、同じ番号が別の日にも出る。番号だけで束ねると2日目以降の
    行が最初の日の出荷として保存され、ABC の期間絞り込み・需要予測・棚最適化・準備状況の日数が
    ずれる（取込時の集計 summary_json とも合わない）ので、出荷日も束ねる鍵に入れる（TP-BH5-07）。
    """
    ship_by_key: dict[object, Shipment] = {}
    objs: list = []
    for i, r in enumerate(records):
        key = (r.get("order_no"), r.get("ship_date")) if r.get("order_no") else f"__row{i}"
        sh = ship_by_key.get(key)
        if sh is None:
            sh = Shipment(
                id=uuid.uuid4(),
                import_id=import_id, center_id=center_id,
                ship_date=r.get("ship_date"), order_no=r.get("order_no"),
                store_code=r.get("store_code"), carrier_code=r.get("carrier_code"),
            )
            objs.append(sh)
            ship_by_key[key] = sh
        objs.append(ShipmentLine(
            shipment_id=sh.id,
            item_code=r.get("item_code"), item_name=r.get("item_name"),
            qty=float(r.get("qty") or 0.0), uom=r.get("uom"),
            wrap_flag=bool(r.get("wrap_flag")),
            insert_count=int(r.get("insert_count") or 0),
            split_unit=int(r.get("split_unit") or 0),
            location_code=r.get("location_code"), worker_code=r.get("worker_code"),
            lot=r.get("lot"), expiry=r.get("expiry"),
        ))
    db.add_all(objs)
    db.flush()


# --------------------------------------------------------------------------
# W4: 保存済みの見積 → QuoteOut（一覧・取得・内訳書で共通）
# --------------------------------------------------------------------------
def _activity_codes(db: Session, quotes: list[Quote]) -> dict[uuid.UUID, str]:
    """code 列が NULL の旧明細のために、activity_id → 作業コードを一括で引く。"""
    ids = {
        l.activity_id
        for q in quotes for l in q.lines
        if l.code is None and l.activity_id is not None
    }
    if not ids:
        return {}
    rows = db.execute(
        select(Activity.id, Activity.code).where(Activity.id.in_(ids))
    ).all()
    return {aid: code for aid, code in rows if code}


def line_code(line, act_codes: dict[uuid.UUID, str]) -> str | None:
    """明細の作業コード。保存値 → 作業マスタ（activity_id）→ 表示名の逆引き の順。"""
    if line.code:
        return line.code
    if line.activity_id is not None and line.activity_id in act_codes:
        return act_codes[line.activity_id]
    return quote_engine.code_for_label(line.label)


def _saved_total(quote: Quote, qty: float) -> float:
    """修正 O4: 月の総額は保存値でなく規則（``quote_engine.monthly_total_jpy``）で出す。

    直す前に「丸める前の単価 × 数量」で保存した見積も、作成時・内訳書と同じ値になる（DB は書き換えない）。
    保存値が壊れた値（inf・NaN）のときはそのまま返し、応答で null と警告にする（修正 O3）。
    """
    saved = quote.total_jpy
    if saved is not None and not math.isfinite(float(saved)):
        return float(saved)
    return quote_engine.monthly_total_jpy(float(quote.per_unit_price_jpy or 0.0), qty)


def _row_to_out(quote: Quote, act_codes: dict[uuid.UUID, str]) -> QuoteOut:
    """永続化された見積もり行から、派生内訳を再構成して返す（監査安定）。

    作成時と同じ判定関数（``quote_engine.is_cost_ratio_ok`` / ``cost_ratio_band``）を使い、
    明細は line_no 順（ORM の order_by）、code・missing_codes は保存値（旧行は補完）。
    """
    sheet = quote.sheet_json or {}
    qty = float(quote.monthly_qty or 0.0)
    work_cost = round(sum(float(l.amount_jpy) for l in quote.lines), 4)
    storage_units = float(sheet.get("storage_units") or 0.0)
    storage_price = float(sheet.get("storage_unit_price_jpy") or 0.0)
    storage_per_unit = round(storage_units * storage_price / qty, 4) if qty > 0 else 0.0
    shipping_per_unit = round(float(sheet.get("shipping_jpy_per_unit") or 0.0), 4)
    cost_ratio = quote.cost_ratio
    return QuoteOut(
        id=quote.id,
        center_id=quote.center_id,
        customer=quote.customer,
        per_unit_cost_jpy=float(quote.per_unit_cost_jpy or 0.0),
        per_unit_price_jpy=float(quote.per_unit_price_jpy or 0.0),
        total_jpy=_saved_total(quote, qty),
        monthly_qty=qty,
        margin_pct=float(quote.margin_pct or 0.0),
        sga_pct=float(sheet.get("sga_pct") or 0.0),
        work_cost_per_unit_jpy=work_cost,
        storage_per_unit_jpy=storage_per_unit,
        shipping_per_unit_jpy=shipping_per_unit,
        cost_ratio=cost_ratio,
        cost_ratio_ok=quote_engine.is_cost_ratio_ok(cost_ratio),
        cost_ratio_band=quote_engine.cost_ratio_band(cost_ratio),
        lines=[
            QuoteLineOut(
                activity_id=l.activity_id,
                code=line_code(l, act_codes),
                label=l.label,
                occurrences=float(l.occurrences),
                unit_rate_jpy=float(l.unit_rate_jpy),
                planned_sec=float(l.planned_sec),
                amount_jpy=float(l.amount_jpy),
                std_sec=float(l.std_sec) if l.std_sec is not None else None,
            )
            for l in quote.lines
        ],
        missing_codes=[str(c) for c in (quote.missing_codes or [])],
        created_at=quote.created_at,
    )


def quote_rows_to_out(db: Session, quotes: list[Quote]) -> list[QuoteOut]:
    act_codes = _activity_codes(db, quotes)
    return [_row_to_out(q, act_codes) for q in quotes]


# --------------------------------------------------------------------------
# W2: 期間指定・出荷明細の読み出し（W7/W8/W9 も使う）
# --------------------------------------------------------------------------
DATE_FORMAT_MSG = "日付は 2026-10-25 の形で入力してください"


def parse_date_param(value: str | None) -> date | None:
    """'YYYY-MM-DD' を date にする。空は None、読めない値は 400（設計書 §1.5）。"""
    if value is None or str(value).strip() == "":
        return None
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise HTTPException(status_code=400, detail=DATE_FORMAT_MSG) from None


# --------------------------------------------------------------------------
# W7: 重複取込の除外（集計に入れる取込だけを選ぶ）
# --------------------------------------------------------------------------
DUPLICATE_STATUS = "duplicate"


def active_import_ids(db: Session, center_id: uuid.UUID) -> list[uuid.UUID]:
    """集計に入れる WMS 取込の ID（status != 'duplicate'）。"""
    return list(db.execute(
        select(WmsImport.id).where(WmsImport.center_id == center_id)
        .where(WmsImport.status != DUPLICATE_STATUS)
    ).scalars().all())


def active_import_filter(center_id: uuid.UUID):
    """``Shipment`` を集計に入れる取込だけに絞る WHERE 句（副問い合わせ。ID を読み出さない）。"""
    sub = (
        select(WmsImport.id).where(WmsImport.center_id == center_id)
        .where(WmsImport.status != DUPLICATE_STATUS)
    )
    return Shipment.import_id.in_(sub)


def shipment_records(
    db: Session, center_id: uuid.UUID, date_from: date | None = None, date_to: date | None = None
) -> list[dict]:
    """センターの出荷明細（ship_date, item_code, item_name, qty, uom, location_code）を返す。

    期間は両端を含む。ship_date は 'YYYY-MM-DD' 文字列なので文字列比較で絞る。期間を指定したとき
    （開始日だけ・終了日だけでも）は、日付として読めない出荷日（20260231・2026/2/31 など原文のまま
    保存した値）の行を入れない。文字列比較だと '20260231' >= '2026-02-01' が真になり、開始日だけの
    期間に入っていた（TP-BH11-08）。期間なしは従来どおり全部。重複取込（status='duplicate'）の明細は
    入れない（W7）。
    """
    q = (
        select(Shipment.ship_date, ShipmentLine.item_code, ShipmentLine.item_name,
               ShipmentLine.qty, ShipmentLine.uom, ShipmentLine.location_code)
        .join(Shipment, ShipmentLine.shipment_id == Shipment.id)
        .where(Shipment.center_id == center_id)
        .where(active_import_filter(center_id))
    )
    if date_from is not None:
        q = q.where(Shipment.ship_date >= date_from.isoformat())
    if date_to is not None:
        q = q.where(Shipment.ship_date <= date_to.isoformat())
    period = date_from is not None or date_to is not None
    return [
        {"ship_date": d, "item_code": code, "item_name": name, "qty": qty, "uom": uom,
         "location_code": loc}
        for d, code, name, qty, uom, loc in db.execute(q).all()
        if not period or dashboard_engine.validate_iso_date(d)
    ]


def shipment_day_records(db: Session, center_id: uuid.UUID) -> list[dict]:
    """センターの出荷日（重複なし・期間で絞らない）を {"ship_date": ...} の形で返す。

    棚最適化の集計日数を「指定した期間 ∩ 実際に出荷がある期間」で数えるのに使う（TP-BH6-06）。
    重複取込（status='duplicate'）の出荷は入れない（shipment_records と同じ）。
    """
    q = (
        select(Shipment.ship_date).distinct()
        .where(Shipment.center_id == center_id)
        .where(active_import_filter(center_id))
    )
    return [{"ship_date": d} for (d,) in db.execute(q).all()]


# --------------------------------------------------------------------------
# W9: 棚最適化・ヒートマップの入力（棚マスタ・品目マスタ → エンジンの型）
# --------------------------------------------------------------------------
def slot_locations(db: Session, center_id: uuid.UUID) -> tuple[list[Location], list]:
    """センターの棚（ORM 行）と、エンジンに渡す SlotLocation の組。"""
    locs = db.execute(
        select(Location).where(Location.center_id == center_id)
    ).scalars().all()
    slots = [
        slotting_engine.SlotLocation(
            id=str(loc.id), code=loc.code, io_distance=float(loc.io_distance),
            storage_type=loc.storage_type, capacity=int(loc.capacity),
            hazard=slotting_engine.parse_flags(loc.hazard_flags),
        )
        for loc in locs
    ]
    return list(locs), slots


def item_master_map(db: Session, center_id: uuid.UUID) -> dict[str, ItemMaster]:
    """item_code → 品目マスタ行。"""
    return {
        m.item_code: m
        for m in db.execute(
            select(ItemMaster).where(ItemMaster.center_id == center_id)
        ).scalars()
    }


def slot_items(
    freqs: dict, masters: dict[str, ItemMaster], storage_types: dict[str, str] | None = None,
) -> tuple[list, int]:
    """頻度（item_code → (頻度, 品名)）と品目マスタから SlotItem を作る。

    容積は品目マスタの unit_volume（未登録・NULL は 1.0）、区分は hazard_flags。
    storage_types（item_code → 棚の種類。``slotting.item_storage_types``）があれば、その種類の棚に
    だけ置く（TP-BH4-01）。
    戻り値の2つ目は容積を品目マスタから使った品目数（volume_source の判定用）。
    """
    items = []
    used = 0
    for code, (f, name) in freqs.items():
        m = masters.get(code)
        vol = 1.0
        if m is not None and m.unit_volume is not None and m.unit_volume > 0:
            vol = float(m.unit_volume)
            used += 1
        items.append(slotting_engine.SlotItem(
            code=code, name=name or (m.item_name if m is not None else None),
            frequency=float(f), volume=vol,
            hazard=slotting_engine.parse_flags(m.hazard_flags if m is not None else None),
            storage_type=(storage_types or {}).get(code),
        ))
    return items, used


def take_activity_code(db: Session, activity: Activity, code: str, *, replace: bool) -> None:
    """同じセンターでほかの作業が使っている作業コードを付けるときの扱い（TP-BH8-01）。

    見積（ops_shared.cost_context の by_code）と需要予測の作業秒（_std_sec_by_code）は、
    同じコードが複数あると先に作った作業だけを使う。黙って重ねると、あとから足した作業は
    一度も使われない。replace=False なら 409 で止め、True なら前の作業からコードを外す
    （前の作業は消さない。振り分けの数値・実測はそのまま残る）。
    """
    others = db.execute(
        select(Activity).where(Activity.center_id == activity.center_id)
        .where(Activity.code == code).where(Activity.id != activity.id)
        .order_by(Activity.created_at)
    ).scalars().all()
    if not others:
        return
    if not replace:
        names = "・".join(f"『{o.name}』" for o in others)
        raise HTTPException(
            status_code=409,
            detail=(f"作業コード「{code}」はもう{names}で使っています。"
                    "見積に使うのは1つだけです。置き換えるか、別のコードにしてください。"),
        )
    for o in others:
        o.code = None


_CODE_CTRL_CHARS = re.compile(r"[\x00-\x1f\x7f]")   # NUL・タブ・改行を含む制御文字


def clean_activity_code(raw: str | None) -> str | None:
    """作業コードをそろえる: NUL と制御文字を取り除き、前後の空白を取る。空なら None（コードなし）。

    重複の確かめ（ensure_activity_code_free・take_activity_code）は保存の手前のフック
    （db._strip_nul_before_flush）より前に SELECT を出す。NUL が残ったままだと本番の Postgres
    （psycopg2）が「A string literal cannot contain NUL」の ValueError で 500 になり、また NUL を
    消して保存したコードが既存のコードと重なっても見つけられない（TP-BH11-10）。
    """
    if raw is None:
        return None
    return _CODE_CTRL_CHARS.sub("", str(raw)).strip() or None


def ensure_activity_code_free(db: Session, center_id: uuid.UUID, code: str | None) -> None:
    """作業を新しく作るとき、同じセンターで使用中の作業コードなら 409（修正 O2）。

    見積・需要予測は同じコードの先の作業しか使わないので、重ねて作ると新しい作業は一度も
    使われない。コードなし（None）は何件でもよい。別のセンターなら同じコードでよい。
    """
    if code is None:
        return
    others = db.execute(
        select(Activity).where(Activity.center_id == center_id).where(Activity.code == code)
        .order_by(Activity.created_at)
    ).scalars().all()
    if others:
        names = "・".join(f"『{o.name}』" for o in others)
        raise HTTPException(
            status_code=409,
            detail=(f"作業コード「{code}」はもう{names}で使っています。"
                    "同じセンターでは、1つのコードに1つの作業です。"
                    "別のコードにするか、一覧の［編集］で今の作業を直してください。"),
        )


def activity_code_warnings(db: Session, center_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """既存 DB に残る同じコードの作業（O2 より前に作られたもの）を、作業 ID → 警告文で返す。

    自動では直さない（どちらを残すかは人が決める）。重なっている全部の作業に同じ文を付ける。
    """
    rows = db.execute(
        select(Activity).where(Activity.center_id == center_id)
        .where(Activity.code.is_not(None)).order_by(Activity.created_at, Activity.id)
    ).scalars().all()
    groups: dict[str, list[Activity]] = {}
    for a in rows:
        groups.setdefault(a.code, []).append(a)
    out: dict[uuid.UUID, str] = {}
    for code, acts in groups.items():
        if len(acts) < 2:
            continue
        names = "・".join(f"『{a.name}』" for a in acts)
        msg = (f"コード重複：{names}が同じコード「{code}」です。"
               f"見積に使うのは先に作った『{acts[0].name}』だけです。どちらかのコードを直してください。")
        for a in acts:
            out[a.id] = msg
    return out


# --------------------------------------------------------------------------
# CSV 取込のファイルの大きさの上限（TP-BH12-09）
# --------------------------------------------------------------------------
# 行数の上限を確かめる前に全行を dict にすると、100万行（46MB）で約1.2GB のメモリを使う。
# 行数の上限に見合うバイト数で先に止める（普通の列の数・長さなら行数の上限まで入る大きさ）。
_MB = 1024 * 1024
LEARNER_CSV_MAX_BYTES = 5 * _MB      # 名簿 5,000行（1行 約1KB まで）
ITEM_CSV_MAX_BYTES = 5 * _MB         # 品目マスタ 5,000行
REVENUE_CSV_MAX_BYTES = 10 * _MB     # 売上 100,000行（1行 約100B まで）
INVENTORY_CSV_MAX_BYTES = 20 * _MB   # 在庫 200,000行（1行 約100B まで）
WMS_CSV_MAX_BYTES = 30 * _MB         # WMS 出荷 50,000行（1行 約600B まで。列の多い書き出しも入る。TP-BH15-05）
UPLOAD_CHUNK_BYTES = _MB


async def read_upload_limited(file: UploadFile, max_bytes: int) -> bytes:
    """取込ファイルを少しずつ読み、max_bytes を超えた時点で 413（中身は解釈しない）。"""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            limit = f"{max_bytes / _MB:g}MB" if max_bytes >= _MB else f"{max_bytes:,}バイト"
            raise HTTPException(
                status_code=413,
                detail=f"ファイルが大きすぎます（{limit}まで）。ファイルを分けて取り込んでください",
            )
        chunks.append(chunk)
    return b"".join(chunks)
