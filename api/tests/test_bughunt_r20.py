"""バグ報告 第20回（TP-BH20）の再現テスト。docs/TEST_PLAN.md §42。

報告ごとに「直す前は失敗し、直した後に通る」形で書く。数値・品目・氏名はすべて架空。
外部 API（Anthropic・Google）は呼ばない。画面側（01・02・03・07）は web/tests/bughunt_r20.test.mjs。
"""
from __future__ import annotations

import pytest

from app.engines import quote as quote_engine
from app.engines import slotting as sl
from app.engines import wms


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    import app.routers.ops as ops_router

    monkeypatch.setattr(ops_router, "_HAVE_ANTHROPIC", False)


# --------------------------------------------------------------------------
# TP-BH20-04: 内訳書の「1回の標準時間」が、丸めた予定秒 ÷ 回数で割り戻され、荷姿の割合で変わる
# --------------------------------------------------------------------------
def _bh20_04_center(client) -> str:
    r = client.post("/api/ops/centers", json={"name": "BH20センター（架空）", "hourly_rate_jpy": 1000})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    client.post(f"/api/ops/centers/{cid}/cost-pools",
                json={"kind": "labor", "name": "人件費", "amount_jpy": 180000})
    for name, code, sec in [("パレットピッキング", "PICK-PALLET", 12.346),
                            ("ケースピッキング", "PICK-CASE", 20)]:
        r = client.post(f"/api/ops/centers/{cid}/activities",
                        json={"name": name, "code": code, "std_sec": sec})
        assert r.status_code == 201, r.text
    return cid


@pytest.mark.parametrize("pallet", [0.01, 0.05, 0.1, 0.4])
def test_tp_bh20_04_document_std_sec_is_activity_std_sec(client, pallet):
    cid = _bh20_04_center(client)
    r = client.post(f"/api/ops/centers/{cid}/quotes", json={
        "customer": "架空商事", "pack_mix": {"pallet": pallet, "case": round(1 - pallet, 4)},
        "wrap": False, "pack": False, "inspect": "none", "monthly_qty": 1000,
    })
    assert r.status_code == 201, r.text
    q = r.json()
    doc = client.get(f"/api/ops/quotes/{q['id']}/document")
    assert doc.status_code == 200, doc.text
    lines = {l["code"]: l for l in doc.json()["lines"]}
    # 荷姿の割合によらず、見積を作ったときの標準時間をそのまま出す
    assert lines["PICK-PALLET"]["std_sec"] == 12.346, lines["PICK-PALLET"]
    assert lines["PICK-CASE"]["std_sec"] == 20.0
    # 再取得の明細にも1回の標準時間が入る（予定秒・回数は従来どおり）
    got = {l["code"]: l for l in client.get(f"/api/ops/quotes/{q['id']}").json()["lines"]}
    assert got["PICK-PALLET"]["std_sec"] == 12.346
    assert got["PICK-PALLET"]["planned_sec"] == round(pallet * 12.346, 3)


def test_tp_bh20_04b_old_lines_without_std_sec_fall_back():
    # 列を足す前に保存した明細（std_sec なし）は、従来どおり予定秒 ÷ 回数で出す
    doc = quote_engine.build_document({"monthly_qty": 100}, [
        {"code": "INSERT", "label": "封入", "occurrences": 2.0, "unit_rate_jpy": 5.0,
         "planned_sec": 20.0, "amount_jpy": 10.0},
        {"code": "PICK-PALLET", "label": "パレット", "occurrences": 0.01, "unit_rate_jpy": 6.173,
         "planned_sec": 0.123, "amount_jpy": 0.0617, "std_sec": 12.346},
    ])
    assert doc["lines"][0].std_sec == 10.0
    assert doc["lines"][1].std_sec == 12.346


# --------------------------------------------------------------------------
# TP-BH20-05: 危険物区分「なし」「-」「無」などを区分として扱い、その品目がどの棚にも置けない
# --------------------------------------------------------------------------
@pytest.mark.parametrize("raw", ["なし", "無", "無し", "-", "－", "ー", "非該当", "該当なし",
                                 "None", "N/A", " なし ", "なし,-"])
def test_tp_bh20_05_no_hazard_words_are_empty(raw):
    assert sl.parse_flags(raw) == frozenset()
    item = sl.SlotItem(code="A1", frequency=10, hazard=sl.parse_flags(raw))
    plain = sl.SlotLocation(id="L1", code="L1")
    assert sl._compatible(item, plain)


def test_tp_bh20_05b_real_flags_kept():
    assert sl.parse_flags("flammable") == frozenset({"flammable"})
    assert sl.parse_flags("Flammable, なし") == frozenset({"flammable"})
    assert sl.parse_flags("冷蔵、-") == frozenset({"冷蔵"})


def test_tp_bh20_05c_item_master_csv_none_word(client):
    r = client.post("/api/ops/centers", json={"name": "BH20危険物（架空）", "hourly_rate_jpy": 1000})
    cid = r.json()["id"]
    csv_text = "商品コード,商品名,危険物区分\nA1,水,なし\nA3,紙,-\nA5,灯油,flammable\n"
    r = client.post(f"/api/ops/centers/{cid}/items/upload",
                    files={"file": ("m.csv", csv_text.encode("utf-8"), "text/csv")})
    assert r.status_code in (200, 201), r.text
    items = {i["item_code"]: i for i in client.get(f"/api/ops/centers/{cid}/items").json()}
    assert items["A1"]["hazard_flags"] in (None, "")
    assert items["A3"]["hazard_flags"] in (None, "")
    assert items["A5"]["hazard_flags"] == "flammable"


# --------------------------------------------------------------------------
# TP-BH20-06: Excel の「Unicode テキスト」（UTF-16・BOM 付き・タブ区切り）が読めない
# --------------------------------------------------------------------------
_ROSTER = "氏名\t班\t社員番号\n山田太郎\tA班\t001\n"


@pytest.mark.parametrize("enc", ["utf-16", "utf-16-le-bom", "utf-16-be-bom"])
def test_tp_bh20_06_utf16_with_bom_is_read(enc):
    if enc == "utf-16":
        data = _ROSTER.encode("utf-16")
    elif enc == "utf-16-le-bom":
        data = b"\xff\xfe" + _ROSTER.encode("utf-16-le")
    else:
        data = b"\xfe\xff" + _ROSTER.encode("utf-16-be")
    headers, rows, encoding, delim = wms.parse_delimited(data)
    assert headers == ["氏名", "班", "社員番号"], (headers, encoding)
    assert rows[0]["氏名"] == "山田太郎" and rows[0]["社員番号"] == "001"
    assert encoding.startswith("utf-16") and delim == "\t"


def test_tp_bh20_06b_learner_import_utf16(client):
    r = client.post("/api/learning/learners/import",
                    files={"file": ("名簿.txt", _ROSTER.encode("utf-16"), "text/plain")})
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 1
    names = [l["name"] for l in client.get("/api/learning/learners").json()]
    assert names == ["山田太郎"]


def test_tp_bh20_06c_other_encodings_unchanged():
    assert wms.decode_bytes("商品コード\n".encode("utf-8"))[1] in ("utf-8-sig", "utf-8")
    assert wms.decode_bytes("商品コード\n".encode("cp932"))[1] == "cp932"
