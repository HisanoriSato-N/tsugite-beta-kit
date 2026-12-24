"""文書からマニュアルの試験。

- 4つの見本（examples/docs。架空の手順書）から、文字・ページ・画像を取り出せる
- AI を使わない切り出しで、手順・注意・急所・図の割り当てができる
- 壊れた・パスワード付き・画像だけ・大きすぎる文書を、分かる言葉で断る
- AI の答えの形を確かめ、存在しないページ・画像の番号を落とす。AI が失敗したら決まりで作る
- DB に書く（SQLite）：手順・図・用語と「文書から作成」の印・元のページ
"""
from __future__ import annotations

import io
import json
import types
from pathlib import Path

import pytest

from logimanual.docimport import extract as ex
from logimanual.docimport import structure as st

DOCS = Path(__file__).resolve().parents[1] / "examples" / "docs"
SAMPLES = [
    ("cart_inspection.pdf", "pdf"),
    ("box_assembly.docx", "docx"),
    ("shipping_label.xlsx", "xlsx"),
    ("stepladder.pptx", "pptx"),
]


def _doc(name, fmt):
    return ex.extract(str(DOCS / name), fmt, name)


def _titles(plan):
    return [s["title"] for sec in plan["sections"] for s in sec["steps"]]


def _step(plan, title):
    return next(s for sec in plan["sections"] for s in sec["steps"] if s["title"] == title)


# --------------------------------------------------------------------------
# 取り出し
# --------------------------------------------------------------------------
def test_extract_reads_text_pages_and_images():
    for name, fmt in SAMPLES:  # 4つの形式すべて
        d = _doc(name, fmt)
        assert d.format == fmt, name
        assert d.char_count() > 100, name
        assert d.pages and all(p.label for p in d.pages), name
        assert len(d.images) >= 2, name
        assert all(im.data[:8] == b"\x89PNG\r\n\x1a\n" for im in d.images), name
        ids = [b.id for b in d.blocks]
        assert len(ids) == len(set(ids)), name


def test_pdf_pages_have_page_images_and_text():
    d = _doc("cart_inspection.pdf", "pdf")
    assert [p.no for p in d.pages] == [1, 2]
    assert all(p.image and p.image[:4] == b"\x89PNG" for p in d.pages)
    assert "車輪" in d.pages[0].text and "ブレーキ" in d.pages[1].text


def test_number_followed_by_word_is_not_a_step_number():
    assert not ex._NUM_LINE.match("4本の脚が床に着いている")
    assert ex._NUM_LINE.match("4. 脚を開く")
    assert ex._NUM_LINE.match("① 脚を開く")
    assert ex._NUM_LINE.match("(2) 脚を開く")


# --------------------------------------------------------------------------
# AI を使わない切り出し
# --------------------------------------------------------------------------
def test_rule_pdf_steps_safety_critical_and_figures():
    plan = st.structure(_doc("cart_inspection.pdf", "pdf"))
    assert plan["structured_by"] == "rule"
    assert plan["title"] == "台車の始業点検"
    assert _titles(plan) == ["点検表と軍手を用意する。", "車輪を確かめる", "荷台を確かめる",
                             "ブレーキを確かめる", "取っ手を確かめる", "点検表に記入する"]
    assert "指を挟まない" in _step(plan, "車輪を確かめる")["safety_warning"]
    assert _step(plan, "ブレーキを確かめる")["is_critical"] is True
    # 図は、図の上にある手順に付く
    assert _step(plan, "車輪を確かめる")["image_ids"] == ["i1"]
    assert _step(plan, "ブレーキを確かめる")["image_ids"] == ["i2"]
    # 「使用禁止」の札のように、注意でない「禁止」は注意書きにしない
    assert _step(plan, "点検表に記入する")["safety_warning"] == ""
    # 手順の前の前置き（目的）は消さずにセクションの説明に残す
    assert any("目的" in sec["body"] for sec in plan["sections"])
    assert all(s["needs_review"] for sec in plan["sections"] for s in sec["steps"])


def test_rule_docx_headings_tables_and_inline_images():
    plan = st.structure(_doc("box_assembly.docx", "docx"))
    assert plan["title"] == "段ボール箱の組み立て"
    assert _titles(plan) == ["箱を広げる", "底のふたを折る", "テープで留める", "箱を起こして確かめる"]
    assert [_step(plan, t)["image_ids"] for t in _titles(plan)] == [["i1"], ["i2"], ["i3"], []]
    assert "手を切らない" in _step(plan, "底のふたを折る")["safety_warning"]
    assert _step(plan, "テープで留める")["is_critical"] is True
    prep = next(sec for sec in plan["sections"] if sec["title"] == "準備")
    assert "布テープ" in prep["body"]


