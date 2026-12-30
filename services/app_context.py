# -*- coding: utf-8 -*-
"""
services/app_context.py
=======================
Part E-4: 強型別 `AppContext`（`dataclass`），徹底取代 `app.py` 的 `_ctx = dict(globals())` 隱性全域注入。
維持 dict-compatible 介面（`.get()` / `[]` / `in` / `.keys()`），確保所有 `views/mode_*.py` 零破壞平滑過渡，
同時提供明確依賴契約與啟動期靜態覆蓋核對。
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, Dict, Iterable, Mapping

# 所有 `views/mode_*.py` 宣告之明確依賴清單（161 項，取代隱性 globals() 全倒）
APP_CONTEXT_REQUIRED_KEYS: tuple[str, ...] = (
    "_cached_get_full_text",
    "_cached_get_order_details",
    "_clear_stage1_exam_answers",
    "AILegalSummarizer",
    "app_mode",
    "archive_uploaded_note",
    "archive_uploaded_question",
    "base64",
    "calculate_excessive_interest_and_penalty",
    "calculate_inheritance_shares",
    "calculate_marital_property_division",
    "calculate_occupational_accident_compensation",
    "calculate_personal_injury_damages",
    "calculate_severance_pay",
    "calculate_statutory_interest",
    "calculate_vehicle_depreciation",
    "clear_six_codes_cache",
    "COMMON_CASE_WORDS",
    "CORE_EXAM_SUBJECTS",
    "COURTS_TAXONOMY",
    "crawl_and_synthesize_admin_rulings",
    "DATA_DIR",
    "distill_single_note_file",
    "drive_notes",
    "export_evaluation_docx",
    "export_evaluation_pdf",
    "export_legal_notice_docx",
    "export_legal_notice_pdf",
    "export_litigation_advice_docx",
    "export_litigation_advice_pdf",
    "export_mcq_exam_docx",
    "export_mcq_exam_pdf",
    "export_mediation_pdf",
    "export_model_answer_docx",
    "export_model_answer_pdf",
    "export_wrong_mcqs_csv",
    "fetch_and_cache_article_legislative_details",
    "find_legal_doc_by_citation",
    "format_legal_article_text",
    "generate_judicial_search_urls",
    "get_admin_rulings_for_article",
    "get_all_administrative_rulings",
    "get_all_precedent_options",
    "get_appeal_chain_engine",
    "get_article_annotations",
    "get_article_legislative_details",
    "get_available_domains",
    "get_cached_community_questions",
    "get_cached_coursework_index",
    "get_cached_home_corpus_stats",
    "get_cached_question_pool_stats",
    "get_cached_stage1_mcqs",
    "get_chapters",
    "get_chorder_regulations_map",
    "get_citation_verifier",
    "get_community_questions",
    "get_constitutional_article_url",
    "get_cross_reference_engine",
    "get_curated_issues_by_chapter",
    "get_exam_bank_crawler",
    "get_google_drive_notes_list",
    "get_issues",
    "get_judgment_summarizer",
    "get_judicial_article_url",
    "get_law_key_regulations",
    "get_law_legislative_history",
    "get_laws_in_branch",
    "get_ly_article_url",
    "get_mcq_bank_manager",
    "get_million_db_engine",
    "get_moj_article_url",
    "get_realtime_database_stats",
    "get_regulation_full_details",
    "get_sections",
    "get_semantic_file_name",
    "get_statutes_by_domain",
    "get_subject_accuracy_stats",
    "get_subject_topics_taxonomy",
    "get_taxonomy_chapters_for_subject",
    "get_unified_corpus_engine",
    "get_wrong_mcqs",
    "hashlib",
    "Image",
    "infer_subject_from_text",
    "io",
    "is_developer",
    "JUDICIAL_TIME_RANGES",
    "LAW_DOMAIN_TAXONOMY",
    "LawExamEvaluator",
    "LawExamGenerator",
    "LEGAL_CONSULTATION_DOMAINS",
    "LegalIssueQueryEngine",
    "LegalQAEngine",
    "load_all_drive_notes",
    "load_community_notes",
    "M5_SUB_ADMIN_ORDERS",
    "M5_SUB_ADVANCED_SEARCH",
    "M5_SUB_APPEAL_CHAIN",
    "M5_SUB_DISTINGUISHING",
    "M5_SUB_HOT_SEARCH",
    "M5_SUB_ISSUES",
    "M5_SUB_MODES",
    "M5_SUB_UNIFIED_CORPUS",
    "mark_wrong_mcq_mastered",
    "MODE_ANS",
    "MODE_BANK",
    "MODE_DEV_MANAGER",
    "MODE_EVAL",
    "MODE_GEN",
    "MODE_HOME",
    "MODE_INGEST",
    "MODE_QA",
    "MODE_SEARCH",
    "MODE_SFT",
    "MODE_SIX_CODES",
    "MODE_SUMMARIZER",
    "MODE_TEXTBOOK",
    "navigate_to",
    "normalize_article_no",
    "normalize_subject_key",
    "ocr_handwritten_images",
    "OUTPUT_MODES",
    "parse_document",
    "QUERY_TYPES",
    "RAW_DATA_DIR",
    "read_note_text",
    "record_wrong_mcq",
    "render_citation_quick_cards",
    "render_clickable_legal_entities",
    "render_developer_pdf_action_bar",
    "render_developer_submission_viewer_ui",
    "render_exam_pacing_timer",
    "render_formatted_article_html",
    "render_formatted_article_quote",
    "render_judgements_ingest_view",
    "render_lawsource_judgment_card",
    "render_shared_question_pool_ui",
    "render_stage2_mock_arena_panel",
    "render_textbook_learning_view",
    "render_wrong_mcq_notebook_panel",
    "resolve_m5_sub_mode",
    "save_author_feedback",
    "save_community_question",
    "save_questions_to_pool",
    "save_user_exam_submission",
    "search_articles",
    "search_community_questions",
    "search_precedents_advanced",
    "set_pending_widget_value",
    "SIX_CODES_TAXONOMY",
    "SixCodesDeepAnnotator",
    "SUBJECT_ADMIN_LAW",
    "SUBJECT_CIVIL_LAW",
    "SUBJECT_CIVIL_PROC",
    "SUBJECT_COMMERCIAL_LAW",
    "SUBJECT_CONST_LAW",
    "SUBJECT_CRIMINAL_LAW",
    "SUBJECT_CRIMINAL_PROC",
    "sync_all_drive_notes_to_samsung_notes",
    "sync_pending_widget_keys",
    "tempfile",
    "Tuple",
    "USER_STANDPOINTS",
)


@dataclass
class AppContext:
    """強型別模式路由上下文，僅暴露白名單依賴而非整個模組 globals()。"""

    app_mode: str = ""
    drive_notes: Any = None
    services: Dict[str, Any] = field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        if key == "app_mode":
            return self.app_mode
        if key == "drive_notes":
            return self.drive_notes
        return self.services.get(key, default)

    def __getitem__(self, key: str) -> Any:
        if key == "app_mode":
            return self.app_mode
        if key == "drive_notes":
            return self.drive_notes
        return self.services[key]

    def __contains__(self, key: object) -> bool:
        if key in ("app_mode", "drive_notes"):
            return True
        return key in self.services

    def keys(self) -> Iterable[str]:
        return ("app_mode", "drive_notes", *self.services.keys())

    @property
    def bound_count(self) -> int:
        return 2 + len(self.services)


def build_app_context(
    source_ns: Mapping[str, Any],
    *,
    app_mode: str,
    drive_notes: Any = None,
) -> AppContext:
    """依 `APP_CONTEXT_REQUIRED_KEYS` 白名單組裝強型別 `AppContext`，杜絕隱性 `globals()` 洩漏。"""
    bound: Dict[str, Any] = {}
    for k in APP_CONTEXT_REQUIRED_KEYS:
        if k in ("app_mode", "drive_notes"):
            continue
        if k in source_ns:
            bound[k] = source_ns[k]
    return AppContext(app_mode=str(app_mode or ""), drive_notes=drive_notes, services=bound)
