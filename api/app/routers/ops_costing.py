"""W5: 段2 フルコストの費目別配賦の API。

    PATCH /api/ops/cost-pools/{pid} ........ 費目の部分更新（名前・金額・期間・配賦の基準・種類）
    POST  /api/ops/activities/{aid}/observations ... W6: 実測から正味時間・CV・必要観測数を出す（apply で保存）
    PATCH /api/ops/centers/{cid} ............ W6: センターの名前・時給の変更（時間単価に反映）

時間単価と配賦内訳（GET /api/ops/centers/{cid}/charge-rate）は既存の ops.py にあり、応答は
ここの ``charge_rate_out()`` で組み立てる。計算はすべて ``engines/cost.allocate()``（純関数）。
W6 の観測入力・センター PATCH もこのファイル（設計書 §1.4）。計算は ``engines/standard_time``。
"""
from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import tenancy
from ..db import Activity, Center, CostPool, get_db
from ..engines import cost as cost_engine
from ..engines import standard_time as st_engine
from ..schemas import (
    ActivityCostOut,
    ActivityOut,
    CenterOut,
    CenterPatch,
    ObservationIn,
    ObservationOut,
    AllocationShareOut,
    ChargeRateOut,
    CostPoolOut,
    CostPoolPatch,
    PoolAllocationOut,
)
from .ops_shared import cost_context, get_center

router = APIRouter(prefix="/ops", tags=["ops"])

POOL_NOT_FOUND = "費目が見つかりません。画面を読み込み直してください。"
ACTIVITY_NOT_FOUND = "作業が見つかりません。画面を読み込み直してください。"
NO_VALID_SAMPLES = "正しい観測値が1つもありません。0 より大きい秒数を入れてください。"
BROKEN_ALLOWANCE_NOTE = (
    "保存されていた余裕率が壊れた値（無限大など）のため、作業の強さの既定値で計算しました。"
    "違うときは余裕率を入れてください。"
)


def _finite_or_none(v) -> float | None:  # noqa: ANN001
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def charge_rate_out(db: Session, center: Center) -> ChargeRateOut:
    """時間単価・費目ごとの振り分け方・作業ごとの単価をまとめて返す。

    既存項目の意味: full_rate_jpy = 時間単価（時給×(1＋時間上乗せ率)）、overhead_ratio =
    全間接費 ÷ 人件費（月額）、labor_pool_jpy / indirect_pool_jpy = 月額にそろえた合計。
    全費目が作業時間基準なら、W5 前と同じ値になる。
    """
    ctx = cost_context(db, center)
    al = ctx.allocation
    labor = al.labor_monthly_jpy
    overall = (al.indirect_monthly_jpy / labor) if labor > 0 else 0.0
    return ChargeRateOut(
        hourly_rate_jpy=center.hourly_rate_jpy,
        labor_rate_jpy=al.hourly_rate_jpy,
        overhead_ratio=round(overall, 4),
        full_rate_jpy=al.time_rate_jpy,
        labor_pool_jpy=al.labor_monthly_jpy,
        indirect_pool_jpy=al.indirect_monthly_jpy,
        time_overhead_ratio=al.time_overhead_ratio,
        allocations=[
            PoolAllocationOut(
                pool_id=p.pool_id, pool_name=p.pool_name, kind=p.kind, basis=p.basis,
                basis_label=cost_engine.BASIS_LABEL.get(p.basis, p.basis),
                monthly_jpy=p.monthly_jpy, method=p.method, note=p.note,
                shares=[
                    AllocationShareOut(
                        activity_id=s["key"], code=s["code"], name=s["name"],
                        driver_value=s["driver_value"], share=s["share"],
                        monthly_jpy=s["monthly_jpy"], per_occurrence_jpy=s["per_occurrence_jpy"],
                    )
                    for s in p.shares
                ],
            )
            for p in al.pools
        ],
        per_activity=[
            ActivityCostOut(activity_id=key, **row) for key, row in al.per_activity.items()
        ],
        notes=list(al.notes),
    )


@router.patch("/cost-pools/{pool_id}", response_model=CostPoolOut)
def patch_cost_pool(
    pool_id: uuid.UUID, body: CostPoolPatch, db: Session = Depends(get_db)
) -> CostPoolOut:
    """費目を部分更新する。送った項目だけ変える（period は null で「月額」に戻す）。"""
    pool = tenancy.owned_via_center(db, db.get(CostPool, pool_id), POOL_NOT_FOUND)
    data = body.model_dump(exclude_unset=True)
    for field in ("kind", "name", "amount_jpy", "alloc_basis"):
        if data.get(field) is not None:
            setattr(pool, field, data[field])
    if "period" in data:
        p = data["period"]
        pool.period = p.strip() if isinstance(p, str) and p.strip() else None
    db.commit()
    db.refresh(pool)
    return CostPoolOut.model_validate(pool)


