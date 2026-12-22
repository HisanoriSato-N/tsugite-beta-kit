"""WMSデータ柔軟取込エンジン（決定論部分）。

任意のWMS書き出し（CSV/TSV/テキスト）を、正準フィールドへマッピングして
正規化する。列名はWMS毎にバラバラなので、対応付けは2段構え:

  1. LLM（Claude）に ヘッダ＋サンプル行 を見せて列対応を推定させる（柔軟・本命）
  2. LLM未設定/失敗時は、既知の別名辞書によるヒューリスティックへフォールバック

このモジュールは 1 のツールスキーマ提供と結果検証、2 のヒューリスティック、
および エンコーディング/区切り自動判定・正規化・ABC・工数集計 の決定論処理を
すべて純粋関数で提供する（LLM呼び出し自体は呼び出し側＝router が行う）。
"""
from __future__ import annotations

import csv
import io
import math
import re
import unicodedata
from datetime import date as _date
from typing import Dict, List, Mapping, Optional, Tuple

from .quote import STANDARD_ACTIVITIES

# 正準フィールド（一般的なWMS出荷データに現れる項目。JPWMS等の調査に基づく）。
CANONICAL_FIELDS: List[Tuple[str, str]] = [
    ("order_no", "伝票番号 / お客様管理番号 / 受注番号 / order id"),
    ("ship_date", "出荷日 / 出荷予定日 / date"),
    ("store_code", "得意先 / 店舗 / お届け先 コード"),
    ("item_code", "商品コード / 品番 / JAN / SKU"),
    ("item_name", "商品名 / 品名"),
    ("qty", "数量 / 出荷数 / 個数"),
    ("uom", "荷姿 / 出荷単位（ケース/ボール/バラ/パレット）"),
    ("location_code", "ロケーション / 棚番"),
    ("carrier_code", "運送会社 / 配送便"),
    ("lot", "ロット / 製造番号"),
    ("expiry", "賞味期限 / 消費期限"),
    ("worker_code", "作業者 / 担当者 コード"),
    ("remarks", "備考 / 摘要 / 作業指示（ラッピング・封入・小分け等の指示が入る）"),
]
CANONICAL_NAMES = [name for name, _ in CANONICAL_FIELDS]

# ヒューリスティック用の別名（小文字化した部分一致）。
_HEADER_ALIASES: Dict[str, List[str]] = {
    "order_no": ["伝票", "受注", "注文", "管理番号", "お客様管理", "order", "denpyo", "slip"],
    "ship_date": ["出荷日", "出荷予定", "出荷年月日", "日付", "date", "納品日"],
    "store_code": ["店舗", "得意先", "届け先", "出荷先", "納品先", "customer", "store", "shipto"],
    "item_code": ["商品コード", "商品cd", "品番", "品目コード", "jan", "sku", "item", "code", "product"],
    "item_name": ["商品名", "品名", "品目名", "name", "item name", "product name"],
    "qty": ["数量", "出荷数", "出数", "個数", "本数", "qty", "quantity", "出荷数量"],
    "uom": ["荷姿", "出荷単位", "単位", "uom", "unit", "入数"],
    "location_code": ["ロケーション", "ロケ", "棚番", "棚", "location", "loc", "bin"],
    "carrier_code": ["運送", "配送", "運送会社", "便", "carrier", "delivery"],
    "lot": ["ロット", "lot", "製造番号", "製番"],
    "expiry": ["賞味期限", "消費期限", "期限", "expiry", "expiration", "best before"],
    "worker_code": ["作業者", "担当", "社員", "worker", "staff", "operator"],
    "remarks": ["備考", "摘要", "note", "remarks", "作業指示", "指示", "memo", "comment"],
}

# 荷姿の正規化（部分一致・小文字）。
_UOM_RULES: List[Tuple[str, List[str]]] = [
    ("PL", ["pl", "パレット", "pallet", "ﾊﾟﾚｯﾄ"]),
    ("CS", ["cs", "c/s", "ケース", "ｹｰｽ", "case", "carton", "外箱", "ct"]),
    ("BL", ["bl", "b/l", "ボール", "ﾎﾞｰﾙ", "内箱", "inner", "小箱"]),
    ("PC", ["pc", "pcs", "ea", "バラ", "ﾊﾞﾗ", "ピース", "piece", "個", "本", "点", "単品"]),
]

_WRAP_KEYS = ["ラッピング", "ﾗｯﾋﾟﾝｸﾞ", "のし", "熨斗", "ギフト", "gift", "wrap", "包装", "化粧箱"]
_INSERT_KEYS = ["封入", "同梱", "チラシ", "挿入", "同封", "insert", "leaflet", "リーフレット", "カタログ"]
_SPLIT_KEYS = ["小分け", "端数", "バラし", "ばらし", "小口", "split"]
_NUM_NEAR = re.compile(r"(\d+)\s*(?:枚|点|部|通|セット|個)")
_SPLIT_NUM = re.compile(r"(\d+)\s*個?\s*で\s*1|1\s*[=＝:：]\s*(\d+)")


