# -*- coding: utf-8 -*-
"""Shared runtime imports, compat fallbacks, CSS, and constants for LawExamData UI."""
"""

司律手寫試卷評分、出題、考古題庫與高分擬答大師 - Web 圖形介面 (Streamlit)

支援功能：

1. 試卷評閱：多模態手寫試卷辨識與四大維度評分

2. 司律出題：一試選擇題（任意題數、答案速查表、逐題解析、實務字號）與二試實例題

3. 筆記出題：支援手寫/掃描筆記 AI 多模態視覺辨識與客製命題

4. 歷年真題庫：涵蓋台大法研所、台大轉學考、考選部司法官律師、司法特考等真題演練

5. 高分擬答：高分參考 IRAC 三段論法擬答生成

"""

import streamlit as st

import os

import urllib.request

import sys

import tempfile

from pathlib import Path


# 確保當前目錄與專案目錄位於 sys.path 最優先順位，防止 Streamlit Cloud 模組解析遺失

_cur_dir = Path(__file__).resolve().parent

for _p in [str(_cur_dir), str(_cur_dir / "code")]:

    if _p not in sys.path:
        sys.path.insert(0, _p)


# 設定頁面配置（必須為全域首個執行的 Streamlit 指令）

st.set_page_config(

    page_title="司律考試 AI 評分與命題大師",
    page_icon="⚖️",
    layout="wide"

)


# 全域主題 CSS 與閱讀字級樣式已模組化至 code/ui/styles.py（於下方載入套件後立即注入）


import hashlib
import html
import json
import logging
import re
import io
import threading
import time
import urllib.parse
import base64
import sqlite3
from typing import Any, Dict, Optional, Tuple
from PIL import Image

logger = logging.getLogger(__name__)

from config import (
    init_directories,
    get_gemini_api_key,
    get_gemini_api_key_source,
    verify_developer_password,
    safe_requests_get,
    RAW_DATA_DIR,
    DATA_DIR,
    MODE_HOME,
    MODE_TEXTBOOK,
    MODE_EVAL,
    MODE_GEN,
    MODE_BANK,
    MODE_ANS,
    MODE_SEARCH,
    MODE_QA,
    MODE_SUMMARIZER,
    MODE_SIX_CODES,
    MODE_SFT,
    MODE_INGEST,
    MODE_DEV_MANAGER,
)
from ui import (
    inject_global_styles,
    inject_reading_font_size,
    M5_SUB_ADVANCED_SEARCH,
    M5_SUB_UNIFIED_CORPUS,
    M5_SUB_HOT_SEARCH,
    M5_SUB_APPEAL_CHAIN,
    M5_SUB_ADMIN_ORDERS,
    M5_SUB_ISSUES,
    M5_SUB_DISTINGUISHING,
    M5_SUB_MODES,
    resolve_m5_sub_mode,
    sync_pending_widget_keys,
    set_pending_widget_value,
    navigate_to,
    render_study_timer_widget,
    render_exam_pacing_timer,
    render_wrong_mcq_notebook_panel,
    render_stage2_mock_arena_panel,
)

inject_global_styles()
inject_reading_font_size()

from doc_parser import parse_document, ocr_handwritten_images

from evaluator import LawExamEvaluator

from exam_generator import LawExamGenerator, load_all_existing_stage1_mcqs

from exam_bank_crawler import LawExamBankCrawler

from legal_query_engine import (

    LegalIssueQueryEngine,
    get_all_precedent_options,
    generate_judicial_search_urls,
    search_precedents_advanced,
    COMMON_CASE_WORDS,
    COURTS_TAXONOMY,
    JUDICIAL_TIME_RANGES

)


_six_codes_load_error = None

try:

    import six_codes_engine as _sce

    # 確保所有 URL 與法學結構化 HTML 渲染函式在各環境中均具備無損相容性
    if not hasattr(_sce, "get_moj_article_url"):
        def _compat_moj(law_name, article_no):
            return f"https://law.moj.gov.tw/Law/LawSearchLaw.aspx?keyword={urllib.parse.quote(str(law_name or ''))}"
        _sce.get_moj_article_url = _compat_moj
    if not hasattr(_sce, "get_ly_article_url"):
        def _compat_ly(law_name, article_no):
            clean_no = re.sub(r"[^\d\-]", "", str(article_no or ""))
            return f"https://lis.ly.gov.tw/lglawc/lawsingle?00^{urllib.parse.quote(str(law_name or ''))}^{clean_no}"
        _sce.get_ly_article_url = _compat_ly
    if not hasattr(_sce, "get_judicial_article_url"):
        def _compat_judicial(law_name="", article_no=""):
            return "https://judgment.judicial.gov.tw/FJUD/default.aspx"
        _sce.get_judicial_article_url = _compat_judicial
    if not hasattr(_sce, "get_constitutional_article_url"):
        def _compat_const(law_name="", article_no=""):
            return "https://cons.judicial.gov.tw/judgments.aspx"
        _sce.get_constitutional_article_url = _compat_const
    if not hasattr(_sce, "render_formatted_article_html"):
        def _compat_render_html(content, title=""):
            if hasattr(_sce, "render_formatted_article_quote"):
                return _sce.render_formatted_article_quote(content, title)
            return str(content or "")
        _sce.render_formatted_article_html = _compat_render_html
    SIX_CODES_TAXONOMY = getattr(_sce, "SIX_CODES_TAXONOMY", {})
    get_laws_in_branch = getattr(_sce, "get_laws_in_branch", lambda b: list(SIX_CODES_TAXONOMY.get(b, [])))
    search_articles = getattr(_sce, "search_articles", lambda *args, **kwargs: [])
    get_article_annotations = getattr(_sce, "get_article_annotations", lambda *args, **kwargs: {})
    SixCodesDeepAnnotator = getattr(_sce, "SixCodesDeepAnnotator", object)
    get_law_legislative_history = getattr(_sce, "get_law_legislative_history", lambda *args, **kwargs: {})
    get_article_legislative_details = getattr(_sce, "get_article_legislative_details", lambda *args, **kwargs: {})
    synthesize_article_legislative_details = getattr(_sce, "synthesize_article_legislative_details", lambda *args, **kwargs: {})
    fetch_and_cache_article_legislative_details = getattr(_sce, "fetch_and_cache_article_legislative_details", lambda *args, **kwargs: (False, "", ""))
    get_moj_article_url = _sce.get_moj_article_url
    get_ly_article_url = _sce.get_ly_article_url
    get_judicial_article_url = _sce.get_judicial_article_url
    get_constitutional_article_url = _sce.get_constitutional_article_url
    clear_six_codes_cache = getattr(_sce, "clear_six_codes_cache", lambda *args, **kwargs: None)
    load_six_codes_data = getattr(_sce, "load_six_codes_data", lambda *args, **kwargs: ([], {}, {}))
    format_legal_article_text = getattr(_sce, "format_legal_article_text", lambda t: str(t or ""))
    render_formatted_article_quote = getattr(_sce, "render_formatted_article_quote", lambda c, title="📜 條文全文": str(c))
    render_formatted_article_html = _sce.render_formatted_article_html
    normalize_article_no = getattr(_sce, "normalize_article_no", lambda s: re.sub(r'[第條\s]', '', str(s or '')).replace('之', '-'))
    sanitize_article_title = getattr(_sce, "sanitize_article_title", lambda t: re.sub(r'\s+', ' ', re.sub(r'條\s*條\s*', '條', re.sub(r'第\s*第\s*', '第 ', str(t or '')))).strip())
    get_law_articles = getattr(_sce, "get_law_articles", lambda *args, **kwargs: [])
    parse_article_query = getattr(_sce, "parse_article_query", lambda *args, **kwargs: ("", None, False, "", False))

