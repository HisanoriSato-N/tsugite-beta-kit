"""抜けていそうな工程の知らせ（gaps.json）。

手順の本文には混ぜず、作業分析と同じく付属データとして保存する。画面と書き出しの両方に
「確認してください」と出し、確認が済んだものは画面から消せる。
"""
from __future__ import annotations

from typing import Dict, List, Optional


def build_gaps(missing_steps: Optional[List[Dict]], steps: List[Dict]) -> Dict:
    """AI が挙げた抜けに、前後の手順の名前を付ける。``steps`` は表示の順。"""
    order = [str(s.get("step_no") or "") for s in steps]
    items: List[Dict] = []
    for i, m in enumerate(missing_steps or [], start=1):
        after = m.get("after_step_no")
        at = order.index(after) if after in order else None
        if at is not None:
            prev, nxt = steps[at], (steps[at + 1] if at + 1 < len(steps) else None)
        elif after is None:
            prev, nxt = None, (steps[0] if steps else None)
        else:  # 知らない番号。場所は言い切らない
            prev = nxt = None
        items.append(
            {
                "id": str(i),
                "after_step_no": prev and prev.get("step_no"),
                "after_title": prev and prev.get("title"),
                "before_step_no": nxt and nxt.get("step_no"),
                "before_title": nxt and nxt.get("title"),
                "missing": m["missing"],
                "why": m.get("why") or "",
                "is_safety": bool(m.get("is_safety")),
                "resolved": False,
            }
        )
    return {"version": 1, "items": items}


def open_items(gaps: Optional[Dict]) -> List[Dict]:
    """まだ確認していない知らせ。安全に関わるものを先に出す。"""
    items = (gaps or {}).get("items") if isinstance(gaps, dict) else None
    todo = [g for g in items or [] if isinstance(g, dict) and not g.get("resolved")]
    return sorted(todo, key=lambda g: not g.get("is_safety"))