# --------------------------------------------------------------------------
# パース（エンコーディング・区切り自動判定）
# --------------------------------------------------------------------------
def decode_bytes(data: bytes) -> Tuple[str, str]:
    """バイト列を日本語WMSでよくある順に試して復号する。

    先頭が UTF-16 の BOM（FF FE / FE FF）なら UTF-16 として読む。Excel の「Unicode テキスト」は
    UTF-16・BOM 付き・タブ区切りで、従来は latin-1 で読んで文字のあいだに NUL が入り、見出しが
    読めなかった（TP-BH20-06）。
    """
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8-sig", "utf-8", "cp932", "euc-jp", "latin-1"):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace"), "utf-8"


def sniff_delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:5])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        return dialect.delimiter
    except Exception:  # noqa: BLE001 - fall back to a frequency vote
        counts = {d: sample.count(d) for d in [",", "\t", ";", "|"]}
        best = max(counts, key=counts.get)
        return best if counts[best] > 0 else ","


_CTRL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_cell(value: str) -> str:
    """CSV の1欄から NUL と制御文字（タブ・改行は残す）を取り除く（TP-BH8-08）。

    古い WMS・基幹システムの固定長出力は欄を NUL で埋めることがある。本番 Postgres（psycopg2）は
    文字に NUL を入れられず保存が 500 になり、テストの SQLite では通ってしまうため、読む時点で消す。
    """
    if not value:
        return value
    return _CTRL_CHARS.sub("", value)


def parse_delimited(data: bytes) -> Tuple[List[str], List[Dict[str, str]], str, str]:
    """バイト列 → (ヘッダ, 行dictのリスト, エンコーディング, 区切り)。

    バイナリ（画像・Excel 本体など）は csv モジュールが ``csv.Error``
    （引用なしの欄に改行など）を出す。500 にせず「読めない」扱いにするため、
    そのときは空のヘッダを返す（呼び出し側は空ヘッダを 400 にしている）。
    """
    headers, records, encoding, delimiter, _lines = parse_delimited_lines(data)
    return headers, records, encoding, delimiter


def parse_delimited_lines(
    data: bytes, *, max_rows: Optional[int] = None,
) -> Tuple[List[str], List[Dict[str, str]], str, str, List[int]]:
    """parse_delimited と同じ結果に、各行がファイルの何行目から始まるか（1始まり）を足して返す。

    空行・欄がすべて空の行は捨てるが、行番号はファイルのまま数える。引用符の中に改行がある欄は、
    その行の始まりの行番号にする。取り込まなかった行を「◯行目」と知らせるのに使う（TP-BH10-03）。
    max_rows を渡すと、データ行を max_rows + 1 行（打ち切ったかがわかるよう1行多く）読んだところで
    止める。100万行のファイルを全部 dict にしてメモリが足りなくならないように（TP-BH15-05）。
    """
    text, encoding = decode_bytes(data)
    delimiter = sniff_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows_raw: List[List[str]] = []
    starts: List[int] = []
    prev_end = 0
    try:
        for r in reader:
            start = prev_end + 1
            prev_end = reader.line_num
            if any(c.strip() for c in r):
                rows_raw.append(r)
                starts.append(start)
                if max_rows is not None and len(rows_raw) > max_rows + 1:
                    break
    except csv.Error:
        return [], [], encoding, delimiter, []
    # NUL・制御文字は欄ごとに消す（本番 Postgres は NUL を保存できず 500。TP-BH8-08）。
    # 復号した全文から先に消すと、バイナリの判定（csv.Error）が変わるので読んだ後に消す。
    cleaned = [([clean_cell(c) for c in r], n) for r, n in zip(rows_raw, starts)]
    cleaned = [(r, n) for r, n in cleaned if any(c.strip() for c in r)]
    if not cleaned:
        return [], [], encoding, delimiter, []
    headers = [h.strip() for h in cleaned[0][0]]
    records: List[Dict[str, str]] = []
    lines: List[int] = []
    for r, n in cleaned[1:]:
        rec = {headers[i]: (r[i] if i < len(r) else "") for i in range(len(headers))}
        records.append(rec)
        lines.append(n)
    return headers, records, encoding, delimiter, lines


# --------------------------------------------------------------------------
# 列マッピング（ヒューリスティック / LLM結果の検証）
# --------------------------------------------------------------------------
def heuristic_mapping(headers: List[str]) -> Dict[str, Optional[str]]:
    """既知別名によるヒューリスティック列対応（LLM未使用時のフォールバック）。"""
    mapping: Dict[str, Optional[str]] = {name: None for name in CANONICAL_NAMES}
    used: set = set()
    lowered = [(h, h.lower().strip()) for h in headers]
    for canonical, aliases in _HEADER_ALIASES.items():
        for h, hl in lowered:
            if h in used:
                continue
            if any(a in hl for a in aliases):
                mapping[canonical] = h
                used.add(h)
                break
    return mapping


