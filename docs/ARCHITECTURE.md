# LogiManual アーキテクチャ設計書

物流現場の作業動画（最大数 GB）から、番号マーカー注釈付きの「完全図解マニュアル」（Web / PDF / Markdown / HTML）を自動生成するシステムの設計をまとめる。本書は実装の正本ではなく、実装間の契約（`docs/CONVENTIONS.md`）と各モジュールの責務を俯瞰するためのものである。

---

## 1. システム概要と目的

- **入力**: アップロードされた作業動画（フォークリフト荷役・梱包・検品・ピッキング等）。最大 8 GiB を既定とする（`MAX_UPLOAD_BYTES`）。
- **出力**: 番号マーカー注釈付きの作業マニュアル。
  - Web 閲覧（Next.js）
  - PDF（WeasyPrint、A4・日本語フォント Noto Sans CJK JP 埋め込み）
  - Markdown / HTML
  - 注釈付きフレーム画像一式、視覚検証ログ（`verification_log.txt`）
- **狙い**: 「動画を上げるだけで現場マニュアルが一発生成される」体験。属人化した暗黙知（急所・危険ポイント）を、安全第一の標準フォーマットで形式知化する。

## 2. 物流業界特化の設計思想

汎用マニュアル生成ツールではなく、物流現場に特化している点が中核。

- **安全第一（safety-first）**: 現場作業（fieldwork）マニュアルは必ず先頭に「安全上の注意」セクション (`kind=safety`) を置く。危険を伴うステップには `⚠危険` ボックスを描画する。タイプ自動判定でも物理作業のシグナルがあれば `fieldwork` を優先する（`domain/loader.py` の `detect_manual_type`）。
- **物流ドメインパック** (`/domain`): 8 種の作業テンプレート、PPE（保護具）カタログ、危険源カタログ、物流用語集を YAML で同梱。動画の文字起こし／OCR テキストからキーワード加重スコアで作業種別を自動判定する（`detect_task_type`、同点時は hazmat > fieldwork > screen で安全要求の高い方を選ぶ）。
- **番号マーカー注釈方式 (v4.1)**: 赤枠（バウンディングボックス）を廃止し、対象物の脇に「赤丸＋白抜き数字」を打つ方式。後述。

## 3. 全体アーキテクチャ

```mermaid
flowchart LR
  subgraph Client[ブラウザ]
    WEB[web / Next.js 14<br/>app router]
  end

  subgraph Edge[API 層]
    API[api / FastAPI<br/>:8000]
  end

  subgraph Async[非同期処理]
    REDIS[(Redis + RQ<br/>:6379)]
    WORKER[worker / Python<br/>8 ステージ pipeline]
  end

  subgraph State[状態]
    DB[(PostgreSQL 16<br/>:5432)]
    STORE[(Object Storage<br/>local / S3)]
  end

  DOMAIN[[domain pack<br/>prompts / templates / glossary]]

  WEB -- "チャンクアップロード / REST / SSE" --> API
  API -- "enqueue 'logimanual.tasks.run_pipeline'" --> REDIS
  REDIS -- "dequeue" --> WORKER
  WORKER -- "frames / outputs 書込" --> STORE
  WORKER -- "rows 書込 / status 更新" --> DB
  API -- "read rows / media proxy" --> DB
  API -- "read frames / outputs" --> STORE
  WORKER -. "load_prompt / template" .-> DOMAIN
  API -- "SSE 進捗" --> WEB
```

API は worker のコードを一切 import せず、**RQ にジョブ名文字列でエンキュー**する（疎結合）。worker は DB の `jobs` 行を介して進捗を報告し、API がそれを SSE で web に中継する。

## 4. 各サービスの責務

