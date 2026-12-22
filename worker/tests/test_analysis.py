"""Work-analysis stage (time/cost + AI kaizen suggestions).

Covers:
  - compute_step_times: durations from video timestamps (diff to next step,
    last step to video end), rounding, share_pct, bottleneck flagging rules.
  - _well_formed_suggestions: schema drift dropped, savings clamped to the
    target step's measured time, unknown step refs detached.
  - build_analysis: cost fields at the configured hourly rate; suggestions
    degrade to [] without a client; totals/after-cycle math.
  - generate_suggestions parses the forced emit_kaizen tool_use input.
"""
import logimanual.stages.analysis as A
from logimanual.stages.structure import StructuredManual


class _Block:
    def __init__(self, type=None, name=None, input=None):
        self.type = type
        self.name = name
        self.input = input


class _Resp:
    def __init__(self, content):
        self.content = content


class _FakeMessages:
    def __init__(self, payload, raise_exc=False):
        self._payload = payload
        self._raise = raise_exc
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        if self._raise:
            raise RuntimeError("boom")
        return _Resp([_Block(type="tool_use", name="emit_kaizen", input=self._payload)])


class _FakeClient:
    def __init__(self, payload, raise_exc=False):
        self.messages = _FakeMessages(payload, raise_exc=raise_exc)


def _steps():
    return [
        {"step_no": "1", "title": "置く", "timestamp_sec": 1.0, "is_critical": False},
        {"step_no": "2", "title": "留める", "timestamp_sec": 10.0, "is_critical": True},
        {"step_no": "3", "title": "折る", "timestamp_sec": 15.0, "is_critical": False},
    ]


def _manual():
    return StructuredManual(
        title="包装作業",
        manual_type="fieldwork",
        doc_number=None,
        sections=[
            {
                "kind": "steps",
                "title": "手順",
                "body_md": None,
                "steps": [
                    {"step_no": "1", "title": "置く", "description_md": "箱を置く"},
                    {"step_no": "2", "title": "留める", "description_md": "テープで留める"},
                ],
            }
        ],
    )


# --------------------------------------------------------------------------- #
# compute_step_times
# --------------------------------------------------------------------------- #
def test_durations_from_timestamps_and_video_end():
    rows = A.compute_step_times(_steps(), 30.0)
    by_no = {r["step_no"]: r for r in rows}
    assert by_no["1"]["duration_sec"] == 9.0   # 10.0 - 1.0
    assert by_no["2"]["duration_sec"] == 5.0   # 15.0 - 10.0
    assert by_no["3"]["duration_sec"] == 15.0  # 30.0 - 15.0 (to video end)


def test_share_pct_sums_to_100():
    rows = A.compute_step_times(_steps(), 30.0)
    total = sum(r["share_pct"] for r in rows if r["share_pct"] is not None)
    assert abs(total - 100.0) < 0.5


def test_bottleneck_flagged_only_when_it_stands_out():
    # Step 3 (15s) is >= 1.25x the average (~9.7s) -> flagged.
    rows = A.compute_step_times(_steps(), 30.0)
    assert [r["step_no"] for r in rows if r["is_bottleneck"]] == ["3"]

    # Near-uniform durations (fixed sampling grid) -> no bottleneck noise.
    uniform = [
        {"step_no": str(i), "title": "x", "timestamp_sec": float(i * 10)}
        for i in range(1, 5)
    ]
    rows_u = A.compute_step_times(uniform, 50.0)
    assert not any(r["is_bottleneck"] for r in rows_u)


def test_missing_timestamps_kept_but_untimed():
    steps = [
        {"step_no": "1", "title": "a", "timestamp_sec": None},
        {"step_no": "2", "title": "b", "timestamp_sec": 5.0},
    ]
    rows = A.compute_step_times(steps, 20.0)
    by_no = {r["step_no"]: r for r in rows}
    assert by_no["1"]["duration_sec"] is None and by_no["1"]["share_pct"] is None
    assert by_no["2"]["duration_sec"] == 15.0


def test_no_video_duration_last_step_untimed():
    rows = A.compute_step_times(_steps(), None)
    by_no = {r["step_no"]: r for r in rows}
    assert by_no["1"]["duration_sec"] == 9.0
    assert by_no["3"]["duration_sec"] is None


