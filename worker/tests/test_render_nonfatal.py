"""Rendering export artifacts (MD/HTML/PDF) must never fail the job.

The manual content lives in the DB and is fully viewable on the web regardless
of the rendered files, so a render error must be swallowed and the job allowed
to reach 'done'.
"""
from __future__ import annotations

import types

from logimanual import pipeline


class _FakeStorage:
    def __init__(self):
        self.saved = {}

    def save_bytes(self, key, data, content_type=None):
        self.saved[key] = data
        return key


class _FakeSession:
    def __init__(self, job):
        self._job = job
        self.rolled_back = False

    def rollback(self):
        self.rolled_back = True

    def get(self, _model, _id):
        return self._job


def test_render_best_effort_swallows_failure(monkeypatch):
    job = types.SimpleNamespace(id="job-1", job_id="job-1", status="rendering")
    manual = types.SimpleNamespace(job_id="job-1")
    session = _FakeSession(job)
    storage = _FakeStorage()

    def _boom(*a, **k):
        raise RuntimeError("weasyprint exploded: 'super' object has no attribute 'transform'")

    monkeypatch.setattr(pipeline, "_render", _boom)

    # Must NOT raise, and must return a usable job for the caller's 'done' write.
    result = pipeline._render_best_effort(session, storage, job, manual, "manual-1")
    assert result is job
    assert session.rolled_back is True
    # A diagnostic report was persisted for inspection via the error endpoint.
    assert any(k.startswith("errors/job-1/") for k in storage.saved)


def test_render_best_effort_success_path(monkeypatch):
    job = types.SimpleNamespace(id="job-2", job_id="job-2", status="rendering")
    manual = types.SimpleNamespace(job_id="job-2")
    session = _FakeSession(job)
    storage = _FakeStorage()

    called = {"n": 0}

    def _ok(*a, **k):
        called["n"] += 1

    monkeypatch.setattr(pipeline, "_render", _ok)

    result = pipeline._render_best_effort(session, storage, job, manual, "manual-2")
    assert result is job
    assert called["n"] == 1
    assert session.rolled_back is False
    assert storage.saved == {}  # no error report on success


def test_pipeline_version_is_exposed():
    assert isinstance(pipeline.PIPELINE_VERSION, str) and pipeline.PIPELINE_VERSION
