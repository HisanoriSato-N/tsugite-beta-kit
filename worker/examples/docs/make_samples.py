"""「文書からマニュアル」の見本（架空の作業手順書）を4つ作る。

作るもの（このフォルダに保存。試験と画面の確かめに使う）:
  cart_inspection.pdf   台車の始業点検（PDF・2ページ・図2枚）
  box_assembly.docx     段ボール箱の組み立て（Word・図3枚・表1つ）
  shipping_label.xlsx   出荷ラベルの貼り方（Excel・表の行が手順・図2枚）
  stepladder.pptx       脚立の安全な使い方（PowerPoint・4枚・図3枚）
  cart_inspection_scan.pdf  上の PDF を紙に印刷してスキャンした形（文字の無い画像だけの PDF・2ページ）。
                            画像から文字を読み取る（OCR）の試験と確かめに使う

中身はすべて作り話の一般的な作業です。実在の会社・お客様の情報は入れていません。
動かし方（開発用。reportlab・python-docx・openpyxl・python-pptx・Pillow が要る）:
  python worker/examples/docs/make_samples.py
"""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent


# --------------------------------------------------------------------------
# 図（文字なし・線と色だけの簡単な図）
# --------------------------------------------------------------------------
def _canvas(w=360, h=220):
    im = Image.new("RGB", (w, h), (255, 255, 255))
    return im, ImageDraw.Draw(im)


def fig_cart() -> bytes:
    im, d = _canvas()
    d.rectangle([60, 60, 300, 140], outline=(30, 30, 30), width=5, fill=(225, 232, 240))
    d.line([300, 60, 330, 20], fill=(30, 30, 30), width=6)
    for x in (90, 270):
        d.ellipse([x - 22, 140, x + 22, 184], outline=(30, 30, 30), width=5, fill=(90, 90, 90))
    d.ellipse([60, 120, 120, 200], outline=(255, 106, 19), width=6)  # 確かめる所（車輪）
    return _png(im)


def fig_brake() -> bytes:
    im, d = _canvas()
    d.rectangle([40, 150, 320, 170], fill=(60, 60, 60))
    d.ellipse([130, 80, 230, 180], outline=(30, 30, 30), width=6, fill=(140, 140, 140))
    d.polygon([(240, 60), (300, 60), (270, 110)], fill=(255, 106, 19))  # 踏む矢印
    d.rectangle([250, 110, 290, 135], fill=(30, 30, 30))
    return _png(im)


def fig_box(step: int) -> bytes:
    im, d = _canvas()
    if step == 1:
        d.rectangle([40, 40, 320, 180], outline=(140, 100, 50), width=5, fill=(222, 190, 140))
        d.line([180, 40, 180, 180], fill=(140, 100, 50), width=3)
    elif step == 2:
        d.polygon([(80, 80), (280, 80), (320, 180), (40, 180)], outline=(140, 100, 50), fill=(222, 190, 140), width=5)
        d.line([80, 80, 40, 30], fill=(255, 106, 19), width=6)
    else:
        d.rectangle([70, 70, 290, 180], outline=(140, 100, 50), width=5, fill=(222, 190, 140))
        d.rectangle([70, 115, 290, 135], fill=(200, 200, 200))  # テープ
    return _png(im)


def fig_label(n: int) -> bytes:
    im, d = _canvas()
    d.rectangle([40, 40, 320, 180], outline=(140, 100, 50), width=5, fill=(222, 190, 140))
    x = 200 if n == 1 else 70
    d.rectangle([x, 60, x + 90, 120], outline=(30, 30, 30), width=3, fill=(255, 255, 255))
    for i in range(4):
        d.line([x + 10, 72 + i * 12, x + 80, 72 + i * 12], fill=(30, 30, 30), width=2)
    return _png(im)


def fig_ladder(n: int) -> bytes:
    im, d = _canvas()
    d.line([120, 200, 180, 20], fill=(60, 60, 60), width=7)
    d.line([240, 200, 180, 20], fill=(60, 60, 60), width=7)
    for i in range(1, 5):
        y = 200 - i * 36
        dx = (200 - y) / 3
        d.line([120 + dx, y, 240 - dx, y], fill=(60, 60, 60), width=5)
    if n == 1:
        d.line([140, 140, 220, 140], fill=(255, 106, 19), width=8)  # 開き止め
    elif n == 2:
        d.rectangle([100, 196, 260, 210], fill=(255, 106, 19))  # 平らな床
    else:
        d.line([150, 56, 210, 56], fill=(220, 40, 40), width=10)  # 天板（乗らない）
    return _png(im)


