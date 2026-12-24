"""画像だけの PDF のページから文字を読み取る。

選んだ方法：worker の画像にもう入っている、費用0円の OCR「tesseract（日本語）」。
- 費用：0円（1ページ数秒の CPU だけ）。AI の鍵も通信も要らない。文書の画像を外へ送らない。
- 精度（手元で測った値）：見本「台車の始業点検」を印刷してスキャンした形（150dpi・少し傾き・ざらつき）で、
  元の文との文字の一致 97.7%（行の頭の丸数字を fix_line で直した後。直す前は 96.4%）。
  残る読み違いは「■」の記号と1語（点検表→無検表）。
  読み違えた行は「確からしさ」が低く出た → 低い行のあるページから作った手順は必ず「要確認」にする。
- PaddleOCR（日本語モデル。同じく画像に入っている）は DOC_OCR_ENGINE=paddle で選べる。
  手元の Mac では動かせず（読み取りの途中で止まる）、精度を確かめられていないので既定にしない。
- AI（Claude）に画像として読ませる方法は、手書きや表に強いが、1ページ約 1〜4 円かかり、文書の画像を外へ送る。
  今回は既定にしない（docs/QA_AND_DOC_IMPORT.md に比べた表）。

ページ数の上限：OCR_MAX_PAGES（既定 30 ページ）。超えたら、読み取る前に分かる言葉で断る。
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Callable, List, Optional

log = logging.getLogger("logimanual.docimport.ocr")

DEFAULT_MAX_PAGES = 30
DEFAULT_MIN_CONF = 0.80
OCR_SCALE = 2.0  # A4 で横 1190px ほど。小さい文字も読める大きさ


def max_pages() -> int:
    try:
        return max(1, int(os.environ.get("OCR_MAX_PAGES", DEFAULT_MAX_PAGES)))
    except ValueError:
        return DEFAULT_MAX_PAGES


def min_conf() -> float:
    try:
        return float(os.environ.get("OCR_MIN_CONF", DEFAULT_MIN_CONF))
    except ValueError:
        return DEFAULT_MIN_CONF


@dataclass
class OcrLine:
    text: str
    conf: float  # 0〜1
    top: float  # 上からの位置（px）
    left: float = 0.0


class OcrUnavailable(Exception):
    """OCR の部品が使えない（入っていない・読み込めない）。"""


OcrFn = Callable[[object], List[OcrLine]]
_override: Optional[OcrFn] = None
_paddle = None


def set_ocr_fn(fn: Optional[OcrFn]) -> None:
    """試験用：OCR の中身を差し替える（None で元に戻す）。"""
    global _override
    _override = fn


def _paddle_lines(pil) -> List[OcrLine]:
    global _paddle
    import numpy as np
    from paddleocr import PaddleOCR  # type: ignore

    if _paddle is None:
        _paddle = PaddleOCR(use_angle_cls=True, lang="japan", show_log=False)
    img = np.array(pil.convert("RGB"))[..., ::-1]  # RGB -> BGR
    out: List[OcrLine] = []
    for page in _paddle.ocr(img, cls=True) or []:
        for line in page or []:
            try:
                poly, (text, conf) = line[0], line[1]
            except (TypeError, ValueError, IndexError):
                continue
            text = (text or "").strip()
            if text:
                ys = [p[1] for p in poly]
                xs = [p[0] for p in poly]
                out.append(OcrLine(text=text, conf=float(conf), top=float(min(ys)), left=float(min(xs))))
    return out


def _tesseract_lines(pil) -> List[OcrLine]:
    import pytesseract  # type: ignore

    d = pytesseract.image_to_data(pil.convert("RGB"), lang="jpn+eng", output_type=pytesseract.Output.DICT)
    lines: dict[tuple, dict] = {}
    for i, word in enumerate(d.get("text", [])):
        word = (word or "").strip()
        if not word:
            continue
        key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        e = lines.setdefault(key, {"words": [], "confs": [], "top": d["top"][i], "left": d["left"][i]})
        e["words"].append(word)
        try:
            c = float(d["conf"][i])
        except (TypeError, ValueError):
            c = -1
        if c >= 0:
            e["confs"].append(c / 100.0)
        e["top"] = min(e["top"], d["top"][i])
        e["left"] = min(e["left"], d["left"][i])
    out = []
    for e in lines.values():
        # 日本語は語の間に空白を入れない（英数字どうしの間だけ空ける）
        text = ""
        for w in e["words"]:
            if text and text[-1].isascii() and text[-1].isalnum() and w[:1].isascii() and w[:1].isalnum():
                text += " "
            text += w
        conf = min(e["confs"]) if e["confs"] else 0.0
        out.append(OcrLine(text=text, conf=conf, top=float(e["top"]), left=float(e["left"])))
    return out


def engine_name() -> str:
    if _override is not None:
        return "test"
    return (os.environ.get("DOC_OCR_ENGINE") or "tesseract").lower()


def read_lines(pil) -> List[OcrLine]:
    """ページの画像から行を読む。上から順。使える部品が無ければ OcrUnavailable。"""
    if _override is not None:
        lines = _override(pil)
    else:
        engine = engine_name()
        lines = None
        errors = []
        order = ["paddle", "tesseract"] if engine == "paddle" else ["tesseract", "paddle"]
        for name in order:
            try:
                lines = _paddle_lines(pil) if name == "paddle" else _tesseract_lines(pil)
                break
            except ImportError as exc:
                errors.append(f"{name}: {exc}")
            except Exception as exc:  # noqa: BLE001 - 次の部品で読む
                log.warning("ocr engine %s failed", name, exc_info=True)
                errors.append(f"{name}: {exc}")
        if lines is None:
            raise OcrUnavailable("; ".join(errors) or "no ocr engine")
    for ln in lines:
        ln.text = fix_line(ln.text)
    return sorted(lines, key=lambda x: (round(x.top / 12), x.left))


_CIRCLED_NUM = re.compile(r"^([①-⑳])\s*[\.．。、]")


def fix_line(text: str) -> str:
    """よくある読み違いの形だけ直す：行の頭の「③.」は「3.」（番号の付いた手順として読めるように）。"""
    text = (text or "").strip()
    return _CIRCLED_NUM.sub(lambda m: f"{ord(m.group(1)) - 0x245F}.", text)
