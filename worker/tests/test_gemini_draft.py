"""Gemini の下書きと、Claude の最後の点検。外にはつながない。"""
import base64
import io
import json
import types

import pytest

pytest.importorskip("PIL")
from PIL import Image

from logimanual import gemini_client, pipeline
from logimanual.claude_call import create_message
from logimanual.stages import gaps, review
from logimanual.stages.structure import FrameRef, StructuredManual, _merge_segments

TOOL = {"name": "emit_x", "input_schema": {"type": "object", "properties": {"a": {}}, "required": ["a"]}}


def _png():
    buf = io.BytesIO()
    Image.new("RGB", (1200, 600), "white").save(buf, format="PNG")
    return buf.getvalue()


class _Claude:
    """``answers`` を順に返す Claude の代わり。例外を入れるとそれを投げる。"""

    def __init__(self, *answers):
        self.answers, self.calls, self.messages = list(answers), [], self

    def get(self, *_a, **_k):
        raise RuntimeError("no list")

    def create(self, **kw):
        self.calls.append(kw)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        block = types.SimpleNamespace(type="tool_use", name=kw["tools"][0]["name"], input=a)
        return types.SimpleNamespace(content=[block], stop_reason="tool_use", usage=None, model="claude-opus-5-6")


def _reply(status=200, data=None, finish="STOP", raw=None):
    text = raw if raw is not None else json.dumps(data)
    body = {
        "candidates": [{"finishReason": finish, "content": {"parts": [{"text": "考え中", "thought": True}, {"text": text}]}}],
        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 3, "thoughtsTokenCount": 2},
    }
    return types.SimpleNamespace(status_code=status, json=lambda: body)


def _draft(monkeypatch, replies, claude=None):
    import requests

    sent = []

    def post(url, json=None, headers=None, timeout=None):
        sent.append((url, json, headers))
        return replies.pop(0)

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(gemini_client.time, "sleep", lambda _s: None)
    claude = claude or _Claude()
    return gemini_client.DraftClient(claude, "KEY", "gemini-t", "http://g/"), claude, sent


def _ask(client):
    img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(_png()).decode()}}
    return create_message(
        client, model="claude-opus-5-6", max_tokens=50, system="決まり", tool=TOOL,
        messages=[{"role": "user", "content": [img, {"type": "text", "text": "やって"}]}],
    )


def test_without_key_claude_is_used_as_before(monkeypatch):
    claude = _Claude()
    monkeypatch.setattr(gemini_client.settings, "gemini_api_key", "")
    assert gemini_client.draft_client(claude) is claude
    monkeypatch.setattr(gemini_client.settings, "gemini_api_key", "k")
    assert isinstance(gemini_client.draft_client(claude), gemini_client.DraftClient)
    assert gemini_client.draft_client(None) is None


def test_gemini_answers_in_the_claude_shape(monkeypatch):
    client, claude, sent = _draft(monkeypatch, [_reply(data=[{"a": 1}])])
    resp = _ask(client)
    assert resp.content[0].input == {"a": 1} and resp.usage.output_tokens == 5 and resp.model == "gemini-t"
    assert client.wrote == {"emit_x"} and not claude.calls
    url, body, headers = sent[0]
    assert url == "http://g/v1beta/models/gemini-t:generateContent" and "KEY" not in url
    assert headers == {"x-goog-api-key": "KEY"}
    image, text = body["contents"][0]["parts"]
    assert image["inline_data"]["mime_type"] == "image/jpeg" and text == {"text": "やって"}
    assert "決まり" in body["system_instruction"]["parts"][0]["text"]


def test_broken_answer_is_retried_then_claude_writes(monkeypatch):
    client, claude, sent = _draft(monkeypatch, [_reply(raw="{"), _reply(data={"b": 1})], _Claude({"a": 2}))
    assert _ask(client).content[0].input == {"a": 2}
    assert len(sent) == 2 and client.wrote == set()
    assert claude.calls[0]["tools"] == [TOOL] and claude.calls[0]["model"] == "claude-opus-5-6"


def test_refusal_and_truncation_go_to_claude_without_retry(monkeypatch):
    client, _c, sent = _draft(monkeypatch, [_reply(403), _reply(data={"a": 1}, finish="MAX_TOKENS")], _Claude(*[{"a": 2}] * 3))
    _ask(client)
    _ask(client)
    assert len(sent) == 2
    _ask(client)  # 続けて2回だめなら、もう Gemini には聞かない
    assert len(sent) == 2