def test_rule_xlsx_rows_use_header_columns():
    plan = st.structure(_doc("shipping_label.xlsx", "xlsx"))
    assert plan["title"] == "出荷ラベルの貼り方"
    assert _titles(plan) == ["伝票とラベルを照合する", "貼る面を拭く", "ラベルを貼る", "空気を抜く", "読み取りを確かめる"]
    assert _step(plan, "空気を抜く")["safety_warning"] == "カッターの刃でラベルを傷つけない"
    assert _step(plan, "ラベルを貼る")["is_critical"] is True
    assert _step(plan, "ラベルを貼る")["image_ids"] == ["i1"]


def test_rule_pptx_numbered_slide_titles_become_steps():
    plan = st.structure(_doc("stepladder.pptx", "pptx"))
    assert plan["title"] == "脚立の安全な使い方"
    assert _titles(plan) == ["開き止めを確かめる", "平らな床に置く", "天板に乗らない"]
    assert _step(plan, "平らな床に置く")["description"].startswith("4本の脚")
    assert "大けが" in _step(plan, "天板に乗らない")["safety_warning"]
    assert [_step(plan, t)["image_ids"] for t in _titles(plan)] == [["i1"], ["i2"], ["i3"]]
    assert [_step(plan, t)["pages"] for t in _titles(plan)] == [[2], [3], [4]]


def test_title_hint_wins():
    plan = st.structure(_doc("stepladder.pptx", "pptx"), title_hint="脚立（第2版）")
    assert plan["title"] == "脚立（第2版）"
    # 入れた題名が文書の題名と同じなら、その見出しを節として重ねない
    plan = st.structure(_doc("cart_inspection.pdf", "pdf"), title_hint="台車の始業点検")
    assert "台車の始業点検" not in [sec["title"] for sec in plan["sections"]]


# --------------------------------------------------------------------------
# 断る
# --------------------------------------------------------------------------
def test_image_only_pdf_is_refused_as_unreadable(tmp_path):
    from PIL import Image

    p = tmp_path / "scan.pdf"
    Image.new("RGB", (600, 800), (240, 240, 240)).save(p, format="PDF")
    with pytest.raises(ex.DocImportError) as e:
        # OCR の部品が入っているかどうかで結果が変わらないよう、読み取りを切って確かめる（OCR ありは test_ocr_tesseract.py）
        ex.extract(str(p), "pdf", "scan.pdf", ocr=False)
    assert e.value.code == "no_text"
    assert "画像だけ" in e.value.message


def test_broken_files_are_refused(tmp_path):
    for name, fmt in [("x.pdf", "pdf"), ("x.docx", "docx"), ("x.xlsx", "xlsx"), ("x.pptx", "pptx")]:
        p = tmp_path / name
        p.write_bytes(b"this is not a document" * 10)
        with pytest.raises(ex.DocImportError) as e:
            ex.extract(str(p), fmt, name)
        assert e.value.code == "broken", name
        assert "壊れて" in e.value.message


def test_password_office_file_is_refused(tmp_path):
    p = tmp_path / "locked.docx"
    p.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600)
    with pytest.raises(ex.DocImportError) as e:
        ex.extract(str(p), "docx", "locked.docx")
    assert e.value.code == "encrypted" and "パスワード" in e.value.message


def test_password_pdf_is_refused(tmp_path):
    canvas = pytest.importorskip("reportlab.pdfgen.canvas")
    p = tmp_path / "locked.pdf"
    c = canvas.Canvas(str(p), encrypt="secret-pass")
    c.drawString(50, 700, "1. Wear gloves before you start the work today.")
    c.save()
    with pytest.raises(ex.DocImportError) as e:
        ex.extract(str(p), "pdf", "locked.pdf")
    assert e.value.code == "encrypted" and "パスワード" in e.value.message


def test_too_many_pages_is_refused(monkeypatch):
    monkeypatch.setattr(ex, "MAX_PAGES", 1)
    with pytest.raises(ex.DocImportError) as e:
        _doc("cart_inspection.pdf", "pdf")
    assert e.value.code == "too_long" and "上限" in e.value.message


def test_too_many_chars_is_refused(monkeypatch):
    monkeypatch.setattr(ex, "MAX_CHARS", 50)
    with pytest.raises(ex.DocImportError) as e:
        _doc("box_assembly.docx", "docx")
    assert e.value.code == "too_long"


