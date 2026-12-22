# LogiManual — Worker Service

The worker turns an uploaded work video (up to several GB) into a fully-illustrated
work manual (web + PDF + Markdown) with **numbered circle-marker** annotations
(赤丸36px + 白抜き数字22pt太字 — NOT red bounding boxes), OCR-based coordinates, and a
visual verification loop. Annotation spec follows **v4.1**.

## Pipeline

The API enqueues a job onto the RQ queue `RQ_QUEUE_NAME` (default `logimanual`).
`run_pipeline(job_id)` executes 8 stages and updates
`jobs.status / progress_pct / stage_detail` at each step:

| jobs.status   | Stage | What happens |
|---------------|-------|--------------|
| `queued`      | —     | enqueued by the API |
| `extracting`  | 1     | `ffprobe` → duration/size; scene-cut + grid keyframe candidates; per candidate, scan ±0.5s and keep the **sharpest** frame (Laplacian variance) |
| `transcribing`| 2     | faster-whisper → `[{start,end,text}]` (graceful skip if unavailable) |
| `structuring` | 3     | Anthropic Messages API (`claude-opus-4-8`) consumes transcript + frame thumbnails (base64 image blocks) → manual JSON; auto-detects `screen` vs `fieldwork` |
| `annotating`  | 4–5   | PaddleOCR (→ pytesseract fallback) grounds each `annotation_target` to a bbox; Pillow draws numbered circle markers, danger overlays, PII masks |
| `verifying`   | 6     | vision-LLM re-checks each annotated image (marker ≤30px of target, not covering text, order matches); up to 3 rounds (min 2); appended to `verification_log.txt` |
| `rendering`   | 7–8   | Jinja2 → Markdown + standalone HTML; WeasyPrint → PDF; written to `outputs/{manual_id}/` |
| `done`/`failed`| —    | terminal |

Persisted rows: `manuals`, `manual_sections`, `manual_steps`, `frames`,
`annotations`, `glossary_terms` (schema is owned by `db/schema.sql`; the worker
never issues DDL).

## Storage key layout

```
videos/{video_id}/source.<ext>
frames/{job_id}/raw/{step_id}.png
frames/{job_id}/annotated/{step_id}.png
outputs/{manual_id}/manual.md
outputs/{manual_id}/manual.html
outputs/{manual_id}/<name>_完全図解マニュアル_v1.0_<date>.pdf
outputs/{manual_id}/verification_log.txt
outputs/{manual_id}/annotated/
```

Backends: `local` (under `LOCAL_STORAGE_DIR`) or `s3` (boto3), selected by
`STORAGE_BACKEND`.

## How a job is enqueued

The API enqueues by the dotted path so the worker doesn't need to be imported:

```python
from redis import Redis
from rq import Queue

q = Queue("logimanual", connection=Redis.from_url(REDIS_URL))
q.enqueue("logimanual.tasks.run_pipeline", str(job_id))
```

The worker container runs `rq worker --url $REDIS_URL ${RQ_QUEUE_NAME}`.

## Configuration

Env-driven (`.env`): `DATABASE_URL`, `REDIS_URL`, `RQ_QUEUE_NAME`,
`STORAGE_BACKEND`, `LOCAL_STORAGE_DIR`, `S3_*`, `ANTHROPIC_API_KEY`,
`ANTHROPIC_MODEL` (`claude-opus-4-8`), `WHISPER_MODEL`, `OCR_ENGINE`
(`paddle|tesseract`). See repo-root `.env.example`.

## Build & run

```bash
docker build -t logimanual-worker ./worker     # ffmpeg + tesseract + pango/cairo + opencv libs
docker compose up worker                        # runs the RQ worker
```

## Tests

```bash
cd worker && pytest                              # pure unit tests (no heavy deps)
```

`tests/test_keyframes.py` covers `sharpness` / `pick_sharpest`;
`tests/test_annotate.py` covers `marker_center` geometry (v4.1 placement +
screen-edge fallback). Both guard optional native imports (cv2/PIL).
