# パイプライン実例ウォークスルー

具体例として **「フォークリフトでのパレット運搬作業」を撮影した動画 → 現場作業マニュアル** を取り上げ、8 ステージそれぞれが入力をどう変換し、どの DB 行・ストレージキーを生み、最終マニュアルがどう構成されるかを追う。

- 例の前提: 解像度 1920×1080、約 6 分、ナレーション付き。`video_id = 7c1f...`、生成される `job_id = 9a2b...`、`manual_id = 3e8d...` とする。
- 関連コード: 統括は `worker/logimanual/pipeline.py:run_pipeline`。各ステージは `worker/logimanual/stages/*`、レンダリングは `worker/logimanual/render/`。

---

## 0. 入口

1. web からチャンクアップロード（`web/lib/api.ts:uploadFile`）。完了で `videos` 行が `status='uploaded'`、`storage_key = videos/7c1f.../source.mp4` になる。
2. `POST /api/jobs {video_id, manual_type:"auto"}` → `jobs` 行（`status='queued'`）作成。API が RQ へ `logimanual.tasks.run_pipeline("9a2b...")` をエンキュー（`api/app/queue.py`）。
3. worker が dequeue し `run_pipeline` 開始。

---

## ステージ 1 — probe / keyframes（status: `extracting`）

**入力**: `videos/7c1f.../source.mp4`（ストレージから `/storage/...` のローカルパスへ解決）。

- `stages/probe.py` が FFprobe で尺・解像度・fps を取得 → `videos` 行を更新（`duration_sec≈372.0`, `width=1920`, `height=1080`, `fps=29.97`）。
- `stages/keyframes.py` が FFmpeg シーン検出 `select='gt(scene,0.3)'` ＋ 20 秒グリッドで候補タイムスタンプを生成。各候補で **±0.5 秒をコマ走査し最も鮮明な 1 枚**（ラプラシアン分散最大）を採用。近接（0.5 秒未満）フレームは重複排除。

**この時点の成果**: メモリ上に `Keyframe(timestamp_sec, image, sharpness_score)` のリスト（例 14 枚）。DB の `frames` 行はまだ作らない（ステージ 5 でステップに紐づけて作成）。`progress_pct` は 5→20。

---

## ステージ 2 — transcribe（status: `transcribing`）

**入力**: 同じローカル動画。

- faster-whisper（`large-v3`）で日本語の区間付き文字起こし。例:

```
[00:03] 始業前点検表に沿って、各部を点検します。
[00:41] シートベルトを締めて、パレットの正面に正対します。
[01:10] フォークの爪を、差込口へ水平に差し込みます。
[02:05] 荷を低く保ったまま、ゆっくり走行します。
[03:20] 目的の位置で荷を静かに降ろし、爪を抜きます。
```

`progress_pct` 30。文字起こしは結合され `transcript` 文字列になる。

---

## ステージ 3 — structure（status: `structuring`）

> **下書きを作る AI**：`GEMINI_API_KEY` があるときは、構造化・写真の場所決め・理解度テスト・改善提案を Gemini が作る
> （`gemini_client.py:DraftClient`。Claude の SDK と同じ形で呼べる）。そのあと `stages/review.py` で Claude が安全と作り足しを点検し、
> 直す所だけを当てはめる。Gemini が失敗した回は Claude が作る。点検が動かないときは、抜けの知らせの枠に「点検ができていません」と出す。
> キーが無ければ全部 Claude で、点検の段は無い。作った AI の名前は `gaps.json` の `ai_label` に残し、書き出しに出す。

**入力**: 文字起こし＋代表フレーム（base64、最大 20 枚）。