def test_unknown_format_is_refused(tmp_path):
    with pytest.raises(ex.DocImportError):
        ex.extract(str(tmp_path / "a.txt"), "txt", "a.txt")


# --------------------------------------------------------------------------
# AI の答えの形
# --------------------------------------------------------------------------
def test_prompt_lists_blocks_and_image_positions():
    text = st.doc_to_prompt(_doc("box_assembly.docx", "docx"))
    assert "b1（見出し）：段ボール箱の組み立て" in text
    assert "[画像 i1：" in text and "の直後" in text


def test_validate_plan_drops_unknown_pages_and_images_and_dedups():
    d = _doc("stepladder.pptx", "pptx")
    plan = {
        "title": "脚立",
        "sections": [{"title": "手順", "steps": [
            {"title": "開き止め", "description": "x", "pages": [2, 99, "x"], "image_ids": ["i1", "i9"],
             "needs_review": False},
            {"title": "床", "description": "y", "pages": [], "image_ids": ["i1", "i2"], "needs_review": False},
            {"title": "", "description": "題名が無い手順は落とす", "pages": [1], "image_ids": [], "needs_review": False},
        ]}],
    }
    out = st.validate_plan(plan, d)
    a, b = out["sections"][0]["steps"]
    assert a["pages"] == [2] and a["image_ids"] == ["i1"] and a["needs_review"] is False
    assert b["image_ids"] == ["i2"]  # i1 は1つ目で使ったので付けない
    assert b["needs_review"] is True and "元のページ" in b["note"]  # ページが分からない手順は要確認
    assert out["unused_images"] == ["i3"]


def test_validate_plan_without_steps_raises():
    with pytest.raises(ValueError):
        st.validate_plan({"title": "x", "sections": [{"title": "a", "steps": []}]}, _doc("stepladder.pptx", "pptx"))


class _FakeClient:
    def __init__(self, answer=None, exc=None):
        self.answer, self.exc, self.calls = answer, exc, []
        self.messages = types.SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        block = types.SimpleNamespace(type="tool_use", input=dict(self.answer))
        return types.SimpleNamespace(content=[block], usage=types.SimpleNamespace(input_tokens=1200, output_tokens=300))


def test_ai_structure_used_when_client_answers():
    d = _doc("stepladder.pptx", "pptx")
    client = _FakeClient(answer={
        "title": "脚立の安全な使い方",
        "sections": [{"title": "使う前", "steps": [
            {"title": "開き止めを掛ける", "description": "最後まで掛ける", "safety_warning": "", "is_critical": True,
             "op_box": "", "pages": [2], "image_ids": ["i1"], "needs_review": False, "note": ""},
        ]}],
        "glossary": [{"term": "開き止め", "definition": "脚が開きすぎないようにする金具"}],
    })
    plan = st.structure(d, client=client, model="test-model")
    assert plan["structured_by"] == "ai"
    assert plan["usage"] == {"input_tokens": 1200, "output_tokens": 300}
    assert _titles(plan) == ["開き止めを掛ける"] and plan["glossary"][0]["term"] == "開き止め"
    kw = client.calls[0]
    assert kw["model"] == "test-model"
    assert kw["tool_choice"] == {"type": "auto"}  # 新しいモデルでも使える形（強制しない）
    assert "b" in kw["messages"][0]["content"] and "[画像 i1" in kw["messages"][0]["content"]


def test_ai_failure_falls_back_to_rules_with_warning():
    d = _doc("stepladder.pptx", "pptx")
    plan = st.structure(d, client=_FakeClient(exc=RuntimeError("boom")), model="m")
    assert plan["structured_by"] == "rule"
    assert any("AI で手順に分けられなかった" in w for w in plan["warnings"])
    assert _titles(plan) == ["開き止めを確かめる", "平らな床に置く", "天板に乗らない"]


# --------------------------------------------------------------------------
# DB に書く（SQLite）
# --------------------------------------------------------------------------
class _MemStorage:
    def __init__(self, src=None):
        self.data, self.src = {}, src

    def save_bytes(self, key, data, content_type=None):
        self.data[key] = data
        return key

    def download_file(self, key, local_path):
        Path(local_path).write_bytes(Path(self.src).read_bytes())
        return local_path


