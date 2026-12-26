"""下書きを Gemini に作らせるための窓口。

``client.messages.create(...)`` の形を Claude の SDK に合わせてあるので、呼ぶ側はどちらかを気にしない。
- GEMINI_API_KEY が空なら使わない（今までどおり、全部 Claude が作る）。
- Gemini に断られた・答えが壊れているときは、その回だけ Claude が作る。続けて失敗したら、そのジョブは最後まで Claude。
- 送るのは切り出した写真と文字起こしだけ。動画そのものを渡すと、写っていない作業を手順に足すことがあった。
"""
from __future__ import annotations

import base64
import io
import json
import logging
import time
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

from .config import settings

log = logging.getLogger(__name__)
_TIMEOUT_SEC = 300
_TRIES = 2
_GIVE_UP_AFTER = 2  # 続けてこの回数だめなら、残りは Claude に任せる
_RETRY_STATUS = (408, 429, 500, 502, 503, 504)


class GeminiError(RuntimeError):
    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.retry = retry


def to_jpeg(data: bytes, max_edge: Optional[int] = None) -> bytes:
    """送る大きさを抑えるため JPEG にする。"""
    from PIL import Image

    img = Image.open(io.BytesIO(data)).convert("RGB")
    if max_edge and max(img.size) > max_edge:
        img.thumbnail((max_edge, max_edge))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _parts(content: Any) -> List[Dict]:
    if isinstance(content, str):
        return [{"text": content}]
    parts: List[Dict] = []
    for block in content:
        if block["type"] == "text":
            parts.append({"text": block["text"]})
        elif block["type"] == "image":
            jpeg = to_jpeg(base64.b64decode(block["source"]["data"]))
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpeg).decode("ascii")}})
        else:
            raise GeminiError(f"渡せない種類の中身です: {block['type']}")
    return parts


def _parse(body: Dict, tool: Dict) -> Dict:
    """返事から JSON を取り出す。途中で切れた・形が違うときは GeminiError。"""
    cands = body.get("candidates") or []
    if not cands:
        raise GeminiError(f"答えがありません（{(body.get('promptFeedback') or {}).get('blockReason')}）")
    finish = cands[0].get("finishReason")
    if finish not in (None, "STOP"):
        raise GeminiError(f"途中で終わりました（{finish}）")
    text = "".join(
        p.get("text", "") for p in (cands[0].get("content") or {}).get("parts") or [] if not p.get("thought")
    )
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise GeminiError("答えが JSON として読めません", retry=True) from exc
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    missing = [k for k in tool["input_schema"].get("required", []) if not isinstance(data, dict) or k not in data]
    if missing:
        raise GeminiError(f"答えに足りない項目があります: {missing}", retry=True)
    return data


class DraftClient:
    """Claude の SDK と同じ形で呼べる Gemini。だめなときは ``fallback``（Claude）に頼む。"""

    def __init__(self, fallback: Any, api_key: str, model: str, base_url: str):
        self._fallback, self._key, self.model = fallback, api_key, model
        self._url = f"{base_url.rstrip('/')}/v1beta/models/{model}:generateContent"
        self._failures = 0
        self.wrote: set = set()  # Gemini が答えた道具の名前
        self.messages = self

    def get(self, *args: Any, **kwargs: Any) -> Any:  # モデルの一覧は Claude 側に聞く
        return self._fallback.get(*args, **kwargs)

    def _post(self, payload: Dict) -> Dict:
        import requests

        try:
            r = requests.post(self._url, json=payload, headers={"x-goog-api-key": self._key}, timeout=_TIMEOUT_SEC)
        except requests.RequestException as exc:
            raise GeminiError(f"つながりません（{type(exc).__name__}）", retry=True) from exc
        if r.status_code != 200:
            raise GeminiError(f"断られました（{r.status_code}）", retry=r.status_code in _RETRY_STATUS)
        try:
            return r.json()
        except ValueError as exc:
            raise GeminiError("返事が読めません", retry=True) from exc

    def _ask(self, *, system: Optional[str], messages: List[Dict], tool: Dict, max_tokens: int) -> Any:
        rule = (
            "道具の代わりに、次の JSON Schema の形の JSON だけを返します。前後に文章を付けません。\n"
            + json.dumps(tool["input_schema"], ensure_ascii=False)
        )
        body = self._post(
            {
                "system_instruction": {"parts": [{"text": "\n\n".join(x for x in (system, rule) if x)}]},
                "contents": [
                    {"role": "model" if m["role"] == "assistant" else "user", "parts": _parts(m["content"])}
                    for m in messages
                ],
                "generationConfig": {"response_mime_type": "application/json", "maxOutputTokens": max_tokens},
            }
        )
        data = _parse(body, tool)
        u = body.get("usageMetadata") or {}
        return SimpleNamespace(
            model=self.model,
            stop_reason="tool_use",
            content=[SimpleNamespace(type="tool_use", name=tool["name"], input=data)],
            usage=SimpleNamespace(
                input_tokens=u.get("promptTokenCount"),
                output_tokens=(u.get("candidatesTokenCount") or 0) + (u.get("thoughtsTokenCount") or 0),
            ),
        )

    def create(self, *, messages, max_tokens, system=None, tools=None, **kwargs: Any) -> Any:
        if tools and self._failures < _GIVE_UP_AFTER:
            tool = tools[0]
            for n in range(1, _TRIES + 1):
                try:
                    resp = self._ask(system=system, messages=messages, tool=tool, max_tokens=max_tokens)
                    self._failures = 0
                    self.wrote.add(tool["name"])
                    return resp
                except GeminiError as exc:
                    log.warning("Gemini（%s）: %s", tool["name"], exc)
                    if not exc.retry:
                        break
                    if n < _TRIES:
                        time.sleep(3)
            self._failures += 1
            log.warning("Gemini で作れなかったため、Claude が作ります（%s）", tool["name"])
        if system is not None:
            kwargs["system"] = system
        if tools is not None:
            kwargs["tools"] = tools
        return self._fallback.messages.create(messages=messages, max_tokens=max_tokens, **kwargs)


def draft_client(anthropic_client: Any) -> Any:
    """下書きに使う窓口。GEMINI_API_KEY が無ければ Claude をそのまま返す。"""
    if not settings.gemini_api_key or anthropic_client is None:
        return anthropic_client
    return DraftClient(anthropic_client, settings.gemini_api_key, settings.gemini_model, settings.gemini_base_url)