def normalize_llm_mapping(raw: Mapping, headers: List[str]) -> Dict[str, Optional[str]]:
    """LLMが返したマッピングを、実在ヘッダに限定して検証・正規化する。"""
    header_set = set(headers)
    out: Dict[str, Optional[str]] = {name: None for name in CANONICAL_NAMES}
    columns = raw.get("columns") if isinstance(raw, Mapping) else None
    if isinstance(columns, Mapping):
        for canonical, source in columns.items():
            if canonical in out and isinstance(source, str) and source in header_set:
                out[canonical] = source
    elif isinstance(columns, list):
        for entry in columns:
            if not isinstance(entry, Mapping):
                continue
            canonical = entry.get("canonical")
            source = entry.get("source")
            if canonical in out and isinstance(source, str) and source in header_set:
                out[canonical] = source
    return out


def mapping_tool_schema() -> dict:
    """Claude forced tool-use の入力スキーマ（emit_mapping）。"""
    return {
        "type": "object",
        "properties": {
            "columns": {
                "type": "object",
                "description": "正準フィールド名 → 元CSVのヘッダ名。該当が無ければ省略。",
                "properties": {name: {"type": "string"} for name in CANONICAL_NAMES},
                "additionalProperties": False,
            }
        },
        "required": ["columns"],
        "additionalProperties": False,
    }


def mapping_instruction() -> str:
    fields = "\n".join(f"- {name}: {desc}" for name, desc in CANONICAL_FIELDS)
    return (
        "あなたは物流WMSデータの統合を専門とするデータエンジニアです。"
        "与えられたCSVのヘッダ行とサンプル行を見て、各『正準フィールド』に最も対応する"
        "元のヘッダ名を1つ割り当ててください。対応する列が無い正準フィールドは省略します。"
        "推測は列名とサンプル値の両方から行い、確信が持てない対応は付けないこと。\n\n"
        "正準フィールド:\n" + fields
    )


# --------------------------------------------------------------------------
# 正規化（値変換・付帯フラグ推定）
# --------------------------------------------------------------------------
def normalize_uom(value: str) -> str:
    v = (value or "").lower().strip()
    if not v:
        return "PC"
    for code, keys in _UOM_RULES:
        if any(k in v for k in keys):
            return code
    return "PC"


_YMD_SEP_RE = re.compile(r"^\s*(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})")


def parse_date(value: str) -> Optional[str]:
    """様々な日付表記を YYYY-MM-DD に正規化。不定形は原文（trim）を返す。

    区切りつきの年月日（2026/1/5・2026-1-5・2026.1.5・2026年1月5日、後ろに時刻があってもよい）は
    ゼロ埋めなしでも先に読む。Excel の日本語ロケールで書き出した CSV は「2026/1/5」になり、
    数字だけ拾うと8桁にならず原文のまま保存され、予測・ABC の期間・ダッシュボードの売上
    （'YYYY-MM-DD' で保存）と突き合わなくなるため。全角数字・全角記号は NFKC で半角にする。
    実在しない日付は従来どおり原文を返す（8桁の 20260231 も同じ。TP-BH9-09）。
    """
    s = unicodedata.normalize("NFKC", value or "").strip()
    if not s:
        return None
    m = _YMD_SEP_RE.match(s)
    if m:
        try:
            return _date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return s
    digits = re.sub(r"\D", "", s)
    if len(digits) >= 8:
        y, m, d = digits[0:4], digits[4:6], digits[6:8]
        if "1900" <= y <= "2999":
            # 8桁でも実在する日か確かめる（20260231 を 2026-02-31 にしない。TP-BH9-09）。
            # 実在しない日は区切りつきと同じく原文を返し、期間の絞り込み・集計に入れない。
            try:
                return _date(int(y), int(m), int(d)).isoformat()
            except ValueError:
                return s
    return s


# 備考から読む封入点数・小分け単位の上限（見積の insert_count le=50・split_unit le=1000 と同じ）。
# 超える行は数量と同じく「取り込まなかった行」にする。上限なしで保存すると、本番の INTEGER を超えて
# 保存で 500、400桁なら回数の計算（float）で 500 になっていた（TP-BH14-07）。
WMS_INSERT_MAX = 50
WMS_SPLIT_MAX = 1000
_FLAG_DIGITS_MAX = 12   # これより長い数字は読まずに「大きすぎる」とする（int() の桁数の上限も避ける）


def _flag_int(digits: str) -> int:
    """備考の数字を int にする。長すぎる数字は上限を確実に超える値にする。"""
    s = digits.lstrip("0") or "0"
    return int(s) if len(s) <= _FLAG_DIGITS_MAX else 10 ** _FLAG_DIGITS_MAX