- `stages/structure.py:structure_manual` が **claude-opus-5-6** を呼び、`domain/prompts/structure_instruction.md` のスキーマに沿った構造化 JSON を生成。
- 同じ呼び出しで「抜けていそうな工程」（`missing_steps`）も答えさせ、`outputs/{manual_id}/gaps.json` に残す。動画に無い一般的な注意には〔AI補足〕の印を付ける。
- 文字起こしに「フォークリフト」「フォーク」「爪」等が含まれるため、ドメイン判定は `forklift`（`manual_type=fieldwork`）に寄り、**先頭に安全セクション**を持つ 10 セクション構成になる。

**構成ステージ JSON のサンプル（抜粋）**:

```json
{
  "manual_type": "fieldwork",
  "title": "フォークリフトによるパレット運搬作業 標準手順書",
  "doc_number": "LM-FW-FORK-001",
  "sections": [
    {
      "order_idx": 0,
      "kind": "safety",
      "title": "安全上の注意",
      "body_md": "本作業は有資格者に限る。爪の下・吊り荷の下に人を入れない。走行時は爪を低く保つ。",
      "steps": []
    },
    {
      "order_idx": 5,
      "kind": "steps",
      "title": "詳細手順",
      "body_md": "始業前点検から荷降ろしまでの手順を示す。",
      "steps": [
        {
          "step_no": "3",
          "title": "❸ 差込口正面の『フォークの爪』を水平に差し込みます",
          "description_md": "爪を床と平行にし、パレットの差込口へ奥まで差し込む。",
          "timestamp_sec": 70.0,
          "is_critical": true,
          "safety_warning": "⚠ 危険: 爪と床・荷の間は挟まれ危険。差込時は周囲の人を遠ざける。",
          "op_box_md": "操作: ❶爪を水平に → ❷奥まで差込",
          "annotation_targets": [
            { "marker_no": 1, "target_label": "フォークの爪", "kind": "marker" },
            { "marker_no": 2, "target_label": "差込口", "kind": "marker" }
          ]
        }
      ]
    },
    {
      "order_idx": 9,
      "kind": "glossary",
      "title": "用語集",
      "steps": []
    }
  ],
  "glossary": [
    { "term": "パレット", "definition": "荷を載せて荷役・保管・輸送するための荷役台。" },
    { "term": "マスト", "definition": "フォークを昇降させる支柱部分。" }
  ]
}
```

**生成される DB 行**（`pipeline._run`）:
- `manuals`（`3e8d...`）: title / doc_number / `manual_type='fieldwork'` / `version='v1.0'`。
- `manual_sections` ×10（`order_idx` 順、`kind` 付き）。
- `manual_steps`（各ステップ、`is_critical` / `safety_warning` / `op_box_md` / `timestamp_sec`）。
- `glossary_terms`（用語集）。

> パイプラインは `description_md`／`description`、`op_box_md`／`op_box`、`annotation_targets` の「オブジェクト形式／文字列形式」のいずれにも対応する（ドメインプロンプトとインラインフォールバックの差異吸収）。

`progress_pct` 45。

---

## ステージ 4 & 5 — OCR + annotate（status: `annotating`）

**入力**: 各ステップの `timestamp_sec` に最も近いキーフレーム＋`annotation_targets`。

ステップ「❸ …爪を差し込みます」を例にする（最近傍キーフレーム = 70.0s 付近の鮮明フレーム）。

1. 生フレームを保存: `frames/9a2b.../raw/{step_id}.png`（`storage_key_raw`）。`frames` 行を作成（`timestamp_sec`, `sharpness_score`, `width`, `height`）。
2. PaddleOCR（失敗時 Tesseract `jpn`）でフレーム内テキストを認識。`target_label`「フォークの爪」「差込口」を OCR 結果とファジーマッチ（`stages/ocr.py:match_target`）して bbox を確定。
   - 一致 → `source='ocr'`、確定 bbox。
   - 不一致 → 画面中央へ暫定配置、`source='llm'`。
