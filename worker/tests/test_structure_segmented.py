"""Segmented structuring for long videos.

Covers:
  - _transcript_slice keeps only the lines within a segment's time window
  - _merge_segments concatenates sections, re-sequences global step_no, and
    dedupes glossary by term (title/type/doc_number from first non-empty)
  - structure_manual switches to the segmented path on long input, mocking the
    anthropic client like the existing structure tests do, and degrades when a
    segment truncates (None) rather than failing the whole job.
"""
import base64

import pytest

import logimanual.stages.structure as S
from logimanual.stages.structure import (
    FrameRef,
    StructuredManual,
    _merge_segments,
    _transcript_slice,
    structure_manual,
)


# --------------------------------------------------------------------------- #
# _transcript_slice
# --------------------------------------------------------------------------- #
def test_transcript_slice_by_time_window():
    transcript = "\n".join([
        "[0.0-1.0] a",
        "[10.0-11.0] b",
        "[20.0-21.0] c",
        "[30.0-31.0] d",
    ])
    out = _transcript_slice(transcript, 10.0, 25.0)
    assert "b" in out and "c" in out
    assert "a" not in out and "d" not in out


def test_transcript_slice_unparsable_keeps_all():
    transcript = "no timestamps here\njust text"
    assert _transcript_slice(transcript, 0.0, 5.0) == transcript


# --------------------------------------------------------------------------- #
# _merge_segments
# --------------------------------------------------------------------------- #
def _seg(title, steps, glossary=None, manual_type="fieldwork"):
    return StructuredManual(
        title=title,
        manual_type=manual_type,
        doc_number=None,
        sections=[{"kind": "steps", "title": "手順", "body_md": None, "steps": steps}],
        glossary=glossary or [],
    )


def test_merge_resequences_global_step_no():
    p1 = _seg("T1", [
        {"step_no": "1", "title": "s1"},
        {"step_no": "2", "title": "s2"},
    ], glossary=[{"term": "用語A", "definition": "x"}])
    p2 = _seg("T2", [
        {"step_no": "1", "title": "s3"},  # local "1" -> global "3"
    ], glossary=[{"term": "用語A", "definition": "dup"}, {"term": "用語B", "definition": "y"}])

    merged = _merge_segments([p1, p2])

    # Title/type/doc_number from the first non-empty segment.
    assert merged.title == "T1"
    assert merged.manual_type == "fieldwork"
    # Sections concatenated.
    assert len(merged.sections) == 2
    # Global step_no re-sequenced "1".."3".
    all_steps = [st for sec in merged.sections for st in sec["steps"]]
    assert [st["step_no"] for st in all_steps] == ["1", "2", "3"]
    # Glossary deduped by term (first definition wins).
    terms = [g["term"] for g in merged.glossary]
    assert terms == ["用語A", "用語B"]
    assert merged.glossary[0]["definition"] == "x"


def test_merge_skips_none_segments():
    p1 = _seg("T1", [{"step_no": "1", "title": "s1"}])
    merged = _merge_segments([None, p1, None])
    assert merged.title == "T1"
    assert len(merged.sections) == 1


# --------------------------------------------------------------------------- #
# structure_manual segmented path (mock client)
# --------------------------------------------------------------------------- #
class _Block:
    def __init__(self, type=None, name=None, input=None):
        self.type = type
        self.name = name
        self.input = input


class _Resp:
    def __init__(self, content, stop_reason=None):
        self.content = content
        self.stop_reason = stop_reason


class _FakeMessages:
    """Returns one emit_manual tool_use per call; the Nth call's step title
    encodes the call index so we can assert all segments were merged."""

    def __init__(self, behavior):
        self._behavior = behavior  # list of dicts-or-None (None -> truncated)
        self.calls = 0

    def create(self, **kwargs):
        i = self.calls
        self.calls += 1
        spec = self._behavior[i] if i < len(self._behavior) else None
        if spec is None:
            # Truncated: no tool_use block + max_tokens stop reason.
            return _Resp([], stop_reason="max_tokens")
        return _Resp([_Block(type="tool_use", name="emit_manual", input=spec)])


class _FakeClient:
    def __init__(self, behavior):
        self.messages = _FakeMessages(behavior)


def _manual_dict(step_titles):
    return {
        "title": "長尺マニュアル",
        "manual_type": "fieldwork",
        "doc_number": None,
        "sections": [
            {
                "kind": "steps",
                "title": "手順",
                "body_md": None,
                "steps": [
                    {"step_no": "1", "title": t, "description": "d",
                     "timestamp_sec": 1.0, "is_critical": False,
                     "safety_warning": None, "op_box": None,
                     "annotation_targets": []}
                    for t in step_titles
                ],
            }
        ],
        "glossary": [],
    }


def _long_frames(n=72):
    # >36 frames triggers the segmented path (24/call); timestamps spread across the video.
    png = base64.b64decode(
        b"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
    )
    return [FrameRef(timestamp_sec=float(i * 10), png_bytes=png) for i in range(n)]


def test_structure_manual_segmented_merges_all(monkeypatch):
    # Force the anthropic-available guard on (SDK not installed in tests).
    monkeypatch.setattr(S, "_HAVE_ANTHROPIC", True)
    # 72 frames / 24 per segment -> 3 segments -> 3 calls.
    client = _FakeClient([
        _manual_dict(["A1", "A2"]),
        _manual_dict(["B1"]),
        _manual_dict(["C1", "C2"]),
    ])
    result = structure_manual("[0.0-1.0] x\n" * 10, _long_frames(72), client=client, model="m")

    assert client.messages.calls == 3
    all_steps = [st for sec in result.sections for st in sec["steps"]]
    titles = [st["title"] for st in all_steps]
    assert titles == ["A1", "A2", "B1", "C1", "C2"]
    # Global re-sequence "1".."5".
    assert [st["step_no"] for st in all_steps] == ["1", "2", "3", "4", "5"]


def test_structure_manual_segmented_degrades_on_truncated_segment(monkeypatch):
    monkeypatch.setattr(S, "_HAVE_ANTHROPIC", True)
    # Middle segment truncates (None) -> dropped, others survive.
    client = _FakeClient([
        _manual_dict(["A1"]),
        None,  # truncated
        _manual_dict(["C1"]),
    ])
    result = structure_manual("[0.0-1.0] x\n" * 10, _long_frames(72), client=client, model="m")
    titles = [st["title"] for sec in result.sections for st in sec["steps"]]
    assert titles == ["A1", "C1"]


def test_structure_manual_segmented_all_failed_raises(monkeypatch):
    monkeypatch.setattr(S, "_HAVE_ANTHROPIC", True)
    client = _FakeClient([None, None, None])
    with pytest.raises(RuntimeError):
        structure_manual("[0.0-1.0] x\n" * 10, _long_frames(72), client=client, model="m")


def test_structure_manual_single_path_for_short_input(monkeypatch):
    monkeypatch.setattr(S, "_HAVE_ANTHROPIC", True)
    client = _FakeClient([_manual_dict(["only"])])
    result = structure_manual("short", _long_frames(3), client=client, model="m")
    assert client.messages.calls == 1  # single call, not segmented
    titles = [st["title"] for sec in result.sections for st in sec["steps"]]
    assert titles == ["only"]
