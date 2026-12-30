# -*- coding: utf-8 -*-
"""Facade re-exporting cohesive shared UI modules (Part E-4 modular split)."""
from views.shared_entities import (
    extract_legal_entities,
    get_semantic_file_name,
    is_developer,
    render_citation_quick_cards,
    render_clickable_legal_entities,
    render_developer_pdf_action_bar,
    render_lawsource_judgment_card,
)
from views.shared_textbook import (
    _clear_stage1_exam_answers,
    render_textbook_learning_view,
)
from views.shared_ingest import (
    render_judgements_ingest_view,
)

__all__ = [
    "extract_legal_entities",
    "get_semantic_file_name",
    "is_developer",
    "render_citation_quick_cards",
    "render_clickable_legal_entities",
    "render_developer_pdf_action_bar",
    "render_lawsource_judgment_card",
    "_clear_stage1_exam_answers",
    "render_textbook_learning_view",
    "render_judgements_ingest_view",
]
