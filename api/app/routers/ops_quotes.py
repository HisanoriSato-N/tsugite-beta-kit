"""W4: 見積もりの削除と内訳書データの API。

    DELETE /api/ops/quotes/{qid} ............ 見積もりを削除（204・冪等。明細は FK CASCADE）
    GET    /api/ops/quotes/{qid}/document ... 見積内訳書（印刷帳票）に載せる数値一式

作成・一覧・取得は既存の ops.py（設計書 §1.4: 新しいエンドポイントは ops.py に足さない）。
内訳書の数値は ``engines/quote.build_document()`` がすべて計算し、画面では計算しない。
単価は作成時に保存した明細の値を使うので、後から標準時間や費目を変えても内訳書は変わらない。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import tenancy
from ..db import Quote, get_db
from ..engines import quote as quote_engine
from ..schemas import QuoteConditionsOut, QuoteDocumentLineOut, QuoteDocumentOut
from .ops_shared import get_center, quote_rows_to_out

router = APIRouter(prefix="/ops", tags=["ops"])


# 帳票の日付は日本時間（JST＝UTC+9。夏時間なし）でそろえる。
_JST = timezone(timedelta(hours=9), "JST")


def _jst(created_at: datetime | None) -> datetime | None:
    """作成日時を日本時間にする。

    created_at は TIMESTAMPTZ（server_default=now()）で、DB のセッションのタイムゾーン
    （Railway の Postgres は既定 UTC）で返る。SQLite などタイムゾーンなしで返る値は UTC とみなす。
    UTC のまま日付にすると、日本時間 0:00〜8:59 に作った見積の番号が前日になり、
    画面（ブラウザの日本時間）の作成日と1日ずれる。
    """
    if created_at is None:
        return None
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return created_at.astimezone(_JST)


def _quote_no(quote: Quote) -> str:
    """見積番号 "Q-YYYYMMDD-XXXXXX"（日本時間の作成日＋id の先頭6桁を大文字）。"""
    local = _jst(quote.created_at)
    day = local.strftime("%Y%m%d") if local else "00000000"
    return f"Q-{day}-{quote.id.hex[:6].upper()}"


def _quote_date(quote: Quote) -> str:
    """内訳書の作成日 "YYYY/MM/DD"（見積番号と同じ日本時間の日付）。不明なら空文字。"""
    local = _jst(quote.created_at)
    return local.strftime("%Y/%m/%d") if local else ""


def _num(v, default: float = 0.0) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def _conditions(sheet: dict) -> QuoteConditionsOut:
    mix = sheet.get("pack_mix") or {}
    cargo = sheet.get("cargo_value_per_unit_jpy")
    return QuoteConditionsOut(
        pallet=_num(mix.get("pallet")),
        case=_num(mix.get("case")),
        piece=_num(mix.get("piece")),
        split_unit=int(_num(sheet.get("split_unit"))),
        wrap=bool(sheet.get("wrap")),
        insert_count=int(_num(sheet.get("insert_count"))),
        inspect=str(sheet.get("inspect") or "none"),
        pack=bool(sheet.get("pack", True)),
        storage_units=_num(sheet.get("storage_units")),
        storage_unit_price_jpy=_num(sheet.get("storage_unit_price_jpy")),
        shipping_jpy_per_unit=_num(sheet.get("shipping_jpy_per_unit")),
        cargo_value_per_unit_jpy=_num(cargo) if isinstance(cargo, (int, float)) and cargo else None,
    )


def _notes(conditions: QuoteConditionsOut, missing: list[str]) -> list[str]:
    notes: list[str] = []
    if missing:
        names = "、".join(
            f"{quote_engine.STANDARD_ACTIVITIES.get(c, c)}（{c}）" for c in missing
        )
        notes.append(f"標準時間が未登録のため、次の作業は金額に入れていません：{names}")
    if conditions.split_unit > 0:
        notes.append(
            f"小分けは1個につき1回で計算しています（「{conditions.split_unit}個で1」の指定は回数に反映していません）"
        )
    notes.append("本見積は標準時間とフルコスト（人件費＋間接費）からの試算です。")
    return notes


@router.delete("/quotes/{quote_id}", status_code=204)
def delete_quote(quote_id: uuid.UUID, db: Session = Depends(get_db)) -> Response:
    quote = db.get(Quote, quote_id)
    if quote is not None and tenancy.in_own_center(db, quote.center_id):  # 他社の見積は「無いもの」と同じ
        db.delete(quote)
        db.commit()
    return Response(status_code=204)


@router.get("/quotes/{quote_id}/document", response_model=QuoteDocumentOut)
def get_quote_document(quote_id: uuid.UUID, db: Session = Depends(get_db)) -> QuoteDocumentOut:
    quote = db.execute(
        select(Quote).where(Quote.id == quote_id).options(selectinload(Quote.lines))
    ).scalar_one_or_none()
    tenancy.owned_via_center(db, quote, "見積もりが見つかりません")
    center = get_center(db, quote.center_id)
    out = quote_rows_to_out(db, [quote])[0]
    # 修正 O3: 壊れた値（無限大など）が残る見積は内訳書にできない（500 にせず 409 で理由を返す）
    if out.non_finite:
        raise HTTPException(status_code=409, detail=out.non_finite_warning)
    sheet = quote.sheet_json or {}

    doc = quote_engine.build_document(
        {
            "monthly_qty": quote.monthly_qty,
            "storage_units": sheet.get("storage_units"),
            "storage_unit_price_jpy": sheet.get("storage_unit_price_jpy"),
            "shipping_jpy_per_unit": sheet.get("shipping_jpy_per_unit"),
            "sga_pct": sheet.get("sga_pct"),
            "margin_pct": quote.margin_pct if quote.margin_pct is not None else sheet.get("margin_pct"),
            "cargo_value_per_unit_jpy": sheet.get("cargo_value_per_unit_jpy"),
            "per_unit_cost_jpy": quote.per_unit_cost_jpy,
            "per_unit_price_jpy": quote.per_unit_price_jpy,
            "total_jpy": quote.total_jpy,
            "cost_ratio": quote.cost_ratio,
        },
        [l.model_dump() for l in out.lines],
    )
    conditions = _conditions(sheet)
    rounding_notes = doc.pop("rounding_notes")
    return QuoteDocumentOut(
        quote=out,
        quote_no=_quote_no(quote),
        quote_date=_quote_date(quote),
        center_name=center.name,
        customer=quote.customer,
        conditions=conditions,
        lines=[QuoteDocumentLineOut(**vars(d)) for d in doc.pop("lines")],
        notes=_notes(conditions, out.missing_codes) + rounding_notes,
        **doc,
    )
