"""Tests for structured pipeline error capture (logimanual.errors)."""
from __future__ import annotations

from logimanual import errors


def test_friendly_hint_matches_known_exception_text():
    exc = RuntimeError("structure stage: LLM response truncated at max_tokens")
    hint = errors.friendly_hint("structuring", exc)
    assert hint is not None
    assert "短い動画" in hint


def test_friendly_hint_matches_weasyprint_transform():
    exc = AttributeError("'super' object has no attribute 'transform'")
    hint = errors.friendly_hint("rendering", exc)
    assert hint is not None
    assert "WeasyPrint" in hint or "PDF" in hint


def test_friendly_hint_falls_back_to_stage():
    exc = ValueError("something odd")
    hint = errors.friendly_hint("annotating", exc)
    assert hint == errors._STAGE_HINTS["annotating"]


def test_friendly_hint_none_for_unknown():
    assert errors.friendly_hint(None, ValueError("???")) is None


def test_concise_error_includes_stage_type_and_hint():
    line = errors.concise_error("rendering", ValueError("boom"), hint="やり直してください")
    assert line.startswith("[rendering] ValueError: boom")
    assert "ヒント: やり直してください" in line


def test_concise_error_truncates():
    line = errors.concise_error("structuring", ValueError("x" * 5000))
    assert len(line) <= 2000


def test_build_report_contains_stage_traceback_and_context():
    try:
        raise RuntimeError("kaboom")
    except RuntimeError as exc:
        report = errors.build_report(
            "job-123", "rendering", exc, video_id="vid-9", context={"frames": 42}
        )
    assert "job-123" in report
    assert "vid-9" in report
    assert "rendering" in report
    assert "RuntimeError: kaboom" in report
    assert "Traceback" in report  # full traceback included
    assert "frames: 42" in report


def test_build_report_never_raises_without_traceback():
    # An exception object with no active traceback must still format cleanly.
    report = errors.build_report("j", "extracting", ValueError("no tb"))
    assert "ValueError: no tb" in report
