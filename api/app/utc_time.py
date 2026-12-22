"""API の日時の書き出し（M2）。

日時はすべて UTC の "Z" 付き文字列で返す（例 "2026-10-25T21:02:00Z"）。
DB（TIMESTAMPTZ）の値はセッションのタイムゾーンで返り、SQLite などではタイムゾーンなしで返る。
タイムゾーンなしで返すと画面がブラウザのローカル時刻として読み、日本時間と最大9時間（日付が1日）ずれる。
タイムゾーンなしの値は UTC とみなす（DB の now() は UTC）。表示は画面で Asia/Tokyo に直す。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from pydantic import PlainSerializer


def to_utc_z(value: datetime) -> str:
    """datetime → "YYYY-MM-DDTHH:MM:SS[.ffffff]Z"（UTC）。タイムゾーンなしは UTC とみなす。"""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).replace(tzinfo=None).isoformat() + "Z"


# 応答モデルの日時の型。JSON に書き出すときだけ UTC "Z" 付きの文字列にする（中身は datetime のまま）。
UtcDateTime = Annotated[datetime, PlainSerializer(to_utc_z, return_type=str, when_used="json")]
