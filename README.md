# TSUGITE（ツギテ）β

> ## β配布キット
> **はじめての方は [`START_HERE.md`](START_HERE.md) をお読みください。**
> Claude Code でこのフォルダを開き「**この TSUGITE（β版）を実装して**」と伝えると、手順書 [`CLAUDE.md`](CLAUDE.md) に沿って起動まで案内します。
> このキットは手元のパソコンだけで動く構成です（クラウド不要・保存先はローカル）。**ログインは要りません。このパソコンの中だけで動きます**（手元モード `TSUGITE_LOCAL_MODE=1`）。同じパソコンを使う人は、誰でも全部のマニュアル・データを見たり直したりできます。AI が作るマニュアルは下書きです。β版のため無保証です。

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
- **OCR ベースの座標確定**: Tesseract でマーカー位置を実在ラベルに合わせる（β配布キットは Tesseract で固定）。
- **視覚検証ループ**: 注釈の位置・被覆・順序を LLM で再検査（最小 2／最大 3 ラウンド）。
- **大容量チャンクアップロード**: init → chunk → complete の 3 段階、メモリに載せずストリーム結合。
- **リアルタイム進捗（SSE）**: ステージ単位の進捗を即時表示、失敗時はポーリングへフォールバック。
- **AI 生成の明示**: 1 ページ目に AI 注意書きボックスを必ず付与。

## プラットフォーム化（v0.2）

現場のための動画マニュアルプラットフォームとして、次を足した。詳しくは `docs/CHAT_EDIT_DESIGN.md`（対話で直す）。

- `/manuals` 一覧と横断検索（手順の説明・注意書き・字幕まで。全角/半角・ひらがな/カタカナの違いを吸収）、フォルダ（現場→工程）・タグ・作業者
- 下書き→確認済み→公開、版の記録と元に戻す、保存後に PDF/MD/HTML を作り直す
- 対話で直す（手順を選んで AI に頼む／手で直す → 差分 → 反映）、作業者ごとの確認チェック、ジョブのやり直し
- AI の費用の見込み（1回・月あたり）は `docs/CHAT_EDIT_DESIGN.md` §5

## v0.3 で変わったこと

- **手元モード（ログインなし）**：`TSUGITE_LOCAL_MODE=1`（このキットの既定）。起動のときに「このパソコン」の会社と人を1つずつ用意し（パスワードは作らない）、全部の操作をその人として扱う。ログイン・会社の登録・メンバーの画面は出さない
  - 安全のため、保存先がクラウド（`STORAGE_BACKEND=s3`・`r2`）、`WEB_BASE_URL`・`CORS_ALLOW_ORIGINS` が localhost・127.0.0.1 以外、公開用のサーバーの環境変数がある、のどれかなら api は起動しない（理由を日本語で出す）
  - api は Host が localhost・127.0.0.1・compose の中の名前（`api`）のときだけ受け、変更の操作はほかのサイトからのもの（Origin）を断る
  - v0.2 のデータ（会社なし・登録した会社のもの）は、起動のときに全部「このパソコン」にまとめる（2社以上でも1つに。教育の名簿の社員番号が重なったら、あとのほうに「-2」）
- **文書からマニュアル**：PDF・Word・Excel・PowerPoint の手順書を取り込み、元の文書と並べて見比べ・直す（`/import`・`/manuals/{id}/source`）
- **AI に質問**：公開したマニュアルの中だけから、出典つきで答える。見当たらないときは「見当たりません」
- **翻訳は日本語＋20言語**（v0.2 は 9 言語）、読み上げ、**この端末に保存**（オフライン）、**検索の記録**（`/insights`）
- 作業単価・需要予測・教育（受講管理）のデータを会社ごとに分けた（手元モードでは「このパソコン」の1つだけ）
- 機能の比べ（v0.2・v0.3・元の開発版）：入口（API）・画面・worker の処理・言語・テンプレートを機械的に比べ、元の開発版から抜けたものが無いことを確かめてある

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
- **worker**: FFmpeg / faster-whisper / claude-opus-5-6 / Tesseract / Pillow / WeasyPrint を駆動する 8 ステージパイプライン。文書（PDF・Word・Excel・PowerPoint）の取り込みも行う。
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
├── docs/         ARCHITECTURE.md / PIPELINE.md / CONVENTIONS.md / CHAT_EDIT_DESIGN.md
├── scripts/      check.sh / setup_env.sh / run_sample.sh
├── sample/       見本動画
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

- 画面: http://localhost:3000 ／ API: http://localhost:8000/healthz（どちらもこのパソコンの中だけで開く。ログインは無い）
- 必須の鍵は `ANTHROPIC_API_KEY` だけ。`GOOGLE_MAPS_API_KEY`（配送ルート）と `GEMINI_API_KEY`（下書きを Gemini にして費用を下げる）は任意。保存先はローカル（S3/R2 は使わない）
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
cd web && npm install && npm test && npm run lint && npm run typecheck && npm run build
```

- コードの説明に `docs/TEST_PLAN.md` などが出てくるが、それは元の開発の文書で、このキットには入っていない（動きには関係ない）。
- 手元モードの試験は `api/tests/test_local_mode.py` と `web/tests/local_mode.test.mjs`。

## 成果物の形式

`outputs/{manual_id}/` 配下に生成される。

- **PDF**: `<作業名>_完全図解マニュアル_v1.0_<日付>.pdf`（A4・日本語フォント埋め込み・ページ番号）
- **Markdown**: `manual.md`
- **HTML**: `manual.html`（スタンドアロン、AI 注意書き・操作ボックス・⚠危険・用語集を含む）
- **注釈画像**: `frames/{job_id}/raw|annotated/{step_id}.png`
- **視覚検証ログ**: `verification_log.txt`（各ステップの判定結果 JSON）

ダウンロードは `GET /api/manuals/{id}/export?format=pdf|md|html`。

## ライセンス

[`LICENSE`](LICENSE)（TSUGITE β版 利用許諾）。自社の業務では無償で使い、改変できます。第三者への再配布・販売・貸与と、これを使ったサービスの提供はできません。他社の部品は [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md)。
