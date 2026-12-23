# TSUGITE（ツギテ）— Web フロントエンド

現場のための動画マニュアルプラットフォーム「TSUGITE（ツギテ）」（旧名 LogiManual）の Web frontend。
作業動画（最大数GB）をブラウザからアップロードし、注釈付きスクリーンショット入りの
図解作業マニュアル（Web / PDF / Markdown）を自動生成・閲覧・編集します。

- フレームワーク: Next.js 14（App Router）/ React 18 / TypeScript
- スタイル: TailwindCSS（Noto Sans CJK JP）
- バックエンド API: `NEXT_PUBLIC_API_BASE_URL`（既定 `http://localhost:8000`）

## ページ / コンポーネント構成

```
app/
  layout.tsx                  共通レイアウト（ja, ヘッダーナビ, フッター免責）
  page.tsx                    ランディング（CTA「新規マニュアル作成」/ 機能紹介）
  upload/page.tsx             大容量チャンクアップロード + YouTube URL + 種別選択 → ジョブ作成
  jobs/[id]/page.tsx          ライブ進捗（抽出→文字起こし→構成→注釈→検証→生成）
  manuals/[id]/page.tsx       マニュアル閲覧（表紙 / AI免責 / セクション / 用語集 / エクスポート）
  manuals/[id]/edit/page.tsx  簡易エディタ（タイトル・説明編集、★急所★切替、並び替え、PATCH保存）
components/
  StageStepper.tsx            6ステージのステッパー
  StepCard.tsx                注釈画像 + 手順 + 操作/安全ボックス + 動画リンク
  AnnotatedImage.tsx          注釈付き画像（焼込み画像 or CSSオーバーレイ）
  DisclaimerBox.tsx           AI生成免責ボックス
  ExportBar.tsx               PDF / MD / HTML エクスポート + 編集リンク
  UploadDropzone.tsx          ドラッグ＆ドロップ動画選択
lib/
  api.ts                      型付き API クライアント（チャンクアップロード / SSE購読 / 各エンドポイント）
  types.ts                    マニュアル JSON 等の TS 型（api/app/schemas.py 準拠）
```

## セットアップ

```bash
cd web
cp .env.local.example .env.local   # 必要なら NEXT_PUBLIC_API_BASE_URL を編集
npm install
```

## 開発

```bash
npm run dev        # http://localhost:3000
```

API（`http://localhost:8000`）を起動しておくこと（リポジトリ root の `docker-compose.yml` 参照）。

## 型チェック / Lint / ビルド

```bash
npm run typecheck
npm run lint
npm run build
npm run start      # 本番モードで起動（ポート 3000）
```

## Docker

`output: "standalone"` でビルドし、`node server.js` で起動します。

```bash
docker build -t logimanual-web \
  --build-arg NEXT_PUBLIC_API_BASE_URL=http://localhost:8000 .
docker run -p 3000:3000 logimanual-web
```

リポジトリ root の `docker-compose.yml` 経由でも起動可能です。

## API 連携メモ

- アップロードは `POST /api/uploads/init` → 8 MiB チャンクを `PUT /api/uploads/{id}/chunk?index=` →
  `POST /api/uploads/{id}/complete` の3段階。`UPLOAD_CHUNK_BYTES` は `lib/api.ts` で定義。
- 進捗は `GET /api/jobs/{id}/events`（SSE）を購読。失敗時は `GET /api/jobs/{id}` ポーリングへ自動フォールバック。
- マニュアル取得 `GET /api/manuals/{id}`、ステップ編集 `PATCH /api/manuals/{id}/steps/{stepId}`、
  エクスポート `GET /api/manuals/{id}/export?format=pdf|md|html`。
- 詳細な契約は `../docs/CONVENTIONS.md` を参照。
```
