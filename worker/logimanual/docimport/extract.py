"""文書（PDF・Word・Excel・PowerPoint）から、文字のまとまり・画像・ページを取り出す。

使う部品（どれも無料・商用可のライセンス）:
- PDF: pypdfium2（文字・ページの画像・埋め込みの画像）
- Word: python-docx ／ Excel: openpyxl ／ PowerPoint: python-pptx

「ページ」は、PDF は本当のページ、Excel はシート、PowerPoint はスライド、Word は見出しごとのまとまり。
Word・Excel・PowerPoint のページの画像は作らない（LibreOffice を足さないため）。確認画面では元の文を出す。
"""
from __future__ import annotations

import io
import logging
import re
import zipfile
from dataclasses import dataclass, field
from typing import Callable, List, Optional

log = logging.getLogger("logimanual.docimport.extract")

MAX_PAGES = 100
MAX_CHARS = 150_000
MAX_IMAGES = 80
MIN_IMAGE_PX = 48
PAGE_IMAGE_WIDTH = 1000
MIN_TEXT_CHARS = 20


class DocImportError(Exception):
    """利用者にそのまま見せてよい、分かる言葉の失敗。"""

    def __init__(self, message: str, code: str = "unreadable") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass
class Block:
    id: str
    page: int
    kind: str  # heading / para / list / table / row
    text: str
    cells: Optional[List[str]] = None  # 表の行のとき、列の位置どおりの値（空の列は ""）
    ocr: bool = False  # 画像から読み取った文字（OCR）
    conf: Optional[float] = None  # OCR の確からしさ（0〜1）


@dataclass
class DocImage:
    id: str
    page: int
    data: bytes  # PNG
    width: int
    height: int
    after_block: Optional[str] = None  # 直前の文のまとまり（無ければページの先頭）
    order: int = 0  # ページの中での順番


@dataclass
class Page:
    no: int
    label: str
    text: str = ""
    image: Optional[bytes] = None  # PDF のページの画像（PNG）


@dataclass
class Doc:
    format: str
    filename: str
    pages: List[Page] = field(default_factory=list)
    blocks: List[Block] = field(default_factory=list)
    images: List[DocImage] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    # 画像から読み取ったページ：{ページ番号: {"lines": 行数, "low": 確からしさの低い行数, "engine": 部品}}
    ocr_pages: dict = field(default_factory=dict)
    ocr_unread: List[int] = field(default_factory=list)  # 画像だけで、読み取れなかったページ

    def char_count(self) -> int:
        return sum(len(b.text) for b in self.blocks)


Progress = Callable[[int, int], None]


# --------------------------------------------------------------------------
# 共通
# --------------------------------------------------------------------------
def _png(data: bytes) -> Optional[tuple[bytes, int, int]]:
    """画像を PNG にそろえる。読めない形式（EMF など）・小さすぎる画像は None。"""
    try:
        from PIL import Image

        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception:  # noqa: BLE001
        return None
    return _pil_png(im)


def _pil_png(im) -> Optional[tuple[bytes, int, int]]:
    w, h = im.size
    if w < MIN_IMAGE_PX or h < MIN_IMAGE_PX:
        return None
    if im.mode not in ("RGB", "RGBA", "L"):
        im = im.convert("RGBA")
    if max(w, h) > 1600:
        im.thumbnail((1600, 1600))
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), im.size[0], im.size[1]


# 番号の行：「1. 」「１．」「① 」「(1)」など。「4本」のように数字に言葉が続くものは番号にしない
_NUM_LINE = re.compile(
    r"^\s*(?:\d{1,3}(?:[\.．、)）:：]|\s)|[０-９]{1,3}(?:[\.．、)）:：]|\s|　)|[①-⑳]|[(（]\d{1,3}[)）])\s*\S"
)


def _clean(text: str) -> str:
    return re.sub(r"[ \t　]+", " ", (text or "").replace("\r", "")).strip()


