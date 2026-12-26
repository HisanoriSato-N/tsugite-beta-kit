"""Claude を呼ぶ共通の入口（api と worker に同じ中身を置く。試験で一致を確かめる）。

- モデル名に ``latest`` と書くと、その時点で使える一番新しい Opus を選ぶ。
- 新しい Opus（5.5 以降）は「道具を必ず使わせる指定」を受け付けず、考える工程が必ず入る。
  そのため道具は指示の文で使わせ、使わなかったときは1回だけ頼み直す。
- 自動で選んだモデルに断られたら、動作を確かめたモデルで呼び直す。
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Optional

log = logging.getLogger(__name__)
# 使った量は、費用を確かめられるように必ず記録に出す（中身は書かない）
usage_log = logging.getLogger("tsugite.claude_usage")
usage_log.setLevel(logging.INFO)
if not usage_log.handlers:
    usage_log.addHandler(logging.StreamHandler())

VERIFIED_MODEL = "claude-opus-5-6"  # この版で動作を確かめたモデル
LATEST = "latest"
_OPUS = re.compile(r"^claude-opus-\d")
_TTL_SEC = 6 * 3600
_cache: dict[str, Any] = {"model": None, "at": 0.0}


def is_latest(configured: Optional[str]) -> bool:
    return (configured or LATEST).strip().lower() == LATEST


def resolve_model(client: Any, configured: Optional[str]) -> str:
    """設定の値から、実際に呼ぶモデル名を決める。"""
    if not is_latest(configured):
        return str(configured).strip()
    if _cache["model"] and time.time() - _cache["at"] < _TTL_SEC:
        return _cache["model"]
    model = VERIFIED_MODEL
    try:
        page = client.get("/v1/models?limit=1000", cast_to=object)
        found = [m for m in page["data"] if _OPUS.match(m["id"])]
        model = max(found, key=lambda m: m["created_at"])["id"]
    except Exception:  # noqa: BLE001 - 一覧が取れなくても作成は続ける
        log.warning("最新のモデルを調べられないため %s を使います", VERIFIED_MODEL, exc_info=True)
    _cache.update(model=model, at=time.time())
    return model


def model_label(configured: Optional[str]) -> str:
    """画面や書き出しに出すモデル名（``latest`` のときは実際に使った名前）。"""
    if not is_latest(configured):
        return str(configured).strip()
    return _cache["model"] or VERIFIED_MODEL


def _has_tool_use(resp: Any, name: str) -> bool:
    return any(
        getattr(b, "type", None) == "tool_use" and getattr(b, "name", name) == name
        for b in (getattr(resp, "content", None) or [])
    )


def _log_usage(resp: Any, model_id: str, tool: Optional[dict]) -> None:
    u = getattr(resp, "usage", None)
    used = getattr(resp, "model", None)  # 下書きを別の AI が作ったときは、その名前が入る
    model_id = used if isinstance(used, str) else model_id
    usage_log.info(
        "claude_usage model=%s tool=%s in=%s out=%s stop=%s",
        model_id, (tool or {}).get("name"), getattr(u, "input_tokens", None),
        getattr(u, "output_tokens", None), getattr(resp, "stop_reason", None),
    )


def create_message(client: Any, *, model: Optional[str], tool: Optional[dict] = None, **kwargs: Any) -> Any:
    """``client.messages.create`` の代わり。``tool`` を渡すと、その道具で答えさせる。"""
    if tool is not None:
        name = tool["name"]
        rule = f"答えは必ず {name} の道具を1回だけ使って返します。道具を使わずに文章で答えません。"
        kwargs["system"] = "\n\n".join(x for x in (kwargs.get("system"), rule) if x)
        kwargs["tools"] = [tool]
        kwargs["tool_choice"] = {"type": "auto"}

    def call(model_id: str) -> Any:
        resp = client.messages.create(model=model_id, **kwargs)
        _log_usage(resp, model_id, tool)
        if tool is not None and getattr(resp, "stop_reason", None) == "end_turn" and not _has_tool_use(resp, tool["name"]):
            log.warning("%s が道具を使わなかったため、1回だけ頼み直します", model_id)
            resp = client.messages.create(model=model_id, **kwargs)
            _log_usage(resp, model_id, tool)
        if getattr(resp, "stop_reason", None) == "refusal":
            raise RuntimeError("AI の安全の仕組みにより、この内容には答えられませんでした")
        return resp

    chosen = resolve_model(client, model)
    try:
        return call(chosen)
    except Exception as exc:  # noqa: BLE001
        # 自動で選んだ新しいモデルが、今の呼び方を受け付けないときだけ戻す
        if is_latest(model) and chosen != VERIFIED_MODEL and getattr(exc, "status_code", None) in (400, 403, 404):
            log.warning("%s に断られたため %s で呼び直します", chosen, VERIFIED_MODEL)
            resp = call(VERIFIED_MODEL)
            _cache.update(model=VERIFIED_MODEL, at=time.time())
            return resp
        raise
