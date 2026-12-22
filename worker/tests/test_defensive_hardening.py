"""Defensive-hardening regression tests.

Covers runtime-crash / None / empty-input / external-failure risks across the
worker pipeline so a real cloud job never dies with an unhandled exception:

  - structure._extract_tool_input returns None on empty/truncated responses
  - ocr.match_target tolerates empty/None results and targets
  - semantic_annotate renders an unknown element type + missing fields safely
  - transcribe.transcript_text tolerates None/empty/malformed segments
  - render.render_all still produces MD + HTML when PDF generation raises
  - empty-keyframes data-flow: nearest-keyframe + a step with no frame render
"""
import io

import pytest


# --------------------------------------------------------------------------- #
# structure._extract_tool_input — None on empty / truncated responses
# --------------------------------------------------------------------------- #
from logimanual.stages.structure import _extract_tool_input


class _Block:
    def __init__(self, type=None, name=None, input=None, text=None):
        self.type = type
        self.name = name
        self.input = input
        self.text = text


class _Resp:
    def __init__(self, content, stop_reason=None):
        self.content = content
        self.stop_reason = stop_reason


def test_extract_tool_input_none_on_empty_content():
    assert _extract_tool_input(_Resp([]), tool_name="emit_manual") is None


def test_extract_tool_input_none_on_none_content():
    assert _extract_tool_input(_Resp(None), tool_name="emit_manual") is None


def test_extract_tool_input_none_on_truncated_text_block():
    # max_tokens truncation: a text block with incomplete JSON -> None, not crash.
    resp = _Resp([_Block(type="text", text='{"title": "x"')], stop_reason="max_tokens")
    assert _extract_tool_input(resp, tool_name="emit_manual") is None


def test_extract_tool_input_dict_input():
    resp = _Resp([_Block(type="tool_use", name="emit_manual", input={"title": "T"})])
    assert _extract_tool_input(resp, tool_name="emit_manual") == {"title": "T"}


def test_extract_tool_input_string_json_input():
    resp = _Resp([_Block(type="tool_use", name="emit_manual", input='{"title": "T"}')])
    assert _extract_tool_input(resp, tool_name="emit_manual") == {"title": "T"}


def test_extract_tool_input_none_on_partial_string_input():
    resp = _Resp([_Block(type="tool_use", name="emit_manual", input='{"title":')])
    assert _extract_tool_input(resp, tool_name="emit_manual") is None


# --------------------------------------------------------------------------- #
# ocr.match_target — empty / None tolerance
# --------------------------------------------------------------------------- #
from logimanual.stages.ocr import OcrResult, match_target


def test_match_target_empty_results():
    assert match_target("確定ボタン", []) is None


def test_match_target_none_results():
    assert match_target("確定ボタン", None) is None


def test_match_target_none_target():
    assert match_target(None, [OcrResult(text="確定ボタン", bbox=(0, 0, 10, 10))]) is None


def test_match_target_empty_target():
    assert match_target("", [OcrResult(text="x", bbox=(0, 0, 1, 1))]) is None


def test_match_target_skips_malformed_dict_bbox():
    # A dict result with a None bbox must not crash tuple()/indexing.
    results = [{"text": "確定ボタン", "bbox": None}]
    # No match because bbox is None, but it must not raise.
    assert match_target("確定ボタン", results) is None


def test_match_target_finds_match():
    results = [OcrResult(text="確定ボタン", bbox=(5, 6, 7, 8))]
    assert match_target("確定ボタン", results) == (5, 6, 7, 8)


# --------------------------------------------------------------------------- #
# transcribe.transcript_text — None / empty / malformed tolerance
# --------------------------------------------------------------------------- #
from logimanual.stages.transcribe import transcript_text


def test_transcript_text_none():
    assert transcript_text(None) == ""


def test_transcript_text_empty():
    assert transcript_text([]) == ""


def test_transcript_text_malformed_segments():
    segs = [
        None,
        "not a dict",
        {"text": ""},  # empty text skipped
        {"text": "ある", "start": None, "end": None},  # None timestamps -> 0.0
        {"text": "これ", "start": 1.2, "end": 2.4},
    ]
    out = transcript_text(segs)
    assert "ある" in out
    assert "これ" in out
    assert "[0.0-0.0] ある" in out
    assert "[1.2-2.4] これ" in out


# --------------------------------------------------------------------------- #
# semantic_annotate — unknown type + missing fields (PIL-guarded)
# --------------------------------------------------------------------------- #
from logimanual.stages.semantic_annotate import _HAVE_PIL