class _Builder:
    def __init__(self, doc: Doc) -> None:
        self.doc = doc
        self.n_block = 0
        self.n_image = 0
        self.skipped_images = 0

    def block(self, page: int, kind: str, text: str, cells: Optional[List[str]] = None,
              ocr: bool = False, conf: Optional[float] = None) -> Optional[Block]:
        text = _clean(text)
        if not text:
            return None
        self.n_block += 1
        b = Block(id=f"b{self.n_block}", page=page, kind=kind, text=text[:4000], cells=cells, ocr=ocr, conf=conf)
        self.doc.blocks.append(b)
        return b

    def image(self, page: int, raw: bytes | None, after: Optional[Block], pil=None) -> None:
        if len(self.doc.images) >= MAX_IMAGES:
            self.skipped_images += 1
            return
        conv = _pil_png(pil) if pil is not None else (_png(raw) if raw else None)
        if conv is None:
            return
        data, w, h = conv
        self.n_image += 1
        order = sum(1 for i in self.doc.images if i.page == page)
        self.doc.images.append(DocImage(
            id=f"i{self.n_image}", page=page, data=data, width=w, height=h,
            after_block=after.id if after is not None else None, order=order,
        ))

    def finish(self) -> Doc:
        if self.doc.ocr_pages:
            pages = sorted(self.doc.ocr_pages)
            lows = sum(v["low"] for v in self.doc.ocr_pages.values())
            self.doc.warnings.append(
                f"{_page_list(pages)}は画像だけだったので、文字を画像から読み取りました（OCR）。"
                + (f"読み取りに自信の無い所が {lows} か所あります。" if lows else "")
                + "読み違いが無いか、元のページと並べて確かめてください。"
            )
        if self.doc.ocr_unread:
            self.doc.warnings.append(f"{_page_list(self.doc.ocr_unread)}は画像だけで、文字を読み取れませんでした。")
        if self.skipped_images:
            self.doc.warnings.append(f"画像が多いため、{self.skipped_images} 枚は取り込みませんでした（上限 {MAX_IMAGES} 枚）。")
        from .ocr_pages import min_conf

        low = min_conf()
        for p in self.doc.pages:
            # 確認画面の元のページの文。読み取りに自信の無い行には印を付ける
            p.text = "\n".join(
                (f"〔読み取り不確か〕{b.text}" if b.ocr and (b.conf or 0) < low else b.text)
                for b in self.doc.blocks if b.page == p.no
            )[:6000]
        if self.doc.char_count() > MAX_CHARS:
            raise DocImportError(
                f"文字が多すぎます（およそ {self.doc.char_count():,} 字。上限 {MAX_CHARS:,} 字）。文書を分けてからお試しください。",
                "too_long",
            )
        if self.doc.char_count() < MIN_TEXT_CHARS:
            if self.doc.format == "pdf" and self.doc.ocr_pages:
                raise DocImportError(
                    "画像から文字をほとんど読み取れませんでした（写真がぼやけている・文字が小さい・手書きなど）。"
                    "はっきり写したもの、または文字を選べる PDF でお試しください。",
                    "no_text",
                )
            if self.doc.format == "pdf":
                raise DocImportError(
                    "文字の無い（画像だけの）PDF で、いまは文字の読み取り（OCR）が使えないため読めません。"
                    "文字を選べる PDF にするか、Word などで作り直してからお試しください。",
                    "no_text",
                )
            raise DocImportError("文字が見つかりませんでした。手順の書かれた文書かどうか確かめてください。", "no_text")
        return self.doc


def _page_list(pages: List[int]) -> str:
    if len(pages) <= 5:
        return "・".join(str(p) for p in pages) + " ページ"
    return f"{pages[0]}〜{pages[-1]} ページのうち {len(pages)} ページ"


def _trim(cells: List[str]) -> List[str]:
    """右端の空の列を落とす（列の位置は変えない）。"""
    out = list(cells)
    while out and not out[-1]:
        out.pop()
    return out


