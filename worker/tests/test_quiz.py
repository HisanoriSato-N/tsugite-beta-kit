"""Quiz generation stage.

Covers:
  - generate_quiz parses the forced emit_quiz tool_use input into the frozen
    {"questions":[...]} shape, keeping only well-formed questions.
  - malformed questions are dropped.
  - a client error is swallowed by the pipeline's best-effort wrapper.
"""
import logimanual.stages.quiz as Q
from logimanual.stages.quiz import generate_quiz
from logimanual.stages.structure import StructuredManual


class _Block:
    def __init__(self, type=None, name=None, input=None):
        self.type = type
        self.name = name
        self.input = input


class _Resp:
    def __init__(self, content):
        self.content = content


class _FakeMessages:
    def __init__(self, payload, raise_exc=False):
        self._payload = payload
        self._raise = raise_exc
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        if self._raise:
            raise RuntimeError("boom")
        return _Resp([_Block(type="tool_use", name="emit_quiz", input=self._payload)])


class _FakeClient:
    def __init__(self, payload, raise_exc=False):
        self.messages = _FakeMessages(payload, raise_exc=raise_exc)


def _manual():
    return StructuredManual(
        title="フォークリフト点検",
        manual_type="fieldwork",
        doc_number=None,
        sections=[
            {
                "kind": "steps",
                "title": "始業前点検",
                "body_md": None,
                "steps": [
                    {
                        "step_no": "1",
                        "title": "タイヤ確認",
                        "description_md": "タイヤの空気圧を確認する",
                        "is_critical": True,
                        "safety_warning": "⚠ 走行前に必ず確認",
                    }
                ],
            }
        ],
        glossary=[],
    )


def test_generate_quiz_parses_questions():
    payload = {
        "questions": [
            {
                "question": "始業前に確認するのは?",
                "choices": ["タイヤ", "ライト", "ホーン", "シート"],
                "answer_index": 0,
                "explanation": "タイヤの空気圧確認が必要。",
            },
            {
                "question": "急所は?",
                "choices": ["走行前点検", "休憩"],
                "answer_index": 0,
                "explanation": "走行前の点検が急所。",
            },
        ]
    }
    client = _FakeClient(payload)
    out = generate_quiz(_manual(), client=client, model="m")
    assert client.messages.calls == 1
    assert len(out["questions"]) == 2
    assert out["questions"][0]["answer_index"] == 0
    assert out["questions"][0]["choices"][0] == "タイヤ"


def test_generate_quiz_drops_malformed():
    payload = {
        "questions": [
            {"question": "ok", "choices": ["a", "b"], "answer_index": 1, "explanation": "x"},
            {"question": "", "choices": ["a", "b"], "answer_index": 0, "explanation": "x"},  # empty q
            {"question": "bad idx", "choices": ["a", "b"], "answer_index": 9, "explanation": "x"},
            {"question": "one choice", "choices": ["a"], "answer_index": 0, "explanation": "x"},
            "not a dict",
        ]
    }
    out = generate_quiz(_manual(), client=_FakeClient(payload), model="m")
    assert len(out["questions"]) == 1
    assert out["questions"][0]["question"] == "ok"


def test_generate_quiz_failure_is_swallowed_by_pipeline_wrapper():
    """The stage itself may raise on a client error; the pipeline wrapper must
    swallow it so the job never fails."""
    import logimanual.pipeline as P

    class _Storage:
        def __init__(self):
            self.saved = {}

        def save_bytes(self, key, data, content_type=None):
            self.saved[key] = data
            return key

    storage = _Storage()
    client = _FakeClient({"questions": []}, raise_exc=True)
    # Must not raise.
    P._persist_quiz_best_effort(storage, client, "m1", _manual())
    # Nothing persisted because generation failed.
    assert storage.saved == {}


def test_persist_quiz_best_effort_saves_artifact():
    import json

    import logimanual.pipeline as P
    from logimanual import storage as storagemod

    class _Storage:
        def __init__(self):
            self.saved = {}

        def save_bytes(self, key, data, content_type=None):
            self.saved[key] = data
            return key

    payload = {
        "questions": [
            {"question": "q", "choices": ["a", "b"], "answer_index": 0, "explanation": "e"}
        ]
    }
    storage = _Storage()
    P._persist_quiz_best_effort(storage, _FakeClient(payload), "m1", _manual())
    key = storagemod.output_quiz_key("m1")
    assert key in storage.saved
    decoded = json.loads(storage.saved[key].decode("utf-8"))
    assert decoded["questions"][0]["question"] == "q"
