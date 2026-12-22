"""文字の中の NUL（\\x00）と制御文字を取り除く（TP-BH8-08）。

本番の Postgres（psycopg2）は TEXT・JSONB の文字に NUL を入れられず、
「A string literal cannot contain NUL (0x00) characters」の ValueError で 500 になる。
テストの SQLite は保存できてしまうので、取り込み・保存の手前でそろえる。

- CSV の欄は ``app.engines.wms.clean_cell`` が NUL と制御文字を消す。
- ``strip_nul``: 保存の手前の最後の守り。NUL だけを消す（文字・入れ子の dict/list）。
- ``clean_code``: 商品コードなどのコード。NUL と制御文字を消し、前後の空白を取る（TP-BH12-07・08）。
"""
from __future__ import annotations

import re
from typing import Any

_CTRL_CHARS = re.compile(r"[\x00-\x1f\x7f]")   # NUL・タブ・改行を含む制御文字


def clean_code(value: Any) -> str:
    """コード（商品コードなど）をそろえる: NUL・制御文字を取り除き、前後の空白を取る（空なら \"\"）。

    重複の確かめ・既存の行の検索は保存の手前のフック（db._strip_nul_before_flush）より前に動く。
    NUL が残ったままだと、消したあとのコードが既存のコードと重なっても見つけられず UNIQUE に当たって
    500 になり、本番の Postgres では SELECT の時点で 500 になる（TP-BH11-10・TP-BH12-07・08）。
    """
    if value is None:
        return ""
    return _CTRL_CHARS.sub("", str(value)).strip()


def strip_nul(value: Any) -> Any:
    """文字・dict・list の中の NUL を取り除いた値を返す（変わらなければ同じオブジェクト）。"""
    if isinstance(value, str):
        return value.replace("\x00", "") if "\x00" in value else value
    if isinstance(value, dict):
        changed = False
        out = {}
        for k, v in value.items():
            nk, nv = strip_nul(k), strip_nul(v)
            changed = changed or nk is not k or nv is not v
            out[nk] = nv
        return out if changed else value
    if isinstance(value, list):
        out_l = [strip_nul(v) for v in value]
        return out_l if any(a is not b for a, b in zip(value, out_l)) else value
    return value