def _check_zip(path: str, label: str) -> None:
    with open(path, "rb") as fh:
        head = fh.read(8)
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        raise DocImportError(
            "パスワードが付いているか、古い形式のファイルです。パスワードを外して保存し直してからお試しください。",
            "encrypted",
        )
    if not zipfile.is_zipfile(path):
        raise DocImportError(f"{label}のファイルとして読めません。ファイルが壊れていないか確かめてください。", "broken")


# --------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------
PAGE_MIN_TEXT = 8  # これより文字の少ないページは「画像だけ」とみなして OCR する


def extract_pdf(path: str, filename: str, progress: Optional[Progress] = None, ocr: bool = True) -> Doc:
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    try:
        pdf = pdfium.PdfDocument(path)
    except pdfium.PdfiumError as exc:
        msg = str(exc).lower()
        if "password" in msg:
            raise DocImportError(
                "パスワードが付いた PDF です。パスワードを外して保存し直してからお試しください。", "encrypted"
            ) from exc
        raise DocImportError("PDF として読めません。ファイルが壊れていないか確かめてください。", "broken") from exc
    try:
        n = len(pdf)
        if n == 0:
            raise DocImportError("ページの無い PDF です。", "broken")
        if n > MAX_PAGES:
            raise DocImportError(f"ページが多すぎます（{n} ページ。上限 {MAX_PAGES} ページ）。分けてからお試しください。", "too_long")
        from . import ocr_pages

        # 先に文字の量だけ数える（画像だけのページが上限を超えるなら、読み取る前に断る）
        image_only: set[int] = set()
        for i in range(n):
            pg = pdf[i]
            tp0 = pg.get_textpage()
            if len(re.sub(r"\s", "", tp0.get_text_range() or "")) < PAGE_MIN_TEXT:
                image_only.add(i + 1)
            tp0.close()
            pg.close()
        limit = ocr_pages.max_pages()
        if ocr and len(image_only) > limit:
            raise DocImportError(
                f"画像だけのページが多すぎます（{len(image_only)} ページ。画像から文字を読み取るのは {limit} ページまで）。"
                "分けてからお試しください。",
                "too_long",
            )
        doc = Doc(format="pdf", filename=filename)
        b = _Builder(doc)
        ocr_ok = ocr
        for i in range(n):
            page = pdf[i]
            no = i + 1
            doc.pages.append(Page(no=no, label=f"{no} ページ"))
            tp = page.get_textpage()
            text = tp.get_text_range() or ""
            last: Optional[Block] = None
            if no in image_only:
                text = ""
                if ocr_ok:
                    try:
                        hi = page.render(scale=ocr_pages.OCR_SCALE).to_pil().convert("RGB")
                        lines = ocr_pages.read_lines(hi)
                        low = ocr_pages.min_conf()
                        for j, ln in enumerate(lines):
                            if j == 0 and no == 1 and len(ln.text) <= 40 and not _NUM_LINE.match(ln.text):
                                kind = "heading"
                            else:
                                kind = "list" if _NUM_LINE.match(ln.text) else "para"
                            blk = b.block(no, kind, ln.text, ocr=True, conf=round(ln.conf, 3))
                            if blk is not None:
                                last = blk
                        doc.ocr_pages[no] = {"lines": len(lines), "low": sum(1 for x in lines if x.conf < low),
                                             "engine": ocr_pages.engine_name()}
                        if not lines:
                            doc.ocr_unread.append(no)
                    except ocr_pages.OcrUnavailable:
                        log.warning("ocr unavailable; image-only pages are left unread")
                        ocr_ok = False
                        doc.ocr_unread.append(no)
                else:
                    doc.ocr_unread.append(no)
            placed: list[tuple[float, Block]] = []  # (上端の高さ, まとまり)。PDF は下から上へ数える
            cursor = 0
            for j, para in enumerate(_pdf_paragraphs(text, first_is_title=(no == 1))):
                if j == 0 and no == 1 and len(para) <= 40 and "。" not in para and not _NUM_LINE.match(para):
                    kind = "heading"
                else:
                    kind = "list" if _NUM_LINE.match(para) else "para"
                blk = b.block(no, kind, para)
                if blk is None:
                    continue
                last = blk
                top, cursor = _para_top(tp, text, para, cursor)
                if top is not None:
                    placed.append((top, blk))
            # 埋め込みの画像（上から順）
            objs = []
            try:
                for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=2):
                    try:
                        top = obj.get_bounds()[3]
                    except Exception:  # noqa: BLE001
                        top = 0
                    objs.append((-top, obj))
            except Exception:  # noqa: BLE001
                log.warning("pdf image objects failed on page %d", no, exc_info=True)
            page_area = max(1.0, (page.get_width() or 595) * (page.get_height() or 842))
            for neg_top, obj in sorted(objs, key=lambda x: x[0]):
                if no in image_only:
                    # 画像だけのページは、ページ全体を写した画像（スキャン）を図にしない（元のページは確認画面に出る）
                    try:
                        l_, b_, r_, t_ = obj.get_bounds()
                        if (r_ - l_) * (t_ - b_) >= 0.5 * page_area:
                            continue
                    except Exception:  # noqa: BLE001
                        continue
                try:
                    pil = obj.get_bitmap(render=True).to_pil()
                except Exception:  # noqa: BLE001
                    continue
                # 図の上端より上にある最後のまとまりの「直後」の図とみなす（位置が分からなければページの最後）
                img_top = -neg_top
                above = [blk for top, blk in placed if top >= img_top - 2]
                after = above[-1] if above else (None if placed else last)
                b.image(no, None, after, pil=pil)
            # ページの画像（確認画面で元のページと並べる）
            try:
                w = page.get_width() or 595
                scale = max(0.5, min(2.5, PAGE_IMAGE_WIDTH / w))
                pil = page.render(scale=scale).to_pil().convert("RGB")
                buf = io.BytesIO()
                pil.save(buf, format="PNG", optimize=True)
                doc.pages[-1].image = buf.getvalue()
            except Exception:  # noqa: BLE001
                log.warning("pdf page render failed on page %d", no, exc_info=True)
            tp.close()
            page.close()
            if progress:
                progress(no, n)
        return b.finish()
    finally:
        pdf.close()