# --------------------------------------------------------------------------
# W6: 実測から標準時間を作る・センターの名前と時給
# --------------------------------------------------------------------------
@router.post("/activities/{activity_id}/observations", response_model=ObservationOut)
def observe_activity(
    activity_id: uuid.UUID, body: ObservationIn, db: Session = Depends(get_db)
) -> ObservationOut:
    """実測の秒の列から正味時間・ばらつき（CV）・必要観測数を出す。

    正味時間 = 平均 × レイティング、必要観測数 n = ⌈(z·s/(a·x̄))²⌉（z=1.96・a=rel_precision）、
    標準時間 = 正味 × (1 + 余裕率)（JIS Z 8141）。余裕率は指定がなければ作業に保存済みの値、
    それも空なら作業強度から。
    apply=False なら計算だけ（DB は変えない）。apply=True なら net_sec・std_sec・allowance_pct・
    sample_n・cv・required_n・rating・observations_json・observed_at を保存する。
    """
    activity = db.get(Activity, activity_id)
    if activity is None or not tenancy.in_own_center(db, activity.center_id):
        raise HTTPException(status_code=404, detail=ACTIVITY_NOT_FOUND)
    obs = st_engine.observe(
        body.samples_sec, rating=body.rating, rel_precision=body.rel_precision
    )
    if obs is None:
        raise HTTPException(status_code=400, detail=NO_VALID_SAMPLES)
    # 指定がなければ作業に保存済みの余裕率（編集画面で直した値）を使う。作業強度の既定値に
    # 戻すのは保存値も空のときだけ（TP-BH2-09）。
    # 保存値が壊れた値（inf・NaN・マイナス。O1 より前に保存された値）なら使わない。使うと標準時間が
    # inf になり 500、apply=true だと inf を保存してしまう（TP-BH13-06）。
    extra_warnings: list[str] = []
    saved = _finite_or_none(activity.allowance_pct)
    if body.allowance_pct is not None:
        allowance = float(body.allowance_pct)
    elif saved is not None and saved >= 0:
        allowance = saved
    else:
        allowance = st_engine.allowance_for_strain(activity.strain)
        if activity.allowance_pct is not None:
            extra_warnings.append(BROKEN_ALLOWANCE_NOTE)
    std = st_engine.standard_time(obs.net_sec, allowance)
    out_activity = None
    if body.apply:
        activity.net_sec = obs.net_sec
        activity.allowance_pct = allowance
        activity.std_sec = std
        activity.sample_n = obs.sample_n
        activity.cv = obs.cv
        activity.required_n = obs.required_n
        activity.rating = float(body.rating)
        activity.observations_json = [float(v) for v in body.samples_sec]
        activity.observed_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(activity)
        out_activity = ActivityOut.model_validate(activity)
    return ObservationOut(
        activity=out_activity,
        net_sec=obs.net_sec,
        mean_sec=obs.mean_sec,
        stdev_sec=obs.stdev_sec,
        cv=obs.cv,
        sample_n=obs.sample_n,
        required_n=obs.required_n,
        sufficient=obs.sufficient,
        allowance_pct=round(allowance, 4),
        std_sec=std,
        warnings=extra_warnings + st_engine.observation_warnings(obs, allowance),
    )


@router.patch("/centers/{center_id}", response_model=CenterOut)
def patch_center(
    center_id: uuid.UUID, body: CenterPatch, db: Session = Depends(get_db)
) -> CenterOut:
    """センターの名前・時給を変える。送った項目だけ変える。

    時給を変えると時間単価（GET /charge-rate）が変わる。保存済みの見積は変えない
    （見積は作った時点の単価を quote_lines に持っている）。
    """
    center = get_center(db, center_id)
    data = body.model_dump(exclude_unset=True)
    if data.get("name") is not None:
        name = data["name"].strip()
        if not name:
            raise HTTPException(status_code=400, detail="名前を入れてください。")
        center.name = name
    if data.get("hourly_rate_jpy") is not None:
        center.hourly_rate_jpy = int(data["hourly_rate_jpy"])
    db.commit()
    db.refresh(center)
    return CenterOut.model_validate(center)