except Exception as _err:

    import traceback
    _six_codes_load_error = f"{type(_err).__name__}: {_err}\n\n{traceback.format_exc()}"
    SIX_CODES_TAXONOMY = {
        "🏛️ 憲法與憲政法規": ["中華民國憲法", "中華民國憲法增修條文", "憲法訴訟法"],
        "📜 民事實體法典": ["民法", "消費者保護法", "信託法", "涉外民事法律適用法", "民法總則施行法", "民法債編施行法", "民法物權編施行法", "民法親屬編施行法", "民法繼承編施行法"],
        "⚖️ 民事程序法典": ["民事訴訟法", "民事訴訟法施行法", "家事事件法", "強制執行法", "非訟事件法", "勞動事件法"],
        "⚔️ 刑事實體法典": ["中華民國刑法", "中華民國刑法施行法", "貪污治罪條例", "毒品危害防制條例", "洗錢防制法"],
        "🛡️ 刑事程序法典": ["刑事訴訟法", "刑事訴訟法施行法", "國民法官法", "少年事件處理法", "通訊保障及監察法"],
        "🏢 公法與行政法典": ["行政程序法", "行政訴訟法", "訴願法", "國家賠償法", "行政罰法", "行政執行法", "公務員懲戒法", "公務人員保障法"],
        "💼 商事與財經法典": ["公司法", "保險法", "證券交易法", "票據法", "金融消費者保護法", "銀行法"],
        "💡 智慧財產與勞動法典": ["專利法", "商標法", "著作權法", "營業秘密法", "勞動基準法", "工會法"]
    }

    def get_laws_in_branch(b): return list(SIX_CODES_TAXONOMY.get(b, []))

    def search_articles(*args, **kwargs): return []

    def get_article_annotations(*args, **kwargs): return {}

    class SixCodesDeepAnnotator:

        def __init__(self, *args, **kwargs): pass

        def annotate_article(self, *args, **kwargs): return "六法註解暫時離線"

    def get_law_legislative_history(*args, **kwargs): return {}

    def get_article_legislative_details(*args, **kwargs): return {}

    def synthesize_article_legislative_details(*args, **kwargs): return {}

    def fetch_and_cache_article_legislative_details(law_name, article_no, content="", force_refresh=False):
        return False, "六法引擎暫時離線", f"https://law.moj.gov.tw/Law/LawSearchLaw.aspx?keyword={urllib.parse.quote(str(law_name))}"

    def get_moj_article_url(law_name, article_no):
        return f"https://law.moj.gov.tw/Law/LawSearchLaw.aspx?keyword={urllib.parse.quote(str(law_name))}"

    def get_ly_article_url(law_name, article_no):
        clean_no = re.sub(r"[^\d\-]", "", str(article_no or ""))
        return f"https://lis.ly.gov.tw/lglawc/lawsingle?00^{urllib.parse.quote(str(law_name or ''))}^{clean_no}"

    def get_judicial_article_url(law_name="", article_no=""):
        return "https://judgment.judicial.gov.tw/FJUD/default.aspx"

    def get_constitutional_article_url(law_name="", article_no=""):
        return "https://cons.judicial.gov.tw/judgments.aspx"

    def clear_six_codes_cache(*args, **kwargs): pass

    def load_six_codes_data(*args, **kwargs): return [], {}, {}

    def format_legal_article_text(t):
        if not t or not isinstance(t, str): return ""
        t = t.replace('\r\n', '\n').replace('\r', '\n')
        t = re.sub(r'(?<=[。；:：\n])\s*([一二三四五六七八九十百]+、)', r'\n  \1', t)
        return t

    def render_formatted_article_quote(c, title="📜 條文全文"):
        fmt = format_legal_article_text(c)
        lines = [f"> {l}  " for l in fmt.split('\n')]
        return f"> **{title}**：  \n" + '\n'.join(lines)

    def render_formatted_article_html(content, title=""):
        return render_formatted_article_quote(content, title)

    def normalize_article_no(ano_str):
        if not ano_str:
            return ""
        clean = re.sub(r'[第條\s]', '', str(ano_str))
        clean = clean.replace('之', '-')
        return clean

    def sanitize_article_title(title):
        if not title:
            return ""
        t = str(title).strip()
        t = re.sub(r'第\s*第\s*', '第 ', t)
        t = re.sub(r'條\s*條\s*', '條', t)
        t = re.sub(r'\s+', ' ', t).strip()
        return t

    def get_law_articles(*args, **kwargs): return []
    def parse_article_query(*args, **kwargs): return ("", None, False, "", False)