| サービス | パス | 役割 |
|---|---|---|
| web | `/web` | Next.js 14（App Router）。アップロード UI（チャンク分割）、進捗表示（SSE）、マニュアル閲覧・ステップ編集・エクスポート。API クライアントは `web/lib/api.ts`、型は `web/lib/types.ts`。 |
| api | `/api` | FastAPI。アップロード受付・組立（`api/app/routers/uploads.py`）、ジョブ作成と SSE 進捗（`api/app/routers/jobs.py`）、マニュアル取得・編集・エクスポート（`api/app/routers/manuals.py`）、プロジェクト CRUD。ORM は `api/app/db.py`、ストレージ抽象は `api/app/storage.py`、RQ エンキューは `api/app/queue.py`。 |
| worker | `/worker` | 8 ステージの動画処理パイプライン（`worker/logimanual/pipeline.py`）。FFmpeg / faster-whisper / Anthropic / PaddleOCR / Pillow / WeasyPrint を駆動。RQ タスク入口は `worker/logimanual/tasks.py:run_pipeline`。 |
| db | `/db` | PostgreSQL 16。正本スキーマは `db/schema.sql`（compose で `docker-entrypoint-initdb.d` に投入）。 |
| redis + RQ | (compose `redis`) | ジョブキュー。キュー名は `RQ_QUEUE_NAME=logimanual`。API がエンキュー、worker が `rq worker` で消費。 |
| storage | (compose volume `media`) | オブジェクトストレージ抽象。local（共有ボリューム `/storage`）／S3 互換を `STORAGE_BACKEND` で切替（`api/app/storage.py`・`worker/logimanual/storage.py`）。 |

## 5. 動画処理パイプライン 8 ステージ詳細

`worker/logimanual/pipeline.py:run_pipeline(job_id)` が全体を統括し、各ステージで `jobs.status / progress_pct / stage_detail` を更新する。

`queued → extracting → transcribing → structuring → annotating → verifying → rendering → done | failed`

1. **probe（解析）** — `stages/probe.py`。FFprobe で尺・解像度・fps を取得し `videos` 行へ反映。数 GB 動画はストレージからローカルへ取り出して（S3 の場合は一時ファイル化）FFmpeg に渡す（`pipeline._localize`）。
2. **keyframes（キーフレーム抽出）** — `stages/keyframes.py`。FFmpeg のシーン検出 `select='gt(scene,0.3)'` ＋ グリッドサンプリング（既定 20 秒間隔）で候補タイムスタンプを生成。各候補について **±0.5 秒の範囲をコマ単位で走査し、ラプラシアン分散（鮮明度）が最大のフレームを選択**してモーションブラーを回避（`extract_sharpest_at` / `pick_sharpest`）。
3. **transcribe（文字起こし）** — `stages/transcribe.py`。faster-whisper（`WHISPER_MODEL=large-v3`）で日本語音声を区間付きで文字起こし。失敗してもベストエフォートで継続。
4. **structure（構成生成）** — `stages/structure.py`。**claude-opus-4-8**（`ANTHROPIC_MODEL`）に、代表フレーム画像（base64）＋文字起こしを渡し、マニュアルの構造化 JSON を生成。プロンプトは `domain/prompts/structure_instruction.md`（ドメインパックが import 可能な場合）を使用し、不可時はインライン版にフォールバック。出力は `manuals / manual_sections / manual_steps / glossary_terms` 行へ展開。
5. **OCR + annotate（座標確定＋マーカー描画）** — `stages/ocr.py` + `stages/annotate.py`。各ステップの `annotation_targets` を **PaddleOCR**（`OCR_ENGINE=paddle`、失敗時 Tesseract `jpn`）の認識結果とファジーマッチして bbox（座標）を確定（`source='ocr'`）。一致しなければ画面中央へ LLM 由来の暫定配置（`source='llm'`）。**番号マーカー（赤丸 36px・白抜き数字 22pt 太字）** をフレームに描画（`annotate_image`）。危険ステップには黄/黒ハッチの危険オーバーレイ、PII には黒マスクを重畳。
6. **verify（視覚検証ループ）** — `stages/verify.py`。注釈付き画像を再びビジョン LLM に渡し、「各マーカーが対象から 30px 以内か」「文字を覆っていないか」「番号順が手順順か」を判定。**最小 2 ラウンド・最大 3 ラウンド**（`verify_min_rounds` / `verify_max_rounds`）。合格した注釈は `annotations.verified=true`。結果は `verification_log.txt` に追記。
7. **render: HTML/MD 生成** — `render/render.py` + Jinja2 テンプレート（`render/manual.html.j2` / `manual.md.j2`）。1 ページ目に **AI 生成注意書きボックス**、`safety` セクションの強調、`★急所★`、`⚠危険` ボックス、操作ボックス、用語集を出力。
8. **render: PDF 生成** — 同 `render/render.py`。**WeasyPrint** で HTML を A4 PDF 化（Noto Sans CJK JP 埋め込み、ページ番号付き）。成果物は `outputs/{manual_id}/` 配下へ保存。

