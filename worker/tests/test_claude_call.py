"""AI の呼び出しの共通部品（最新の Opus を選ぶ・断られたら戻す・道具の頼み直し）。"""
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from logimanual import claude_call as cc

TOOL = {"name": "emit_x", "description": "d", "input_schema": {"type": "object"}}
USED = NS(content=[NS(type="thinking"), NS(type="tool_use", name="emit_x", input={"a": 1})], stop_reason="tool_use")
TEXT = NS(content=[NS(type="text", text="こんにちは")], stop_reason="end_turn")


class Refused(Exception):
    status_code = 400


class Fake:
    def __init__(self, replies, models=None):
        self.replies, self.models, self.calls = list(replies), models, []
        self.messages = NS(create=self._create)

    def get(self, path, cast_to):
        if self.models is None:
            raise OSError("つながらない")
        return {"data": [{"id": i, "created_at": t} for i, t in self.models]}

    def _create(self, **kw):
        self.calls.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture(autouse=True)
def _clear():
    cc._cache.update(model=None, at=0.0)
    yield
    cc._cache.update(model=None, at=0.0)


MODELS = [("claude-fable-9", "2028-01-01"), ("claude-opus-5-6", "2026-11-01"), ("claude-opus-6", "2027-05-01"), ("claude-sonnet-6", "2027-09-01")]


def test_latest_picks_newest_opus_and_never_forces_the_tool():
    c = Fake([USED], MODELS)
    cc.create_message(c, model="latest", max_tokens=10, system="S", tool=TOOL, messages=[])
    k = c.calls[0]
    assert k["model"] == "claude-opus-6" == cc.model_label("latest")
    assert k["tool_choice"] == {"type": "auto"} and "emit_x" in k["system"] and k["system"].startswith("S")


def test_list_failure_uses_verified_model():
    c = Fake([USED])
    cc.create_message(c, model="", max_tokens=10, tool=TOOL, messages=[])
    assert c.calls[0]["model"] == cc.VERIFIED_MODEL


def test_new_model_rejection_falls_back_and_is_remembered():
    c = Fake([Refused(), USED, USED], MODELS)
    for _ in range(2):
        cc.create_message(c, model="latest", max_tokens=10, tool=TOOL, messages=[])
    assert [k["model"] for k in c.calls] == ["claude-opus-6", cc.VERIFIED_MODEL, cc.VERIFIED_MODEL]


def test_fixed_model_is_kept_and_error_is_raised():
    c = Fake([Refused()], MODELS)
    with pytest.raises(Refused):
        cc.create_message(c, model="claude-opus-4-8", max_tokens=10, tool=TOOL, messages=[])
    assert [k["model"] for k in c.calls] == ["claude-opus-4-8"]


def test_asks_once_more_when_tool_was_not_used():
    c = Fake([TEXT, USED], MODELS)
    assert cc.create_message(c, model="latest", max_tokens=10, tool=TOOL, messages=[]) is USED
    c = Fake([TEXT, TEXT], MODELS)
    cc.create_message(c, model="latest", max_tokens=10, tool=TOOL, messages=[])
    assert len(c.calls) == 2


def test_refusal_is_a_clear_error():
    with pytest.raises(RuntimeError, match="安全の仕組み"):
        cc.create_message(Fake([NS(content=[], stop_reason="refusal")], MODELS), model="latest", max_tokens=10, messages=[])


def test_api_and_worker_share_the_same_file():
    root = Path(__file__).resolve().parents[2]
    other = root / "api" / "app" / "claude_call.py"
    if not other.exists():
        pytest.skip("api が無い場所での試験")
    assert other.read_bytes() == Path(cc.__file__).read_bytes()