try:
    from question_bank_engine import (
        save_questions_to_pool, render_shared_question_pool_ui,
        save_community_question, get_community_questions, get_question_pool_stats,
        save_user_exam_submission, save_author_feedback, render_developer_submission_viewer_ui,
        infer_subject_from_text,
        record_wrong_mcq, mark_wrong_mcq_mastered,
        get_wrong_mcqs, get_subject_accuracy_stats,
        export_wrong_mcqs_csv,
    )
except ImportError:
    try:
        from code.question_bank_engine import (
            save_questions_to_pool, render_shared_question_pool_ui,
            save_community_question, get_community_questions, get_question_pool_stats,
            save_user_exam_submission, save_author_feedback, render_developer_submission_viewer_ui,
            infer_subject_from_text,
            record_wrong_mcq, mark_wrong_mcq_mastered,
            get_wrong_mcqs, get_subject_accuracy_stats,
            export_wrong_mcqs_csv,
        )
    except Exception:
        def save_questions_to_pool(*a, **k): return 0
        def render_shared_question_pool_ui(): pass
        def save_community_question(*a, **k): return ""
        def get_community_questions(*a, **k): return []
        def get_question_pool_stats(*a, **k): return {"total": 0, "stages": {}, "subjects": {}, "community_total": 0}
        def save_user_exam_submission(*a, **k): return ""
        def save_author_feedback(*a, **k): return 0
        def render_developer_submission_viewer_ui(): pass
        def infer_subject_from_text(*a, **k): return "法學綜合"
        def record_wrong_mcq(*a, **k): return False
        def mark_wrong_mcq_mastered(*a, **k): return False
        def get_wrong_mcqs(*a, **k): return []
        def get_subject_accuracy_stats(*a, **k): return {"total": 0, "total_records": 0, "total_unmastered": 0, "total_mastered": 0, "total_wrong_attempts": 0, "subjects": {}}
        def export_wrong_mcqs_csv(*a, **k): return ""


try:

    from community_archive_engine import (
        archive_uploaded_question,
        archive_uploaded_note,
        load_community_questions,
        load_community_notes,
        search_community_questions
    )

except Exception:

    def archive_uploaded_question(*args, **kwargs): return {"success": False}

    def archive_uploaded_note(*args, **kwargs): return {"success": False}

    def load_community_questions(*args, **kwargs): return []

    def load_community_notes(*args, **kwargs): return []

    def search_community_questions(*args, **kwargs): return []


try:

    from admin_rulings_engine import (
        get_law_key_regulations,
        get_regulation_full_details,
        get_admin_rulings_for_article,
        get_all_administrative_rulings,
        crawl_and_synthesize_admin_rulings,
        get_chorder_regulations_map
    )

except Exception:

    def get_law_key_regulations(*args, **kwargs): return []

    def get_regulation_full_details(*args, **kwargs): return {}

    def get_admin_rulings_for_article(*args, **kwargs): return []

    def get_all_administrative_rulings(*args, **kwargs): return []

    def crawl_and_synthesize_admin_rulings(*args, **kwargs): return {}

    def get_chorder_regulations_map(*args, **kwargs): return {}


try:

    from legal_summarizer_engine import (
        AILegalSummarizer,
        find_legal_doc_by_citation
    )

except Exception:

    class AILegalSummarizer:

        def __init__(self, *args, **kwargs): pass

    def find_legal_doc_by_citation(*args, **kwargs): return None


try:

    from legal_qa_engine import (
        LegalQAEngine,
        LEGAL_CONSULTATION_DOMAINS,
        USER_STANDPOINTS,
        OUTPUT_MODES,
        QUERY_TYPES,
        calculate_vehicle_depreciation,
        calculate_severance_pay,
        calculate_marital_property_division,
        calculate_inheritance_shares,
        calculate_statutory_interest,
        calculate_personal_injury_damages,
        calculate_occupational_accident_compensation,
        calculate_excessive_interest_and_penalty
    )

except Exception:

    class LegalQAEngine:

        def __init__(self, *args, **kwargs): pass
    LEGAL_CONSULTATION_DOMAINS = {}
    USER_STANDPOINTS = []
    OUTPUT_MODES = []
    QUERY_TYPES = {}

    def calculate_vehicle_depreciation(*args, **kwargs): return {}

    def calculate_severance_pay(*args, **kwargs): return {}

    def calculate_marital_property_division(*args, **kwargs): return {}

    def calculate_inheritance_shares(*args, **kwargs): return {}

    def calculate_statutory_interest(*args, **kwargs): return {}

    def calculate_personal_injury_damages(*args, **kwargs): return {}

    def calculate_occupational_accident_compensation(*args, **kwargs): return {}

    def calculate_excessive_interest_and_penalty(*args, **kwargs): return {}


try:

    from document_exporter import (
        export_evaluation_docx,
        export_evaluation_pdf,
        export_model_answer_docx,
        export_model_answer_pdf,
        export_legal_notice_docx,
        export_legal_notice_pdf,
        export_mediation_pdf,
        export_textbook_docx,
        export_textbook_pdf,
        export_mcq_exam_docx,
        export_mcq_exam_pdf,
        export_litigation_advice_docx,
        export_litigation_advice_pdf
    )

except Exception:

    def export_evaluation_docx(*args, **kwargs): return b""

    def export_evaluation_pdf(*args, **kwargs): return b""

    def export_model_answer_docx(*args, **kwargs): return b""

    def export_model_answer_pdf(*args, **kwargs): return b""

    def export_legal_notice_docx(*args, **kwargs): return b""

    def export_legal_notice_pdf(*args, **kwargs): return b""

    def export_mediation_pdf(*args, **kwargs): return b""

    def export_textbook_docx(*args, **kwargs): return b""

    def export_textbook_pdf(*args, **kwargs): return b""

    def export_mcq_exam_docx(*args, **kwargs): return b""

    def export_mcq_exam_pdf(*args, **kwargs): return b""

    def export_litigation_advice_docx(*args, **kwargs): return b""

    def export_litigation_advice_pdf(*args, **kwargs): return b""


