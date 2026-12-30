# -*- coding: utf-8 -*-
"""
jurisprudence_evolution.py (v5.0 Strangler-Fig Compatibility Facade)
====================================================================
核心已遷入 `engines.evolution_engine`。
"""

from __future__ import annotations

from engines.evolution_engine import (
    WARNING_BADGE_TEXT,
    _KNOWN_LANDMARK_SHIFTS,
    _classify_stance,
    _is_unification_node,
    _norm_date_key,
    _slim_node,
    build_evolution_timeline,
    get_statute_evolution_report,
)

__all__ = [
    "WARNING_BADGE_TEXT",
    "_KNOWN_LANDMARK_SHIFTS",
    "_classify_stance",
    "_is_unification_node",
    "_norm_date_key",
    "_slim_node",
    "build_evolution_timeline",
    "get_statute_evolution_report",
]
