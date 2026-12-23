# TSUGITE（ツギテ）β

> ## β配布キット
> **はじめての方は [`START_HERE.md`](START_HERE.md) をお読みください。**
> Claude Code でこのフォルダを開き「**この TSUGITE（β版）を実装して**」と伝えると、手順書 [`CLAUDE.md`](CLAUDE.md) に沿って起動まで案内します。
> このキットは手元のパソコンだけで動く構成です（クラウド不要・保存先はローカル）。AI が作るマニュアルは下書きです。β版のため無保証です。

> 匠の技を、次の継ぎ手へ。

**動画を入れるだけで、技術伝承から作業単価の計算・作業能率の改善までが詰まった、現場のための動画マニュアルプラットフォーム。**
（旧名 LogiManual。API の道のり・DB・Python パッケージ名 `logimanual` などの内部の名前は互換のため変えていない）

作業動画をアップロードするだけで、図解付きの作業マニュアルを一発生成する Web システム。

数 GB の現場動画から、番号マーカー注釈付きの「完全図解マニュアル」を **Web / PDF / Markdown / HTML** で自動生成する。安全第一の物流フォーマット（安全上の注意を先頭に、急所・⚠危険ボックス・用語集）に沿って出力する。

---

## 何ができるか

1. フォークリフト荷役・梱包・検品・ピッキング等の **作業動画をアップロード**（最大 8 GiB、チャンク分割で安定送信）。
2. パイプラインが自動で **コマ抽出 → 文字起こし → 手順の構成生成 → 注釈描画 → 視覚検証 → マニュアル生成** を実行。
3. **番号マーカー注釈（赤丸＋白数字）** 付きのマニュアルが完成。Web で閲覧・編集し、PDF/MD/HTML でダウンロード。

## 主要機能

- **動画 → 図解マニュアル一発生成**: アップロードから成果物まで全自動。
- **物流特化の構成**: 現場作業は安全セクションを必ず先頭に。急所（★）・⚠危険ボックス・物流用語集を自動付与。
- **番号マーカー注釈 v4.1**: 赤枠を廃止し、対象物の脇に赤丸 36px＋白抜き数字 22pt。本文の「❶ …」と 1:1 対応。
- **OCR ベースの座標確定**: PaddleOCR（フォールバック Tesseract）でマーカー位置を実在ラベルに合わせる。
- **視覚検証ループ**: 注釈の位置・被覆・順序を LLM で再検査（最小 2／最大 3 ラウンド）。
- **大容量チャンクアップロード**: init → chunk → complete の 3 段階、メモリに載せずストリーム結合。
- **リアルタイム進捗（SSE）**: ステージ単位の進捗を即時表示、失敗時はポーリングへフォールバック。
- **AI 生成の明示**: 1 ページ目に AI 注意書きボックスを必ず付与。

## プラットフォーム化（v0.2）

現場のための動画マニュアルプラットフォームとして、次を足した。詳しくは `docs/CHAT_EDIT_DESIGN.md`（対話で直す）。

- `/manuals` 一覧と横断検索（手順の説明・注意書き・字幕まで。全角/半角・ひらがな/カタカナの違いを吸収）、フォルダ（現場→工程）・タグ・作業者
- ログイン・会社ごとの分離・役割（管理者／作る人／確認する人／見る人）、下書き→確認済み→公開、版の記録と元に戻す、保存後に PDF/MD/HTML を作り直す
- 対話で直す（手順を選んで AI に頼む／手で直す → 差分 → 反映）、作業者ごとの確認チェック、ジョブのやり直し
- 既存の共有 URL・手順別 QR はログインなしで今までどおり開く
- AI の費用の見込み（1回・月あたり）は `docs/CHAT_EDIT_DESIGN.md` §5

## アーキテクチャ要約

```mermaid
flowchart LR
  WEB[web / Next.js 14] -- "アップロード / REST / SSE" --> API[api / FastAPI :8000]
  API -- "enqueue (string)" --> REDIS[(Redis + RQ)]
  REDIS --> WORKER[worker / 8 ステージ pipeline]
  WORKER --> DB[(PostgreSQL 16)]
  WORKER --> STORE[(Storage: local / S3)]
  API --> DB
  API --> STORE
  WORKER -. "prompts / templates" .-> DOMAIN[[domain pack]]
```