def _para_top(tp, full: str, para: str, cursor: int) -> tuple[Optional[float], int]:
    """まとまりの最初の文字の上端の高さ（PDF の座標）を返す。見つからなければ None。"""
    try:
        head = para[:6]
        flat = full
        idx = flat.find(head[:1], cursor)
        # 空白のゆれがあるので、最初の数文字が並ぶ所を前から探す
        while idx >= 0:
            if flat[idx:idx + len(head)].replace(" ", "") .startswith(head.replace(" ", "")[:3]):
                break
            idx = flat.find(head[:1], idx + 1)
        if idx < 0:
            return None, cursor
        box = tp.get_charbox(idx)
        return float(box[3]), idx + 1
    except Exception:  # noqa: BLE001
        return None, cursor


def _pdf_paragraphs(text: str, first_is_title: bool = False) -> list[str]:
    """PDF の文字を、空行・番号の行で区切ったまとまりにする。1ページ目の短い1行目は題名として分ける。"""
    out: list[str] = []
    cur: list[str] = []
    first = True
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = _clean(raw)
        if first and line:
            first = False
            if first_is_title and len(line) <= 40 and "。" not in line:
                out.append(line)
                continue
        if not line:
            if cur:
                out.append(" ".join(cur))
                cur = []
            continue
        if _NUM_LINE.match(line) or re.match(r"^[■□●◆◇【〔＜<]|^第.{1,3}[章節]", line) or line.startswith(("注意", "⚠", "危険", "警告")):
            if cur:
                out.append(" ".join(cur))
            cur = [line]
            continue
        cur.append(line)
    if cur:
        out.append(" ".join(cur))
    return out