def flags_too_large_reason(insert_count: int, split_unit: int) -> Optional[str]:
    """封入点数・小分け単位が上限を超えていれば、取り込まなかった理由。収まれば None。"""
    if insert_count > WMS_INSERT_MAX:
        return f"備考の封入点数が大きすぎます（{WMS_INSERT_MAX}点まで）"
    if split_unit > WMS_SPLIT_MAX:
        return f"備考の小分け単位が大きすぎます（{WMS_SPLIT_MAX:,}個まで）"
    return None


_INSERT_GAP = 3   # 封入のキーワードと「◯枚」の間に入ってよい文字数（空白・「物」「：」など）


def _insert_number(t: str, tl: str, split_match) -> Optional[str]:
    """封入点数の数字。封入のキーワード（同梱・チラシなど）のすぐ前後にある「◯枚/◯点…」だけを読む。

    備考の全体から最初の数字を拾うと、「6個で1に小分け・チラシ同梱」の 6（小分けの単位）や
    「化粧箱12個入り」の 12（入数）を封入点数として数え、封入の回数・原価がふくらんでいた（TP-BH18-06）。
    小分けの指示の数字と、すぐ後に「入」が続く数字（入数）は読まない。見つからなければ None（1点）。
    """
    spans = []
    for k in _INSERT_KEYS:
        kl = k.lower()
        start = tl.find(kl)
        while start >= 0:
            spans.append((start, start + len(kl)))
            start = tl.find(kl, start + 1)
    for m in _NUM_NEAR.finditer(t):
        if split_match and m.start() < split_match.end() and split_match.start() < m.end():
            continue
        if t[m.end():m.end() + 1] == "入":
            continue
        for a, b in spans:
            if 0 <= a - m.end() <= _INSERT_GAP or 0 <= m.start() - b <= _INSERT_GAP:
                return m.group(1)
    return None


def derive_flags(remarks: str) -> Tuple[bool, int, int]:
    """備考テキストから (wrap, insert_count, split_unit) を推定する。

    数字は ``_flag_int`` で読む（長すぎる数字でも落ちない）。上限の確かめは ``flags_too_large_reason``。
    """
    t = remarks or ""
    tl = t.lower()
    wrap = any(k.lower() in tl for k in _WRAP_KEYS)

    ms = _SPLIT_NUM.search(t)
    insert_count = 0
    if any(k.lower() in tl for k in _INSERT_KEYS):
        m = _insert_number(t, tl, ms)
        insert_count = _flag_int(m) if m else 1

    split_unit = 0
    if ms:
        split_unit = _flag_int(ms.group(1) or ms.group(2) or "0")
    elif any(k.lower() in tl for k in _SPLIT_KEYS):
        split_unit = 2  # 数値不明の小分け指示（>0 で SPLIT 作業が発生する意味）
    return wrap, insert_count, split_unit


# 1行の数量の上限（絶対値。見積の月の出荷数の上限 QUOTE_QTY_MAX と同じ 10億）。これを超える行・
# 有限でない行（310桁以上の数字は float で inf になる）は保存しない（TP-BH9-06）。
WMS_QTY_MAX = 1e9
# 取り込まなかった行は、先頭のこの件数だけ保存・返却し、総数は skipped_count で返す（TP-BH10-08）。
# 全部を残すと、5万行すべて読めない取込1件で一覧の応答が数MBになる。画面に出すのは先頭10件と件数。
WMS_SKIPPED_MAX = 50
_QTY_NUMBER_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
# 日本語入力のまま打ったマイナス（長音「ー」U+30FC。半角「ｰ」は NFKC で U+30FC）と全角ダッシュ
# 「—」U+2014・「―」U+2015 も、数の前後にあればマイナスとして読む（TP-BH13-10）
_QTY_MINUS_CHARS = "\u2212\u2010\u2012\u2013\u2014\u2015\u30fc"
_QTY_MINUS_RE = re.compile(rf"[▲△{_QTY_MINUS_CHARS}](?=[\d.])")
# 数の後ろのマイナス（SAP などの「5-」）と、全体を囲む括弧（会計の「(5)」）。TP-BH12-11
_QTY_TRAIL_MINUS_CHARS_RE = re.compile(rf"(?<=[\d.])[{_QTY_MINUS_CHARS}](?![\d.])")
_QTY_ABS_RE = r"(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_QTY_PAREN_RE = re.compile(rf"^\(({_QTY_ABS_RE})\)")
_QTY_TRAIL_MINUS_RE = re.compile(rf"^({_QTY_ABS_RE})-(?![\d.])")


