# LogiManual API

FastAPI orchestration service for **LogiManual** — the logistics-specialized
system that turns an uploaded work video (up to several GB) into an illustrated
manual. This service handles chunked/resumable upload, job orchestration,
status/progress (SSE), the nested manual read model, step editing, and artifact
export.

It enqueues the worker pipeline by **dotted string name** and never imports
worker code. All route paths, table/column names, env vars, the queue name
(`RQ_QUEUE_NAME=logimanual`) and the storage key layout follow
`docs/CONVENTIONS.md`, `db/schema.sql`, and `.env.example`.

## Layout

```
api/
  app/
    config.py        env-driven settings
    db.py            SQLAlchemy engine/session + ORM (mirrors db/schema.sql)
    storage.py       local + S3 backends, shared key layout, chunk staging
    queue.py         RQ connection + enqueue_pipeline(job_id)
    schemas.py       Pydantic v2 request/response models
    main.py          app factory, CORS, /healthz, local media proxy
    routers/
      uploads.py     chunked/resumable upload
      jobs.py        job create / status / SSE events
      manuals.py     nested read, step PATCH, export
      projects.py    project CRUD
  tests/test_api.py  pytest + TestClient (sqlite in-memory, stubbed queue)
  Dockerfile         python:3.11-slim, uvicorn app.main:app :8000
  requirements.txt
```

## Run

### Docker Compose (recommended — full stack)

From the repo root:

```bash
cp .env.example .env
docker compose up --build
```

The API is then on http://localhost:8000 (docs at `/docs`, health at `/healthz`).
Postgres applies `db/schema.sql` on first init; the API and worker share the
`media` volume mounted at `/storage`.

### Standalone (local dev)

```bash
cd api
python3.11 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export $(grep -v '^#' ../.env | xargs)   # or set DATABASE_URL/REDIS_URL/... yourself
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### Tests

```bash
cd api
pip install -r requirements.txt pytest httpx
python -m pytest tests/ -q
```

Tests use an in-memory SQLite DB (the ORM is cross-dialect via SQLAlchemy
`Uuid`), a temp local storage dir, and a stubbed `enqueue_pipeline`, so neither
Postgres nor Redis is required.

## Routes

| Method | Path | Description |
| ------ | ---- | ----------- |
| GET  | `/healthz` | Liveness probe |
| POST | `/api/uploads/init` | Body `{filename, size_bytes, project_id?}`. Creates a project if none given, creates a `videos` row (`status='uploading'`), returns `{upload_id, video_id}`. Enforces `MAX_UPLOAD_BYTES`. |
| PUT  | `/api/uploads/{upload_id}/chunk?index=` | Raw binary body. Stages chunk part `index` keyed by `upload_id`. |
| POST | `/api/uploads/{upload_id}/complete` | Assembles staged parts into `videos/{video_id}/source.<ext>`, sets `size_bytes` + `status='uploaded'`, returns `{video_id}`. |
| POST | `/api/jobs` | Body `{video_id, youtube_url?, manual_type: auto\|screen\|fieldwork}`. Creates a `jobs` row (`status='queued'`), enqueues the pipeline, returns `{job_id}`. |
| GET  | `/api/jobs/{id}` | Job status: `status`, `progress_pct`, `stage_detail`, `error`. |
| GET  | `/api/jobs/{id}/events` | SSE progress stream (`progress` events on change, `done` at terminal state). |
| GET  | `/api/manuals/{id}` | Full nested JSON: sections → steps → frames → annotations, plus glossary. Frames include resolved `raw_url` / `annotated_url`. |
| PATCH| `/api/manuals/{id}/steps/{step_id}` | Edit `title` / `description_md` / `is_critical` / `order_idx`. |
| GET  | `/api/manuals/{id}/export?format=pdf\|md\|html` | Streams the artifact from `outputs/{manual_id}/` with the correct content-type and download filename. |
| GET  | `/api/projects` | List projects. |
| POST | `/api/projects` | Create a project. |
| GET  | `/api/media/{key}` | Local-backend media proxy (annotated frames, artifacts). Unused for S3 (presigned URLs returned instead). |

## Queue / enqueue mechanism

The API enqueues to the RQ queue named by `RQ_QUEUE_NAME` (`logimanual`) using
the dotted string path **`logimanual.tasks.run_pipeline`** with the job's UUID
as the sole argument (and as the RQ job id for traceability). See
`app/queue.py::enqueue_pipeline`. No worker module is imported.

## Storage key layout

Built centrally in `app/storage.py` so it stays compatible with the worker:

```
videos/{video_id}/source.<ext>
frames/{job_id}/raw/{step_id}.png
frames/{job_id}/annotated/{step_id}.png
outputs/{manual_id}/manual.md
outputs/{manual_id}/manual.html
outputs/{manual_id}/<name>_完全図解マニュアル_<version>_<date>.pdf
outputs/{manual_id}/verification_log.txt
outputs/{manual_id}/annotated/
```
