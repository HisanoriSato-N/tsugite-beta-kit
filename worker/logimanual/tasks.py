"""RQ task entrypoints.

The API enqueues ``logimanual.tasks.run_pipeline(job_id)`` onto RQ_QUEUE_NAME.
This module is the import target for that string.
"""
from __future__ import annotations

from .pipeline import run_pipeline as _run_pipeline


def run_pipeline(job_id: str) -> str:
    """RQ job: process a video job end-to-end. Returns the manual_id."""
    return _run_pipeline(job_id)


def render_translated_manual(manual_id: str, lang: str) -> dict:
    """RQ job: render a translated export (md/html/pdf) for ``lang``.

    Enqueued by the API when a translated PDF/HTML/MD is requested but not yet
    cached. Requires ``translations/{lang}.json`` (the API produces it first).
    """
    from .render.translate_render import render_translated

    return render_translated(manual_id, lang)