@pytest.fixture()
def sqlite_session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from logimanual import db

    engine = create_engine("sqlite://")
    db.Base.metadata.create_all(engine)
    from sqlalchemy import text

    with engine.begin() as conn:  # 016・017 の列（worker の ORM には持たせない）
        conn.execute(text("ALTER TABLE manuals ADD COLUMN source_kind TEXT NOT NULL DEFAULT 'video'"))
        conn.execute(text("ALTER TABLE manuals ADD COLUMN source_meta TEXT"))
        conn.execute(text("ALTER TABLE jobs ADD COLUMN meta_json TEXT"))
        for col in ("tenant_id TEXT", "status TEXT NOT NULL DEFAULT 'published'", "folder_site TEXT",
                    "folder_process TEXT", "worker_name TEXT", "tags TEXT"):
            conn.execute(text(f"ALTER TABLE manuals ADD COLUMN {col}"))
    S = sessionmaker(bind=engine, expire_on_commit=False)
    with S() as s:
        yield s


def test_run_import_writes_steps_frames_and_document_mark(sqlite_session, monkeypatch):
    from sqlalchemy import text

    from logimanual import db
    from logimanual.docimport import importer

    monkeypatch.setattr("logimanual.pipeline._render_best_effort", lambda s, st_, job, m, mid, analysis=None: job)
    storage = _MemStorage(DOCS / "box_assembly.docx")
    video = db.Video(filename="box_assembly.docx", storage_key="documents/v/source.docx", status="uploaded")
    sqlite_session.add(video)
    sqlite_session.flush()
    job = db.Job(video_id=video.id, status="queued", progress_pct=0)
    sqlite_session.add(job)
    sqlite_session.commit()
    sqlite_session.execute(text("UPDATE jobs SET meta_json = :m WHERE id = :id"), {
        "m": json.dumps({"kind": "document", "format": "docx", "title": "箱の組み立て（第2版）",
                         "tenant_id": "11111111-2222-3333-4444-555555555555", "folder_site": "倉庫",
                         "tags": ["梱包", "新人"]}), "id": job.id.hex})
    sqlite_session.commit()

    mid = importer.run_import(sqlite_session, storage, job, video)
    assert job.status == "done" and job.progress_pct == 100
    assert "要確認" in job.stage_detail and "決まり" in job.stage_detail
    m = sqlite_session.get(db.Manual, __import__("uuid").UUID(mid))
    assert m.title == "箱の組み立て（第2版）"  # 画面で入れた題名（ジョブの入力）を使う
    steps = [s for sec in m.sections for s in sec.steps]
    assert [s.title for s in steps] == ["箱を広げる", "底のふたを折る", "テープで留める", "箱を起こして確かめる"]
    assert [s.step_no for s in steps] == ["1", "2", "3", "4"]
    assert all(s.timestamp_sec is None for s in steps)
    framed = [s for s in steps if s.frames]
    assert len(framed) == 3
    assert all(k.startswith(f"documents/{video.id}/images/") for k in storage.data)
    # 会社・下書き・フォルダ・タグは worker の段階で入る（api が読むまでの間も「誰でも見られる」にしない）
    t = sqlite_session.execute(text("SELECT tenant_id, status, folder_site, tags FROM manuals")).one()
    assert t[0] == "11111111222233334444555555555555" and t[1] == "draft" and t[2] == "倉庫"
    assert json.loads(t[3]) == ["梱包", "新人"]
    row = sqlite_session.execute(text("SELECT source_kind, source_meta FROM manuals")).one()
    assert row[0] == "document"
    meta = json.loads(row[1])
    assert meta["format"] == "docx" and meta["structured_by"] == "rule"
    assert set(meta["steps"]) == {str(s.id) for s in steps}
    assert all(v["needs_review"] for v in meta["steps"].values())
    assert [p["label"] for p in meta["pages"]][0] == "段ボール箱の組み立て"


def test_import_document_marks_job_failed_with_friendly_message(sqlite_session, monkeypatch, tmp_path):
    from logimanual import db
    from logimanual.docimport import importer

    bad = tmp_path / "bad.pptx"
    bad.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 100)
    storage = _MemStorage(bad)
    video = db.Video(filename="bad.pptx", storage_key="documents/v/source.pptx", status="uploaded")
    sqlite_session.add(video)
    sqlite_session.flush()
    job = db.Job(video_id=video.id, status="queued", progress_pct=0)
    sqlite_session.add(job)
    sqlite_session.commit()

    class _Scope:
        def __enter__(self):
            return sqlite_session

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(db, "session_scope", lambda: _Scope())
    monkeypatch.setattr(importer.storagemod, "get_storage", lambda: storage)
    monkeypatch.setattr(importer, "_client", lambda: None)
    assert importer.import_document(str(job.id)) == ""
    sqlite_session.refresh(job)
    assert job.status == "failed"
    assert "パスワード" in job.error
