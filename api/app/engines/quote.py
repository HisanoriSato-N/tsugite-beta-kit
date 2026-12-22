"""見積もり自動生成エンジン（決定論的・LLM不使用）。

診断シート → 荷姿ミックス展開（1個あたりの各アクティビティ発生回数）→
フルコスト単価で積み上げ → 保管費・配送費・販管費・利益を加えて
「1個あたり物流コスト」と「総額」を出す。

    1個あたり原価 = Σ(アクティビティ単価 × 発生回数) + 保管費配賦 + 配送費
    見積単価     = 1個あたり原価 × (1 + 販管費率 + 目標利益率)
    総額         = 見積単価（銭まで四捨五入）× 想定出荷量、円未満を四捨五入（修正 O4。monthly_total_jpy）

保管費は簡易月額（保管数量×単価）を出荷量で按分（三期制の詳細版は別途）。
物流費率（貨物金額比）を JILS 実測レンジ 3〜8%（全業種平均 約5.3%）で妥当性判定。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
from typing import List, Literal, Mapping, Optional

# 診断シートで使う標準アクティビティコードと表示名。
STANDARD_ACTIVITIES = {
    "PICK-PALLET": "パレットピッキング",
    "PICK-CASE": "ケースピッキング",
    "PICK-PIECE": "バラピッキング",
    "SPLIT": "小分け（端数化）",
    "WRAP": "ラッピング",
    "INSERT": "封入",
    "INSPECT": "検品",
    "PACK": "梱包",
}

# JILS 売上高物流コスト比率の妥当性バンド（全業種平均 約5.3%）。
COST_RATIO_LOW = 0.03
COST_RATIO_HIGH = 0.08


@dataclass
class OccurrenceSpec:
    """1個（1オーダー）あたりの、あるアクティビティの発生回数。"""

    code: str
    label: str
    occurrences: float


def expand_sheet(sheet: dict) -> List[OccurrenceSpec]:
    """診断シートを荷姿ミックス展開し、アクティビティ発生回数へ写像する。

    sheet 例:
      {"pack_mix": {"pallet":0.1,"case":0.5,"piece":0.4},
       "split_unit": 5, "wrap": true, "insert_count": 3,
       "inspect": "all"|"sample"|"none", "pack": true}
    """
    specs: List[OccurrenceSpec] = []

    mix = sheet.get("pack_mix") or {}
    for key, code in (("pallet", "PICK-PALLET"), ("case", "PICK-CASE"), ("piece", "PICK-PIECE")):
        share = mix.get(key)
        if isinstance(share, (int, float)) and share > 0:
            specs.append(OccurrenceSpec(code, STANDARD_ACTIVITIES[code], round(float(share), 4)))

    if sheet.get("split_unit"):
        specs.append(OccurrenceSpec("SPLIT", STANDARD_ACTIVITIES["SPLIT"], 1.0))

    if sheet.get("wrap"):
        specs.append(OccurrenceSpec("WRAP", STANDARD_ACTIVITIES["WRAP"], 1.0))

    ins = sheet.get("insert_count")
    if isinstance(ins, (int, float)) and ins > 0:
        specs.append(OccurrenceSpec("INSERT", STANDARD_ACTIVITIES["INSERT"], float(ins)))

    inspect = sheet.get("inspect")
    if inspect == "all":
        specs.append(OccurrenceSpec("INSPECT", STANDARD_ACTIVITIES["INSPECT"], 1.0))
    elif inspect == "sample":
        specs.append(OccurrenceSpec("INSPECT", STANDARD_ACTIVITIES["INSPECT"], 0.1))

    if sheet.get("pack", True):
        specs.append(OccurrenceSpec("PACK", STANDARD_ACTIVITIES["PACK"], 1.0))

    return specs


# =====================================================================
# 修正 O4: 月の総額の規則（見積の作成・取得・一覧・内訳書で共通）
# =====================================================================
def _round_half_up_dec(x: float, digits: int) -> Optional[Decimal]:
    """x を digits 桁で四捨五入した Decimal。repr を通すので 1.005 は 1.01（浮動小数の誤差で下がらない）。"""
    with localcontext() as ctx:
        ctx.prec = 60
        try:
            return Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError, OverflowError):
            return None


def price_to_sen(per_unit_price_jpy: float) -> float:
    """1個あたり見積単価を銭（小数2桁）まで四捨五入する。内訳書・画面に出す単価。"""
    p = float(per_unit_price_jpy or 0.0)
    if not math.isfinite(p):
        return p
    d = _round_half_up_dec(p, 2)
    return p if d is None else float(d)


def monthly_total_jpy(per_unit_price_jpy: float, monthly_qty: float) -> float:
    """月の総額 = 見積単価を銭まで四捨五入 × 月の出荷数、円未満を四捨五入（修正 O4）。

    以前は、見積の保存値が「丸める前の単価（小数4桁）× 数量」、内訳書が「表示の単価（銭）× 数量」で、
    数量が多いと数円〜数千円ずれた。お客様が「表示の単価 × 月の出荷数」で検算して合う値に1本化する。
    計算は Decimal で行い、浮動小数の誤差や Python の round（偶数への丸め）で下がらないようにする。
    非有限値（壊れた保存値）はそのまま返す（応答で null と警告。修正 O3）。
    """
    p = float(per_unit_price_jpy or 0.0)
    q = max(0.0, float(monthly_qty or 0.0))
    if not (math.isfinite(p) and math.isfinite(q)):
        return p * q
    sen = _round_half_up_dec(p, 2)
    if sen is None:
        return p * q
    with localcontext() as ctx:
        ctx.prec = 60
        try:
            total = (sen * Decimal(repr(q))).quantize(Decimal(1), rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError, OverflowError):
            return p * q
    return float(total)


@dataclass
class PricedLine:
    """発生回数に単価を掛けた明細行（見積もりの1行）。"""

    code: str
    label: str
    occurrences: float
    unit_rate_jpy: float       # アクティビティのフルコスト単価
    std_sec: float = 0.0
    activity_id: Optional[str] = None

    @property
    def amount_jpy(self) -> float:
        return round(self.occurrences * self.unit_rate_jpy, 4)

    @property
    def planned_sec(self) -> float:
        return round(self.occurrences * self.std_sec, 3)


@dataclass
class QuoteResult:
    per_unit_cost_jpy: float
    per_unit_price_jpy: float
    total_jpy: float
    monthly_qty: float
    margin_pct: float
    sga_pct: float
    work_cost_per_unit_jpy: float
    storage_per_unit_jpy: float
    shipping_per_unit_jpy: float
    cost_ratio: Optional[float]        # 見積単価 ÷ 貨物金額
    cost_ratio_ok: Optional[bool]      # JILS 3〜8% バンド内か（貨物金額未入力なら None）
    lines: List[PricedLine] = field(default_factory=list)
    missing_codes: List[str] = field(default_factory=list)


def compute_quote(
    lines: List[PricedLine],
    *,
    monthly_qty: float,
    storage_units: float = 0.0,
    storage_unit_price_jpy: float = 0.0,
    shipping_jpy_per_unit: float = 0.0,
    sga_pct: float = 0.0,
    margin_pct: float = 0.0,
    cargo_value_per_unit_jpy: Optional[float] = None,
    missing_codes: Optional[List[str]] = None,
) -> QuoteResult:
    """価格付き明細＋条件から1個あたり原価・見積単価・総額を算出する。"""
    qty = max(0.0, float(monthly_qty or 0.0))

    work_cost = round(sum(l.amount_jpy for l in lines), 4)
    monthly_storage = max(0.0, float(storage_units)) * max(0.0, float(storage_unit_price_jpy))
    storage_per_unit = round(monthly_storage / qty, 4) if qty > 0 else 0.0
    shipping_per_unit = round(max(0.0, float(shipping_jpy_per_unit)), 4)

    per_unit_cost = round(work_cost + storage_per_unit + shipping_per_unit, 4)
    uplift = 1.0 + max(0.0, float(sga_pct)) + max(0.0, float(margin_pct))
    per_unit_price = round(per_unit_cost * uplift, 4)
    total = monthly_total_jpy(per_unit_price, qty)

    cost_ratio: Optional[float] = None
    if isinstance(cargo_value_per_unit_jpy, (int, float)) and cargo_value_per_unit_jpy > 0:
        cost_ratio = round(per_unit_price / float(cargo_value_per_unit_jpy), 4)
    cost_ratio_ok = is_cost_ratio_ok(cost_ratio)

    return QuoteResult(
        per_unit_cost_jpy=per_unit_cost,
        per_unit_price_jpy=per_unit_price,
        total_jpy=total,
        monthly_qty=qty,
        margin_pct=round(float(margin_pct or 0.0), 4),
        sga_pct=round(float(sga_pct or 0.0), 4),
        work_cost_per_unit_jpy=work_cost,
        storage_per_unit_jpy=storage_per_unit,
        shipping_per_unit_jpy=shipping_per_unit,
        cost_ratio=cost_ratio,
        cost_ratio_ok=cost_ratio_ok,
        lines=list(lines),
        missing_codes=list(missing_codes or []),
    )


# =====================================================================
# W4: 物流費率の3区分・入力検証・見積内訳書
# =====================================================================
CostRatioBand = Literal["low", "ok", "high"]

COST_RATIO_MESSAGES = {
    "low": "物流費率が3%未満です。作業や費用の抜けがないか確認してください",
    "ok": "物流費率は目安（3〜8%）の範囲です",
    "high": "物流費率が8%を超えています。作業内容か単価の見直し候補です",
    None: "貨物の単価が未入力のため、物流費率は判定していません",
}


def cost_ratio_band(ratio: Optional[float]) -> Optional[CostRatioBand]:
    """物流費率（見積単価 ÷ 貨物単価）を3区分にする。

    根拠: JILS「物流コスト調査」の売上高物流コスト比率の実測レンジ 3〜8%
    （全業種平均 約5.3%）を目安にする。境界は両端を「ok」に含める。

        ratio < 0.03          → "low"（作業や費用の計上漏れの疑い）
        0.03 ≤ ratio ≤ 0.08   → "ok"
        ratio > 0.08          → "high"（作業内容か単価の見直し候補）
        None（貨物単価未入力） → None
    """
    if not isinstance(ratio, (int, float)) or isinstance(ratio, bool):
        return None
    r = float(ratio)
    if r < COST_RATIO_LOW:
        return "low"
    if r > COST_RATIO_HIGH:
        return "high"
    return "ok"


def is_cost_ratio_ok(ratio: Optional[float]) -> Optional[bool]:
    """作成時・再取得時で同じ判定にするための共通関数（区分が "ok" なら True）。"""
    band = cost_ratio_band(ratio)
    return None if band is None else band == "ok"


def cost_ratio_message(band: Optional[str]) -> str:
    """区分に対応する日本語の説明文（内訳書・画面で共通）。"""
    return COST_RATIO_MESSAGES.get(band, COST_RATIO_MESSAGES[None])


def _pct_text(x: float) -> str:
    v = round(x * 100, 1)
    return f"{int(v)}%" if v == int(v) else f"{v}%"


def validate_pack_mix(mix: Mapping[str, float], *, tol: float = 0.01) -> Optional[str]:
    """荷姿ミックス（パレット・ケース・バラの割合）の合計が 1±tol かを確かめる。

    荷姿ミックスは「1個（1オーダー）がどの荷姿で出るか」の構成比なので合計は 100%。
    合計がずれると各ピッキングの発生回数（= 割合）がそのまま過大/過小になり、
    見積額が比例してずれる。入力の丸め（33.3% ×3 など）を許すため ±1% は通す。
    正常なら None、外れていれば画面にそのまま出せる日本語の理由を返す。
    """
    total = 0.0
    for key in ("pallet", "case", "piece"):
        v = mix.get(key) if isinstance(mix, Mapping) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            total += float(v)
    if abs(total - 1.0) <= tol + 1e-9:
        return None
    return (
        "荷姿の割合（パレット・ケース・バラ）の合計を100%にしてください"
        f"（今は {_pct_text(total)}）"
    )


@dataclass
class DocumentLine:
    """見積内訳書の作業1行（保存済みの明細から作る）。"""

    line_no: int
    code: Optional[str]
    label: str
    occurrences_per_unit: float      # 1個あたり回数
    std_sec: float                   # 1回の標準時間（保存値 std_sec。旧明細は planned_sec ÷ occurrences）
    unit_rate_jpy: float             # 1回の単価
    amount_per_unit_jpy: float       # 1個あたり金額
    monthly_occurrences: float       # = occurrences_per_unit × monthly_qty
    monthly_amount_jpy: float        # = amount_per_unit_jpy × monthly_qty


def _f(v, default: float = 0.0) -> float:
    if isinstance(v, bool):
        return default
    if isinstance(v, (int, float)):
        return float(v)
    return default


ROUNDING_NOTE = (
    "表示の端数をそろえるため、一部の行を1銭（月の金額は1円）動かし、行の合計が小計・合計と"
    "一致するようにしています。"
)
# 修正 O4: 月の総額は規則（monthly_total_jpy）1本になり、保存値と表示がずれなくなったので
# 「数円ちがうことがある」の注記（旧 TOTAL_NOTE。TP-BH7-06・10）は出さない。


def allocate_rounded(values: List[float], total: float, digits: int) -> List[float]:
    """行の値を digits 桁に丸め、丸めた行の合計が round(total, digits) と一致するよう端数を配る。

    最大剰余法（ヘア式。比例配分の端数処理で使われる方法）: 各行を切り捨て、足りない（余る）
    単位を小数部の大きい（小さい）行から1単位ずつ足す（引く）。各行の動きは1単位未満。
    行ごとに四捨五入すると、例えば 1000.4 円が3行あると表示の合計 3,000 円と小計 3,001 円が
    合わなくなる（見積内訳書の検算で食い違う）ため。
    目標は round(total, digits)（小計の表示と同じ丸め。TP-BH5-06）。

    端数は金額のある行（値 > 0）にだけ配る。値0の行（入れていない費目）は小数部が0で
    「いちばん小さい」ため、余りを引くとき真っ先に選ばれて −0.01 円と出ていた（TP-BH6-03）。
    引くときは表示が0より大きい行からだけ引き、どの行もマイナスにしない。
    金額のある行が1つもないときだけ、従来どおり全部の行を候補にする（合計の一致を優先）。
    """
    if not values:
        return []
    scale = 10 ** digits
    # 目標は小計の表示（round(total, digits)）と同じ丸めにする。total * scale を丸めると、浮動小数の
    # 誤差で 19.945 → 1994.4999… → 1994 となり、小計 19.95 と行の合計 19.94 が1銭ずれる（TP-BH5-06）
    target = int(round(round(total, digits) * scale))
    raw = [v * scale for v in values]
    base = [math.floor(r + 1e-9) for r in raw]
    rem = target - sum(base)
    order = sorted(range(len(values)), key=lambda i: (-(raw[i] - base[i]), i))
    live = [i for i in order if values[i] > 0] or order
    k = 0
    while rem > 0:
        base[live[k % len(live)]] += 1
        rem -= 1
        k += 1
    k = 0
    while rem < 0:
        cands = [i for i in reversed(live) if base[i] > 0]
        if not cands:
            break  # これ以上引くとマイナスになる
        base[cands[k % len(cands)]] -= 1
        rem += 1
        k += 1
    return [b / scale for b in base]


def _shown_times_qty(per_unit_shown: float, qty: float) -> float:
    """表示の1個あたり金額（銭）× 月の出荷数。Decimal で掛けて浮動小数の誤差を入れない（TP-BH11-03）。"""
    if not (math.isfinite(per_unit_shown) and math.isfinite(qty)):
        return per_unit_shown * qty
    with localcontext() as ctx:
        ctx.prec = 60
        return float(Decimal(repr(float(per_unit_shown))) * Decimal(repr(float(qty))))


def build_document(quote_fields: Mapping, lines: List[Mapping]) -> dict:
    """保存済みの見積から内訳書の数値をすべて計算する（画面では計算しない）。

    quote_fields: monthly_qty / storage_units / storage_unit_price_jpy /
      shipping_jpy_per_unit / sga_pct / margin_pct / cargo_value_per_unit_jpy、
      保存値 per_unit_cost_jpy / per_unit_price_jpy / total_jpy / cost_ratio（あれば優先）。
    lines: code / label / occurrences / unit_rate_jpy / planned_sec / amount_jpy / std_sec（保存値。
      std_sec は TP-BH20-04 で追加。ないときは planned_sec ÷ occurrences）。

    式（compute_quote と同じフルコスト積み上げ。単価は作成時の保存値を使うので、
    後から作業の標準時間や費目を変えても内訳書の数字は変わらない＝監査で再現できる）:

        1個あたり作業原価 = Σ 明細の1個あたり金額
        月額保管費        = storage_units × storage_unit_price_jpy
        1個あたり保管費   = 月額保管費 ÷ monthly_qty
        1個あたり配送費   = shipping_jpy_per_unit、月額配送費 = 配送費 × monthly_qty
        1個あたり原価     = 作業原価 + 保管費 + 配送費
        販管費額          = 1個あたり原価 × sga_pct
        利益額            = 1個あたり原価 × margin_pct
        1個あたり見積単価 = 原価 + 販管費額 + 利益額
        月の総額          = 見積単価を銭まで四捨五入 × monthly_qty、円未満を四捨五入（monthly_total_jpy）
        物流費率          = 見積単価 ÷ 貨物単価（JILS 目安 3〜8% で判定）

    表示用の値（行の合計が小計・合計と一致するよう ``allocate_rounded`` で端数を配る）:
        shown.lines の 1個あたり金額（銭まで）の合計 = 作業原価（銭まで）
        shown.lines の月の金額（円まで）            = 表示の1個あたり金額 × monthly_qty（TP-BH11-03）
        shown.lines の月の金額（円まで）の合計       = monthly_work_jpy = 作業原価（銭まで）× monthly_qty
        shown.work + storage + shipping       = shown.cost（1個あたり原価）
        shown.cost + sga + margin             = shown.price（1個あたり見積単価）
        shown.total = total_jpy = monthly_total_jpy(price, monthly_qty)（月の総額。円まで）
    月の総額は、お客様が「表示の単価 × 月の出荷数」で検算して合うよう、表示した単価から出す
    （TP-BH7-06・10、修正 O4）。見積の作成・取得・一覧と同じ規則なので、保存値 total_jpy は使わない。
    端数を動かした行があれば rounding_notes に注記を入れる（呼び出し側が notes に足す）。
    """
    qty = max(0.0, _f(quote_fields.get("monthly_qty")))
    doc_lines: List[DocumentLine] = []
    for i, l in enumerate(lines, start=1):
        occ = _f(l.get("occurrences"))
        planned = _f(l.get("planned_sec"))
        amount = _f(l.get("amount_jpy"))
        # 1回の標準時間は、見積を作ったときに保存した値（TP-BH20-04）。丸めた予定秒 ÷ 回数で割り戻すと
        # 回数が少ない作業ほどずれる（0.123 ÷ 0.01 = 12.3）。保存値のない旧明細だけ割り戻す。
        saved_std = l.get("std_sec")
        if isinstance(saved_std, (int, float)) and not isinstance(saved_std, bool):
            std = round(float(saved_std), 3)
        else:
            std = round(planned / occ, 3) if occ > 0 else 0.0
        doc_lines.append(DocumentLine(
            line_no=i,
            code=l.get("code"),
            label=str(l.get("label") or l.get("code") or ""),
            occurrences_per_unit=round(occ, 4),
            std_sec=std,
            unit_rate_jpy=round(_f(l.get("unit_rate_jpy")), 4),
            amount_per_unit_jpy=round(amount, 4),
            monthly_occurrences=round(occ * qty, 2),
            monthly_amount_jpy=round(amount * qty, 2),
        ))

    work = round(sum(d.amount_per_unit_jpy for d in doc_lines), 4)
    monthly_storage = round(
        max(0.0, _f(quote_fields.get("storage_units")))
        * max(0.0, _f(quote_fields.get("storage_unit_price_jpy"))), 2
    )
    storage_per_unit = round(monthly_storage / qty, 4) if qty > 0 else 0.0
    shipping_per_unit = round(max(0.0, _f(quote_fields.get("shipping_jpy_per_unit"))), 4)
    monthly_shipping = round(shipping_per_unit * qty, 2)

    per_unit_cost = round(work + storage_per_unit + shipping_per_unit, 4)
    saved_cost = quote_fields.get("per_unit_cost_jpy")
    if isinstance(saved_cost, (int, float)) and not isinstance(saved_cost, bool):
        per_unit_cost = round(float(saved_cost), 4)
    sga_pct = max(0.0, _f(quote_fields.get("sga_pct")))
    margin_pct = max(0.0, _f(quote_fields.get("margin_pct")))
    sga_amount = round(per_unit_cost * sga_pct, 4)
    margin_amount = round(per_unit_cost * margin_pct, 4)
    per_unit_price = round(per_unit_cost + sga_amount + margin_amount, 4)
    saved_price = quote_fields.get("per_unit_price_jpy")
    if isinstance(saved_price, (int, float)) and not isinstance(saved_price, bool):
        per_unit_price = round(float(saved_price), 4)
    # 修正 O4: 月の総額は規則で出す（保存値 total_jpy は使わない。直す前に保存した見積も同じ値になる）
    total = monthly_total_jpy(per_unit_price, qty)

    cost_ratio = quote_fields.get("cost_ratio")
    if not isinstance(cost_ratio, (int, float)) or isinstance(cost_ratio, bool):
        cargo = _f(quote_fields.get("cargo_value_per_unit_jpy"))
        cost_ratio = round(per_unit_price / cargo, 4) if cargo > 0 else None
    band = cost_ratio_band(cost_ratio)

    # 表示用の値（端数配分）
    moved = False
    per_unit_shown = allocate_rounded([d.amount_per_unit_jpy for d in doc_lines], price_to_sen(work), 2)
    # TP-BH11-03: 行の月の金額は「表示の1個あたり金額（銭）× 月の出荷数」から出す（月の総額と同じ考え方。
    # 丸める前の金額 × 数量だと、表の数字だけで検算したときに ¥15 ずれる）。小計は 作業の小計（銭）× 数量
    exact_monthly = [_shown_times_qty(pu, qty) for pu in per_unit_shown]
    monthly_shown = allocate_rounded(exact_monthly, monthly_total_jpy(price_to_sen(work), qty), 0)
    shown_lines: List[dict] = []
    for d, pu, mo, ex in zip(doc_lines, per_unit_shown, monthly_shown, exact_monthly):
        shown_lines.append({"line_no": d.line_no, "amount_per_unit_jpy": pu, "monthly_amount_jpy": mo})
        ex_r = _round_half_up_dec(ex, 0)
        moved = moved or pu != price_to_sen(d.amount_per_unit_jpy) or (
            ex_r is not None and mo != float(ex_r))
    # 修正 O4: 銭までの表示は総額の規則と同じ四捨五入（price_to_sen）にそろえる。単価だけ変えると、
    # 販管費・利益0%で 原価 55.305 → 55.30・単価 → 55.31 となり、0% の販管費に 0.01 円が出る
    work_s = price_to_sen(work)
    cost_s = price_to_sen(per_unit_cost)
    price_s = price_to_sen(per_unit_price)
    storage_s, shipping_s = allocate_rounded([storage_per_unit, shipping_per_unit], cost_s - work_s, 2)
    sga_s, margin_s = allocate_rounded([sga_amount, margin_amount], price_s - cost_s, 2)
    moved = moved or (storage_s, shipping_s, sga_s, margin_s) != (
        price_to_sen(storage_per_unit), price_to_sen(shipping_per_unit), price_to_sen(sga_amount),
        price_to_sen(margin_amount))
    total_s = total  # = monthly_total_jpy（表示の単価 price_s × 数量、円未満を四捨五入）
    shown = {"work": work_s, "storage": storage_s, "shipping": shipping_s, "cost": cost_s,
             "sga": sga_s, "margin": margin_s, "price": price_s, "total": total_s,
             "lines": shown_lines}
    notes = [ROUNDING_NOTE] if moved else []

    return {
        "lines": doc_lines,
        "monthly_qty": qty,
        "work_cost_per_unit_jpy": work,
        "storage_per_unit_jpy": storage_per_unit,
        "shipping_per_unit_jpy": shipping_per_unit,
        "per_unit_cost_jpy": per_unit_cost,
        "sga_pct": round(sga_pct, 4),
        "margin_pct": round(margin_pct, 4),
        "sga_amount_per_unit_jpy": sga_amount,
        "margin_amount_per_unit_jpy": margin_amount,
        "per_unit_price_jpy": per_unit_price,
        "total_jpy": total,
        "monthly_storage_jpy": monthly_storage,
        "monthly_shipping_jpy": monthly_shipping,
        "monthly_work_jpy": float(sum(monthly_shown)),
        "shown": shown,
        "rounding_notes": notes,
        "cost_ratio": cost_ratio,
        "cost_ratio_band": band,
        "cost_ratio_message": cost_ratio_message(band),
    }


def code_for_label(label: Optional[str]) -> Optional[str]:
    """表示名から標準作業コードを逆引きする（code 列がない旧明細の補完用）。"""
    if not label:
        return None
    for code, name in STANDARD_ACTIVITIES.items():
        if name == label:
            return code
    return None