> ステージ 1〜2 を `extracting`、5 を `annotating`、6 を `verifying`、7〜8 を `rendering` として `jobs.status` にマッピングしている。

## 6. データモデル

正本は `db/schema.sql`。ORM は `api/app/db.py` と `worker/logimanual/db.py` が 1:1 で写経する。

```mermaid
erDiagram
  projects ||--o{ videos : has
  videos ||--o{ jobs : has
  jobs ||--o{ manuals : produces
  manuals ||--o{ manual_sections : contains
  manuals ||--o{ glossary_terms : contains
  manual_sections ||--o{ manual_steps : contains
  manual_steps ||--o{ frames : has
  frames ||--o{ annotations : has

  videos {
    uuid id PK
    text storage_key "videos/{id}/source.*"
    bigint size_bytes
    double duration_sec
    text status "uploading|uploaded|failed"
  }
  jobs {
    uuid id PK
    int progress_pct
    text status "queued..done|failed"
    text stage_detail
  }
  manuals {
    uuid id PK
    text manual_type "screen|fieldwork"
    text version
  }
  manual_sections {
    uuid id PK
    int order_idx
    text kind "safety|overview|...|glossary"
  }
  manual_steps {
    uuid id PK
    bool is_critical "★急所★"
    text safety_warning "⚠危険"
    text op_box_md "操作: ❶…→❷…"
    double timestamp_sec
  }
  frames {
    uuid id PK
    text storage_key_raw
    text storage_key_annotated
    double sharpness_score
  }
  annotations {
    uuid id PK
    int marker_no
    text target_label
    int x
    int y
    text source "ocr|llm"
    text kind "marker|danger|mask"
    bool verified
  }
```

LLM 出力 JSON とカラムの対応表は `domain/prompts/structure_instruction.md` の「フィールド対応表」が正本。座標（`x/y/bbox_*`）・`source`・`verified` は LLM では出力せず、OCR マッチングと視覚検証ループが後から埋める。

## 7. 番号マーカー注釈方式と v4.1 仕様

仕様定数は `worker/logimanual/stages/annotate.py` に集約。

