"""Regression: structured manuals with steps:null (non-step sections) and
malformed entries must not crash the persistence loop ('NoneType' not iterable)."""
from logimanual.stages.structure import StructuredManual


def test_section_with_null_steps_does_not_crash_enumerate():
    # Reproduces the production crash: a section whose "steps" is null.
    d = {
        "title": "T", "manual_type": "fieldwork", "doc_number": None,
        "sections": [
            {"kind": "safety", "title": "安全上の注意", "body_md": "...", "steps": None},
            {"kind": "overview", "title": "概要", "body_md": "...", "steps": []},
            {"kind": "steps", "title": "詳細手順", "body_md": None, "steps": [
                {"step_no": "1", "title": "s", "description": "d", "timestamp_sec": 1.0,
                 "is_critical": False, "safety_warning": None, "op_box": None,
                 "annotation_targets": None, "annotations": None},
            ]},
        ],
        "glossary": None,
    }
    m = StructuredManual.from_dict(d)
    # Emulate the pipeline persistence iteration guards.
    total_steps = 0
    for sec in m.sections or []:
        assert isinstance(sec, dict)
        for st in sec.get("steps") or []:   # the fix: "or []" not default-arg
            assert isinstance(st, dict)
            total_steps += 1
    assert total_steps == 1
    assert (m.glossary or []) == []
