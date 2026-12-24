"""RQ のジョブ id に「:」を入れない（作り直し・翻訳版の書き出しが黙って捨てられていた不具合の再発防止）。

RQ 2.0 は worker がジョブを取り出すとき ``rq.job.parse_job_id`` で id を読み、
「:」より後ろを捨てる。``rr:{manual}`` だと「rr」というジョブを探して見つからず、
保存のあとの PDF・MD・HTML の作り直しも、翻訳版の書き出しも、実行されずに消えていた。
"""
import uuid

from rq.job import parse_job_id

from app import platform_core as pc
from app import queue as queue_mod
from app.languages import LANGUAGES


class _FakeQueue:
    def __init__(self):
        self.enqueued = []

    def fetch_job(self, job_id):
        assert parse_job_id(job_id) == job_id, f"RQ が読み違える id: {job_id}"
        return None

    def enqueue(self, func, *args, job_id=None, **kwargs):
        self.enqueued.append((func, args, job_id))

        class _J:
            id = job_id

        return _J()


def test_rerender_job_id_survives_rq_parse():
    mid = uuid.uuid4()
    rid = pc.rerender_job_id(mid)
    assert ":" not in rid
    assert parse_job_id(rid) == rid
    assert str(mid) in rid


def test_translate_render_job_id_survives_rq_parse_for_every_language():
    mid = uuid.uuid4()
    ids = set()
    for lang in LANGUAGES:
        tid = queue_mod.translate_render_job_id(str(mid), lang)
        assert ":" not in tid, tid
        assert parse_job_id(tid) == tid, tid
        ids.add(tid)
    assert len(ids) == len(LANGUAGES)  # 言語ごとに別のジョブ（zh と zh-tw も重ならない）


def test_enqueue_rerender_uses_readable_id(monkeypatch):
    fq = _FakeQueue()
    monkeypatch.setattr(queue_mod, "get_queue", lambda: fq)
    mid = uuid.uuid4()
    assert pc.enqueue_rerender(mid) is True
    (func, args, job_id), = fq.enqueued
    assert func == pc.RERENDER_TASK and args == (str(mid),)
    assert parse_job_id(job_id) == job_id


def test_enqueue_translated_render_uses_readable_id(monkeypatch):
    fq = _FakeQueue()
    monkeypatch.setattr(queue_mod, "get_queue", lambda: fq)
    mid = str(uuid.uuid4())
    out = queue_mod.enqueue_translated_render(mid, "zh-tw")
    (func, args, job_id), = fq.enqueued
    assert func == queue_mod.TRANSLATE_RENDER_TASK and args == (mid, "zh-tw")
    assert parse_job_id(job_id) == job_id == out
