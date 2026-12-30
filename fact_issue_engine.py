# -*- coding: utf-8 -*-
"""
fact_issue_engine.py (v5.0 Strangler-Fig Compatibility Facade)
==============================================================
核心已重構為向量化低延遲套件：
- `engines.fact_kb`（白話→上位法律概念字典、1-Hop 圖譜、反事實變形規則）
- `engines.fact_reasoner`（全向量化 BM25/TF-IDF/倒排概念引擎、審查階層樹、SM-2 掌握度圖譜）

此檔僅保留極薄相容層，確保全部呼叫端與回歸測試零斷裂。
"""

from __future__ import annotations

from engines.fact_kb import (
    COLLOQUIAL_TO_LEGAL_MAP,
    COUNTERFACTUAL_MUTATIONS,
    LEGAL_ISSUE_KG,
)
from engines.fact_reasoner import (
    HybridFactIssueEngine,
    _ENGINE_LOCK,
    _char_ngrams,
    format_tree_for_mode_ans,
    format_weak_issue_prompt_for_mode_gen,
    get_due_weak_issues,
    get_fact_issue_engine,
    record_issue_mastery,
)

__all__ = [
    "COLLOQUIAL_TO_LEGAL_MAP",
    "LEGAL_ISSUE_KG",
    "COUNTERFACTUAL_MUTATIONS",
    "HybridFactIssueEngine",
    "_ENGINE_LOCK",
    "_char_ngrams",
    "format_tree_for_mode_ans",
    "format_weak_issue_prompt_for_mode_gen",
    "get_due_weak_issues",
    "get_fact_issue_engine",
    "record_issue_mastery",
]
