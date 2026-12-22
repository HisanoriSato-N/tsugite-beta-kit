"""Regression tests for bug-hunt fixes (temp-leak cleanup, single-call verify)."""
from __future__ import annotations

import os

import pytest

from logimanual import pipeline
from logimanual import storage as storagemod


class _FailingS3(storagemod.StorageBackend):
    """Non-local backend whose download_file always fails (S3/R2 path)."""

    def save_bytes(self, key, data, content_type=None):
        return key

    def get_bytes(self, key):
        raise KeyError(key)

    def save_file(self, key, local_path, content_type=None):
        return key

    def url(self, key):
        return key

    def download_file(self, key, local_path):
        raise RuntimeError("simulated NoSuchKey / network drop")


def test_localize_removes_temp_file_on_download_failure(monkeypatch):
    created = {}
    real_ntf = __import__("tempfile").NamedTemporaryFile

    def _spy(*a, **k):
        f = real_ntf(*a, **k)
        created["path"] = f.name
        return f

    monkeypatch.setattr("tempfile.NamedTemporaryFile", _spy)

    with pytest.raises(RuntimeError):
        pipeline._localize(_FailingS3(), "videos/x/source.mp4")

    # The temp file the download was streaming into must not leak.
    assert "path" in created
    assert not os.path.exists(created["path"])


def test_verify_frame_makes_single_call(monkeypatch):
    from logimanual.stages import verify as verify_stage

    calls = {"n": 0}

    def _fake_check_once(png, markers, client, model):
        calls["n"] += 1
        return verify_stage.VerificationResult(passed=False)

    monkeypatch.setattr(verify_stage, "_HAVE_ANTHROPIC", True)
    monkeypatch.setattr(verify_stage, "_check_once", _fake_check_once)

    result = verify_stage.verify_frame(
        b"png", [{"marker_no": 1, "target_label": "x"}], client=object(),
        min_rounds=2, max_rounds=3,
    )
    # Even though it failed and max_rounds=3, the identical image is checked once.
    assert calls["n"] == 1
    assert result.rounds == 1
