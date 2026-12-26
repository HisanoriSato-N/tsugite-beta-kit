"""v0.3.2 の直し：抜けの知らせ・言語の見分け・AI補足の印・写真の丸と文字。"""
import io
import types

import pytest

from logimanual import pipeline
from logimanual.render import render as render_stage
from logimanual.stages import gaps, locate, semantic_annotate as sa, structure, transcribe


# ---- 抜けの知らせ ----
def _manual(steps, missing=()):
    return structure.StructuredManual.from_dict({
        "title": "t", "manual_type": "fieldwork",
        "sections": [{"kind": "steps", "title": "s", "steps": steps}],
        "missing_steps": list(missing),
    })


def test_missing_steps_are_cleaned():
    m = _manual([], [{"after_step_no": 3, "missing": " 底を留める ", "is_safety": True}, {"missing": ""}, None])
    assert m.missing_steps == [{"after_step_no": "3", "missing": "底を留める", "why": "", "is_safety": True}]


def test_missing_steps_follow_renumbering_across_segments():
    a = _manual([{"step_no": "1"}, {"step_no": "2"}])
    b = _manual([{"step_no": "1"}, {"step_no": "2"}], [
        {"after_step_no": "1", "missing": "x"}, {"after_step_no": None, "missing": "y"},
    ])
    merged = structure._merge_segments([a, b])
    assert [(g["missing"], g["after_step_no"]) for g in merged.missing_steps] == [("x", "3"), ("y", "2")]


def test_build_gaps_names_neighbours_and_never_guesses_the_place():
    steps = [{"step_no": "1", "title": "開く"}, {"step_no": "2", "title": "封をする"}]
    items = gaps.build_gaps([
        {"after_step_no": "1", "missing": "入れる"}, {"after_step_no": None, "missing": "先"},
        {"after_step_no": "2", "missing": "後"}, {"after_step_no": "9", "missing": "不明", "is_safety": True},
    ], steps)["items"]
    assert (items[0]["after_title"], items[0]["before_title"]) == ("開く", "封をする")
    assert (items[1]["after_step_no"], items[1]["before_step_no"]) == (None, "1")
    assert items[2]["before_step_no"] is None
    assert items[3]["after_step_no"] is None and items[3]["before_step_no"] is None
    items[0]["resolved"] = True
    assert [g["missing"] for g in gaps.open_items({"items": items})] == ["不明", "先", "後"]
    assert gaps.open_items(None) == []


def test_exports_show_only_given_gaps_and_escape_text():
    base = dict(manual={"title": "t", "version": "v1", "language": "ja"}, sections=[], glossary=[])
    g = gaps.build_gaps([{"after_step_no": "1", "missing": "<b>底</b>を留める", "why": "飛んでいる", "is_safety": True}],
                        [{"step_no": "1", "title": "開く"}])["items"]
    html = render_stage.render_html(render_stage.RenderInputs(**base, gaps=g))
    assert "手順1のあと（安全・品質に関わる）" in html and "&lt;b&gt;底" in html and "<b>底" not in html
    md = render_stage.render_markdown(render_stage.RenderInputs(**base, gaps=g))
    assert "- **手順1のあと" in md
    none = render_stage.render_html(render_stage.RenderInputs(**base))
    assert 'class="gaps-box"' not in none and "〔AI補足〕の印" in none


# ---- AI補足の印 ----
def test_general_safety_notes_are_marked():
    for basis, want in [
        ("speech", "指を切ります"), ("screen", "指を切ります"),
        ("general", "〔AI補足〕指を切ります"), (None, "〔AI補足〕指を切ります"),
    ]:
        m = _manual([{"step_no": "1", "safety_warning": "⚠ 危険: 指を切ります", "safety_basis": basis}])
        assert m.sections[0]["steps"][0]["safety_warning"] == want, basis


def test_mark_is_not_doubled_and_empty_stays_none():
    assert structure._mark_safety("〔AI補足〕⚠️ 注意：熱い", "general") == "〔AI補足〕熱い"
    assert structure._mark_safety("危険物を扱います", "speech") == "危険物を扱います"
    assert structure._mark_safety(" ", "general") is None
    assert structure._mark_safety("⚠ 危険:", "general") is None


def test_rules_reach_both_prompt_versions(monkeypatch):
    assert "missing_steps" in structure._load_instruction()
    monkeypatch.setattr(structure, "_load_base_instruction", lambda: "x")
    assert "safety_basis" in structure._load_instruction()
    props = structure._manual_schema()["properties"]
    assert "missing_steps" in props


# ---- 言語 ----
class _Whisper:
    def __init__(self, lang, prob):
        self.lang, self.prob, self.calls = lang, prob, []

    def transcribe(self, _path, language=None, **_kw):
        self.calls.append(language)
        info = types.SimpleNamespace(language=language or self.lang, language_probability=self.prob)
        return iter([types.SimpleNamespace(start=0, end=1, text="a")]), info


def test_language_is_detected_but_unsure_means_japanese(monkeypatch):
    for lang, prob, calls, used in [
        ("nl", 0.97, [None], "nl"), ("ja", 0.4, [None], "ja"), ("en", 0.3, [None, "ja"], "ja"),
    ]:
        w = _Whisper(lang, prob)
        monkeypatch.setattr(transcribe, "_get_model", lambda _n, w=w: w)
        segs = transcribe.transcribe("x")
        assert w.calls == calls and transcribe.spoken_language(segs) == used, lang