def parse_qty(value: str) -> Tuple[Optional[float], Optional[str]]:
    """数量の欄を数にする。戻り値は (数, 読めないときの理由)。

    空欄は 0（従来どおり）。3桁区切り・全角数字・前後の空白は許す。指数表記（Excel の 1.2E+04）は
    数として読む（以前は E と + を消して 1.204 にしていた。TP-BH9-08）。「12個」のように単位が
    付いた値は、数がちょうど1つならその数を読む。読めない値は 0 にせず理由を返す。
    有限でない値・絶対値が ``WMS_QTY_MAX`` を超える値も理由を返す（TP-BH9-06）。
    「▲5」「△5」「−5」（U+2212）などのマイナス表記は −5 として読む（TP-BH11-09）。
    末尾マイナス「5-」と括弧「(5)」も −5 として読む。符号・括弧が余る値は読めないとする（TP-BH12-11）。
    """
    raw = unicodedata.normalize("NFKC", value or "").strip()
    s = raw.replace(",", "").replace(" ", "")
    if not s:
        return 0.0, None
    # 日本式のマイナス（▲5・△5）と、NFKC で '-' にならないマイナス記号（− U+2212・‐ U+2010 など）は
    # 数の前にあれば '-' として読む。単位の文字として飛ばすと、返品・訂正の行が +5 になる（TP-BH11-09）
    s = _QTY_MINUS_RE.sub("-", s)
    # 基幹システムの書き出しの末尾マイナス「5-」と、会計の括弧「(5)」は −5 として読む。
    # 以前は記号を単位の文字として飛ばし、返品・訂正の行が +5 になっていた（TP-BH12-11）
    s = _QTY_TRAIL_MINUS_CHARS_RE.sub("-", s)
    m = _QTY_PAREN_RE.match(s) or _QTY_TRAIL_MINUS_RE.match(s)
    if m:
        s = "-" + m.group(1) + s[m.end():]
    nums = _QTY_NUMBER_RE.findall(s)
    # 数がちょうど1つで、ほかに数字がない（単位などの文字だけ）なら読む。「1-2」「1.2.3」のように
    # 数が2つ以上ある・数がない値は読めないとする。残りに符号・括弧があれば（「(5」「5+」「5--」など、
    # プラスかマイナスか決められない）黙って読まず、読めない行として返す（TP-BH12-11）。
    rest = _QTY_NUMBER_RE.sub("", s, count=1)
    if len(nums) != 1 or re.search(r"[\d\-+()]", rest):
        shown = raw if len(raw) <= 30 else raw[:30] + "…"
        return None, f"数量が数字ではありません（{shown}）"
    qty = float(nums[0])
    if not math.isfinite(qty) or abs(qty) > WMS_QTY_MAX:
        return None, "数量が大きすぎます（1行10億まで）"
    return qty, None


def apply_mapping(
    records: List[Dict[str, str]], mapping: Dict[str, Optional[str]],
    *, skipped: Optional[List[Dict]] = None,
    lines: Optional[List[int]] = None,
) -> List[Dict]:
    """列マッピングを全行に適用して正規化レコードを生成する。

    数量が読めない・有限でない・大きすぎる行は入れず、``skipped`` に {line, reason} を足す
    （line は見出しを1行目とした行番号。売上 CSV の parse_revenue_rows と同じ。TP-BH9-06・08）。
    ``lines``（parse_delimited_lines の行番号）を渡すと、line はファイルの実際の行番号
    （空行・改行入りの欄も数える）になる（TP-BH10-03）。
    """
    out: List[Dict] = []
    for i, rec in enumerate(records):

        def col(field: str) -> str:
            src = mapping.get(field)
            return (rec.get(src, "") if src else "").strip()

        qty, reason = parse_qty(col("qty"))
        if qty is None:
            if skipped is not None:
                line = lines[i] if lines is not None and i < len(lines) else i + 2
                skipped.append({"line": line, "reason": reason})
            continue
        remarks = col("remarks")
        wrap, insert_count, split_unit = derive_flags(remarks)
        too_large = flags_too_large_reason(insert_count, split_unit)
        if too_large is not None:
            # 封入点数・小分け単位が大きすぎる行も、数量と同じく取り込まない（TP-BH14-07）
            if skipped is not None:
                line = lines[i] if lines is not None and i < len(lines) else i + 2
                skipped.append({"line": line, "reason": too_large})
            continue
        out.append({
            "order_no": col("order_no") or None,
            "ship_date": parse_date(col("ship_date")),
            "store_code": col("store_code") or None,
            "carrier_code": col("carrier_code") or None,
            "item_code": col("item_code") or None,
            "item_name": col("item_name") or None,
            "qty": qty,
            "uom": normalize_uom(col("uom")),
            "location_code": col("location_code") or None,
            "worker_code": col("worker_code") or None,
            "lot": col("lot") or None,
            "expiry": col("expiry") or None,
            "wrap_flag": wrap,
            "insert_count": insert_count,
            "split_unit": split_unit,
        })
    return out


