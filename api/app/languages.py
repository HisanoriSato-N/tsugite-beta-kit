"""翻訳できる言語。日本語＋20言語。web/lib/languages.ts と同じ code・同じ並び。

翻訳は利用者が言語を選んだときだけ、その言語を1回だけ AI で訳して保存する（自動で全言語は作らない）。
名前は AI への指示に使う（短い code だけだと取り違えやすい言語があるため：tl・my・km・si など）。
"""
from __future__ import annotations

# code -> AI に伝える言語の名前（英語）
LANGUAGES: dict[str, str] = {
    "ja": "Japanese",
    "en": "English",
    "zh": "Simplified Chinese (Mainland China)",
    "zh-tw": "Traditional Chinese (Taiwan)",
    "ko": "Korean",
    "vi": "Vietnamese",
    "pt": "Portuguese (Brazilian)",
    "es": "Spanish",
    "id": "Indonesian",
    "th": "Thai",
    "tl": "Filipino (Tagalog)",
    "ne": "Nepali",
    "my": "Burmese (Myanmar)",
    "km": "Khmer (Cambodian)",
    "si": "Sinhala (Sri Lanka)",
    "mn": "Mongolian (Cyrillic script)",
    "bn": "Bengali",
    "hi": "Hindi",
    "uz": "Uzbek (Latin script)",
    "fr": "French",
    "ru": "Russian",
}

TRANSLATE_ALLOWLIST = frozenset(LANGUAGES)


def language_name(code: str) -> str:
    return LANGUAGES.get(code, code)