3. **番号マーカー描画**（`stages/annotate.py:annotate_image`）: 各 `kind='marker'` 対象に **赤丸 36px＋白抜き数字 22pt** を bbox 脇に描画。`safety_warning` があるため上部に **危険オーバーレイ**（黄/黒ハッチ）も重畳。
4. 注釈画像を保存: `frames/9a2b.../annotated/{step_id}.png`（`storage_key_annotated`）。

**生成される DB 行**:
- `frames`（`storage_key_raw`, `storage_key_annotated`）。
- `annotations` ×2（marker_no=1「フォークの爪」, marker_no=2「差込口」、`x/y/bbox_*`, `source`, `kind='marker'`, `verified=false`）。

`progress_pct` 60。

---

## ステージ 6 — verify（status: `verifying`）

**入力**: 注釈付き画像＋期待注釈一覧（marker_no / target_label）。

- 丸・矢印の場所は、描く前に `stages/locate.py:locate` が実際の写真で確かめる。写真は動作の途中（次の手順までの4割の所）で撮り、場面が違えばその手順の時間の中の3枚と、2秒前・5秒前の2枚から選び直し、どれにも写っていなければ丸・矢印を付けず「参考画像」と出す。
- 意味的注釈の無い手順（OCR で場所を探すもの）だけ、`stages/verify.py:verify_frame` が claude-opus-5-6 に注釈画像を渡し、「各マーカーが対象から 30px 以内」「文字を覆っていない」「番号順が手順順」を判定。1回だけ。
- 合格時、その frame の `annotations.verified=true`。
- ログ 1 行（JSON）を `outputs/3e8d.../verification_log.txt` に追記。例:

```json
{"step_no": "3", "passed": true, "issues": [], "rounds": 2}
```

`progress_pct` 80。

---

## ステージ 7 & 8 — render（status: `rendering`）

**入力**: `manuals` 配下のセクション／ステップ／フレーム／用語集（`pipeline._render` が辞書化）。

- `render/manual.md.j2` / `manual.html.j2` を Jinja2 でレンダリング。1 ページ目に **AI 生成注意書きボックス**。
- WeasyPrint で A4 PDF 化（Noto Sans CJK JP 埋め込み、ページ番号付き）。

**生成されるストレージキー**:
```
outputs/3e8d.../manual.md
outputs/3e8d.../manual.html
outputs/3e8d.../フォークリフトによるパレット運搬作業_標準手順書_完全図解マニュアル_v1.0_2026-06-27.pdf
outputs/3e8d.../verification_log.txt
```

`progress_pct` 90 → `done` 100。worker は `manual_id` を返す。

---

## 最終マニュアルの見た目

完成マニュアルは安全第一フォーマットで構成される。

1. **タイトル＋メタ**（文書番号 LM-FW-FORK-001 / 版 v1.0 / 作成日）。
2. **⚠️ AI生成に関する注意ボックス**（claude-opus-5-6 が自動生成、運用前に有識者確認を促す）。
3. **🦺 安全上の注意（最初のセクション）** — 有資格者限定、挟まれ・転倒・落下物への警告、PPE（安全靴・ヘルメット・高視認性ベスト）。
4. **作業概要 / 使用する工具・保護具 / 作業環境 / 重要ポイント（3 つの急所）**。
5. **詳細手順** — 各ステップに **番号マーカー注釈画像**（赤丸＋白数字）、本文「❶ …の『…』を…します」、**操作ボックス**「操作: ❶… → ❷…」、`★急所★` 強調、危険ステップには **⚠危険ボックス**（「爪と床・荷の間は挟まれ危険」等）。
6. **NG集 / 品質確認 / トラブルシューティング**。
7. **用語集** — パレット・マスト・爪・荷役・ネステナー等の物流用語。

成果物 PDF/HTML/MD と注釈画像・`verification_log.txt` が `outputs/{manual_id}/` に揃い、web の `/manuals/{id}` で閲覧、`/api/manuals/{id}/export?format=pdf|md|html` でダウンロードできる。