# --------------------------------------------------------------------------
# 集計（ABC / 延べ工数・原価）
# --------------------------------------------------------------------------
_UOM_TO_PICK = {"PL": "PICK-PALLET", "CS": "PICK-CASE", "BL": "PICK-CASE", "PC": "PICK-PIECE"}


def compute_abc(records: List[Dict], *, top: int = 200) -> List[Dict]:
    """商品別の出荷数でパレート集計し A/B/C ランクを付ける（取込ごとの表。累積70/90/100）。

    順位の決め方はセンター全体の ABC（``compute_abc_center``）・棚最適化・需要予測と同じ
    ``_abc_assign``: 先頭の品目は必ず A、同じ数量は品目コード順、品目ごとの値が0未満なら0として数える、
    累積の浮動小数の誤差は ``_ABC_EPS`` まで許す。以前はこの表だけ古い規則（先頭 A の保証なし・
    読んだ順）で、80/15/5 の取込でいちばん出る品目が B と出ていた（TP-BH12-01）。
    """
    agg: Dict[str, Dict] = {}
    for r in records:
        # 商品コードが空の行は数えない（棚最適化・需要予測と同じ母数。TP-BH16-03）
        code = str(r.get("item_code") or "").strip()
        if not code:
            continue
        a = agg.setdefault(code, {"item_code": code, "item_name": None, "qty": 0.0})
        if not a["item_name"] and r.get("item_name"):
            a["item_name"] = r.get("item_name")
        a["qty"] += float(r.get("qty") or 0.0)
    ordered = _abc_rank_order(list(agg.values()), "qty")
    ranks = _abc_assign(ordered, "qty", 0.70, 0.90)
    out: List[Dict] = []
    for x in ordered[:top]:
        rank, share, cum = ranks[x["item_code"]]
        out.append({
            "item_code": x["item_code"],
            "item_name": x["item_name"],
            "qty": round(x["qty"], 2),
            "share": round(share, 4),
            "cum_share": round(cum, 4),
            "rank": rank,
        })
    return out


def _occurrences(rec: Dict) -> List[Tuple[str, float]]:
    """1明細（qty=数量）あたりの (アクティビティコード, 総発生回数)。"""
    q = float(rec.get("qty") or 0.0)
    if q <= 0:
        return []
    occ: List[Tuple[str, float]] = []
    occ.append((_UOM_TO_PICK.get(rec.get("uom") or "PC", "PICK-PIECE"), q))
    if rec.get("wrap_flag"):
        occ.append(("WRAP", q))
    ins = int(rec.get("insert_count") or 0)
    if ins > 0:
        occ.append(("INSERT", ins * q))
    if int(rec.get("split_unit") or 0) > 0:
        occ.append(("SPLIT", q))
    occ.append(("PACK", q))
    return occ


def compute_workload(
    records: List[Dict],
    activities_by_code: Mapping[str, Mapping],
    full_rate_jpy: float,
) -> Dict:
    """正規化レコードを標準時間×原価で集計し、延べ工数・コスト・日別内訳を返す。

    activities_by_code: {code: {"std_sec": float, "material_cost_jpy": float, "name": str}}
    """
    by_date: Dict[str, Dict] = {}
    by_activity: Dict[str, Dict] = {}
    missing: set = set()
    total_qty = 0.0
    total_sec = 0.0
    total_cost = 0.0

    for rec in records:
        total_qty += float(rec.get("qty") or 0.0)
        date = rec.get("ship_date") or "(日付なし)"
        dslot = by_date.setdefault(
            date, {"date": date, "qty": 0.0, "picked_qty": 0.0, "sec": 0.0, "cost": 0.0})
        q = float(rec.get("qty") or 0.0)
        dslot["qty"] += q
        # ピッキングが起きた数量（数量が0より大きい行だけ。原価・時間の _occurrences と同じ数え方）。
        # 単位原価・生産性の分母に使う。差し引きの qty で割ると、返品のある日だけ単位原価が跳ねた（TP-BH15-06）
        if q > 0:
            dslot["picked_qty"] += q
        for code, occ in _occurrences(rec):
            act = activities_by_code.get(code)
            if act is None:
                missing.add(code)
                continue
            std_sec = float(act.get("std_sec") or 0.0)
            material = float(act.get("material_cost_jpy") or 0.0)
            sec = std_sec * occ
            cost = sec / 3600.0 * float(full_rate_jpy) + material * occ
            total_sec += sec
            total_cost += cost
            dslot["sec"] += sec
            dslot["cost"] += cost
            slot = by_activity.setdefault(
                code, {"code": code, "label": STANDARD_ACTIVITIES.get(code, code),
                       "occurrences": 0.0, "sec": 0.0, "cost": 0.0})
            slot["occurrences"] += occ
            slot["sec"] += sec
            slot["cost"] += cost

    for d in by_date.values():
        d["sec"] = round(d["sec"], 1)
        d["cost"] = round(d["cost"], 2)
        d["qty"] = round(d["qty"], 2)
        d["picked_qty"] = round(d["picked_qty"], 2)
    for a in by_activity.values():
        a["sec"] = round(a["sec"], 1)
        a["cost"] = round(a["cost"], 2)
        a["occurrences"] = round(a["occurrences"], 2)

    return {
        "total_qty": round(total_qty, 2),
        "total_sec": round(total_sec, 1),
        "total_hours": round(total_sec / 3600.0, 2),
        "total_cost_jpy": round(total_cost, 2),
        "by_date": sorted(by_date.values(), key=lambda x: x["date"]),
        "by_activity": sorted(by_activity.values(), key=lambda x: x["cost"], reverse=True),
        "missing_codes": sorted(missing),
    }


