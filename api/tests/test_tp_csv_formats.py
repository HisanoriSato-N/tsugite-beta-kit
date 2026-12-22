"""テストプラン TP-CSV（取込 CSV の文字コード・区切り・壊れたファイル）。docs/TEST_PLAN.md §4。

5種類の取込（WMS 出荷・売上・在庫・品目マスタ・受講者名簿）を、同じ中身で
UTF-8 / UTF-8 BOM / Shift-JIS（CP932）× カンマ / タブ の組み合わせで取り込み、
同じ件数になることを確かめる。空ファイル・見出しだけ・バイナリは 400 で日本語の理由を返す。
LLM は呼ばない（ops._HAVE_ANTHROPIC=False）。数値はすべて架空。
"""
from __future__ import annotations

import pytest

from app.engines import wms as wms_engine

from tests.helpers import _make_center

ENCODINGS = [("utf-8", b""), ("utf-8-sig", b""), ("cp932", b"")]
DELIMS = [",", "\t"]


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)


def _encode(rows: list[list[str]], enc: str, delim: str) -> bytes:
    text = "\n".join(delim.join(r) for r in rows) + "\n"
    return text.encode(enc)


WMS_ROWS = [
    ["伝票番号", "出荷日", "商品コード", "商品名", "数量", "荷姿"],
    ["D001", "2026-07-16", "J1", "お茶（架空）", "10", "ケース"],
    ["D001", "2026-07-16", "J2", "水（架空）", "24", "バラ"],
    ["D002", "2026-07-17", "J1", "お茶（架空）", "2", "パレット"],
]
REV_ROWS = [["日付", "売上"], ["2026-07-16", '"1,234"'], ["2026-07-17", "￥2000"], ["2026-07-18", "3000円"]]
INV_ROWS = [["日付", "商品コード", "在庫数"], ["2026-07-20", "J1", "100"], ["2026-07-27", "J1", "80"],
            ["2026-07-27", "J2", "0"]]
ITEM_ROWS = [["商品コード", "商品名", "容積", "危険物区分"], ["J1", "お茶", "0.5", ""],
             ["J2", "水", "1.2", "flammable"]]
LEARNER_ROWS = [["氏名", "班", "社員番号", "メール"], ["山田 太郎", "A班", "E001", "y@example.test"],
                ["佐藤 花子", "B班", "E002", ""]]


# --------------------------------------------------------------------------
# TP-CSV-01: 文字コードと区切りの自動判定（エンジン）
# --------------------------------------------------------------------------
@pytest.mark.parametrize("enc", ["utf-8", "utf-8-sig", "cp932", "euc-jp"])
@pytest.mark.parametrize("delim", [",", "\t", ";", "|"])
def test_tp_csv_01_parse_delimited_encoding_and_delimiter(enc, delim):
    headers, rows, _used, got_delim = wms_engine.parse_delimited(_encode(WMS_ROWS, enc, delim))
    assert headers[0] == "伝票番号"          # BOM が見出しに残らない
    assert got_delim == delim and len(rows) == 3
    assert rows[0]["商品名"] == "お茶（架空）"


def test_tp_csv_01b_crlf_quoted_and_blank_lines():
    data = ('"伝票番号","出荷日","商品コード","商品名","数量"\r\n'
            '"D1","2026-07-16","J1","お茶, 緑","3"\r\n\r\n  \r\n').encode("utf-8")
    headers, rows, _e, d = wms_engine.parse_delimited(data)
    assert d == "," and len(rows) == 1 and rows[0]["商品名"] == "お茶, 緑"


@pytest.mark.parametrize("data", [b"", b"\n\n", "   \n".encode("utf-8")])
def test_tp_csv_01c_empty_gives_no_headers(data):
    headers, rows, _e, _d = wms_engine.parse_delimited(data)
    assert headers == [] and rows == []


# --------------------------------------------------------------------------
# TP-CSV-02〜06: API ごとの文字コード×区切り
# --------------------------------------------------------------------------
@pytest.mark.parametrize("enc", ["utf-8", "utf-8-sig", "cp932"])
@pytest.mark.parametrize("delim", DELIMS)
def test_tp_csv_02_wms_import_same_result_for_all_formats(client, enc, delim):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/wms-imports",
                    files={"file": ("w.csv", _encode(WMS_ROWS, enc, delim), "text/csv")})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["row_count"] == 3
    assert body["mapping"]["item_code"] == "商品コード"
    dash = client.get(f"/api/ops/centers/{cid}/dashboard").json()
    assert dash["total_qty"] == 36


@pytest.mark.parametrize("enc", ["utf-8", "utf-8-sig", "cp932"])
@pytest.mark.parametrize("delim", DELIMS)
def test_tp_csv_03_revenue_upload_all_formats(client, enc, delim):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/revenue/upload",
                    files={"file": ("r.csv", _encode(REV_ROWS, enc, delim), "text/csv")})
    assert r.status_code == 201, r.text
    assert r.json()["inserted"] == 3
    got = {x["date"]: x["amount_jpy"] for x in client.get(f"/api/ops/centers/{cid}/revenue").json()}
    assert got == {"2026-07-16": 1234, "2026-07-17": 2000, "2026-07-18": 3000}