def _png(im) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


# --------------------------------------------------------------------------
# PDF（reportlab の日本語フォント HeiseiKakuGo-W5 を使う）
# --------------------------------------------------------------------------
def make_pdf(path: Path) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas

    pdfmetrics.registerFont(UnicodeCIDFont("HeiseiKakuGo-W5"))
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4

    def lines(y, rows, size=11):
        c.setFont("HeiseiKakuGo-W5", size)
        for r in rows:
            if r == "":
                y -= size
                continue
            c.drawString(50, y, r)
            y -= size + 8
        return y

    c.setFont("HeiseiKakuGo-W5", 18)
    c.drawString(50, H - 60, "台車の始業点検")
    y = lines(H - 95, [
        "目的：毎朝、台車を使う前に壊れている所が無いかを確かめる。",
        "",
        "■準備",
        "1. 点検表と軍手を用意する。",
        "",
        "■点検の手順",
        "2. 車輪を確かめる。4つの車輪がなめらかに回るかを手で回して確かめる。",
        "車輪にひもやゴミが巻き付いていたら取り除く。",
        "注意：車輪を回すときは指を挟まないように、軍手をする。",
    ])
    c.drawImage(ImageReader(io.BytesIO(fig_cart())), 50, y - 190, width=300, height=183)
    c.showPage()
    c.setFont("HeiseiKakuGo-W5", 11)
    y = lines(H - 60, [
        "3. 荷台を確かめる。ひび・曲がり・ぐらつきが無いかを見る。",
        "",
        "4. ブレーキを確かめる。ペダルを踏んで、押しても台車が動かないことを確かめる。",
        "必ず、ブレーキがきかない台車は使わない。",
    ])
    c.drawImage(ImageReader(io.BytesIO(fig_brake())), 50, y - 190, width=300, height=183)
    y = lines(y - 210, [
        "5. 取っ手を確かめる。取っ手を前後に揺らして、ぐらつかないことを確かめる。",
        "",
        "6. 点検表に記入する。異常があれば「使用禁止」の札を付けて、リーダーに知らせる。",
    ])
    c.showPage()
    c.save()


# --------------------------------------------------------------------------
# Word
# --------------------------------------------------------------------------
def make_docx(path: Path) -> None:
    import docx
    from docx.shared import Cm

    d = docx.Document()
    d.add_heading("段ボール箱の組み立て", level=0)
    d.add_heading("準備", level=1)
    d.add_paragraph("作業台の上を片付け、カッターとテープを手の届く所に置く。")
    t = d.add_table(rows=3, cols=2)
    for r, (a, b) in enumerate([("道具", "数"), ("布テープ（幅50mm）", "1巻"), ("カッター", "1本")]):
        t.cell(r, 0).text = a
        t.cell(r, 1).text = b
    d.add_heading("組み立ての手順", level=1)
    d.add_paragraph("1. 箱を広げる。たたまれた箱を開き、四角い筒の形にする。")
    d.add_picture(io.BytesIO(fig_box(1)), width=Cm(8))
    d.add_paragraph("2. 底のふたを折る。短い方のふた2枚を先に内側へ折り、長い方のふた2枚を重ねる。")
    d.add_picture(io.BytesIO(fig_box(2)), width=Cm(8))
    d.add_paragraph("注意：ふたの角で手を切らないように、ふたの真ん中を持って折る。")
    d.add_paragraph("3. テープで留める。底の合わせ目の真ん中に、テープを端から端までまっすぐ貼る。")
    d.add_picture(io.BytesIO(fig_box(3)), width=Cm(8))
    d.add_paragraph("必ず、テープは箱の側面に5cm以上かかるように貼る。")
    d.add_paragraph("4. 箱を起こして確かめる。底を軽く押して、へこまないことを確かめる。")
    d.save(str(path))


