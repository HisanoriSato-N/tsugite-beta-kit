"""RQ connection and pipeline enqueue helper.

The worker exposes the task at the dotted path
``logimanual.tasks.run_pipeline`` taking a single ``job_id`` argument. We
enqueue it BY STRING NAME so the API never imports worker code.
"""
from __future__ import annotations

from functools import lru_cache

from redis import Redis
from rq import Queue

from .config import settings

PIPELINE_TASK = "logimanual.tasks.run_pipeline"
TRANSLATE_RENDER_TASK = "logimanual.tasks.render_translated_manual"
DOC_IMPORT_TASK = "logimanual.tasks.import_document"


@lru_cache
def get_redis() -> Redis:
    return Redis.from_url(settings.REDIS_URL)


@lru_cache
def get_queue() -> Queue:
    return Queue(name=settings.RQ_QUEUE_NAME, connection=get_redis())


def enqueue_pipeline(job_id: str) -> str:
    """Enqueue the worker pipeline for `job_id`. Returns the RQ job id.

    Uses the job's own UUID as the RQ job id for idempotency/traceability.
    Enqueued purely by dotted string path — no worker import.
    """
    rq_job = get_queue().enqueue(
        PIPELINE_TASK,
        str(job_id),
        job_id=str(job_id),
        job_timeout="6h",  # multi-GB video pipelines can run long
        result_ttl=86400,
    )
    return rq_job.id


def translate_render_job_id(manual_id: str, lang: str) -> str:
    """翻訳版の書き出しの RQ のジョブ id。

    「:」を入れない。RQ 2.0 は id の「:」より後ろを捨てて読む（``rq.job.parse_job_id``）ため、
    ``tr:{manual}:{lang}`` だと worker が「tr」というジョブを探して見つからず、何もせずに捨てていた。
    """
    return f"tr-{manual_id}-{lang}"


def enqueue_translated_render(manual_id: str, lang: str) -> str:
    """Enqueue a translated export render for (manual_id, lang). Idempotent.

    Reuses a deterministic RQ job id (``translate_render_job_id``) so repeated
    export requests while a render is queued/running don't pile up duplicate
    jobs — RQ rejects a second enqueue with the same id.
    """
    rq_id = translate_render_job_id(manual_id, lang)
    q = get_queue()
    existing = q.fetch_job(rq_id)
    if existing is not None and existing.get_status(refresh=True) in (
        "queued", "started", "deferred", "scheduled",
    ):
        return existing.id
    rq_job = q.enqueue(
        TRANSLATE_RENDER_TASK,
        str(manual_id), lang,
        job_id=rq_id,
        job_timeout="30m",
        result_ttl=3600,
    )
    return rq_job.id


def enqueue_document_import(job_id: str) -> str:
    """文書（PDF・Word・Excel・PowerPoint）からマニュアルを作る worker の仕事を積む。"""
    rq_job = get_queue().enqueue(
        DOC_IMPORT_TASK,
        str(job_id),
        job_id=str(job_id),
        job_timeout="1h",
        result_ttl=86400,
    )
    return rq_job.id