def _manual():
    return StructuredManual.from_dict({
        "title": "t",
        "sections": [
            {"title": "安全", "body_md": "点検する", "steps": []},
            {"title": "手順", "steps": [
                {"step_no": "1", "title": "上げる", "description": "10cm 上げる", "op_box": "10cm", "annotations": [
                    {"type": "callout", "text": "10cm"}, {"type": "callout", "text": "爪"}]},
                {"step_no": "2", "title": "下げる", "description": "下げる", "safety_warning": "足に注意", "safety_basis": "speech"},
            ]},
        ],
        "missing_steps": [{"after_step_no": "1", "missing": "商品を入れる", "why": "w", "is_safety": False}],
    })


def _fix(target, field, action, text=None, label_no=None, basis=None):
    return {"target": target, "field": field, "action": action, "text": text, "label_no": label_no, "basis": basis}


def test_review_changes_only_what_was_pointed_out():
    m = _manual()
    n = review.apply_review(m, {
        "fixes": [
            _fix("S1", "description", "rewrite", "少し上げる"), _fix("S1", "op_box", "remove"),
            _fix("S1", "label", "remove", label_no=0), _fix("S1", "label", "rewrite", "爪の先", label_no=1),
            _fix("S2", "description", "mark"), _fix("S2", "description", "mark"),
            _fix("S2", "safety_warning", "rewrite", "手袋をする", basis="general"), _fix("C0", "body", "mark"),
            # 使えない直しは無視する
            _fix("S9", "title", "remove"), _fix("S1", "title", "remove"), _fix("S2", "title", "rewrite", " "),
            _fix("S1", "label", "remove", label_no=7), _fix("C9", "body", "mark"), "x",
        ],
        "missing_steps": [{"after_step_no": "1", "missing": "商品を入れる", "why": "w", "is_safety": True}],
    })
    s1, s2 = m.sections[1]["steps"]
    assert n == 7
    assert s1["title"] == "上げる" and s1["description"] == "少し上げる" and not s1["op_box"]
    assert [a["text"] for a in s1["annotations"]] == ["爪の先"]
    assert s2["description"] == "〔AI補足〕下げる" and s2["safety_warning"] == "〔AI補足〕手袋をする"
    assert m.sections[0]["body_md"] == "〔AI補足〕点検する" and m.missing_steps[0]["is_safety"] is True


def test_review_sends_a_few_small_frames_and_the_draft():
    m, claude = _manual(), _Claude({"fixes": [], "missing_steps": []})
    frames = [FrameRef(timestamp_sec=float(i), png_bytes=_png()) for i in range(40)]
    assert review.review_manual(m, "話", frames, claude, model="claude-opus-5-6") == 0
    blocks = claude.calls[0]["messages"][0]["content"]
    images = [b for b in blocks if b["type"] == "image"]
    assert len(images) == 16 and blocks[0]["text"] == "[frame @ 0.0s]" and blocks[30]["text"] == "[frame @ 39.0s]"
    assert max(Image.open(io.BytesIO(base64.b64decode(images[0]["source"]["data"]))).size) == 640
    assert '{"no": 1, "text": "爪"}' in blocks[-1]["text"]
    assert '"id": "S2"' in blocks[-1]["text"] and "話" in blocks[-1]["text"]
    assert m.missing_steps == []


def test_pipeline_reviews_only_gemini_drafts_and_says_when_it_could_not(monkeypatch):
    monkeypatch.setattr(pipeline.settings, "anthropic_model", "claude-opus-5-6")
    m, claude = _manual(), _Claude({"fixes": [], "missing_steps": []}, RuntimeError("止まった"))
    assert pipeline._review_draft(m, "", [], claude, claude) is None and not claude.calls
    drafter = types.SimpleNamespace(wrote={"emit_manual"}, model="gemini-t")
    assert pipeline._review_draft(m, "", [], drafter, claude) == "gemini-t（下書き）・claude-opus-5-6（点検）"
    assert pipeline._review_draft(m, "", [], drafter, claude) == "gemini-t（下書き）・点検なし"
    item = gaps.open_items(gaps.build_gaps(m.missing_steps, [{"step_no": "1", "title": "a"}]))[0]
    assert "点検ができていません" in item["missing"] and item["after_step_no"] is None and item["before_step_no"] is None


def test_photo_numbers_follow_the_merged_step_numbers():
    def part():
        steps = [{"step_no": n, "title": "x", "annotations": [{"type": "step_number", "number": n}]} for n in ("1", "2")]
        return StructuredManual.from_dict({"title": "t", "sections": [{"title": "手順", "steps": steps}]})

    merged = [st for sec in _merge_segments([part(), part()]).sections for st in sec["steps"]]
    assert [(st["step_no"], st["annotations"][0]["number"]) for st in merged] == [(n, n) for n in "1234"]
