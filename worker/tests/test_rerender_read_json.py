"""作り直し（rerender）が、保存した作業分析の JSON を読めること。

前は保存の部品に無い exists・open を呼んでいて、いつも読めずに None になり、
作り直した PDF・MD・HTML から「作業時間・コスト分析」が消えていた。
"""
import json

from logimanual import storage as storagemod
from logimanual.rerender import _read_json


def test_rerender_reads_saved_analysis_json(tmp_path):
    st = storagemod.LocalStorage(str(tmp_path))
    key = storagemod.output_analysis_key("m-1")
    st.save_bytes(key, json.dumps({"steps": [{"seconds": 12.5}]}, ensure_ascii=False).encode("utf-8"))
    assert _read_json(st, key) == {"steps": [{"seconds": 12.5}]}


def test_rerender_missing_or_broken_json_is_none(tmp_path):
    st = storagemod.LocalStorage(str(tmp_path))
    assert _read_json(st, storagemod.output_analysis_key("missing")) is None
    bad = storagemod.output_analysis_key("broken")
    st.save_bytes(bad, b"{not json")
    assert _read_json(st, bad) is None
    lst = storagemod.output_analysis_key("list")
    st.save_bytes(lst, b"[1, 2]")
    assert _read_json(st, lst) is None
