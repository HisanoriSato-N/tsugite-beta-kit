"""画像だけの PDF から文字を読み取る（OCR）の試験。OCR の中身は差し替える（本物は手元で別に測る）。

- 画像だけのページだけを読み取り、行ごとの確からしさを残す。スキャン全体の画像は図にしない
- 読み取りに自信の無い行は、確認画面の元のページの文に印が付く
- 画像から読み取ったページから作った手順は、必ず「要確認」（理由つき）
- ページ数の上限を超えたら、読み取る前に分かる言葉で断る
- 読み取りを外した・部品が無い・何も読めない ときは、分かる言葉で断る
- AI に渡す文に「画像から読み取り」の印が付く
- DB に書く（SQLite）：手順と「要確認」・元の文書の OCR の記録
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from logimanual.docimport import extract as ex
from logimanual.docimport import ocr_pages
from logimanual.docimport import structure as st
from tests.test_docimport import _MemStorage, sqlite_session  # noqa: F401  （fixture）

DOCS = Path(__file__).resolve().parents[1] / "examples" / "docs"
SCAN = DOCS / "cart_inspection_scan.pdf"


def _page_texts():
    """元の（文字のある）PDF の、ページごとの文。OCR がこれを読み取った、ということにする。"""
    doc = ex.extract(str(DOCS / "cart_inspection.pdf"), "pdf", "cart_inspection.pdf")
    out: dict[int, list[str]] = {}
    for b in doc.blocks:
        out.setdefault(b.page, []).append(b.text)
    return out


@pytest.fixture()
def fake_ocr():
    texts = _page_texts()
    calls: list[int] = []

    def fn(pil):
        calls.append(1)
        page = len(calls)
        lines = []
        for k, t in enumerate(texts.get(page, [])):
            conf = 0.55 if (page == 2 and k == 1) else 0.97  # 2ページ目の2行目だけ自信なし
            lines.append(ocr_pages.OcrLine(text=t, conf=conf, top=100.0 + 40 * k))
        return lines

    ocr_pages.set_ocr_fn(fn)
    yield calls
    ocr_pages.set_ocr_fn(None)


def test_scan_sample_has_no_text_layer():
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(SCAN))
    assert len(pdf) == 2
    assert all(not (pdf[i].get_textpage().get_text_range() or "").strip() for i in range(len(pdf)))


def test_image_only_pages_are_read_with_confidence(fake_ocr):
    doc = ex.extract(str(SCAN), "pdf", "scan.pdf")
    assert len(fake_ocr) == 2  # 画像だけの2ページだけ読む
    assert doc.blocks and all(b.ocr for b in doc.blocks)
    assert set(doc.ocr_pages) == {1, 2}
    assert doc.ocr_pages[2]["low"] == 1 and doc.ocr_pages[1]["low"] == 0
    assert doc.images == []  # ページ全体のスキャン画像は図にしない
    assert all(p.image for p in doc.pages)  # 元のページの画像は確認画面用に残す
    assert "〔読み取り不確か〕" in doc.pages[1].text and "〔読み取り不確か〕" not in doc.pages[0].text
    assert any("画像から読み取りました（OCR）" in w and "自信の無い所が 1 か所" in w for w in doc.warnings)
    assert doc.blocks[0].kind == "heading"  # 1ページ目の短い1行目は題名


def test_steps_from_ocr_pages_always_need_review(fake_ocr):
    from logimanual.docimport.importer import mark_ocr_review

    doc = ex.extract(str(SCAN), "pdf", "scan.pdf")
    plan = st.structure(doc)
    for sec in plan["sections"]:  # AI が「確かだ」と返した形にしても
        for s in sec["steps"]:
            s["needs_review"], s["note"] = False, ""
    n = mark_ocr_review(plan, doc)
    steps = [s for sec in plan["sections"] for s in sec["steps"]]
    assert n == len(steps) >= 4
    assert all(s["needs_review"] for s in steps)
    assert all("画像から読み取った文字です" in s["note"] for s in steps)
    assert any("自信の無い所が 1 か所" in s["note"] for s in steps if 2 in s["pages"])


def test_text_pdf_is_not_ocred(fake_ocr):
    from logimanual.docimport.importer import mark_ocr_review

    doc = ex.extract(str(DOCS / "cart_inspection.pdf"), "pdf", "cart_inspection.pdf")
    assert fake_ocr == [] and doc.ocr_pages == {}
    plan = st.structure(doc)
    assert mark_ocr_review(plan, doc) == 0


def test_too_many_image_pages_are_refused_before_reading(fake_ocr, monkeypatch):
    monkeypatch.setenv("OCR_MAX_PAGES", "1")
    with pytest.raises(ex.DocImportError) as e:
        ex.extract(str(SCAN), "pdf", "scan.pdf")
    assert e.value.code == "too_long"
    assert "画像だけのページが多すぎます（2 ページ" in e.value.message and "1 ページまで" in e.value.message
    assert fake_ocr == []  # 読み取る前に断る


def test_ocr_turned_off_or_unavailable_is_refused_in_plain_words(fake_ocr):
    with pytest.raises(ex.DocImportError) as e:
        ex.extract(str(SCAN), "pdf", "scan.pdf", ocr=False)
    assert e.value.code == "no_text" and "画像だけ" in e.value.message
    assert fake_ocr == []

    def unavailable(pil):
        raise ocr_pages.OcrUnavailable("no engine")

    ocr_pages.set_ocr_fn(unavailable)
    with pytest.raises(ex.DocImportError) as e:
        ex.extract(str(SCAN), "pdf", "scan.pdf")
    assert "OCR" in e.value.message and "画像だけ" in e.value.message


def test_nothing_readable_is_refused(tmp_path):
    from PIL import Image

    p = tmp_path / "blank.pdf"
    Image.new("RGB", (600, 800), (240, 240, 240)).save(p, format="PDF")
    ocr_pages.set_ocr_fn(lambda pil: [])
    try:
        with pytest.raises(ex.DocImportError) as e:
            ex.extract(str(p), "pdf", "blank.pdf")
    finally:
        ocr_pages.set_ocr_fn(None)
    assert e.value.code == "no_text" and "ほとんど読み取れませんでした" in e.value.message


def test_prompt_marks_ocr_lines(fake_ocr):
    doc = ex.extract(str(SCAN), "pdf", "scan.pdf")
    prompt = st.doc_to_prompt(doc)
    assert "［画像から読み取り］" in prompt and "［画像から読み取り・自信なし］" in prompt
    assert "推測で直さず" in st._SYSTEM


def test_ocr_lines_are_sorted_top_to_bottom_left_to_right():
    lines = [ocr_pages.OcrLine("下", 0.9, 300, 0), ocr_pages.OcrLine("右", 0.9, 102, 200),
             ocr_pages.OcrLine("左", 0.9, 100, 10)]
    ocr_pages.set_ocr_fn(lambda pil: lines)
    try:
        assert [x.text for x in ocr_pages.read_lines(None)] == ["左", "右", "下"]
    finally:
        ocr_pages.set_ocr_fn(None)


def test_run_import_of_scan_marks_review_and_keeps_ocr_record(sqlite_session, fake_ocr, monkeypatch):  # noqa: F811
    from sqlalchemy import text

    from logimanual import db
    from logimanual.docimport import importer

    monkeypatch.setattr("logimanual.pipeline._render_best_effort", lambda s, st_, job, m, mid, analysis=None: job)
    storage = _MemStorage(SCAN)
    video = db.Video(filename="scan.pdf", storage_key="documents/v/source.pdf", status="uploaded")
    sqlite_session.add(video)
    sqlite_session.flush()
    job = db.Job(video_id=video.id, status="queued", progress_pct=0)
    sqlite_session.add(job)
    sqlite_session.commit()
    sqlite_session.execute(text("UPDATE jobs SET meta_json = :m WHERE id = :id"), {
        "m": json.dumps({"kind": "document", "format": "pdf"}), "id": job.id.hex})
    sqlite_session.commit()
    mid = importer.run_import(sqlite_session, storage, job, video)
    assert job.status == "done"
    m = sqlite_session.get(db.Manual, uuid.UUID(mid))
    steps = [s for sec in m.sections for s in sec.steps]
    assert len(steps) >= 4
    meta = json.loads(sqlite_session.execute(text("SELECT source_meta FROM manuals")).scalar())
    assert set(meta["ocr"]) == {"1", "2"} and meta["ocr"]["2"]["low"] == 1
    assert all(v["needs_review"] and "画像から読み取った" in v["note"] for v in meta["steps"].values())
    assert any("OCR" in w for w in meta["warnings"])


def test_import_passes_the_ocr_switch():
    src = (Path(__file__).resolve().parents[1] / "logimanual" / "docimport" / "importer.py").read_text(encoding="utf-8")
    assert 'ocr=meta.get("ocr", True) is not False' in src


def test_worker_image_has_fonts_for_new_languages():
    df = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(encoding="utf-8")
    assert "fonts-noto-core" in df and "tesseract-ocr-jpn" in df


def test_common_misreads_are_fixed_and_default_engine_is_tesseract(monkeypatch):
    assert ocr_pages.fix_line("③.荷台を確かめる。") == "3.荷台を確かめる。"
    assert ocr_pages.fix_line("⑥．点検表に記入する") == "6.点検表に記入する"
    assert ocr_pages.fix_line("④つの車輪") == "④つの車輪"  # 番号の形でなければ触らない
    monkeypatch.delenv("DOC_OCR_ENGINE", raising=False)
    assert ocr_pages.engine_name() == "tesseract"
    monkeypatch.setenv("DOC_OCR_ENGINE", "paddle")
    assert ocr_pages.engine_name() == "paddle"
