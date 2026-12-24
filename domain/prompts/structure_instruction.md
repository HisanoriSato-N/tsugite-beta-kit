# 構造化指示（structure_instruction）— LLM 出力の正本

このファイルの JSON スキーマが、`manual_sections` / `manual_steps` / `annotations` /
`glossary_terms` カラムに対応する **正本（source of truth）** である。
LLM はこのスキーマに **厳密準拠した JSON のみ** を出力する。

## 指示

1. 入力（書き起こし・OCR テキスト・キーフレーム情報・選定済みテンプレート）を読み、
   選定された `manual_type`（screen / fieldwork）の **固定セクション構成** に従ってマニュアルを構造化する。
   - screen: 7 セクション（overview / environment / keypoints / steps / troubleshooting … の所定順）。
   - fieldwork: 10 セクション（safety を先頭、glossary を末尾、安全第一の所定順）。
2. 各ステップは番号マーカー（❶❷❸…）で対象物を指す。ステップ文は
   `❶ [位置/場所]の『[対象物名]』を[操作]します` の定型に従う。
3. 各ステップ末尾に操作ボックス `op_box_md`（`操作: ❶… → ❷…`）を付ける。
4. 危険を伴うステップは `is_critical` を `true` とし、`safety_warning`（`⚠ 危険: …`）を付ける。
5. 注釈対象 `annotation_targets` は、OCR/フレームで特定できる **実在のラベル/物体** のみを列挙する。
   - `kind`: `marker`（番号マーカー）/ `danger`（危険オーバーレイ）/ `mask`（秘匿マスク）。
   - 座標は出力しない。座標は後段の OCR マッチングと可視検証ループ（visual verification loop）で確定する。
6. 用語集 `glossary` には本文で用いた物流用語を 5 件以上収録する。
7. **スキーマ外のキーを追加しない。** 値は日本語。Markdown は `*_md` 文字列内のみ。
8. 出力は **JSON オブジェクト 1 個のみ**。前後に説明文・コードフェンス・注釈を付けない。

## STRICT JSON OUTPUT SCHEMA

```json
{
  "manual_type": "screen | fieldwork",
  "title": "string  — マニュアル表題（作業名を含む）",
  "doc_number": "string | null  — 文書番号（例: LM-FW-PICK-001、無ければ null）",
  "sections": [
    {
      "order_idx": 0,
      "kind": "safety | overview | tools | environment | keypoints | steps | ng | quality | troubleshooting | glossary",
      "title": "string  — セクション見出し（日本語）",
      "body_md": "string  — セクション本文（Markdown 可、ステップを持つ steps では導入文のみで可）",
      "steps": [
        {
          "step_no": "string  — \"1\" / \"準備\" / \"7-10\" など。表示順は配列順",
          "title": "string  — \"❶ 検品台の『ピッキングリスト』を確認します\" のような定型見出し",
          "description_md": "string  — 補足説明（Markdown 可）",
          "timestamp_sec": 12.5,
          "is_critical": false,
          "safety_warning": "string | null  — \"⚠ 危険: …\"。危険が無ければ null",
          "safety_basis": "speech | screen | general | null  — safety_warning の根拠。動画に無い一般的な注意は general",
          "op_box_md": "string | null  — \"操作: ❶… → ❷…\"",
          "annotation_targets": [
            {
              "marker_no": 1,
              "target_label": "string  — OCR/物体で特定できる実在の語。例: 『入荷登録』『フォークの爪』",
              "kind": "marker | danger | mask"
            }
          ],
          "annotations": [
            { "type": "step_number", "number": "1", "position": "top_left" },
            { "type": "callout", "text": "★急所★ 確定ボタンを押す", "position": "top_right" },
            { "type": "arrow", "direction": "down", "position": "center", "color": [220, 30, 30] }
          ]
        }
      ]
    }
  ],
  "glossary": [
    { "term": "string", "definition": "string" }
  ],
  "missing_steps": [
    { "after_step_no": "string | null", "missing": "string", "why": "string", "is_safety": true }
  ]
}
```

## フィールド対応表（DB マッピング）