def test_empty_and_garbage_inputs():
    assert A.compute_step_times([], 10.0) == []
    assert A.compute_step_times([None, "x"], 10.0) == []


# --------------------------------------------------------------------------- #
# suggestion validation
# --------------------------------------------------------------------------- #
def _timed_rows():
    return A.compute_step_times(_steps(), 30.0)


def test_suggestions_clamped_to_step_duration():
    data = {
        "suggestions": [
            {
                "target_step_no": "2",
                "category": "simplify",
                "title": "治具を使う",
                "proposal": "テープを定位置に置く",
                "expected_savings_sec": 999,
                "difficulty": "low",
                "rationale": "持ち替えが減る",
                "caution": None,
            }
        ]
    }
    out = A._well_formed_suggestions(data, _timed_rows())
    assert len(out) == 1
    # step 2 measured 5.0s -> clamp to 80% = 4.0s
    assert out[0]["expected_savings_sec"] == 4.0
    assert out[0]["category_ja"] and out[0]["difficulty_ja"]


def test_suggestions_drop_malformed_and_detach_unknown_step():
    data = {
        "suggestions": [
            {"title": "", "proposal": "x"},  # no title -> dropped
            {
                "target_step_no": "99",  # unknown step -> detached, kept
                "category": "bogus",
                "title": "ok",
                "proposal": "ok",
                "expected_savings_sec": -3,
                "difficulty": "??",
                "rationale": "",
                "caution": "  ",
            },
        ]
    }
    out = A._well_formed_suggestions(data, _timed_rows())
    assert len(out) == 1
    sg = out[0]
    assert sg["target_step_no"] == ""
    assert sg["category"] == "simplify" and sg["difficulty"] == "medium"
    assert sg["expected_savings_sec"] == 0.0
    assert sg["caution"] is None  # whitespace-only caution normalized away


def test_generate_suggestions_parses_forced_tool_use():
    payload = {
        "suggestions": [
            {
                "target_step_no": "1",
                "category": "combine",
                "title": "同時に行う",
                "proposal": "箱を置きながら紙を整える",
                "expected_savings_sec": 2,
                "difficulty": "low",
                "rationale": "待ち時間が消える",
                "caution": None,
            },
            {
                "target_step_no": "2",
                "category": "eliminate",
                "title": "テープレス化",
                "proposal": "折り込み固定に変更",
                "expected_savings_sec": 3,
                "difficulty": "medium",
                "rationale": "工程が1つ減る",
                "caution": "仕上がり強度を確認",
            },
        ]
    }
    client = _FakeClient(payload)
    out = A.generate_suggestions(_manual(), _timed_rows(), 29.0, client=client, model="m")
    assert client.messages.calls == 1
    assert [s["category"] for s in out] == ["combine", "eliminate"]
    assert out[1]["caution"] == "仕上がり強度を確認"


# --------------------------------------------------------------------------- #
# build_analysis
# --------------------------------------------------------------------------- #
def test_build_analysis_costs_and_totals():
    a = A.build_analysis(_steps(), 30.0, with_suggestions=False, hourly_rate_jpy=3600)
    assert a["total_cycle_sec"] == 29.0
    # 3600 JPY/h == 1 JPY/sec -> total cost == cycle seconds (rounded)
    assert a["total_cost_jpy"] == 29
    by_no = {r["step_no"]: r for r in a["steps"]}
    assert by_no["1"]["cost_jpy"] == 9
    assert a["suggestions"] == [] and a["generated_by"] is None
    assert a["expected_cycle_after_sec"] == 29.0