# --------------------------------------------------------------------------
# W8: センター横断の ABC（数量基準・ヒット数＝出荷行数基準）
# --------------------------------------------------------------------------
ABC_RANKS = ("A", "B", "C")
_ABC_EPS = 1e-9          # 累積構成比の浮動小数の誤差（0.7000000001 を B にしない）
_PARETO_MAX_POINTS = 200  # パレート曲線の点の上限（5,000品目でも画面が重くならないよう間引く）


def _abc_rank_order(items: List[Dict], key: str) -> List[Dict]:
    """key の値の降順、同じ値は item_code の昇順（決定論）。"""
    return sorted(items, key=lambda x: (-x[key], x["item_code"]))


def _abc_assign(ordered: List[Dict], key: str, a_cut: float, b_cut: float) -> Dict[str, Tuple[str, float, float]]:
    """並べた品目に (rank, share, cum_share) を付ける。

    根拠: 一般的な ABC 分析（パレート分析）の区切り。累積構成比 ≤ a_cut を A、≤ b_cut を B、
    残りを C（既存 compute_abc と同じ 70/90/100 規則）。ただし先頭の品目は必ず A
    （1品目で 70% を超えると A が0件になる取りこぼしを防ぐ。提案資料の JS 版と同じ）。
    合計が0以下なら全品目 C・share 0（分ける根拠がないため。棚最適化・需要予測も同じ。TP-BH16-04）。品目ごとの値が0未満なら0として数える
    （マイナス数量の返品行で構成比が 0〜100% を外れないように）。
    累積は丸めた構成比の足し算ではなく「累積値÷合計」で出すので、最後は必ず 1.0 になる。
    """
    # 品目ごとの値が0未満（返品などのマイナス数量で差し引きが負）なら0として数える（TP-BH3-09）。
    # 負の値を合計に入れると構成比が100%を超え、累積（パレート曲線）が1を超えたあと下がる。
    total = sum(max(0.0, x[key]) for x in ordered)
    out: Dict[str, Tuple[str, float, float]] = {}
    if total <= 0:
        for x in ordered:
            out[x["item_code"]] = ("C", 0.0, 0.0)
        return out
    running = 0.0
    for i, x in enumerate(ordered):
        v = max(0.0, x[key])
        running += v
        share = v / total
        cum = running / total
        if i == 0 or cum <= a_cut + _ABC_EPS:
            rank = "A"
        elif cum <= b_cut + _ABC_EPS:
            rank = "B"
        else:
            rank = "C"
        out[x["item_code"]] = (rank, share, cum)
    return out


def _pareto_points(cums: List[float]) -> List[Dict[str, float]]:
    """パレート曲線の点（横=品目の累積割合、縦=累積構成比）。原点 (0,0) から始める。

    品目が多いときは等間隔に間引く（最後の点は必ず残す）。
    """
    n = len(cums)
    if n == 0:
        return []
    if n <= _PARETO_MAX_POINTS:
        idx = list(range(n))
    else:
        step = n / _PARETO_MAX_POINTS
        idx = sorted({min(n - 1, int(round(step * (k + 1))) - 1) for k in range(_PARETO_MAX_POINTS)})
        if idx[-1] != n - 1:
            idx.append(n - 1)
    pts = [{"x": 0.0, "y": 0.0}]
    pts.extend({"x": round((i + 1) / n, 4), "y": round(cums[i], 4)} for i in idx)
    return pts