| JSON パス | DB カラム |
|---|---|
| `manual_type` | `manuals.manual_type` |
| `title` | `manuals.title` |
| `doc_number` | `manuals.doc_number` |
| `sections[].order_idx` | `manual_sections.order_idx` |
| `sections[].kind` | `manual_sections.kind` |
| `sections[].title` | `manual_sections.title` |
| `sections[].body_md` | `manual_sections.body_md` |
| `sections[].steps[].step_no` | `manual_steps.step_no` |
| `sections[].steps[]` 配列順 | `manual_steps.order_idx` |
| `sections[].steps[].title` | `manual_steps.title` |
| `sections[].steps[].description_md` | `manual_steps.description_md` |
| `sections[].steps[].timestamp_sec` | `manual_steps.timestamp_sec`（フレーム抽出に使用） |
| `sections[].steps[].is_critical` | `manual_steps.is_critical` |
| `sections[].steps[].safety_warning` | `manual_steps.safety_warning` |
| `sections[].steps[].op_box_md` | `manual_steps.op_box_md` |
| `annotation_targets[].marker_no` | `annotations.marker_no` |
| `annotation_targets[].target_label` | `annotations.target_label` |
| `annotation_targets[].kind` | `annotations.kind`（marker / danger / mask） |
| `sections[].steps[].safety_basis` | 保存しない（general なら注意書きに〔AI補足〕を付ける） |
| `missing_steps[]` | 保存しない（`outputs/{manual_id}/gaps.json` に残す） |
| `glossary[].term` / `definition` | `glossary_terms.term` / `definition` |

> `annotations.x / y / bbox_* / source / verified` は LLM では出力しない。
> 後段の OCR マッチング（`source='ocr'`）と可視検証ループが座標を埋め、`verified` を更新する。
> 1 ページ目の AI 生成免責表示はレンダリング側が付与する。

## 意味的注釈（semantic annotations）

各ステップ（`steps[]`）は、ピクセル座標を一切持たない **意味的注釈** 配列 `annotations`
を **任意（optional）** で持てる（`annotation_targets` と併存可）。描画器（レンダラ）が
`position` ラベルからピクセル位置を計算する。

### 要素タイプ

| `type` | 説明 | 主なフィールド |
|---|---|---|
| `step_number` | 赤丸＋白枠＋白数字（手順番号） | `number`, `position`（既定 `top_left`） |
| `callout` | 白背景・赤枠の吹き出し。`★` を含む行は赤、他は濃灰 | `text`, `position` |
| `arrow` | 赤い矢印（対象を指す） | `direction`(`up`/`down`/`right`), `position` |
| `highlight_circle` | 輪郭のみの強調円 | `position`, `color` |
| `label` | 白背景・色枠のラベル文字 | `text`, `position` |

- `color` は任意。`[r, g, b]` の 3 整数（未指定は赤 `[220, 30, 30]`）。
- 各ステップに **必ず `step_number` を 1 つ** 含める（`number`=step_no, `position="top_left"`）。
- 主要な指示を `callout` 1 つで表す。`is_critical` のステップは `text` 先頭に「★急所★」を付ける。
- 操作対象を指す補助として、有用なら `arrow` または `highlight_circle` を付ける。

### `position` 語彙（意味ラベルのみ。ピクセル座標は禁止）

`top_left`, `top_right`, `top_center`, `bottom_left`, `bottom_right`, `bottom_center`,
`center`, `center_left`, `center_right`, `top_left_callout`, `center_top`,
`center_bottom`, `top_center_arrow`

### 設計原則（厳守）

1. **意味的位置のみ** — ピクセル座標のハードコードは禁止。位置は `position` ラベルで表し、
   レンダラが画像サイズから実ピクセル位置を解決する。
2. **ベストシーン選定（必須）** — `timestamp_sec` 付近 ±0.5s を 0.1s 刻みで走査し、
   ラプラシアン分散が最大（最も鮮明）のフレームを採用する。
3. **AI 生成免責表示は表紙に固定** — PDF 1 ページ目の AI 生成免責表示はレンダリング側が付与する。
