"""手順の写真に、丸や矢印を付ける場所を決める。

前は「中央」「右上」などの大まかな言葉だけで丸を描いていたため、対象から外れることがあった。
実際に使う写真を AI に見せ、(1) 手順の場面が写っているか (2) 対象はどこか を答えさせる。
場面が違うときは近くの写真から選び直し、どれにも写っていなければ丸や矢印を付けない。
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from ..claude_call import create_message
from ..config import settings
from .structure import _downscale_png, _extract_tool_input

Box = Tuple[int, int, int, int]
_GRID = 1000  # 座標は写真の幅・高さを 1000 とした割合で受け取る

_TOOL = {
    "name": "emit_location",
    "description": "手順に合う写真と、対象が写っている範囲を答える",
    "input_schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "image_no": {
                "type": ["integer", "null"],
                "description": "手順の場面が写っている写真の番号。どれにも写っていなければ null",
            },
            "box": {
                "type": ["array", "null"],
                "items": {"type": "integer"},
                "description": "対象を囲む範囲 [左, 上, 右, 下]。写真の幅と高さをそれぞれ 1000 とする",
            },
        },
        "required": ["image_no", "box"],
    },
}

_PROMPT = """\
作業マニュアルの手順に付ける写真を確かめます。

手順: {title}
説明: {description}

1. この手順の作業や対象が実際に写っている写真の番号を image_no に書く。複数あれば、作業が一番よく分かる1枚。
   似た物が写っているだけで、別の作業の場面なら選ばない。どれも違えば null。
2. その写真の中で、作業者が見る・触る対象だけをきつめに囲む範囲を box に書く。
   対象がはっきり見えない、または画面全体が対象なら null。
"""


@dataclass
class Location:
    image_no: Optional[int]  # 0 始まり。None = どの写真にも場面が写っていない
    box: Optional[Box]       # 選んだ写真のピクセル座標


def _to_pixels(raw, width: int, height: int) -> Optional[Box]:
    try:
        x1, y1, x2, y2 = (min(_GRID, max(0, int(v))) for v in raw)
    except (TypeError, ValueError):
        return None
    if x2 - x1 < 5 or y2 - y1 < 5:
        return None
    return (x1 * width // _GRID, y1 * height // _GRID, x2 * width // _GRID, y2 * height // _GRID)


def locate(
    images: Sequence[Tuple[bytes, int, int]],
    title: str,
    description: str,
    client,
    model: Optional[str] = None,
) -> Location:
    """``images`` は (PNG, 幅, 高さ) の並び。手順に合う1枚と対象の範囲を返す。"""
    content: List[Dict] = []
    for i, (png, _w, _h) in enumerate(images, start=1):
        content.append({"type": "text", "text": f"[写真 {i}]"})
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": base64.standard_b64encode(_downscale_png(png)).decode("ascii"),
                },
            }
        )
    content.append({"type": "text", "text": _PROMPT.format(title=title, description=description or "（なし）")})
    resp = create_message(
        client,
        model=model or settings.anthropic_model,
        max_tokens=6000,
        tool=_TOOL,
        messages=[{"role": "user", "content": content}],
    )
    data = _extract_tool_input(resp, tool_name=_TOOL["name"])
    if not isinstance(data, dict):
        raise RuntimeError("locate stage: no usable answer")
    no = data.get("image_no")
    if not isinstance(no, int) or not 1 <= no <= len(images):
        return Location(None, None)
    _png, w, h = images[no - 1]
    return Location(no - 1, _to_pixels(data.get("box"), w, h))
