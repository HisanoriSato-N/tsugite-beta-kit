"""検索用の表記ゆれ正規化（横断検索）。

現場の検索語は「ﾃｰﾌﾟ」「てーぷ」「テープ」「ＴＡＰＥ」のように揺れる。
次の順で同じ形にそろえてから部分一致で比べる。

1. NFKC（半角カナ→全角カナ、全角英数→半角、合成文字の統一）
2. 英字は小文字
3. カタカナ→ひらがな（ァ〜ヶ を ぁ〜ゖ へ。長音「ー」はそのまま）
4. 空白・中黒・記号のゆれ（全角/半角スペース、改行、タブ）を1つの空白に

web/lib/textNorm.ts と同じ規則。両方を同じコミットで直すこと
（試験 test_platform_search.py と web/tests/textNorm.test.mjs が同じ例を確かめる）。
"""
from __future__ import annotations

import re
import unicodedata

_KATA_START = 0x30A1  # ァ
_KATA_END = 0x30F6  # ヶ
_SHIFT = 0x60  # カタカナ → ひらがな

_SPACE_RE = re.compile(r"[\s　・]+")
# 長音のゆれ（ハイフン類・波ダッシュ）を「ー」にそろえる。カナの後ろにあるときだけ。
_DASH_AFTER_KANA_RE = re.compile(r"(?<=[ぁ-ゖァ-ヺ])[-‐‑‒–—―−～〜]")


def kata_to_hira(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if _KATA_START <= code <= _KATA_END:
            out.append(chr(code - _SHIFT))
        else:
            out.append(ch)
    return "".join(out)


def normalize(text: str | None) -> str:
    """検索用に正規化した文字列を返す（None は空文字）。"""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text))
    s = s.lower()
    s = _DASH_AFTER_KANA_RE.sub("ー", s)
    s = kata_to_hira(s)
    s = _SPACE_RE.sub(" ", s)
    return s.strip()


def tokens(query: str | None) -> list[str]:
    """検索語を空白で区切った語の並び（すべての語を含むものだけ当てる＝AND）。"""
    q = normalize(query)
    return [t for t in q.split(" ") if t]
