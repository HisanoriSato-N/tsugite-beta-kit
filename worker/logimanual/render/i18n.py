"""Static UI labels for PDF/HTML/MD rendering, per language.

The Japanese defaults (``LABELS_JA``) are the single source of truth for the
render templates — the ja render output is unchanged because ja passes these
exact strings. For translated exports, the API translates this same label set
(via the translation artifact's ``labels`` block) and the worker overlays the
translated strings on top of the ja defaults, so any label the translation
omits falls back to Japanese rather than rendering blank.

``model`` and ``rate`` are format placeholders filled at render time.
"""
from __future__ import annotations

from typing import Dict

# NOTE: keys here must stay in sync with the template references (L.<key>) and
# with the API's LABEL_SOURCE_JA (used to request the translation). A missing
# key degrades to the ja default — never a blank.
LABELS_JA: Dict[str, str] = {
    "meta_docnum": "文書番号",
    "meta_version": "版",
    "meta_created": "作成日",
    "qr_caption": "📱 スマホでウェブ版を開く",
    "qr_note": "（QRコードはPDF/ウェブ版に表示されます）",
    "disclaimer_title": "⚠️ AI生成に関する注意",
    "disclaimer_body": (
        "本マニュアルはAI（{model}）が作業動画から自動生成したものです。"
        "内容には誤りが含まれる可能性があります。実際の運用前に、必ず有識者による"
        "内容確認・修正を行ってください。安全に関わる手順は特に入念にご確認ください。"
    ),
    "ai_note_legend": (
        "〔AI補足〕の印は、動画では触れていない、AIが足した一般的な内容です。"
        "自社の決まりに合うか確かめてください。"
    ),
    # 抜けの知らせは日本語の書き出しだけに出す（API の翻訳する見出しには入れていない）
    "gaps_title": "確認してください：抜けているかもしれない工程",
    "gaps_note": (
        "AIが前後の場面から気づいた点です。動画に写っていない作業は手順に入れていません。"
        "必要な工程なら、手順の説明に書き足すか、動画を撮り直してください。"
    ),
    "gaps_safety": "安全・品質に関わる",
    "gaps_after": "手順{no}のあと",
    "gaps_first": "最初の手順の前",
    "gaps_unknown": "場所は不明",
    "critical_prefix": "★急所★",
    "critical_tag": "★急所",
    "op_label": "操作:",
    "danger_label": "⚠危険",
    "video_text": "動画の該当箇所",
    "analysis_title": "作業時間・コスト分析",
    "analysis_note": (
        "動画から実測した1個（1サイクル）あたりの作業時間です。"
        "人件費は時給{rate}円で試算（ウェブ版では時給を変更して再計算できます）。"
    ),
    "th_step": "手順",
    "th_time": "実測時間",
    "th_share": "構成比",
    "th_cost": "人件費目安",
    "longest_tag": "🔴最長",
    "unit_sec": "秒",
    "approx": "約",
    "unit_yen": "円",
    "total_row": "合計（1個あたり）",
    "improve_title": "AIによる改善提案",
    "speed_title": "⚡ 時短の提案（ECRS）",
    "quality_title": "🎯 品質アップの提案",
    "suggestion": "提案",
    "save_arrow": "▲約",
    "target_step": "対象手順",
    "whole": "全体",
    "category": "分類",
    "difficulty": "難易度",
    "reason": "理由",
    "caution": "注意",
    "effect": "期待効果",
    "total_apply": "時短提案の全適用時",
    "per_unit": "／個",
    "reduction_suffix": "／個の削減",
    "analysis_disclaimer": (
        "※ 提案はAIによる自動生成です。安全・品質への影響を"
        "現場責任者が確認したうえで採用してください。"
    ),
    "glossary_title": "用語集",
}


def labels_for(translated: Dict[str, str] | None) -> Dict[str, str]:
    """Merge a translated label dict over the ja defaults (missing → ja)."""
    out = dict(LABELS_JA)
    if isinstance(translated, dict):
        for k, v in translated.items():
            if k in out and isinstance(v, str) and v.strip():
                out[k] = v
    return out