# --------------------------------------------------------------------------
# Excel
# --------------------------------------------------------------------------
def make_xlsx(path: Path) -> None:
    import openpyxl
    from openpyxl.drawing.image import Image as XLImage

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "手順"
    ws.append(["出荷ラベルの貼り方"])
    ws.append([])
    ws.append(["No", "作業", "ポイント", "注意"])
    rows = [
        (1, "伝票とラベルを照合する", "伝票番号とラベルの番号が同じかを声に出して確かめる", ""),
        (2, "貼る面を拭く", "箱の上面のほこりを乾いた布で拭く", ""),
        (3, "ラベルを貼る", "箱の上面の右上に、まっすぐ貼る。必ずバーコードが折れ目にかからないようにする", ""),
        (4, "空気を抜く", "真ん中から外へ向けて手で押さえ、しわと空気を抜く", "カッターの刃でラベルを傷つけない"),
        (5, "読み取りを確かめる", "ハンディ端末でバーコードを読み、音が鳴ることを確かめる", ""),
    ]
    for r in rows:
        ws.append(list(r))
    for col, w in zip("ABCD", (6, 24, 48, 30)):
        ws.column_dimensions[col].width = w
    for anchor, n in (("F6", 1), ("F8", 2)):
        img = XLImage(io.BytesIO(fig_label(n)))
        img.anchor = anchor
        ws.add_image(img)
    wb.save(str(path))


# --------------------------------------------------------------------------
# PowerPoint
# --------------------------------------------------------------------------
def make_pptx(path: Path) -> None:
    from pptx import Presentation
    from pptx.util import Cm, Pt

    prs = Presentation()
    title_only = prs.slide_layouts[5]
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = "脚立の安全な使い方"
    s.placeholders[1].text = "高い所の作業の前に、毎回この順番で確かめる"

    def slide(title: str, lines: list[str], fig: bytes) -> None:
        sl = prs.slides.add_slide(title_only)
        sl.shapes.title.text = title
        box = sl.shapes.add_textbox(Cm(1.5), Cm(4), Cm(12), Cm(8))
        tf = box.text_frame
        tf.word_wrap = True
        for i, line in enumerate(lines):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.text = line
            p.font.size = Pt(18)
        sl.shapes.add_picture(io.BytesIO(fig), Cm(14), Cm(4.5), width=Cm(10))

    slide("1. 開き止めを確かめる", ["脚を開き、開き止めが最後まで掛かっていることを確かめる。",
                                  "必ず、開き止めが掛からない脚立は使わない。"], fig_ladder(1))
    slide("2. 平らな床に置く", ["4本の脚が床に着いていて、がたつかないことを確かめる。",
                            "注意：段差・傾き・濡れた床には置かない。"], fig_ladder(2))
    slide("3. 天板に乗らない", ["上から2段目より上には乗らない。天板の上に立たない。",
                            "危険：落ちると大けがになる。"], fig_ladder(3))
    prs.save(str(path))


def make_scan_pdf(src: Path, path: Path) -> None:
    """文字の入った PDF をページの画像にして、文字の無い「スキャンした PDF」を作る（少し傾け・ざらつかせる）。"""
    import random

    import pypdfium2 as pdfium
    from PIL import ImageFilter

    random.seed(7)
    pdf = pdfium.PdfDocument(str(src))
    pages = []
    for i in range(len(pdf)):
        im = pdf[i].render(scale=150 / 72).to_pil().convert("L")
        im = im.rotate(0.6 if i == 0 else -0.4, expand=False, fillcolor=255, resample=Image.BICUBIC)
        px = im.load()
        w, h = im.size
        for _ in range(w * h // 400):  # 紙のざらつき
            x, y = random.randrange(w), random.randrange(h)
            px[x, y] = max(0, px[x, y] - random.randrange(40, 120))
        pages.append(im.filter(ImageFilter.GaussianBlur(0.4)).convert("RGB"))
    pdf.close()
    pages[0].save(path, format="PDF", save_all=True, append_images=pages[1:], resolution=150, quality=70)


def main() -> None:
    make_pdf(HERE / "cart_inspection.pdf")
    make_docx(HERE / "box_assembly.docx")
    make_xlsx(HERE / "shipping_label.xlsx")
    make_pptx(HERE / "stepladder.pptx")
    make_scan_pdf(HERE / "cart_inspection.pdf", HERE / "cart_inspection_scan.pdf")
    for p in sorted(HERE.iterdir()):
        if p.suffix in (".pdf", ".docx", ".xlsx", ".pptx"):
            print(p.name, p.stat().st_size)


if __name__ == "__main__":
    main()