def compute_abc_center(
    records: List[Mapping],
    *,
    basis: str = "qty",
    a_cut: float = 0.70,
    b_cut: float = 0.90,
    top: Optional[int] = None,
) -> Dict:
    """センター横断の ABC 分析（W8。設計書 §10）。

    品目ごとに 数量合計（qty）と 行数＝ヒット数（lines: 出荷明細の行数。数量が0以下の行は
    ピッキングが発生しないので数えない）を集計し、basis（"qty" か "lines"）の値で降順に並べて
    累積構成比で A/B/C を付ける（規則は ``_abc_assign``）。

    なぜ2つの基準か: 数量基準は「どれだけ出たか」（在庫・保管量の判断）、行数基準は
    「何回取りに行ったか」（歩く回数＝ピッキング工数）を表す。棚の並べ方は行数で見るのが
    一般的（ケースでまとめて出る品は数量が多くても歩く回数は少ない）。

    戻り値:
      rows:  [{item_code, item_name, qty, lines, share, cum_share, rank, rank_qty, rank_lines}]
             （basis の順。share/cum_share/rank は basis の値。top 指定時は先頭 top 件）
      summary: [{rank, items, item_ratio, share}]（A/B/C ごとの品目数・品目の割合・構成比。全品目で集計）
      pareto:  [{x, y}]（全品目。x=品目の累積割合、y=累積構成比。合計>0 なら最後は (1, 1)）
      cross:   {数量ランク: {行数ランク: 品目数}}（3×3。合計=品目数）
      total_qty（構成比の母数）, net_qty（返品を引いた差し引き）, total_lines, item_count, basis, a_cut, b_cut
    """
    if basis not in ("qty", "lines"):
        raise ValueError("basis は qty か lines")
    if not (0 < a_cut < b_cut < 1):
        raise ValueError("区切りは 0 < a_cut < b_cut < 1")
    agg: Dict[str, Dict] = {}
    # 商品コードが空の行は構成比に入れない。以前は「(不明)」という1品目にまとめていたため、
    # 棚最適化（slotting.item_frequencies）・需要予測（forecast.weekly_series）と母数が違い、
    # 同じデータで B と C のランクが画面ごとに入れ替わった（TP-BH16-03）。外した行は件数で返す。
    no_code_lines = 0
    no_code_qty = 0.0
    for r in records:
        code = str(r.get("item_code") or "").strip()
        if not code:
            no_code_lines += 1
            no_code_qty += float(r.get("qty") or 0.0)
            continue
        a = agg.setdefault(code, {"item_code": code, "item_name": None, "qty": 0.0, "lines": 0})
        if not a["item_name"] and r.get("item_name"):
            a["item_name"] = r.get("item_name")
        q = float(r.get("qty") or 0.0)
        a["qty"] += q
        if q > 0:
            a["lines"] += 1
    items = list(agg.values())
    by_qty = _abc_assign(_abc_rank_order(items, "qty"), "qty", a_cut, b_cut)
    by_lines = _abc_assign(_abc_rank_order(items, "lines"), "lines", a_cut, b_cut)
    main = by_qty if basis == "qty" else by_lines
    ordered = _abc_rank_order(items, basis)

    rows: List[Dict] = []
    for x in ordered:
        rank, share, cum = main[x["item_code"]]
        rows.append({
            "item_code": x["item_code"],
            "item_name": x["item_name"],
            "qty": round(x["qty"], 2),
            "lines": x["lines"],
            "share": round(share, 4),
            "cum_share": round(cum, 4),
            "rank": rank,
            "rank_qty": by_qty[x["item_code"]][0],
            "rank_lines": by_lines[x["item_code"]][0],
        })

    n = len(rows)
    summary = []
    for rk in ABC_RANKS:
        members = [x for x in ordered if main[x["item_code"]][0] == rk]
        summary.append({
            "rank": rk,
            "items": len(members),
            "item_ratio": round(len(members) / n, 4) if n else 0.0,
            "share": round(sum(main[x["item_code"]][1] for x in members), 4),
        })
    cross = {q: {l: 0 for l in ABC_RANKS} for q in ABC_RANKS}
    for x in items:
        cross[by_qty[x["item_code"]][0]][by_lines[x["item_code"]][0]] += 1
    # 出荷数の合計は構成比と同じ母数（品目ごとに0未満を0にした合計）。返品を引いた差し引きは net_qty
    # （差し引きを合計に出すと、構成比 10÷14 を合計 -1 で検算できない。TP-BH17-09）
    total_qty = sum(max(0.0, x["qty"]) for x in items)
    net_qty = sum(x["qty"] for x in items)
    total_lines = sum(x["lines"] for x in items)
    # 構成比の合計（品目ごとに0未満を0にした値）が正のときだけパレート曲線を出す
    has_total = sum(max(0.0, x[basis]) for x in items) > 0
    pareto = _pareto_points([main[x["item_code"]][2] for x in ordered]) if has_total else []
    return {
        "basis": basis,
        "a_cut": a_cut,
        "b_cut": b_cut,
        "rows": rows[:top] if top else rows,
        "summary": summary,
        "pareto": pareto,
        "cross": cross,
        "total_qty": round(total_qty, 2),
        "net_qty": round(net_qty, 2),
        "total_lines": total_lines,
        "item_count": n,
        "no_code_lines": no_code_lines,
        "no_code_qty": round(no_code_qty, 2),
    }
