"""取り出した文書を「セクション → 手順」に分ける。

- AI（Claude）：文書の文字と画像の位置を渡し、手順・注意・急所・用語・どの画像をどの手順に付けるかを返させる。
  文書に無いことは書かせない。迷う所は needs_review（要確認）の印を付けさせる。
- AI が使えないとき（キーが無い・呼べない）：番号・見出し・「注意」などの決まりで切り出す（rule）。
  すべての手順に「要確認」を付け、確認画面で人が直す前提にする。

どちらの結果も validate_plan で形を確かめ、存在しないページ・画像の番号を落とす。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from ..claude_call import create_message
from .extract import Block, Doc, _NUM_LINE

log = logging.getLogger("logimanual.docimport.structure")

MAX_STEPS = 120
MAX_IMAGES_PER_STEP = 3
KIND_LABEL = {"heading": "見出し", "list": "番号・箇条", "row": "表の行", "table": "表", "para": "文"}

_SAFETY = re.compile(r"注意|危険|警告|禁止|けが|ケガ|火傷|やけど|感電|挟ま|巻き込")
_CRITICAL = re.compile(r"必ず|重要|急所|ポイント|厳守|忘れず")
_HEADING = re.compile(r"^(?:[■□●◆◇]|【.+】|第.{1,3}[章節]|\d+[\.．]\s*[^\d].{0,20}$)")
_NUM_PREFIX = re.compile(r"^\s*(?:\d{1,3}|[０-９]{1,3}|[①-⑳]|[(（]\d{1,3}[)）])\s*[\.．、)）:：]?\s*")


# --------------------------------------------------------------------------
# AI に渡す形
# --------------------------------------------------------------------------
def doc_to_prompt(doc: Doc) -> str:
    lines: list[str] = []
    imgs_after: dict[Optional[str], list] = {}
    for im in doc.images:
        imgs_after.setdefault(im.after_block or f"page{im.page}", []).append(im)
    for p in doc.pages:
        lines.append(f"\n=== {p.label}（page={p.no}）===")
        for im in imgs_after.get(f"page{p.no}", []):
            lines.append(f"[画像 {im.id}：このページの先頭付近 {im.width}x{im.height}]")
        for blk in (x for x in doc.blocks if x.page == p.no):
            mark = ""
            if blk.ocr:  # 画像から読み取った文字。確からしさが低い行はそう伝える
                mark = "［画像から読み取り・自信なし］" if (blk.conf or 0) < 0.8 else "［画像から読み取り］"
            lines.append(f"{blk.id}（{KIND_LABEL.get(blk.kind, blk.kind)}）{mark}：{blk.text}")
            for im in imgs_after.get(blk.id, []):
                lines.append(f"[画像 {im.id}：{blk.id} の直後 {im.width}x{im.height}]")
    return "\n".join(lines).strip()


_PLAN_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "マニュアルの題名（文書の題名。無ければ内容から短く）"},
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "body": {"type": "string", "description": "セクションの前置き（目的・準備など。無ければ空文字）"},
                    "steps": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string", "description": "手順の題名（動詞で終わる短い言葉）"},
                                "description": {"type": "string", "description": "やること（文書の言葉どおり。やさしく短く）"},
                                "safety_warning": {"type": "string", "description": "文書にある注意・危険。無ければ空文字"},
                                "is_critical": {"type": "boolean", "description": "文書で「必ず」「重要」などとされた急所か"},
                                "op_box": {"type": "string", "description": "操作の順番（❶ … → ❷ …）。無ければ空文字"},
                                "pages": {"type": "array", "items": {"type": "integer"}, "description": "元の page 番号"},
                                "image_ids": {"type": "array", "items": {"type": "string"}, "description": "この手順に付ける画像（i1 など）"},
                                "needs_review": {"type": "boolean", "description": "文書があいまい・読み取りに自信が無いなら true"},
                                "note": {"type": "string", "description": "要確認の理由（短く）。無ければ空文字"},
                            },
                            "required": ["title", "description", "pages", "image_ids", "needs_review"],
                        },
                    },
                },
                "required": ["title", "steps"],
            },
        },
        "glossary": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"term": {"type": "string"}, "definition": {"type": "string"}},
                "required": ["term", "definition"],
            },
        },
    },
    "required": ["title", "sections"],
}

_SYSTEM = (
    "あなたは現場の作業マニュアルの編集者です。渡した文書（作業手順書）を、そのまま使える手順のマニュアルに分けます。"
    "決まり：1) 文書に書いてあることだけを使い、数値・道具・順番を作りません。"
    "2) 1つの手順は1つの動作。題名は短く、説明は新人や日本語が母語でない人にも分かる言葉にします。"
    "3) 文書の注意・危険は safety_warning に、「必ず」「重要」などは is_critical に入れます。"
    "4) 画像は、近くに書かれた手順に image_ids で付けます（1つの画像は1つの手順だけ）。手順の説明でない画像（ロゴなど）は付けません。"
    "5) 元の page 番号を pages に入れます。読み取りに自信が無い・文書があいまいな手順は needs_review を true にし、note に理由を書きます。"
    "6) 目次・表紙・改訂履歴は手順にしません。"
    "7) ［画像から読み取り］の行は読み違いがあり得ます。言葉を推測で直さず、そのまま使い、その手順は needs_review を true にします。"
    "答えは必ず emit_manual の道具で返します。"
)


def ai_structure(doc: Doc, client, model: str, title_hint: Optional[str] = None) -> Dict[str, Any]:
    """Claude に手順へ分けさせる。使える答えが無ければ RuntimeError。"""
    prompt = doc_to_prompt(doc)
    head = f"ファイル名：{doc.filename}\n形式：{doc.format}\n"
    if title_hint:
        head += f"利用者が付けた題名：{title_hint}\n"
    resp = create_message(
        client,
        model=model,
        max_tokens=24000,
        system=_SYSTEM,
        tool={"name": "emit_manual", "description": "手順に分けたマニュアル", "input_schema": _PLAN_SCHEMA},
        messages=[{"role": "user", "content": head + "\n" + prompt}],
    )
    usage = getattr(resp, "usage", None)
    for block in getattr(resp, "content", []) or []:
        if getattr(block, "type", None) == "tool_use":
            inp = getattr(block, "input", None)
            if isinstance(inp, dict):
                inp["_usage"] = {
                    "input_tokens": getattr(usage, "input_tokens", None),
                    "output_tokens": getattr(usage, "output_tokens", None),
                }
                return inp
    raise RuntimeError("AI から使える答えが返りませんでした")


# --------------------------------------------------------------------------
# AI を使わない切り出し（キーが無いとき・AI が失敗したとき）
# --------------------------------------------------------------------------
def _is_heading(blk: Block) -> bool:
    if blk.kind == "heading":
        return True
    if blk.kind in ("para",) and len(blk.text) <= 30 and _HEADING.match(blk.text):
        return True
    return False


_MARKS = re.compile(r"^[■□●◆◇・\s]+|[【】〔〕]")
_SAFETY_LINE = re.compile(r"^(?:注意|危険|警告|禁止|⚠)|(?:注意|危険|警告)[：:]")
_STEP_NO = re.compile(r"\d{1,3}|[０-９]{1,3}|[①-⑳]")
_HEAD_TITLE = re.compile(r"作業|手順|内容|やること|項目")
_HEAD_SAFETY = re.compile(r"注意|危険|禁止")
_HEAD_NO = re.compile(r"^(?:no\.?|番号|順|手順|#|ｎｏ)$", re.I)


def _strip_marks(text: str) -> str:
    return _MARKS.sub("", text).strip() or text


def _header_map(cells: list[str]) -> Optional[dict]:
    """表の見出し行なら {title: 列, safety: 列, no: 列} を返す。"""
    m: dict = {}
    for i, c in enumerate(cells):
        c = c.strip()
        if not c:
            continue
        if "no" not in m and _HEAD_NO.match(c):
            m["no"] = i
        elif "title" not in m and _HEAD_TITLE.search(c):
            m["title"] = i
        elif "safety" not in m and _HEAD_SAFETY.search(c):
            m["safety"] = i
    return m if "title" in m else None


def _row_step(blk: Block, header: Optional[dict]) -> Optional[dict]:
    """表の行を手順に。先頭（または「No」の列）が番号のときだけ。"""
    cells = blk.cells or [c.strip() for c in blk.text.split("／")]
    if not cells:
        return None
    no_col = (header or {}).get("no", 0)
    if no_col >= len(cells) or not _STEP_NO.fullmatch(cells[no_col].strip() or "x"):
        return None
    t_col = (header or {}).get("title", no_col + 1)
    if t_col >= len(cells) or not cells[t_col].strip():
        return None
    sf_col = (header or {}).get("safety")
    safety = cells[sf_col].strip() if sf_col is not None and sf_col < len(cells) else ""
    desc = " ".join(c.strip() for i, c in enumerate(cells) if i not in (no_col, t_col, sf_col) and c.strip())
    return {"title": cells[t_col].strip(), "description": desc, "safety": safety}


def rule_structure(doc: Doc, title_hint: Optional[str] = None) -> Dict[str, Any]:
    """番号・見出し・「注意」などの決まりで切り出す（AI を使わない）。

    - 見出し → セクション。番号の付いた見出し（スライドの題名「1. …」など）→ 手順
    - 番号の行（1. ① (1) など）・番号の付いた表の行 → 手順。続く文は説明、「注意：」などは注意書き
    - 最初の手順より前の文 → セクションの説明（題名が無ければ、最初の短い文を題名に）
    - 番号の行が1つも無い文書は、文のまとまりを1つずつ手順にする
    """
    sections: list[dict] = []
    title = title_hint or ""
    cur_sec: Optional[dict] = None
    cur_step: Optional[dict] = None
    header: Optional[dict] = None
    has_numbered = any(
        (_NUM_LINE.match(b.text) and b.kind != "heading") or (b.kind == "row" and _row_step(b, None))
        or (b.kind == "heading" and _NUM_LINE.match(b.text))
        for b in doc.blocks
    )

    def section(name: str) -> dict:
        sec = {"title": _strip_marks(_NUM_PREFIX.sub("", name) or name)[:80], "body": "", "steps": []}
        sections.append(sec)
        return sec

    def ensure_section() -> dict:
        nonlocal cur_sec
        if cur_sec is None:
            cur_sec = section("作業手順")
        return cur_sec

    def step(step_title: str, desc: str, blk: Block, safety: str = "") -> dict:
        st = {
            "title": step_title[:80], "description": desc.strip(), "safety_warning": safety.strip(),
            "is_critical": False, "op_box": "", "pages": [blk.page], "image_ids": [], "needs_review": True,
            "note": "AI を使わずに切り出しました。分け方と言葉を確かめてください。", "_blocks": [blk.id],
        }
        ensure_section()["steps"].append(st)
        return st

    def split_title(body: str) -> tuple[str, str]:
        m = re.match(r"^(.{2,30}?)[。：:]\s*(.+)$", body)
        if m:
            return m.group(1), m.group(2)
        return (body[:40], body if len(body) > 40 else "")

    for blk in doc.blocks:
        text = blk.text
        if _is_heading(blk):
            if _NUM_LINE.match(text) and has_numbered:  # 番号の付いた見出し＝手順
                t, d = split_title(_NUM_PREFIX.sub("", text))
                cur_step = step(t, d, blk)
                continue
            if not title and not sections and cur_step is None:
                title = _strip_marks(text)[:80]
                continue
            if not sections and cur_step is None and _strip_marks(text)[:80] == title:
                continue  # 画面で入れた題名と同じ見出し（文書の題名）は節にしない
            if cur_sec is not None and not cur_sec["steps"] and cur_sec["title"] == "作業手順" and cur_sec["body"]:
                cur_sec["title"] = "はじめに"  # 見出しの前の前置き
            cur_sec = section(text)
            cur_step = None
            header = None
            continue
        if blk.kind == "row":
            hm = _header_map(blk.cells or [])
            if hm is not None and not _row_step(blk, None):
                header = hm
                continue
            rs = _row_step(blk, header)
            if rs is not None:
                cur_step = step(rs["title"], rs["description"], blk, rs["safety"])
                if _CRITICAL.search(rs["description"]):
                    cur_step["is_critical"] = True
                continue
        numbered = bool(_NUM_LINE.match(text)) and blk.kind != "row"
        if numbered or (not has_numbered and blk.kind in ("para", "list")):
            body = _NUM_PREFIX.sub("", text) if numbered else text
            t, d = split_title(body)
            cur_step = step(t, d, blk)
        elif cur_step is None:
            # 最初の手順より前の文：題名か、セクションの説明
            if not title and len(text) <= 40 and "。" not in text:
                title = _strip_marks(text)
            else:
                sec = ensure_section()
                sec["body"] = (sec["body"] + "\n" + text).strip()
            continue
        else:
            if _SAFETY_LINE.search(text):
                cur_step["safety_warning"] = (cur_step["safety_warning"] + " " + text).strip()
            else:
                cur_step["description"] = (cur_step["description"] + "\n" + text).strip()
            if blk.page not in cur_step["pages"]:
                cur_step["pages"].append(blk.page)
            cur_step["_blocks"].append(blk.id)
        if _CRITICAL.search(text):
            cur_step["is_critical"] = True

    # 画像：直前の文が入っている手順へ。PDF はページの中の順番で、そのページの手順へ
    block_owner = {bid: st for sec in sections for st in sec["steps"] for bid in st["_blocks"]}
    page_steps: dict[int, list[dict]] = {}
    for sec in sections:
        for st in sec["steps"]:
            for p in st["pages"]:
                page_steps.setdefault(p, []).append(st)
    for im in doc.images:
        owner = block_owner.get(im.after_block) if im.after_block else None
        if owner is None or doc.format == "pdf":
            cands = page_steps.get(im.page) or []
            if doc.format == "pdf" and im.after_block in block_owner:
                owner = block_owner[im.after_block]
            elif cands:
                owner = cands[min(im.order, len(cands) - 1)]
        if owner is not None and len(owner["image_ids"]) < MAX_IMAGES_PER_STEP:
            owner["image_ids"].append(im.id)
    for sec in sections:
        for st in sec["steps"]:
            st.pop("_blocks", None)
    sections = [s for s in sections if s["steps"] or s["body"]]
    if not title:
        title = re.sub(r"\.[a-z]+$", "", doc.filename)[:80] or "文書から作ったマニュアル"
    return {"title": title, "sections": sections, "glossary": []}


# --------------------------------------------------------------------------
# 形を確かめる
# --------------------------------------------------------------------------
def _s(v: Any, n: int) -> str:
    return " ".join(str(v or "").split())[:n] if n <= 200 else str(v or "").strip()[:n]


def validate_plan(plan: Dict[str, Any], doc: Doc, title_hint: Optional[str] = None) -> Dict[str, Any]:
    """AI・決まりのどちらの結果も、存在するページ・画像だけにそろえる。手順が無ければ ValueError。"""
    pages = {p.no for p in doc.pages}
    images = {im.id for im in doc.images}
    used: set[str] = set()
    sections: list[dict] = []
    total = 0
    for sec in plan.get("sections") or []:
        steps = []
        for st in (sec or {}).get("steps") or []:
            if total >= MAX_STEPS:
                break
            title = _s(st.get("title"), 120)
            if not title:
                continue
            img_ids = []
            for iid in st.get("image_ids") or []:
                iid = str(iid)
                if iid in images and iid not in used and len(img_ids) < MAX_IMAGES_PER_STEP:
                    used.add(iid)
                    img_ids.append(iid)
            pg = []
            for p in st.get("pages") or []:
                try:
                    p = int(p)
                except (TypeError, ValueError):
                    continue
                if p in pages and p not in pg:
                    pg.append(p)
            note = _s(st.get("note"), 200)
            needs = bool(st.get("needs_review")) or not pg
            if not pg and not note:
                note = "元のページが分かりません。文書と見比べてください。"
            steps.append({
                "title": title,
                "description": _s(st.get("description"), 3000),
                "safety_warning": _s(st.get("safety_warning"), 1000),
                "is_critical": bool(st.get("is_critical")),
                "op_box": _s(st.get("op_box"), 1000),
                "pages": pg,
                "image_ids": img_ids,
                "needs_review": needs,
                "note": note,
            })
            total += 1
        body = _s((sec or {}).get("body"), 2000)
        if steps or body:  # 手順の無い前置き（目的・準備など）も残す
            sections.append({"title": _s((sec or {}).get("title"), 120) or "作業手順",
                             "body": body, "steps": steps})
    if not any(sec["steps"] for sec in sections):
        raise ValueError("手順を1つも切り出せませんでした")
    glossary = []
    for g in plan.get("glossary") or []:
        term, definition = _s((g or {}).get("term"), 80), _s((g or {}).get("definition"), 400)
        if term and definition:
            glossary.append({"term": term, "definition": definition})
    title = _s(title_hint, 200) or _s(plan.get("title"), 200) or "文書から作ったマニュアル"
    return {
        "title": title,
        "sections": sections,
        "glossary": glossary[:60],
        "unused_images": sorted(images - used, key=lambda x: int(x[1:]) if x[1:].isdigit() else 0),
    }


def structure(doc: Doc, client=None, model: Optional[str] = None, title_hint: Optional[str] = None) -> Dict[str, Any]:
    """AI で分け、使えなければ決まりで分ける。どちらを使ったかを structured_by に入れて返す。"""
    warnings: list[str] = []
    usage = None
    if client is not None and model:
        try:
            raw = ai_structure(doc, client, model, title_hint)
            usage = raw.pop("_usage", None)
            plan = validate_plan(raw, doc, title_hint)
            plan["structured_by"] = "ai"
            plan["usage"] = usage
            plan["warnings"] = warnings
            return plan
        except Exception as exc:  # noqa: BLE001 - AI が失敗しても決まりで作る
            log.warning("ai structure failed; falling back to rules: %s", exc)
            warnings.append("AI で手順に分けられなかったため、決まり（番号・見出し）で切り出しました。")
    else:
        warnings.append("AI を使わずに（番号・見出しの決まりで）切り出しました。分け方と言葉を確かめてください。")
    plan = validate_plan(rule_structure(doc, title_hint), doc, title_hint)
    plan["structured_by"] = "rule"
    plan["usage"] = usage
    plan["warnings"] = warnings
    return plan


def dumps_for_log(plan: Dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in plan.items() if k != "sections"}, ensure_ascii=False)[:500]