# --------------------------------------------------------------------------
# Word
# --------------------------------------------------------------------------
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def extract_docx(path: str, filename: str, progress: Optional[Progress] = None) -> Doc:
    _check_zip(path, "Word")
    try:
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        d = docx.Document(path)
    except Exception as exc:  # noqa: BLE001
        raise DocImportError("Word のファイルとして読めません。ファイルが壊れていないか確かめてください。", "broken") from exc
    doc = Doc(format="docx", filename=filename)
    b = _Builder(doc)
    page_no = 1
    doc.pages.append(Page(no=1, label="はじめ"))
    started = False
    last: Optional[Block] = None
    body = d.element.body
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, d)
            style = (p.style.name if p.style is not None else "") or ""
            text = p.text
            is_heading = style.lower().startswith(("heading", "title")) or style.startswith(("見出し", "表題"))
            if is_heading and text.strip():
                if started:
                    page_no += 1
                    doc.pages.append(Page(no=page_no, label=_clean(text)[:40]))
                else:
                    doc.pages[0].label = _clean(text)[:40]
                started = True
                last = b.block(page_no, "heading", text) or last
            else:
                numbered = child.find(".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}numPr") is not None
                kind = "list" if numbered or _NUM_LINE.match(text or "") else "para"
                blk = b.block(page_no, kind, text)
                if blk is not None:
                    started = True
                    last = blk
            for blip in child.iter(f"{_A}blip"):
                rid = blip.get(f"{_R}embed")
                part = d.part.related_parts.get(rid) if rid else None
                if part is not None:
                    b.image(page_no, getattr(part, "blob", None), last)
        elif tag == "tbl":
            t = Table(child, d)
            for row in t.rows:
                cells = []
                seen = set()
                for c in row.cells:  # 結合したセルは同じものが繰り返し出るので1つに
                    if id(c._tc) in seen:
                        continue
                    seen.add(id(c._tc))
                    cells.append(_clean(c.text))
                blk = b.block(page_no, "row", " ／ ".join(x for x in cells if x), cells=_trim(cells))
                if blk is not None:
                    started = True
                    last = blk
            for blip in child.iter(f"{_A}blip"):
                rid = blip.get(f"{_R}embed")
                part = d.part.related_parts.get(rid) if rid else None
                if part is not None:
                    b.image(page_no, getattr(part, "blob", None), last)
    if page_no > MAX_PAGES:
        raise DocImportError(f"見出しが多すぎます（{page_no}。上限 {MAX_PAGES}）。文書を分けてからお試しください。", "too_long")
    if progress:
        progress(1, 1)
    return b.finish()