def test_language_can_be_fixed(monkeypatch):
    w = _Whisper("nl", 0.99)
    monkeypatch.setattr(transcribe, "_get_model", lambda _n: w)
    assert transcribe.transcribe("x", language="ja")[0]["language"] == "ja"
    assert w.calls == ["ja"] and transcribe.spoken_language([]) == "ja"


def test_foreign_language_is_told_to_the_model():
    assert "オランダ語" in structure._language_instruction("nl")
    assert structure._language_instruction("ja") == "" == structure._language_instruction(None)


# ---- 写真の丸と文字 ----
def test_wrap_keeps_width_and_ends_with_ellipsis():
    lines = sa.wrap_text("あいうえおかきくけこさしすせそ", 5, len, max_lines=2)
    assert lines == ["あいうえお", "かきくけ…"]
    assert sa.wrap_text("あいうえお。かき", 5, len) == ["あいうえ", "お。かき"]
    assert all(len(x) <= 5 for x in sa.wrap_text("（あ（いうえ（おか", 5, len, max_lines=9))


def test_place_box_avoids_what_is_already_drawn():
    taken = [(300, 0, 640, 80)]
    x, y = sa.place_box("top_right", 200, 40, 640, 480, taken)
    assert sa._overlap((x, y, x + 200, y + 40), taken[0]) == 0


def test_arrow_points_at_the_edge_from_a_side_with_room():
    assert sa.arrow_for_box((100, 200, 200, 300), 640, 480) == ((150, 200), "down")
    assert sa.arrow_for_box((100, 10, 200, 100), 640, 480) == ((150, 100), "up")
    assert sa.arrow_for_box((300, 10, 400, 470), 640, 480) == ((300, 240), "right")


def test_long_warning_stays_inside_the_picture():
    Image = pytest.importorskip("PIL.Image")
    buf = io.BytesIO()
    Image.new("RGB", (640, 360), (0, 0, 0)).save(buf, "PNG")
    out = Image.open(io.BytesIO(sa.render_semantic(buf.getvalue(), [
        {"type": "callout", "text": "★ " + "角の手前で止まって左右を確認します。" * 6, "position": "bottom_center"},
    ])))
    # 枠の右端の外（余白）は元の黒のまま
    assert all(out.getpixel((639, y)) == (0, 0, 0) for y in range(360))


def test_pointers_need_a_confirmed_place():
    els = [{"type": "step_number"}, {"type": "arrow", "position": "center"}, {"type": "highlight_circle"}]
    placed = pipeline._place_pointers(els, locate.Location(0, (1, 2, 30, 40)))
    assert len(placed) == 2 and placed[1]["box"] == [1, 2, 30, 40]
    for loc in (None, locate.Location(0, None)):
        assert [e["type"] for e in pipeline._place_pointers(els, loc)] == ["step_number"]
    lost = pipeline._place_pointers(els, locate.Location(None, None))
    assert "参考画像" in lost[-1]["text"]


def _client(answers):
    answers = iter(answers)

    def create(**_kw):
        block = types.SimpleNamespace(type="tool_use", name="emit_location", input=next(answers))
        return types.SimpleNamespace(content=[block], stop_reason="tool_use", usage=None)

    return types.SimpleNamespace(messages=types.SimpleNamespace(create=create))


def test_locate_converts_to_pixels_and_rejects_bad_answers():
    ask = lambda a: locate.locate([(b"x", 640, 360)], "t", "d", _client([a]), model="m")  # noqa: E731
    assert ask({"image_no": 1, "box": [500, 0, 1000, 500]}) == locate.Location(0, (320, 0, 640, 180))
    assert ask({"image_no": 1, "box": [9, 9, 9, 9]}).box is None
    assert ask({"image_no": 7, "box": None}).image_no is None


def _rec(ts):
    return {"step": types.SimpleNamespace(timestamp_sec=ts)}


def test_step_spans_end_at_the_next_step():
    assert pipeline._step_spans([_rec(1.0), _rec(None), _rec(5.0), _rec(5.0), _rec(30.0)], 33.0) == [4.0, None, 12.0, 12.0, 3.0]
    assert pipeline._step_spans([_rec(1.0)], None) == [2.0]


def test_photo_is_taken_mid_action_and_retaken_when_the_scene_is_wrong(monkeypatch):
    np = pytest.importorskip("numpy")
    monkeypatch.setattr(pipeline, "_encode_png", lambda _i: b"x")
    kf = lambda t: types.SimpleNamespace(timestamp_sec=t, image=np.zeros((100, 200, 3)))  # noqa: E731
    monkeypatch.setattr(pipeline, "_shoot", lambda _v, sec: kf(sec))
    step = types.SimpleNamespace(step_no="1", title="t", description_md="d", timestamp_sec=10.0)
    hit = {"image_no": 1, "box": [0, 0, 500, 500]}
    miss = {"image_no": None, "box": None}
    choose = lambda answers, span=10.0: pipeline._choose_frame(_client(answers), step, kf(10.0), span, "v")  # noqa: E731
    assert choose([hit])[0].timestamp_sec == 14.0
    # 手順の時刻が遅れていても、少し前（5秒前・2秒前）の場面から拾える
    assert choose([miss, {"image_no": 1, "box": None}])[0].timestamp_sec == 5.0
    frame, loc = choose([miss, {"image_no": 4, "box": [0, 0, 500, 500]}])
    assert frame.timestamp_sec == 17.0 and loc.box == (0, 0, 100, 50)
    frame, loc = choose([miss, miss])
    assert frame.timestamp_sec == 14.0 and loc.image_no is None
    # 時刻の無い手順は今ある写真で確かめるだけ。聞けなかったときも止まらない
    assert choose([hit], span=None)[0].timestamp_sec == 10.0
    assert choose([])[1] is None