- **赤丸 (#FF0000) 直径 36px ＋ 白抜き数字 22pt 太字**。マーカー中心は bbox 左上から (-20, -20)、画面端では右上 (+20, -20) にフォールバックし、円全体が画面内に収まるようクランプ（`marker_center`）。
- **赤枠（バウンディングボックス）の廃止理由**: 赤枠は対象そのものを覆って視認性を下げ、複数対象が重なると判別困難になる。番号マーカーなら対象の脇に小さく置け、本文の「❶ …」記述と 1:1 で対応し、印刷でも潰れない。
- **危険オーバーレイ** (`kind=danger`): 黄 (#FFC107) / 黒の斜めハッチ、約 50% アルファ。**PII マスク** (`kind=mask`): #333 矩形＋`[*****]`。
- **AI 注意書きボックス**: レンダリング側（`manual.html.j2` の `.ai-disclaimer`）が 1 ページ目に必ず付与。「本マニュアルは AI（claude-opus-4-8）が自動生成。誤りを含む可能性があり、運用前に有識者の確認・修正を要する」旨を明記。
- **視覚検証ループ (v4.1)**: マーカー位置・被覆・順序を LLM で再検査し、合格を `verified` に記録（第 6 ステージ）。

## 8. 大容量チャンクアップロード設計

数 GB 動画をメモリに載せず扱うための 3 段階フロー（`api/app/routers/uploads.py`・`web/lib/api.ts`）。

1. `POST /api/uploads/init` — `videos` 行を `status='uploading'` で作成。`upload_id = "up_" + video_id.hex` と video_id を返す（別表不要で video_id を内包）。
2. `PUT /api/uploads/{id}/chunk?index=` — 生バイナリ本文のチャンク（既定 8 MiB、`UPLOAD_CHUNK_BYTES`）を `UPLOAD_TMP_DIR/{upload_id}/{index}.part` にステージング。累積サイズが `MAX_UPLOAD_BYTES` を超えたら 413。
3. `POST /api/uploads/{id}/complete` — パートを順序通りストリームで結合し、`videos/{video_id}/source.<ext>` へ保存。`size_bytes` を記録し `status='uploaded'`。

ストリーム結合により全体をメモリに保持しない（`ChunkStaging.iter_parts`）。S3 バックエンドでもチャンクはローカルにステージングしてから結合・アップロードする。

## 9. リアルタイム進捗（SSE）

- worker が各ステージで `jobs.status / progress_pct / stage_detail` を更新。
- `GET /api/jobs/{id}/events`（`sse-starlette`）が当該行を短命セッションでポーリングし、変化時に `progress` イベント、終端状態で `done` イベントを送出。
- web 側 `subscribeJob`（`web/lib/api.ts`）が `EventSource` で購読し、名前付き（`progress`/`done`）・既定（`message`）の両イベントを受信。失敗時は 2.5 秒間隔のポーリングへ自動フォールバック。

## 10. スケーラビリティとコスト試算の考え方

- **水平スケール**: worker はステートレスな RQ コンシューマ。`docker compose up --scale worker=N` で並列化でき、CPU/GPU バウンドな OCR・Whisper・LLM 呼び出しをジョブ単位で分散できる。API はステートレスなのでリバースプロキシ背後で複数レプリカ化可能。
- **ボトルネック**: GPU を要する faster-whisper（large-v3）と LLM 呼び出し。長尺動画はキーフレーム間隔（`grid_timestamps` の `every_sec`）でフレーム数＝LLM/OCR コール数を制御。`structure_manual` は `max_frames`（既定 20）でビジョン入力枚数を上限化。
- **コスト試算の軸**: ①Whisper 計算量 ≒ 動画尺、②LLM コスト ≒ (キーフレーム枚数 × 画像トークン) ＋ 文字起こしトークン ＋ 視覚検証ラウンド数（フレーム数 × 2〜3）。フレーム枚数が構成生成・OCR・検証すべてに効くため、間隔と `max_frames` が主要なコストノブ。

## 11. セキュリティ・PII マスキング

- **PII マスキング**: 注釈 `kind=mask` の対象は黒矩形＋`[*****]`で塗り潰す（氏名・伝票番号・取引先名など）。LLM がマスク対象を指定し、座標を OCR で確定する。
- **ストレージ境界**: local バックエンドはパストラバーサルをガード（`storage._path` がルート外アクセスを拒否）。S3 は presigned URL（既定 1 時間）で配布。
- **CORS**: `CORS_ALLOW_ORIGINS` で許可オリジンを限定。
- **シークレット**: `ANTHROPIC_API_KEY` や S3 資格情報は `.env`／`env_file` 経由。リポジトリには `.env.example` のみ。
- **media プロキシ**: local 配信は `GET /api/media/{key:path}` がストレージ存在チェック後にストリーム配信（`api/app/main.py`）。

## 12. デプロイ（docker compose）

`docker-compose.yml` が db / redis / api / worker / web を定義。

- db: スキーマは `./db/schema.sql` を初期化スクリプトとして投入。`db_data` で永続化。
- api / worker: `media` ボリュームを `/storage` に共有マウントし、フレーム・成果物を相互に読み書き。
- worker: ドメインパックはビルドコンテキスト外（リポジトリ直下 `/domain`）にあるため、`./domain` を `/domain_pack/domain:ro` でマウントし `PYTHONPATH` に追加して `from domain.loader import ...` を解決する。
- 起動: `cp .env.example .env` の後 `docker compose up --build`。web=`:3000`、api=`:8000`。

## 13. 今後の拡張

- **多言語**: `manuals.language` は既に保持。プロンプトとテンプレートを言語別に切替え、PDF フォントを言語に応じて選択。
- **編集 UI**: ステップ編集は `PATCH /api/manuals/{id}/steps/{step_id}` と `web/app/manuals/[id]/edit` で着手済み。注釈位置のドラッグ編集・再レンダリングへ拡張余地。
- **承認フロー**: `manuals` に承認ステータス／レビュアを追加し、AI 注意書きから「承認済み」状態へ遷移させるワークフロー。
- **その他**: YouTube 等の外部動画 URL 取り込み（`jobs` 作成時の `youtube_url` を活用）、作業種別テンプレートの追加。