@pytest.mark.parametrize("enc", ["utf-8", "utf-8-sig", "cp932"])
@pytest.mark.parametrize("delim", DELIMS)
def test_tp_csv_04_inventory_upload_all_formats(client, enc, delim):
    cid = _make_center(client)
    r = client.post(f"/api/forecast/centers/{cid}/inventory",
                    files={"file": ("i.csv", _encode(INV_ROWS, enc, delim), "text/csv")})
    assert r.status_code == 201, r.text
    assert r.json()["imported"] == 3 and r.json()["items"] == 2


@pytest.mark.parametrize("enc", ["utf-8", "utf-8-sig", "cp932"])
@pytest.mark.parametrize("delim", DELIMS)
def test_tp_csv_05_item_master_upload_all_formats(client, enc, delim):
    cid = _make_center(client)
    r = client.post(f"/api/ops/centers/{cid}/items/upload",
                    files={"file": ("m.csv", _encode(ITEM_ROWS, enc, delim), "text/csv")})
    assert r.status_code == 201, r.text
    assert r.json()["upserted"] == 2


@pytest.mark.parametrize("enc", ["utf-8", "utf-8-sig", "cp932"])
@pytest.mark.parametrize("delim", DELIMS)
def test_tp_csv_06_learner_import_all_formats(client, enc, delim):
    r = client.post("/api/learning/learners/import",
                    files={"file": ("l.csv", _encode(LEARNER_ROWS, enc, delim), "text/csv")})
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 2
    names = sorted(x["name"] for x in client.get("/api/learning/learners").json())
    assert names == ["佐藤 花子", "山田 太郎"]


# --------------------------------------------------------------------------
# TP-CSV-07: 壊れたファイル（空・見出しだけ・バイナリ）は 400・日本語
# --------------------------------------------------------------------------
BROKEN = {
    "empty": b"",
    "blank_lines": b"\n\n\n",
    "binary": bytes(range(256)) * 4,
    "png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 64,
}


def _upload_targets(cid):
    return [
        ("wms", f"/api/ops/centers/{cid}/wms-imports"),
        ("revenue", f"/api/ops/centers/{cid}/revenue/upload"),
        ("inventory", f"/api/forecast/centers/{cid}/inventory"),
        ("items", f"/api/ops/centers/{cid}/items/upload"),
        ("learners", "/api/learning/learners/import"),
    ]


TARGETS = ["wms", "revenue", "inventory", "items", "learners"]


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("kind", list(BROKEN))
def test_tp_csv_07_broken_files_are_400_with_japanese_detail(client, kind, target):
    cid = _make_center(client)
    url = dict(_upload_targets(cid))[target]
    r = client.post(url, files={"file": ("x.csv", BROKEN[kind], "text/csv")})
    assert r.status_code == 400, (target, kind, r.status_code, r.text[:200])
    detail = r.json()["detail"]
    assert isinstance(detail, str) and any("\u3040" <= ch <= "\u30ff" for ch in detail), detail


@pytest.mark.parametrize("kind", ["wms", "revenue", "inventory", "items", "learners"])
def test_tp_csv_08_header_only_is_400_or_zero_rows(client, kind):
    """見出しだけ（データ行0）: 取り込める行が無いことを 400 か 0件で知らせる（500 にしない）。"""
    cid = _make_center(client)
    header = {"wms": WMS_ROWS[0], "revenue": REV_ROWS[0], "inventory": INV_ROWS[0],
              "items": ITEM_ROWS[0], "learners": LEARNER_ROWS[0]}[kind]
    url = dict(_upload_targets(cid))[kind]
    r = client.post(url, files={"file": ("h.csv", _encode([header], "utf-8", ","), "text/csv")})
    assert r.status_code in (200, 201, 400), r.text
    if r.status_code != 400:
        body = r.json()
        counted = [body.get(k) for k in ("row_count", "inserted", "imported", "upserted", "created")]
        assert all(v in (None, 0) for v in counted), body


@pytest.mark.parametrize("target", TARGETS)
def test_tp_csv_09_missing_required_columns_each_upload(client, target):
    cid = _make_center(client)
    bad = _encode([["列A", "列B"], ["1", "2"]], "utf-8", ",")
    url = dict(_upload_targets(cid))[target]
    r = client.post(url, files={"file": ("b.csv", bad, "text/csv")})
    assert r.status_code == 400, (target, r.text[:200])
    assert "列" in r.json()["detail"] or "読め" in r.json()["detail"], r.json()


def test_tp_csv_10_ragged_rows_do_not_crash(client):
    """列数が足りない・多すぎる行が混ざっても 500 にならず、読める行だけ取り込む。"""
    cid = _make_center(client)
    data = ("伝票番号,出荷日,商品コード,商品名,数量\n"
            "D1,2026-07-16,J1,お茶,3\n"
            "D2,2026-07-16\n"
            "D3,2026-07-17,J2,水,5,余分,さらに余分\n").encode("utf-8")
    r = client.post(f"/api/ops/centers/{cid}/wms-imports", files={"file": ("r.csv", data, "text/csv")})
    assert r.status_code in (201, 400), r.text
    if r.status_code == 201:
        assert r.json()["row_count"] >= 2


def test_tp_csv_11_upload_to_unknown_center_is_404(client):
    nc = "00000000-0000-0000-0000-000000000000"
    data = _encode(REV_ROWS, "utf-8", ",")
    for url in (f"/api/ops/centers/{nc}/wms-imports", f"/api/ops/centers/{nc}/revenue/upload",
                f"/api/forecast/centers/{nc}/inventory", f"/api/ops/centers/{nc}/items/upload"):
        r = client.post(url, files={"file": ("x.csv", data, "text/csv")})
        assert r.status_code == 404, (url, r.text)
