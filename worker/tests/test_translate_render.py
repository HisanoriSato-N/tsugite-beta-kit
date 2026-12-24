"""Translated export rendering — merge of translation text over DB structure.

Covers:
  - i18n.labels_for: translated labels overlay ja defaults; missing -> ja.
  - build_translated_inputs: sections/steps/glossary translated positionally,
    structural fields (kind/is_critical/timestamp) preserved, ja fallback when
    the translation omits a field.
  - _merge_analysis: numbers preserved, suggestion/step text overlaid.
  - render output is in the target language for both MD and HTML.
"""
from types import SimpleNamespace as NS

from logimanual.render import render as R
from logimanual.render import translate_render as TR
from logimanual.render.i18n import LABELS_JA, labels_for


class _FakeStorage:
    def get_bytes(self, key):
        raise FileNotFoundError

    def url(self, key):
        return key


def _manual():
    step = NS(
        order_idx=0, step_no="1", title="箱を置く", description_md="箱を中央に置きます",
        timestamp_sec=1.0, youtube_url=None, is_critical=True,
        safety_warning="⚠ 手を挟まない", op_box_md="❶広げる → ❷置く", frames=[],
    )
    sec = NS(order_idx=0, kind="steps", title="作業手順", body_md="本文", steps=[step])
    gl = NS(term="急所", definition="重要な作業点")
    return NS(
        title="箱の包装", doc_number="LM-1", manual_type="fieldwork",
        language="ja", version="v1.0", sections=[sec], glossary=[gl],
    )


def _translation():
    return {
        "lang": "en", "title": "Box Packing",
        "sections": [{
            "title": "Work Steps", "body_md": "Body",
            "steps": [{
                "title": "Place the box", "description_md": "Place it in the center.",
                "op_box_md": "❶ spread → ❷ place", "safety_warning": "⚠ Keep hands clear",
            }],
        }],
        "glossary": [{"term": "Key point", "definition": "A critical work point"}],
        "labels": {"op_label": "Operation:", "glossary_title": "Glossary",
                   "critical_prefix": "★KEY★", "meta_version": "Ver."},
    }


# --------------------------------------------------------------------------- #
# labels
# --------------------------------------------------------------------------- #
def test_labels_overlay_and_fallback():
    labels = labels_for({"op_label": "Operation:", "unknown_key": "x", "blank": ""})
    assert labels["op_label"] == "Operation:"          # overlaid
    assert labels["glossary_title"] == LABELS_JA["glossary_title"]  # ja fallback
    assert "unknown_key" not in labels                 # unknown keys dropped


def test_labels_none_returns_ja():
    assert labels_for(None) == LABELS_JA
    assert labels_for("garbage") == LABELS_JA


# --------------------------------------------------------------------------- #
# build_translated_inputs
# --------------------------------------------------------------------------- #
def test_translated_inputs_merge():
    tr = _translation()
    inputs = TR.build_translated_inputs(_manual(), tr, None, _FakeStorage(),
                                        labels_for(tr["labels"]))
    assert inputs.manual["title"] == "Box Packing"
    assert inputs.manual["language"] == "en"
    assert inputs.manual["doc_number"] == "LM-1"          # structural, preserved
    sec = inputs.sections[0]
    assert sec["title"] == "Work Steps"
    assert sec["kind"] == "steps"                          # structural, preserved
    st = sec["steps"][0]
    assert st["title"] == "Place the box"
    assert st["op_box_md"] == "❶ spread → ❷ place"
    assert st["is_critical"] is True                       # structural, preserved
    assert st["timestamp_sec"] == 1.0                      # structural, preserved
    assert st["safety_warning"] == "⚠ Keep hands clear"
    assert inputs.glossary[0]["term"] == "Key point"


def test_translated_inputs_fallback_when_translation_short():
    # Translation missing the step -> step falls back to ja text.
    tr = _translation()
    tr["sections"][0]["steps"] = []  # no translated steps
    inputs = TR.build_translated_inputs(_manual(), tr, None, _FakeStorage(),
                                        labels_for(tr["labels"]))
    st = inputs.sections[0]["steps"][0]
    assert st["title"] == "箱を置く"                       # ja fallback
    assert st["op_box_md"] == "❶広げる → ❷置く"


# --------------------------------------------------------------------------- #
# analysis merge
# --------------------------------------------------------------------------- #
def test_merge_analysis_preserves_numbers_overlays_text():
    analysis = {
        "steps": [{"step_no": "1", "title": "箱を置く", "duration_sec": 10.0, "cost_jpy": 3}],
        "suggestions": [{"kind": "quality", "title": "治具", "proposal": "治具を使う",
                         "category_ja": "標準化・定位置化", "difficulty_ja": "すぐできる",
                         "expected_savings_sec": 0.0}],
    }
    tr_analysis = {
        "steps": [{"title": "Place the box"}],
        "suggestions": [{"title": "Fixture", "proposal": "Use a jig",
                         "category_ja": "Standardize", "difficulty_ja": "Easy"}],
    }
    out = TR._merge_analysis(analysis, tr_analysis)
    assert out["steps"][0]["title"] == "Place the box"    # text overlaid
    assert out["steps"][0]["duration_sec"] == 10.0        # number preserved
    sg = out["suggestions"][0]
    assert sg["title"] == "Fixture" and sg["proposal"] == "Use a jig"
    assert sg["category_ja"] == "Standardize" and sg["difficulty_ja"] == "Easy"
    assert sg["kind"] == "quality"                        # structural preserved


def test_merge_analysis_none_passthrough():
    assert TR._merge_analysis(None, {"steps": []}) is None
    a = {"steps": [{"step_no": "1"}]}
    assert TR._merge_analysis(a, None) == a               # no translation -> unchanged


# --------------------------------------------------------------------------- #
# end-to-end render language
# --------------------------------------------------------------------------- #
def test_render_output_is_translated():
    tr = _translation()
    inputs = TR.build_translated_inputs(_manual(), tr, None, _FakeStorage(),
                                        labels_for(tr["labels"]))
    md = R.render_markdown(inputs)
    html = R.render_html(inputs)
    for text in (md, html):
        assert "Box Packing" in text
        assert "Place the box" in text
        assert "Operation:" in text
        assert "Glossary" in text
        assert "★KEY★" in text


def test_read_json_works_with_the_real_worker_storage(tmp_path):
    """本物の保存の部品で翻訳の JSON を読める（無い鍵・壊れた中身は None）。

    以前は worker に無い exists / open を呼び、翻訳版の書き出しが必ず失敗していた。
    """
    from logimanual.render.translate_render import _read_json
    from logimanual.storage import LocalStorage

    st = LocalStorage(str(tmp_path))
    st.save_bytes("outputs/m/translations/vi.json", '{"title": "題"}'.encode("utf-8"))
    st.save_bytes("outputs/m/translations/en.json", b"not json")
    assert _read_json(st, "outputs/m/translations/vi.json") == {"title": "題"}
    assert _read_json(st, "outputs/m/translations/en.json") is None
    assert _read_json(st, "outputs/m/translations/th.json") is None
