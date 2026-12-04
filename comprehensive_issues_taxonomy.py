# -*- coding: utf-8 -*-
"""
Backward-compatible re-export shim (Patch v27 Consolidation).
All massive taxonomy query functions now live in `core_issues_taxonomy.py`.
"""
from core_issues_taxonomy import (
    _load_massive_taxonomy,
    get_available_domains,
    get_statutes_by_domain,
    get_chapters,
    get_sections,
    get_issues,
    get_massive_taxonomy_chapters,
    get_massive_issues_by_section,
    get_all_issues_flat_for_subject,
)

__all__ = [
    "_load_massive_taxonomy",
    "get_available_domains",
    "get_statutes_by_domain",
    "get_chapters",
    "get_sections",
    "get_issues",
    "get_massive_taxonomy_chapters",
    "get_massive_issues_by_section",
    "get_all_issues_flat_for_subject",
]