# --------------------------------------------------------------------------
# Excel
# --------------------------------------------------------------------------
def extract_xlsx(path: str, filename: str, progress: Optional[Progress] = None) -> Doc:
    _check_zip(path, "Excel")
    try:
        import openpyxl

        wb = openpyxl.load_workbook(path, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise DocImportError("Excel のファイルとして読めません。ファイルが壊れていないか確かめてください。", "broken") from exc
    sheets = [ws for ws in wb.worksheets if ws.sheet_state == "visible"]
    if len(sheets) > MAX_PAGES:
        raise DocImportError(f"シートが多すぎます（{len(sheets)}。上限 {MAX_PAGES}）。", "too_long")
    doc = Doc(format="xlsx", filename=filename)
    b = _Builder(doc)
    for idx, ws in enumerate(sheets):
        no = idx + 1
        doc.pages.append(Page(no=no, label=f"シート「{ws.title}」"))
        row_blocks: list[tuple[int, Block]] = []
        for r_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if r_idx > 2000:
                doc.warnings.append(f"シート「{ws.title}」は 2,000 行までを読みました。")
                break
            cells = [_clean(str(v)) if v is not None else "" for v in row]
            if not any(cells):
                continue
            blk = b.block(no, "row", " ／ ".join(x for x in cells if x), cells=_trim(cells))
            if blk is not None:
                row_blocks.append((r_idx, blk))
        imgs = []
        for img in getattr(ws, "_images", []) or []:
            try:
                anchor_row = img.anchor._from.row + 1  # 0 始まり → 1 始まり
            except Exception:  # noqa: BLE001
                anchor_row = 0
            try:
                raw = img._data()
            except Exception:  # noqa: BLE001
                continue
            imgs.append((anchor_row, raw))
        for anchor_row, raw in sorted(imgs, key=lambda x: x[0]):
            after = None
            for r, blk in row_blocks:
                if r <= anchor_row:
                    after = blk
            b.image(no, raw, after)
        if progress:
            progress(no, len(sheets))
    return b.finish()


# --------------------------------------------------------------------------
# PowerPoint
# --------------------------------------------------------------------------
def extract_pptx(path: str, filename: str, progress: Optional[Progress] = None) -> Doc:
    _check_zip(path, "PowerPoint")
    try:
        from pptx import Presentation
        from pptx.enum.shapes import MSO_SHAPE_TYPE

        prs = Presentation(path)
    except Exception as exc:  # noqa: BLE001
        raise DocImportError("PowerPoint のファイルとして読めません。ファイルが壊れていないか確かめてください。", "broken") from exc
    slides = list(prs.slides)
    if len(slides) > MAX_PAGES:
        raise DocImportError(f"スライドが多すぎます（{len(slides)} 枚。上限 {MAX_PAGES} 枚）。分けてからお試しください。", "too_long")
    doc = Doc(format="pptx", filename=filename)
    b = _Builder(doc)

    def walk(shapes):
        for sh in shapes:
            if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from walk(sh.shapes)
            else:
                yield sh

    for idx, slide in enumerate(slides):
        no = idx + 1
        doc.pages.append(Page(no=no, label=f"スライド {no}"))
        shapes = sorted(walk(slide.shapes), key=lambda s: ((s.top or 0), (s.left or 0)))
        last: Optional[Block] = None
        title_shape = slide.shapes.title if slide.shapes.title is not None else None
        for sh in shapes:
            if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
                try:
                    b.image(no, sh.image.blob, last)
                except Exception:  # noqa: BLE001
                    pass
                continue
            if getattr(sh, "has_table", False) and sh.has_table:
                for row in sh.table.rows:
                    cells = [_clean(c.text) for c in row.cells]
                    last = b.block(no, "row", " ／ ".join(x for x in cells if x), cells=_trim(cells)) or last
                continue
            if getattr(sh, "has_text_frame", False) and sh.has_text_frame:
                is_title = title_shape is not None and sh.shape_id == title_shape.shape_id
                if is_title:
                    last = b.block(no, "heading", sh.text_frame.text) or last
                    continue
                for para in sh.text_frame.paragraphs:
                    text = "".join(r.text for r in para.runs) or ""
                    kind = "list" if (para.level or 0) > 0 or _NUM_LINE.match(text) else "para"
                    last = b.block(no, kind, text) or last
        try:
            notes = slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""
        except Exception:  # noqa: BLE001
            notes = ""
        if notes and notes.strip():
            b.block(no, "para", f"（ノート）{notes}")
        if progress:
            progress(no, len(slides))
    return b.finish()


EXTRACTORS = {
    "pdf": extract_pdf,
    "docx": extract_docx,
    "xlsx": extract_xlsx,
    "pptx": extract_pptx,
}


def extract(path: str, fmt: str, filename: str, progress: Optional[Progress] = None, ocr: bool = True) -> Doc:
    fn = EXTRACTORS.get(fmt)
    if fn is None:
        raise DocImportError("読めるのは PDF・Word（.docx）・Excel（.xlsx）・PowerPoint（.pptx）です。", "format")
    if fmt == "pdf":
        return extract_pdf(path, filename, progress, ocr=ocr)
    return fn(path, filename, progress)
