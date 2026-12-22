# LogiManual — 物流ドメインパック（domain/）

作業動画を視覚化マニュアル化する LogiManual の **物流業界特化パック**。
worker の構造化ステージ（`worker/logimanual/stages/structure.py`）が
`from domain.loader import ...` で読み込み、LLM（`claude-opus-4-8`）の
プロンプト・テンプレート・安全/用語データを供給する。

注釈方式は **番号マーカー（❶❷❸ の丸数字）**。赤枠は使わない。
座標は OCR ベースで後段が決定し、可視検証ループ（visual verification loop）で検証する。
成果物 1 ページ目の AI 生成免責表示はレンダリング側が付与する。

## ディレクトリ構成

```
domain/
├── __init__.py              # loader の薄い再エクスポート
├── loader.py                # importable ヘルパー（下記）
├── requirements.txt         # PyYAML
├── prompts/
│   ├── system.md                  # システムロール + 種別/テンプレ自動判定ロジック
│   ├── screen_recording.md        # SCREEN（7セクション）物流特化プロンプト
│   ├── fieldwork.md               # FIELDWORK（10セクション・安全優先）物流特化プロンプト
│   └── structure_instruction.md   # 厳密 JSON 出力スキーマ（DB マッピングの正本）
├── templates/               # タスク別スケルトン（8種, 検出キーワード/既定安全注意/典型ステップ）
│   ├── receiving_inspection.yaml  # 入庫検品
│   ├── picking.yaml               # ピッキング
│   ├── packing.yaml               # 梱包包装
│   ├── shipping_loading.yaml      # 出庫積込
│   ├── forklift.yaml              # フォークリフト
│   ├── stocktaking.yaml          # 棚卸
│   ├── labeling.yaml             # ラベル伝票
│   └── hazmat.yaml               # 危険物
├── safety/
│   ├── ppe.yaml                  # 保護具カタログ（when-required 付き）
│   └── hazards.yaml              # 危険カタログ（danger-overlay 指針付き）
└── glossary/
    └── logistics_terms.yaml      # 物流用語（25 件超）
```

## パイプライン上の位置づけ

```
extracting → transcribing → [structuring] → annotating → verifying → rendering
                                  ▲
                                  └── domain パックがここで効く
```

`structure.py`（structuring ステージ）の使い方の想定:

1. `manual_type` が API から `auto` で来た場合、`detect_manual_type(transcript)` で
   SCREEN / FIELDWORK を判定（明示指定時はそれを使用）。
2. `detect_task_type(transcript)` で 8 タスクの中から最適テンプレートを選定。
3. LLM 呼び出しの system に `get_system_prompt()`、
   user に `load_prompt(manual_type)` + `load_template(key)` の骨子
   + `get_structure_instruction()`（JSON スキーマ）+ 書き起こし/OCR を渡す。
4. 安全/用語の補強に `load_ppe()` / `load_hazards()` / `load_glossary()` を併用。
5. LLM は `structure_instruction.md` の JSON を返し、worker が
   `manuals / manual_sections / manual_steps / annotations / glossary_terms` に保存。

### 最小利用例

```python
from domain import (
    detect_manual_type, detect_task_type, load_template,
    load_prompt, get_system_prompt, get_structure_instruction,
)

manual_type = requested if requested in ("screen", "fieldwork") else detect_manual_type(text)
task_key = detect_task_type(text)            # 例: "picking" / None
template = load_template(task_key) if task_key else None

system = get_system_prompt()
user = "\n\n".join([
    load_prompt(manual_type),
    get_structure_instruction(),
    transcript_and_ocr_text,
])
```

## 判定ロジック（detection）

### 種別判定 `detect_manual_type(text) -> "screen" | "fieldwork"`
- 物理作業シグナル（危険/挟まれ/フォークリフト/パレット/梱包/危険物 …）が
  1 つでもあれば **fieldwork**（安全側に倒す）。
- 画面操作シグナル（クリック/入力/WMS/ハンディ/端末/画面 …）のみなら **screen**。
- いずれも無ければ既定 **fieldwork**。

### タスク判定 `detect_task_type(text) -> key | None`
- 各テンプレートの `detection.keywords`（word + weight）を本文と突合し、
  一致語の重み合計が最大のテンプレートを採用。
- 同点時は安全要件の高い順（**hazmat > その他 fieldwork > screen**）で決着。
- マッチ無しは `None`（ジェネリックな種別プロンプトにフォールバック）。

## DB マッピングの正本

`prompts/structure_instruction.md` の JSON スキーマが
`manual_sections.kind`（safety/overview/tools/environment/keypoints/steps/ng/quality/troubleshooting/glossary）
ほか各カラムに対応する **正本**。スキーマ変更時は本 README と worker を追従させること。
