"""Logistics domain pack loader.

Importable helpers consumed by ``worker/logimanual/stages/structure.py``::

    from domain.loader import (
        detect_task_type, load_template, load_prompt,
        get_system_prompt, get_structure_instruction,
        load_glossary, load_ppe, load_hazards,
    )

All filesystem paths resolve relative to *this* file, so the pack is
relocatable regardless of the worker's CWD. YAML parsing uses PyYAML
(see ``domain/requirements.txt``).
"""
from __future__ import annotations

import functools
from pathlib import Path
from typing import Dict, List, Optional

import yaml

# ---- paths (relative to this file) -----------------------------------------
_HERE = Path(__file__).resolve().parent
_PROMPTS_DIR = _HERE / "prompts"
_TEMPLATES_DIR = _HERE / "templates"
_SAFETY_DIR = _HERE / "safety"
_GLOSSARY_DIR = _HERE / "glossary"

# Valid manual types and the prompt file that backs each.
_PROMPT_FILES = {
    "screen": _PROMPTS_DIR / "screen_recording.md",
    "fieldwork": _PROMPTS_DIR / "fieldwork.md",
}

# Known task-type keys (one YAML template each).
TASK_TYPES: List[str] = [
    "receiving_inspection",
    "picking",
    "packing",
    "shipping_loading",
    "forklift",
    "stocktaking",
    "labeling",
    "hazmat",
]


# ---- low-level readers (cached) --------------------------------------------
def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@functools.lru_cache(maxsize=64)
def _read_yaml(path_str: str) -> dict:
    with open(path_str, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data or {}


# ---- prompts ---------------------------------------------------------------
def get_system_prompt() -> str:
    """System role + auto task-type detection logic."""
    return _read_text(_PROMPTS_DIR / "system.md")


def get_structure_instruction() -> str:
    """The exact instruction + STRICT JSON OUTPUT SCHEMA the LLM must emit."""
    return _read_text(_PROMPTS_DIR / "structure_instruction.md")


def load_prompt(manual_type: str) -> str:
    """Return a prompt body by key.

    Primary use: ``manual_type`` is ``"screen"`` or ``"fieldwork"`` and returns
    the manual-type-specific prompt. As a convenience for callers that load
    prompts by file name, ``"system"`` and ``"structure_instruction"`` are also
    accepted aliases for the corresponding markdown files.
    """
    key = (manual_type or "").strip().lower()
    path = _PROMPT_FILES.get(key)
    if path is None and key in ("system", "structure_instruction"):
        path = _PROMPTS_DIR / f"{key}.md"
    if path is None:
        raise ValueError(
            f"unknown prompt key {manual_type!r}; expected 'screen', 'fieldwork', "
            "'system', or 'structure_instruction'"
        )
    return _read_text(path)


# ---- templates -------------------------------------------------------------
@functools.lru_cache(maxsize=32)
def load_template(key: str) -> dict:
    """Load a single task template by key (e.g. ``"picking"``)."""
    path = _TEMPLATES_DIR / f"{key}.yaml"
    if not path.exists():
        raise KeyError(f"unknown task template: {key!r}")
    return _read_yaml(str(path))


def all_templates() -> Dict[str, dict]:
    """Return every task template keyed by its ``key`` field."""
    return {k: load_template(k) for k in TASK_TYPES}


# ---- detection -------------------------------------------------------------
def _score_template(tpl: dict, haystack: str) -> int:
    """Weighted keyword score for one template against lowercased text."""
    score = 0
    for kw in (tpl.get("detection") or {}).get("keywords", []):
        word = str(kw.get("word", "")).strip()
        if not word:
            continue
        weight = int(kw.get("weight", 1))
        if word.lower() in haystack:
            score += weight
    return score


# Templates whose default manual_type is fieldwork win ties (safety-first).
def _tie_break_rank(key: str) -> int:
    tpl = load_template(key)
    mt = str(tpl.get("manual_type", "")).lower()
    # hazmat is the highest safety requirement, then other fieldwork, then screen.
    if key == "hazmat":
        return 2
    if mt == "fieldwork":
        return 1
    return 0


def detect_task_type(transcript_text: str) -> Optional[str]:
    """Pick the best-matching task-type key from transcript/OCR text.

    Returns the key with the highest weighted keyword score. On a tie the
    higher safety-requirement template wins (hazmat > fieldwork > screen).
    Returns ``None`` when nothing matches (caller should fall back to a
    generic screen/fieldwork prompt).
    """
    haystack = (transcript_text or "").lower()
    if not haystack.strip():
        return None

    best_key: Optional[str] = None
    best_score = 0
    best_rank = -1
    for key in TASK_TYPES:
        tpl = load_template(key)
        score = _score_template(tpl, haystack)
        if score <= 0:
            continue
        rank = _tie_break_rank(key)
        if score > best_score or (score == best_score and rank > best_rank):
            best_key, best_score, best_rank = key, score, rank
    return best_key


def detect_manual_type(transcript_text: str) -> str:
    """Decide ``screen`` vs ``fieldwork`` from text signals (safety-first).

    Any clear physical-work signal forces ``fieldwork``; otherwise if screen
    signals are present, ``screen``; default ``fieldwork``.
    """
    h = (transcript_text or "").lower()

    fieldwork_signals = [
        "危険", "挟まれ", "転倒", "墜落", "落下", "腰", "ヘルメット", "安全靴",
        "保護具", "フォークリフト", "パレット", "カゴ車", "ネステナー", "台車",
        "持ち上げ", "積み", "荷崩れ", "通路", "動線", "封かん", "梱包", "危険物",
    ]
    screen_signals = [
        "クリック", "タップ", "入力", "ログイン", "画面", "メニュー", "ボタン",
        "一覧", "登録", "検索", "wms", "在庫管理システム", "ハンディ", "端末",
        "ダイアログ", "ウィンドウ", "enter",
    ]

    if any(s in h for s in fieldwork_signals):
        return "fieldwork"
    if any(s in h for s in screen_signals):
        return "screen"
    return "fieldwork"


# ---- safety & glossary -----------------------------------------------------
def load_ppe() -> List[dict]:
    """PPE catalog entries."""
    return _read_yaml(str(_SAFETY_DIR / "ppe.yaml")).get("ppe", [])


def load_hazards() -> List[dict]:
    """Hazard catalog entries (with danger-overlay guidance)."""
    return _read_yaml(str(_SAFETY_DIR / "hazards.yaml")).get("hazards", [])


def load_glossary() -> List[dict]:
    """Logistics glossary terms: ``[{term, definition}, ...]``."""
    return _read_yaml(str(_GLOSSARY_DIR / "logistics_terms.yaml")).get("terms", [])


__all__ = [
    "TASK_TYPES",
    "detect_task_type",
    "detect_manual_type",
    "load_template",
    "all_templates",
    "load_prompt",
    "get_system_prompt",
    "get_structure_instruction",
    "load_glossary",
    "load_ppe",
    "load_hazards",
]