try:

    from judicial_appeal_chain import get_appeal_chain_engine as _raw_get_appeal_chain_engine
    from legal_cross_reference_engine import get_cross_reference_engine as _raw_get_cross_reference_engine
    from judgment_summarizer import get_judgment_summarizer as _raw_get_judgment_summarizer
    from unified_legal_corpus import get_unified_corpus_engine as _raw_get_unified_corpus_engine


    @st.cache_resource

    def get_appeal_chain_engine():
        return _raw_get_appeal_chain_engine()


    @st.cache_resource

    def get_cross_reference_engine():
        return _raw_get_cross_reference_engine()


    @st.cache_resource

    def get_judgment_summarizer():
        return _raw_get_judgment_summarizer()


    @st.cache_resource

    def get_unified_corpus_engine():
        return _raw_get_unified_corpus_engine()

except Exception as _e_lawsuite:

    def get_appeal_chain_engine(): return None

    def get_cross_reference_engine(): return None

    def get_judgment_summarizer(): return None

    def get_unified_corpus_engine(): return None



try:

    from textbook_generator import (
        TextbookGenerator,
        get_available_subjects,
        get_subject_syllabus,
        get_all_topics_for_subject,
        fetch_topic_context,
        get_cached_chapter,
        get_all_cached_chapter_ids
    )

except Exception:

    class TextbookGenerator:

        def __init__(self, *args, **kwargs): pass

        def generate_chapter(self, *args, **kwargs): return {"markdown": "模組載入中...", "cached": False}

        def get_or_generate_chapter(self, *args, **kwargs): return {"markdown": "模組載入中...", "cached": False}

    def get_available_subjects(): return ["民法", "刑法", "智慧財產權法"]

    def get_subject_syllabus(s): return {}

    def get_all_topics_for_subject(s): return []

    def fetch_topic_context(t): return {}

    def get_cached_chapter(cid): return None

    def get_all_cached_chapter_ids(): return set()


try:

    from core_issues_taxonomy import (
        get_available_domains,
        get_statutes_by_domain,
        get_chapters,
        get_sections,
        get_issues
    )

except Exception:

    def get_available_domains():
        return [
            "民事財產與身分法",
            "刑事實體法",
            "公法專題",
            "民事程序法",
            "刑事程序法",
            "商事法專題",
            "智慧財產權法專題"
        ]

    def get_statutes_by_domain(d): return []

    def get_chapters(d, s): return []

    def get_sections(d, s, c): return []

    def get_issues(d, s, c, sec=""): return []


try:

    from core_issues_taxonomy import (
        get_taxonomy_chapters_for_subject,
        get_curated_issues_by_chapter
    )

except Exception:

    def get_taxonomy_chapters_for_subject(*args, **kwargs): return []

    def get_curated_issues_by_chapter(*args, **kwargs): return []

try:

    from build_million_judgments_db import MillionJudgmentsSQLiteEngine

except Exception:

    class MillionJudgmentsSQLiteEngine:

        @staticmethod
        def _unpack_gz_if_needed(db_path: Path):
            return db_path if db_path and Path(db_path).exists() else None

        @staticmethod
        def is_valid_db(db_path: Path) -> bool:
            return bool(db_path and Path(db_path).exists() and Path(db_path).stat().st_size > 4096)

        def __init__(self, *args, **kwargs):
            self.db_mode = "empty"
            self.db_title = "📂 裁判資料庫 (安全降級模式)"

        def is_available(self) -> bool:
            return False

        def get_db_info(self) -> dict:
            return {"mode": "empty", "title": self.db_title, "count": 0, "path": "", "has_shards": False, "remote_api": False}

        def get_total_count(self, *args, **kwargs) -> int:
            return 0

        def batch_upsert_records(self, records, *args, **kwargs) -> int:
            return 0

        def search_fts_and_meta(self, **kwargs):
            return []

        def find_by_citation(self, citation):
            return None

        def get_redirect_target(self, case_id: str):
            return None

        def get_full_text(self, case_id: str, shard_key: str = "") -> str:
            return ""


from mcq_bank_manager import (

    get_mcq_bank_manager,
    CORE_EXAM_SUBJECTS,
    normalize_subject_key,
    SUBJECT_ADMIN_LAW,
    SUBJECT_CIVIL_LAW,
    SUBJECT_CRIMINAL_LAW,
    SUBJECT_CONST_LAW,
    SUBJECT_CIVIL_PROC,
    SUBJECT_CRIMINAL_PROC,
    SUBJECT_COMMERCIAL_LAW

)


from import_judicial_opendata import (

    parse_official_opendata_record,
    OUTPUT_CATALOG_PATH,
    REPO_CATALOG_PATH,
    JudicialOpenDataClient

)


# 全局 SQLite 百萬大庫單例（由 services.db_service 提供並由 @st.cache_resource 管理）


# 司律考科學門體系完整分類表（涵蓋一試、二試、法研所、司法特考全領域 38+ 考科）

