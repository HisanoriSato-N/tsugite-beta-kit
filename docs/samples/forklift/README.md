# サンプル成果物 — フォークリフトによるパレット運搬作業

`worker/examples/demo_e2e.py` を実行して生成した、現場作業（fieldwork）マニュアルの実サンプルです。

## プレビュー

![1ページ目](preview_page1.png)

- `フォークリフトによるパレット運搬作業_完全図解マニュアル_v1.0_2026-06-27.pdf` — PDF版（5ページ）
- `manual.html` — スタンドアロンHTML（注釈画像を data URI で内包）
- `manual.md` — Markdown版
- `steps/step1〜5.png` — 番号マーカー注釈付きスクリーンショット（step4 は危険オーバーレイ入り）

## このサンプルで「実際に動いた」工程

以下は**本物のパイプラインモジュールを実行**して生成しています（モックではありません）:

| 工程 | 使用モジュール | 内容 |
|---|---|---|
| フレーム抽出 | `logimanual/stages/keyframes.py` | ffmpeg でシーンごとに ±0.5秒スキャン |
| 最鮮明フレーム選択 | 同上 `extract_sharpest_at` | OpenCV Laplacian 分散で最鮮明フレームを選択 |
| 番号マーカー注釈 | `logimanual/stages/annotate.py` | Pillow で赤丸＋白数字、危険箇所に黄黒斜線 |
| Markdown/HTML 生成 | `logimanual/render/render.py` | Jinja2 テンプレート |
| PDF 生成 | 同上 `render_pdf` | WeasyPrint（A4・日本語フォント埋め込み） |

## このサンプルで「代替（fixture）にした」工程

実行環境に外部サービスが無いため、以下は**手書きの fixture** で代用しています（明示）:

- **文字起こし（transcribe / faster-whisper）** — 未実行。
- **構成生成（structure / Anthropic LLM）** — `ANTHROPIC_API_KEY` 不在のため、LLM が出力するはずの
  マニュアル構造（セクション・ステップ・注釈対象）を `demo_e2e.py:build_manual_fixture` で手書き。
- **入力動画** — お客様提供の実動画（Google Drive）はこの実行環境のネットワークポリシーで取得不可
  （`drive.google.com` への接続が 403 で拒否）のため、ffmpeg で生成した合成動画を入力にしています。

本番（`docker compose up` 環境）では、これらは faster-whisper / Anthropic API / 実アップロード動画で
自動実行されます。

## 再生成方法

```bash
cd worker
pip install -r requirements.txt          # もしくは最小: opencv-python-headless pillow jinja2 weasyprint imageio-ffmpeg
python examples/demo_e2e.py ./sample_run            # 合成動画で実行
python examples/demo_e2e.py ./sample_run --video /path/to/real.mp4   # 実動画で実行
```
