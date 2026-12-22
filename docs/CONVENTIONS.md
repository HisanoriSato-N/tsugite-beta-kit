# 統合規約（CONVENTIONS）

worker / api / web / domain が齟齬なく結合するための共有契約。**変更時は全サービスを追従させること。**

## 環境変数
`.env.example` を参照。主要なもの:
`DATABASE_URL`, `REDIS_URL`, `RQ_QUEUE_NAME=logimanual`,
`STORAGE_BACKEND(local|s3)`, `LOCAL_STORAGE_DIR=/storage`, `S3_*`,
`ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL=claude-opus-4-8`,
`WHISPER_MODEL`, `OCR_ENGINE(paddle|tesseract)`,
`MAX_UPLOAD_BYTES`, `UPLOAD_CHUNK_BYTES`,
`API_BASE_URL`, `NEXT_PUBLIC_API_BASE_URL`, `CORS_ALLOW_ORIGINS`.

## ポート
- api: `8000`
- web: `3000`
- db: `5432`
- redis: `6379`

## ストレージ キー レイアウト
```
videos/{video_id}/source.<ext>
frames/{job_id}/raw/{step_id}.png
frames/{job_id}/annotated/{step_id}.png
outputs/{manual_id}/manual.md
outputs/{manual_id}/manual.html
outputs/{manual_id}/<name>_完全図解マニュアル_v1.0_<date>.pdf
outputs/{manual_id}/verification_log.txt
outputs/{manual_id}/annotated/   # 注釈付き画像一式（同梱用コピー）
```

## API ルート（web はこれに依存）
- `POST   /api/uploads/init`                  → `{ upload_id, video_id }`
- `PUT    /api/uploads/{upload_id}/chunk?index=` （バイナリ本文）
- `POST   /api/uploads/{upload_id}/complete`   → `{ video_id }`
- `POST   /api/jobs`  `{ video_id, youtube_url?, manual_type: "auto"|"screen"|"fieldwork" }` → `{ job_id }`
- `GET    /api/jobs/{id}`                      → ジョブ状態
- `GET    /api/jobs/{id}/events`               → SSE 進捗
- `GET    /api/manuals/{id}`                   → セクション/ステップ/フレーム/注釈のネスト JSON
- `PATCH  /api/manuals/{id}/steps/{step_id}`   → ステップ編集
- `GET    /api/manuals/{id}/export?format=pdf|md|html`
- `GET/POST /api/projects`

## キュー
RQ。API が `RQ_QUEUE_NAME` に `logimanual.tasks.run_pipeline(job_id)` を enqueue。
worker が実行し `jobs.status / progress_pct / stage_detail` を更新。

## ジョブ ステージ名（jobs.status）
`queued → extracting → transcribing → structuring → annotating → verifying → rendering → done | failed`

## LLM 出力スキーマ
`domain/prompts/structure_instruction.md` の JSON スキーマが
`manual_sections` / `manual_steps` / `annotations` カラムに対応する正本。