LAW_DOMAIN_TAXONOMY = {

    "🌟 全部學門 (跨領域綜合檢索與全考科自選)": [
        "全部科目 (跨學門全領域綜合檢索)",
        "民法 (總則/債編/物權/身分全編)",
        "民法總則 (權利主體/客體/法律行為/時效)",
        "民法債編 (契約總論/個別契約/侵權/不當得利)",
        "民法物權編 (所有權/抵押權/用益物權/占有)",
        "民法親屬與繼承編 (剩餘財產/代位繼承/特留分)",
        "民事訴訟法 (訴訟主體/訴訟標的/既判力/舉證責任)",
        "家事事件法 (婚姻事件/親子關係/保全與暫時處分)",
        "強制執行法 (金錢債權/拍賣程序/除去租賃/參與分配)",
        "仲裁法與非訟事件法",
        "刑法 (總則與分則全編)",
        "刑法總則 (構成要件/違法性/未遂犯/共犯/競合)",
        "刑法分則 (個人法益/財產犯罪/國家社會法益)",
        "特別刑法 (貪污治罪條例/洗錢防制法/毒品槍砲條例)",
        "刑事訴訟法 (強制處分/搜索羈押/科技偵查/防禦權)",
        "刑事訴訟法 (證據法則/傳聞法則/證據排除/自白)",
        "刑事訴訟法 (通常審判/上訴審/再審與非常上訴)",
        "國民法官法 (國民參與審判/卷證不併送/終局評議)",
        "憲法與人權保障 (基本權違憲審查/雙軌雙階理論)",
        "憲法訴訟法 (憲法法庭判決/裁判憲法審查/暫時處分)",
        "行政法總論 (法律保留/信賴保護/裁量瑕疵與判斷餘地)",
        "行政程序法 (行政處分附款/行政契約/法規命令)",
        "行政罰法與行政執行法 (一事不二罰/管收與即時強制)",
        "行政爭訟法 (訴願法/撤銷訴訟/課予義務訴訟/一般給付)",
        "國家賠償法與損失補償 (怠於執行職務/公共設施設置欠缺)",
        "公司法 (董事注意義務/忠實義務/股東會決議瑕疵/關係企業)",
        "證券交易法 (證券詐欺/財報不實/內線交易/操縱股價)",
        "保險法 (告知義務/複保險/保險代位/人身保險防範道德危險)",
        "票據法 (票據無因性/人之抗辯/惡意取得/空白授權)",
        "海商法與海洋法 (海上運送/船舶碰撞/共同海損/海難救助)",
        "金融消費者保護法與銀行法",
        "智慧財產權法 (專利法/商標法/著作權法/侵害救濟)",
        "營業秘密法 (合理保密措施/秘密性/惡意侵害救濟)",
        "勞動基準法與勞動契約 (勞動契約/解僱保護/離職競業禁止)",
        "集體勞工法與勞資爭議 (工會法/團體協約法/爭議行為合法性)",
        "社會保障法與社會保險法 (勞工保險/職業災害補償與保險)",
        "財稅法與納稅者權利保護 (租稅法定主義/實質課稅/推計課稅)",
        "公平交易法 (獨占/結合申報/聯合行為/不公平競爭行為)",
        "國際私法 (涉外民事法律適用法/準據法之決定/公序良俗)",
        "國際公法 (條約法/國家豁免/國際人權法/領土與管轄)",
        "土地法規與土地登記 (土地法第34條之1優先購買權/公寓大廈)",
        "其他自訂學門"
    ],
    "📜 民事實體法學門": [
        "民法 (總則/債編/物權/身分全編)",
        "民法總則 (權利主體/客體/法律行為/時效)",
        "民法債編 (契約總論/個別契約/侵權/不當得利)",
        "民法物權編 (所有權/抵押權/用益物權/占有)",
        "民法親屬與繼承編 (剩餘財產/代位繼承/特留分)",
        "消費者保護法 (定型化契約/商品責任/消保訴訟)",
        "土地法規與土地登記 (土地法第34條之1優先購買權/公寓大廈)"
    ],
    "⚖️ 民事程序法學門": [
        "民事訴訟法 (訴訟主體/訴訟標的/既判力/舉證責任)",
        "民事訴訟法 (通常審判/簡易程序/上訴審救濟)",
        "家事事件法 (婚姻事件/親子關係/保全與暫時處分)",
        "強制執行法 (金錢債權/拍賣程序/除去租賃/參與分配)",
        "仲裁法與非訟事件法"
    ],
    "⚔️ 刑事實體與程序法學門": [
        "刑法 (總則與分則全編)",
        "刑法總則 (構成要件/違法性/未遂犯/共犯/競合)",
        "刑法分則 (個人法益/財產犯罪/國家社會法益)",
        "特別刑法 (貪污治罪條例/洗錢防制法/毒品槍砲條例)",
        "刑事訴訟法 (強制處分/搜索羈押/科技偵查/防禦權)",
        "刑事訴訟法 (證據法則/傳聞法則/證據排除/自白)",
        "刑事訴訟法 (通常審判/上訴審/再審與非常上訴)",
        "國民法官法 (國民參與審判/卷證不併送/終局評議)"
    ],
    "🏛️ 公法與憲政行政法學門": [
        "憲法與人權保障 (基本權違憲審查/雙軌雙階理論)",
        "憲法訴訟法 (憲法法庭判決/裁判憲法審查/暫時處分)",
        "行政法總論 (法律保留/信賴保護/裁量瑕疵與判斷餘地)",
        "行政程序法 (行政處分附款/行政契約/法規命令)",
        "行政罰法與行政執行法 (一事不二罰/管收與即時強制)",
        "行政爭訟法 (訴願法/撤銷訴訟/課予義務訴訟/一般給付)",
        "國家賠償法與損失補償 (怠於執行職務/公共設施設置欠缺)"
    ],
    "💼 商事法與財經法學門": [
        "公司法 (董事注意義務/忠實義務/股東會決議瑕疵/關係企業)",
        "證券交易法 (證券詐欺/財報不實/內線交易/操縱股價)",
        "保險法 (告知義務/複保險/保險代位/人身保險防範道德危險)",
        "票據法 (票據無因性/人之抗辯/惡意取得/空白授權)",
        "海商法與海洋法 (海上運送/船舶碰撞/共同海損/海難救助)",
        "金融消費者保護法與銀行法"
    ],
    "🌐 專業法規與二試選試學門": [
        "智慧財產權法 (專利法/商標法/著作權法/侵害救濟)",
        "營業秘密法 (合理保密措施/秘密性/惡意侵害救濟)",
        "勞動基準法與勞動契約 (勞動契約/解僱保護/離職競業禁止)",
        "集體勞工法與勞資爭議 (工會法/團體協約法/爭議行為合法性)",
        "社會保障法與社會保險法 (勞工保險/職業災害補償與保險)",
        "財稅法與納稅者權利保護 (租稅法定主義/實質課稅/推計課稅)",
        "公平交易法 (獨占/結合申報/聯合行為/不公平競爭行為)",
        "國際私法 (涉外民事法律適用法/準據法之決定/公序良俗)",
        "國際公法 (條約法/國家豁免/國際人權法/領土與管轄)",
        "其他自訂學門"
    ]

}


# 司律高頻核心爭點與熱門考點分類表