- **web**: アップロード UI・進捗・閲覧・編集・エクスポート。
- **api**: アップロード受付／ジョブ作成／SSE 進捗／マニュアル取得・編集・エクスポート。worker を import せず RQ にジョブ名文字列でエンキュー。
- **worker**: FFmpeg / faster-whisper / claude-opus-4-8 / PaddleOCR / Pillow / WeasyPrint を駆動する 8 ステージパイプライン。
- **db / redis / storage**: 状態・キュー・成果物。

詳細は `docs/ARCHITECTURE.md`、実例の流れは `docs/PIPELINE.md`、結合契約は `docs/CONVENTIONS.md` を参照。

## ディレクトリ構成

```
tsugite-beta-kit/
├── api/          FastAPI（routers / db / storage / queue / schemas）
├── worker/       Python パイプライン（logimanual/stages, render, pipeline.py）
├── web/          Next.js 14（app, components, lib）
├── domain/       物流ドメインパック（prompts / templates / safety / glossary / loader.py）
├── db/           schema.sql（正本スキーマ）
├── docs/         ARCHITECTURE.md / PIPELINE.md / CONVENTIONS.md
├── docker-compose.yml
└── .env.example
```

## クイックスタート

```bash
bash scripts/check.sh              # 前提の確認
bash scripts/setup_env.sh          # .env を作り、Anthropic の API キーを入れる（画面に表示しない）
docker compose up -d --build       # 起動（初回 10〜20 分）
bash scripts/check.sh --after      # 起動の確認
bash scripts/run_sample.sh         # 見本動画からマニュアルを1本作る
```

- 画面: http://localhost:3000 ／ API: http://localhost:8000/healthz（どちらもこのパソコンの中だけで開く）
- 必須の鍵は `ANTHROPIC_API_KEY` だけ。`GOOGLE_MAPS_API_KEY`（配送ルート）は任意。保存先はローカル（S3/R2 は使わない）
- 物流改善メニューを隠す: `.env` の `SHOW_OPS_MENU=0` → `docker compose up -d --build web`

## 物流特化テンプレート一覧（8 種）

`domain/templates/*.yaml`。作業種別は文字起こし／OCR テキストからキーワード加重スコアで自動判定する（`domain/loader.py:detect_task_type`）。

| key | 作業 | 既定タイプ |
|---|---|---|
| `receiving_inspection` | 入荷・検品 | fieldwork |
| `picking` | ピッキング | fieldwork |
| `packing` | 梱包 | fieldwork |
| `shipping_loading` | 出荷・積込 | fieldwork |
| `forklift` | フォークリフト荷役 | fieldwork |
| `stocktaking` | 棚卸 | fieldwork |
| `labeling` | ラベリング | fieldwork |
| `hazmat` | 危険物取扱 | fieldwork |

## 開発

各サービスのテストは以下で実行する。

```bash
# API（FastAPI / pytest）
cd api && pip install -r requirements.txt && pytest

# Worker（パイプライン純粋ヘルパのユニットテスト）
cd worker && pip install -r requirements.txt && pytest

# Web（Next.js）
cd web && npm install && npm run lint && npm run build
```

## 成果物の形式

`outputs/{manual_id}/` 配下に生成される。

- **PDF**: `<作業名>_完全図解マニュアル_v1.0_<日付>.pdf`（A4・日本語フォント埋め込み・ページ番号）
- **Markdown**: `manual.md`
- **HTML**: `manual.html`（スタンドアロン、AI 注意書き・操作ボックス・⚠危険・用語集を含む）
- **注釈画像**: `frames/{job_id}/raw|annotated/{step_id}.png`
- **視覚検証ログ**: `verification_log.txt`（各ステップの判定結果 JSON）

ダウンロードは `GET /api/manuals/{id}/export?format=pdf|md|html`。

## ライセンス

未定（案は [`LICENSE_DRAFT.md`](LICENSE_DRAFT.md)）。
