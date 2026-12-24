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


def rerender_manual(manual_id: str) -> dict:
    """RQ job: 編集・対話の直しの後に、日本語版の PDF・MD・HTML を今の DB の中身で作り直す。

    。API が保存のたびに ``rr-{manual_id}`` の id で積む（「:」は RQ 2.0 が読めないので使わない）（同じものは重ねない）。
    書き出し先は生成時と同じ安定キー（outputs/{id}/manual.{md,html,pdf}）なので、
    共有済みのダウンロード URL はそのまま新しい中身を返す。
    """
    from .rerender import rerender

    return rerender(manual_id)


def import_document(job_id: str) -> str:
    """RQ job: 文書（PDF・Word・Excel・PowerPoint）から図つきのマニュアルを作る。

    API の POST /documents/import が積む。中身は logimanual/docimport/importer.py。
    """
    from .docimport.importer import import_document as _import

    return _import(job_id)
