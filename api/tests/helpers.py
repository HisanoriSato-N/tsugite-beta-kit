"""テストで共有する組み立てヘルパー（W11 で test_api.py から移した）。

親行（Video→Job→Manual、Center）を必ず先に作り、FK を有効にした SQLite でも
孤児行にならない形でデータを用意する。
"""
from __future__ import annotations


def _make_manual_with_video(client, *, storage_key="videos/v1/source.mp4",
                            filename="work.mp4", duration_sec=12.5,
                            width=1920, height=1080):
    """Create Video -> Job -> Manual rows; return (manual_id, video_id)."""
    from app.db import Job, Manual, Video

    with client.SessionLocal() as db:
        video = Video(
            filename=filename,
            storage_key=storage_key,
            duration_sec=duration_sec,
            width=width,
            height=height,
            status="uploaded",
        )
        db.add(video)
        db.flush()
        job = Job(video_id=video.id, status="done", progress_pct=100)
        db.add(job)
        db.flush()
        manual = Manual(job_id=job.id, title="作業マニュアル")
        db.add(manual)
        db.flush()
        manual_id = manual.id
        video_id = video.id
        db.commit()
    return manual_id, video_id


def _make_manual_with_timed_steps(client, *, duration_sec=30.0):
    """Manual with 3 timestamped steps over a video of ``duration_sec``."""
    from app.db import Job, Manual, ManualSection, ManualStep, Video

    with client.SessionLocal() as db:
        video = Video(
            filename="t.mp4", storage_key="videos/vA/source.mp4",
            duration_sec=duration_sec, status="uploaded",
        )
        db.add(video)
        db.flush()
        job = Job(video_id=video.id, status="done", progress_pct=100)
        db.add(job)
        db.flush()
        manual = Manual(job_id=job.id, title="包装作業")
        db.add(manual)
        db.flush()
        section = ManualSection(manual_id=manual.id, order_idx=0, kind="steps", title="手順")
        db.add(section)
        db.flush()
        for i, (no, title, ts, crit) in enumerate(
            [("1", "置く", 1.0, False), ("2", "留める", 10.0, True), ("3", "折る", 15.0, False)]
        ):
            db.add(ManualStep(
                section_id=section.id, order_idx=i, step_no=no, title=title,
                description_md=f"{title}説明", timestamp_sec=ts, is_critical=crit,
            ))
        db.flush()
        manual_id = manual.id
        db.commit()
    return manual_id


def _make_center(client, *, name="新越谷DC", rate=1200):
    r = client.post("/api/ops/centers", json={"name": name, "hourly_rate_jpy": rate})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _import_wms_sample(client, cid):
    csv = (
        "伝票番号,出荷日,商品コード,商品名,数量,荷姿,備考\n"
        "D001,20260716,J1,お茶,10,ケース,\n"
        "D001,20260716,J2,水,24,バラ,\n"
        "D002,20260716,J1,お茶,2,パレット,\n"
    ).encode("utf-8")
    r = client.post(f"/api/ops/centers/{cid}/wms-imports",
                    files={"file": ("s.csv", csv, "text/csv")})
    assert r.status_code == 201, r.text


# W3 受講管理: 5問のクイズ（正解はすべて 0 番目の選択肢）。
QUIZ_5 = [
    {"question": f"確認{i + 1}", "choices": ["正しい", "違う", "わからない"],
     "answer_index": 0, "explanation": f"解説{i + 1}"}
    for i in range(5)
]


def _put_quiz(client, manual_id, questions=None):
    """マニュアルの quiz.json をストレージに置く（パイプラインが作るものと同じ形）。"""
    import json as _json

    from app import storage as storage_mod
    from app.storage import output_quiz_key

    payload = {"questions": QUIZ_5 if questions is None else questions}
    storage_mod.get_storage().save_bytes(
        output_quiz_key(str(manual_id)), _json.dumps(payload, ensure_ascii=False).encode("utf-8")
    )
