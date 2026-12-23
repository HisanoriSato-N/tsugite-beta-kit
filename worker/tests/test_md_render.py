"""Markdown -> HTML conversion in the PDF/HTML export pipeline.

Covers:
  - md_to_html: tables, bold, lists, checkboxes, line breaks.
  - raw HTML in the LLM text is escaped (|safe output cannot inject markup).
  - render_html applies the filter to body_md / description_md / op_box_md.
"""
from logimanual.render.render import RenderInputs, md_to_html, render_html


def test_table_markdown_becomes_html_table():
    md = "| 道具 | 数量 |\n|---|---|\n| 包装紙 | 1枚 |"
    html = md_to_html(md)
    assert "<table>" in html and "<th>道具</th>" in html and "<td>包装紙</td>" in html
    assert "|---|" not in html


def test_bold_heading_list_and_checkbox():
    md = "### ★急所★\n\n1. **きつめに合わせる** — たるみが出ないように\n\n- [ ] シワがないか\n- [x] 角が出ているか"
    html = md_to_html(md)
    assert "<h3>★急所★</h3>" in html
    assert "<strong>きつめに合わせる</strong>" in html
    assert "###" not in html and "**" not in html
    assert "☐ シワがないか" in html and "☑ 角が出ているか" in html
    assert "- [ ]" not in html


def test_single_newlines_preserved_as_breaks():
    html = md_to_html("1行目\n2行目")
    assert "<br" in html


def test_raw_html_is_escaped_not_injected():
    html = md_to_html('注意 <script>alert(1)</script> と <b>タグ</b>')
    assert "<script" not in html and "<b>" not in html
    assert "&lt;script" in html
    # Plain "less than" prose stays visible (markdown escapes it for display).
    assert "3 &lt; 5" in md_to_html("3 < 5")


def test_empty_and_none_safe():
    assert md_to_html(None) == ""
    assert md_to_html("") == ""


def test_render_html_converts_md_fields():
    inputs = RenderInputs(
        manual={"title": "T", "doc_number": None, "manual_type": "fieldwork",
                "language": "ja", "version": "v1.0"},
        sections=[{
            "kind": "tools", "title": "道具",
            "body_md": "| 道具 | 数量 |\n|---|---|\n| 包装紙 | 1枚 |",
            "steps": [{
                "step_no": "1", "title": "置く",
                "description_md": "**中央**に置きます",
                "timestamp_sec": 1.0, "youtube_url": None,
                "is_critical": False, "safety_warning": None,
                "op_box_md": "❶広げる → ❷置く", "frame_url": None,
            }],
        }],
        glossary=[],
    )
    html = render_html(inputs)
    assert "<table>" in html and "<td>包装紙</td>" in html
    assert "<strong>中央</strong>" in html
    assert "|---|" not in html and "**" not in html


def test_exports_carry_service_name_tsugite():
    """書き出し（HTML→PDF・Markdown）の末尾にサービス名 TSUGITE を小さく入れる。"""
    from logimanual.render.render import render_markdown
    inputs = RenderInputs(
        manual={"title": "T", "doc_number": None, "manual_type": "fieldwork",
                "language": "ja", "version": "v1.0"},
        sections=[], glossary=[],
    )
    assert "TSUGITE（ツギテ）で作成" in render_html(inputs)
    assert "TSUGITE（ツギテ）で作成" in render_markdown(inputs)
    assert "LogiManual" not in render_html(inputs)


def test_exports_carry_tsugite_mark_beside_name():
    """書き出しの表紙の名前と末尾の「で作成」の横に TSUGITE のマーク（日の丸の赤 #ed272d）を入れる。"""
    inputs = RenderInputs(
        manual={"title": "T", "doc_number": None, "manual_type": "fieldwork",
                "language": "ja", "version": "v1.0"},
        sections=[], glossary=[],
    )
    html = render_html(inputs)
    assert html.count('class="mark"') == 2
    assert 'fill="#ed272d"' in html
    assert '<p class="brand">' in html and html.index('<p class="brand">') < html.index("<h1>")