@pytest.mark.skipif(not _HAVE_PIL, reason="Pillow not installed")
def test_render_semantic_unknown_type_and_missing_fields():
    from PIL import Image

    from logimanual.stages.semantic_annotate import render_semantic

    buf = io.BytesIO()
    Image.new("RGB", (320, 240), (200, 200, 200)).save(buf, format="PNG")
    src = buf.getvalue()

    elements = [
        {"type": "frobnicate"},                       # unknown type -> skipped
        {"type": "callout"},                          # missing text -> skipped, no crash
        {"type": "arrow"},                            # missing direction/position -> defaults
        {"type": "step_number"},                      # missing number -> "" default
        {"type": "label", "text": "OK", "color": "bad"},  # bad color -> default RED
        "not a dict",                                 # non-dict entry -> skipped
    ]
    out = render_semantic(src, elements)
    assert isinstance(out, bytes) and len(out) > 0
    img = Image.open(io.BytesIO(out))
    assert img.size == (320, 240)


@pytest.mark.skipif(not _HAVE_PIL, reason="Pillow not installed")
def test_render_semantic_none_elements():
    from PIL import Image

    from logimanual.stages.semantic_annotate import render_semantic

    buf = io.BytesIO()
    Image.new("RGB", (100, 80), (0, 0, 0)).save(buf, format="PNG")
    out = render_semantic(buf.getvalue(), None)  # None elements -> no crash
    assert isinstance(out, bytes) and len(out) > 0


# --------------------------------------------------------------------------- #
# render.render_all — PDF failure degrades to MD + HTML
# --------------------------------------------------------------------------- #
from logimanual.render import render as render_stage


class _MemStorage:
    """Minimal in-memory StorageBackend stand-in for render tests."""

    def __init__(self):
        self.objects = {}

    def save_bytes(self, key, data, content_type=None):
        self.objects[key] = data
        return key

    def get_bytes(self, key):
        return self.objects[key]

    def save_file(self, key, local_path, content_type=None):
        return key

    def url(self, key):
        return f"/storage/{key}"


def _inputs():
    return render_stage.RenderInputs(
        manual={
            "title": "テスト手順",
            "doc_number": None,
            "manual_type": "fieldwork",
            "language": "ja",
            "version": "v1.0",
        },
        sections=[
            {
                "kind": "steps",
                "title": "手順",
                "body_md": None,
                # A step with NO frame_url must still render.
                "steps": [
                    {
                        "step_no": "1",
                        "title": "作業",
                        "description_md": "説明",
                        "timestamp_sec": None,
                        "youtube_url": None,
                        "is_critical": False,
                        "safety_warning": None,
                        "op_box_md": None,
                        "frame_url": None,
                    }
                ],
            }
        ],
        glossary=[],
    )


def test_render_all_pdf_failure_still_writes_md_and_html(monkeypatch):
    storage = _MemStorage()

    def _boom(html, base_url=None):
        raise RuntimeError("WeasyPrint native libs missing")

    monkeypatch.setattr(render_stage, "render_pdf", _boom)

    out = render_stage.render_all("manual-123", _inputs(), storage=storage)

    # MD + HTML are the critical fallback and must be persisted.
    assert "md" in out and "html" in out
    assert "pdf" not in out
    assert out["md"] in storage.objects
    assert out["html"] in storage.objects
    # The HTML renders the frame-less step without crashing.
    html = storage.objects[out["html"]].decode("utf-8")
    assert "作業" in html


def test_render_markdown_step_without_frame():
    # A step with no frame_url renders to Markdown without error.
    md = render_stage.render_markdown(_inputs())
    assert "作業" in md
    assert "![" not in md  # no image embedded for a frame-less step


# --------------------------------------------------------------------------- #
# Empty-keyframes data-flow: nearest-keyframe with zero frames
# --------------------------------------------------------------------------- #
from logimanual.pipeline import _nearest_keyframe


def test_nearest_keyframe_empty_returns_none():
    assert _nearest_keyframe([], 5.0) is None
    assert _nearest_keyframe([], None) is None


def test_nearest_keyframe_none_timestamp_returns_first():
    class _KF:
        def __init__(self, ts):
            self.timestamp_sec = ts

    kfs = [_KF(1.0), _KF(2.0)]
    assert _nearest_keyframe(kfs, None) is kfs[0]