def test_build_analysis_with_suggestions_math():
    payload = {
        "suggestions": [
            {
                "target_step_no": "3",
                "category": "simplify",
                "title": "定位置化",
                "proposal": "道具を手前に置く",
                "expected_savings_sec": 5,
                "difficulty": "low",
                "rationale": "移動が減る",
                "caution": None,
            },
            {
                "target_step_no": "1",
                "category": "rearrange",
                "title": "順序入替",
                "proposal": "先に紙を広げる",
                "expected_savings_sec": 2,
                "difficulty": "low",
                "rationale": "手待ちが消える",
                "caution": None,
            },
        ]
    }
    a = A.build_analysis(
        _steps(), 30.0, structured=_manual(), client=_FakeClient(payload),
        model="m", hourly_rate_jpy=3600,
    )
    assert a["expected_savings_sec_total"] == 7.0
    assert a["expected_cycle_after_sec"] == 22.0
    assert a["expected_savings_cost_jpy"] == 7
    assert a["generated_by"] == "m"


def test_build_analysis_swallows_llm_failure():
    a = A.build_analysis(
        _steps(), 30.0, structured=_manual(),
        client=_FakeClient({}, raise_exc=True), model="m",
    )
    # Timing survives; suggestions degrade to [].
    assert a["total_cycle_sec"] == 29.0
    assert a["suggestions"] == []


# --------------------------------------------------------------------------- #
# quality lens (品質アップ提案)
# --------------------------------------------------------------------------- #
def test_quality_suggestions_validated_and_zero_savings():
    data = {
        "suggestions": [
            {
                "kind": "quality",
                "target_step_no": "2",
                "category": "poka_yoke",
                "title": "テープ位置ガイド",
                "proposal": "留め位置に印を付けた治具を置く",
                "expected_savings_sec": 30,  # quality -> forced to 0
                "expected_effect": "テープ位置のばらつきがなくなる",
                "difficulty": "low",
                "rationale": "位置決めが自動化される",
                "caution": None,
            }
        ]
    }
    out = A._well_formed_suggestions(data, _timed_rows())
    assert len(out) == 1
    sg = out[0]
    assert sg["kind"] == "quality" and sg["kind_ja"] == "品質"
    assert sg["category_ja"] == "ポカヨケ（ミス防止）"
    assert sg["expected_savings_sec"] == 0.0  # never counted in cycle math
    assert sg["expected_effect"] == "テープ位置のばらつきがなくなる"


def test_kind_inferred_from_quality_category():
    # Payload without "kind" but with a quality category -> quality.
    data = {
        "suggestions": [
            {
                "target_step_no": "1",
                "category": "inspection",
                "title": "指差呼称",
                "proposal": "留めた後に指差confirm",
                "expected_savings_sec": 5,
                "difficulty": "low",
                "rationale": "見落としが減る",
                "caution": None,
            }
        ]
    }
    out = A._well_formed_suggestions(data, _timed_rows())
    assert out[0]["kind"] == "quality"
    assert out[0]["expected_savings_sec"] == 0.0


def test_savings_total_counts_speed_only():
    payload = {
        "suggestions": [
            {
                "kind": "speed", "target_step_no": "3", "category": "simplify",
                "title": "定位置化", "proposal": "道具を手前に",
                "expected_savings_sec": 5, "expected_effect": None,
                "difficulty": "low", "rationale": "移動が減る", "caution": None,
            },
            {
                "kind": "quality", "target_step_no": "2", "category": "standardize",
                "title": "限度見本", "proposal": "OK/NGの見本を掲示",
                "expected_savings_sec": 100, "expected_effect": "判断ミスが減る",
                "difficulty": "low", "rationale": "基準が明確になる", "caution": None,
            },
        ]
    }
    a = A.build_analysis(
        _steps(), 30.0, structured=_manual(), client=_FakeClient(payload),
        model="m", hourly_rate_jpy=3600,
    )
    # Quality's 100s must NOT enter cycle math.
    assert a["expected_savings_sec_total"] == 5.0
    assert a["expected_cycle_after_sec"] == 24.0
    assert a["suggestions_status"] == "ok"
    assert a["version"] == 2


def test_suggestions_status_llm_unavailable():
    a = A.build_analysis(_steps(), 30.0, with_suggestions=False)
    assert a["suggestions_status"] == "llm_unavailable"


def test_suggestions_status_empty_on_llm_failure():
    a = A.build_analysis(
        _steps(), 30.0, structured=_manual(),
        client=_FakeClient({}, raise_exc=True), model="m",
    )
    assert a["suggestions_status"] == "empty"