CORE_ISSUES_TAXONOMY = {

    "民法": {
        "【民法總則・處分權限】借名登記契約性質與出名人處分效力（106年第3次民庭決議）": "借名登記契約性質、出名人處分效力與買受人善惡意受讓（最高法院106年度第3次民事庭會議決議）",
        "【民法總則・意思表示】意思表示錯誤（第88條）與受詐欺撤銷（第92條）之競合與選擇": "意思表示錯誤要件、無過失要件與受詐欺意思表示撤銷之競合與權利行使",
        "【民法總則・消滅時效】時效完成之抗辯權與民法第144條第2項之自然債務": "消滅時效抗辯權性質、時效完成後之承認、時效抗辯後債權抵銷之容許性",
        "【民法總則・行為能力】限制行為能力人無權處分與第801條善意受讓之適用": "限制行為能力人無權處分他人之物，第三人得否主張善意受讓所有權",
        "【民法債編・不完全給付】物之瑕疵擔保責任與不完全給付之競合（77年第7次決議）": "買受人物之瑕疵擔保與不完全給付加害給付之請求權競合要件與消滅時效",
        "【民法債編・租賃抵押】買賣不破租賃（第425條）於抵押權設定後租賃之除去": "租賃契約成立於抵押權設定後，拍賣程序中執行法院除去租賃權之法定要件",
        "【民法債編・侵權責任】侵權行為第184條第1項前段、後段與純粹經濟損失保護": "民法第184條各項保護客體分際、純粹經濟上損失之保護要件與過失相抵",
        "【民法債編・不當得利】非給付型不當得利之「權益歸屬說」與違法轉租利得": "非給付型不當得利之成立要件、權益歸屬侵害與所受利益之計算標準",
        "【民法債編・違約定金】違約定金之性質與民法第252條違約金酌減之類推適用": "損害賠償預額性違約金與懲罰性違約金之區辨，違約定金過高之酌減",
        "【民法物權・抵押權】抵押權之物上代位性與查封扣押時點之關係": "抵押權物上代位性之行使要件、保險金或補償金扣押時點與實行程序",
        "【民法物權・法定地上權】民法第876條法定地上權之成立要件與房屋所有權變動": "土地與房屋同屬一人後設定抵押權、嗣後轉讓時法定地上權之成立判斷",
        "【民法物權・共有物處分】土地法第34條之1共有人處分與他共有人優先購買權": "多數決處分共有物之程序、通知義務與他共有人優先購買權之債權效力",
        "【民法身分・剩餘財產】剩餘財產分配請求權（第1030條之1）扣除債務與追加": "法定財產制消滅時剩餘財產之計算、慰撫金/贈與物之扣除與追加計算",
        "【民法身分・代位繼承】代位繼承之性質（固有權說）與被代位人欠缺繼承權": "代位繼承之法律性質、代位人得否繼承被代位人喪失繼承權時之應繼分",
        "【民法身分・特留分】特留分扣減權之性質（形成權說）與消滅時效": "特留分扣減之標的、先扣遺贈後扣應繼分之次序與扣減權行使"
    },
    "民事訴訟法": {
        "【程序主體】形式當事人與實質當事人、法定訴訟擔當之主觀效力": "訴訟擔當之類型、當事人適格之判斷與確定判決對實質權利人之既判力主觀範圍",
        "【訴訟標的】舊訴訟標的理論 vs 新訴訟標的理論之實戰辨析": "訴之聲明與原因事實之特定、實體法請求權競合於判決既判力客觀範圍之遮斷",
        "【既判力】既判力客觀範圍、遮斷效（失權效）與爭點效之適用": "既判力客觀範圍限於主文、理由中實質爭點判斷之爭點效要件與前訴遮斷效",
        "【重複起訴】民事訴訟法第253條重複起訴禁止於反訴與後訴之判斷": "同一事件之判斷標準（當事人、訴訟標的、訴之聲明相同或相反）",
        "【舉證責任】舉證責任分配法則（規範說）與危險領域說、消保事件轉換": "權利發生、障礙、消滅事實之舉證責任分配與醫療過失舉證責任減輕",
        "【抗辯爭點】抵銷抗辯之既判力（第400條第2項）與抵銷順位之確定": "被告主張抵銷之成立要件、反對抗辯與抵銷額度之既判力發生時點"
    },
    "家事事件法": {
        "【程序法理】家事事件職權探知主義與處分權主義之交錯適用（第10條）": "家事甲乙丙丁類事件之程序法理交錯、職權調查之範圍與當事人處分自由界限",
        "【合併審理】婚姻無效或撤銷訴訟合併請求損害賠償與剩餘財產分配（第41條）": "家事訴訟事件與家事非訟事件之合併審查、管轄法院與審理程序之調和",
        "【保全程序】暫時處分之核發要件、審理程序與抗告救濟（第85條）": "本案給付前命給付生活費、未成年子女親權暫行處分之急速危險要件與救濟"
    },
    "強制執行法": {
        "【執行名義】公證書給付金錢執行名義之效力與債務人異議之訴（第14條）": "無實質確定力執行名義之救濟、異議事由發生時點與實體權利不存在之審查",
        "【除去負擔】抵押權人聲請拍賣抵押物，執行法院除去租賃權（第98條類推）": "抵押權設定後成立之租賃影響拍賣抵押物受償時，執行法院職權除去之法定程序",
        "【參與分配】參與分配之合法時點與無執行名義債權人參與分配之限制（第32條、第34條）": "優先受償債權人與普通債權人參與分配時點截止、逾期參與分配之法律效果"
    },
    "刑法": {
        "【刑法總則・可罰性】原因自由行為之處罰基礎與主客觀要件（第19條第3項）": "原因自由行為之例外模式與構成要件模式、故意與過失原因自由行為之論處",
        "【刑法總則・未遂犯】中止犯「出於己意」與自動性判斷（Frank公式與客觀悔悟）": "障礙未遂與中止未遂之界限、放棄犯行與積極防止結果發生之真摯努力",
        "【刑法總則・正犯共犯】共同正犯脫離與共犯關係解消（著手前後之區分）": "著手前後脫離之認定標準、物理與心理因果關係之切斷與既遂歸責",
        "【刑法總則・不作為犯】不作為犯之保證人地位與假設因果關係之認定": "作為義務之來源（危險前行為、特定保護關係）、假設因果關係之高度或然性",
        "【刑法分則・財產法益】詐欺罪「陷於錯誤」與民事債務不履行詐欺之界限": "民事債信詐欺與刑事詐欺之區別、傳遞不實資訊與處分財產之因果關係",
        "【刑法分則・財產法益】強盜罪「至使不能抗拒」與恐嚇取財罪之區辨": "客觀至使不能抗拒標準、抑制被害人意思決定自由之程度比較",
        "【刑法分則・加重詐欺】加重詐欺罪（第339條之4）三人以上與冒用公務員名義": "詐欺車手、收簿手與機房成員之共同正犯定性與加重要件該當性",
        "【刑法分則・文書法益】使公務員登載不實罪（第214條）實質審查與形式審查": "公務員實質審查權限之界限（例如戶政、地政、公司設立登記）",
        "【刑法分則・侵害財產】業務侵占罪與背信罪之競合與補充關係": "身分犯侵占持有他人之物與違反善良管理人任務損害本人利益之法條競合"
    },
    "刑事訴訟法": {
        "【強制處分】羈押要件、卷證獲知權與防禦權保障（釋字737、憲判字）": "偵查中羈押審查程序之卷證獲知權、比例原則與替代羈押處分",
        "【強制處分】搜索扣押令狀原則之例外（附帶搜索、急迫搜索、同意搜索）": "附帶搜索之範圍（身體及隨手可及處）、同意搜索之自願性審查",
        "【證據法則】傳聞法則（第159條）之適用範圍與傳聞例外之嚴格審查": "審判外陳述之傳聞定性、第159條之1至之5法定傳聞例外之操作",
        "【證據法則】違法取證之證據排除法則（第158條之4）利益權衡機制": "違反法定程序取得證據之權衡法則（人權侵害程度、違背情節、急迫性）",
        "【審判程序】公訴不可分原則與法院得否變更起訴法條（第300條）": "起訴效力所及範圍、犯罪事實之同一性判斷與罪名變更前之防禦權告知"
    },
    "國民法官法": {
        "【國民法官・選任程序】候選國民法官之消極資格審查與無理由附理由拒恐程序": "候選人隨機抽選、不公正偏頗之排除與檢辯雙方附理由及無理由拒恐之行使",
        "【國民法官・卷證不併送】起訴狀一本主義之落實與預斷排除原則之維護": "檢察官起訴不得將卷宗證物一併送交法院、預斷排除與爭點整理程序",
        "【國民法官・評議規則】終局評議之有罪表決門檻（三分之二以上且包含法官國民法官各一票）": "有罪認定之絕對多數決門檻、量刑之表決順序與不同意見處理機制"
    },
    "行政法": {
        "【核心法理】層級化法律保留原則（釋字第443號）與授權明確性要求": "干涉行政與給付行政之法律保留密度、法規命令授權明確性要件",
        "【公私法性質】公私法區分標準（二階理論、修正規律說）與政府採購爭議": "追繳押標金之定性、公立大學教師聘任契約之法律性質與爭訟途徑",
        "【行政行為】行政處分之附款要件（期限、條件、負擔）與獨立救濟": "附款之容許性與合法性、負擔之獨立撤銷訴訟要件",
        "【行政行為】行政契約與私法契約之辨識、公法給付約定之違約金效力": "行政契約之識別標準（契約標的說、目的說）、行政程序法第149條準用",
        "【行政裁量】行政裁量瑕疵（逾越、濫用、怠惰）與裁量收縮至零": "裁量瑕疵之司法審查密度、不確定法律概念與判斷餘地之審查界限",
        "【撤銷廢止】違法處分撤銷與信賴保護原則（行政程序法第117~120條）": "信賴不值得保護之消極要件、信賴利益補償與授益處分廢止（第123條）",
        "【行政救濟】課予義務訴訟與一般給付訴訟之訴訟類型選定": "拒絕處分訴訟與怠為處分訴訟之差別、訴願前置主義之遵守",
        "【行政救濟】行政訴訟停止執行之發動要件與難以回復損害之審查": "行政訴訟法第116條原處分合法性顯有疑義與重大公共利益之權衡",
        "【國家責任】國家賠償法第2條第2項怠於執行職務與公有公共設施責任": "公務員裁量收縮之怠於行使職務國賠責任、設施瑕疵之無過失責任"
    },
    "憲法": {
        "【人身自由】憲法第8條正當法律程序與法官保留原則（釋字384、憲判字）": "限制人身自由處分之法官保留、正當法律程序之實質保障",
        "【言論自由】事前限制之禁止與雙軌理論（內容管制與非內容管制）": "政治性言論與商業性言論之審查基準、違憲審查之比例原則嚴格審查",
        "【隱私權利】資訊自主權與科技偵查、GPS追蹤之憲法審查（憲判字）": "憲法第22條隱私權核心、強制採取DNA與科技偵查之法律保留與法官保留",
        "【權力分立】總統職權、行政院對立法院負責與責任政治運作": "行政院院長之任免、覆議制度之運作與行政立法制衡之界限",
        "【權力分立】國會調查權之邊界與政府官員備詢之義務範圍": "立法院調查權之權限邊界、司法特權與行政特權之保護",
        "【憲法訴訟】裁判憲法審查制度之受理要件與法規範審查分際": "憲法訴訟法第59條人民聲請裁判憲法審查之要件與基本權侵害之具體性"
    },
    "憲法訴訟法": {
        "【裁判憲審】裁判憲法審查之受理要件與基本權侵害重大性（第59條）": "具體裁判適用法規範牴觸憲法、裁判本身侵害憲法基本權之審查密度",
        "【暫時處分】憲法法庭暫時處分之核發要件與急速急迫危險防範（第43條）": "避免不可回復之重大損害、急迫必要性審查與利益衡量",
        "【判決效力】法規範違憲宣告立即失效 vs 定期失效於原因案件之再審效力": "原因案件提起再審之特別救濟、定期失效期間主管機關之過渡因應"
    },
    "公司法": {
        "【董事責任】董事之忠實義務與善良管理人注意義務（第23條第1項）": "董事責任之規範基礎、商業判斷法則（Business Judgment Rule）之適用",
        "【決議瑕疵】股東會決議瑕疵之類型（第189條得撤銷 vs 第191條無效）": "召集程序瑕疵、決議內容違反法令或章程之救濟與提訴期間",
        "【股東協議】表決權拘束契約與表決權信託之效力（第175條之1）": "股東協議之容許性與邊界、閉鎖性公司與非閉鎖性公司之適用差異",
        "【少數股東】少數股東提案權（第172條之1）與董事會實質審查權限之界限": "股東提案之法定期限、董事會剔除提案之法定事由與救濟途徑"
    },
    "證券交易法": {
        "【證券詐欺】證券詐欺（第20條第1項、第20條之1）與交易因果關係": "財報不實之重大性認定、詐欺市場理論與損害賠償計算方法",
        "【內線交易】內線交易（第157條之1）重大消息明確時點與實際知悉判斷": "重大消息成立之明確時點（重大性＋明確性）與主觀知悉之舉證",
        "【操縱股價】連續買賣與相對成交（第155條第1項第3款、第4款）主觀意圖": "抬高或壓低交易價格之誘使意圖認定標準、市場常態交易之區辨"
    },
    "保險法": {
        "【告知義務】保險法第64條據實說明義務與保險事故因果關係之抗辯": "說明義務之主客觀要件、危險估計之影響與因果關係不存在之舉證責任",
        "【複保險】複保險之適用範圍（第35~38條）是否及於人身保險之爭議": "定額給付保險與損害填補保險之區分、釋字第576號解釋意旨",
        "【保險代位】保險代位權（第53條）於人身保險與全民健保代位之適用": "保險人代位求償之標的、再保險與第三人侵權損害賠償之競合"
    },
    "票據法": {
        "【抗辯限制】票據之無因性與原因關係抗辯（票據法第13條人之抗辯）": "直接前後手間之原因關係抗辯、惡意取得票據與重大過失取得之抗辯",
        "【背書連續】背書不連續之效力與實質背書轉讓之證明責任": "執票人行使追索權之形式審查要件、形式連續與實質連續之差異",
        "【空白授權】空白授權票據之補行填載權與超越授權範圍之效力": "空白授權票據成立要件、善意執票人之保護與發票人之票據責任"
    },
    "智慧財產權法": {
        "【專利侵害】專利權均等論（Doctrine of Equivalents）與禁反言原則": "全要件原則、置換容易性判斷與申請歷史禁反言之限制",
        "【著作權利】合理使用之四大判斷基準（第65條第2項）與AI訓練著作權爭議": "利用目的與性質、著作之性質、所利用之質量與對潛在市場之影響",
        "【商標混淆】商標混淆誤認之虞審查基準（第30條第1項第10款）與權利耗盡": "商標近似程度、商品服務類似程度與真品平行輸入（水貨）之合法性",
        "【營業秘密】秘密性、經濟價值性與合理保密措施之舉證要件（第2條）": "保密條款、存取權限控管與離職員工侵害營業秘密之舉證與賠償"
    },
    "勞動法與社會法": {
        "【解僱保護】最後手段性原則與勞基法第11條第5款不能勝任工作之解僱": "考核改善期（PIP）、調職命令之合法性與雇主終止勞動契約之嚴格審查",
        "【競業禁止】離職後競業禁止條款之法定有效要件（第9條之1）與代償措施": "正當營業利益、職務接觸權限、合理限制期間地域與合理補償約定",
        "【派遣責任】要派單位與派遣事業單位之共同雇主責任與違法轉正效果": "派遣勞工之權益保障、職業災害補償責任與勞基法第17條之1",
        "【集體爭議】工會法罷工爭議行為之正當性要件與雇主民刑事責任免除": "爭議行為之發動程序（調解不成立、會員過半數同意）與誠信協商義務"
    },
    "財稅法": {
        "【實質課稅】租稅法定主義與實質課稅原則（納稅者權利保護法第7條）之衡平": "法律形式與經濟實質之落差、租稅規避之法律效果與加計利息罰鍰界限",
        "【推計課稅】推計課稅之法定要件與違章裁處罰鍰之舉證證明度要求": "帳簿憑證不全之推計標準、納稅義務人協力義務與稅捐稽徵機關調查義務",
        "【救濟程序】稅捐爭訟復查前置主義與納稅者權利保護官之介入協助": "行政救濟之復查、訴願與撤銷訴訟範圍、暫緩執行與提供擔保"
    },
    "公平交易法": {
        "【聯合行為】事業間聯合行為之推定與合意意思聯絡之舉證（第14條、第15條）": "價格卡特爾、市場分割、寬恕政策（Leniency Program）之適用",
        "【結合申報】事業結合之申報門檻（銷售金額、市占率）與整體經濟利益衡量": "水平結合與垂直結合之市場界定、結合禁止或附負擔許可之審查",
        "【概括條款】公平交易法第25條足以影響交易秩序之欺罔或顯失公平行為": "概括條款之補充性、與民事民事法不當得利或侵權行為之交錯"
    },
    "國際私法": {
        "【定性問題】涉外民商事法律適用之法規定性標準（法庭地法說 vs 個別說）": "定性之階段、先決問題（Preliminary Question）與反致（Renvoi）之適用",
        "【公序良俗】涉外民事法律適用法第8條外國法牴觸我國公序良俗之排除適用": "外國法之查明義務、適用外國法違反我國憲法基本秩序時之內國法補充",
        "【涉外婚姻】涉外涉民事婚姻之實質要件、形式要件與夫妻財產制之準據法": "第46條婚姻成立要件、反致之排除與收養涉外關係準據法"
    },
    "海商法": {
        "【海上運送】運送人法定免責事由（第69條）與堪航能力之證明義務（第62條）": "船舶堪航能力之注意義務、航行過失與商業過失之劃分",
        "【海損救助】共同海損（General Average）之成立要件與各方分攤比例計算": "共同危險、有意而合理之處分或犧牲、海損理算與救助報酬"
    }

}


def get_subject_topics_taxonomy(subject_name: str) -> dict:
    """委派至 core_issues_taxonomy.get_subject_topics_taxonomy 單一真源。"""
    from core_issues_taxonomy import get_subject_topics_taxonomy as _core_get_taxonomy
    return _core_get_taxonomy(subject_name)
