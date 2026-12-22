"""LogiManual logistics domain pack.

Specializes manual generation for the logistics industry
(倉庫/配送/検品/ピッキング/梱包/フォークリフト/棚卸/危険物).

Consumed by ``worker/logimanual/stages/structure.py`` via ``domain.loader``.
"""
from .loader import (  # noqa: F401
    TASK_TYPES,
    all_templates,
    detect_manual_type,
    detect_task_type,
    get_structure_instruction,
    get_system_prompt,
    load_glossary,
    load_hazards,
    load_ppe,
    load_prompt,
    load_template,
)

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
