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



def render_citation_quick_cards(citations: list, key_prefix: str = "cit_cards"):

    """

    Lawsnote / 七法 (Laws.club) 水準之裁判案號互動快顯卡片與一鍵標準法學引註複製元件。

    支援：司法院正本檢索、全篇判旨展開閱讀、一鍵站內裁判精鍊、歷審脈絡鏈溯源與字號引註複製。

    """

    if not citations:

        return

    st.markdown("##### 🏛️ 引用裁判案號與司法權威先例互動卡片 (Lawsnote-grade Citation Cards)")

    for idx, cit in enumerate(citations):

        case_id = cit.get("official_case_id") or cit.get("case_id") or cit.get("raw") or "裁判案號"

        is_verified = cit.get("verified", False) or cit.get("is_verified", False)

        court = cit.get("court") or ("最高法院" if any(k in case_id for k in ["台上", "台抗", "台非", "台聲"]) else "司法院")

        holding = cit.get("holding") or cit.get("match_details", "")

        official_url = cit.get("external_url") or cit.get("official_url") or "https://judgment.judicial.gov.tw/FJUD/default.aspx"

        status_badge = "🟢 司法院實體裁判庫已核驗" if is_verified else "⚠️ 非大庫典型案號 (防偽查核中)"

        badge_bg = "#f0fdf4" if is_verified else "#fffbeb"

        badge_border = "#86efac" if is_verified else "#fde68a"

        badge_text = "#15803d" if is_verified else "#b45309"

        std_ref = f"{court} {case_id}" if not case_id.startswith(court) else case_id



        with st.container(border=True):

            head_col1, head_col2 = st.columns([3, 1.2])

            with head_col1:

                st.markdown(

                    f"""<div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 6px;">

                        <span style="background-color: #1e3a8a; color: white; padding: 2px 8px; border-radius: 4px; font-size: 0.82rem; font-weight: bold;">{html.escape(str(court or ""), quote=True)}</span>

                        <span style="font-size: 1.05rem; font-weight: bold; color: #0f172a;">{html.escape(str(case_id or ""), quote=True)}</span>

                        <span style="background-color: {badge_bg}; color: {badge_text}; border: 1px solid {badge_border}; padding: 2px 8px; border-radius: 12px; font-size: 0.78rem;">{html.escape(str(status_badge or ""), quote=True)}</span>

                    </div>""",

                    unsafe_allow_html=True

                )

            with head_col2:

                st.link_button("🔗 司法院正本檢索", official_url, width="stretch")



            if holding and holding not in ["權威裁判", "權威指標判旨"]:

                if len(holding) > 160:

                    st.caption(f"📜 **判旨要點**：{holding[:160]}...")

                    with st.expander("📖 查看完整裁判要旨全文", expanded=False):

                        st.write(holding)

                else:

                    st.caption(f"📜 **判旨要點**：{holding}")



            # 跨模組直通導航與引註複製列 (Lawsnote 級互聯網絡)

            act_c1, act_c2, act_c3 = st.columns([1.2, 1.2, 1.6])

            with act_c1:
                if st.button("📑 快速精鍊此案", key=f"btn_card_sum_{key_prefix}_{idx}", width="stretch"):
                    st.session_state["sum_citation_search"] = std_ref
                    st.session_state["citation_rev"] = st.session_state.get("citation_rev", 0) + 1
                    st.session_state["sum_input_title"] = std_ref
                    st.session_state["sum_input_text"] = ""
                    st.session_state.pop("last_ai_sum_res", None)
                    navigate_to(MODE_SUMMARIZER)
            with act_c2:
                if st.button("🌿 歷審脈絡溯源", key=f"btn_card_hist_{key_prefix}_{idx}", width="stretch"):
                    navigate_to(
                        MODE_SEARCH,
                        sub_mode=M5_SUB_APPEAL_CHAIN,
                        pending_widgets={"inp_history_case_id": std_ref},
                        extra_state={
                            "target_history_case_id": std_ref,
                            "history_auto_exec": True,
                        },
                    )
            with act_c3:
                st.code(std_ref, language="text")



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



# 全局 SQLite 百萬大庫單例（嚴格由 @st.cache_resource 管理，清除快取後即重新初始化）
@st.cache_resource
@st.cache_data(ttl=300, show_spinner=False)
def _cached_get_full_text(case_id: str, shard_key: str = "") -> str:
    """快取單一裁判全文查詢，避免 MODE_SEARCH 單次 rerun 重複觸發 N+1 SQLite 讀取。"""
    if not case_id:
        return ""
    try:
        return get_million_db_engine().get_full_text(case_id, shard_key) or ""
    except Exception:
        return ""


@st.cache_data(ttl=600, show_spinner=False)
def _cached_get_order_details(order_name: str) -> dict:
    """快取行政法規命令全文詳情，避免分頁與篩選互動時重複查詢 20 筆命令。"""
    if not order_name:
        return {}
    try:
        res = get_cross_reference_engine().get_order_details(order_name)
        return res if isinstance(res, dict) else {}
    except Exception:
        return {}


def get_million_db_engine():
    try:
        return MillionJudgmentsSQLiteEngine()
    except Exception as _eng_err:
        logger.warning("MillionJudgmentsSQLiteEngine init fallback: %s", _eng_err)
        class DummyEngine:
            def get_total_count(self) -> int: return 0
            def batch_upsert_records(self, records, *args, **kwargs) -> int: return 0
            def search_fts_and_meta(self, **kwargs): return []
            def find_by_citation(self, citation): return None
            def get_full_text(self, case_id: str, shard_key: str = "") -> str: return ""
            def get_official_url(self, case_id: str = "", jid: str = "") -> str:
                jid_clean = re.sub(r"\s+", "", str(jid or "")).strip()
                if jid_clean and "," in jid_clean and len(jid_clean.split(",")) >= 4:
                    return f"https://judgment.judicial.gov.tw/FJUD/data.aspx?ty=JD&id={jid_clean}"
                return "https://judgment.judicial.gov.tw/FJUD/default.aspx"
            def get_db_info(self) -> dict:
                return {"mode": "none", "title": "📂 裁判資料庫 (尚未建立或空庫)", "count": 0, "path": "", "has_shards": False}
        return DummyEngine()





class JudicialBatchMonthCrawler:

    """

    司法院裁判書開放平臺月份資料集全自動爬蟲與下載引擎

    支援：

    1. 透過會員帳密換取 Token (https://opendata.judicial.gov.tw/api/MemberTokens)

    2. 自動檢索取得官方全年度、各月份之裁判打包資料集清單 (7Z / RAR / ZIP)

    3. 全自動依所選月份/年度批次串流下載，並解壓縮寫入本地大庫 (免手動打案號)

    """

    AUTH_URL = "https://opendata.judicial.gov.tw/api/MemberTokens"

    CATEGORIES_URL = "https://opendata.judicial.gov.tw/data/api/rest/categories"

    

    def __init__(self, account: str = "", password: str = ""):

        self.account = account.strip()

        self.password = password.strip()

        self.token = ""



    def login(self, account: str = None, password: str = None):

        import requests

        acc = (account or self.account or "").strip()

        pwd = (password or self.password or "").strip()

        if not acc or not pwd:

            return {"success": False, "error": "帳號或密碼不可為空"}

        

        headers = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}

        try:

            resp = requests.post(self.AUTH_URL, headers=headers, json={"memberAccount": acc, "pwd": pwd}, timeout=15, verify=True)

            if resp.status_code == 200:

                data = resp.json()

                tk = data.get("token") or data.get("Token")

                if tk:

                    self.token = tk

                    self.account = acc

                    self.password = pwd

                    return {"success": True, "token": tk, "expires": data.get("expires")}

                return {"success": False, "error": data.get("message") or "帳號或密碼錯誤"}

            return {"success": False, "error": f"HTTP {resp.status_code}: {resp.text[:150]}"}

        except Exception as e:

            return {"success": False, "error": f"連線至開放平臺登入失敗: {e}"}



    def fetch_available_month_datasets(self, token: str = None):

        """爬取所有可用之月份裁判資料集清單"""

        tk = token or self.token

        headers = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}

        if tk:

            headers["Authorization"] = f"Bearer {tk}"

            

        try:

            r_cat = safe_requests_get(self.CATEGORIES_URL, headers=headers, timeout=15)

            cats = r_cat.json() if r_cat.status_code == 200 else [{"categoryNo": "001"}]

            datasets = []

            for c in cats:

                c_no = c.get("categoryNo")

                if not c_no: continue

                r_res = safe_requests_get(f"https://opendata.judicial.gov.tw/data/api/rest/categories/{c_no}/resources", headers=headers, timeout=20)

                if r_res.status_code == 200 and isinstance(r_res.json(), list):

                    for res_item in r_res.json():

                        title = res_item.get("resourceName") or res_item.get("title") or ""

                        res_id = res_item.get("resourceId") or res_item.get("id")

                        if not res_id: continue

                        r_fs = safe_requests_get(f"https://opendata.judicial.gov.tw/data/api/rest/resources/{res_id}/filesets", headers=headers, timeout=20)

                        if r_fs.status_code == 200 and isinstance(r_fs.json(), list):

                            for fs in r_fs.json():

                                fs_title = fs.get("filesetName") or fs.get("title") or title

                                fs_id = fs.get("filesetId") or fs.get("id")

                                fs_desc = fs.get("description") or ""

                                fs_format = fs.get("fileFormat") or "ZIP/RAR"

                                datasets.append({

                                    "resourceId": res_id,

                                    "fileSetId": fs_id,

                                    "title": fs_title,

                                    "desc": fs_desc,

                                    "format": fs_format,

                                    "download_url": f"https://opendata.judicial.gov.tw/api/FilesetLists/{fs_id}/file"

                                })

            return {"success": True, "datasets": datasets}

        except Exception as e:

            return {"success": False, "error": str(e), "datasets": []}



    def download_and_ingest_dataset(self, file_set_id: int, title: str = "", token: str = None, progress_cb = None):

        """自動下載指定月份壓縮包並解壓匯入大庫（具備 Magic Bytes 自動偵測、Token 錯誤識別與大小寫副檔名相容）"""

        import tempfile

        tk = token or self.token

        headers = {"User-Agent": "Mozilla/5.0"}

        if tk:

            headers["Authorization"] = f"Bearer {tk}"

            

        url = f"https://opendata.judicial.gov.tw/api/FilesetLists/{file_set_id}/file"

        td_obj = None

        try:

            resp = safe_requests_get(url, headers=headers, stream=True, timeout=180)

            if resp.status_code != 200:

                return {"success": False, "error": f"司法院檔案下載端點回應錯誤 (HTTP {resp.status_code})，可能 Token 已過期或資料集無權限"}

            

            chunk_iter = resp.iter_content(chunk_size=1024*1024)

            try:

                first_chunk = next(chunk_iter)

            except StopIteration:

                return {"success": False, "error": "司法院伺服器回傳空內容 (0 bytes)"}

            

            # 1. 檢測是否為 JSON 錯誤訊息 (如 Token 失效/伺服器錯誤)

            first_trimmed = first_chunk.strip()

            if first_trimmed.startswith(b"{") or first_trimmed.startswith(b"["):

                try:

                    err_obj = json.loads(first_chunk.decode("utf-8", errors="ignore"))

                    err_msg = err_obj.get("message") or err_obj.get("error") or err_obj.get("Message") or str(err_obj)

                    return {"success": False, "error": f"司法院 API 回應錯誤（可能 Token 已過期，請重新測試換取 Token）：{err_msg}"}

                except Exception:

                    pass

            

            # 2. 檢測是否為 HTML 網頁

            if first_trimmed.startswith(b"<!") or first_trimmed.startswith(b"<html") or first_trimmed.startswith(b"<HTML"):

                return {"success": False, "error": "司法院伺服器回傳 HTML 網頁而非檔案，可能為 API 存取權限受限或需重新登入會員"}



            # 3. 依據 Magic Bytes 與 Content-Disposition 自動識別真實壓縮格式

            real_ext = ".7z"

            if first_chunk.startswith(b"PK\x03\x04"):

                real_ext = ".zip"

            elif first_chunk.startswith(b"Rar!\x1a\x07"):

                real_ext = ".rar"

            elif first_chunk.startswith(b"7z\xbc\xaf\x27\x1c"):

                real_ext = ".7z"

            else:

                cd = resp.headers.get("Content-Disposition", "")

                if ".rar" in cd.lower(): real_ext = ".rar"

                elif ".zip" in cd.lower(): real_ext = ".zip"

                elif ".7z" in cd.lower(): real_ext = ".7z"

                

            td_obj = tempfile.TemporaryDirectory()

            td = td_obj.name

            archive_path = Path(td) / f"dataset_{file_set_id}{real_ext}"

            with open(archive_path, "wb") as f_out:

                f_out.write(first_chunk)

                downloaded = len(first_chunk)

                if progress_cb:

                    progress_cb(downloaded)

                for chunk in chunk_iter:

                    if chunk:

                        f_out.write(chunk)

                        downloaded += len(chunk)

                        if progress_cb:

                            progress_cb(downloaded)

                            

            # 採用超低記憶體串流寫入 SQLite 大庫 (杜絕 OOM 崩潰)

            from ingest_opendata_lowmem import low_memory_ingest

            ingest_res = low_memory_ingest(archive_path, batch_size=50)

            if not ingest_res.get("success"):

                return {"success": False, "error": ingest_res.get("error", "串流解壓入庫失敗")}



            added = ingest_res.get("added", 0)

            total = ingest_res.get("total_in_db", 0)

            return {"success": True, "added": added, "total": total, "format": real_ext}

        except Exception as e:

            return {"success": False, "error": f"下載或匯入異常: {e}"}

        finally:

            if td_obj is not None:

                try:

                    td_obj.cleanup()
                except Exception:
                    pass

# 頁面配置已於檔案開頭最優先初始化完成 (st.set_page_config)
init_directories()

# 若六法全書或底層模組在 Streamlit Cloud 遭遇載入異常，於此主動向使用者呈現未遮蔽診斷訊息
if _six_codes_load_error:
    st.error("⚠️ **【六法引擎自動安全防護已啟動】**：`six_codes_engine` 模組載入遭遇異常，系統已自動啟用安全模式以維持全部核心功能運作。")
    with st.expander("🔍 查看詳細系統診斷日誌"):
        st.code(_six_codes_load_error)

try:
    from ingest_user_notes_to_sft import (
        get_google_drive_notes_list,
        read_note_text,
        sync_all_drive_notes_to_samsung_notes,
        distill_single_note_file
    )
except ImportError:
    try:
        import ingest_user_notes_to_sft as _iun
        get_google_drive_notes_list = getattr(_iun, "get_google_drive_notes_list", lambda: [])
        read_note_text = getattr(_iun, "read_note_text", lambda p, **kw: "")
        sync_all_drive_notes_to_samsung_notes = getattr(_iun, "sync_all_drive_notes_to_samsung_notes", lambda: 0)
        distill_single_note_file = getattr(_iun, "distill_single_note_file", lambda p, **kw: [])
    except Exception:
        get_google_drive_notes_list = lambda: []
        read_note_text = lambda p, **kw: ""
        sync_all_drive_notes_to_samsung_notes = lambda: 0
        distill_single_note_file = lambda p, **kw: []

@st.cache_data(ttl=600)
def load_all_drive_notes():
    try:
        return get_google_drive_notes_list()
    except Exception:
        return []

@st.cache_data(ttl=600)
def get_cached_stage1_mcqs():
    try:
        return load_all_existing_stage1_mcqs()
    except Exception:
        return []

@st.cache_data(ttl=300)
def get_cached_question_pool_stats():
    try:
        return get_question_pool_stats()
    except Exception:
        return {"total": 0, "stages": {}, "subjects": {}, "community_total": 0}

@st.cache_resource
def get_exam_bank_crawler():
    return LawExamBankCrawler()

@st.cache_data(ttl=600)
def get_cached_coursework_index(path_str: str):
    try:
        p = Path(path_str)
        if not p.exists():
            return []
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []

@st.cache_data(ttl=300)
def get_cached_community_questions():
    try:
        return load_community_questions()
    except Exception:
        return []

@st.cache_data(ttl=300)
def get_cached_community_notes():
    try:
        return load_community_notes()
    except Exception:
        return []

@st.cache_data(ttl=600)
def get_cached_user_sft_samples(path_str: str):
    samples = []
    try:
        p = Path(path_str)
        if not p.exists():
            return []
        with open(p, "r", encoding="utf-8") as f_us:
            for line in f_us:
                l = line.strip()
                if l:
                    samples.append(json.loads(l))
    except Exception as _sft_err:
        logger.warning("讀取個人筆記 SFT JSONL 失敗: %s", _sft_err)
    return samples





class _LazyDriveNotes(list):

    """

    延遲加載個人法學筆記與講義清單，避免每次頁面渲染重新掃描實體雲端硬碟。

    完全委託 @st.cache_data 快取，支援即時快取清理與動態迭代。

    """

    def _get_data(self):

        return load_all_drive_notes()



    def __iter__(self):

        return iter(self._get_data())



    def __len__(self):

        return len(self._get_data())



    def __getitem__(self, idx):

        return self._get_data()[idx]



    def __bool__(self):

        return len(self._get_data()) > 0



    def __contains__(self, item):

        return item in self._get_data()



    def index(self, value, *args):

        return self._get_data().index(value, *args)



    def count(self, value):

        return self._get_data().count(value)



    def __reversed__(self):

        return reversed(self._get_data())



    def copy(self):

        return list(self._get_data())



    def clear(self):

        load_all_drive_notes.clear()



drive_notes = _LazyDriveNotes()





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

    if "全部" in subject_name:

        all_topics = {}

        for sub, topics in CORE_ISSUES_TAXONOMY.items():

            for t_k, t_v in topics.items():

                all_topics[f"[{sub}] {t_k}"] = t_v

        return all_topics



    # 依鍵長度由長到短匹配（精確優先），避免「憲法訴訟法」被「憲法」截胡成為死碼
    if subject_name in CORE_ISSUES_TAXONOMY:
        return dict(CORE_ISSUES_TAXONOMY[subject_name])
    for k in sorted(CORE_ISSUES_TAXONOMY.keys(), key=len, reverse=True):
        if k in subject_name or subject_name in k:
            return dict(CORE_ISSUES_TAXONOMY[k])

    # 針對沒有完全精確命中的科目進行語意匹配

    if any(w in subject_name for w in ["民總", "債", "物權", "親屬", "繼承"]):

        return CORE_ISSUES_TAXONOMY.get("民法", {})

    if any(w in subject_name for w in ["刑總", "刑分", "特別刑法", "貪污", "洗錢"]):

        return CORE_ISSUES_TAXONOMY.get("刑法", {})

    if any(w in subject_name for w in ["家事", "婚姻事件"]):

        return CORE_ISSUES_TAXONOMY.get("家事事件法", {})

    if any(w in subject_name for w in ["強制執行", "拍賣"]):

        return CORE_ISSUES_TAXONOMY.get("強制執行法", {})

    if any(w in subject_name for w in ["憲法訴訟", "憲判字"]):

        return CORE_ISSUES_TAXONOMY.get("憲法訴訟法", {})

    if any(w in subject_name for w in ["行政程序", "行政罰", "行政訴訟", "訴願", "國賠", "國家賠償"]):

        return CORE_ISSUES_TAXONOMY.get("行政法", {})

    if any(w in subject_name for w in ["證券", "證交"]):

        return CORE_ISSUES_TAXONOMY.get("證券交易法", {})

    if any(w in subject_name for w in ["公司"]):

        return CORE_ISSUES_TAXONOMY.get("公司法", {})

    if any(w in subject_name for w in ["保險"]):

        return CORE_ISSUES_TAXONOMY.get("保險法", {})

    if any(w in subject_name for w in ["票據"]):

        return CORE_ISSUES_TAXONOMY.get("票據法", {})

    if any(w in subject_name for w in ["智財", "專利", "商標", "著作", "營業秘密"]):

        return CORE_ISSUES_TAXONOMY.get("智慧財產權法", {})

    if any(w in subject_name for w in ["勞動", "勞基", "工會", "社會法"]):

        return CORE_ISSUES_TAXONOMY.get("勞動法與社會法", {})

    if any(w in subject_name for w in ["稅", "納保"]):

        return CORE_ISSUES_TAXONOMY.get("財稅法", {})

    if any(w in subject_name for w in ["公平", "獨占", "結合"]):

        return CORE_ISSUES_TAXONOMY.get("公平交易法", {})

    if any(w in subject_name for w in ["涉外", "國際私法"]):

        return CORE_ISSUES_TAXONOMY.get("國際私法", {})

    if any(w in subject_name for w in ["海商", "海難", "船舶"]):

        return CORE_ISSUES_TAXONOMY.get("海商法", {})

    if any(w in subject_name for w in ["國民法官"]):

        return CORE_ISSUES_TAXONOMY.get("國民法官法", {})



    try:

        raw_issues = get_curated_issues_by_chapter("全部體系章節", subject_name)

        if raw_issues:

            return {title: info.get("query", title) for title, info in raw_issues.items()}

    except Exception:

        pass



    return {

        "【核心法理】實體法構成要件該當性與法律效果分析": "核心法條構成要件之法律涵攝、阻卻違法與阻卻責任事由",

        "【實務爭議】最高法院具體裁判與大法庭裁定爭議要點": "最高司法機關權威判旨、通說與有力學說之見解對立與折衝",

        "【程序救濟】法定救濟途徑、當事人適格與訴訟類型選定": "原告適格、管轄權歸屬、救濟期間與權利保護必要性"

    }





def is_developer() -> bool:
    """
    嚴格判定當前獨立 Session 使用者是否已通過開發者金鑰驗證。
    - 杜絕跨用戶、跨 Session 洩漏：Streamlit 各連線 Session 完全獨立隔離。
    - 雙重鎖定驗證機制：
      1. 當前 Session 內標記 is_developer_authenticated 為 True
      2. 當前 Session 內輸入框金鑰必須通過 config.verify_developer_password 雜湊驗證
    - 若任一條件不滿足（其他使用者瀏覽器訪問、未填金鑰、金鑰錯誤或主動登出），100% 回傳 False。
    """
    if not st.session_state.get("is_developer_authenticated", False):
        return False
    current_pwd = str(st.session_state.get("inp_developer_pwd", "")).strip()
    return verify_developer_password(current_pwd)





def render_developer_pdf_action_bar(file_item_or_path: Any, unique_key: str = "pdf_bar"):

    """

    【開發者專屬】Google Drive 講義與筆記實體連動條：

    1. 📥 提供直接下載原始 PDF 按鈕 (st.download_button)

    2. 👁️ 提供在線嵌入式 PDF 預覽檢視器 (iframe / base64)

    3. 📂 顯示實體 Google Drive 路徑與開啟資料夾按鈕

    """

    if not is_developer():

        return



    resolved_path = None

    fname = ""

    if isinstance(file_item_or_path, dict):

        fname = file_item_or_path.get("filename", "")

        raw_p = file_item_or_path.get("path")

        if raw_p:

            resolved_path = Path(raw_p) if isinstance(raw_p, str) else raw_p

    elif isinstance(file_item_or_path, (str, Path)):

        resolved_path = Path(file_item_or_path)

        fname = resolved_path.name



    if not resolved_path or not resolved_path.exists():

        candidates = [

            Path(DATA_DIR) / "SamsungNotes" / fname,

            Path(DATA_DIR).parent / "SamsungNotes" / fname,

            Path(DATA_DIR).parent / "資源" / fname,

            Path(__file__).resolve().parent / "data" / "SamsungNotes" / fname,

        ]

        try:

            from ingest_user_notes_to_sft import get_resources_dir

            r_dir = get_resources_dir()

            if r_dir and r_dir.exists():

                for root, _, files in os.walk(r_dir):

                    if fname in files:

                        candidates.append(Path(root) / fname)

                        break

        except Exception:

            pass

        for c in candidates:

            if c.exists() and c.is_file():

                resolved_path = c

                break



    if not resolved_path or not resolved_path.exists():

        st.caption(f"📁 雲端檔案識別碼：`{fname}`")

        return



    st.markdown(f"**🔗 Google Drive 實體路徑**：`{resolved_path}`")
    col_d1, col_d2 = st.columns([1.5, 1.5])
    with col_d1:
        if st.toggle(f"📥 準備原始 {resolved_path.suffix.upper()} 下載", value=False, key=f"tgl_dev_dl_{unique_key}"):
            try:
                with open(resolved_path, "rb") as fp:
                    f_bytes = fp.read()
                mime = "application/pdf" if resolved_path.suffix.lower() == ".pdf" else "application/octet-stream"
                st.download_button(
                    label=f"📥 下載原始 {resolved_path.suffix.upper()} ({resolved_path.stat().st_size / (1024*1024):.2f} MB)",
                    data=f_bytes,
                    file_name=resolved_path.name,
                    mime=mime,
                    key=f"dl_btn_{unique_key}"
                )
            except Exception as e_dl:
                st.caption(f"下載讀取提示: {e_dl}")

    with col_d2:
        if st.button("📂 開啟 Google Drive 本地資料夾", key=f"open_folder_{unique_key}"):
            try:
                import subprocess
                if sys.platform == "win32":
                    subprocess.Popen(["explorer", f"/select,{str(resolved_path)}"])
            except Exception:
                pass

    if resolved_path.suffix.lower() == ".pdf":
        with st.expander(f"👁️ 在線檢視《{resolved_path.name}》PDF 講義全文", expanded=False):
            if st.toggle("👁️ 載入並渲染 PDF 預覽 (大型檔案按需載入)", value=False, key=f"tgl_dev_pdf_{unique_key}"):
                try:
                    if resolved_path.stat().st_size > 15 * 1024 * 1024:
                        st.info("📄 PDF 超過 15 MB，請直接下載原檔檢視，避免瀏覽器記憶體不足。")
                    else:
                        with open(resolved_path, "rb") as f_pdf:
                            pdf_bytes = f_pdf.read()
                        b64_pdf = base64.b64encode(pdf_bytes).decode('utf-8')
                        pdf_html = f'<iframe src="data:application/pdf;base64,{b64_pdf}#toolbar=1" width="100%" height="650px" type="application/pdf" style="border: 1px solid #ddd; border-radius: 8px;"></iframe>'
                        st.markdown(pdf_html, unsafe_allow_html=True)
                except Exception as pe:
                    st.warning(f"在線 PDF 檢視提示: {pe}")









def get_semantic_file_name(filename: str, subject: str = "", topic_hint: str = "") -> str:

    """依內容與考科進行智慧語義化命名（標註具體章節與核心法學爭點）"""

    base = Path(filename).stem

    ext = Path(filename).suffix

    

    semantic_map = {

        "民總": "【民法總則・意思表示與權利能力】",

        "債總": "【債法總論・給付不能與損害賠償】",

        "債各": "【債法各論・買賣瑕疵與侵權責任】",

        "物權": "【物權法編・善意受讓與抵押權實行】",

        "身分法": "【身分親屬繼承・特留分與婚後財產】",

        "民法": "【民事實體法・核心爭點】",

        "刑總": "【刑法總則・因果關係與阻卻違法】",

        "刑分": "【刑法分則・背信偽造與生命財產罪】",

        "刑法": "【刑事實體法・核心爭點】",

        "憲法": "【憲法論述・基本權審查與權力分立】",

        "行政法": "【行政法要點・行政處分定性與爭訟】",

        "公法": "【公法核心爭點・憲法與行政法】",

        "公司法": "【公司法制・董監義務與股東會決議】",

        "證券交易法": "【證券交易・內線交易與財報不實】",

        "保險法": "【保險契約・據實說明與保險代位】",

        "商事法": "【商事法全輯・核心實務】",

        "民訴": "【民事訴訟・既判力客觀範圍與爭點效】",

        "刑訴": "【刑事訴訟・強制處分與證據法則】",

        "智財": "【智慧財產・專利商標著作權】"

    }

    prefix = ""

    for k, v in semantic_map.items():

        if k in subject or k in filename:

            prefix = v + " "

            break

    if not prefix and subject:

        prefix = f"【{subject}核心考點】 "

    if topic_hint:

        return f"{prefix}{topic_hint} ｜ {base}{ext}"

    return f"{prefix}{base}{ext}"





def extract_legal_entities(text: str) -> dict:

    """正則表達式識別文字中的法規條文與判決字號"""

    if not text:

        return {"laws": [], "cases": []}

    

    # 識別法規條文 (如：民法第184條、公司法第185條之1、行政訴訟法第4條、銀行法第125條)

    law_pattern = re.compile(

        r'([\u4e00-\u9fa5]{2,12}?(?:法|條例|通則|準則|規則|細則|辦法))第\s*(\d+(?:之\d+)?)\s*條'

    )

    

    # 識別裁判字號 (如：108台抗大897、112台上315、110年度上字第15號、40台上86例、111憲判16、院字2949)

    case_pattern = re.compile(

        r'((?:最高法院|最高行政法院|臺灣高等法院|臺北高等行政法院|臺中高等行政法院|高雄高等行政法院|智慧財產及商業法院|憲法法庭)?\s*(?:\d{2,3}\s*年(?:度)?\s*[\u4e00-\u9fa5A-Za-z\(\)（）]+字第\s*\d+\s*號|\d{2,3}\s*(?:台上|台上大|台抗|台聲|上易|重訴|訴|簡上|大|憲判)\s*(?:大)?\d+(?:裁|決|例)?|院字第?\d+號?|院解字第?\d+號?|\d{2,3}憲判\d+))'

    )

    

    laws = []

    seen_laws = set()

    for m in law_pattern.finditer(text):

        law_name = m.group(1).strip()

        art_no = m.group(2).strip()

        law_str = f"{law_name}第{art_no}條"

        if law_str not in seen_laws:

            seen_laws.add(law_str)

            laws.append({"full": law_str, "law_name": law_name, "article_no": art_no})

            

    cases = []

    seen_cases = set()

    for m in case_pattern.finditer(text):

        case_id = m.group(1).strip()

        if len(case_id) >= 4 and case_id not in seen_cases:

            seen_cases.add(case_id)

            cases.append(case_id)

            

    return {"laws": laws, "cases": cases}





def render_clickable_legal_entities(text: str, key_prefix: str = "le"):

    """在文字下方渲染一鍵跳轉的實體關聯膠囊按鈕"""

    entities = extract_legal_entities(text)

    laws = entities["laws"][:6]

    cases = entities["cases"][:6]

    

    if not laws and not cases:

        return

        

    st.markdown("##### 🔗 一鍵跳轉法學實體網絡 (點擊即查)：")

    

    if laws:

        cols_l = st.columns(min(len(laws), 4))

        for idx, item in enumerate(laws):

            col_target = cols_l[idx % len(cols_l)]

            with col_target:

                if st.button(f"📜 {item['full']}", key=f"{key_prefix}_law_{idx}", width="stretch"):

                    st.session_state["six_codes_law"] = item["law_name"]

                    st.session_state["six_codes_search_kw"] = item["article_no"]

                    st.session_state["six_codes_kw_rev"] = st.session_state.get("six_codes_kw_rev", 0) + 1

                    for br_name, br_laws in SIX_CODES_TAXONOMY.items():

                        if item["law_name"] in br_laws:

                            st.session_state["six_codes_branch"] = br_name

                            break

                    st.session_state["app_mode"] = MODE_SIX_CODES

                    st.session_state["nav_sidebar_radio_mode"] = MODE_SIX_CODES

                    st.rerun()



    if cases:

        cols_c = st.columns(min(len(cases), 4))

        for idx, c_id in enumerate(cases):

            col_target = cols_c[idx % len(cols_c)]

            with col_target:

                if st.button(f"⚖️ {c_id}", key=f"{key_prefix}_case_{idx}", width="stretch"):

                    st.session_state["sum_citation_search"] = c_id

                    st.session_state["citation_rev"] = st.session_state.get("citation_rev", 0) + 1

                    st.session_state["sum_input_title"] = c_id

                    st.session_state["sum_input_text"] = ""

                    st.session_state.pop("last_ai_sum_res", None)

                    st.session_state["app_mode"] = MODE_SUMMARIZER

                    st.session_state["nav_sidebar_radio_mode"] = MODE_SUMMARIZER

                    st.rerun()





def render_lawsource_judgment_card(case_info: dict, key_prefix: str = "ljc"):

    """

    仿法源資訊規格呈現裁判詳情精美排版卡片

    1. 標題資訊：裁判字號（附「精選裁判 / 本案已確定」徽章）、案由摘要、裁判日期

    2. 上方工具列：提供【書類引用】、【論著引用】、【無格式複製】、【友善列印】按鈕

    3. 關聯數據橫條：顯示【歷審裁判(數)】、【法條(數)】、【司法判解(數)】、【行政函釋(數)】、【被引用數】之錨點導航

    4. 裁判內文區：標示【法院心證起始行標籤】、【要旨區塊】及【判決理由全文】

    """

    case_id = case_info.get("case_id") or case_info.get("title") or "裁判書"

    court = case_info.get("court") or case_info.get("court_or_agency") or "—"

    case_date = case_info.get("date") or "—"

    cause = case_info.get("title") or case_info.get("cause") or case_info.get("subject") or "—"

    holding = case_info.get("holding") or case_info.get("holding_preview") or case_info.get("holding_snippet") or ""

    full_text = case_info.get("full_text") or case_info.get("text") or ""

    if not full_text:

        try:

            full_txt_stream = _cached_get_full_text(case_id, case_info.get("shard_key", ""))

            if full_txt_stream:

                full_text = full_txt_stream

        except Exception:

            pass

    if not full_text:

        full_text = holding or "無裁判理由全文"

    

    laws = case_info.get("laws_cited", [])

    if isinstance(laws, str):

        laws_list = [x.strip() for x in laws.split("、") if x.strip()]

    else:

        laws_list = list(laws)

        

    hist = case_info.get("extracted_history_instances", []) or case_info.get("history_instances", [])

    if isinstance(hist, str):

        hist_list = [x.strip() for x in hist.split("、") if x.strip()]

    else:

        hist_list = list(hist)

    raw_status = str(case_info.get("status") or "").strip()
    is_confirmed_final = bool(case_info.get("is_final") is True or ("確定" in raw_status))
    final_badge_html = (
        '<span style="background-color: #dcfce7; color: #166534; padding: 3px 8px; border-radius: 4px; font-size: 0.82rem; font-weight: 600;">✅ 已確定</span>'
        if is_confirmed_final else ""
    )

    # 1. 標題資訊
    st.markdown(f"""<div style="background: #f8fafc; border-left: 5px solid #1d3557; padding: 14px 18px; border-radius: 6px; margin-bottom: 12px;">
<div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
<h3 style="margin: 0; color: #1e293b; font-size: 1.25rem;">⚖️ {html.escape(str(case_id or ""), quote=True)}</h3>
<span style="background-color: #dbeafe; color: #1e40af; padding: 3px 8px; border-radius: 4px; font-size: 0.82rem; font-weight: 600;">🏷️ 裁判書</span>
{final_badge_html}
</div>
<div style="margin-top: 8px; color: #475569; font-size: 0.95rem;">
<b>📌 案由摘要：</b> {html.escape(str(cause or ""), quote=True)} &nbsp;｜&nbsp; <b>📅 裁判日期：</b> {html.escape(str(case_date or ""), quote=True)} &nbsp;｜&nbsp; <b>🏛️ 審理法院：</b> {html.escape(str(court or ""), quote=True)}
</div>
</div>""", unsafe_allow_html=True)

    

    # 2. 上方工具列

    tool_col1, tool_col2, tool_col3, tool_col4 = st.columns(4)

    with tool_col1:

        if st.button("📋 【書類引用】", key=f"{key_prefix}_cite_doc", width="stretch"):

            st.session_state[f"{key_prefix}_cite_mode"] = "doc"

    with tool_col2:

        if st.button("📚 【論著引用】", key=f"{key_prefix}_cite_paper", width="stretch"):

            st.session_state[f"{key_prefix}_cite_mode"] = "paper"

    with tool_col3:

        if st.button("📄 【無格式複製】", key=f"{key_prefix}_cite_raw", width="stretch"):

            st.session_state[f"{key_prefix}_cite_mode"] = "raw"

    with tool_col4:

        if st.button("🖨️ 【友善列印】", key=f"{key_prefix}_print_friendly", width="stretch"):

            st.session_state[f"{key_prefix}_cite_mode"] = "print"

            

    active_cite = st.session_state.get(f"{key_prefix}_cite_mode")

    if active_cite == "doc":

        st.code(f"{court} {case_id}", language="text")

        st.caption("已生成標準書類訴狀引用格式，點擊右上角複製圖標即可複製。")

    elif active_cite == "paper":

        st.code(f"{court} {case_id}，{case_date}。", language="text")

        st.caption("已生成標準學術論著註腳引用格式，點擊右上角複製圖標即可複製。")

    elif active_cite == "raw":

        clean_raw = f"{case_id}\n裁判日期：{case_date}\n案由：{cause}\n\n要旨：\n{holding}\n\n裁判全文：\n{full_text}"

        st.text_area("無格式純文字（直接全選複製）：", value=clean_raw, height=120, key=f"{key_prefix}_raw_copy_area")

    elif active_cite == "print":

        st.info("💡 友善列印模式：請使用瀏覽器快捷鍵 Ctrl+P / Cmd+P 即可進行乾淨雙面列印。")



    # 3. 關聯數據橫條（僅顯示實有數據；無資料則顯示「—」，絕不偽造）

    hist_cnt = len(hist_list)

    laws_cnt = len(laws_list)

    precedents_cnt = case_info.get("precedents_count")

    rulings_cnt = case_info.get("rulings_count")

    cited_cnt = case_info.get("cited_count")

    

    p_c1, p_c2, p_c3, p_c4, p_c5 = st.columns(5)

    p_c1.metric("🌿 歷審裁判", f"{hist_cnt} 審" if hist_cnt else "—", "前審與更審路徑")

    p_c2.metric("📜 關聯法條", f"{laws_cnt} 條" if laws_cnt else "—", "實體法與訴訟法")

    p_c3.metric("🏛️ 司法判解", f"{precedents_cnt} 筆" if precedents_cnt is not None else "—", "大法庭與要旨")

    p_c4.metric("🏢 行政函釋", f"{rulings_cnt} 則" if rulings_cnt is not None else "—", "部會解釋令")

    p_c5.metric("📌 被引用數", f"{cited_cnt} 次" if cited_cnt is not None else "—", "實務引用紀錄")

    

    # 4. 裁判內文區

    st.markdown("---")

    

    # 法院心證起始行定位（未偵測到真實行號時顯示「—」）

    opinion_marker = "—"

    lines = full_text.split("\n")

    for l_idx, line in enumerate(lines, 1):

        if any(kw in line for kw in ["得心證之理由", "本院之判斷", "本院之判斷如下", "本院判斷如下", "理由如下", "本院判斷"]):

            opinion_marker = f"第 {l_idx} 行（{line.strip()[:20]}）"

            break

            

    st.markdown(f"**🎯 【法院心證起始行標籤】：** :blue-background[`{opinion_marker}`]")

    

    if holding:

        st.markdown("#### 💡 【裁判核心要旨 (Holding / Key Point)】")

        st.info(holding)

        

    st.markdown("#### 📜 【判決理由與主文全文】")
    st.text_area("裁判全文內容：", value=full_text, height=360, key=f"{key_prefix}_full_text_area", disabled=True)

        

    render_clickable_legal_entities(holding + "\n" + full_text[:1000], key_prefix=f"{key_prefix}_card_ents")





# (全域導航模式常數已統一自 config.py 匯入)

mode_options = [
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
]
if is_developer():
    mode_options.append(MODE_INGEST)
    mode_options.append(MODE_DEV_MANAGER)

# 側邊欄
with st.sidebar:
    st.title("⚖️ 司律 AI 助手")
    try:
        _db_info = get_million_db_engine().get_db_info()
        _db_mode = str(_db_info.get("mode", "none"))
        _db_cnt = int(_db_info.get("count", 0) or 0)
        _db_label_map = {
            "master": f"⚡ 本機全量索引大庫 ({_db_cnt:,} 筆)",
            "core": f"⚖️ 精萃核心子庫 ({_db_cnt:,} 筆)",
            "remote": f"🌐 遠端橋接大庫 ({_db_cnt:,} 筆)",
            "authority": f"🏛️ 權威判例憲判庫 ({_db_cnt:,} 筆)",
        }
        st.caption(_db_label_map.get(_db_mode, str(_db_info.get("title", "⚖️ 法學資料庫已連線"))))
    except Exception:
        st.caption("⚖️ 法學資料庫已連線")
    st.divider()



    # 1. 僅在 app_mode 未初始化，或遭非標準別名字串設定時，才進行名稱正規化；在正常分頁點擊時絕不覆寫！

    if "app_mode" not in st.session_state:

        st.session_state["app_mode"] = MODE_HOME

    elif st.session_state["app_mode"] not in mode_options:

        old_val = str(st.session_state["app_mode"])

        if "首頁" in old_val or "隱私權" in old_val:

            st.session_state["app_mode"] = MODE_HOME

        elif any(k in old_val for k in ["教科書", "體系教科書", "課表", "專題教科書", "自學"]):

            st.session_state["app_mode"] = MODE_TEXTBOOK

        elif any(k in old_val for k in ["試卷", "評分", "批改", "手寫"]):

            st.session_state["app_mode"] = MODE_EVAL

        elif any(k in old_val for k in ["模擬", "命題", "出題"]):

            st.session_state["app_mode"] = MODE_GEN

        elif any(k in old_val for k in ["真題", "題庫"]):

            st.session_state["app_mode"] = MODE_BANK

        elif "擬答" in old_val:

            st.session_state["app_mode"] = MODE_ANS

        elif any(k in old_val for k in ["法學檢索", "統一法學", "檢索", "爭點"]):

            st.session_state["app_mode"] = MODE_SEARCH

        elif any(k in old_val for k in ["問答", "法律問題", "法律諮詢"]):

            st.session_state["app_mode"] = MODE_QA

        elif any(k in old_val for k in ["精鍊", "裁判", "摘要"]):

            st.session_state["app_mode"] = MODE_SUMMARIZER

        elif any(k in old_val for k in ["大庫", "入庫", "judgements", "judgments", "擴充", "刪原檔"]):

            st.session_state["app_mode"] = MODE_INGEST

        elif "六法" in old_val:

            st.session_state["app_mode"] = MODE_SIX_CODES

        elif any(k in old_val for k in ["筆記", "蒸餾", "微調", "SFT"]):

            st.session_state["app_mode"] = MODE_SFT

        elif any(k in old_val for k in ["檔案總管", "檔案庫", "總管", "重命名"]):

            st.session_state["app_mode"] = MODE_DEV_MANAGER

        else:

            st.session_state["app_mode"] = MODE_HOME



    # 2. 雙向導航精準同步機制
    last_rendered_mode = st.session_state.get("_last_rendered_mode", None)

    # 檢查是否由頁面內按鈕設定了 nav_sidebar_radio_mode
    if "nav_sidebar_radio_mode" in st.session_state and st.session_state["nav_sidebar_radio_mode"] != last_rendered_mode and st.session_state["nav_sidebar_radio_mode"] in mode_options:
        st.session_state["app_mode"] = st.session_state["nav_sidebar_radio_mode"]

    cur_mode = st.session_state.get("app_mode", MODE_HOME)
    if cur_mode not in mode_options:
        cur_mode = mode_options[0]
        st.session_state["app_mode"] = cur_mode

    st.markdown("""<div style="font-size: 0.90rem; font-weight: 700; color: #475569; margin: 6px 0 10px 2px; text-transform: uppercase; letter-spacing: 0.05em; display: flex; align-items: center; justify-content: space-between;">
<span>🧭 功能目錄</span>
<span style="font-size: 0.74rem; font-weight: 600; color: #2563eb; background: rgba(37,99,235,0.08); padding: 1px 7px; border-radius: 9999px;">單擊切換</span>
</div>""", unsafe_allow_html=True)

    # 以獨立欄位方框呈現功能目錄（徹底取代 ● 圓點單選鈕，保留 sidebar_nav_slot_* Key 並分 4 大分組降噪）
    _sidebar_groups = {
        MODE_HOME: "📚 法學研究",
        MODE_EVAL: "✍️ 司律實戰演練",
        MODE_SEARCH: "⚖️ 法典與實務",
        MODE_SFT: "🗂️ 個人筆記與管理",
    }
    for opt_idx, opt in enumerate(mode_options):
        if opt in _sidebar_groups:
            st.caption(_sidebar_groups[opt])
        is_selected = (opt == cur_mode)
        if st.button(
            opt,
            key=f"sidebar_nav_slot_{opt_idx}",
            width="stretch",
            type="primary" if is_selected else "secondary"
        ):
            if cur_mode != opt:
                st.session_state["app_mode"] = opt
                st.session_state["_last_rendered_mode"] = opt
                st.session_state["nav_sidebar_radio_mode"] = opt
                st.session_state["main_app_nav_radio"] = opt
                st.rerun()

    app_mode = st.session_state["app_mode"]
    st.session_state["_last_rendered_mode"] = app_mode
    st.session_state["main_app_nav_radio"] = app_mode
    st.session_state["nav_sidebar_radio_mode"] = app_mode

    api_key = get_gemini_api_key()
    key_source = get_gemini_api_key_source()
    _source_labels = {
        "byok": "🟢 AI 引擎已連線（來源：使用者自訂 BYOK 金鑰）",
        "secrets": "🟢 AI 引擎已連線（來源：Secrets 系統金鑰）",
        "env": "🟢 AI 引擎已連線（來源：環境變數金鑰）",
        "none": "⚠️ 尚未設定 Gemini API Key（請展開下方填入）",
    }
    if key_source == "none" or not api_key:
        st.warning(_source_labels["none"])
    else:
        st.caption(_source_labels.get(key_source, "🟢 AI 核心引擎已連線"))

    with st.expander("🔑 Gemini API Key 設定 (BYOK)", expanded=(not bool(api_key))):
        sync_pending_widget_keys(["user_gemini_api_key_input"])
        _src_badge = {"byok": "BYOK", "secrets": "Secrets", "env": "Env", "none": "None"}.get(key_source, "None")
        st.caption(f"目前金鑰來源：`{_src_badge}`（僅存於當前瀏覽器 Session，絕不寫入系統環境變數；即使已有預設金鑰亦可隨時覆寫以克服配額上限）")
        byok_input = st.text_input(
            "輸入自訂 Gemini API Key：",
            type="password",
            placeholder="AIza...",
            key="user_gemini_api_key_input",
        )
        col_k1, col_k2 = st.columns(2)
        with col_k1:
            if st.button("✅ 套用金鑰", key="btn_apply_byok_key", width="stretch"):
                cleaned_k = byok_input.strip()
                if cleaned_k:
                    st.session_state["user_gemini_api_key"] = cleaned_k
                    st.success("已套用 BYOK 金鑰！")
                    st.rerun()
                else:
                    st.warning("請先輸入有效的 API Key。")
        with col_k2:
            if st.button("🗑️ 清除/重設", key="btn_clear_byok_key", width="stretch"):
                st.session_state.pop("user_gemini_api_key", None)
                set_pending_widget_value("user_gemini_api_key_input", "")
                st.rerun()

    with st.expander("⏱️ 司律倒數 & 番茄鐘", expanded=True):
        render_study_timer_widget()

    st.divider()

    with st.expander("🔠 閱讀字體大小偏好", expanded=False):
        font_opt = st.selectbox(
            "選擇閱讀字級（比照法律人/法源排版）：",
            ["標準字體 (16px)", "舒適大字 (18px)", "高齡護眼 (20px)"],
            index=1 if st.session_state.get("reading_font_size") == "18px" else (2 if st.session_state.get("reading_font_size") == "20px" else 0),
            key="sb_reading_font_selector"
        )
        target_size = "18px" if "舒適" in font_opt else ("20px" if "護眼" in font_opt else "16px")
        if st.session_state.get("reading_font_size") != target_size:
            st.session_state["reading_font_size"] = target_size
            st.rerun()

    if st.button("🔒 隱私權與法律聲明", width="stretch", key="btn_sidebar_privacy_home"):
        navigate_to(
            MODE_HOME,
            pending_widgets={"home_section_radio": "🔒 隱私權保護政策"},
            extra_state={"home_default_tab_privacy": True},
        )

    with st.expander("🔒 開發者專區", expanded=False):
        sync_pending_widget_keys(["inp_developer_pwd"])
        dev_pwd = st.text_input("開發者金鑰：", type="password", key="inp_developer_pwd")

        # 嚴格按當前獨立 Session 雜湊驗證
        if dev_pwd and verify_developer_password(dev_pwd):
            st.session_state["is_developer_authenticated"] = True
            st.success("🟢 已驗證開發者身分")
            if st.button("🛠️ 開啟檔案總管", key="btn_open_dev_hub_sidebar", type="primary", width="stretch"):
                navigate_to(MODE_DEV_MANAGER)
            if st.button("📦 裁判大庫串流入庫", key="btn_open_ingest_sidebar", width="stretch"):
                navigate_to(MODE_INGEST)
            if st.button("🔄 整合 DriveFS", key="btn_sync_laf", width="stretch"):
                with st.spinner("正在掃描 Google DriveFS 講義與筆記目錄..."):
                    try:
                        from ingest_user_notes_to_sft import sync_all_drive_notes_to_samsung_notes
                        synced_cnt = sync_all_drive_notes_to_samsung_notes()
                        load_all_drive_notes.clear()
                        st.success(f"✅ 整合完成！已同步更新 {synced_cnt:,} 份 Google DriveFS 法學講義與筆記清單。")
                    except Exception as le:
                        st.error(f"DriveFS 整合失敗: {le}")
            if st.button("🌐 雲端實體下載", key="btn_sync_net_all", width="stretch"):
                with st.spinner("正在發送雲端下載指令..."):
                    try:
                        from sync_gdrive_from_net import run_sync
                        run_sync()
                        load_all_drive_notes.clear()
                        st.success("✅ 已成功向雲端發送下載指令，背景處理中。")
                    except Exception as se:
                        st.error(f"同步失敗: {se}")
            if st.button("🚪 登出鎖定", key="btn_logout_developer", width="stretch"):
                st.session_state["is_developer_authenticated"] = False
                set_pending_widget_value("inp_developer_pwd", "")
                st.rerun()
        else:
            st.session_state["is_developer_authenticated"] = False
            if dev_pwd:
                st.error("金鑰不正確，未獲授權")
            st.caption("🔒 訪客模式（受著作權保護，未解鎖教材與筆記）")



    # 在 st.sidebar 底部明確加入資料庫維護與同步

    if is_developer():
        with st.sidebar.expander("⚙️ 資料庫維護與同步", expanded=False):
            if st.button("🔄 重新載入最新資料庫", width="stretch", key="btn_reload_latest_dbs_sidebar_bottom"):
                st.cache_data.clear()
                st.cache_resource.clear()
                st.success("快取已清除，已重新掛載最新資料！")
                st.rerun()





# ==============================================================================

# 體系導引式法學教科書自學分頁 (Syllabus-Driven Legal Textbook Engine)

# ==============================================================================

def render_textbook_learning_view():

    st.header("📖 體系導引式法學教科書研析")

    st.write("拋棄死板的法條背誦，改採「法學體系導引（Syllabus Tree）」循序漸進研讀各科核心講次專題。由 AI 權威法學大模型為您量身撰寫深具教科書深度的專注教材、要件拆解、學說實務爭鳴與 IRAC 實戰擬答。")



    progress_file = Path(DATA_DIR) / "textbook_progress.json"

    if "textbook_completed_topics" not in st.session_state:

        completed = set()

        if is_developer() and progress_file.exists():

            try:

                with open(progress_file, "r", encoding="utf-8") as pf:

                    completed = set(json.load(pf))

            except Exception:

                pass

        st.session_state["textbook_completed_topics"] = completed



    completed_set = st.session_state["textbook_completed_topics"]



    def _save_progress(c_set):
        if not is_developer():
            return
        try:

            progress_file.parent.mkdir(parents=True, exist_ok=True)

            tmp_pf = progress_file.with_name(f".{progress_file.name}.{os.getpid()}.tmp")
            try:
                with open(tmp_pf, "w", encoding="utf-8") as pf:
                    json.dump(list(c_set), pf, ensure_ascii=False)
                os.replace(str(tmp_pf), str(progress_file))
            finally:
                try:
                    tmp_pf.unlink(missing_ok=True)
                except OSError:
                    pass

        except Exception:

            pass



    subjects = get_available_subjects()

    if not subjects:

        st.warning("⚠️ 目前體系課表載入中或未收錄科目。")

        return



    # 三階聯動選擇介面

    col_tb1, col_tb2 = st.columns([1, 1.3])

    with col_tb1:

        st.markdown("##### 🏛️ 第一層：選擇學習科目")

        sel_subject = st.selectbox("1. 選擇學習科目：", subjects, key="sel_tb_subject")



    syllabus_map = get_subject_syllabus(sel_subject)

    chapters = list(syllabus_map.keys())



    with col_tb2:

        st.markdown("##### 📚 第二層：選擇體系單元")

        sel_chapter = st.selectbox("2. 選擇體系單元：", chapters, key=f"sel_tb_chapter_{sel_subject}")



    topics = syllabus_map.get(sel_chapter, [])



    # 科目研讀進度條

    all_sub_topics = get_all_topics_for_subject(sel_subject)

    sub_done = sum(1 for t in all_sub_topics if t["id"] in completed_set)

    total_sub = len(all_sub_topics)

    ratio = sub_done / total_sub if total_sub > 0 else 0.0

    st.progress(ratio, text=f"📊 【{sel_subject}】體系學習進度：已研讀 {sub_done} / {total_sub} 講 ({int(ratio * 100)}%)")



    st.markdown("##### 🧭 第三層：選擇循序講次專題")

    if not topics:

        st.info("此單元暫無專題講次。")

        return



    # 全域固化快取狀態掃描

    cached_chapter_ids = get_all_cached_chapter_ids()



    def _fmt_topic(t):

        tid = t.get("id", "")

        is_cached = tid in cached_chapter_ids

        is_done = tid in completed_set

        done_icon = "✅" if is_done else "📖"

        cache_badge = "🟢【隨選隨讀·已固化】" if is_cached else "⚪【待首次生成】"

        return f"{done_icon} {t.get('title', '')}  {cache_badge}"



    sel_topic = st.radio(

        "3. 選擇循序講次專題：",

        topics,

        format_func=_fmt_topic,

        key=f"radio_tb_topic_{sel_subject}_{sel_chapter}"

    )



    if not sel_topic:

        return



    is_topic_cached = sel_topic["id"] in cached_chapter_ids



    # 即時資訊卡

    st.divider()

    col_card1, col_card2 = st.columns([2, 1])

    with col_card1:

        st.subheader(sel_topic["title"])

        

        c_tags = " ".join([f":blue-background[`{c}`]" for c in sel_topic.get("core_concepts", [])])

        st.markdown(f"🎯 **核心概念標籤：** {c_tags}")

        

        a_tags = " ".join([f":green-background[`{a}`]" for a in sel_topic.get("articles", [])])

        st.markdown(f"📜 **關聯法條清單：** {a_tags}")

    

    with col_card2:

        is_topic_done = sel_topic["id"] in completed_set

        st.write("")

        if is_topic_done:

            st.success("✅ **本講已完成學習！**")

            if st.button("↩️ 取消完成標記", key=f"btn_unmark_{sel_topic['id']}", width="stretch"):

                completed_set.discard(sel_topic["id"])

                _save_progress(completed_set)

                st.rerun()

        else:

            st.info("📖 **本講尚未完成研讀**")

            if st.button("✅ 標記本講已完成學習", key=f"btn_mark_{sel_topic['id']}", type="secondary", width="stretch"):

                completed_set.add(sel_topic["id"])

                _save_progress(completed_set)

                st.rerun()



    # 自動預覽關聯條文與司法權威判例要旨

    with st.expander("🔍 預覽本講關聯法條全文與司法權威判例要旨（即時聯動六法大庫）", expanded=False):

        with st.spinner("正在聯動六法全書與裁判大庫..."):

            ctx_preview = fetch_topic_context(sel_topic)

        

        st.markdown("#### 📜 【法定條文與立法意旨】")

        for art_item in ctx_preview.get("articles", []):

            st.markdown(f"**{art_item.get('title')}**")

            if art_item.get("content"):

                st.info(art_item.get("content"))

            if art_item.get("legislative_reason"):

                st.caption(f"💡 立法理由：{art_item.get('legislative_reason')}")



        st.markdown("#### 🏛️ 【最高法院經典判例與裁判要旨】")

        precs = ctx_preview.get("precedents", [])

        if precs:

            for p in precs:

                st.markdown(f"**[{p.get('source')}] {p.get('case_no')}**")

                st.write(p.get("holding"))

        else:

            st.caption("本講關聯條文之深度判例與大法庭見解將於 AI 生成章節時完整融入。")



    # 按鈕行為分流與強制重生保護開關

    content_key = f"tb_content_{sel_topic['id']}"

    col_btn1, col_btn2 = st.columns([2.2, 0.8])

    with col_btn1:

        if is_topic_cached:

            start_study_btn = st.button(

                "📖 立即閱讀本講專題教材（0秒加載）",

                type="primary",

                width="stretch",

                key=f"btn_gen_tb_{sel_topic['id']}"

            )

        else:

            start_study_btn = st.button(

                "🚀 首次編纂並固化本講教材",

                type="primary",

                width="stretch",

                key=f"btn_gen_tb_{sel_topic['id']}"

            )



    with col_btn2:

        with st.popover("⚙️ 開發者設定", width="stretch"):

            if is_developer():

                force_regen = st.checkbox(

                    "🔒 強制重新生成（除錯·覆寫快取）",

                    value=False,

                    key=f"chk_force_regen_{sel_topic['id']}"

                )

                if force_regen:

                    st.caption("⚠️ 勾選後點擊按鈕將重新調用 Gemini API 生成，並消耗 Token 覆寫原有快取。")

            else:

                force_regen = False

                st.caption("🔒 強制重新生成僅供開發者模式除錯使用。")



    if start_study_btn:

        progress_info = st.empty()

        def _tb_cb(msg):

            progress_info.info(f"⏳ {msg}")

        try:

            gen = TextbookGenerator()

            res = gen.get_or_generate_chapter(

                sel_subject,

                sel_chapter,

                sel_topic,

                force_regenerate=force_regen,

                progress_callback=_tb_cb

            )

            st.session_state[content_key] = res["markdown"]

            st.session_state[f"{content_key}_meta"] = {

                "cached": res.get("cached", False),

                "generated_at": res.get("generated_at", ""),

                "token_cost": res.get("token_cost", 0)

            }

            progress_info.empty()

            if res.get("cached"):

                st.toast("⚡ 0秒瞬間加載！已自全域固化快取直接讀取（0 Token 消耗）。", icon="⚡")

            else:

                st.success("🎉 本講教科書專章撰寫完成並已全域固化存庫！後續任何人點閱皆享0秒秒讀。")

                st.rerun()

        except Exception as e_gen:

            progress_info.empty()

            st.error(f"教材載入/生成失敗: {e_gen}")



    # 渲染教材（支援已固化章節直接展開）

    rendered_text = st.session_state.get(content_key, "")

    if not rendered_text and is_topic_cached:

        cached_doc = get_cached_chapter(sel_topic["id"])

        if cached_doc and cached_doc.get("content_md"):

            rendered_text = cached_doc["content_md"]

            st.session_state[content_key] = rendered_text

            st.session_state[f"{content_key}_meta"] = {

                "cached": True,

                "generated_at": cached_doc.get("generated_at", ""),

                "token_cost": 0

            }



    if rendered_text:

        st.divider()

        meta = st.session_state.get(f"{content_key}_meta", {})

        if meta.get("cached") or is_topic_cached:

            time_info = f" ｜ 固化時間：{html.escape(str(meta.get('generated_at')), quote=True)}" if meta.get('generated_at') else ""

            st.markdown(

                f"""<div style="background-color: #f0fdf4; border-left: 4px solid #16a34a; padding: 10px 14px; border-radius: 6px; margin-bottom: 15px; font-size: 0.92rem; color: #15803d;">

                    ⚡ <b>全域固化快取已生效</b> ｜ 本講教材已成功固化於資料庫中{time_info} ｜ <b>0 Token 消耗（免 API 配額·0秒秒開）</b>

                </div>""",

                unsafe_allow_html=True

            )

        st.markdown(rendered_text)



        # 司法字號防偽核驗與權威判解互動卡片（零字號幻覺把關）

        try:

            from case_citation_verifier import get_citation_verifier

            tb_verifier = get_citation_verifier()

            tb_cits = tb_verifier.verify_text_citations(rendered_text, auto_badge=False)

            if tb_cits and tb_cits.get("citations"):

                render_citation_quick_cards(tb_cits["citations"], key_prefix=f"tb_cit_{sel_topic['id']}")

        except Exception:

            pass



        st.divider()

        col_down_md, col_down_doc, col_down_pdf, col_fin = st.columns([1, 1.2, 1.2, 1])

        clean_tb_name = sel_topic['title'].replace('：', '_').replace(' ', '_')

        with col_down_md:

            st.download_button(

                label="📥 匯出 Markdown 筆記",

                data=rendered_text,

                file_name=f"{clean_tb_name}.md",

                mime="text/markdown",

                width="stretch",

                key=f"btn_dl_tb_{sel_topic['id']}"

            )

        with col_down_doc:

            try:

                tb_docx = export_textbook_docx(sel_subject, sel_chapter, sel_topic['title'], rendered_text)

                st.download_button(

                    label="📄 匯出 Word (.docx) 講義",

                    data=tb_docx,

                    file_name=f"{sel_subject}_{clean_tb_name}.docx",

                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",

                    width="stretch",

                    key=f"btn_dl_tb_docx_{sel_topic['id']}"

                )

            except Exception as e_tb_doc:

                st.caption(f"Word 匯出待命：{e_tb_doc}")

        with col_down_pdf:

            try:

                tb_pdf = export_textbook_pdf(sel_subject, sel_chapter, sel_topic['title'], rendered_text)

                st.download_button(

                    label="📕 匯出 PDF 講義",

                    data=tb_pdf,

                    file_name=f"{sel_subject}_{clean_tb_name}.pdf",

                    mime="application/pdf",

                    width="stretch",

                    key=f"btn_dl_tb_pdf_{sel_topic['id']}"

                )

            except Exception as e_tb_pdf:

                st.caption(f"PDF 匯出待命：{e_tb_pdf}")

        with col_fin:

            if sel_topic["id"] not in completed_set:

                if st.button("🎉 研讀完畢！點此標記完成", type="primary", width="stretch", key=f"btn_fin_{sel_topic['id']}"):

                    completed_set.add(sel_topic["id"])

                    _save_progress(completed_set)

                    st.rerun()





def _clear_stage1_exam_answers():
    """頂層共用：清除一試模擬卷批改狀態、作答選項與報錯輸入快取（供首頁、命題、真題庫與講義共用）。"""
    st.session_state.pop("stage1_graded", None)
    st.session_state.pop("stage1_user_answers", None)
    st.session_state.pop("stage1_draft_answers", None)
    st.session_state.pop("stage1_wrong_recorded_sig", None)
    for k in list(st.session_state.keys()):
        if k.startswith("user_choice_") or k.startswith("rep_res_") or k.startswith("rep_input_"):
            del st.session_state[k]


def render_judgements_ingest_view():
    if not is_developer():
        st.header("📦 裁判資料庫管理與入庫維護")
        st.warning("🔒 【開發者模式已鎖定】裁判大庫入庫、刪原檔與資料庫維運工具僅限系統開發者使用。請於左側邊欄輸入開發者金鑰解鎖。")
        return

    st.header("📦 裁判資料庫管理與入庫維護")

    with st.expander("🩺 資料健康度與一鍵同步儀表板", expanded=False):
        from views.dev_ingest_view import render_dev_health_dashboard
        render_dev_health_dashboard()

    st.write("免開終端機、免本機打指令！只要將司法院裁判壓縮檔（`.rar`、`.7z`、`.zip`、`.json`）放入 `data/judgements`，點選按鈕即可全自動低記憶體串流解壓、完成法學實質爭點分析與 IRAC 萃取，並在入庫後自動刪除原始壓縮包以釋放雲端硬碟空間！")



    op_tab_folder, op_tab_zip, op_tab_api, op_tab_core = st.tabs([

        "📂 方式一：【一鍵極速入庫】雲端硬碟 data/judgements 資料夾自動掃描 ➔ 爭點分析 ➔ 自動刪除 RAR",

        "📤 方式二：手動上傳裁判檔案 (.zip, .json, .rar, .7z)",

        "🌐 方式三：使用司法院開放平臺帳號密碼 API 直接連線同步",

        "⚡ 方式四：【母子庫架構】一鍵自百萬母庫萃取 60MB 司律精華子庫 (export_exam_core_db)"

    ])



    with op_tab_folder:

        st.markdown("""

#### 📂 雲端硬碟 `data/judgements` 資料夾一鍵全自動串流入庫與實質爭點分析

系統直接鎖定本機/雲端硬碟專用收件匣，無需開啟終端機或手動上傳！只要將下載的裁判壓縮檔（`.rar`、`.7z`、`.zip`、`.json`）放入 `data/judgements`，點選下方按鈕即可全自動低記憶體串流解壓、完成法學實質爭點分析與 IRAC 萃取，並在入庫後自動刪除原始壓縮包以釋放雲端硬碟空間！

""")

        from config import JUDGEMENTS_DIR, OPENDATA_INBOX_DIR, DATA_DIR, DEFAULT_WINDOWS_JUDGEMENTS_DIR



        # 監控目錄路徑（支援自訂覆寫，預設為 config.JUDGEMENTS_DIR）

        custom_input_path = st.session_state.get("custom_judgements_path", "")

        active_monitored_dir = Path(custom_input_path) if custom_input_path else JUDGEMENTS_DIR



        # 確保本地監控目錄實體存在（若在 Linux / Streamlit Cloud 自動於專案建立 data/judgements）

        try:

            active_monitored_dir.mkdir(parents=True, exist_ok=True)

        except Exception:

            pass



        # 彙整所有可行的實體磁碟掃描候選目錄

        candidate_scan_dirs = [active_monitored_dir]

        for extra_p in [

            JUDGEMENTS_DIR,

            DATA_DIR / "judgements",

            Path(__file__).resolve().parent / "data" / "judgements",

            DATA_DIR / "data" / "judgements",

            OPENDATA_INBOX_DIR,

            DEFAULT_WINDOWS_JUDGEMENTS_DIR,

        ]:

            if extra_p not in candidate_scan_dirs:

                candidate_scan_dirs.append(extra_p)



        target_ingest_dirs = [d for d in candidate_scan_dirs if d.exists()]



        # 彙整待處理之壓縮檔案

        queued_files = []

        for t_dir in target_ingest_dirs:
            try:
                for f in t_dir.iterdir():
                    if f.is_file() and not f.name.startswith((".", "~")) and f.suffix.lower() in (".rar", ".7z", ".zip", ".json", ".jsonl"):
                        queued_files.append(f)
            except OSError:
                continue



        # 去除重複檔案

        seen_queued = set()

        unique_queued = []

        for qf in queued_files:

            rp = str(qf.resolve()) if qf.is_symlink() else str(qf)

            if rp not in seen_queued:

                seen_queued.add(rp)

                unique_queued.append(qf)



        if unique_queued:

            st.info(f"📁 **當前鎖定目錄**：`{active_monitored_dir}`（偵測到 **{len(unique_queued)} 個** 待處理裁判打包檔）")

            tot_mb = sum([f.stat().st_size for f in unique_queued if f.exists()]) / (1024 * 1024)

            st.caption(f"📦 待入庫總容量：`{tot_mb:.2f} MB` ｜ 格式支援：.rar, .7z, .zip, .json")



            for qf in unique_queued:

                sz_mb = qf.stat().st_size / (1024 * 1024) if qf.exists() else 0

                st.markdown(f"- 📄 **`{qf.name}`** ｜ 大小：`{sz_mb:.1f} MB` ｜ 格式：`{qf.suffix.upper()}` ｜ 狀態：⏳ **待解壓分析入庫**")



            col_del_opt, col_batch_opt = st.columns([2, 1])

            with col_del_opt:

                chk_del_source = st.checkbox(

                    "🗑️ **入庫與爭點分析完成後，自動刪除原始壓縮包（釋放雲端硬碟空間）**",

                    value=True,

                    key="chk_auto_del_rar_in_app",

                    help="勾選後，每個壓縮包內的裁判全數成功寫入 SQLite 大庫並完成實質爭點分析後，系統會自動在磁碟刪除該原始 .rar/.zip 檔案，避免佔用 Google Drive 雲端空間。"

                )

            with col_batch_opt:

                batch_sz_val = st.select_slider("寫入批次大小：", options=[100, 200, 500, 1000, 2000], value=500, key="sel_batch_sz_folder")



            if st.button("🚀 一鍵啟動：低記憶體解壓入庫 ➔ 爭點智能分析 ➔ 刪除原檔釋放空間", type="primary", width="stretch", key="btn_run_folder_ingest"):

                with st.spinner("正在啟動零拷貝串流解壓與爭點分析引擎..."):

                    import gc

                    from ingest_opendata_lowmem import low_memory_ingest



                    prog_bar = st.progress(0.0)

                    prog_txt = st.empty()



                    grand_added = 0

                    all_deleted_files = []

                    grand_freed_bytes = 0



                    for idx_f, target_f in enumerate(unique_queued, 1):

                        prog_txt.info(f"⚡ [檔案 {idx_f}/{len(unique_queued)}] 正在解析與實質爭點檢定：**{target_f.name}**...")



                        def _folder_prog_cb(n_curr, cur_doc_title, skipped=0):

                            prog_txt.info(f"⚡ [檔案 {idx_f}/{len(unique_queued)}] 已寫入 SQLite: **{grand_added + n_curr:,}** 筆（略過 {skipped:,}）｜ 分析中：`{cur_doc_title[:30]}`")



                        res_ingest = low_memory_ingest(

                            target_f,

                            batch_size=batch_sz_val,

                            progress_callback=_folder_prog_cb,

                            delete_source_after_ingest=chk_del_source

                        )



                        if res_ingest.get("success"):

                            grand_added += res_ingest.get("added", 0)

                            all_deleted_files.extend(res_ingest.get("deleted_files", []))

                            grand_freed_bytes += res_ingest.get("freed_bytes", 0)

                        else:

                            st.warning(f"處理檔案 {target_f.name} 時回報：{res_ingest.get('error')}")



                        prog_bar.progress(idx_f / len(unique_queued))



                    prog_bar.progress(1.0)

                    prog_txt.empty()

                    gc.collect()



                    st.balloons()

                    freed_mb = grand_freed_bytes / (1024 * 1024)

                    del_msg = f"\n\n🗑️ **已自動刪除原始壓縮包**：`{', '.join(all_deleted_files)}`（成功為您的雲端硬碟釋放 **{freed_mb:.1f} MB** 空間！）" if all_deleted_files else ""

                    st.success(f"🎉 **大庫擴充與爭點分析全部完成！**\n\n- 📊 本次成功寫入 SQLite 大庫：**{grand_added:,}** 筆真實裁判\n- 🏛️ 目前百萬裁判大庫總筆數已達：**{get_million_db_engine().get_total_count():,}** 筆{del_msg}")

                    time.sleep(2)

                    st.rerun()

        else:

            st.info(f"📁 **當前監控目錄**：`{active_monitored_dir}`")



            # 若處於遠端 Linux 雲端伺服器 (Streamlit Cloud)，提醒雲端伺服器無法直接穿透存取本地 Windows G 槽

            is_remote_cloud_host = (sys.platform != "win32" and not active_monitored_dir.exists() and (str(active_monitored_dir).startswith(("G:", "g:", "C:", "c:", "D:", "d:")) or ":" in str(active_monitored_dir)[:3]))

            if is_remote_cloud_host:

                st.warning("⚠️ **遠端雲端主機連線提示**：當前應用程式正在遠端雲端伺服器（Linux）上運行，遠端主機無法直接跨網際網路存取您個人電腦上的本機磁碟機。")

                st.markdown("""

> [!TIP]

> 💡 **如何立即處理您本機 `data/judgements` 內的裁判壓縮包？**

>

> 1. 📤 **免安裝在線即刻入庫（最推薦）**：請切換至上方 **【📤 方式二：手動上傳裁判檔案】** 標籤頁，點選檔案上傳並選取您電腦本機 `data/judgements` 內的 `.rar` 或 `.zip` 檔案，系統即可直接在瀏覽器端串流解析入庫！

> 2. 💻 **本機自動排程即時監控**：若您希望系統全自動偵測本機磁碟資料夾中的新增檔案，只要在您的電腦開啟終端機（cmd / PowerShell），切換至專案資料夾執行 `streamlit run app.py`。本機端將直接連通 `data/judgements`，每次下載新壓縮檔放入即可一鍵解壓入庫並自動刪除原始壓縮包！

""")

            else:

                st.success("✅ 目前該資料夾內尚無待處理的裁判壓縮包。")

                st.caption(f"💡 **使用說明**：您可以在司法院資料開放平臺下載歷年月份裁判書（如 `.rar`、`.7z`、`.zip`），並直接複製到監控資料夾 `{active_monitored_dir}` 中，或利用下方上傳框直接上傳。回到本頁面點擊按鈕，系統將全自動串流解壓、完成法學實質爭點分析，並自動刪除原始壓縮包以釋放雲端硬碟空間！")



                st.markdown("##### 📥 或直接在此將裁判壓縮包上傳至監控資料夾：")

                quick_up = st.file_uploader("選取欲放入監控目錄之裁判壓縮檔 (.rar, .7z, .zip, .json, .jsonl)：", type=["rar", "7z", "zip", "json", "jsonl"], key="quick_uploader_to_judgements")

                if quick_up is not None:
                    safe_up_name = Path(str(quick_up.name or "")).name
                    if not safe_up_name or safe_up_name.startswith(".") or ".." in safe_up_name:
                        st.error("❌ 無效的檔案名稱（禁止隱藏檔或路徑穿越字元）。")
                    else:
                        base_mon_dir = Path(active_monitored_dir).resolve()
                        save_dest = (base_mon_dir / safe_up_name).resolve()
                        if not save_dest.is_relative_to(base_mon_dir):
                            st.error("❌ 偵測到路徑穿越，已拒絕寫入。")
                        else:
                            with open(save_dest, "wb") as f_save:
                                f_save.write(quick_up.getbuffer())
                            st.success(f"✅ 檔案 `{safe_up_name}` 已成功放入 `{active_monitored_dir}`！點擊下方按鈕即可重新掃描入庫。")
                            st.rerun()



            if st.button("🔄 重新掃描裁判資料夾", key="btn_rescan_judgements_empty"):

                st.rerun()



        with st.expander("⚙️ 自訂或切換監控目錄路徑", expanded=False):

            col_p1, col_p2 = st.columns([4, 1])

            with col_p1:

                new_input_dir = st.text_input("自訂監控資料夾路徑：", value=str(active_monitored_dir), key="inp_monitored_judgements_dir")

            with col_p2:

                st.write("")

                st.write("")

                if st.button("套用路徑", key="btn_apply_monitored_dir"):

                    st.session_state["custom_judgements_path"] = new_input_dir.strip()

                    st.rerun()



    with op_tab_zip:

        st.markdown("""

#### 📤 瀏覽器手動上傳裁判檔案 (.zip, .json, .rar, .7z)

若您有單一裁判檔案欲直接上傳入庫，亦可在此直接拖放上傳。系統以超低記憶體串流逐筆寫入 SQLite，全程記憶體維持在低負載安全區間！

""")

        uploaded_op_file = st.file_uploader("📂 選擇司法院開放資料檔案 (.zip, .json, .jsonl, .rar, .7z)：", type=["zip", "json", "jsonl", "rar", "7z"], key="uploader_opendata_zip")

        if uploaded_op_file is not None:

            chk_del_upload = st.checkbox("🗑️ 入庫完成後自動刪除上傳暫存檔（釋放空間）", value=True, key="chk_del_upload_temp")

            if st.button("🚀 立即以低記憶體串流解析並擴充至裁判大庫", type="primary", width="stretch", key="btn_exec_opendata_expand"):

                with st.spinner(f"正在以低記憶體串流解析【{uploaded_op_file.name}】中的裁判書..."):

                    import gc, tempfile

                    from ingest_opendata_lowmem import low_memory_ingest



                    with tempfile.NamedTemporaryFile(delete=False, suffix=Path(uploaded_op_file.name).suffix) as tmp_f:

                        uploaded_op_file.seek(0)

                        while True:

                            chunk = uploaded_op_file.read(1024 * 1024)

                            if not chunk:

                                break

                            tmp_f.write(chunk)

                        tmp_path = Path(tmp_f.name)



                    p_bar = st.progress(0.0)

                    p_text = st.empty()



                    def _stream_cb(added_count, cur_file, skipped=0):

                        p_text.info(f"⚡ 已串流寫入 SQLite 資料庫: {added_count:,} 筆（略過 {skipped:,}，目前檔案: {cur_file[:25]}...）")



                    try:

                        res = low_memory_ingest(tmp_path, batch_size=50, progress_callback=_stream_cb, delete_source_after_ingest=chk_del_upload)

                        p_bar.progress(1.0)

                        p_text.empty()

                        if res.get("success"):

                            st.balloons()

                            st.success(f"🎉 串流匯入成功！本次成功寫入 {res.get('added', 0):,} 筆裁判至 SQLite 大庫，總計已達 {res.get('total_in_db', 0):,} 筆！全程記憶體維持在低負載安全區間。")

                            time.sleep(1.5)

                            st.rerun()

                        else:

                            st.error(f"串流解析失敗: {res.get('error')}")

                    except Exception as ue:

                        st.error(f"處理異常: {ue}")

                    finally:

                        tmp_path.unlink(missing_ok=True)

                        gc.collect()



    with op_tab_api:

        st.markdown("""

#### 🌐 司法院官方 API (RESTful) 直連登入同步

依照司法院官方 API 規範，只要輸入您在司法院資料開放平臺註冊之**帳號**與**密碼**，系統將自動向 `https://data.judicial.gov.tw/jdg/api/Auth` 換取官方驗證 Token，並直接透過官方 API 調閱最新裁判書存入本地大庫！



> ⚠️ **官方連線與憑證注意**：  

> 1. 司法院伺服器之 SSL 憑證缺少 Subject Key Identifier，系統已自動啟用安全略過模式確保暢通連線。  

> 2. 司法院官方 API 規範：伺服器每日僅於**凌晨 0 時至 6 時**提供大量下載與清單服務，其餘時段司法院端可能限制訪問。

""")

        col_api_u, col_api_p = st.columns(2)

        with col_api_u:

            api_user_in = st.text_input("司法院開放平臺帳號 (user)：", key="api_judicial_user")

        with col_api_p:

            api_pwd_in = st.text_input("司法院開放平臺密碼 (password)：", type="password", key="api_judicial_pwd")



        col_api_btn1, col_api_btn2 = st.columns([2, 1])

        with col_api_btn1:

            btn_test_auth = st.button("🔑 測試連線並換取 6 小時官方 Token", width="stretch", key="btn_test_judicial_auth")

        with col_api_btn2:

            btn_clear_token = st.button("✖️ 清除 Token", width="stretch", key="btn_clear_judicial_token")

            if btn_clear_token:

                st.session_state.pop("judicial_api_token", None)
                st.session_state.pop("opendata_platform_token", None)

                st.rerun()



        if btn_test_auth:

            if not api_user_in.strip() or not api_pwd_in.strip():

                st.warning("請先輸入司法院開放平臺帳號與密碼！")

            else:

                with st.spinner("正在連線至司法院驗證伺服器 (https://data.judicial.gov.tw/jdg/api/Auth)..."):

                    from import_judicial_opendata import JudicialOpenDataClient

                    client = JudicialOpenDataClient()

                    auth_res = client.authenticate(api_user_in.strip(), api_pwd_in.strip())

                    if auth_res.get("success"):

                        st.session_state["judicial_api_token"] = auth_res["token"]
                        try:
                            _mc = JudicialBatchMonthCrawler(account=api_user_in.strip(), password=api_pwd_in.strip())
                            _od_res = _mc.login()
                            _od_tok = _od_res.get("token") if isinstance(_od_res, dict) else ""
                            if _od_tok:
                                st.session_state["opendata_platform_token"] = _od_tok
                        except Exception:
                            pass

                        st.success(f"🎉 司法院官方驗證成功！取得 Token：`{auth_res['token'][:8]}...`（有效時間 6 小時）")

                    else:

                        st.error(f"❌ 司法院驗證失敗：{auth_res.get('error')}")



        cur_token = st.session_state.get("judicial_api_token", "")
        cur_opendata_token = st.session_state.get("opendata_platform_token", "") or cur_token

        if cur_token or cur_opendata_token:

            st.info(f"✅ **目前授權狀態**：已取得司法院官方通行 Token (`{(cur_token or cur_opendata_token)[:10]}...`)")

            

            crawler_mode_tab1, crawler_mode_tab2, crawler_mode_tab3 = st.tabs([

                "🚀 【全自動爬蟲】多月份裁判打包檔自動下載並入庫 (免手打案號)",

                "📋 【異動清單爬取】自動拉取司法院最新裁判清單 (JList)",

                "🔍 【單筆精確調閱】依完整裁判 JID 調閱全文 (JDoc)"

            ])



            with crawler_mode_tab1:

                st.markdown("##### 🚀 司法院開放平臺全月份裁判打包檔自動爬取與入庫")

                st.caption("登入成功後，爬蟲會自動連線司法院開放平臺資料目錄，自動抓取官方打包好的各月份裁判檔（每個月份約數萬至十餘萬筆判決），直接串流下載並自動解壓入庫！")

                

                if st.button("🔍 步驟一：自動爬取官方可用之月份裁判清單", width="stretch", key="btn_crawl_month_datasets"):

                    with st.spinner("爬蟲正在向司法院資料目錄查詢歷年月份裁判集..."):

                        month_crawler = JudicialBatchMonthCrawler(account=api_user_in, password=api_pwd_in)

                        res_ds = month_crawler.fetch_available_month_datasets(token=cur_opendata_token)

                        if res_ds.get("success"):

                            st.session_state["crawled_month_datasets"] = res_ds.get("datasets", [])

                            st.success(f"🎉 成功抓取到 {len(st.session_state['crawled_month_datasets'])} 項官方月份裁判資料集！")

                        else:

                            st.error(f"爬取資料集清單失敗: {res_ds.get('error')}")



                crawled_datasets = st.session_state.get("crawled_month_datasets", [])

                if crawled_datasets:

                    ds_titles = [f"{ds['title']} ｜ 格式: {ds['format']} (ID: {ds['fileSetId']})" for ds in crawled_datasets]

                    sel_ds_idx = st.selectbox(

                        "請選擇欲自動下載入庫之月份資料集：",

                        range(len(crawled_datasets)),

                        format_func=lambda i: ds_titles[i],

                        key="sel_crawled_ds_idx"

                    )

                    chosen_ds = crawled_datasets[sel_ds_idx]

                    st.write(f"**資料描述**：{chosen_ds.get('desc', '月份裁判全文打包檔')}")

                    

                    if st.button(f"📥 步驟二：自動下載並入庫【{chosen_ds['title']}】", type="primary", width="stretch", key="btn_download_month_dataset"):

                        prog_dl = st.progress(0.0)

                        stat_dl = st.empty()

                        stat_dl.info("正在連線司法院伺服器，啟動串流下載壓縮包中...")

                        def _dl_cb(bytes_done):

                            mb = bytes_done / (1024 * 1024)

                            stat_dl.info(f"已下載: {mb:.1f} MB (背景解壓縮與解析中)...")

                        

                        month_crawler = JudicialBatchMonthCrawler(account=api_user_in, password=api_pwd_in)

                        ingest_res = month_crawler.download_and_ingest_dataset(

                            file_set_id=chosen_ds["fileSetId"],

                            title=chosen_ds["title"],

                            token=cur_opendata_token,

                            progress_cb=_dl_cb

                        )

                        prog_dl.progress(1.0)

                        if ingest_res.get("success"):

                            st.balloons()

                            st.success(f"🎉 成功下載並解壓入庫！本次新增 {ingest_res['added']:,} 筆裁判，本機大庫總計已達 {ingest_res['total']:,} 筆！")

                        else:

                            st.error(f"下載入庫失敗: {ingest_res.get('error')}")



            with crawler_mode_tab2:

                st.markdown("##### 📋 自動拉取司法院最新異動裁判清單 (JList)")

                st.caption("由司法院官方 JList 介面自動拉取近 7 日裁判異動清單，免手動輸入案號即可批次調閱入庫。")

                if st.button("📥 自動拉取近 7 日 JList 清單", width="stretch", key="btn_fetch_jlist_auto"):

                    with st.spinner("正在向司法院 API 請求 JList 異動清單..."):

                        from import_judicial_opendata import JudicialOpenDataClient

                        client = JudicialOpenDataClient()

                        jlist_res = client.fetch_jlist(cur_token)

                        if jlist_res.get("success"):

                            raw_list = jlist_res.get("data", [])

                            if isinstance(raw_list, dict):

                                raw_list = raw_list.get("LIST") or raw_list.get("list") or []

                            st.session_state["cached_jlist"] = raw_list

                            st.success(f"✅ 成功取得最新異動清單，共 {len(raw_list)} 筆裁判！")

                        else:

                            st.error(f"拉取清單失敗：{jlist_res.get('error')}（提示：官方 API 僅於每日凌晨 00:00～06:00 開放）")



                cached_jlist = st.session_state.get("cached_jlist", [])

                if cached_jlist:

                    batch_count = 1 if len(cached_jlist) <= 1 else st.slider("選擇自動下載入庫筆數：", min_value=1, max_value=min(100, len(cached_jlist)), value=min(10, len(cached_jlist)))

                    if st.button(f"🚀 自動批次下載前 {batch_count} 筆裁判全文入庫", type="primary", width="stretch", key="btn_batch_jlist_ingest"):

                        from import_judicial_opendata import JudicialOpenDataClient, parse_official_opendata_record, OUTPUT_CATALOG_PATH, REPO_CATALOG_PATH

                        import json

                        client = JudicialOpenDataClient()

                        cur_c = json.loads(OUTPUT_CATALOG_PATH.read_text(encoding="utf-8")) if OUTPUT_CATALOG_PATH.exists() else []

                        existing_ids = {x.get("case_id") for x in cur_c if x.get("case_id")}

                        added_count = 0

                        p_bar = st.progress(0.0)

                        for idx_j, jid_item in enumerate(cached_jlist[:batch_count], 1):

                            jid_str = jid_item if isinstance(jid_item, str) else str(jid_item.get("JID") or "")

                            if jid_str:

                                doc_res = client.fetch_jdoc(jid_str, cur_token)

                                if doc_res.get("success"):

                                    p_doc = parse_official_opendata_record(doc_res.get("data", {}))

                                    if p_doc and p_doc.get("case_id") and p_doc["case_id"] not in existing_ids:

                                        cur_c.append(p_doc)

                                        existing_ids.add(p_doc["case_id"])

                                        added_count += 1

                            p_bar.progress(idx_j / batch_count)

                        for _cat_p in (OUTPUT_CATALOG_PATH.parent, REPO_CATALOG_PATH.parent):
                            try:
                                _cat_p.mkdir(parents=True, exist_ok=True)
                            except (FileExistsError, OSError):
                                pass
                        OUTPUT_CATALOG_PATH.write_text(json.dumps(cur_c, ensure_ascii=False, indent=2), encoding="utf-8")
                        REPO_CATALOG_PATH.write_text(json.dumps(cur_c, ensure_ascii=False, indent=2), encoding="utf-8")
                        try:
                            new_recs = [x for x in cur_c[-added_count:]] if added_count > 0 else []
                            if new_recs:
                                get_million_db_engine().batch_upsert_records(new_recs, batch_size=50, write_shards=False)
                        except Exception:
                            pass
                        st.success(f"🎉 批次同步完成！成功抓取並入庫 {added_count} 筆裁判全文！")



            with crawler_mode_tab3:

                st.markdown("##### 🚀 依指定裁判 JID 單筆抓取入庫：")

                col_jid_in, col_jid_act = st.columns([3, 1])

                with col_jid_in:

                    inp_api_jid = st.text_input(

                        "輸入欲調閱之裁判 JID (例如：`CHDM,100,訴,1552,20130517,2` 或 `TPAA,108,上,625,20191219,1`)：",

                        placeholder="例如：TPAA,108,上,625,20191219,1",

                        key="inp_api_fetch_jid"

                    )

                with col_jid_act:

                    btn_fetch_jdoc = st.button("📥 線上抓取入庫", type="primary", width="stretch", key="btn_fetch_api_jdoc")



                if btn_fetch_jdoc and inp_api_jid.strip():

                    with st.spinner(f"正在向司法院 API 調閱【{inp_api_jid.strip()}】裁判全文..."):

                        from import_judicial_opendata import JudicialOpenDataClient, parse_official_opendata_record, OUTPUT_CATALOG_PATH, REPO_CATALOG_PATH

                        import json

                        client = JudicialOpenDataClient()

                        doc_res = client.fetch_jdoc(inp_api_jid.strip(), cur_token)

                        if doc_res.get("success"):

                            doc_data = doc_res.get("data", {})

                            parsed_doc = parse_official_opendata_record(doc_data)

                            if parsed_doc and parsed_doc.get("case_id"):

                                for _cat_p in (OUTPUT_CATALOG_PATH.parent, REPO_CATALOG_PATH.parent):
                                    try:
                                        _cat_p.mkdir(parents=True, exist_ok=True)
                                    except (FileExistsError, OSError):
                                        pass
                                cur_c = json.loads(OUTPUT_CATALOG_PATH.read_text(encoding="utf-8")) if OUTPUT_CATALOG_PATH.exists() else []
                                cur_c.append(parsed_doc)
                                OUTPUT_CATALOG_PATH.write_text(json.dumps(cur_c, ensure_ascii=False, indent=2), encoding="utf-8")
                                REPO_CATALOG_PATH.write_text(json.dumps(cur_c, ensure_ascii=False, indent=2), encoding="utf-8")
                                try:
                                    get_million_db_engine().batch_upsert_records([parsed_doc], batch_size=10, write_shards=False)
                                except Exception:
                                    pass

                                st.success(f"🎉 成功由司法院 API 調閱並入庫：【{parsed_doc['title']}】！全文共 {len(parsed_doc.get('full_text',''))} 字。")

                            else:

                                st.warning("裁判資料已下載，但欄位格式解析異常。")

                        else:

                            st.error(f"調閱失敗：{doc_res.get('error')}（提示：官方 API 開放時段為每日凌晨 0 時至 6 時）")



    with op_tab_core:

        st.markdown("""

#### ⚡ 方式四：【母子庫架構】一鍵自百萬母庫萃取司律精華子庫 (Core Extraction)

本功能專為法學國考與 Streamlit 雲端極速部署設計。

直接自本機已結構化之百萬裁判母庫 (`judicial_1m_index.db`) 與權威判例庫 (`judicial_authority.db`)，一鍵提煉出專供國考複習、雲端部署與 AI 閱卷的輕量化子庫 (`judicial_exam_core.db` 與高壓縮 `.db.gz`)！



> **🌟 母子庫架構核心優勢**：

> 1. **全量國考法源 100% 完整收錄**：全量司法院大法官釋字、憲法法庭憲判字、最高法院經典判例要旨、大法庭裁定與庭會議決議。

> 2. **實質爭點純化去事實化**：按憲法法庭 ➔ 最高法院 ➔ 高等法院分層索引萃取，剔除程序瑣碎雜訊，GZIP 壓縮後體積可降至 25MB 內。

> 3. **唯讀防鎖作業 (Safe Read-Only)**：強制以唯讀 URI 模式連線母庫，絕不影響母庫安全與背景寫入。

> 4. **雲端 App 快速載入**：可直接隨 Git 儲存庫或 GitHub Release 部署，開機自動解壓掛載。

""")

        from config import DATA_DIR

        core_engine = get_million_db_engine()

        db_info = core_engine.get_db_info()

        core_path = DATA_DIR / "judicial_exam_core.db"

        core_exists = core_path.exists()

        core_sz_mb = (core_path.stat().st_size / (1024 * 1024)) if core_exists else 0



        c_col1, c_col2 = st.columns(2)

        with c_col1:

            st.markdown("**🏛️ 當前母庫狀態：**")

            st.info(f"- **名稱/狀態**：{db_info['title']}\n- **母庫路徑**：`{db_info.get('path', '')}`\n- **收錄總數**：`{db_info.get('count', 0):,}` 筆裁判")

        with c_col2:

            st.markdown("**⚖️ 司律精華子庫狀態：**")

            if core_exists:

                st.success(f"- **子庫檔案**：`judicial_exam_core.db`\n- **子庫容量**：`{core_sz_mb:.1f} MB` (符合雲端極速標準)\n- **狀態**：✅ 已就緒可供發布或使用")

            else:

                st.warning("- **子庫檔案**：尚未萃取\n- **預期容量**：約 20 ~ 60 MB (.db.gz < 25 MB)\n- **狀態**：⏳ 點選下方按鈕即可一鍵淬鍊提煉")



        st.markdown("##### ⚙️ 精華子庫萃取設定：")

        col_opt1, col_opt2 = st.columns([2, 1])

        with col_opt1:

            opt_filter_issue = st.checkbox("🎯 僅保留具備實質法律爭點裁判（自動排除純事實與程序裁定）", value=True, key="chk_core_filter_issue")

            opt_include_high = st.checkbox("🏛️ 優先收錄最高法院、最高行政法院與高等法院裁判要旨", value=True, key="chk_core_include_high")

        with col_opt2:

            opt_max_jud = st.selectbox(
                "萃取標竿裁判數量限制：",
                options=[35000, 50000, 100000, 10000, 0],
                format_func=lambda x: "旗艦預設上限 (100,000 筆)" if x == 0 else (f"前 {x:,} 筆 (雲端推薦)" if x == 35000 else f"前 {x:,} 筆"),
                key="sel_core_max_jud"
            )



        if st.button("🚀 立即啟動一鍵萃取：提煉司律精華子庫 + GZIP (export_exam_core_db)", type="primary", width="stretch", key="btn_run_core_export"):

            with st.spinner("正在以唯讀模式連線母庫並萃取國考精華子庫..."):

                try:

                    from export_exam_core_db import export_exam_core_database

                    out_p = export_exam_core_database(

                        output_path=core_path,

                        max_judgments=opt_max_jud,

                        dry_run=False,

                        verbose=False,

                        gzip_output=True,

                        filter_substantive_issue=opt_filter_issue,

                        prioritize_high_courts=opt_include_high,

                    )

                    st.balloons()

                    new_sz = out_p.stat().st_size / (1024 * 1024)

                    gz_p = Path(str(out_p) + ".gz")

                    gz_sz_txt = f"\n- 🗜️ 壓縮包容量：`{gz_p.stat().st_size / (1024 * 1024):.1f} MB`" if gz_p.exists() else ""

                    st.success(f"🎉 **司律核心精華子庫提煉成功！**\n\n- 📁 子庫路徑：`{out_p}`\n- 📦 子庫容量：`{new_sz:.1f} MB`{gz_sz_txt}\n- ⚡ 涵蓋全量釋字、憲判字、經典判例與分層實務標竿裁判！")

                    time.sleep(2)

                    st.rerun()

                except Exception as ce:

                    st.error(f"萃取作業失敗: {ce}")



# GitHub Release 實體資料庫直連網址與標籤頁

RELEASE_DB_VERSION = "v1.0.1-11991"

RELEASE_DB_URL = "https://github.com/FDfrankie/law-exam-evaluator/releases/download/v1.0.1-11991/judicial_authority.db"

RELEASE_TAG_URL = "https://github.com/FDfrankie/law-exam-evaluator/releases/tag/v1.0.1-11991"

MIN_VALID_DB_SIZE = 120 * 1024 * 1024  # 120MB 閥值（全量釋字813+憲判+萬則判例為 147MB+，小於 120MB 為舊版或殘檔）



_DB_ASSETS_INITIALIZED = False
_DB_ASSETS_LOCK = threading.Lock()


def ensure_database_assets() -> bool:
    """
    檢查實體 SQLite 資料庫是否存在；支援優先自動解壓隨附的 `judicial_exam_core.db.gz`
    或於雲端環境無實體權威庫時，從 GitHub Release 拉取至 PROJECT_ROOT/data/ 目錄。
    使用 threading.Lock 與記憶體標記防止重複執行與併發覆寫。
    """
    global _DB_ASSETS_INITIALIZED

    if _DB_ASSETS_INITIALIZED:
        return True

    with _DB_ASSETS_LOCK:
        if _DB_ASSETS_INITIALIZED:
            return True

        base_dir = Path(__file__).resolve().parent
        data_dir = base_dir.parent / "data" if (base_dir.parent / "data").exists() else base_dir / "data"
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

        db_target = data_dir / "judicial_authority.db"

        # 先嘗試自動解壓隨附之司律精華子庫 (judicial_exam_core.db.gz -> judicial_exam_core.db)
        core_ready = False
        try:
            from config import DATA_DIR as _CFG_DATA_DIR
            core_cands = [
                Path(_CFG_DATA_DIR) / "judicial_exam_core.db",
                base_dir / "data" / "judicial_exam_core.db",
                base_dir.parent / "data" / "judicial_exam_core.db",
                Path(tempfile.gettempdir()) / "judicial_exam_core.db",
            ]
            for cc in core_cands:
                unpacked = MillionJudgmentsSQLiteEngine._unpack_gz_if_needed(cc)
                if unpacked and MillionJudgmentsSQLiteEngine.is_valid_db(unpacked):
                    core_ready = True
                    break
        except Exception:
            pass

        version_file = data_dir / "judicial_authority.version"
        needs_refresh = False
        if db_target.exists():
            try:
                cur_ver = version_file.read_text(encoding="utf-8").strip() if version_file.exists() else ""
                if db_target.stat().st_size < MIN_VALID_DB_SIZE or (version_file.exists() and cur_ver != RELEASE_DB_VERSION):
                    needs_refresh = True
                else:
                    _DB_ASSETS_INITIALIZED = True
                    return True
            except OSError:
                needs_refresh = True

        # 檢查其他常見候選路徑是否存在現成資料庫（避免本機環境重複下載）
        try:
            from config import DATA_DIR
            cands = [
                Path(DATA_DIR) / "judicial_authority.db",
                base_dir / "data" / "judicial_authority.db",
                base_dir.parent / "data" / "judicial_authority.db",
                Path("data/judicial_authority.db"),
            ]
            db_target_resolved = db_target.resolve()
            for c in cands:
                if needs_refresh and c.resolve() == db_target_resolved:
                    continue
                if c.exists() and c.is_file() and c.stat().st_size >= MIN_VALID_DB_SIZE:
                    _DB_ASSETS_INITIALIZED = True
                    return True
        except Exception:
            pass

        # 若雲端已備妥解壓後之司律精華子庫 (含全量釋字/憲判/判例與精萃裁判)，可立即運作免卡下載
        if core_ready:
            _DB_ASSETS_INITIALIZED = True
            return True

        # 開始自 Release 串流下載至唯一暫存檔，通過校驗後再原子替換（絕不預先刪除既有資料庫）
        download_urls = [
            RELEASE_DB_URL,
            RELEASE_TAG_URL.replace("/releases/tag/", "/releases/download/") + "/judicial_authority.db",
        ]

        for url in download_urls:
            tmp_target = None
            try:
                tmp_fd, tmp_name = tempfile.mkstemp(prefix="judicial_authority_", suffix=".db.tmp", dir=str(data_dir))
                os.close(tmp_fd)
                tmp_target = Path(tmp_name)

                req = urllib.request.Request(
                    url,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                )
                with urllib.request.urlopen(req, timeout=180) as resp, open(tmp_target, "wb") as f_out:
                    while chunk := resp.read(1024 * 1024):  # 每次讀取 1MB
                        f_out.write(chunk)

                # 驗證檔案大小、SQLite magic header 與 PRAGMA quick_check 後再進行原子替換
                is_valid_sqlite = False
                if tmp_target.exists() and tmp_target.stat().st_size >= MIN_VALID_DB_SIZE:
                    with open(tmp_target, "rb") as chk_f:
                        if chk_f.read(16) == b"SQLite format 3\x00":
                            chk_conn = sqlite3.connect(f"{tmp_target.resolve().as_uri()}?mode=ro", uri=True, timeout=10.0)
                            try:
                                qc_row = chk_conn.execute("PRAGMA quick_check").fetchone()
                                is_valid_sqlite = bool(qc_row and str(qc_row[0]).lower() == "ok")
                            finally:
                                chk_conn.close()

                if is_valid_sqlite:
                    os.replace(tmp_target, db_target)
                    tmp_target = None
                    try:
                        v_fd, v_name = tempfile.mkstemp(prefix="judicial_authority_", suffix=".version.tmp", dir=str(data_dir))
                        os.close(v_fd)
                        v_tmp = Path(v_name)
                        v_tmp.write_text(RELEASE_DB_VERSION, encoding="utf-8")
                        os.replace(v_tmp, version_file)
                    except Exception:
                        pass
                    try:
                        st.toast("✅ 權威裁判大庫（釋字 + 憲判 + 經典判例）下載並載入完成！", icon="🎉")
                    except Exception:
                        pass
                    _DB_ASSETS_INITIALIZED = True
                    return True
            except Exception:
                pass
            finally:
                if tmp_target is not None:
                    try:
                        tmp_target.unlink(missing_ok=True)
                    except Exception:
                        pass

        if core_ready or (db_target.exists() and db_target.stat().st_size >= MIN_VALID_DB_SIZE):
            _DB_ASSETS_INITIALIZED = True
            return True
        return False





def get_db_path() -> str:
    """獲取權威見解與判例資料庫之最優先實體路徑（統一委派 config.get_db_path，消除重複實作）。"""
    from config import get_db_path as _config_get_db_path
    return str(_config_get_db_path())

def get_realtime_database_stats() -> dict:

    """

    動態穿透快取，即時查詢 SQLite 資料庫內的真實判例、憲判裁定與百萬裁判母庫總數。

    全程強制唯讀 URI 連線 (?mode=ro)，零鎖定風險。

    """

    try:

        ensure_database_assets()

    except Exception:

        pass

    stats = {

        "total_precedents": 0,

        "total_constitutional": 0,

        "total_authority": 0,

        "total_judgments": 0,

        "db_mode": "core",

        "db_title": "📂 裁判資料庫",

        "is_fallback": True,

        "is_cloud_fallback": True

    }

    try:

        mdb_inf = get_million_db_engine().get_db_info()

        stats["total_judgments"] = int(mdb_inf.get("count", 0) or 0)

        stats["db_mode"] = mdb_inf.get("mode", "empty")

        stats["db_title"] = mdb_inf.get("title", "📂 裁判資料庫")

    except Exception:

        pass

    try:
        db_path = get_db_path()
        if os.path.exists(db_path) and os.path.getsize(db_path) > 4096:
            uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=5.0)
            try:
                cur = conn.cursor()
                # 1. 查詢判例真實筆數
                p_cnt = 0
                try:
                    cur.execute("SELECT COUNT(*) FROM precedents")
                    p_cnt = cur.fetchone()[0] or 0
                except Exception:
                    pass
                if p_cnt > 0:
                    stats["total_precedents"] = p_cnt

                # 2. 查詢憲法裁決與解釋筆數
                auth_cnt = 0
                try:
                    cur.execute("SELECT COUNT(*) FROM authority_records")
                    auth_cnt = cur.fetchone()[0] or 0
                except Exception:
                    pass
                if auth_cnt == 0:
                    try:
                        cur.execute("SELECT COUNT(*) FROM constitutional_orders")
                        auth_cnt = cur.fetchone()[0] or 0
                    except Exception:
                        pass
                if auth_cnt > 0:
                    stats["total_constitutional"] = auth_cnt
                stats["is_fallback"] = False
                stats["is_cloud_fallback"] = False
            finally:
                conn.close()
    except Exception:
        pass



    stats["total_authority"] = stats["total_precedents"] + stats["total_constitutional"]



    # 兼容舊有鍵名與別名

    stats["precedents"] = stats["total_precedents"]

    stats["constitutional_orders"] = stats["total_constitutional"]

    stats["total"] = stats["total_authority"]

    return stats





@st.cache_data(ttl=1800, show_spinner=False)
def get_cached_home_corpus_stats() -> Dict[str, int]:
    """動態彙整首頁儀表板法規、條文與中央部會行政函釋即時筆數。"""
    stats = {"laws": 0, "articles": 0, "admin_rulings": 0, "orders_count": 0}
    try:
        articles, _meta, law_map = load_six_codes_data()
        stats["laws"] = len(law_map) if isinstance(law_map, dict) else 0
        stats["articles"] = len(articles) if isinstance(articles, list) else 0
    except Exception:
        pass
    try:
        rulings = get_all_administrative_rulings()
        stats["admin_rulings"] = len(rulings) if isinstance(rulings, (list, dict)) else 0
    except Exception:
        pass
    try:
        cre = get_cross_reference_engine()
        if cre:
            cre._ensure_orders_loaded()
            stats["orders_count"] = len(cre._orders_cache or {})
    except Exception:
        pass
    return stats


# ----------------- 模式 0: 首頁與系統導覽 (含隱私權政策與法律聲明) -----------------

if app_mode == MODE_HOME:

    # 先取得動態即時資料庫統計，供 Hero Banner 與儀表板同步呈現真實筆數
    db_stats = get_realtime_database_stats()
    _jud_cnt = int(db_stats.get("total_judgments", 0) or 0)
    _db_mode = db_stats.get("db_mode", "core")
    if _db_mode == "master" and _jud_cnt >= 1_000_000:
        _hero_status_badge = f"🟢 {_jud_cnt // 10000:,} 萬+ 裁判實時母庫就緒"
        _hero_db_chip = f"🏛️ {_jud_cnt:,} 筆實時實體裁判母庫"
    elif _db_mode == "remote":
        _hero_status_badge = "🌐 本機裁判母庫遠端橋接就緒"
        _hero_db_chip = "🏛️ 本機裁判母庫即時連線"
    elif _jud_cnt > 0:
        _hero_status_badge = f"⚖️ {_jud_cnt:,} 筆司律精萃裁判子庫就緒"
        _hero_db_chip = f"🏛️ {_jud_cnt:,} 筆實務精萃裁判 + 全量釋字判例"
    else:
        _hero_status_badge = "⚖️ 權威判例與憲判大庫就緒"
        _hero_db_chip = f"🏛️ {db_stats.get('total_authority', 0):,} 筆釋字憲判與判例要旨"

    hero_html = f"""<div style="padding: 26px 32px; border-radius: 16px; background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 50%, #2563eb 100%); color: white; margin-bottom: 24px; box-shadow: 0 10px 25px -5px rgba(30, 58, 138, 0.25), 0 8px 10px -6px rgba(30, 58, 138, 0.2); border: 1px solid rgba(255, 255, 255, 0.12);">
    <div style="display: inline-flex; align-items: center; gap: 8px; background: rgba(255, 255, 255, 0.14); backdrop-filter: blur(8px); padding: 4px 14px; border-radius: 9999px; font-size: 0.84rem; font-weight: 600; color: #bfdbfe; margin-bottom: 12px; border: 1px solid rgba(255, 255, 255, 0.18);">
        <span>⚖️ 司律法學研析平台</span>
        <span style="opacity: 0.4;">•</span>
        <span style="color: #6ee7b7;">{_hero_status_badge}</span>
    </div>
    <h1 style="color: #ffffff; margin: 0 0 10px 0; font-size: 2.15rem; font-weight: 800; letter-spacing: -0.02em; line-height: 1.25;">
        司律考試批改、命題、判解檢索與六法研析平台
    </h1>
    <p style="color: #cbd5e1; font-size: 1.02rem; line-height: 1.65; margin: 0 0 16px 0; max-width: 980px;">
        整合手寫試卷批改、司律一二試模擬命題、歷屆真題庫、判例／決議／大法庭／憲判字統一檢索、智慧六法與個人筆記整理的一站式研習工具。
    </p>
    <div style="display: flex; flex-wrap: wrap; gap: 8px;">
        <span style="background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.15); padding: 3px 10px; border-radius: 6px; font-size: 0.82rem; color: #e2e8f0;">{_hero_db_chip}</span>
        <span style="background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.15); padding: 3px 10px; border-radius: 6px; font-size: 0.82rem; color: #e2e8f0;">📜 全國六法法規 & 中央行政命令</span>
        <span style="background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.15); padding: 3px 10px; border-radius: 6px; font-size: 0.82rem; color: #e2e8f0;">📝 手寫試卷掃描批閱</span>
        <span style="background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.15); padding: 3px 10px; border-radius: 6px; font-size: 0.82rem; color: #e2e8f0;">✍️ IRAC 參考擬答</span>
        <span style="background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.15); padding: 3px 10px; border-radius: 6px; font-size: 0.82rem; color: #e2e8f0;">🛡️ 案號真實性核對</span>
    </div>
</div>"""
    st.markdown(hero_html, unsafe_allow_html=True)

    # 今日讀書工作台
    with st.container(border=True):
        st.markdown("#### 📅 今日讀書工作台")
        wb_c1, wb_c2, wb_c3 = st.columns(3)
        with wb_c1:
            try:
                _acc_stats = get_subject_accuracy_stats() or {}
                _wrong_total = int(_acc_stats.get("total_unmastered", 0) or 0)
                st.metric("待複習錯題", f"{_wrong_total} 題")
            except Exception:
                st.metric("待複習錯題", "0 題")
            if st.button("📌 去複習錯題", key="btn_wb_wrong", width="stretch"):
                navigate_to(MODE_BANK)
            if st.button("🎯 重測我的錯題", key="btn_wb_retest_wrong", width="stretch"):
                from mcq_bank_manager import sample_wrong_mcqs
                _wr_qs = sample_wrong_mcqs(limit=15, wrong_items=get_wrong_mcqs())
                if _wr_qs:
                    _wr_qs = [{**q, "question_no": i + 1} for i, q in enumerate(_wr_qs)]
                    _clear_stage1_exam_answers()
                    st.session_state["stage1_exam_data"] = {
                        "subject": "錯題重測",
                        "topic": "我的錯題強化重測",
                        "total_count": len(_wr_qs),
                        "questions": _wr_qs,
                        "answer_key": {
                            str(i + 1): str(q.get("answer") or q.get("correct_answer") or "").strip().upper()
                            for i, q in enumerate(_wr_qs)
                        },
                    }
                    navigate_to(MODE_GEN)
                else:
                    st.info("目前沒有待複習的錯題。")
        with wb_c2:
            _tb_done = len(st.session_state.get("textbook_completed_topics", set()))
            st.metric("體系教科書已完成", f"{_tb_done} 講次")
            if st.button("📖 繼續閱讀", key="btn_wb_textbook", width="stretch"):
                navigate_to(MODE_TEXTBOOK)
        with wb_c3:
            if is_developer():
                try:
                    import distill_samsung_notes as _dsn_wb
                    _wb_meta = _dsn_wb.get_existing_db_note_meta()
                    st.metric("個人筆記庫", f"{len(_wb_meta)} 份")
                except Exception:
                    st.metric("個人筆記庫", "—")
            else:
                st.metric("實務裁判收錄", f"{_jud_cnt:,} 筆")
            if st.button("⚖️ 查閱智慧六法", key="btn_wb_six", width="stretch"):
                navigate_to(MODE_SIX_CODES)
        with st.expander("⭐ 我的考前爭點本", expanded=False):
            from views.bookmarks_helper import (
                get_bookmarks,
                remove_bookmark,
                clear_bookmarks,
                export_bookmarks_markdown,
                export_bookmarks_docx,
                export_bookmarks_anki,
            )
            _dev_bm = is_developer()
            _bms = get_bookmarks(is_dev=_dev_bm)
            if not _bms:
                st.caption("尚未收藏任何法條、裁判或爭點。可在智慧六法或裁判摘要頁點擊「⭐ 收藏爭點本」。")
            else:
                st.caption(f"目前已收藏 **{len(_bms)} 筆** 重點條文與裁判：")
                for _bm_idx, _bm in enumerate(_bms[:10]):
                    _bm_id = str(_bm.get("id") or "")
                    _bm_cat = _bm.get("category") or _bm.get("source_type") or "爭點"
                    _row_l, _row_r = st.columns([6, 1])
                    with _row_l:
                        st.markdown(f"- **[{_bm_cat}] {_bm.get('title', '')}**：{str(_bm.get('content', ''))[:80]}...")
                    with _row_r:
                        if st.button("🗑️ 移除", key=f"btn_rm_bm_{_bm_idx}_{_bm_id}", width="stretch", disabled=not bool(_bm_id)):
                            remove_bookmark(_bm_id, is_dev=_dev_bm)
                            st.rerun()
                _bm_c1, _bm_c2, _bm_c_anki, _bm_c3 = st.columns([1.1, 1.1, 1.1, 0.7])
                with _bm_c_anki:
                    try:
                        st.download_button(
                            "🃏 匯出 Anki (.apkg)",
                            data=export_bookmarks_anki(_bms),
                            file_name="law_exam_bookmarks.apkg",
                            mime="application/octet-stream",
                            key="dl_bookmarks_anki",
                            width="stretch",
                        )
                    except Exception:
                        pass
                with _bm_c1:
                    st.download_button(
                        "⬇️ 匯出 Markdown 總複習講義",
                        data=export_bookmarks_markdown(_bms).encode("utf-8"),
                        file_name="exam_bookmarks_review.md",
                        mime="text/markdown",
                        key="dl_bookmarks_md",
                        width="stretch",
                    )
                with _bm_c2:
                    try:
                        st.download_button(
                            "⬇️ 匯出 Word 總複習講義 (.docx)",
                            data=export_bookmarks_docx(_bms),
                            file_name="exam_bookmarks_review.docx",
                            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            key="dl_bookmarks_docx",
                            width="stretch",
                        )
                    except Exception:
                        pass
                with _bm_c3:
                    if st.button("🧹 清空全部", key="btn_clear_bookmarks_home", width="stretch"):
                        clear_bookmarks(is_dev=_dev_bm)
                        st.rerun()

    # 內嵌歷次評分成長曲線與弱點診斷（Feature #4，免新增頂層功能）
    try:
        from views.analytics_helper import render_evaluation_analytics_panel
        render_evaluation_analytics_panel(expanded=False)
    except Exception:
        pass

    # 平台資源即時統計儀表板（動態快取統計資料庫實體筆數）
    total_mcq_cnt = len(get_cached_stage1_mcqs())
    qpool_stats = get_cached_question_pool_stats()
    home_corpus_stats = get_cached_home_corpus_stats()
    _law_cnt = home_corpus_stats.get("laws", 0)
    _art_cnt = home_corpus_stats.get("articles", 0)
    _ruling_cnt = home_corpus_stats.get("admin_rulings", 0)

    m_c1, m_c2, m_c3, m_c4 = st.columns(4)
    m_c1.metric(
        "📜 全國法規與核心條文",
        f"{_law_cnt:,} 部 / {_art_cnt:,} 條" if _art_cnt > 0 else "核心六法典藏",
        "含全國法規與中央部會行政命令",
    )
    m_c2.metric(
        "🏛️ 實務裁判與權威見解",
        f"{_jud_cnt:,} 筆" if _jud_cnt > 0 else f"{db_stats['total_authority']:,} 筆",
        f"判例 {db_stats['total_precedents']:,} ｜ 憲判釋字大庭 {db_stats['total_constitutional']:,}",
    )
    m_c3.metric(
        "🏢 中央部會權威行政函釋",
        f"{_ruling_cnt:,} 則" if _ruling_cnt > 0 else "實時擴充函釋庫",
        "經濟部/金管會/法務部/勞動部",
    )
    m_c4.metric(
        "🎯 題庫大系與社群共享",
        f"{qpool_stats.get('community_total', 0):,} 題",
        f"一試選擇 {total_mcq_cnt:,} ｜ 模擬命題 {qpool_stats.get('total', 0)}",
    )

    if db_stats.get("is_cloud_fallback") or db_stats.get("is_fallback"):
        st.caption(f"☁️ 雲端基準統計：⚖️ 權威判例：**{db_stats['total_precedents']:,}** 筆 ｜ 🏛️ 憲判與釋字：**{db_stats['total_constitutional']:,}** 筆 ｜ 總權威裁判庫存：**{db_stats['total_authority']:,}** 筆 (雲端唯讀快取模式)")
    else:
        st.caption(f"⚡ 即時資料庫連線統計：⚖️ 權威判例：**{db_stats['total_precedents']:,}** 筆 ｜ 🏛️ 憲判與釋字：**{db_stats['total_constitutional']:,}** 筆 ｜ 總權威裁判庫存：**{db_stats['total_authority']:,}** 筆 ｜ 社群共享題庫：**{qpool_stats.get('community_total', 0):,}** 題")

    # 🛡️ 使用者權益保障與題目共享說明 (優雅折疊提示，不干擾主畫面)
    with st.expander("🛡️ 【使用者權益保障、個人作答絕對隔離與題目共享原則】點此查看詳情", expanded=False):
        st.markdown("""
1. **題目公開共享原則**：本平台致力於法學教育與國考資源均平，凡使用者輸入或上傳之客觀考試題目，將自動去識別化與去重後納入社群公開共享題庫，供廣大考生研習。
2. **個人作答絕對隔離**：考生的手寫答卷筆跡、批改分數與個人評語報告**嚴格隔離加密保護**（🔒 僅限開發者本人調閱），絕不對外公開。
3. **權利人優先下架保障**：若您上傳之試題內容涉及補習班獨家改編著作、期中考私人考卷，或有任何著作權、隱私疑慮，請隨時於下方【權益回報】標籤頁提出，作者將於核實後即刻優先移除！
        """)

    _home_sections = [
        "🧭 十大核心模組快速導覽",
        "🔒 隱私權保護政策",
        "📜 著作權與合理使用",
        "⚖️ 法律聲明與條款",
        "📩 權益回報與移除申請",
    ]
    if st.session_state.pop("home_default_tab_privacy", False):
        set_pending_widget_value("home_section_radio", "🔒 隱私權保護政策")
    sync_pending_widget_keys(["home_section_radio"])
    home_section = st.radio(
        "首頁導覽分頁：",
        _home_sections,
        horizontal=True,
        key="home_section_radio",
        label_visibility="collapsed",
    )

    if home_section == "🧭 十大核心模組快速導覽":
        st.subheader("🧭 平台法學核心模組一覽（點擊即可直接進入）")
        nav_cards = [
            (MODE_TEXTBOOK, "📖 體系教科書", "自動彙整最新實務判解、憲判字與學說爭點，為任何主題編撰具備司律考用深度的章節體系教科書與可匯出教材。"),
            (MODE_EVAL, "📝 試卷批改", "支援手機拍照、手寫掃描 PDF 與 Word 試卷上傳，自動執行智慧辨識、爭點命中分析與四大維度閱卷評分。"),
            (MODE_GEN, "🎯 模擬命題", "支援互動式考點列表增刪、AI 一試/二試客製命題、全真選擇題隨機抽考、空白練習卷匯出與錯題本弱點複習。"),
            (MODE_BANK, "📚 歷年真題", "收錄考選部司律、司法特考、臺大政大法研所轉學考歷屆真題與最新試卷，一鍵刷新與在線實戰。"),
            (MODE_ANS, "✍️ 擬答生成", "針對二試申論實例題，自動撰寫具備高分水準之開標、請求權基礎、實務學說對比與事實涵攝示範擬答。"),
            (MODE_SEARCH, "🔍 法學檢索", "支援專業布林語法檢索、原判例／最高院決議／高院法律座談會篩選、審級歷審脈絡鏈，以及相同/相反見解比對。"),
            (MODE_QA, "💬 法律問答", "單一搜尋欄支援條文定位、實務爭點剖析、法定金額精算（車損折舊/資遣費/剩餘財產/應繼特留分等）與存證信函草擬。"),
            (MODE_SUMMARIZER, "📑 裁判精鍊", "輸入案號縮寫或貼上全文，快速提煉六大標準化核心要旨，並搭配實體裁判案號防偽核驗與卡片快速檢視。"),
            (MODE_SIX_CODES, "⚖️ 智慧六法", "串接法條全文、立法院修法理由與新舊條文對照、關聯法規命令細則、部會函釋、大法庭判解與一鍵出題/脈絡追蹤。"),
            (MODE_SFT, "📥 法學筆記", "個人法學筆記工坊：三步工作流支援讀書筆記整理、Anki 爭點閃卡、重點速查表與考前大抄！"),
        ]
        for row_i in range(0, len(nav_cards), 3):
            cols = st.columns(3)
            for col_i in range(3):
                if row_i + col_i < len(nav_cards):
                    target_m, card_title, card_desc = nav_cards[row_i + col_i]
                    with cols[col_i]:
                        with st.container(border=True):
                            st.markdown(f"#### {card_title}")
                            st.caption(card_desc)
                            if st.button(f"🚀 前往【{card_title[2:]}】", key=f"btn_home_nav_{row_i}_{col_i}", width="stretch"):
                                navigate_to(target_m)

    elif home_section == "🔒 隱私權保護政策":
        st.subheader("🔒 隱私權保護與個人資料防護聲明")
        st.caption("最後更新日期：2026 年 10 月 ｜ 遵循中華民國《個人資料保護法》與最新資訊安全規範")
        st.markdown("""
#### 一、學習資料雙軌分流處理架構（試題公開演練 vs 個人作答絕對隔離）
本平台依據《個人資料保護法》及誠信原則，對使用者上傳之學習資料實施嚴格的**雙軌技術安全隔離**：
1. **客觀試卷題目（社群公開演練庫）**：
   - 當您使用「試卷批改」、「擬答生成」或「模擬命題」功能時，客觀試題文字經去識別化與雜湊重複性比對後，將收錄於**社群公開演練題庫**。

   - 題庫內容僅包含純粹法學案例情境與題目本體，絕不包含任何考生個人身分特徵或私密資訊，專供全體考生精進法理分析與無償研習之用。

2. **考生個人答卷與批閱評析（🔒 端對端絕對加密隔離）**：

   - 您所上傳之手寫筆跡影像、答題內容、得分診斷報告與答題重構建議，均寫入**個人專屬隔離儲存庫**。

   - **此區域受到最高層級存取控制保護，一般使用者及任何外部第三方絕對無法檢索、調閱或跨帳號瀏覽他人之作答紀錄**。



#### 二、傳輸安全與金鑰憑證保障

- 您所輸入之人工智慧連線金鑰或官方平台存取憑證，僅於瀏覽器當次作業階段之記憶體中加密運作，專用於發起 HTTPS 安全加密請求。

- 本平台**絕不於持久性伺服器中保留、記錄或向未授權之外部主機外洩您的私有存取憑證**。



#### 三、個人資料保護權益行使管道

- 依《個人資料保護法》第 3 條規定，您得就您所提交之個人答題紀錄，隨時透過「📩 使用者權益回報與資料移除申請」提出查詢、更正或請求永久刪除，系統管理員將於核實後優先完成資料淨化作業。

        """)



    elif home_section == "📜 著作權與合理使用":

        st.subheader("📜 著作權與學術合理使用政策")

        st.markdown("""

#### 一、公共領域之政府公開法學資訊（依法不得為著作權標的）

依據中華民國《著作權法》第 9 條第 1 項規定，本平台所收錄與檢索之下列法學資料，均屬公共領域（Public Domain）開放資訊，依法不得為著作權之標的：

1. **憲法、法律、命令或公文**：包含《全國法規資料庫》之法律、法規命令、施行細則、立法院公報立法理由，以及各中央主管機關之行政函釋與令函。

2. **司法機關之裁判與公報文書**：憲法法庭判決、大法官解釋、最高法院與最高行政法院大法庭裁定、各級法院裁判書、原判例、庭長法官聯席會議決議、高等法院座談會紀錄。

3. **國家考試試題**：考選部依法舉行之公務人員與專技人員考試試題（《著作權法》第 9 條第 1 項第 5 款）。



#### 二、學術文獻與個人讀書筆記之合理使用界限

1. **學說爭點摘要**：本平台引述之學者通說與實務有力見解，係為法學研究與教學評析所必要，合於《著作權法》第 52 條與第 65 條合理使用標準。

2. **補習班講義與私人筆記保護**：嚴禁將未經授權之受著作權保護講義作為商業販售使用。若有爭議題目，著作權人可隨時申請下架。

        """)



    elif home_section == "⚖️ 法律聲明與條款":

        st.subheader("⚖️ 法律免責聲明與服務條款")

        st.markdown("""

#### 一、非正式法律意見與非律師代理聲明

1. 本平台由 AI 生成之所有評閱分析、高分擬答、爭點整理與法學摘要，**純屬國家考試準備與學術自學之輔助參考，絕不構成具體個案之正式法律意見（Legal Advice）**。

2. 若您遇有具體訴訟糾紛，請務必諮詢合法執業律師或尋求法律扶助基金會協助。



#### 二、實務效力核實提醒

- 原判例與舊決議依《法院組織法》第 57 條之 1 規定已停止適用其法源位階，改為一般裁判見解；最新實務見解仍請隨時參照司法院與憲法法庭官方公告。



#### 三、裁判引用真實性保證與正本核驗機制聲明

1. **堅決杜絕 AI 幻覺虛構案號**：本系統已全面啟用實時防偽校驗引擎，所有 AI 評閱、擬答、問答與教科書生成內容中所引述之法院裁判字號、大法官解釋與憲法法庭判決，均逐一穿透比對司法院實體裁判大庫與權威判例庫。

2. **官方正本雙軌直連**：經比對無誤之實體裁判均自動附加司法院裁判書官方檢索連結；若查無實體裁判文書，系統將主動以醒目警示標註，防範考生或實務工作者誤信不實字號。

        """)



    elif home_section == "📩 權益回報與移除申請":

        st.subheader("📩 使用者權益回報與資料移除申請")

        st.write("若您對平台收錄之試題題目有著作權疑慮、希望下架特定題目，或希望刪除您先前上傳之個人作答紀錄，請填寫下方表單：")

        with st.form("home_author_feedback_form"):

            fb_cat = st.selectbox(

                "回報類別：",

                [

                    "題目著作權疑慮／申請下架移除",

                    "個人作答與評閱紀錄刪除申請",

                    "AI 評閱法理或爭點錯誤糾正",

                    "功能建議與系統 Bug 回報",

                    "其他法律或隱私事宜"

                ]

            )

            fb_desc = st.text_area(

                "詳細說明（請提供欲移除之題目關鍵字、考卷名稱或問題描述）：",

                height=140,

                placeholder="例如：請協助下架某題目，該題目包含某補習班專利商標法特定改編例題..."

            )

            fb_contact = st.text_input("您的聯絡 Email 或稱呼（選填，便於通知處理進度）：")

            fb_submit = st.form_submit_button("📤 立即向作者提交回報", type="primary")



            if fb_submit:

                if not fb_desc.strip():

                    st.error("請填寫詳細說明內容！")

                else:

                    try:

                        rep_id = save_author_feedback(category=fb_cat, description=fb_desc, contact=fb_contact)

                        st.success(f"✅ 回報已成功送達！案件編號：`#{rep_id}`。管理員將於核實後優先處理，感謝您協助維護平台合規與品質。")

                    except Exception as efb:

                        st.error(f"提交失敗: {efb}")



elif app_mode == MODE_TEXTBOOK or any(k in str(app_mode) for k in ["教科書", "體系教科書", "專題教科書", "自學"]):

    render_textbook_learning_view()



elif app_mode == MODE_EVAL or any(k in app_mode for k in ["試卷", "評分", "批改", "手寫"]):

    st.header("📝 司律申論試卷 - 智慧擬真批改與深度診斷")

    st.write("上傳考生的手寫試卷照片、PDF 檔或 Word 電子稿，系統將自動進行 OCR 辨識、爭點比對與四大維度評分。")

    with st.expander("⏱️ 二試全真限時模擬考場與配速診斷", expanded=False):
        render_stage2_mock_arena_panel(key_prefix="m1_s2")
    try:
        from views.analytics_helper import render_evaluation_analytics_panel
        render_evaluation_analytics_panel(expanded=False)
    except Exception:
        pass



    col1, col2 = st.columns([1, 1])



    with col1:

        st.subheader("1. 題目與標準")

        if "question_text_content" not in st.session_state:

            st.session_state.question_text_content = ""

        if "rubric_text_content" not in st.session_state:

            st.session_state.rubric_text_content = ""



        if st.session_state.get("imported_from_bank_label"):

            c_info1, c_info2 = st.columns([4, 1])

            with c_info1:

                st.success(f"🎉 已成功自題庫帶入：**{st.session_state['imported_from_bank_label']}**！\n試題已自動填入下方，請於右側直接上傳考生作答即可開始評閱。")

            with c_info2:

                if st.button("✖️ 清除題目", key="btn_clear_imported_q"):

                    st.session_state.question_text_content = ""

                    st.session_state.rubric_text_content = ""

                    st.session_state.imported_from_bank_label = ""
                    st.session_state["chosen_eval_lecture_full_text"] = ""

                    st.rerun()



        q_input_mode = st.radio(

            "題目提供方式：",

            ["✍️ 手動輸入題目文字", "📷 拍照 / 圖片上傳試題 (AI 自動 OCR)", "🎯 從雲端實戰試題與百題演練挑選 (含民法百題/考古題)", "👥 從社群考生共享題庫挑選題目"],

            horizontal=True

        )



        new_extracted_q = None

        if q_input_mode == "🎯 從雲端實戰試題與百題演練挑選 (含民法百題/考古題)":

            if not is_developer():

                st.warning("🔒 【個人雲端實戰試題庫已受保護】基於著作權與個人資料保護，個人雲端實戰試題與百題演練庫僅限開發者本人授權調閱。一般訪客請使用【✍️ 手動輸入】、【📷 拍照上傳】或【👥 社群共享題庫】進行作答與評分，或於左側邊欄輸入開發者金鑰解鎖。")

            else:

                drive_questions = [x for x in drive_notes if x.get("doc_nature") == "question"]

                if drive_questions:

                    q_subs = ["全部考科"] + sorted(list(set(x["subject"] for x in drive_questions)))

                    c_dq1, c_dq2 = st.columns([1, 2])

                    with c_dq1:

                        sel_dq_sub = st.selectbox("題目考科篩選：", q_subs, key="sel_drive_q_sub")

                    filtered_dqs = [x for x in drive_questions if sel_dq_sub == "全部考科" or x["subject"] == sel_dq_sub]

                    with c_dq2:

                        q_labels = [f"{q.get('tag', '【實戰試題】')} 【{q['subject']}】{q['filename']}" for q in filtered_dqs]

                        sel_dq_idx = st.selectbox("選擇實戰試題或百題檔案：", range(len(filtered_dqs)), format_func=lambda i: q_labels[i], key="sel_drive_q_file")

                    

                    chosen_dq = filtered_dqs[sel_dq_idx]

                    if st.button("📥 一鍵帶入此試題進行作答與評分", type="primary", key="btn_apply_drive_q"):

                        with st.spinner(f"正在自雲端試題庫載入《{chosen_dq['filename']}》..."):

                            q_extracted_text = read_note_text(chosen_dq["path"], max_pages=10, auto_ocr=True)

                            st.session_state.question_text_content = q_extracted_text if q_extracted_text else f"【實戰試題】：{chosen_dq['filename']}"

                            st.session_state.imported_from_bank_label = f"{chosen_dq.get('tag', '【實戰試題】')}《{chosen_dq['filename']}》"

                            st.rerun()

                else:

                    st.info("💡 目前雲端硬碟中暫未偵測到實戰試題或百題檔案。")



        elif q_input_mode == "👥 從社群考生共享題庫挑選題目":

            comm_questions = get_community_questions(limit=100)

            if comm_questions:

                q_titles = [f"【{q.get('subject', '法學')}】{q.get('stem_text', '')[:42]}... ({q.get('created_at', '')[:10]})" for q in comm_questions]

                sel_comm_q_idx = st.selectbox("選擇社群考生共享試題：", range(len(comm_questions)), format_func=lambda i: q_titles[i], key="sel_comm_q_m1")

                if st.button("📥 帶入此題進行評分", key="btn_apply_comm_q"):

                    chosen_q = comm_questions[sel_comm_q_idx]

                    st.session_state.question_text_content = chosen_q.get("stem_text", "")

                    st.session_state.rubric_text_content = chosen_q.get("reference_answer", "")

                    st.session_state.imported_from_bank_label = f"社群題庫【{chosen_q.get('subject')}】"

                    st.rerun()

            else:

                st.info("💡 目前社群共享庫中暫無試題，您所輸入或上傳之試題評分後將自動典藏共享！")



        elif q_input_mode == "📷 拍照 / 圖片上傳試題 (AI 自動 OCR)":

            q_tab_cam, q_tab_file = st.tabs(["📸 即時拍照", "📁 上傳照片 / PDF"])

            with q_tab_cam:

                cam_pic = st.camera_input("使用相機拍攝試題：", key="camera_question_input")

                if cam_pic is not None:

                    try:

                        pil_cam = Image.open(cam_pic)

                        with st.spinner("🔍 正在使用 Gemini OCR 文字辨識辨識試題照片..."):

                            new_extracted_q = ocr_handwritten_images(

                                [pil_cam],

                                prompt_hint="這是一份國家考試或法學考試之試題題幹，請精準辨識並謄錄其案件事實、當事人主張與問題子題。"

                            )

                    except Exception as ce:

                        st.error(f"相機照片辨識失敗: {ce}")

            with q_tab_file:

                q_up = st.file_uploader(

                    "選取試題照片或 PDF 檔：",

                    type=["jpg", "jpeg", "png", "webp", "pdf", "docx"],

                    key="uploader_question_input"

                )

                if q_up is not None:

                    try:

                        with st.spinner("🔍 正在解析試題檔案與執行 OCR 辨識..."):

                            txt_q, imgs_q = parse_document(q_up.getvalue(), q_up.name, auto_ocr_handwriting=True)

                            if txt_q and len(txt_q.strip()) > 20:

                                new_extracted_q = txt_q.strip()

                            elif imgs_q:

                                new_extracted_q = ocr_handwritten_images(

                                    imgs_q,

                                    prompt_hint="這是一份法學考試試卷題目，請精確謄錄案件事實、問題與子題配分。"

                                )

                    except Exception as qfe:

                        st.error(f"試題檔案解析失敗: {qfe}")



            if new_extracted_q:

                if new_extracted_q != st.session_state.get("last_extracted_q"):

                    st.session_state.question_text_content = new_extracted_q

                    st.session_state.last_extracted_q = new_extracted_q

                    st.success("✅ 題目已成功辨識！內容已自動填入下方，您可直接檢視或微調：")



        question_text = st.text_area(

            "請輸入或確認考試題目內容：",

            value=st.session_state.question_text_content,

            height=180,

            placeholder="例如：甲向乙借款新臺幣1000萬元，並將其所有之A屋設定普通抵押權予乙以供擔保..."

        )

        st.session_state.question_text_content = question_text



        # 開發者專屬：自 Google Drive 講義庫選取評分標準 (真傳講義給 AI 閱卷)

        chosen_eval_lecture_text = ""

        if is_developer() and drive_notes:

            with st.expander("📚 從 Google Drive 講義挑選評分標準 (真傳講義給 AI 閱卷)", expanded=False):

                st.caption("選取 Google Drive 中的名師講義或手寫筆記，系統將提取其真實全文作為閱卷最高法理標準，杜絕 AI 憑空瞎編！")

                eval_note_opts = ["(不指定講義，由 AI 自行推導)"] + [f"【{n['subject']}】{n['filename']}" for n in drive_notes]

                sel_eval_note_str = st.selectbox("挑選評分依據講義：", eval_note_opts, key="sel_eval_drive_note")

                if sel_eval_note_str != "(不指定講義，由 AI 自行推導)":

                    chosen_eval_note = drive_notes[eval_note_opts.index(sel_eval_note_str) - 1]

                    render_developer_pdf_action_bar(chosen_eval_note, unique_key="eval_note_bar")

                    from ingest_user_notes_to_sft import get_full_drive_note_content

                    n_peek = get_full_drive_note_content(chosen_eval_note, auto_ocr=False)

                    if n_peek.get("char_count", 0) > 0:

                        st.caption(f"⚡ 本講義已就緒（收錄 **{n_peek['char_count']:,}** 字元法學精華要旨，點擊下方即可立即套用）")

                        if st.toggle("👁️ 預覽此講義已提取之爭點與精華摘要", value=False, key="tgl_eval_rubric_preview"):

                            st.text_area("講義摘要預覽：", value=n_peek["text"][:2000] + ("..." if len(n_peek["text"]) > 2000 else ""), height=120, disabled=True)

                    else:

                        st.caption("ℹ️ 本講義為手寫或掃描原稿，點擊下方將自動調用 Gemini 多模態視覺 OCR 進行高解析辨識並建立快取。")



                    if st.button("📥 一鍵將此講義全文帶入評分標準", key="btn_apply_eval_note"):

                        with st.spinner(f"正在自 Google Drive 提取《{chosen_eval_note['filename']}》全文..."):

                            n_info = get_full_drive_note_content(chosen_eval_note, auto_ocr=True)

                            if n_info.get("text"):

                                st.session_state["rubric_text_content"] = f"【官方評分標準依據 - 《{chosen_eval_note['filename']}》】：\n" + n_info["text"][:30000]

                                st.session_state["chosen_eval_lecture_full_text"] = n_info["text"]

                                st.success(f"已成功提取《{chosen_eval_note['filename']}》全文（{n_info['char_count']:,} 字元）作為評分依據！")

                                st.rerun()



        rubric_text = st.text_area(

            "評分標準 / 參考擬答 (選填，留空則由 AI 自律法學知識庫推導)：",

            value=st.session_state.get("rubric_text_content", ""),

            height=110,

            placeholder="可貼入補習班爭點、評分大綱或最高法院判決字號..."

        )

        st.session_state.rubric_text_content = rubric_text



    with col2:

        st.subheader("2. 上傳考生作答")

        uploaded_files = st.file_uploader(

            "拖曳或選取檔案 (支援 JPG, PNG, PDF, Word docx，可多選)：",

            type=["jpg", "jpeg", "png", "webp", "pdf", "docx"],

            accept_multiple_files=True

        )



        all_images = []

        all_texts = []



        if uploaded_files:

            for f in uploaded_files:

                txt, imgs = parse_document(f.getvalue(), f.name)

                if txt:

                    all_texts.append(txt)

                if imgs:

                    all_images.extend(imgs)



            total_extracted_chars = sum(len(t) for t in all_texts if not t.startswith("["))

            if total_extracted_chars > 0:

                st.success(f"已成功解析：{len(all_images)} 頁影像/試卷圖，累計精確萃取 **{total_extracted_chars:,}** 字答題文本！")

                with st.expander("📝 預覽已辨識出的考生作答內容 (點擊展開核對)", expanded=False):

                    st.text_area("作答文本：", value="\n\n---\n\n".join(all_texts), height=140, disabled=True)

            else:

                st.success(f"已成功解析：{len(all_images)} 頁試卷影像。")

            if all_images:

                with st.expander("👁️ 預覽已上傳試卷第一頁", expanded=False):

                    st.image(all_images[0], width="stretch")



    start_eval = st.button("🚀 開始評閱試卷", type="primary", width="stretch")



    if start_eval:

        if not question_text.strip():

            st.error("請先輸入【考試題目內容】！")

        elif not all_images and not all_texts:

            st.error("請至少上傳一張手寫試卷圖、PDF 或 Word 檔案！")

        else:

            # 1. 題目自動寫入社群公開題庫（community_shared_questions 表）

            comm_qid = ""

            try:

                comm_qid = save_community_question(

                    stem_text=question_text,

                    subject=infer_subject_from_text(question_text, "司律二試申論題"),

                    exam_stage="第二試 (申論實例題)",

                    raw_file_path="",

                    reference_answer=rubric_text,

                    source_module="試卷批改"

                )

            except Exception as e_cq:

                pass



            with st.spinner("⚖️ 正在運用 Gemini 視覺OCR 文字辨識進行手寫辨識、三段論法邏輯檢驗與爭點比對..."):

                try:

                    evaluator = LawExamEvaluator()

                    combined_text = "\n\n".join(all_texts) if all_texts else None

                    chosen_lecture_full = st.session_state.get("chosen_eval_lecture_full_text", "")

                    result = evaluator.evaluate_submission(

                        images=all_images if all_images else None,

                        submission_text=combined_text,

                        question_text=question_text,

                        standard_rubric=rubric_text if rubric_text.strip() else None,

                        lecture_notes=chosen_lecture_full if chosen_lecture_full else None

                    )

                    st.session_state["last_eval_result"] = result
                    st.session_state["last_eval_question"] = question_text

                    st.balloons()

                    st.success("評閱完成！診斷報告已即時同步至 Google Drive！")

                    # 2. 考生作答與診斷報告加密寫入隔離典藏庫（user_exam_submissions 表 - 🔒 嚴格限開發者調閱）

                    try:

                        eval_md_rep = f"### 總得分：{result.get('total_score', 0)} / 100 ｜ 等第：{result.get('grade_level', '未定')}\n\n"

                        eval_md_rep += f"**【閱卷委員優化建議】**：\n{result.get('suggested_revision', '')}\n\n"

                        eval_md_rep += f"**【命中核心爭點】**：{', '.join(result.get('identified_issues', []))}\n\n"

                        eval_md_rep += f"**【漏論爭點】**：{', '.join(result.get('missed_issues', []))}"

                        

                        uploaded_fnames = [f.name for f in uploaded_files] if uploaded_files else []

                        save_user_exam_submission(

                            q_id=comm_qid or f"eval_{int(time.time())}",

                            subject=infer_subject_from_text(question_text, "民事實體法"),

                            answer_text=result.get("transcription", "") or (combined_text or ""),

                            answer_files=uploaded_fnames,

                            ai_evaluation_md=eval_md_rep

                        )

                    except Exception as e_sub:

                        pass

                except Exception as e:

                    st.error(f"評閱失敗: {e}")

    if isinstance(st.session_state.get("last_eval_result"), dict):
        result = st.session_state["last_eval_result"]
        eval_q_text = st.session_state.get("last_eval_question") or st.session_state.get("question_text_content", "")

        # 司法裁判字號真偽核驗報告
        if result.get("citation_verification"):
            cv = result["citation_verification"]
            with st.expander("🛡️ 司法院權威裁判庫・字號真偽審查報告", expanded=True):
                if cv.get("verified"):
                    st.success("✅ **經資料庫核定真跡裁判字號**：\n" + "\n".join([f"- 《{v['citation']}》（匹配庫內：`{v['db_match']}`）" for v in cv["verified"]]))
                if cv.get("unverified"):
                    st.warning("⚠️ **未於權威庫中精確比對之字號（請以實務法理為準，切勿盲目書寫）**：\n" + "\n".join([f"- 《{u}》" for u in cv["unverified"]]))

        # 法條存在性查核清單 (statute_verification)
        st_ver = result.get("statute_verification")
        if isinstance(st_ver, dict) and st_ver.get("checked") and st_ver.get("statutes"):
            with st.expander(
                f"📜 評閱引用法條存在性查核清單（核對通過 {st_ver.get('verified_count', 0)} 條 ／ 未命中 {st_ver.get('unverified_count', 0)} 條）",
                expanded=bool(st_ver.get("unverified_count", 0) > 0),
            ):
                for s_item in st_ver["statutes"]:
                    icon = "✅" if s_item.get("verified") else "⚠️"
                    status_lbl = "現行六法條文存在" if s_item.get("verified") else "查無此條號（請複核條號與法規名稱）"
                    st.markdown(f"- {icon} **{s_item.get('raw_mention') or (s_item.get('law_name', '') + '第' + str(s_item.get('article_no', '')) + '條')}** — `{status_lbl}`")

        # 評分結果面板
        mcol1, mcol2, mcol3, mcol4, mcol5 = st.columns(5)
        mcol1.metric("總得分", f"{result.get('total_score', 0)} / 100")
        mcol2.metric("等第評級", result.get("grade_level", "未定"))
        mcol3.metric("爭點意識與開標", f"{result.get('issue_spotting_score', 0)} / 25")
        mcol4.metric("三段論法與邏輯", f"{result.get('legal_reasoning_score', 0)} / 25")
        mcol5.metric("實務學說與涵攝", f"{result.get('precedent_scholarship_score', 0) + result.get('subsumption_score', 0)} / 50")

        st.divider()

        rcol1, rcol2 = st.columns(2)
        with rcol1:
            st.subheader("🎯 核心爭點命中分析")
            st.write("**✅ 成功命中之爭點：**")
            for item in result.get("identified_issues", []):
                st.write(f"- :green[{item}]")
            st.write("**❌ 漏未論述之核心爭點：**")
            for item in result.get("missed_issues", []):
                st.write(f"- :red[{item}]")

        with rcol2:
            st.subheader("💡 卷面優劣診斷")
            st.write("**🌟 試卷亮點：**")
            for item in result.get("strengths", []):
                st.write(f"- {item}")
            st.write("**⚠️ 論述盲點與缺失：**")
            for item in result.get("weaknesses", []):
                st.write(f"- {item}")

        st.subheader("🔍 手寫謄錄作答內容")
        st.text_area("考生試卷文字排版還原：", value=result.get("transcription", ""), height=150, key="txt_eval_transcription_view")
        try:
            from views.eval_post_tools import render_eval_post_tools_panel
            render_eval_post_tools_panel(
                result,
                question_text=st.session_state.get("question_text_content", ""),
                is_dev=is_developer(),
                allocated_mins=int(st.session_state.get("m1_s2_allocated_mins", 90) or 90),
            )
        except Exception:
            pass

        st.subheader("✍️ 閱卷委員優化重構建議")
        rev_text = result.get("suggested_revision_annotated") or result.get("suggested_revision", "")
        st.markdown(rev_text)

        # 裁判引用真實性查核與官方正本直連 (Ground Truth Case Audit)
        audit_md = result.get("audit_markdown", "")
        if audit_md:
            with st.expander("🏛️ 裁判引用真實性查核與司法院正本檢索", expanded=True):
                st.markdown(audit_md)

        # 考生原卷字號真偽診斷
        student_ver = result.get("student_citation_verification", {})
        if student_ver and student_ver.get("hallucination_count", 0) > 0:
            st.warning(f"⚠️ **【考生作答防偽警示】**：考生原卷引述之字號中，經比對司法院實體裁判與判例大庫偵測到 **{student_ver['hallucination_count']} 筆** 查無實體文書之案號！國家考試正式作答切勿憑空捏造字號。")

        # Lawsnote 等級互動判解卡片
        eval_cits = result.get("citations", [])
        if eval_cits:
            render_citation_quick_cards(eval_cits, key_prefix="eval_cit_cards")

        # 閱卷診斷報告 Word / PDF / Markdown 匯出
        st.divider()
        col_ev_doc, col_ev_pdf, col_ev_md = st.columns([1, 1, 1])
        with col_ev_doc:
            try:
                eval_docx = export_evaluation_docx(result, eval_q_text)
                st.download_button(
                    "📄 匯出閱卷診斷報告 (.docx)",
                    data=eval_docx,
                    file_name="司律申論試卷_閱卷診斷報告.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    width="stretch",
                    key="btn_dl_eval_docx"
                )
            except Exception as e_evd:
                st.caption(f"Word 匯出待命：{e_evd}")

        with col_ev_pdf:
            try:
                eval_pdf = export_evaluation_pdf(result, eval_q_text)
                st.download_button(
                    "📕 匯出閱卷診斷報告 (.pdf)",
                    data=eval_pdf,
                    file_name="司律申論試卷_閱卷診斷報告.pdf",
                    mime="application/pdf",
                    width="stretch",
                    key="btn_dl_eval_pdf"
                )
            except Exception as e_evp:
                st.caption(f"PDF 匯出待命：{e_evp}")

        with col_ev_md:
            st.download_button(
                "💾 匯出評閱報告 (.md)",
                data=f"# 司律試卷評閱診斷報告\n\n- 總得分：{result.get('total_score', 0)}\n- 等第：{result.get('grade_level', '')}\n\n## 改寫示範\n{rev_text}\n\n{audit_md}",
                file_name="司律申論試卷_閱卷診斷報告.md",
                mime="text/markdown",
                width="stretch",
                key="btn_dl_eval_md"
            )



    # 3. 若為開發者本人，展示作答與評閱深度調閱室（一般訪客不可見）

    if is_developer():

        st.divider()

        render_developer_submission_viewer_ui()



# ----------------- 模式 2: 模擬命題 -----------------

elif app_mode == MODE_GEN or any(k in app_mode for k in ["模擬", "命題", "出題"]):

    st.header("🎯 司律考試模擬命題系統（一試選擇 / 二試申論實例題）")

    st.write("可放入個人手寫/打字讀書筆記、指定考科與考點，由法學大模型為您量身打造司律一試選擇題或二試實例申論題。")



    tab_ai_gen, tab_shared_pool = st.tabs(["🎲 AI 即時命題", "📚 共享題庫隨選刷題"])

    with tab_shared_pool:

        render_shared_question_pool_ui()



    with tab_ai_gen:



        stage = st.radio("選擇考試階段：", ["一試 (選擇題 / 單選題)", "二試 (申論實例題)"], horizontal=True)



        col_sub1, col_sub2 = st.columns([1, 1])

        with col_sub1:

            st.markdown("##### 🏛️ 第一步：選擇考試學門與法典科目")

            avail_domains = get_available_domains()

            if not avail_domains:

                avail_domains = [

                    "民事財產與身分法",

                    "刑事實體法",

                    "公法專題",

                    "民事程序法",

                    "刑事程序法",

                    "商事法專題",

                    "智慧財產權法專題"

                ]

            sync_pending_widget_keys(["sel_exam_domain_filter"])
            domain_choice = st.selectbox(
                "考科學門體系分類（七大學門）：",
                avail_domains,
                key="sel_exam_domain_filter"
            )

            statutes_in_domain = get_statutes_by_domain(domain_choice)
            if not statutes_in_domain:
                statutes_in_domain = ["民法", "刑法", "行政法", "民事訴訟法", "刑事訴訟法", "公司法", "智慧財產權法"]
            statute_options = statutes_in_domain + ["其他自訂科目"]
            sync_pending_widget_keys([f"sel_statute_{domain_choice}"])
            subject_choice = st.selectbox("核心法典/考科：", statute_options, key=f"sel_statute_{domain_choice}")

            if subject_choice == "其他自訂科目":

                subject = st.text_input("請輸入自訂科目名稱：", value="民事法學", key="txt_custom_subject")

            else:

                subject = subject_choice.split(" ")[0]



        with col_sub2:

            st.markdown("##### 🎯 第二步：設定編章節與核心考點爭點")

            raw_chapters = get_chapters(domain_choice, subject)

            if not raw_chapters:

                raw_chapters = get_taxonomy_chapters_for_subject(subject)



            chapter_options = ["🌟 全編章通用 / 跨章節綜合考點"] + raw_chapters if raw_chapters else ["🌟 全編章通用 / 跨章節綜合考點"]

            chapter_choice = st.selectbox("體系編章/專題：", chapter_options, key=f"sel_chapter_{domain_choice}_{subject}")



            is_all_ch = "全編章" in chapter_choice

            raw_sections = []

            if not is_all_ch:

                raw_sections = get_sections(domain_choice, subject, chapter_choice)



            if raw_sections and len(raw_sections) > 1:

                sec_options = ["🌟 本單元全部節次/條文"] + raw_sections

                section_choice = st.selectbox("節次/條文專案：", sec_options, key=f"sel_sec_{domain_choice}_{subject}_{chapter_choice}")

            else:

                section_choice = raw_sections[0] if raw_sections else ""



            # 抓取該節/章之具體千級考點爭點清單

            if is_all_ch:

                cur_issues = get_issues(domain_choice, subject, "")

                if not cur_issues and raw_chapters:

                    for ch in raw_chapters[:3]:

                        cur_issues.extend(get_issues(domain_choice, subject, ch))

            else:

                sec_param = "" if "全部" in section_choice else section_choice

                cur_issues = get_issues(domain_choice, subject, chapter_choice, sec_param)



            if not cur_issues:

                fallback_map = get_subject_topics_taxonomy(subject)

                cur_issues = list(fallback_map.keys())



            # 支援多選高頻核心考點爭點 (multiselect)

            sel_preset_topics = st.multiselect(

                f"依【{subject}・{chapter_choice}】勾選核心考點爭點（千級題庫支援多選複合命題）：",

                options=cur_issues,

                default=[],

                placeholder="💡 點此勾選一至多項核心考點，AI 將自動融合成跨爭點案例實例題...",

                key=f"msel_topics_{domain_choice}_{subject}_{chapter_choice}_{section_choice}"

            )



            # 2. 加入客製化出題範圍與新增自訂爭點工具區

            with st.expander("🛠️ 客製化命題範圍設定與自訂考點新增（章節・法條・專案主題）", expanded=False):

                col_sc1, col_sc2 = st.columns([1.2, 1.8])

                with col_sc1:

                    scope_mode = st.selectbox(

                        "命題範圍類型：",

                        [

                            "🌟 全科目綜合範圍 (不設限)",

                            "📜 特定法條/條文區間 (如：民法第179~198條)",

                            "📚 特定編次/章節專題 (如：總則篇、債各、犯罪論)",

                            "🏛️ 實務見解專題 (大法庭裁定/憲判字/判例)",

                            "✏️ 完全自訂命題範圍"

                        ],

                        key=f"sel_scope_mode_{subject}"

                    )

                with col_sc2:

                    scope_placeholder = "例如：民法第179條至第198條債總編、刑法第12條至第31條犯罪論..."

                    if "法條" in scope_mode:

                        scope_placeholder = "例如：第184條至第198條侵權責任、或行政程序法第92條至第134條..."

                    elif "章節" in scope_mode:

                        scope_placeholder = "例如：民法物權編占有與共有、公司法股東會決議瑕疵專題..."

                    elif "實務" in scope_mode:

                        scope_placeholder = "例如：近五年最高法院民事大法庭裁定專題、111-113年憲判字重要判決..."



                    _pending_statute_topic = str(st.session_state.pop("gen_from_statute_topic", "") or "").strip()
                    if _pending_statute_topic:
                        st.session_state[f"txt_custom_scope_{subject}"] = _pending_statute_topic
                        _adhoc_key = f"adhoc_topics_list_{subject}"
                        _adhoc_cur = list(st.session_state.get(_adhoc_key, []))
                        if _pending_statute_topic not in _adhoc_cur:
                            _adhoc_cur.append(_pending_statute_topic)
                        st.session_state[_adhoc_key] = _adhoc_cur
                        st.info(f"📌 已從智慧六法帶入命題法條焦點：**{_pending_statute_topic}**（已自動加入自訂考點與客製化範圍）")

                    custom_scope_input = st.text_input(

                        "指定客製化範圍明細：",

                        placeholder=scope_placeholder,

                        key=f"txt_custom_scope_{subject}"

                    )



                # 自訂新增爭點考點

                col_add_t1, col_add_t2 = st.columns([3, 1])

                with col_add_t1:

                    new_adhoc_topic = st.text_input(

                        "➕ 輸入欲新增的自訂考點關鍵字：",

                        placeholder="例如：108台抗大897、不純正不作為犯保證人地位、違約定金酌減...",

                        key=f"txt_adhoc_topic_add_{subject}"

                    )

                with col_add_t2:

                    st.write("")

                    if st.button("➕ 新增至考點", width="stretch", key=f"btn_add_adhoc_{subject}"):

                        if new_adhoc_topic.strip():

                            if f"adhoc_topics_list_{subject}" not in st.session_state:

                                st.session_state[f"adhoc_topics_list_{subject}"] = []

                            if new_adhoc_topic.strip() not in st.session_state[f"adhoc_topics_list_{subject}"]:

                                st.session_state[f"adhoc_topics_list_{subject}"].append(new_adhoc_topic.strip())

                            st.rerun()



                adhoc_list = st.session_state.get(f"adhoc_topics_list_{subject}", [])

                if adhoc_list:

                    st.caption("📌 目前已新增的自訂考點：")

                    st.write("、".join([f"`{a}`" for a in adhoc_list]))

                    if st.button("🗑️ 清空自訂新增考點", key=f"btn_clear_adhoc_{subject}"):

                        st.session_state[f"adhoc_topics_list_{subject}"] = []

                        st.rerun()



            # 3. 自動合成組合提示文字 (Combines multiselect + custom scope + adhoc topics + selected drive notes)

            assembled_parts = []



            # (1) 勾選的高頻爭點

            if sel_preset_topics:

                assembled_parts.append(f"【核心考點爭點（{subject}）】：\n" + "\n".join([f"{i+1}. {t}" for i, t in enumerate(sel_preset_topics)]))

            elif not is_all_ch:

                assembled_parts.append(f"【命題體系編章】：{subject} - {chapter_choice}" + (f" ({section_choice})" if section_choice and "全部" not in section_choice else ""))



            # (2) 自訂新增考點

            adhoc_list = st.session_state.get(f"adhoc_topics_list_{subject}", [])

            if adhoc_list:

                assembled_parts.append("【額外自訂考點】：\n" + "\n".join([f"- {a}" for a in adhoc_list]))



            # (3) 勾選個人筆記核心範圍（出題案例素材）

            sel_drive_notes_in_session = st.session_state.get("msel_drive_notes_scope", [])

            if sel_drive_notes_in_session:

                note_titles = [f"《{n.get('filename', '')}》（{n.get('subject', '')}）" for n in sel_drive_notes_in_session if isinstance(n, dict)]

                if note_titles:

                    assembled_parts.append("【勾選個人筆記核心範圍（出題案例素材）】：\n" + "\n".join([f"- {name}" for name in note_titles]))



            # (4) 客製化範圍

            custom_scope_val = st.session_state.get(f"txt_custom_scope_{subject}", "").strip()

            if custom_scope_val:

                assembled_parts.append(f"【指定客製化命題範圍】：{custom_scope_val}")

            elif scope_mode and "全科目" not in scope_mode:

                assembled_parts.append(f"【指定命題類型】：{scope_mode}")



            auto_assembled_text = "\n\n".join(assembled_parts)



            # 追蹤上一次的自動合成內容，判斷使用者是否有手動編輯

            last_auto_key = f"last_auto_topic_text_{subject}"

            topic_content_key = f"exam_topic_content_{subject}"



            if auto_assembled_text != st.session_state.get(last_auto_key):

                st.session_state[topic_content_key] = auto_assembled_text

                st.session_state[last_auto_key] = auto_assembled_text



            current_topic_val = st.session_state.get(topic_content_key, auto_assembled_text)



            # 顯示整合後的出題核心考點文字區

            topic = st.text_area(

                "出題核心主題/考點（自動彙整所選考點、編章範圍與勾選筆記，亦可自由修改）：",

                value=current_topic_val,

                height=110,

                placeholder="例如：借名登記出名人無權處分、侵權行為純經濟損失、原因自由行為...（若有上傳筆記亦可留空或輸入重點關鍵字）"

            )

            st.session_state[topic_content_key] = topic



            total_selected_count = len(sel_preset_topics) + len(adhoc_list)

            if total_selected_count > 0 or custom_scope_val or sel_drive_notes_in_session:

                badges = []

                if total_selected_count > 0:

                    badges.append(f"**{total_selected_count}** 項核心考點")

                if custom_scope_val:

                    badges.append(f"客製化範圍 `{custom_scope_val}`")

                if sel_drive_notes_in_session:

                    badges.append(f"**{len(sel_drive_notes_in_session)}** 份筆記範圍")

                st.caption(f"💡 目前已設定 {' ｜ '.join(badges)}，AI 將依此精準命題！")





        st.markdown("#### 📚 放入我的個人筆記 / 爭點講義（支援手寫 PDF 與圖片）")



        # 預先讀取雲端筆記清單，確保標籤與計數精確（經 @st.cache_data 快取）
        try:
            from ingest_user_notes_to_sft import read_note_text, sync_all_drive_notes_to_samsung_notes
            drive_notes = load_all_drive_notes()
        except Exception:
            drive_notes = []

        drive_tab_label = "📂 Google Drive 個人筆記庫 (🔒 開發者專用)" if not is_developer() else (
            f"📂 從 Google Drive 個人筆記庫挑選 (免上傳，全庫收錄 {len(drive_notes)} 份筆記)" if drive_notes else "📂 從 Google Drive 個人筆記庫挑選 (免上傳)"
        )

        note_tab_drive, note_tab_upload, note_tab_text, note_tab_cw = st.tabs([
            drive_tab_label,
            "📄 手動上傳新筆記 (支援 PDF/Word/TXT/圖片)",
            "✍️ 直接貼上/編輯筆記文字",
            "🎓 從名師課輔講義庫挑選"
        ])

        notes_from_drive = ""
        with note_tab_drive:
            if not is_developer():
                st.warning("🔒 【個人雲端筆記庫已受保護】基於著作權與個人隱私保護，個人法學手寫筆記與體系教材僅限開發者本人授權調閱與命題。一般訪客請切換至【📄 手動上傳新筆記】或【✍️ 直接貼上/編輯筆記文字】進行體驗，或於左側邊欄輸入開發者金鑰解鎖。")

            else:

                try:

                    if drive_notes:

                        st.caption(f"⚡ 已自您的 Google Drive「資源」與筆記庫自動偵測並收錄 **{len(drive_notes)} 份** 個人手寫與打字法學筆記（免下載免上傳，點選即讀！）：")



                        # 科目分類群組與統計

                        CIVIL_GROUP = ["民總", "債總", "債各", "物權", "身分法", "民法", "民法考古題"]

                        CRIM_GROUP = ["刑總", "刑分", "刑法考古題"]

                        PUB_GROUP = ["憲法", "行政法", "公法考古題"]

                        COMM_GROUP = ["商事法", "保險法"]

                        IP_GROUP = ["專利法", "商標法", "著作權法", "智慧財產權法"]



                        civil_count = sum(1 for n in drive_notes if n["subject"] in CIVIL_GROUP)

                        crim_count = sum(1 for n in drive_notes if n["subject"] in CRIM_GROUP)

                        pub_count = sum(1 for n in drive_notes if n["subject"] in PUB_GROUP)

                        comm_count = sum(1 for n in drive_notes if n["subject"] in COMM_GROUP)

                        ip_count = sum(1 for n in drive_notes if n["subject"] in IP_GROUP)



                        sub_counts = {}

                        for n in drive_notes:

                            sub_counts[n["subject"]] = sub_counts.get(n["subject"], 0) + 1



                        cat_options = [

                            f"全部科目 (全庫共 {len(drive_notes)} 份)",

                            f"🌟 【民法全輯】(總則/債編/物權/身分 共 {civil_count} 份)",

                            f"🌟 【刑法全輯】(刑總/刑分 共 {crim_count} 份)",

                            f"🌟 【公法全輯】(憲法/行政法 共 {pub_count} 份)",

                            f"🌟 【商事法全輯】(公司/證交/保險 共 {comm_count} 份)",

                            f"🌟 【智財全輯】(專利/商標/著作權 共 {ip_count} 份)"

                        ]

                        for s, c in sorted(sub_counts.items(), key=lambda x: -x[1]):

                            cat_options.append(f"【{s}】(共 {c} 份)")



                        # 智能預設選中匹配當前考科

                        default_cat_idx = 0

                        if subject:

                            if any(k in subject for k in ["民法", "債", "物權", "身分", "總則"]):

                                default_cat_idx = 1

                            elif any(k in subject for k in ["刑法", "刑總", "刑分"]):

                                default_cat_idx = 2

                            elif any(k in subject for k in ["公法", "憲法", "行政"]):

                                default_cat_idx = 3

                            elif any(k in subject for k in ["商事", "公司", "保險", "證交"]):

                                default_cat_idx = 4

                            elif any(k in subject for k in ["智財", "智慧財產", "專利", "商標", "著作"]):

                                default_cat_idx = 5



                        col_sel1, col_sel_nat = st.columns([1.1, 1.1])

                        with col_sel1:

                            sel_note_category = st.selectbox(

                                "考科分類篩選：",

                                cat_options,

                                index=default_cat_idx,

                                key="sel_note_subject_filter"

                            )

                        with col_sel_nat:

                            sel_doc_nature = st.selectbox(

                                "文檔性質篩選：",

                                ["📝 個人讀書筆記 (手寫/體系)", "📘 課輔與授課講義", "🎯 實例試題與百題演練", "全部性質 (筆記/講義/題目)"],

                                index=0,

                                key="sel_note_nature_filter"

                            )



                        # 依分類篩選筆記

                        if "全部科目" in sel_note_category:

                            base_notes = drive_notes

                            cat_display = "全部科目"

                        elif "民法全輯" in sel_note_category:

                            base_notes = [n for n in drive_notes if n["subject"] in CIVIL_GROUP]

                            cat_display = "民法全輯（總則/債編/物權/身分）"

                        elif "刑法全輯" in sel_note_category:

                            base_notes = [n for n in drive_notes if n["subject"] in CRIM_GROUP]

                            cat_display = "刑法全輯（刑總/刑分）"

                        elif "公法全輯" in sel_note_category:

                            base_notes = [n for n in drive_notes if n["subject"] in PUB_GROUP]

                            cat_display = "公法全輯（憲法/行政法）"

                        elif "商事法全輯" in sel_note_category:

                            base_notes = [n for n in drive_notes if n["subject"] in COMM_GROUP]

                            cat_display = "商事法全輯"

                        elif "智財全輯" in sel_note_category:

                            base_notes = [n for n in drive_notes if n["subject"] in IP_GROUP]

                            cat_display = "智慧財產權法全輯"

                        else:

                            target_sub = sel_note_category.split("【")[1].split("】")[0]

                            base_notes = [n for n in drive_notes if n["subject"] == target_sub]

                            cat_display = target_sub



                        # 依性質二次過濾，徹底排除題目混入筆記

                        if "個人讀書筆記" in sel_doc_nature:

                            filtered_notes = [n for n in base_notes if n.get("doc_nature") == "note"]

                        elif "課輔與授課講義" in sel_doc_nature:

                            filtered_notes = [n for n in base_notes if n.get("doc_nature") == "handout"]

                        elif "實例試題與百題演練" in sel_doc_nature:

                            filtered_notes = [n for n in base_notes if n.get("doc_nature") == "question"]

                        else:

                            filtered_notes = base_notes



                        st.markdown("##### 📑 勾選欲作為本次命題核心範圍的個人筆記（勾選之筆記即為本次爭點與案例素材）：")

                        st.caption(f"💡 目前【{cat_display}】共篩選出 **{len(filtered_notes)} 份** 雲端筆記。支援多選，勾選後系統自動擷取其內容彙整為命題材料，並將標題注入出題提示詞！")



                        c_act1, c_act2, c_act3 = st.columns([1.2, 1.2, 2.6])

                        with c_act1:

                            if st.button("✅ 全選當前分類筆記", key="btn_select_all_drive_notes"):

                                set_pending_widget_value("msel_drive_notes_scope", filtered_notes)

                                st.rerun()

                        with c_act2:

                            if st.button("🗑️ 清空筆記勾選", key="btn_clear_drive_notes_sel"):

                                set_pending_widget_value("msel_drive_notes_scope", [])

                                st.rerun()

                        with c_act3:

                            if st.button("🔄 同步 Google Drive 最新筆記", key="btn_sync_drive_notes_multi"):

                                with st.spinner("正在掃描雲端硬碟各科筆記..."):

                                    c = sync_all_drive_notes_to_samsung_notes()

                                    load_all_drive_notes.clear()

                                    st.success(f"同步完成！已收錄 {c} 份筆記檔案。")

                                    st.rerun()

                        sync_pending_widget_keys(["msel_drive_notes_scope"])
                        if "msel_drive_notes_scope" not in st.session_state:
                            st.session_state["msel_drive_notes_scope"] = []
                        else:
                            # 切換考科或性質篩選時，與 filtered_notes 取交集避免 StreamlitAPIException
                            st.session_state["msel_drive_notes_scope"] = [
                                x for x in (st.session_state.get("msel_drive_notes_scope") or [])
                                if x in filtered_notes
                            ]

                        selected_drive_notes = st.multiselect(

                            "挑選筆記檔案（可複選一至多份）：",

                            options=filtered_notes,

                            format_func=lambda n: f"{n.get('tag', '【文檔】')} 【{n['subject']}】{n['filename']} ({n['size_mb']:.2f} MB)" + (" ✅已就緒" if n.get('is_cached') else ""),

                            key="msel_drive_notes_scope"

                        )



                        if selected_drive_notes:

                            uncached_count = sum(1 for n in selected_drive_notes if not st.session_state.get(f"cached_note_text_{n['filename']}"))



                            col_load1, col_load2 = st.columns([2, 1])

                            with col_load1:

                                if uncached_count > 0:

                                    load_sel_btn = st.button(

                                        f"🚀 立即載入並提取勾選筆記文字 (尚有 {uncached_count} 份需多模態解析/OCR)",

                                        type="primary",

                                        key="btn_load_selected_notes"

                                    )

                                else:

                                    load_sel_btn = st.button(

                                        f"⚡ 已就緒！重新提取已勾選的 {len(selected_drive_notes)} 份筆記",

                                        key="btn_refresh_selected_notes"

                                    )



                            if load_sel_btn:

                                prog_bar = st.progress(0.0)

                                status_txt = st.empty()

                                for idx_n, n_item in enumerate(selected_drive_notes, 1):

                                    fn = n_item["filename"]

                                    s_key = f"cached_note_text_{fn}"

                                    status_txt.text(f"正在提取 [{idx_n}/{len(selected_drive_notes)}]: 《{fn[:25]}...》")

                                    try:

                                        t_part = read_note_text(n_item["path"], max_pages=60, auto_ocr=True)

                                        if t_part and not t_part.startswith("["):

                                            st.session_state[s_key] = t_part

                                    except Exception:

                                        pass

                                    prog_bar.progress(idx_n / len(selected_drive_notes))

                                prog_bar.progress(1.0)

                                status_txt.text("✅ 所選筆記提取完成！")

                                st.rerun()



                            # 彙整所有已讀取之筆記文字

                            all_selected_texts = []

                            valid_selected_notes = []

                            for n in selected_drive_notes:

                                fn = n["filename"]

                                c_txt = st.session_state.get(f"cached_note_text_{fn}", "")

                                if c_txt and not c_txt.startswith("["):

                                    all_selected_texts.append(f"### 《{fn}》（考科：{n['subject']}）\n{c_txt}")

                                    valid_selected_notes.append(n)

                                else:

                                    # 嘗試直接快速讀取文字

                                    try:

                                        t_part = read_note_text(n["path"], max_pages=60, auto_ocr=False)

                                        if t_part and not t_part.startswith("["):

                                            st.session_state[f"cached_note_text_{fn}"] = t_part

                                            all_selected_texts.append(f"### 《{fn}》（考科：{n['subject']}）\n{t_part}")

                                            valid_selected_notes.append(n)

                                    except Exception:

                                        pass



                            if all_selected_texts:

                                notes_from_drive = "\n\n---\n\n".join(all_selected_texts)

                                st.success(f"🎉 成功鎖定 **{len(valid_selected_notes)} / {len(selected_drive_notes)} 份** 雲端筆記，累計取得 **{len(notes_from_drive):,}** 字元！已自動帶入命題引擎。")



                                with st.expander(f"🔍 檢視已鎖定之 {len(valid_selected_notes)} 份筆記全文重點與考點爭點", expanded=False):

                                    st.text_area("勾選筆記內容彙整（已鎖定為命題材料）：", value=notes_from_drive, height=200, key="preview_selected_drive_notes")

                                    if is_developer() and valid_selected_notes:

                                        st.markdown("##### 📥 開發者模式：原始檔案在線檢視與下載")

                                        for idx_vn, vn in enumerate(valid_selected_notes[:5]):

                                            render_developer_pdf_action_bar(vn, unique_key=f"gen_dev_pdf_bar_{idx_vn}")

                            elif uncached_count > 0:

                                st.info(f"💡 您勾選了 {len(selected_drive_notes)} 份筆記，請點擊上方【🚀 立即載入並提取勾選筆記文字】以啟動文字提取/手寫 OCR。")

                    else:

                        st.info("💡 目前 Google Drive SamsungNotes 尚未收錄筆記檔案，請點擊下方按鈕自動同步。")

                        if st.button("🔄 一鍵自 Google Drive「資源」目錄同步所有法學筆記"):

                            with st.spinner("正在同步..."):

                                c = sync_all_drive_notes_to_samsung_notes()

                                load_all_drive_notes.clear()

                                st.success(f"同步完成！共匯入 {c} 份筆記檔案。")

                                st.rerun()

                except Exception as e_drive:

                    st.error(f"讀取 Google Drive 筆記失敗: {e_drive}")



        notes_from_file = ""

        with note_tab_upload:

            uploaded_note_file = st.file_uploader(

                "上傳個人筆記檔案（支援手寫掃描 PDF、Word、TXT、JPG、PNG、WEBP）：",

                type=["pdf", "docx", "txt", "md", "png", "jpg", "jpeg", "webp"],

                key="note_uploader"

            )

            if uploaded_note_file is not None:

                try:

                    with st.spinner("🔍 正在解析文件；若為手寫或掃描檔，自動啟動 Gemini OCR 文字辨識進行辨識..."):

                        parsed_text, _ = parse_document(uploaded_note_file.getvalue(), uploaded_note_file.name, auto_ocr_handwriting=True)

                        notes_from_file = parsed_text

                        st.success(f"已讀取筆記《{uploaded_note_file.name}》，成功擷取/辨識出 {len(parsed_text):,} 字元！")

                        with st.expander("🔍 檢視已辨識/提取之筆記重點與爭點摘要"):

                            st.text_area("筆記內容預覽：", value=parsed_text, height=180, key="preview_ocr_note")

                except Exception as pe:

                    st.error(f"檔案解析失敗: {pe}")



        notes_from_text = ""

        with note_tab_text:

            default_val = notes_from_drive if notes_from_drive else (notes_from_file if notes_from_file else "")

            notes_from_text = st.text_area(

                "直接貼上或補充法學筆記、實務見解或考點爭議重點：",

                value=default_val,

                height=140,

                placeholder="例如：貼上王澤鑑老師權益歸屬說論點、最高法院106年度第3次民事庭會議決議重點摘要..."

            )



        notes_from_coursework = ""

        with note_tab_cw:

            cw_index_path = Path(RAW_DATA_DIR) / "academic_coursework_index.json"

            if cw_index_path.exists():

                try:
                    cw_list = get_cached_coursework_index(str(cw_index_path))
                    cw_sub_list = [c for c in cw_list if subject in c.get("subject", "") or c.get("subject", "") in subject]

                    if not cw_sub_list:

                        cw_sub_list = cw_list



                    all_cw_label = f"🌟 【全部分析】引用此考科所有名師講義重點 (共 {len(cw_sub_list)} 份)"

                    cw_options = [all_cw_label] + [f"【{c.get('subject')}】{c.get('filename')} ({c.get('char_count', 0):,} 字)" for c in cw_sub_list]

                    sel_cw = st.selectbox("選擇欲引用的名師講義/課輔檔案：", cw_options, key="select_coursework_doc")

                    if sel_cw == all_cw_label:

                        st.caption(f"📁 涵蓋本考科全部 **{len(cw_sub_list)} 份** 名師講義與課輔大綱精華。")

                        if st.checkbox("✅ 確認載入全部講義精華爭點以進行全科命題", value=True, key="cb_use_all_cw"):

                            notes_from_coursework = "\n\n---\n\n".join([f"### 《{c.get('filename')}》（考科：{c.get('subject')}）\n" + c.get("summary_preview", "") for c in cw_sub_list])

                    elif sel_cw:

                        sel_idx = cw_options.index(sel_cw) - 1

                        chosen_item = cw_sub_list[sel_idx]

                        st.caption(f"📁 來源目錄：`{chosen_item.get('relative_path')}` ｜ 字數：{chosen_item.get('char_count', 0):,} 字")

                        st.info(f"**講義摘要預覽**：\n{chosen_item.get('summary_preview', '')}...")

                        if st.checkbox("✅ 確認載入此講義重點以進行客製命題", value=True, key="cb_use_cw"):

                            notes_from_coursework = chosen_item.get("summary_preview", "")

                except Exception as e:

                    st.error(f"讀取講義庫失敗: {e}")

            else:

                st.info("💡 講義索引檔案載入中（若尚未生成完畢，稍候將自動呈現）。")



        final_notes = (notes_from_text if notes_from_text else (notes_from_drive if notes_from_drive else (notes_from_file if notes_from_file else notes_from_coursework))).strip()

        if final_notes:

            st.info(f"💡 目前已載入個人筆記重點（共 {len(final_notes):,} 字），命題引擎將嚴密結合您的筆記重點進行客製化命題！")



        # _clear_stage1_exam_answers() 已提升至模組頂層共用

        if stage == "一試 (選擇題 / 單選題)":
            stage1_tab_ai, stage1_tab_bank, stage1_tab_upload, stage1_tab_reports, stage1_tab_wrong = st.tabs([
                "🎲 AI 智慧命題模式（任意題數 & 自動入庫共享）",
                "📖 司律一試全科全真模擬題庫實戰（跨考科・動態考點）",
                "📥 匯入考題 PDF / 試卷解析入庫",
                "📋 試題疑義報錯審查日誌與修正清單",
                "📌 錯題複習特訓 & 弱點分析"
            ])



            with stage1_tab_ai:

                st.markdown("#### ⚙️ AI 一試出題參數設定（比照 300 題模擬題庫規格）")

                qcol1, qcol2 = st.columns(2)

                with qcol1:

                    q_mode = st.selectbox(

                        "題型結構模式：",

                        ["標準單選題 (案例情境盲測)", "綜合案例實事實務題組題 (跨子題)", "全真綜合模考卷 (混合題型)"]

                    )

                with qcol2:

                    q_count_option = st.selectbox(

                        "出題題數：",

                        ["5 題 (隨堂測驗)", "10 題 (標準單元測)", "15 題 (強化題組)", "20 題 (大型模考卷)", "30 題 (全真模擬題庫)", "50 題 (半套模考卷)", "100 題 (全真一試大卷)", "自訂題數"],

                        key="ai_q_count_select"

                    )

                    if q_count_option == "自訂題數":

                        _max_q_cap = 100 if is_developer() else 15
                        q_count = st.number_input(f"請輸入自訂題數 (1~{_max_q_cap} 題)：", min_value=1, max_value=_max_q_cap, value=min(10, _max_q_cap), key="ai_custom_q_count")
                        if not is_developer():
                            st.caption("ℹ️ 雲端訪客模式單次上限 15 題；開發者模式開放最高 100 題。")

                    else:

                        q_count = int(q_count_option.split(" ")[0])



                q_difficulty = st.slider("🎯 題目難度設定：", min_value=1, max_value=10, value=10, help="10分滿分即為考選部司律一試全真難度；新手練習可調至1~5分", key="stage1_difficulty_slider")



                if st.button("🎲 開始生成一試全真模擬測驗題卷", type="primary", width="stretch"):

                    target_topic = topic.strip() if topic.strip() else "核心實務爭點與法規構成要件"

                    # 自動補齊勾選筆記之真實全文，確保 100% 傳送給 Gemini

                    if not final_notes and sel_drive_notes_in_session:

                        from ingest_user_notes_to_sft import get_full_drive_note_content

                        auto_texts = []

                        for n_item in sel_drive_notes_in_session:

                            n_res = get_full_drive_note_content(n_item)

                            if n_res.get("text"):

                                auto_texts.append(f"### 《{n_res['filename']}》（考科：{n_res['subject']}）\n{n_res['text']}")

                        if auto_texts:

                            final_notes = "\n\n---\n\n".join(auto_texts)



                    progress_bar = st.progress(0)

                    status_text = st.empty()

                    status_text.text(f"正在以司律一試命題規格（難度 {q_difficulty}/10）批次生成 {q_count} 題，每批 5 題穩定出題中...")



                    def update_progress(curr, tot):

                        progress_bar.progress(min(1.0, curr / tot))

                        status_text.text(f"已完成 {curr} / {tot} 題...")



                    try:

                        gen = LawExamGenerator()

                        exam_res = gen.generate_stage1_exam(

                            subject=subject,

                            topic=target_topic,

                            count=q_count,

                            question_mode=q_mode,

                            notes_content=final_notes if final_notes else None,

                            progress_callback=update_progress,

                            difficulty=q_difficulty

                        )

                        progress_bar.progress(1.0)



                        # 自動將 AI 題目、解答、詳解加入雲端題庫供全體考生隨選抽考

                        bank_mgr = get_mcq_bank_manager()

                        added_cnt = bank_mgr.save_ai_generated_questions(

                            subject=subject,

                            questions=exam_res.get("questions", []),

                            topic=target_topic

                        )

                        _clear_stage1_exam_answers()



                        try:

                            q_pool_items = []

                            for _q in exam_res.get('questions', []):

                                q_pool_items.append({

                                    'exam_stage': '第一試 (選擇題)',

                                    'subject': subject,

                                    'chapter_topic': target_topic,

                                    'core_concepts': _q.get('core_issue') or _q.get('category') or '',

                                    'difficulty': f'難度 {q_difficulty}/10',

                                    'stem': _q.get('question') or _q.get('case_facts', ''),

                                    'options': _q.get('options', {}),

                                    'correct_answer': _q.get('answer', 'A'),

                                    'explanation': _q.get('explanation', ''),

                                    'laws_cited': _q.get('legal_references', '')

                                })

                            save_questions_to_pool(q_pool_items)

                        except Exception:

                            pass



                        status_text.success(f"🎉 成功生成【{subject}】共 {len(exam_res.get('questions', []))} 題司律一試測驗卷！")

                        if added_cnt > 0:

                            st.info(f"✨ 已將本次 AI 生成的 {added_cnt} 道高品質試題、標準答案與解析同步典藏至題庫，供全體考生於題庫實戰中抽考！")

                        st.session_state["stage1_exam_data"] = exam_res



                    except Exception as e:

                        st.error(f"出題失敗: {e}")



            with stage1_tab_bank:

                bank_mgr = get_mcq_bank_manager()



                sel_bank_sub = st.selectbox(

                    "📚 選擇模擬測驗考科（涵蓋司律一試全部專業科目）：",

                    CORE_EXAM_SUBJECTS,

                    index=0,

                    key="sel_bank_exam_subject"

                )

                norm_sub = normalize_subject_key(sel_bank_sub)



                if norm_sub == SUBJECT_ADMIN_LAW:

                    st.markdown("#### 📖 司律一試行政法 300 題全真模擬題庫（精選範本試卷）")

                    st.write("已完整解析收錄附件《司律一試行政法全真模擬題庫暨詳解（300題完整版）》，可自由指定抽考題數，包含標準答案速查表、逐題解析與實務裁判字號！")

                else:

                    st.markdown(f"#### 📖 司律一試【{norm_sub}】全真模擬題庫實戰（精選範本試卷）")

                    st.write(f"已完整解析收錄《司律一試{norm_sub}全真模擬試題大庫》，支援自選篇章大類、考點分類專題與抽考題數，包含標準答案速查表、逐題解析與實務裁判字號！")



                c300_col1, c300_col2, c300_col3 = st.columns([1, 1, 1])

                with c300_col1:

                    chapter_list = bank_mgr.get_chapters_for_subject(norm_sub)

                    part_choice = st.selectbox(

                        "選擇篇章大類：",

                        chapter_list,

                        key=f"sel_chapter_{norm_sub}"

                    )

                with c300_col2:

                    category_list = bank_mgr.get_categories_for_subject_and_chapter(norm_sub, part_choice)

                    cat_300_choice = st.selectbox(

                        "🎯 考點分類專題篩選：",

                        category_list,

                        key=f"sel_cat_{norm_sub}"

                    )

                with c300_col3:

                    count_300_choice = st.selectbox(

                        "抽題題數：",

                        ["5 題 (快速隨測)", "10 題 (標準測驗)", "20 題 (大模考)", "30 題 (全篇實戰)", "50 題 (高強度特訓)", "自訂題數"],

                        key=f"count_300_select_{norm_sub}"

                    )

                    if count_300_choice == "自訂題數":

                        take_count = st.number_input("請輸入抽取題數 (1~100 題)：", min_value=1, max_value=100, value=10, key=f"custom_300_count_{norm_sub}")

                    else:

                        take_count = int(count_300_choice.split(" ")[0])



                btn_label = "🚀 從 300 題庫抽取試題開始測驗" if norm_sub == SUBJECT_ADMIN_LAW else f"🚀 從【{norm_sub}】題庫抽取試題開始測驗"

                if st.button(btn_label, type="primary", width="stretch", key=f"btn_draw_{norm_sub}"):

                    _clear_stage1_exam_answers()

                    sampled_exam = bank_mgr.sample_exam_questions(

                        subject=norm_sub,

                        chapter=part_choice,

                        category=cat_300_choice,

                        count=take_count

                    )

                    if not sampled_exam.get("questions"):

                        st.warning(f"目前【{norm_sub}】在所選條件下無足夠可用試題（可能已被下架待審或該分類尚無試題），請切換考點或透過『匯入考題 PDF』擴充題庫！")

                    else:

                        st.session_state["stage1_exam_data"] = sampled_exam

                        st.success(f"已成功依【{part_choice[:10]}】與【{cat_300_choice}】抽取 {len(sampled_exam.get('questions', []))} 題，請於下方開始作答！")

                        st.rerun()



            with stage1_tab_upload:

                st.markdown("#### 📥 選擇題考題 PDF / Word 試卷解析入庫")

                st.write("支援上傳考選部一試真題 PDF、補習班模擬考卷或個人彙整試卷，系統將自動解析題幹、選項 (A)(B)(C)(D)、答案與解析，並自動收錄至雲端共享題庫供全體考生抽考！")



                up_col1, up_col2 = st.columns([1, 1])

                with up_col1:

                    pdf_sub = st.selectbox(

                        "指定匯入試卷之考科：",

                        [SUBJECT_ADMIN_LAW, SUBJECT_CIVIL_LAW, SUBJECT_CRIMINAL_LAW, SUBJECT_CONST_LAW, SUBJECT_CIVIL_PROC, SUBJECT_CRIMINAL_PROC, SUBJECT_COMMERCIAL_LAW],

                        key="pdf_upload_subject_picker"

                    )

                with up_col2:

                    uploaded_pdf = st.file_uploader(

                        "上傳考題試卷檔案 (支援 .pdf, .docx, .txt)：",

                        type=["pdf", "docx", "txt"],

                        key="pdf_file_mcq_uploader"

                    )



                manual_mcq_input = st.text_area(

                    "或直接貼上試卷純文字內容（支援題號 1. 2. 與 (A)(B)(C)(D) 選項）：",

                    height=120,

                    placeholder="1. 關於行政處分之撤銷與廢止，下列何者正確？\n(A) 違法行政處分僅得上級機關撤銷\n(B) 原處分機關得依職權撤銷違法行政處分\n(C) 受益處分無論何時均不得廢止\n(D) 負擔處分不得廢止\n答案：(B)\n解析：依行政程序法第117條規定...",

                    key="manual_mcq_paste_area"

                )



                if st.button("🚀 開始結構化解析並入庫", type="primary", width="stretch", key="btn_run_pdf_import"):
                    if not is_developer():
                        st.warning("🔒 【共用題庫寫入已鎖定】解析並寫入全站共用一試題庫僅限已解鎖之開發者操作。")
                        st.stop()

                    raw_content = ""

                    fname = "手動貼上文字"

                    if uploaded_pdf is not None:

                        fname = uploaded_pdf.name

                        with st.spinner("正在解析試卷檔案內容..."):

                            try:

                                fbytes = uploaded_pdf.getvalue()

                                parsed_text, _ = parse_document(fbytes, fname)

                                raw_content = parsed_text

                            except Exception as e:

                                st.error(f"檔案讀取失敗: {e}")

                    elif manual_mcq_input.strip():

                        raw_content = manual_mcq_input.strip()



                    if not raw_content:

                        st.warning("請先上傳試卷檔案或貼上試卷內容！")

                    else:

                        with st.spinner(f"正在從試卷中結構化萃取【{pdf_sub}】選擇題與選項解答..."):

                            bank_mgr = get_mcq_bank_manager()

                            added, extracted = bank_mgr.import_mcqs_from_pdf_text(raw_content, filename=fname, default_subject=pdf_sub)



                        if not extracted:

                            st.error("未能從上傳內容中識別出一試選擇題格式，請確認內容包含題號、題幹與 (A)(B)(C)(D) 選項。")

                        else:

                            st.session_state["last_imported_mcq_payload"] = {
                                "subject": pdf_sub,
                                "fname": fname,
                                "added": added,
                                "extracted": extracted,
                            }

                imp_payload = st.session_state.get("last_imported_mcq_payload")
                if imp_payload and imp_payload.get("extracted"):
                    imp_ext = imp_payload["extracted"]
                    imp_sub = imp_payload["subject"]
                    imp_fname = imp_payload["fname"]
                    imp_added = imp_payload.get("added", 0)

                    st.success(f"🎉 成功識別出 {len(imp_ext)} 道選擇題！其中 {imp_added} 道新試題已去重典藏入庫至【{imp_sub}】題庫！")

                    if st.button(f"🎯 立即以此份試卷 ({len(imp_ext)} 題) 開始測驗", key="btn_start_imported_exam"):

                        _clear_stage1_exam_answers()
                        imp_ext_numbered = [{**q, "question_no": i + 1} for i, q in enumerate(imp_ext)]

                        st.session_state["stage1_exam_data"] = {

                            "subject": imp_sub,

                            "topic": f"匯入試卷實戰（{imp_fname[:15]}）",

                            "total_count": len(imp_ext_numbered),

                            "questions": imp_ext_numbered,

                            "answer_key": {
                                str(i + 1): str(q.get("answer") or q.get("correct_answer") or "").strip().upper()
                                for i, q in enumerate(imp_ext)
                            }

                        }

                        st.rerun()

                    with st.expander(f"🔍 檢視本次解析出的 {len(imp_ext)} 道試題預覽", expanded=False):

                        for idx, eq in enumerate(imp_ext, 1):

                            st.markdown(f"**第 {idx} 題**：{eq.get('question')}")

                            for opt_k, opt_v in eq.get("options", {}).items():

                                st.write(f"- ({opt_k}) {opt_v}")

                            st.caption(f"解答：({eq.get('answer')}) ｜ 解析：{eq.get('explanation')}")

                            st.divider()



            with stage1_tab_reports:

                st.markdown("#### 📋 司律一試試題疑義報錯、下架與 AI 審查紀錄")

                st.write("貫徹【先撤下保護】原則：試題一經報錯立即移出抽考題池；附具體理由者，經 AI 權威審查判定修正或釋疑後重新上架！")



                bank_mgr = get_mcq_bank_manager()

                reports = bank_mgr.reports_log



                if not reports:

                    st.info("目前尚無試題疑義報錯紀錄，題庫運作良好！")

                else:

                    unique_reports = {}

                    for k, v in reports.items():

                        rep_id = v.get("id") or k

                        unique_reports[rep_id] = v



                    total_rep = len(unique_reports)

                    under_rev = sum(1 for v in unique_reports.values() if v.get("status") == "under_review")

                    corrected = sum(1 for v in unique_reports.values() if v.get("status") == "verified_corrected")

                    kept = sum(1 for v in unique_reports.values() if v.get("status") == "verified_original")



                    mcol1, mcol2, mcol3, mcol4 = st.columns(4)

                    mcol1.metric("總疑義提報數", f"{total_rep} 筆")

                    mcol2.metric("🚨 撤下待審保護中", f"{under_rev} 題", delta="已移出抽題池")

                    mcol3.metric("✅ 審查確認修正", f"{corrected} 題", delta="題幹解答已更新")

                    mcol4.metric("💡 理由釋疑完畢", f"{kept} 題", delta="增補詳解重新上架")



                    st.divider()

                    for rid, rdata in list(unique_reports.items())[::-1]:

                        st_val = rdata.get("status", "under_review")

                        if st_val == "under_review":

                            status_badge = "🚨 【先撤下待審】（不在抽題池中）"

                        elif st_val == "verified_corrected":

                            status_badge = "✅ 【已審查修正重新上架】"

                        else:

                            status_badge = "💡 【原題合法・已增補釋疑重新上架】"



                        with st.expander(f"{status_badge} [{rdata.get('subject', '法學')}] {rdata.get('original_question', '')[:35]}..."):

                            st.markdown(f"**原試題題幹**：\n{rdata.get('original_question')}")

                            st.markdown(f"**考生報錯理由**：\n:orange[{rdata.get('user_reason') or '（未附理由，題庫已先執行撤下保護）'}]")

                            st.markdown(f"**報錯時間**：`{rdata.get('reported_at', '')}`")

                            st.info(f"**AI 審查處理結論**：\n{rdata.get('review_note') or '尚未完成 AI 裁定'}")

                            if rdata.get("corrected_answer"):

                                st.success(f"**修正後正確答案**：`({rdata.get('corrected_answer')})`")



            with stage1_tab_wrong:
                render_wrong_mcq_notebook_panel(
                    mode_gen_name=MODE_GEN,
                    key_prefix="m2_wnb",
                    get_stats_fn=get_subject_accuracy_stats,
                    get_wrongs_fn=get_wrong_mcqs,
                    mark_mastered_fn=mark_wrong_mcq_mastered,
                    export_csv_fn=export_wrong_mcqs_csv,
                )

            # 若 session 中有一試試題，展示作答、速查表與詳解
            if st.session_state.get("stage1_exam_data"):
                exam_data = st.session_state["stage1_exam_data"]
                questions = exam_data.get("questions", [])
                answer_key = exam_data.get("answer_key", {})

                # 統計本卷所有試題考點分類
                raw_cats = [q.get("category", "").strip() for q in questions if q.get("category")]
                clean_cats = sorted(list(set(raw_cats)))

                st.divider()
                # 模考計時與作答狀態列（純前端 JS 配速計時器，不觸發伺服器重跑）
                col_timer1, col_timer2 = st.columns([2, 1])
                with col_timer1:
                    ans_count = len([str(q.get('question_no')) for q in questions if st.session_state.get(f"user_choice_{q.get('question_no')}")])
                    prog_pct = int(ans_count / len(questions) * 100) if questions else 0
                    st.info(f"⏱️ **全真司律模考場** ｜ 已作答：**{ans_count} / {len(questions)} 題**（作答進度：{prog_pct}%）")
                with col_timer2:
                    if st.session_state.get("stage1_graded"):
                        st.success("✅ 本卷已完成批改")
                    else:
                        st.caption("提示：選項點選後即自動記錄心證，完成後點擊下方「交卷立即線上批改評分」。")
                if not st.session_state.get("stage1_graded") and questions:
                    render_exam_pacing_timer(len(questions))



                col_sec_head, col_sec_cat = st.columns([2, 1])

                with col_sec_head:

                    st.subheader(f"📝 【第一部分：全真試題區】（盲測情境實力）")

                    st.caption("提示：題幹已全面隱匿法條條號與裁判字號，請直接依具體事實判斷最正確選項。")

                with col_sec_cat:

                    if clean_cats:

                        view_cat_filter = st.selectbox(

                            "🏷️ 依試題考點分類過濾瀏覽：",

                            ["🌟 顯示全卷考點試題 (共 %d 題)" % len(questions)] + [f"{c} ({raw_cats.count(c)} 題)" for c in clean_cats],

                            key="stage1_exam_category_filter"

                        )

                    else:

                        view_cat_filter = "🌟 顯示全卷考點試題"



                draft_answers = st.session_state.setdefault("stage1_draft_answers", {})
                user_answers = dict(draft_answers)

                for _q_idx, q in enumerate(questions, 1):

                    q_no = q.get("question_no") or _q_idx

                    cat = q.get("category", "")

                    cat_display = f" `{cat}`" if cat else ""



                    # 若有選定分類過濾，且不符合當前分類，則跳過顯示

                    if view_cat_filter != "🌟 顯示全卷考點試題" and not view_cat_filter.startswith("🌟 顯示全卷"):

                        chosen_cat = view_cat_filter.split(" (")[0].strip()

                        if cat.strip() != chosen_cat:

                            continue



                    st.markdown(f"#### 第 {q_no} 題{cat_display}")

                    if q.get("case_facts"):

                        st.info(f"**【題組共通案件事實】**：\n\n{q.get('case_facts')}")



                    st.write(q.get("question"))



                    opts = q.get("options", {})

                    choice_options = []

                    for k in ["A", "B", "C", "D"]:

                        if k in opts:

                            choice_options.append(f"({k}) {opts[k]}")



                    user_ans = st.radio(

                        f"請選擇第 {q_no} 題答案：",

                        choice_options,

                        index=None,

                        key=f"user_choice_{q_no}"

                    )

                    if user_ans:

                        user_answers[str(q_no)] = user_ans[1]  # 提取 'A'
                        draft_answers[str(q_no)] = user_ans[1]



                    st.write("")



                col_submit, col_export_md, col_export_doc, col_export_pdf, col_export_blank_pdf, col_reset = st.columns([1.2, 0.9, 1.0, 1.0, 1.0, 0.8])
                with col_submit:
                    if st.button("🏁 交卷立即線上批改評分", type="primary", width="stretch"):
                        merged_answers = dict(st.session_state.get("stage1_draft_answers", {}))
                        for _mq_i, _mq in enumerate(questions, 1):
                            _mq_no = _mq.get("question_no") or _mq_i
                            _rv = st.session_state.get(f"user_choice_{_mq_no}")
                            if _rv and isinstance(_rv, str) and len(_rv) >= 2:
                                merged_answers[str(_mq_no)] = _rv[1]
                        merged_answers.update(user_answers)
                        st.session_state["stage1_graded"] = True
                        st.session_state["stage1_user_answers"] = merged_answers
                        st.rerun()

                exam_fn_base = f"司律一試_{exam_data.get('subject') or ''}_{(exam_data.get('topic') or '')[:10]}_{len(questions)}題"
                with col_export_md:
                    md_content = LawExamGenerator.format_stage1_exam_markdown(exam_data)
                    st.download_button(
                        label="💾 下載試卷 (.md)",
                        data=md_content,
                        file_name=f"{exam_fn_base}.md",
                        mime="text/markdown",
                        width="stretch"
                    )

                u_ans_for_doc = st.session_state.get("stage1_user_answers", user_answers) if st.session_state.get("stage1_graded") else None
                with col_export_doc:
                    try:
                        docx_content = export_mcq_exam_docx(exam_data, u_ans_for_doc)
                        st.download_button(
                            label="📄 匯出全真試卷 (.docx)",
                            data=docx_content,
                            file_name=f"{exam_fn_base}.docx",
                            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            width="stretch",
                            key="btn_dl_mcq_docx"
                        )
                    except Exception as e_mcqd:
                        st.caption(f"Word 匯出待命：{e_mcqd}")

                with col_export_pdf:
                    try:
                        pdf_content = export_mcq_exam_pdf(exam_data, u_ans_for_doc)
                        st.download_button(
                            label="📕 匯出全真試卷 (.pdf)",
                            data=pdf_content,
                            file_name=f"{exam_fn_base}.pdf",
                            mime="application/pdf",
                            width="stretch",
                            key="btn_dl_mcq_pdf"
                        )
                    except Exception as e_mcqp:
                        st.caption(f"PDF 匯出待命：{e_mcqp}")

                with col_export_blank_pdf:
                    try:
                        blank_pdf_content = export_mcq_exam_pdf(exam_data, user_answers=None, blank_practice=True)
                        st.download_button(
                            label="📄 空白練習卷 (.pdf)",
                            data=blank_pdf_content,
                            file_name=f"{exam_fn_base}_空白練習卷.pdf",
                            mime="application/pdf",
                            width="stretch",
                            key="btn_dl_mcq_blank_pdf",
                        )
                    except Exception as e_mcqb:
                        st.caption(f"空白卷待命：{e_mcqb}")

                with col_reset:
                    if st.button("🔄 重新測驗", width="stretch", key="btn_reset_stage1"):
                        _clear_stage1_exam_answers()
                        st.rerun()

                # 批改結果與考點分類實力診斷
                is_graded = st.session_state.get("stage1_graded", False)
                if is_graded:
                    u_answers = st.session_state.get("stage1_user_answers", user_answers)
                    score = 0
                    for q_num_str, correct_ans in answer_key.items():
                        if correct_ans and u_answers.get(q_num_str) == correct_ans:
                            score += 1
                    total_q = len(questions)
                    pct = int(score / total_q * 100) if total_q > 0 else 0
                    st.balloons()
                    st.success(f"🎉 測驗批改完成！總成績：{score} / {total_q} 題（得分率：{pct}%）")

                    exam_sig = f"{exam_data.get('subject', '')}|{exam_data.get('topic', '')}|{len(questions)}|{sorted((u_answers or {}).items())}"
                    should_record_wrongs = st.session_state.get("stage1_wrong_recorded_sig") != exam_sig

                    # 考點分類實力診斷與弱點分析報告
                    st.markdown("#### 🎯 考點分類實力診斷與弱點分析報告")
                    cat_stats = {}
                    for q in questions:
                        c = q.get("category", "綜合實務考點").strip()
                        if not c:
                            c = "綜合實務考點"
                        if c not in cat_stats:
                            cat_stats[c] = {"total": 0, "correct": 0, "missed": []}
                        cat_stats[c]["total"] += 1
                        q_no_str = str(q.get("question_no"))
                        u_ch = u_answers.get(q_no_str)
                        c_ch = answer_key.get(q_no_str)
                        if c_ch and u_ch == c_ch:
                            cat_stats[c]["correct"] += 1
                        elif c_ch:
                            cat_stats[c]["missed"].append(q.get("question_no"))
                            if should_record_wrongs:
                                if is_developer():
                                    try:
                                        record_wrong_mcq(
                                            q,
                                            str(u_ch or ""),
                                            str(c_ch),
                                            subject=str(exam_data.get("subject") or q.get("category") or "法學綜合"),
                                        )
                                    except Exception as e_rec:
                                        logger.warning("Failed to record wrong MCQ: %s", e_rec)
                                else:
                                    _gw = st.session_state.setdefault("guest_wrong_mcqs", [])
                                    _gw.append({"question": q, "user_choice": str(u_ch or ""), "correct": str(c_ch)})
                    if should_record_wrongs:
                        st.session_state["stage1_wrong_recorded_sig"] = exam_sig



                    diag_cols = st.columns(min(len(cat_stats), 4) if cat_stats else 1)

                    for idx_c, (c_name, stats) in enumerate(cat_stats.items()):

                        with diag_cols[idx_c % len(diag_cols)]:

                            c_rate = int(stats["correct"] / stats["total"] * 100) if stats["total"] > 0 else 0

                            if c_rate == 100:

                                badge = "🌟 精熟達標"

                            elif c_rate >= 60:

                                badge = "👍 掌握良好"

                            else:

                                badge = "⚠️ 建議複習加強"

                            st.metric(

                                label=f"{c_name[:14]}",

                                value=f"{stats['correct']}/{stats['total']} 題 ({c_rate}%)",

                                delta=badge

                            )

                            if stats["missed"]:

                                st.caption(f"錯題題號：第 {', '.join(map(str, stats['missed']))} 題")



                # 第二部分：標準答案速查表 (置於試題區與線上批改評分之後，避免提前洩題)

                st.divider()

                st.subheader(f"📋 【第二部分：標準答案速查表】(共 {len(questions)} 題)")



                u_answers_map = st.session_state.get("stage1_user_answers", user_answers) if is_graded else {}

                # 以每 5 題一行排版速查表

                cols_per_row = 5

                for row_start in range(1, len(questions) + 1, cols_per_row):

                    key_cols = st.columns(cols_per_row)

                    for c_idx in range(cols_per_row):

                        q_num = row_start + c_idx

                        if q_num <= len(questions):

                            with key_cols[c_idx]:

                                c_ans = answer_key.get(str(q_num), "")
                                ans_badge = f"`({c_ans})`" if c_ans else "`(未提供)`"

                                if is_graded:

                                    u_ans = u_answers_map.get(str(q_num))

                                    if c_ans and u_ans == c_ans:

                                        st.success(f"**第 {q_num} 題**：{ans_badge} ✅ 正確")

                                    elif not c_ans:

                                        st.info(f"**第 {q_num} 題**：{ans_badge}")

                                    elif u_ans:

                                        st.error(f"**第 {q_num} 題**：{ans_badge} ❌ (選 {u_ans})")

                                    else:

                                        st.warning(f"**第 {q_num} 題**：{ans_badge} ⚪ 未作答")

                                else:

                                    st.info(f"**第 {q_num} 題**：{ans_badge}")



                st.divider()

                st.subheader("💡 【第三部分：逐題詳細解析與實務裁判出處】")



                # 錯題專屬過濾檢視 (錯題本)

                wrong_q_nums = []

                if is_graded:

                    u_ans_map_for_err = st.session_state.get("stage1_user_answers", user_answers)

                    wrong_q_nums = [
                        q.get("question_no")
                        for q in questions
                        if answer_key.get(str(q.get("question_no")))
                        and u_ans_map_for_err.get(str(q.get("question_no"))) != answer_key.get(str(q.get("question_no")))
                    ]

                    col_filter_err1, col_filter_err2 = st.columns([2, 1])

                    with col_filter_err1:

                        err_view_mode = st.radio(

                            "🔍 詳解檢視範圍：",

                            [f"🌟 全卷解析 (共 {len(questions)} 題)", f"📕 專屬錯題本 (僅檢視答錯之 {len(wrong_q_nums)} 題)"],

                            horizontal=True,

                            key="rad_err_view_mode"

                        )

                    with col_filter_err2:

                        if wrong_q_nums:

                            st.warning(f"⚠️ 本次共有 **{len(wrong_q_nums)} 題** 答錯，建議切換至「📕 專屬錯題本」精準複習！")

                        else:

                            st.success("🎉 全對滿分！太厲害了！")

                else:

                    err_view_mode = "🌟 全卷解析"



                for q in questions:

                    q_no = q.get("question_no")

                    if is_graded and "專屬錯題本" in err_view_mode and q_no not in wrong_q_nums:

                        continue

                    q_no = q.get("question_no")

                    ans = q.get("answer")

                    with st.expander(f"查看第 {q_no} 題詳細解析 (正確答案：({ans}))"):

                        q_status = q.get("status", "active")

                        if q_status == "verified_corrected":

                            st.success(f"🎉 **【AI 審查修正紀錄】**：本題曾有考生提出疑義，經 AI 審查判定指摘有據，已修正題目與解答為 ({ans})！")

                        elif q_status == "verified_original":

                            st.info("💡 **【AI 審查釋疑紀錄】**：本題曾有考生提報疑義，經 AI 依現行法規裁判審查判定原題合法有據，已於詳解增補釋疑！")

                        elif q_status == "under_review":

                            st.warning("⚠️ **【撤下保護中】**：本題目前正在進行疑義覆審，已暫時移出題庫抽題池。")



                        if q.get("core_issue"):

                            st.markdown(f"**【核心爭點】**：:blue[{q.get('core_issue')}]")

                        if q.get("legal_references"):

                            st.markdown(f"**【規範法條及實務裁判字號】**：:green[{q.get('legal_references')}]")

                        st.markdown("**【逐項解析與盲點辨析】**：")

                        st.write(q.get("explanation", ""))



                        # 試題疑義報錯 / AI 審查表單

                        st.markdown("---")

                        if st.toggle(f"⚠️ 對第 {q_no} 題提出疑義報錯 / 申請 AI 覆審修正", value=False, key=f"tgl_rep_{q_no}_{q.get('id', q.get('hash', q_no))}"):

                            st.caption("提示：提交報錯後，系統將【立即將本題先從題庫撤下（下架保護）】；若您附上具體理由（如條號、裁判字號或選項瑕疵），AI 將立即進行法學專業審查並自律修正題目、解答與詳解！")

                            user_rep_reason = st.text_area(

                                f"請輸入您對第 {q_no} 題的質疑或更正理由（選填）：",

                                placeholder="例如：選項 (B) 依最高法院最新見解亦屬正當，本題答案應更正為 (B)...",

                                key=f"rep_input_{q_no}_{q.get('id', q.get('hash', q_no))}"

                            )

                            if st.button(f"🚨 送出第 {q_no} 題報錯（立即撤下並由 AI 審查）", key=f"btn_sub_rep_{q_no}_{q.get('id', q.get('hash', q_no))}"):
                                if not is_developer():
                                    st.warning("🔒 【題庫下架與覆審已鎖定】為避免公開環境遭惡意下架共用題庫，此操作僅限已解鎖之開發者執行。")
                                    st.stop()
                                with st.spinner("系統正在執行撤下保護，並調用司法官律師 AI 審查委員進行法理覆核..."):

                                    bank_mgr = get_mcq_bank_manager()

                                    rep_res = bank_mgr.report_and_adjudicate_question(q, user_rep_reason)

                                    st.session_state[f"rep_res_{q_no}"] = rep_res



                            if f"rep_res_{q_no}" in st.session_state:

                                rep_res = st.session_state[f"rep_res_{q_no}"]

                                if rep_res.get("status") == "under_review":

                                    st.warning(rep_res.get("message"))

                                elif rep_res.get("is_valid"):

                                    st.success(rep_res.get("message"))

                                    if rep_res.get("verdict"):

                                        st.markdown(f"**【審查判定】**：{rep_res.get('verdict')}")

                                    if rep_res.get("rationale"):

                                        st.info(f"**【法理裁判依據】**：\n{rep_res.get('rationale')}")

                                    q["question"] = rep_res.get("corrected_question", q.get("question"))

                                    q["options"] = rep_res.get("corrected_options", q.get("options"))

                                    q["answer"] = rep_res.get("new_answer", q.get("answer"))

                                    q["explanation"] = rep_res.get("new_explanation", q.get("explanation"))

                                    q["status"] = "verified_corrected"

                                    exam_data["answer_key"][str(q_no)] = q["answer"]

                                else:

                                    st.info(rep_res.get("message"))

                                    if rep_res.get("verdict"):

                                        st.markdown(f"**【審查判定】**：{rep_res.get('verdict')}")

                                    if rep_res.get("rationale"):

                                        st.caption(f"**【法理釋疑】**：\n{rep_res.get('rationale')}")

                                    q["explanation"] = rep_res.get("new_explanation", q.get("explanation"))

                                    q["status"] = "verified_original"



        else:

            # 二試申論實例題

            if st.button("🎲 生成二試實例申論題", type="primary", width="stretch"):

                target_topic = topic.strip() if topic.strip() else "年度重大爭議實例與實務大法庭爭點"

                with st.spinner("正在融合最新判例、大法庭與考生筆記，設計二試綜合案例事實..."):

                    try:

                        gen = LawExamGenerator()

                        res = gen.generate_stage2_exam(

                            subject=subject,

                            topic=target_topic,

                            notes_content=final_notes if final_notes else None

                        )

                        st.session_state["stage2_exam_data"] = res

                        st.success("二試實例題設計完成！")

                        try:

                            _f_stem = f"【案例事實背景】：\n{res.get('question_facts', '')}\n\n【請回答下列問題】：\n" + "\n".join(f"- {s}" for s in res.get("sub_questions", []))

                            save_questions_to_pool([{

                                'exam_stage': '第二試 (申論實例題)',

                                'subject': res.get('subject', subject),

                                'chapter_topic': target_topic,

                                'core_concepts': '、'.join(res.get('core_issues', [])),

                                'difficulty': '司律二試 (高難度)',

                                'stem': _f_stem,

                                'options': [],

                                'correct_answer': '詳見核心爭點與評分指標',

                                'explanation': f"**命題要點與得分關鍵：**\n{res.get('scoring_criteria', '')}",

                                'laws_cited': '、'.join(res.get('core_issues', []))

                            }])

                        except Exception:

                            pass

                    except Exception as e:

                        st.error(f"出題失敗: {e}")



            if "stage2_exam_data" in st.session_state:

                res = st.session_state["stage2_exam_data"]

                st.divider()

                st.subheader(f"【{res.get('subject', subject)}】綜合實例申論題 (總分：{res.get('total_points', 100)} 分)")

                st.markdown("#### 📜 案例事實背景：")

                st.write(res.get("question_facts", ""))



                st.markdown("#### ❓ 請回答下列問題：")

                for sub in res.get("sub_questions", []):

                    st.write(f"- **{sub}**")



                with st.expander("🔍 查看命題核心爭點與評分指標"):

                    for cr in res.get("core_issues", []):

                        st.write(f"- {cr}")

                    st.info(f"**命題要點與得分關鍵：**\n{res.get('scoring_criteria', '')}")



                full_q_text = f"【案例事實】：\n{res.get('question_facts', '')}\n\n【問題】：\n" + "\n".join(res.get("sub_questions", []))



                cq_col1, cq_col2 = st.columns(2)

                with cq_col1:

                    if st.button("🏆 生成高分參考示範擬答 (IRAC 三段論法)", type="primary"):

                        with st.spinner("法學講座名師正在撰寫嚴謹三段論法擬答..."):

                            gen = LawExamGenerator()

                            ans = gen.generate_model_answer(question=full_q_text, subject=subject)

                            st.session_state["stage2_model_answer"] = {
                                "question": full_q_text,
                                "subject": subject,
                                "answer": ans,
                            }

                with cq_col2:

                    if st.button("📝 一鍵將此題直接帶入【試卷批改】"):
                        st.session_state["question_text_content"] = full_q_text
                        st.session_state["imported_from_bank_label"] = f"【AI 客製模擬考題 - {subject}】"
                        navigate_to(MODE_EVAL)

                _s2_ans = st.session_state.get("stage2_model_answer")
                if isinstance(_s2_ans, dict) and _s2_ans.get("question") == full_q_text and _s2_ans.get("answer"):
                    st.markdown("### 🏆 閱卷高分示範擬答：")
                    st.markdown(_s2_ans["answer"])
                    st.download_button(
                        "⬇️ 下載示範擬答 (Markdown)",
                        data=_s2_ans["answer"].encode("utf-8"),
                        file_name="stage2_model_answer.md",
                        mime="text/markdown",
                        key="dl_stage2_model_answer_md",
                    )



# ----------------- 模式 3: 歷年真題 -----------------

elif app_mode == MODE_BANK or any(k in app_mode for k in ["真題", "題庫"]):
    st.header("📚 全台法學歷年真題庫與名師講義精華檢索")

    comm_q_all = get_cached_community_questions()
    drive_questions = [x for x in drive_notes if x.get("doc_nature") == "question"]
    m3_tab1, m3_tab2, m3_tab3, m3_tab4, m3_tab5 = st.tabs([
        "🏛️ 考選部與臺大法研/轉學考歷年真題庫",
        "🎓 大學名師講義與課輔爭點知識庫",
        f"🎯 雲端實戰試題大庫與百題爭點 ({len(drive_questions)} 份・含民法百題/期中考/考古題)",
        f"👥 社群考生共享真題庫與自創模擬試卷 ({len(comm_q_all)} 題)",
        "📌 錯題複習特訓 & 弱點分析"
    ])

    with m3_tab1:
        col_b_top1, col_b_top2 = st.columns([3, 1])
        with col_b_top1:
            st.write("已收錄國立臺灣大學法研所碩士班、臺大轉學考、考選部司法官律師、司法特考、專利師及公證人等歷年真實試題，支援在線研讀、一鍵帶入批改與 AI 擬答！")
        with col_b_top2:
            if is_developer() and st.button("🔄 一鍵刷新最新司律與專技考題", type="primary", width="stretch", key="btn_refresh_latest_exams"):
                with st.spinner("正在探測並刷新最新司律與專技真題入庫..."):
                    try:
                        from exam_bank_crawler import refresh_latest_law_exams
                        res_ref = refresh_latest_law_exams()
                        get_exam_bank_crawler.clear()
                        get_cached_community_questions.clear()
                        st.success(f"✅ 刷新完畢！新增真題入庫 {res_ref.get('added_curated', 0)} 筆，批次同步社群題庫 {res_ref.get('synced_community', 0)} 筆！全庫總計 {res_ref.get('total_catalog', 0):,} 份試卷。")
                        time.sleep(1)
                        st.rerun()
                    except Exception as e_ref:
                        st.error(f"刷新失敗: {e_ref}")

        crawler = get_exam_bank_crawler()
        catalog = crawler.catalog

        if not catalog:
            st.warning("題庫中目前尚無試卷，點擊下方按鈕即可立即從臺大與考選部爬取試題！")
            if is_developer() and st.button("🚀 立即爬取國立大學法研所與公職真題"):
                with st.spinner("正在爬取並下載試卷中..."):
                    crawler.run_all(max_pages=2)
                    get_exam_bank_crawler.clear()
                    st.rerun()

        else:

            # 篩選列

            scol1, scol2, scol3, scol4 = st.columns(4)



            all_categories = ["全部類別"] + sorted(list(set(x.get("category", "") for x in catalog if x.get("category"))))

            all_schools = ["全部學校/機構"] + sorted(list(set(x.get("school", "") for x in catalog if x.get("school"))))

            all_years = ["全部年度"] + sorted(list(set(str(x.get("year", "")) for x in catalog if x.get("year"))), reverse=True)



            with scol1:

                sel_cat = st.selectbox("考試類別：", all_categories)

            with scol2:

                sel_school = st.selectbox("學校 / 機構：", all_schools)

            with scol3:

                sel_year = st.selectbox("考試年度：", all_years)

            with scol4:

                search_kw = st.text_input("搜尋科目/關鍵字：", placeholder="例如：民法、刑法、憲法、行政法...")



            # 篩選邏輯

            filtered = catalog

            if sel_cat != "全部類別":

                filtered = [x for x in filtered if x.get("category") == sel_cat]

            if sel_school != "全部學校/機構":

                filtered = [x for x in filtered if x.get("school") == sel_school]

            if sel_year != "全部年度":

                filtered = [x for x in filtered if str(x.get("year")) == sel_year]

            if search_kw.strip():

                kw = search_kw.strip().lower()

                filtered = [x for x in filtered if kw in x.get("subject", "").lower() or kw in x.get("department", "").lower() or kw in x.get("exam_text", "").lower()]



            st.caption(f"共檢索到 **{len(filtered)}** 份試卷（題庫總計收錄 {len(catalog)} 份）：")



            for idx, item in enumerate(filtered[:30], 1): # 每次顯示前 30 筆

                e_id = item.get("exam_id", f"exam_{idx}")

                yr = item.get("year", "")

                sch = item.get("school", "")

                cat = item.get("category", "")

                dept = item.get("department", "")

                subj = item.get("subject", "")

                text = item.get("exam_text", "")

                pdf_url = item.get("pdf_url", "")



                with st.expander(f"📄 [{yr}年] {sch} - {dept} ｜ 【{subj}】 ({cat})"):

                    st.markdown(f"**考試科目**：{subj} ｜ **系所組別**：{dept} ｜ **年度**：{yr} ｜ **官方連結**：[點此檢視原始試卷]({pdf_url})")

                    st.divider()



                    # 試題內容

                    st.markdown("#### 試題內容：")

                    st.write(text)



                    # 若文字較短（如掃描影像），提供 OCR 按鈕

                    if "[試題掃描檔" in text or len(text) < 100:

                        if st.button(f"🔍 啟動 Gemini 多模態文字轉錄", key=f"ocr_btn_{e_id}"):

                            with st.spinner("正在使用 Gemini 多模態模型進行試卷高精確辨識..."):

                                ocr_res = crawler.ocr_exam_by_id(e_id, persist=is_developer())

                                if ocr_res:

                                    st.success("辨識謄錄成功！")

                                    st.write(ocr_res)

                                    text = ocr_res



                    # 操作按鈕列：一鍵帶入試卷批改、生成擬答、變形出題
                    bcol1, bcol2, bcol3 = st.columns([1.5, 1.3, 1.2])
                    with bcol1:
                        if st.button(f"📝 一鍵將此題直接帶入【試卷批改】", type="primary", key=f"send_eval_btn_{e_id}"):
                            final_q = text
                            if "[試題掃描檔" in final_q or len(final_q.strip()) < 100:
                                with st.spinner("正在自動轉錄試卷完整題目文字..."):
                                    ocr_text = crawler.ocr_exam_by_id(e_id, persist=is_developer())
                                    if ocr_text:
                                        final_q = ocr_text

                            st.session_state["question_text_content"] = final_q.strip()
                            st.session_state["imported_from_bank_label"] = f"[{yr}年] {sch} - {dept} ｜ 【{subj}】"
                            navigate_to(MODE_EVAL)



                    with bcol2:

                        if st.button(f"💡 高分示範擬答 (IRAC)", key=f"ans_btn_{e_id}"):

                            with st.spinner("法學大模型正在為本真題撰寫完整架構擬答..."):

                                gen = LawExamGenerator()

                                st.session_state[f"bank_tab1_model_ans_{e_id}"] = gen.generate_model_answer(question=text, subject=subj)

                        if st.session_state.get(f"bank_tab1_model_ans_{e_id}"):

                            st.markdown("### 🏆 示範擬答全文：")

                            st.markdown(st.session_state[f"bank_tab1_model_ans_{e_id}"])



                    with bcol3:

                        if st.button(f"🎯 變形出題演練", key=f"remake_btn_{e_id}"):

                            with st.spinner("正在將本題核心法理演繹為司律一試測驗題..."):

                                gen = LawExamGenerator()

                                remake_res = gen.generate_stage1_exam(

                                    subject=subj,

                                    topic=f"改編自{yr}年{sch}{dept}真題",

                                    count=3,

                                    notes_content=text

                                )

                                _rm_qs = remake_res.get("questions") or []
                                if _rm_qs:
                                    _clear_stage1_exam_answers()
                                    st.session_state["stage1_exam_data"] = {
                                        "subject": subj,
                                        "topic": f"改編自{yr}年{sch}{dept}真題",
                                        "total_count": len(_rm_qs),
                                        "questions": _rm_qs,
                                        "answer_key": {
                                            str(i + 1): str(q.get("answer") or q.get("correct_answer") or "").strip().upper()
                                            for i, q in enumerate(_rm_qs)
                                        },
                                    }
                                    st.success(f"已成功由真題衍生出 {len(_rm_qs)} 題模擬選擇題並載入實戰測驗！")
                                    navigate_to(MODE_GEN)
                                else:
                                    st.warning("未能產生衍生選擇題，請稍後重試。")



    with m3_tab2:

        st.write("已收錄各名校法學教授與課輔名師之完整體系講義（民總、債總、債各、身分法、刑總、刑分、憲法、民事訴訟法、商事法、保險法、專利法、法理學、國民法官法等），支援全文關鍵字檢索、主題研讀與客製命題！")



        cw_file = Path(RAW_DATA_DIR) / "academic_coursework_index.json"

        if not cw_file.exists():

            st.info("💡 名師講義索引庫建置中，稍候即會自動呈現。")

        else:

            try:
                cw_items = get_cached_coursework_index(str(cw_file))



                cw_col1, cw_col2 = st.columns([1, 2])

                with cw_col1:

                    all_cw_subs = ["全部考科"] + sorted(list(set(c.get("subject", "") for c in cw_items if c.get("subject"))))

                    sel_cw_sub = st.selectbox("學門考科：", all_cw_subs, key="m3_cw_sub")

                with cw_col2:

                    cw_kw = st.text_input("搜尋講義名稱或爭點關鍵字：", placeholder="例如：許恒達、意思表示、錯誤論、王皇玉、保險利益...", key="m3_cw_kw")



                filtered_cw = cw_items

                if sel_cw_sub != "全部考科":

                    filtered_cw = [c for c in filtered_cw if c.get("subject") == sel_cw_sub]

                if cw_kw.strip():

                    kw_lower = cw_kw.strip().lower()

                    filtered_cw = [c for c in filtered_cw if kw_lower in c.get("filename", "").lower() or kw_lower in c.get("summary_preview", "").lower()]



                st.caption(f"共檢索到 **{len(filtered_cw)}** 份名師講義（講義庫收錄總計 {len(cw_items)} 份）：")



                for c_idx, cw in enumerate(filtered_cw[:30], 1):

                    fname = cw.get("filename", "")

                    fsub = cw.get("subject", "")

                    fchars = cw.get("char_count", 0)

                    fprev = cw.get("summary_preview", "")

                    frel = cw.get("relative_path", "")



                    disp_title = get_semantic_file_name(fname, subject=fsub) if is_developer() else f"【{fsub}】{fname}"

                    with st.expander(f"📖 {disp_title} ｜ (收錄 {fchars:,} 字)"):

                        if not is_developer():

                            st.warning("🔒 基於著作權保護，未獲授權僅能調閱法規與公開判決，名師講義全文、手寫筆記與題庫下載請輸入開發者金鑰解鎖。")

                        else:

                            st.markdown(f"**考科領域**：{fsub} ｜ **相對路徑**：`{frel}` ｜ **字元數**：{fchars:,}")

                            st.divider()

                            render_developer_pdf_action_bar(cw, unique_key=f"m3_cw_{c_idx}")
                            st.markdown("#### 講義核心重點與爭點摘要：")
                            st.write(fprev)

                            cwb1, cwb2, cwb3 = st.columns([1.5, 1.2, 1.2])
                            with cwb1:
                                if st.button(f"📝 一鍵將此講義案例帶入【試卷批改】", type="primary", key=f"cw_btn_eval_{c_idx}"):
                                    st.session_state["question_text_content"] = fprev.strip()
                                    st.session_state["imported_from_bank_label"] = f"名師講義爭點案例：【{fsub}】{fname}"
                                    navigate_to(MODE_EVAL)
                            with cwb2:
                                if st.button(f"🎲 依此爭點生成一試測驗 (3 題)", key=f"cw_btn_mcq_{c_idx}"):
                                    with st.spinner("正在基於名師講義核心爭點出題中..."):
                                        gen = LawExamGenerator()
                                        from ingest_user_notes_to_sft import get_full_drive_note_content
                                        cw_info = get_full_drive_note_content(cw)
                                        real_cw_text = cw_info.get("text") or fprev
                                        mcq_res = gen.generate_stage1_exam(
                                            subject=fsub,
                                            topic=f"名師講義演練：{fname[:30]}",
                                            count=3,
                                            notes_content=real_cw_text
                                        )
                                        _clear_stage1_exam_answers()
                                        st.session_state["stage1_exam_data"] = mcq_res
                                        st.success("一試測驗題生成成功！可至「🎯 模擬命題」模式開始作答。")
                            with cwb3:
                                if st.button(f"✍️ 命題二試申論題", key=f"cw_btn_essay_{c_idx}"):
                                    with st.spinner("正在基於名師講義爭點設計實例題..."):
                                        gen = LawExamGenerator()
                                        from ingest_user_notes_to_sft import get_full_drive_note_content
                                        cw_info = get_full_drive_note_content(cw)
                                        real_cw_text = cw_info.get("text") or fprev
                                        essay_res = gen.generate_stage2_exam(
                                            subject=fsub,
                                            topic=f"名師講義案例：{fname[:30]}",
                                            notes_content=real_cw_text
                                        )
                                        st.session_state["stage2_exam_data"] = essay_res
                                        st.success("二試實例題生成成功！可至「🎯 模擬命題」模式查看或生成擬答。")

            except Exception as cwe:

                st.error(f"講義庫讀取異常: {cwe}")



    with m3_tab3:

        st.markdown(f"#### 🎯 雲端實戰試題大庫與百題爭點演練庫（共收錄 {len(drive_questions)} 份試題檔案）")

        if not is_developer():

            st.warning("🔒 【個人雲端實戰試題庫受著作權保護】本庫收錄之個人實戰試題、期中模擬題與民法百題爭點筆記僅供開發者本人授權調閱。一般訪客請於左側邊欄輸入開發者金鑰解鎖，或參閱第 1 分頁【考選部歷年真題庫】與第 4 分頁【社群考生共享真題庫】。")

        else:

            st.caption("此處收錄法學資料庫中完整的各科實例試題（包含民法總則百題爭點系列、大學期中/期末考模擬題、課輔實例演練題），已與個人筆記嚴格區隔：")



            q_subs_m3 = ["全部考科"] + sorted(list(set(x["subject"] for x in drive_questions)))

            c_m3_s1, c_m3_s2 = st.columns([1, 2])

            with c_m3_s1:

                sel_m3_q_sub = st.selectbox("試題考科篩選：", q_subs_m3, key="sel_m3_drive_q_sub")

            with c_m3_s2:

                m3_q_kw = st.text_input("搜尋試題檔名或關鍵字（如：百題、期中、模擬試題、身分法）：", key="inp_m3_q_kw")



            filtered_m3_qs = [x for x in drive_questions if (sel_m3_q_sub == "全部考科" or x["subject"] == sel_m3_q_sub) and (not m3_q_kw or m3_q_kw.lower() in x["filename"].lower())]

            st.caption(f"共篩選出 **{len(filtered_m3_qs)}** 份實戰試題：")



            for m3_q_idx, m3_q in enumerate(filtered_m3_qs):

                m3_q_tag = m3_q.get("tag", "【實戰試題】")

                m3_q_fn = m3_q["filename"]

                with st.expander(f"🎯 `{m3_q_tag}` 【{m3_q['subject']}】{m3_q_fn} ({m3_q.get('size_mb', 0)} MB)"):

                    st.caption(f"檔案路徑：`{m3_q['path']}`")

                    c_m3_b1, c_m3_b2, c_m3_b3 = st.columns(3)

                    with c_m3_b1:
                        if st.button(f"📝 帶入【試卷批改】作答", key=f"btn_m3_eval_{m3_q_idx}", width="stretch"):
                            with st.spinner("正在提取試題文字..."):
                                q_txt = read_note_text(m3_q["path"], max_pages=10, auto_ocr=True)
                                st.session_state["question_text_content"] = q_txt if q_txt else f"【實戰試題】：{m3_q_fn}"
                                st.session_state["imported_from_bank_label"] = f"{m3_q_tag}《{m3_q_fn}》"
                                navigate_to(MODE_EVAL)

                    with c_m3_b2:
                        if st.button(f"🏆 一鍵生成高分示範擬答", key=f"btn_m3_ans_{m3_q_idx}", width="stretch"):
                            with st.spinner("正在讀取試題並生成二試高分 IRAC 示範擬答..."):
                                q_txt = read_note_text(m3_q["path"], max_pages=10, auto_ocr=True)
                                gen = LawExamGenerator()
                                st.session_state[f"bank_tab3_model_ans_{m3_q_idx}"] = gen.generate_model_answer(question=q_txt or m3_q_fn, subject=m3_q["subject"])
                        if st.session_state.get(f"bank_tab3_model_ans_{m3_q_idx}"):
                            st.markdown("##### 🏆 閱卷高分示範擬答：")
                            st.markdown(st.session_state[f"bank_tab3_model_ans_{m3_q_idx}"])

                    with c_m3_b3:
                        if st.button(f"🔍 帶入法學檢索樞紐剖析爭點", key=f"btn_m3_query_{m3_q_idx}", width="stretch"):
                            target_query = f"{m3_q['subject']} {m3_q_fn} 實戰考點與實務見解"
                            navigate_to(
                                MODE_SEARCH,
                                sub_mode=M5_SUB_UNIFIED_CORPUS,
                                pending_widgets={"ai_query_text_area": target_query},
                                extra_state={
                                    "lp_search_query": target_query,
                                    "lp_exec_search": True,
                                    "ai_query_input_text": target_query,
                                },
                            )



    with m3_tab4:

        st.markdown(f"#### 👥 全民社群考生共享真題與自創模擬題庫（共收錄 {len(comm_q_all)} 份獨立檔案）")

        st.caption("所有考生在【試卷批改】或【模擬命題】中上傳、產出之實戰題目，均即時獨立存檔並自動匯聚於此，供所有考生共同切磋與演練！")

        cq_top1, cq_top2 = st.columns([3, 1])
        with cq_top1:
            cq_kw = st.text_input("搜尋社群題目關鍵字、考科或爭點：", placeholder="例如：侵權行為、抵押權、原因自由行為、董事責任...", key="cq_search_kw")
        with cq_top2:
            st.write("")
            st.write("")
            add_new_q_exp = st.checkbox("➕ 手動新增共享題目", key="chk_add_comm_q")

        if add_new_q_exp:
            with st.container():
                st.markdown("##### ➕ 貢獻一道新題目至社群共享庫")
                n_title = st.text_input("試卷標題 / 考點摘要：", placeholder="例如：112年司律二試民法第一題改編")
                n_subj = st.selectbox("所屬科目：", ["民法", "民事訴訟法", "刑法", "刑事訴訟法", "行政法", "憲法", "公司法", "證券交易法", "保險法", "智慧財產權法", "勞動與社會法", "跨領域綜合"], key="n_subj_select")
                n_content = st.text_area("題目事實與子題內容：", height=120, placeholder="案例事實與問題...")
                n_rubric = st.text_area("參考答案 / 評分標準（選填）：", height=70)
                if st.button("📤 立即上傳並建立獨立題庫檔案", key="btn_save_new_comm_q"):
                    if not is_developer():
                        st.warning("🔒 【社群題庫寫入已鎖定】為防止公開環境遭大量灌水寫入磁碟，新增永久社群題庫僅限已解鎖之開發者操作。")
                    elif n_content.strip():
                        new_q_rec = archive_uploaded_question(title=n_title, content=n_content, subject=n_subj, rubric=n_rubric, uploader="熱心考生")
                        get_cached_community_questions.clear()
                        st.success(f"🎉 成功存檔並建立試題：`{new_q_rec.get('question_id')}.json`！已同步匯入社群題庫！")
                        st.rerun()
                    else:
                        st.error("請填寫題目內容！")

        comm_filtered = comm_q_all
        if cq_kw:
            comm_filtered = search_community_questions(cq_kw)

        if not comm_filtered:
            st.info("💡 目前社群題庫暫無符合條件之試卷。在【試卷批改】模式評分題目後，系統將實時為您獨立存檔入庫！")

        else:

            st.caption(f"共顯示 **{len(comm_filtered)}** 道社群共享試題：")

            for cq_idx, q_item in enumerate(comm_filtered):

                q_id = q_item.get("question_id", f"comm_q_{cq_idx}")

                q_title = q_item.get("title", "未命名題目")

                q_subj = q_item.get("subject", "跨領域")

                q_uploader = q_item.get("uploader", "社群考生")

                q_time = q_item.get("created_at", "")

                q_text = q_item.get("content", "")

                q_rubric = q_item.get("rubric", "")



                with st.expander(f"📝 【{q_subj}】{q_title} ｜ 👤 {q_uploader} ｜ 📅 {q_time}"):

                    st.caption(f"題目獨立編號：`{q_id}.json` ｜ 字數：{len(q_text)} 字")

                    st.markdown("#### 📜 試題內容：")

                    st.write(q_text)

                    if q_rubric:

                        if st.toggle("🔍 檢視出題者提供之評分要點/參考答案", value=False, key=f"tgl_comm_rubric_{q_id}"):

                            st.info(q_rubric)



                    c_act1, c_act2 = st.columns(2)

                    with c_act1:
                        if st.button(f"📝 帶入【試卷批改】", key=f"btn_import_eval_{q_id}"):
                            st.session_state["question_text_content"] = q_text
                            st.session_state["rubric_text_content"] = q_rubric
                            st.session_state["imported_from_bank_label"] = f"【社群共享題庫】{q_title}"
                            navigate_to(MODE_EVAL)
                    with c_act2:
                        if st.button(f"🏆 生成高分參考示範擬答 (IRAC)", key=f"btn_model_ans_{q_id}"):
                            with st.spinner("名師正在撰寫嚴謹三段論法擬答..."):
                                gen = LawExamGenerator()
                                m_ans = gen.generate_model_answer(question=q_text, subject=q_subj)
                                st.session_state[f"m3_tab4_model_ans_{q_id}"] = m_ans
                    _m3_t4_ans = st.session_state.get(f"m3_tab4_model_ans_{q_id}")
                    if _m3_t4_ans:
                        st.markdown("##### 🏆 閱卷高分示範擬答：")
                        st.markdown(_m3_t4_ans)
                        st.download_button(
                            "⬇️ 下載示範擬答 (.md)",
                            data=_m3_t4_ans.encode("utf-8"),
                            file_name=f"model_answer_{q_id}.md",
                            mime="text/markdown",
                            key=f"dl_m3_t4_ans_{q_id}",
                        )

    with m3_tab5:
        render_wrong_mcq_notebook_panel(
            mode_gen_name=MODE_GEN,
            key_prefix="m3_wnb",
            get_stats_fn=get_subject_accuracy_stats,
            get_wrongs_fn=get_wrong_mcqs,
            mark_mastered_fn=mark_wrong_mcq_mastered,
            export_csv_fn=export_wrong_mcqs_csv,
        )

# ----------------- 模式 4: 擬答生成 -----------------

elif app_mode == MODE_ANS or any(k in app_mode for k in ["擬答", "示範擬答"]):

    st.header("📖 司律二試 - 高分示範擬答生成器")

    st.write("針對二試爭議題目，自動撰寫具備高分水準的開標、大前提、實務學說對比與事實涵攝示範擬答。支援直接貼入文字，或拍照、上傳試卷 PDF/Word 自動轉錄！")



    m4_input_mode = st.radio(

        "題目提供方式：",

        ["📝 直接貼上文字", "📸 拍照或上傳試卷檔案 (JPG/PNG/PDF/Word)"],

        horizontal=True,

        key="m4_input_mode_radio"

    )



    if "m4_target_question" not in st.session_state:

        st.session_state["m4_target_question"] = ""



    # 僅在明確由其他模式帶入新題目時載入，避免清空後復活
    _incoming_m4 = st.session_state.pop("m4_incoming_question", "")
    if _incoming_m4:
        st.session_state["m4_target_question"] = _incoming_m4
        set_pending_widget_value("m4_text_area_input", _incoming_m4)
    elif st.session_state.get("m4_target_question") and "m4_text_area_input" not in st.session_state:
        set_pending_widget_value("m4_text_area_input", st.session_state["m4_target_question"])



    if "📸" in m4_input_mode:

        m4_up_file = st.file_uploader(

            "請上傳二試申論題題目檔案（支援手機拍照圖、PDF 試卷或 Word 題稿）：",

            type=["png", "jpg", "jpeg", "webp", "pdf", "docx"],

            key="m4_question_file_uploader"

        )

        if m4_up_file is not None:

            st.info(f"📄 已選擇檔案：`{m4_up_file.name}` ({len(m4_up_file.getvalue()) / (1024*1024):.2f} MB)")

            if st.button("🔍 辨識並自動帶入題目文字", key="btn_m4_ocr"):

                with st.spinner("正在使用 Gemini Flash OCR 文字辨識自動辨識並轉錄題目全文..."):

                    try:

                        ext = m4_up_file.name.split(".")[-1].lower()

                        transcribed = ""

                        if ext in ["png", "jpg", "jpeg", "webp"]:

                            from PIL import Image
                            from llm_client import generate_content

                            img = Image.open(m4_up_file)
                            prompt = "請將此張試卷照片或截圖中的完整題目文字逐字謄錄為繁體中文，保持原本標號、事實情境與子題配分。直接輸出題目文字，勿加入額外寒暄。"

                            try:
                                r_txt = generate_content([img, prompt], temperature=0.1)
                                transcribed = r_txt.strip() if r_txt and r_txt.strip() else "[無法調用視覺模型辨識圖片，請確認 API Key 與模型設定]"
                            except Exception as ocr_exc:
                                transcribed = f"[無法調用視覺模型辨識圖片：{ocr_exc}]"

                        elif ext == "pdf":

                            import pdfplumber, io

                            with pdfplumber.open(io.BytesIO(m4_up_file.getvalue())) as p:

                                p_text = "\n".join([page.extract_text() or "" for page in p.pages]).strip()

                            if len(p_text) >= 50:

                                transcribed = p_text

                            else:

                                from ingest_user_notes_to_sft import read_note_text

                                import tempfile

                                with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:

                                    tf.write(m4_up_file.getvalue())

                                    tf_path = Path(tf.name)

                                try:
                                    transcribed = read_note_text(tf_path, max_pages=5, auto_ocr=True)
                                finally:
                                    tf_path.unlink(missing_ok=True)

                        elif ext == "docx":

                            from docx import Document

                            import io

                            doc = Document(io.BytesIO(m4_up_file.getvalue()))

                            transcribed = "\n".join([p.text for p in doc.paragraphs if p.text.strip()]).strip()



                        if transcribed:
                            st.session_state["m4_target_question"] = transcribed
                            set_pending_widget_value("m4_text_area_input", transcribed)
                            st.success("✅ 題目辨識並謄錄成功！已自動帶入下方編輯框：")

                        else:

                            st.warning("未能從上傳檔案中提取到題目文字。")

                    except Exception as e:

                        st.error(f"題目解析失敗: {e}")



    col_m4_sub, col_m4_clear = st.columns([3, 1])

    with col_m4_sub:

        m4_subject = st.selectbox(

            "考科領域（有助模型精準鎖定最新裁判與實務爭點）：",

            [

                "民法與民事訴訟法 (含家事、強制執行)",

                "民事實體法 (民法總則/債編/物權/身分法)",

                "民事程序法 (民事訴訟法/家事事件法/強制執行法)",

                "刑法與刑事訴訟法 (含特別刑法、國民法官法)",

                "刑法 (總則/分則/貪污洗錢特別刑法)",

                "刑事訴訟法 (強制處分/證據法則/通常審判)",

                "憲法與行政法 (公法全領域綜合實例題)",

                "憲法與憲法訴訟法 (基本權審查/裁判憲法審查)",

                "行政法 (程序法/行政罰法/行政爭訟/國家賠償法)",

                "公司法、保險法與證券交易法 (商事法綜合)",

                "公司法與證券交易法",

                "保險法與票據法",

                "智慧財產權法與營業秘密 (專利/商標/著作權)",

                "勞動基準法與社會法 (勞動契約/解僱/工會/職災)",

                "財稅法與納稅者權利保護法",

                "公平交易法",

                "國際私法與涉外民商事事件",

                "海商法與海洋法",

                "其他法學綜合實例題"

            ],

            key="m4_subject_select"

        )

    with col_m4_clear:
        if st.button("✖️ 清空題目", key="btn_m4_clear"):
            st.session_state["m4_target_question"] = ""
            set_pending_widget_value("m4_text_area_input", "")
            st.rerun()

    # 🌟 人性化體驗升級：司律二試歷屆全真考題一鍵帶入
    st.markdown("**🏆 司律二試熱門真題示範（點擊一鍵帶入題目）**：")
    c_m1, c_m2, c_m3, c_m4 = st.columns(4)
    sample_exam_qs = [
        (
            "甲將其所有之 A 地借名登記於乙名下，雙方約定乙僅得代為管理。詎乙未經甲之同意，擅自將 A 地出賣並移轉登記於惡意知情之丙。試問：甲得否向丙請求塗銷登記並返還 A 地？乙之處分行為效力如何？",
            "📜 112司法官民法"
        ),
        (
            "甲為具有辨識能力之成年人，為謀殺仇人乙，預先服下大量酒精以壯膽，隨後在辨識能力顯著降低之狀態下持刀砍殺乙致死。試問：甲之行為應如何論處？是否成立原因自由行為？",
            "⚔️ 111律師刑法"
        ),
        (
            "主管機關以甲公司違反環境保護法規為由，作成裁處新臺幣 100 萬元罰鍰並命停工之行政處分。嗣後主管機關發現該處分適用法規有誤，欲依行政程序法第 117 條予以撤銷。試問：甲公司得否主張信賴保護？撤銷之法定要件為何？",
            "🏢 110司法官行政法"
        ),
        (
            "A 上市公司董事長甲指示公司財務部門，以公司資金高價承接甲實質控制但業績嚴重虧損之 B 公司股權，造成 A 公司受有數千萬元之重大損害。試問：甲應負何種民刑事責任？公司法第 23 條與證交法第 171 條特別背信罪如何適用？",
            "💼 111律師商事法"
        )
    ]
    for m_col, (eq_text, eq_label) in zip([c_m1, c_m2, c_m3, c_m4], sample_exam_qs):
        with m_col:
            if st.button(eq_label, key=f"btn_sample_eq_{eq_label}", width="stretch"):
                st.session_state["m4_target_question"] = eq_text
                set_pending_widget_value("m4_text_area_input", eq_text)
                st.rerun()

    sync_pending_widget_keys(["m4_text_area_input"])
    if "m4_text_area_input" not in st.session_state:
        st.session_state["m4_text_area_input"] = st.session_state.get("m4_target_question", "")
    target_q = st.text_area(
        "請確認申論題題目（可直接修改或補充）：",
        height=200,
        placeholder="請貼入完整的二試題目，或由上方拍照/上傳自動辨識帶入...",
        key="m4_text_area_input"
    )



    if st.button("✨ 生成細緻高分擬答", type="primary"):

        if not target_q.strip():

            st.warning("請先輸入或上傳題目！")

        else:

            with st.spinner(f"法學大模型正在為【{m4_subject}】撰寫具備高分水準的開標、大前提、實務學說對比與事實涵攝示範擬答..."):

                try:

                    gen = LawExamGenerator()

                    ans = gen.generate_model_answer(question=target_q, subject=m4_subject)

                    st.session_state["last_model_answer"] = {
                        "ans": ans,
                        "question": target_q,
                        "subject": m4_subject,
                    }

                    # 自動將題目與示範擬答寫入社群公開題庫共享

                    try:

                        save_community_question(

                            stem_text=target_q,

                            subject=m4_subject,

                            exam_stage="第二試 (申論實例題)",

                            raw_file_path="",

                            reference_answer=ans,

                            source_module="高分示範擬答"

                        )

                    except Exception:

                        pass

                except Exception as e:

                    st.error(f"出題失敗: {e}")

    saved_m4 = st.session_state.get("last_model_answer")
    if isinstance(saved_m4, dict) and saved_m4.get("ans"):
        ans = saved_m4["ans"]
        ans_q = saved_m4.get("question", target_q)
        ans_subj = saved_m4.get("subject", m4_subject)

        ans_view_mode = st.radio(
            "📐 版面檢視風格：",
            ["📄 雙欄對照模式 (Lawsnote 級並排閱讀)", "📜 單欄沉浸模式"],
            horizontal=True,
            key="m4_view_mode_toggle"
        )

        # 預先彙整 Mode 4 引用來源供雙欄原文溯源抽屜檢視
        _m4_sources = []
        _ans_v_res = {}
        try:
            from case_citation_verifier import get_citation_verifier
            _ans_verifier = get_citation_verifier()
            _ans_v_res = _ans_verifier.verify_text_citations(ans, auto_badge=False)
            for _ci, _cit in enumerate(_ans_v_res.get("citations") or [], 1):
                if isinstance(_cit, dict):
                    _m4_sources.append({
                        "tag": f"[判{_ci}]",
                        "kind": "case",
                        "title": _cit.get("citation") or _cit.get("case_id") or f"實務裁判 #{_ci}",
                        "citation_copy": _cit.get("standard_title") or _cit.get("citation") or "",
                        "snippet": str(_cit.get("holding") or _cit.get("summary") or _cit.get("court") or ""),
                        "full_text": str(_cit.get("holding") or _cit.get("summary") or ""),
                        "official_url": _cit.get("official_url") or "https://judgment.judicial.gov.tw/FJUD/default.aspx",
                        "verified": bool(_cit.get("verified", True)),
                    })
        except Exception:
            _ans_v_res = {}

        if ans_view_mode == "📄 雙欄對照模式 (Lawsnote 級並排閱讀)":
            m4_lcol, m4_rcol = st.columns([5, 7])
            with m4_lcol:
                st.markdown("#### 📋 試題題幹與背景事實")
                _esc_ans_subj = html.escape(str(ans_subj or ""), quote=True)
                _esc_ans_q = html.escape(str(ans_q or ""), quote=True)
                st.markdown(f'''<div style="background-color: rgba(69,123,157,0.06); border-left: 4px solid #457b9d; padding: 12px 16px; border-radius: 4px; margin-bottom: 12px;">
<strong>考科領域：</strong> <span style="background-color: #e2e8f0; padding: 2px 8px; border-radius: 10px; font-size: 0.85em;">{_esc_ans_subj}</span><br><br>
<strong>題目全文：</strong><br>
<div style="font-size: 0.95em; max-height: 480px; overflow-y: auto; margin-top: 6px; white-space: pre-wrap; line-height: 1.6;">{_esc_ans_q}</div>
</div>''', unsafe_allow_html=True)
            with m4_rcol:
                st.markdown("#### 🏆 高分參考示範擬答全文")
                try:
                    from views.source_inspector import render_answer_with_source_inspector
                    render_answer_with_source_inspector(ans, _m4_sources, session_prefix="m4_src_insp_2col")
                except Exception:
                    st.markdown(ans)
        else:
            st.markdown("### 🏆 示範擬答全文：")
            try:
                from views.source_inspector import render_answer_with_source_inspector
                render_answer_with_source_inspector(ans, _m4_sources, session_prefix="m4_src_insp_1col")
            except Exception:
                st.markdown(ans)

        render_clickable_legal_entities(ans, key_prefix="m4_ans_ents")

        # Lawsnote 互動裁判卡片
        if _ans_v_res.get("citations"):
            render_citation_quick_cards(_ans_v_res["citations"], key_prefix="m4_cit_cards")

        # 示範擬答 Word / PDF / Markdown 匯出
        col_ans_doc, col_ans_pdf, col_ans_md = st.columns([1, 1, 1])
        with col_ans_doc:
            try:
                ans_docx = export_model_answer_docx(ans_q, ans, ans_subj)
                st.download_button(
                    "📄 匯出示範擬答 (.docx)",
                    data=ans_docx,
                    file_name=f"高分示範擬答_{ans_subj}.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    width="stretch",
                    key="btn_dl_m4_docx"
                )
            except Exception as e_andoc:
                st.caption(f"Word 匯出待命：{e_andoc}")

        with col_ans_pdf:
            try:
                ans_pdf = export_model_answer_pdf(ans_q, ans, ans_subj)
                st.download_button(
                    "📕 匯出示範擬答 (.pdf)",
                    data=ans_pdf,
                    file_name=f"高分示範擬答_{ans_subj}.pdf",
                    mime="application/pdf",
                    width="stretch",
                    key="btn_dl_m4_pdf"
                )
            except Exception as e_anpdf:
                st.caption(f"PDF 匯出待命：{e_anpdf}")

        with col_ans_md:
            st.download_button(
                "💾 下載示範擬答 (.md)",
                data=f"# 高分示範擬答【{ans_subj}】\n\n## 題目\n{ans_q}\n\n## 示範擬答\n{ans}",
                file_name=f"高分示範擬答_{ans_subj}.md",
                mime="text/markdown",
                width="stretch",
                key="btn_dl_m4_md"
            )

        st.divider()

        if st.button("📝 將此題與示範擬答帶入【試卷批改】 (自動帶入題目與評分標準)", key="btn_m4_to_eval"):
            st.session_state["question_text_content"] = ans_q
            st.session_state["rubric_text_content"] = ans
            st.session_state["imported_from_bank_label"] = f"二試申論題【{ans_subj}】（含高分示範擬答標準）"
            navigate_to(MODE_EVAL)

# ----------------- 模式 5: 法學檢索 -----------------
elif app_mode == MODE_SEARCH or any(k in app_mode for k in ["法學檢索", "統一法學", "檢索", "爭點"]):
    st.header("🔍 全國法學判解檢索與深度研析中心")
    st.caption("全面整合【專業布林邏輯精準檢索】、【全方位法學統一檢索】、【AI 判決精華深度摘要】與【案例橫向比對 (Case Distinguishing)】，直通審級脈絡、權威法學庫與司法院 30 年判決，支援一站式爭點與判解秒級研析。")

    st.divider()

    m5_sub_modes = M5_SUB_MODES
    resolved_sub_label = resolve_m5_sub_mode(st.session_state.get("m5_sub_mode_idx", 0))
    sync_pending_widget_keys(["m5_sub_module_radio"])
    if st.session_state.get("m5_sub_module_radio") not in m5_sub_modes:
        st.session_state["m5_sub_module_radio"] = resolved_sub_label

    m5_active_tab = st.radio(
        "選擇法學研析模組：",
        m5_sub_modes,
        horizontal=True,
        key="m5_sub_module_radio",
    )
    st.session_state["m5_sub_mode_idx"] = m5_active_tab

    st.write("")



    # ==================== 子功能 1: ⚖️ 實務裁判書多維專業檢索 ====================

    if m5_active_tab == M5_SUB_ADVANCED_SEARCH or m5_active_tab == m5_sub_modes[0]:

        st.subheader("⚖️ 實務裁判書多維進階檢索")

        st.caption("完整比照專業裁判書查詢規格，支援布林邏輯運算（＆、＋、－、( )），與法院審級、裁判年份、裁判字別、裁判案號、裁判案由、主文心證、爭點與法律條文全維度交叉篩選。")

        try:

            db_inf = get_million_db_engine().get_db_info()

            st.info(f"**裁判庫連線狀態**：`{db_inf['title']}` ｜ ⚡ 實時索引總數：`{db_inf.get('count', 0):,}` 筆，支援審級脈絡與司法院官方正本即時校驗")

        except Exception:

            pass



        # 專業檢索表單

        col_c1, col_c2 = st.columns([1.5, 1])

        with col_c1:

            court_opts = list(COURTS_TAXONOMY.keys())

            cur_court = st.session_state.get("lb_court_system", court_opts[0])

            cur_court_idx = court_opts.index(cur_court) if cur_court in court_opts else 0

            sel_court = st.selectbox("1. 🏛️ 法院體系與審級選單：", court_opts, index=cur_court_idx, key="lb_court_system")

        with col_c2:

            sel_case_type = st.radio("2. ⚖️ 裁判類別：", ["全部", "判決", "裁定", "大法官解釋"], horizontal=True, key="lb_case_type")



        # 裁判字號組合器 (jud_year, sel_judword, jud_no)

        st.markdown("**3. 🔖 裁判字號精準組合器（支援案號縮寫，如：108台上908民、108台抗大897裁、院字2949、重上更一15）：**")

        w_c1, w_c2, w_c3, w_c4 = st.columns([1, 1.4, 1.4, 1.2])

        with w_c1:

            val_yr = st.session_state.get("lb_input_year", "")

            lb_year = st.text_input("民國年份：", value=val_yr, placeholder="例：108", key="lb_input_year")

        with w_c2:

            val_wd_sel = st.session_state.get("lb_sel_jword", COMMON_CASE_WORDS[0])

            sel_idx = COMMON_CASE_WORDS.index(val_wd_sel) if val_wd_sel in COMMON_CASE_WORDS else 0

            sel_jword_choice = st.selectbox("常用字別：", COMMON_CASE_WORDS, index=sel_idx, key="lb_sel_jword")

        with w_c3:

            sync_pending_widget_keys(["lb_input_word"])
            if st.session_state.get("_prev_lb_sel_jword") != sel_jword_choice:
                st.session_state["_prev_lb_sel_jword"] = sel_jword_choice
                if sel_jword_choice != "全部字別 (不限)":
                    st.session_state["lb_input_word"] = sel_jword_choice
            if "lb_input_word" not in st.session_state:
                st.session_state["lb_input_word"] = sel_jword_choice if sel_jword_choice != "全部字別 (不限)" else ""

            lb_word = st.text_input("字別文字 (可自訂)：", placeholder="例：台上大、憲判", key="lb_input_word")

        with w_c4:

            val_no = st.session_state.get("lb_input_num", "")

            lb_num = st.text_input("案號號數：", value=val_no, placeholder="例：897", key="lb_input_num")



        # 專業四大實體法學檢索欄位

        st.markdown("**4. ⚖️ 專業四大實體法學檢索欄位：**")

        m_c1, m_c2 = st.columns(2)

        with m_c1:

            val_cs = st.session_state.get("lb_input_cause", "")

            lb_cause = st.text_input("📌 裁判案由：", value=val_cs, placeholder="例如：損害賠償、確認借名登記關係存在、違反毒品危害防制條例...", key="lb_input_cause")

            val_op = st.session_state.get("lb_input_opinion", "")

            lb_opinion = st.text_input("⚖️ 裁判主文與法院心證：", value=val_op, placeholder="例如：有權處分、純經濟損失、重大過失、注意義務...", key="lb_input_opinion")

        with m_c2:

            val_arg = st.session_state.get("lb_input_arg", "")

            lb_argument = st.text_input("🎯 核心爭點與法律爭議：", value=val_arg, placeholder="例如：借名登記出名人擅自處分、臨檢救濟、特別災難失蹤期間...", key="lb_input_arg")

            val_st = st.session_state.get("lb_input_statute", "")

            lb_statute = st.text_input("📜 相關法律條文：", value=val_st, placeholder="例如：民法第184條、保險法第64條、憲法第8條...", key="lb_input_statute")



        # 5. 審級脈絡時間軸過濾滑桿 (JudgementChain 考點定位)

        st.markdown("**5. 🌿 審級脈絡時間軸過濾滑桿 (JudgementChain 考點定位)：**")

        lb_time_filter = st.select_slider(

            "依裁判年份深度篩選（鎖定最新考點、大法庭定錨黃金期或全集檢索）：",

            options=JUDICIAL_TIME_RANGES,

            value=st.session_state.get("lb_time_filter", "全部時間 (不限年份)"),

            key="lb_select_time_filter"

        )



        # 6. 法律爭點實質性篩選 (自動排除無爭點程序裁定與純事實爭點)

        lb_filter_no_issue = st.checkbox(

            "🚫 僅保留實體法律爭點裁判（自動排除純事實爭點與純程序裁定）(推薦)",

            value=st.session_state.get("lb_filter_no_issue", True),

            help="勾選後自動排除僅涉取捨證據、認定事實職權行使、證人憑信性之『純事實爭點』，以及未繳裁判費、逾期駁回等『純程序裁定』，嚴格限定僅保留具備實質『法律爭點』之裁判，確保研析聚焦於法理爭鳴與司律進階論理。",

            key="lb_filter_no_issue_cb"

        )

        st.session_state["lb_filter_no_issue"] = lb_filter_no_issue



        # 檢索與重設按鈕

        col_btn_search, col_btn_clear = st.columns([3, 1])

        with col_btn_search:

            btn_exec_lb = st.button("🚀 執行專業多維度精準檢索", type="primary", width="stretch", key="btn_exec_adv_prec_search")

        with col_btn_clear:

            if st.button("✖️ 清除檢索條件", width="stretch", key="btn_clear_lb_all"):

                set_pending_widget_value("lb_filter_no_issue_cb", True)
                for k in ["lb_court_system", "lb_input_year", "lb_sel_jword", "lb_input_word", "lb_input_num", "lb_input_cause", "lb_input_opinion", "lb_input_arg", "lb_input_statute", "lb_select_time_filter", "lb_time_filter", "adv_prec_search_results", "lb_did_search", "lb_filter_no_issue", "lb_filter_no_issue_cb"]:

                    st.session_state.pop(k, None)

                st.rerun()



        # 觸發檢索

        do_search = btn_exec_lb or st.session_state.pop("lb_did_search", False)

        if do_search:

            with st.spinner("正在以專業規格多維度檢索本機權威判解庫..."):

                try:

                    results = search_precedents_advanced(

                        court_system=sel_court,

                        jud_year=lb_year,

                        jud_word=lb_word,

                        jud_no=lb_num,

                        case_cause=lb_cause,

                        main_holding=lb_opinion,

                        argument_issue=lb_argument,

                        cited_laws=lb_statute,

                        case_type=sel_case_type,

                        time_filter=lb_time_filter,

                        filter_no_legal_issue=lb_filter_no_issue,

                        top_k=50

                    )

                    st.session_state["adv_prec_search_results"] = results

                except Exception as e:

                    st.error(f"專業多維檢索失敗: {e}")



        # 檢索結果展示

        if "adv_prec_search_results" in st.session_state:

            lb_results = st.session_state["adv_prec_search_results"]

            st.divider()

            st.markdown(f"### 📋 專業規格檢索結果清單 (共命中 {len(lb_results)} 筆裁判)")



            first_kw = (lb_word + " " + lb_num).strip() or lb_cause.strip() or lb_statute.strip() or "最高法院"

            ext_urls = generate_judicial_search_urls(first_kw)

            with st.expander("🌐 一鍵將當前條件帶入外部司法資料庫全文檢索", expanded=False):

                e_col1, e_col2, e_col3 = st.columns(3)

                url_items = list(ext_urls.items())

                with e_col1:

                    for lbl, lnk in url_items[:3]:

                        st.link_button(lbl, lnk, width="stretch")

                with e_col2:

                    for lbl, lnk in url_items[3:6]:

                        st.link_button(lbl, lnk, width="stretch")

                with e_col3:

                    for lbl, lnk in url_items[6:]:

                        st.link_button(lbl, lnk, width="stretch")



            if not lb_results:

                # 組合使用者於表單填寫的目標裁判全銜 (若未指定特定法院則不預加'各級法院'虛擬字樣)

                target_court_clean = sel_court.replace("🏛️", "").replace("⚖️", "").strip() if "全部法院" not in sel_court else ""

                target_tail = sel_case_type if sel_case_type != "全部" else ""

                if lb_year and lb_num:

                    target_combo_id = f"{target_court_clean} {lb_year} 年度{lb_word}字第 {lb_num} 號{target_tail}".strip()

                else:

                    target_combo_id = (first_kw or "指定條件裁判").strip()

                ext_direct_urls = generate_judicial_search_urls(target_combo_id)



                st.warning(f"🔍 **本機離線庫未收錄此案全文**：已為您精準組裝標的案號【`{target_combo_id}`】！")

                st.markdown("""

> 💡 **為什麼找不到？**  

> 台灣司法裁判每年產出數十萬筆，本機離線庫主要精選收錄重要大法庭、判例及高頻實務爭點。  

> 為了讓您**「一定找得到」**，系統已為您直接對接官方司法院資料庫，並提供 AI 自動法理延伸推論：

""")

                col_nb1, col_nb2 = st.columns([1.8, 1.2])

                with col_nb1:

                    st.markdown("**🌐 點擊官方直通按鈕，快速查閱並複製司法院官方全文：**")

                    u_cols = st.columns(min(len(ext_direct_urls), 3))

                    for u_i, (u_lbl, u_lnk) in enumerate(list(ext_direct_urls.items())[:3]):

                        with u_cols[u_i]:

                            # 顯示清晰按鈕文字（不截斷 Emoji）

                            btn_text = u_lbl if len(u_lbl) <= 12 else (u_lbl[:10] + "...")

                            st.link_button(btn_text, u_lnk, width="stretch")

                with col_nb2:

                    st.markdown("**⚡ 一鍵轉入 AI 裁判要旨深度精鍊：**")

                    if st.button(f"🚀 將【{target_combo_id[:16]}...】帶入 AI 判解精鍊", type="primary", width="stretch", key="btn_pass_m5_to_m7"):
                        navigate_to(
                            MODE_SUMMARIZER,
                            extra_state={
                                "sum_citation_search": target_combo_id,
                                "citation_rev": st.session_state.get("citation_rev", 0) + 1,
                            },
                        )

            else:

                for idx, r in enumerate(lb_results):

                    c_id = r.get("case_id", "")

                    court = r.get("court", "")

                    lvl = r.get("level", "")

                    tit = r.get("title", "")

                    hold = r.get("holding", "")

                    iss = r.get("issue", "")

                    laws = ", ".join(r.get("laws_cited", []))

                    sch = r.get("scholarly_views", "")

                    hint = r.get("exam_application_hint", "")



                    with st.expander(f"⚖️ 【{lvl or court}】`{c_id}` ｜ {tit[:35]}", expanded=(idx < 3)):

                        if r.get("is_pure_factual_dispute"):

                            substance_badge = "⚠️ 純事實爭點 (已排除)"

                            badge_color = "orange"

                        elif not r.get("has_legal_issue", True):

                            substance_badge = "⚠️ 純程序裁定 (已排除)"

                            badge_color = "orange"

                        else:

                            substance_badge = "⚖️ 具實質法律爭點"

                            badge_color = "green"

                        st.markdown(f"**🏛️ 管轄法院：** `{court}` ｜ **審級位階：** `{lvl}` ｜ **爭點性質：** :{badge_color}[{substance_badge}] ｜ **案件案由：** `{tit}`")



                        # 歷審裁判脈絡鏈摘要與實質前審

                        substantive_prior = r.get("substantive_prior", "")

                        history_cases = r.get("history_cases", "")

                        hist_instances = r.get("extracted_history_instances", [])

                        if substantive_prior:

                            st.caption(f"🌿 **實質前審脈絡**：`【實質前審】{substantive_prior}` ➔ `【本案審級】{c_id}`")

                        elif hist_instances:

                            hist_nodes = [f"`【{inst.get('role', '審級')}】{inst.get('case_id', '')[:28]}... ({inst.get('action', '')})`" for inst in hist_instances[:3]]

                            st.caption(f"🌿 **歷審審級路徑**：{' ➔ '.join(hist_nodes)}")

                        elif history_cases:

                            st.caption(f"🌿 **歷審脈絡鏈**：`{history_cases}`")



                        discard_reason = r.get("discard_reason", "")

                        if r.get("is_procedural_dismissal") or discard_reason:

                            st.warning(f"⚠️ **程序駁回提示**：{discard_reason or '本件係純程序性裁定（如未繳納裁判費或程式不合等逾期駁回），無實體法理心證。'}")



                        if laws:

                            st.caption(f"📜 **涉及法規：** {laws}")

                        st.info(f"**【裁判主文與要旨心證】：**\n{hold}")

                        if iss:

                            st.markdown(f"**🎯 案件核心爭點：** {iss}")

                        if sch:

                            st.caption(f"📚 **學說實務對比：** {sch}")

                        if hint:

                            st.success(f"✍️ **國考作答提示：** {hint}")



                        if st.toggle("📜 展開裁判全文", value=False, key=f"tgl_m5_full_{idx}"):

                            full_txt = r.get("full_text", "")

                            if not full_txt:

                                try:

                                    full_txt = _cached_get_full_text(c_id, r.get("shard_key", ""))

                                except Exception:

                                    full_txt = ""

                            if not full_txt:

                                try:

                                    from landmark_grand_chamber_engine import get_grand_chamber_full_text

                                    full_txt = get_grand_chamber_full_text(c_id)

                                except Exception:

                                    pass

                            if full_txt:

                                st.text_area("裁判全文內容", value=full_txt, height=280, key=f"m5_txt_full_{idx}", disabled=True)

                            else:

                                st.info("💡 該裁判詳細事實未存於本機分卷庫中（採去事實化精萃儲存），請點擊下方「司法院直連全文」即可快速調閱官方全卷！")



                        if st.toggle("🏛️ 裁判排版詳情、引述工具列與關聯網絡", value=False, key=f"tgl_m5_card_{idx}"):

                            render_lawsource_judgment_card(r, key_prefix=f"m5_card_{idx}")



                        b_c1, b_c2, b_c3, b_c4, b_c5 = st.columns([1.5, 1.4, 1.4, 1.2, 1.0])

                        with b_c1:
                            if st.button("🌿 審級更迭脈絡", key=f"btn_lb_hist_{idx}", width="stretch"):
                                navigate_to(
                                    MODE_SEARCH,
                                    sub_mode=M5_SUB_APPEAL_CHAIN,
                                    pending_widgets={"inp_history_case_id": c_id},
                                    extra_state={"target_history_case_id": c_id},
                                )
                        with b_c2:
                            if st.button("⚡ AI 判解精鍊", key=f"btn_lb_sum_{idx}", width="stretch"):
                                navigate_to(
                                    MODE_SUMMARIZER,
                                    extra_state={
                                        "sum_citation_search": c_id,
                                        "citation_rev": st.session_state.get("citation_rev", 0) + 1,
                                    },
                                )
                        with b_c3:
                            if st.button("🔄 案例橫向比對", key=f"btn_lb_cmp_{idx}", width="stretch"):
                                navigate_to(
                                    MODE_SEARCH,
                                    sub_mode=M5_SUB_DISTINGUISHING,
                                    pending_widgets={"inp_cmp_case_a": c_id},
                                    extra_state={"target_compare_case_a": c_id},
                                )

                        with b_c4:

                            official_link = r.get("official_url") or get_million_db_engine().get_official_url(c_id, r.get("jid", ""))

                            st.link_button("🏛️ 司法院直連全文", official_link, width="stretch")

                        with b_c5:

                            st.link_button("⚖️ 司法院法學檢索", "https://jirs.judicial.gov.tw/Index.aspx", width="stretch")

                try:
                    from views.judgment_matrix import render_judgment_matrix_section
                    render_judgment_matrix_section(lb_results, session_prefix="m5_adv_matrix")
                except Exception:
                    pass



    # ==================== 子功能 2: ⚡ 極速全域熱搜 極速熱搜與全國資料庫矩陣 ====================

        # ==================== 子功能 2: 🌐 全方位法學大典藏跨庫統一檢索 (對標法源/七法/法律人) ====================

    elif m5_active_tab == M5_SUB_UNIFIED_CORPUS or m5_active_tab == m5_sub_modes[1]:

        st.subheader("🌐 全方位法學大典藏跨庫統一檢索")

        try:
            _c_stats = get_unified_corpus_engine().get_corpus_statistics()
        except Exception:
            _c_stats = {}

        _j_cnt = int(_c_stats.get("master_judgments") or _c_stats.get("judgments") or 0)
        if _j_cnt <= 0:
            try:
                _j_cnt = int(get_million_db_engine().get_total_count() or 0)
            except Exception:
                pass
        _p_cnt = int(_c_stats.get("precedents_and_resolutions") or _c_stats.get("precedents") or 0)
        _con_cnt = int(_c_stats.get("constitutional_and_interpretations") or _c_stats.get("constitution") or 0)
        _ord_cnt = int(_c_stats.get("administrative_orders") or _c_stats.get("orders") or 0)
        _stat_cnt = int(_c_stats.get("national_laws") or _c_stats.get("statutes") or 0)
        _acad_cnt = int(_c_stats.get("academic_coursework") or _c_stats.get("academic") or 0)
        _tot_cnt = int(_c_stats.get("total_items") or _c_stats.get("total_assets") or (_j_cnt + _p_cnt + _con_cnt + _ord_cnt + _stat_cnt + _acad_cnt))

        st.caption(f"完整比照「法源法律網」與「七法 Laws.club」旗艦檢索架構！一站式貫穿 **{_j_cnt:,} 筆實體裁判**、**{_p_cnt:,} 則最高法院判例與決議**、**{_con_cnt:,} 筆憲法判決與大法官釋字**、**{_ord_cnt:,} 部行政命令**與 **{_stat_cnt:,} 部全國法律**。")



        col_st1, col_st2, col_st3, col_st4, col_st5, col_st6 = st.columns(6)

        col_st1.metric("🏛️ 實體裁判大庫", f"{_j_cnt:,} 筆", "覆蓋各級法院")

        col_st2.metric("⚖️ 最高院原判例", f"{_p_cnt:,} 則", "百年司法傳承")

        col_st3.metric("📜 憲判與釋字", f"{_con_cnt:,} 則", "憲政基本權")

        col_st4.metric("📋 行政命令要點", f"{_ord_cnt:,} 部", "部會函令指引")

        col_st5.metric("📘 全國現行法律", f"{_stat_cnt:,} 部", "法規母法全集")

        col_st6.metric("🎓 學者名師講義", f"{_acad_cnt:,} 份", "爭點解題架構")



        st.write("")

        corpus_categories = {

            "ALL": f"🌐 全庫綜合整合檢索 ({_tot_cnt:,} 筆)",

            "ACADEMIC": f"🎓 學者評釋與名師講義 ({_acad_cnt:,} 份)",

            "PRECEDENTS": f"⚖️ 最高法院判例與決議 ({_p_cnt:,} 則)",

            "CONSTITUTION": f"📜 憲法判決與司法院釋字 ({_con_cnt:,} 則)",

            "ORDERS": f"📋 全國行政法規命令與作業要點 ({_ord_cnt:,} 部)",

            "STATUTES": f"📘 全國現行法律條文 ({_stat_cnt:,} 部)",

            "JUDGMENTS": f"🏛️ 各級法院實體裁判 ({_j_cnt:,} 筆)"

        }

        sel_cat_key = st.radio(

            "選擇檢索法學大典典藏類別：",

            list(corpus_categories.keys()),

            format_func=lambda k: corpus_categories[k],

            horizontal=True,

            key="corpus_search_cat_radio"

        )



        col_cq1, col_cq2 = st.columns([3.5, 1])

        with col_cq1:
            sync_pending_widget_keys(["corpus_search_input_widget"])
            if "corpus_search_input_widget" not in st.session_state:
                st.session_state["corpus_search_input_widget"] = st.session_state.get("corpus_search_query_val", "")
            corpus_query = st.text_input(
                "輸入法學關鍵字、爭點法理、條號或案號：",
                placeholder="例如：借名登記、重大過失、108台抗大897、侵權行為、消保法、民法184、道路交通安全規則...",
                key="corpus_search_input_widget"
            )

        with col_cq2:
            st.write("")
            st.write("")
            btn_corpus_search = st.button("🚀 跨庫統一檢索", type="primary", width="stretch", key="btn_exec_corpus_search")

        st.markdown("**🔥 高頻法學爭點快速檢索：**")
        chip_cols = st.columns(7)
        quick_chips = ["借名登記", "重大過失", "不當得利", "原因自由行為", "純粹經濟損失", "行政處分", "108台抗大897"]
        for c_idx, chip in enumerate(quick_chips):
            with chip_cols[c_idx]:
                if st.button(chip, key=f"chip_corpus_{c_idx}", width="stretch"):
                    st.session_state["corpus_search_query_val"] = chip
                    set_pending_widget_value("corpus_search_input_widget", chip)
                    st.session_state["corpus_trigger_search"] = True
                    st.rerun()



        do_corpus_search = btn_corpus_search or st.session_state.pop("corpus_trigger_search", False)

        if do_corpus_search:

            q_target = corpus_query.strip()

            if not q_target:

                st.warning("請先輸入檢索關鍵字或點擊上方爭點標籤！")

            else:

                with st.spinner(f"正在全域法學大典藏中檢索【{q_target}】..."):

                    try:

                        uce_engine = get_unified_corpus_engine()

                        t_start = time.time()

                        hits = uce_engine.search_corpus(q_target, category=sel_cat_key, limit=20)

                        t_elapsed = (time.time() - t_start) * 1000

                        st.session_state["corpus_search_hits"] = hits

                        st.session_state["corpus_search_query_val"] = q_target

                        st.session_state["corpus_search_elapsed"] = t_elapsed

                    except Exception as ce:

                        st.error(f"跨庫檢索發生錯誤: {ce}")



        if "corpus_search_hits" in st.session_state:

            hits = st.session_state["corpus_search_hits"]

            active_q = st.session_state.get("corpus_search_query_val", "")

            t_ms = st.session_state.get("corpus_search_elapsed", 0)



            st.divider()

            st.markdown(f"#### 🎯 【{active_q}】檢索結果 ｜ ⚡ 費時 `{t_ms:.1f} ms` ｜ 共命中 `{len(hits)}` 筆法學典藏")



            if not hits:

                st.info(f"於所選大典分類中查無符合「{active_q}」之結果，建議擴大檢索類別為「全庫綜合」或使用同義字。")

            else:

                for h_idx, h in enumerate(hits):

                    with st.container(border=True):

                        col_h1, col_h2 = st.columns([4, 1.2])

                        with col_h1:

                            st.markdown(f"### {h.get('badge', '🏛️ 法學典藏')} {h.get('title', '')}")

                            if h.get('sub_title'):

                                st.caption(f"**案由/法規屬性：** {h.get('sub_title')}")

                            if h.get('date'):

                                st.caption(f"📅 日期：`{h.get('date')}` ｜ 類別：`{h.get('category', '法學資料')}`")

                        with col_h2:

                            st.write("")

                            if h.get('url'):

                                st.link_button("🌐 官方全文", h['url'], width="stretch")



                        st.info(f"**核心要旨與裁判心證：**\n{h.get('holding', '無摘要')}")

                        if h.get('laws_cited'):

                            st.caption(f"🎯 **引述法律法規：** `{h.get('laws_cited')}`")



                        btn_c1, btn_c2, btn_c3 = st.columns(3)

                        with btn_c1:

                            if st.button("🌿 追蹤審級脈絡", key=f"btn_cp_appeal_{h_idx}", width="stretch"):
                                h_title = h.get('title', '')
                                navigate_to(
                                    MODE_SEARCH,
                                    sub_mode=M5_SUB_APPEAL_CHAIN,
                                    pending_widgets={"inp_history_case_id": h_title},
                                    extra_state={"target_history_case_id": h_title},
                                )
                        with btn_c2:
                            if st.button("📑 AI IRAC 深度精鍊", key=f"btn_cp_sum_{h_idx}", width="stretch"):
                                h_title = h.get('title', '')
                                navigate_to(
                                    MODE_SUMMARIZER,
                                    extra_state={
                                        "sum_citation_search": h_title,
                                        "citation_rev": st.session_state.get("citation_rev", 0) + 1,
                                        "sum_input_title": h_title,
                                        "sum_input_text": "",
                                        "last_ai_sum_res": None,
                                    },
                                )
                        with btn_c3:
                            if st.button("⚖️ 帶入智慧六法", key=f"btn_cp_six_{h_idx}", width="stretch"):
                                target_six_law = None
                                if "民" in h.get('title', ''):
                                    target_six_law = "民法"
                                elif "刑" in h.get('title', ''):
                                    target_six_law = "中華民國刑法"
                                elif "行政" in h.get('title', ''):
                                    target_six_law = "行政程序法"
                                extra_six = {"six_codes_law": target_six_law} if target_six_law else None
                                navigate_to(MODE_SIX_CODES, extra_state=extra_six)

                try:
                    from views.judgment_matrix import render_judgment_matrix_section
                    render_judgment_matrix_section(hits, session_prefix="m5_uni_matrix")
                except Exception:
                    pass



    elif m5_active_tab == M5_SUB_HOT_SEARCH or m5_active_tab == m5_sub_modes[2]:
        st.subheader("⚡ 全國法學判解熱搜與關聯導航")
        st.caption("支援高頻爭點晶片快選、雙向自然語言搜尋、案號縮寫智慧解析、本機權威實務裁判與六法法條即時命中，並跨庫直通官方權威司法檢索系統！")

        # 極速全域搜尋列
        sync_pending_widget_keys(["lp_search_input"])
        if "lp_search_input" not in st.session_state:
            st.session_state["lp_search_input"] = st.session_state.get("lp_search_query", "")
        lp_query_input = st.text_input(
            "⚡ 極速全域搜尋框（支援法院簡稱如 最高行110上15、北高行109訴567、案號縮寫如 108台上908民、法條或自然語言案例事實）：",
            placeholder="例如：最高行110上15、北高行109訴567、108台上908民、108台抗大897裁、院字2949、重上更一15、民法184、借名登記...",
            key="lp_search_input"
        )



        # 審級脈絡時間軸過濾滑桿 (JudgementChain Time Filter)

        lp_time_filter = st.select_slider(

            "🌿 審級脈絡時間軸過濾（限定近年判決 / 大法庭黃金期）：",

            options=JUDICIAL_TIME_RANGES,

            value=st.session_state.get("lp_time_filter", "全部時間 (不限年份)"),

            key="lp_select_time_filter"

        )



        lp_filter_no_issue = st.checkbox(

            "🚫 僅保留實體法律爭點裁判（自動排除純事實爭點與純程序裁定）(推薦)",

            value=st.session_state.get("lp_filter_no_issue", True),

            help="勾選後自動排除僅涉取捨證據、認定事實職權行使、證人憑信性之『純事實爭點』，以及未繳裁判費、逾期駁回等『純程序裁定』，嚴格限定僅保留具備實質『法律爭點』之裁判，確保研析聚焦於法理爭鳴與司律進階論理。",

            key="cb_lp_filter_no_issue"

        )

        st.session_state["lp_filter_no_issue"] = lp_filter_no_issue



        col_lp_btn1, col_lp_btn2 = st.columns([3, 1])

        with col_lp_btn1:

            btn_lp_search = st.button("⚡ 啟動法學檢索極速跨庫查找", type="primary", width="stretch", key="btn_exec_lp_search")

        with col_lp_btn2:

            if st.button("✖️ 清除搜尋", width="stretch", key="btn_clear_lp_search"):
                st.session_state.pop("lp_search_query", None)
                set_pending_widget_value("lp_search_input", "")
                st.session_state.pop("lp_search_hits", None)
                st.session_state.pop("lp_select_time_filter", None)
                st.session_state.pop("lp_time_filter", None)
                st.session_state.pop("lp_filter_no_issue", None)
                st.session_state.pop("cb_lp_filter_no_issue", None)
                set_pending_widget_value("cb_lp_filter_no_issue", True)
                st.rerun()



        do_lp_search = btn_lp_search or st.session_state.pop("lp_exec_search", False)

        if do_lp_search:

            target_q = lp_query_input.strip()

            if not target_q:

                st.warning("請先輸入欲搜尋之關鍵字或點擊上方熱搜標籤！")

            else:

                with st.spinner(f"正在全域高速檢索【{target_q}】..."):

                    try:

                        engine = LegalIssueQueryEngine()

                        hits = engine.unified_legal_search(

                            query=target_q,

                            time_filter=lp_time_filter,

                            filter_no_legal_issue=lp_filter_no_issue

                        )

                        st.session_state["lp_search_hits"] = hits

                        st.session_state["lp_search_query"] = target_q

                    except Exception as e:

                        st.error(f"法學檢索檢索失敗: {e}")



        # 法學檢索搜尋結果與全國資料庫矩陣

        if "lp_search_hits" in st.session_state:

            hits = st.session_state["lp_search_hits"]

            active_q = hits.get("query", "")

            ext_urls = hits.get("external_urls", {})

            precedents = hits.get("precedents", [])

            articles = hits.get("articles", [])



            st.divider()

            st.subheader(f"⚡ 【{active_q}】全域檢索結果與直連矩陣")



            # 全國法學資料庫矩陣卡片

            if ext_urls:

                st.markdown("#### 🌐 全國 8 大權威法學資料庫一鍵直連矩陣")

                st.caption(f"針對搜尋詞「{active_q}」，點選下方任一系統即可直接調閱外部全文：")

                u_c1, u_c2, u_c3 = st.columns(3)

                u_list = list(ext_urls.items())

                with u_c1:

                    for lbl, lnk in u_list[:3]:

                        st.link_button(lbl, lnk, width="stretch")

                with u_c2:

                    for lbl, lnk in u_list[3:6]:

                        st.link_button(lbl, lnk, width="stretch")

                with u_c3:

                    for lbl, lnk in u_list[6:]:

                        st.link_button(lbl, lnk, width="stretch")



            # 本地裁判命中

            if precedents:

                st.markdown(f"#### 🏛️ 本地權威判解庫即時命中 ({len(precedents)} 筆裁判)")

                for p_idx, mc in enumerate(precedents):

                    c_id = mc.get("case_id", "")

                    lvl = mc.get("level", "")

                    tit = mc.get("title", "")

                    laws = ", ".join(mc.get("laws_cited", []))

                    holding = mc.get("holding", "")



                    with st.expander(f"⚖️ 【{lvl}】`{c_id}` ｜ {tit}", expanded=(p_idx == 0)):

                        if mc.get("is_pure_factual_dispute"):

                            substance_badge = "⚠️ 純事實爭點 (已排除)"

                            badge_color = "orange"

                        elif not mc.get("has_legal_issue", True):

                            substance_badge = "⚠️ 純程序裁定 (已排除)"

                            badge_color = "orange"

                        else:

                            substance_badge = "⚖️ 具實質法律爭點"

                            badge_color = "green"

                        st.markdown(f"**審級位階：** `{lvl}` ｜ **爭點性質：** :{badge_color}[{substance_badge}]")



                        # 歷審裁判脈絡鏈摘要與實質前審

                        substantive_prior = mc.get("substantive_prior", "")

                        history_cases = mc.get("history_cases", "")

                        hist_instances = mc.get("extracted_history_instances", [])

                        if substantive_prior:

                            st.caption(f"🌿 **實質前審脈絡**：`【實質前審】{substantive_prior}` ➔ `【本案審級】{c_id}`")

                        elif hist_instances:

                            hist_nodes = [f"`【{inst.get('role', '審級')}】{inst.get('case_id', '')[:28]}... ({inst.get('action', '')})`" for inst in hist_instances[:3]]

                            st.caption(f"🌿 **歷審審級路徑**：{' ➔ '.join(hist_nodes)}")

                        elif history_cases:

                            st.caption(f"🌿 **歷審脈絡鏈**：`{history_cases}`")



                        discard_reason = mc.get("discard_reason", "")

                        if mc.get("is_procedural_dismissal") or discard_reason:

                            st.warning(f"⚠️ **程序駁回提示**：{discard_reason or '本件係純程序性裁定（如未繳納裁判費或程式不合等逾期駁回），無實體法理心證。'}")



                        if laws:

                            st.caption(f"📌 涉及法規：{laws}")

                        st.info(f"**核心主文 / 判決要旨：**\n{holding}")

                        if mc.get("scholarly_views"):

                            st.caption(f"📚 **學說實務對比：** {mc.get('scholarly_views')}")

                        if mc.get("exam_application_hint"):

                            st.success(f"✍️ **國考作答提示：** {mc.get('exam_application_hint')}")



                        if st.toggle("📜 展開裁判全文", value=False, key=f"tgl_m5_hot_full_{p_idx}"):

                            full_txt = mc.get("full_text", "")

                            if not full_txt:

                                try:

                                    full_txt = _cached_get_full_text(c_id, mc.get("shard_key", ""))

                                except Exception:

                                    full_txt = ""

                            if not full_txt:

                                try:

                                    from landmark_grand_chamber_engine import get_grand_chamber_full_text

                                    full_txt = get_grand_chamber_full_text(c_id)

                                except Exception:

                                    pass

                            if full_txt:

                                st.text_area("裁判全文內容", value=full_txt, height=280, key=f"lp_txt_full_{p_idx}", disabled=True)

                            else:

                                st.info("💡 該裁判詳細事實未存於本機分卷庫中（採去事實化精萃儲存），請點擊下方「司法院直連全文」即可快速調閱官方全卷！")



                        btn_c1, btn_c2, btn_c3, btn_c4, btn_c5 = st.columns([1.5, 1.4, 1.4, 1.2, 1.0])

                        with btn_c1:

                            if st.button(f"🌿 審級更迭脈絡", key=f"btn_lp_hist_{p_idx}", width="stretch"):

                                navigate_to(
                                    MODE_SEARCH,
                                    sub_mode=M5_SUB_APPEAL_CHAIN,
                                    pending_widgets={"inp_history_case_id": c_id},
                                    extra_state={"target_history_case_id": c_id},
                                )

                        with btn_c2:

                            if st.button(f"⚡ AI 判解精鍊", key=f"btn_lp_sum_{p_idx}", width="stretch"):

                                navigate_to(
                                    MODE_SUMMARIZER,
                                    extra_state={
                                        "sum_citation_search": c_id,
                                        "citation_rev": st.session_state.get("citation_rev", 0) + 1,
                                    },
                                )

                        with btn_c3:

                            if st.button(f"🔄 案例橫向比對", key=f"btn_lp_cmp_{p_idx}", width="stretch"):

                                navigate_to(
                                    MODE_SEARCH,
                                    sub_mode=M5_SUB_DISTINGUISHING,
                                    pending_widgets={"inp_cmp_case_a": c_id},
                                    extra_state={"target_compare_case_a": c_id},
                                )

                        with btn_c4:

                            official_link = mc.get("official_url") or get_million_db_engine().get_official_url(c_id, mc.get("jid", ""))

                            st.link_button("🏛️ 司法院直連全文", official_link, width="stretch")

                        with btn_c5:

                            st.link_button("⚖️ 司法院法學檢索", "https://jirs.judicial.gov.tw/Index.aspx", width="stretch")



            # 本地法條命中

            if articles:

                with st.expander(f"📜 關聯法條命中 ({len(articles)} 條)", expanded=True):

                    for a in articles:

                        _h_clean_ano = normalize_article_no(a.get('article_no', ''))
                        _h_ano_disp = f"第 {_h_clean_ano} 條" if _h_clean_ano else str(a.get('article_no', '')).strip()
                        st.markdown(f"**📖 【{a.get('law_name')} {_h_ano_disp}】**")

                        st.markdown(render_formatted_article_quote(a.get("content", ""), f"{a.get('law_name')} {_h_ano_disp}"), unsafe_allow_html=True)

                        st.markdown("---")



            # 跨功能一鍵跳轉

            st.divider()

            col_jmp1, col_jmp2 = st.columns(2)

            with col_jmp1:

                if st.button("🤖 帶入進行【AI 爭點深度剖析與 IRAC 進階示範】", width="stretch", type="primary"):

                    navigate_to(
                        MODE_SEARCH,
                        sub_mode=M5_SUB_ISSUES,
                        pending_widgets={"ai_query_text_area": active_q},
                        extra_state={"ai_query_input_text": active_q, "ai_query_auto_exec": True},
                    )

            with col_jmp2:

                if st.button("⚖️ 帶入進行【專業多維度細緻檢索】", width="stretch"):

                    navigate_to(
                        MODE_SEARCH,
                        sub_mode=M5_SUB_ADVANCED_SEARCH,
                        extra_state={"lb_input_cause": active_q, "lb_did_search": True},
                    )



    # ==================== 子功能 3: 🌿 審級更迭與歷審脈絡鏈 (JudgementChain 審級溯源專區) ====================

    elif m5_active_tab == M5_SUB_APPEAL_CHAIN or m5_active_tab == m5_sub_modes[3]:

        st.subheader("🌿 裁判審級更迭與歷審脈絡溯源")

        st.caption("完整比照「審級脈絡溯源系統」獨家專利之『歷審裁判鏈 (Judgement History Pipeline)』！自動溯源地方法院事實審 ➔ 高等法院事實/上訴審 ➔ 最高法院法律審 ➔ 大法庭終局定錨 / 憲法法庭，精準剖析各審級裁判見解之翻轉與定錨、法律攻防爭點、區別對比矩陣與司律二試進階 IRAC 開標示範！")







        all_precedents_tags = ["-- 📚 從本機權威庫中挑選裁判 --"] + get_all_precedent_options()

        cur_hist_val = st.session_state.get("target_history_case_id", "最高法院 108 年度台抗大字第 897 號民事大法庭裁定")

        def_hist_idx = 0

        if cur_hist_val:

            for opt_idx, opt in enumerate(all_precedents_tags):

                if cur_hist_val in opt:

                    def_hist_idx = opt_idx

                    break



        sel_prec_hist_tag = st.selectbox(

            "從本機權威裁判庫挑選欲溯源之指標裁判（支援 權威裁判/大法庭/憲判字/高院/筆記地院判決）：",

            all_precedents_tags,

            index=def_hist_idx,

            key="sel_prec_for_history"

        )

        if sel_prec_hist_tag and not sel_prec_hist_tag.startswith("-- "):

            cur_hist_val = sel_prec_hist_tag.split(" ｜ ")[0].strip()
            if st.session_state.get("_prev_sel_prec_hist") != sel_prec_hist_tag:
                st.session_state["_prev_sel_prec_hist"] = sel_prec_hist_tag
                st.session_state["target_history_case_id"] = cur_hist_val
                st.session_state["inp_history_case_id"] = cur_hist_val



        col_h_in1, col_h_in2 = st.columns([3, 1])

        with col_h_in1:

            sync_pending_widget_keys(["inp_history_case_id"])
            if "inp_history_case_id" not in st.session_state:
                st.session_state["inp_history_case_id"] = cur_hist_val

            inp_hist_case_id = st.text_input(

                "欲進行歷審溯源之裁判案號 / 字號：",

                placeholder="例如：最高法院 108 年度台抗大字第 897 號、111憲判16、110上15...",

                key="inp_history_case_id"

            )

        with col_h_in2:

            st.write("")

            st.write("")

            btn_clr_hist = st.button("✖️ 清除脈絡鏈", width="stretch", key="btn_clr_hist_chain")

            if btn_clr_hist:

                st.session_state.pop("case_history_result", None)

                st.session_state["target_history_case_id"] = ""
                set_pending_widget_value("inp_history_case_id", "")

                st.rerun()



        with st.expander("📝 自訂裁判書內文或特定段落補充（選填，若為庫外裁判可貼於此以加強分析）：", expanded=False):

            inp_custom_hist_text = st.text_area(

                "裁判書內文或歷審說明：",

                height=120,

                placeholder="貼上裁判書節錄或事實...",

                key="inp_custom_hist_text"

            )



        btn_start_hist = st.button("🚀 啟動歷審審級溯源與脈絡鏈深度研析", type="primary", width="stretch", key="btn_exec_hist_chain")



        do_hist_analysis = btn_start_hist or st.session_state.pop("history_auto_exec", False)

        if do_hist_analysis:

            if not inp_hist_case_id.strip() and not inp_custom_hist_text.strip():

                st.warning("請先輸入裁判案號或貼上裁判文字！")

            else:

                target_hid = inp_hist_case_id.strip() or "自訂裁判"

                with st.spinner(f"正在全域調閱【{target_hid}】之歷審脈絡鏈，解構地院、高院、最高法院與大法庭審級更迭..."):

                    try:

                        # 1. 優先檢索百萬實體裁判庫真實審級鏈接 (80 萬關聯記錄)

                        ace = get_appeal_chain_engine()

                        real_chain = ace.get_appeal_chain(target_hid) if ace else None



                        engine = LegalIssueQueryEngine()

                        h_res = engine.generate_case_history_timeline(

                            case_id=target_hid,

                            case_text=inp_custom_hist_text

                        )

                        if real_chain and real_chain.get("success"):

                            h_res["real_chain"] = real_chain



                        st.session_state["case_history_result"] = h_res

                        st.session_state["target_history_case_id"] = target_hid

                    except Exception as he:

                        st.error(f"歷審脈絡研析失敗: {he}")



        if "case_history_result" in st.session_state:

            h_data = st.session_state["case_history_result"]

            h_md = h_data.get("markdown_result", "")

            h_cid = h_data.get("case_id", "")

            p_info = h_data.get("preset_info")



            st.divider()

            st.subheader(f"🌿 【{h_cid}】裁判審級更迭與歷審脈絡溯源報告")



            # 司法院百萬裁判庫真實審級演進節點 (Real Judicial Appeal Chain)

            rc = h_data.get("real_chain")

            if rc and rc.get("success"):

                rc_timeline = rc.get("timeline", [])

                st.markdown(f"#### 🏛️ 司法院裁判庫真實審級鏈接 (偵測到 {len(rc_timeline)} 個審級節點)")

                for r_idx, node in enumerate(rc_timeline):

                    n_stage = node.get("stage", "審級歷程")

                    n_court = node.get("court", "")

                    n_cid = node.get("case_id", "")

                    n_date = node.get("date", "")

                    n_hold = node.get("holding", "")



                    is_current = "當前" in n_stage

                    badge_border = "#e63946" if is_current else "#1d3557"

                    bg_col = "rgba(230,57,70,0.08)" if is_current else "rgba(29,53,87,0.05)"

                    disp_cid = n_cid if n_cid.startswith(n_court) else f"{n_court} {n_cid}"



                    with st.container():
                        _esc_order = html.escape(str(node.get("order", r_idx + 1)), quote=True)
                        _esc_n_stage = html.escape(str(n_stage or ""), quote=True)
                        _esc_disp_cid = html.escape(str(disp_cid or ""), quote=True)
                        _esc_n_date = html.escape(str(n_date or "已宣判入庫"), quote=True)
                        st.markdown(f'''<div style="border-left: 6px solid {badge_border}; padding: 12px 18px; margin: 10px 0; background-color: {bg_col}; border-radius: 6px;">
<div style="font-size: 1.1em; font-weight: bold; color: {badge_border};">
審級 {_esc_order}：{_esc_n_stage} ｜ <code>{_esc_disp_cid}</code>
</div>
<div style="font-size: 0.9em; color: #64748b; margin-top: 4px;">
📅 判決日期：{_esc_n_date}
</div>
</div>''', unsafe_allow_html=True)

                        if n_hold:

                            st.caption(f"**裁判要旨/主文簡述：** {n_hold[:160]}...")



                        n_col1, n_col2 = st.columns([1, 1])

                        with n_col1:

                            if st.button(f"🔍 深入溯源此審級", key=f"btn_rc_inspect_{r_idx}_{n_cid[:10]}", width="stretch"):

                                st.session_state["target_history_case_id"] = n_cid
                                set_pending_widget_value("inp_history_case_id", n_cid)

                                st.session_state["history_auto_exec"] = True

                                st.rerun()

                        with n_col2:

                            if st.button(f"📑 AI 精鍊此審級", key=f"btn_rc_sum_{r_idx}_{n_cid[:10]}", width="stretch"):

                                st.session_state["sum_citation_search"] = n_cid

                                st.session_state["citation_rev"] = st.session_state.get("citation_rev", 0) + 1

                                st.session_state["sum_input_title"] = n_cid

                                st.session_state["sum_input_text"] = ""

                                st.session_state.pop("last_ai_sum_res", None)

                                st.session_state["app_mode"] = MODE_SUMMARIZER

                                st.session_state["nav_sidebar_radio_mode"] = MODE_SUMMARIZER

                                st.rerun()

                    if r_idx < len(rc_timeline) - 1:

                        st.markdown("<div style='text-align: center; font-size: 1.3em; color: #888; margin: -2px 0;'>⬇️ <em>審級救濟或發回更審</em></div>", unsafe_allow_html=True)

                st.markdown("---")



            # 視覺化審級節點卡片流 (Visual Instance Pipeline Flow)

            stages = (p_info.get("timeline_stages") or p_info.get("chain")) if p_info else None

            if p_info and stages:

                st.markdown(f"#### 🏛️ 審級更迭演進軌跡：【{p_info.get('topic') or p_info.get('title')}】")

                for n_idx, node in enumerate(stages):

                    inst = node.get("stage") or node.get("instance", "")

                    court_name = node.get("court", "")

                    c_no = node.get("case_no", "")

                    holding_txt = node.get("holding_summary") or node.get("holding", "")

                    res_txt = node.get("ruling") or node.get("result", "")

                    reversal = "逆轉" in inst or "逆轉" in res_txt or "改判" in res_txt or node.get("reversal", False)



                    reversal_badge = "🚨 【見解逆轉改判！】" if reversal else "✅ 【見解推進 / 定錨】"



                    with st.container():
                        _esc_inst = html.escape(str(inst or ""), quote=True)
                        _esc_court_name = html.escape(str(court_name or ""), quote=True)
                        _esc_c_no = html.escape(str(c_no or ""), quote=True)
                        _esc_res_txt = html.escape(str(res_txt or ""), quote=True)
                        _esc_rev_badge = html.escape(str(reversal_badge or ""), quote=True)
                        _esc_holding_txt = html.escape(str(holding_txt or ""), quote=True)
                        st.markdown(f"""<div style="border-left: 5px solid {'#e63946' if reversal else '#457b9d'}; padding: 12px 16px; margin: 8px 0; background-color: {'rgba(230,57,70,0.06)' if reversal else 'rgba(69,123,157,0.06)'}; border-radius: 4px;">
<div style="font-size: 1.05em; font-weight: bold; color: {'#d90429' if reversal else '#1d3557'};">
{_esc_inst} ｜ {_esc_court_name} <code>{_esc_c_no}</code>
</div>
<div style="margin: 6px 0; font-size: 0.95em;">
<strong>裁判結論：</strong> {_esc_res_txt} &nbsp;&nbsp; <span style="font-size: 0.85em; font-weight: bold; color: {'#d90429' if reversal else '#2a9d8f'};">{_esc_rev_badge}</span>
</div>
<div style="font-size: 0.9em; color: #333;">
<strong>核心論理與見解：</strong> {_esc_holding_txt}
</div>
</div>""", unsafe_allow_html=True)

                    if n_idx < len(stages) - 1:

                        st.markdown("<div style='text-align: center; font-size: 1.3em; color: #888; margin: -2px 0;'>⬇️ <em>上訴審理 / 見解演進轉折</em></div>", unsafe_allow_html=True)



                st.write("")

                st.info(f"💡 **審級更迭分歧核心點**：\n{p_info.get('distinguishing_insight') or p_info.get('distinguishing_points', '')}")

                st.success(f"✍️ **司律二試作答策略**：\n{p_info.get('exam_strategy')}")

                st.divider()



            # 外部查閱直連

            ext_urls = h_data.get("external_search_urls", {})

            if ext_urls:

                st.caption("🌐 全國權威法學資料庫歷審全文直連：")

                u1, u2, u3 = st.columns(3)

                with u1:

                    st.link_button("🏛️ 司法院裁判書開放系統", "https://judgment.judicial.gov.tw/FJUD/default.aspx", width="stretch")

                with u2:

                    st.link_button("⚖️ 司法院法學資料檢索", "https://jirs.judicial.gov.tw/Index.aspx", width="stretch")

                with u3:

                    st.link_button("📜 憲法法庭裁判系統", "https://cons.judicial.gov.tw/", width="stretch")



            # AI 深度報告 Markdown

            st.markdown(h_md)



            st.divider()

            st.markdown("##### 🔗 本案脈絡鏈深度應用與跨模組聯動：")

            ac1, ac2, ac3, ac4 = st.columns(4)

            clean_h_cid = re.sub(r'[^0-9a-zA-Z\u4e00-\u9fa5]', '_', h_cid)

            with ac1:

                st.download_button(

                    label="💾 下載審級脈絡報告 (.md)",

                    data=h_md,

                    file_name=f"裁判審級更迭脈絡_{clean_h_cid}.md",

                    mime="text/markdown",

                    width="stretch"

                )

            with ac2:

                if st.button("⚡ 帶入 AI 判解精鍊", width="stretch", key="btn_hist_to_sum"):

                    st.session_state["sum_citation_search"] = h_cid

                    st.session_state["citation_rev"] = st.session_state.get("citation_rev", 0) + 1

                    st.session_state["app_mode"] = MODE_SUMMARIZER; st.session_state["nav_sidebar_radio_mode"] = MODE_SUMMARIZER

                    st.rerun()

            with ac3:

                if st.button("🔄 帶入案例橫向比對", width="stretch", key="btn_hist_to_cmp"):

                    navigate_to(
                        MODE_SEARCH,
                        sub_mode=M5_SUB_DISTINGUISHING,
                        pending_widgets={"inp_cmp_case_a": h_cid},
                        extra_state={"target_compare_case_a": h_cid},
                    )

            with ac4:

                if st.button("📝 帶入試卷評分標準", width="stretch", key="btn_hist_to_eval"):

                    st.session_state["question_text_content"] = f"【二試歷審脈絡實例題目】：\n請針對【{h_cid}】所涉之審級更迭、各級法院之見解分歧與終局裁定法理，進行深度評析與事實涵攝。"

                    st.session_state["rubric_text_content"] = h_md

                    st.session_state["imported_from_bank_label"] = f"歷審脈絡標準【{h_cid[:15]}】"

                    st.session_state["app_mode"] = MODE_EVAL; st.session_state["nav_sidebar_radio_mode"] = MODE_EVAL

                    st.rerun()



    # ==================== 子功能 4: 🤖 AI 智慧爭點深度剖析與二試 IRAC 精萃 ====================

        # ==================== 子功能 5: 📜 全國行政法規命令與部會要點 (10,452部法規庫) ====================

    elif m5_active_tab == M5_SUB_ADMIN_ORDERS or m5_active_tab == m5_sub_modes[4]:

        st.subheader("📜 全國行政法規命令與部會要點庫")

        st.caption("完整收錄全國各中央部會 **10,452 部行政命令、法規命令、作業要點、審查標準、施行細則與注意事項**（ChOrder.json）。直接在命令下方對接授權母法、條文全文與司法裁判引述！")



        col_ao1, col_ao2, col_ao3 = st.columns([1.5, 3, 1])

        with col_ao1:

            ao_ministries = ["全部機關", "經濟部", "金融監督管理委員會", "勞動部", "交通部", "財政部", "內政部", "衛生福利部", "法務部", "數位發展部", "公平交易委員會"]

            sel_ao_min = st.selectbox("主管部會篩選：", ao_ministries, index=0, key="sel_ao_min_widget")

        with col_ao2:

            ao_kw = st.text_input(

                "檢索法規命令名稱、關鍵字或授權母法：",

                placeholder="例如：董事會議事辦法、道路交通安全規則、勞工請假規則、消保、專利...",

                key="ao_kw_search_input"

            )

        with col_ao3:

            st.write("")

            st.write("")

            btn_ao_search = st.button("🔍 查找法規命令", type="primary", width="stretch", key="btn_exec_ao_search")



        if btn_ao_search or (ao_kw.strip() and st.session_state.get("_ao_last_query_sig") != (ao_kw.strip(), sel_ao_min)):

            filter_cat = "" if sel_ao_min == "全部機關" else sel_ao_min

            with st.spinner("正在行政法規命令庫中檢索..."):

                try:

                    cre_engine = get_cross_reference_engine()

                    _ao_fetched = cre_engine.search_administrative_orders(

                        query=ao_kw.strip() or "準則",

                        category=filter_cat,

                        limit=20

                    )

                    st.session_state["ao_last_results"] = _ao_fetched

                    st.session_state["_ao_last_query_sig"] = (ao_kw.strip(), sel_ao_min)

                except Exception as aoe:

                    st.error(f"行政法規檢索失敗: {aoe}")

                    st.session_state["ao_last_results"] = []

        if "ao_last_results" in st.session_state:

            ao_results = st.session_state["ao_last_results"]



            st.divider()

            st.markdown(f"#### 📋 命中法規命令與作業要點清單（共 `{len(ao_results)}` 部）")

            if not ao_results:

                st.info("查無符合之行政法規命令，請嘗試換用其他關鍵字。")

            else:

                for ao_i, ao in enumerate(ao_results):

                    with st.expander(f"📜 《{ao['name']}》 ｜ 主管機關：`{ao['category']}` ｜ 條文數：{ao['articles_count']} 條", expanded=(ao_i == 0)):

                        st.markdown(f"**法規性質：** `{ao['level']}` ｜ **最新修正日期：** `{ao['date']}`")

                        if ao.get('url'):

                            st.link_button("🌐 全國法規資料庫官方條文正本", ao['url'])

                        full_order = _cached_get_order_details(ao['name'])

                        if full_order and full_order.get("LawArticles"):

                            all_ord_arts = full_order["LawArticles"]
                            st.markdown(f"##### 📑 《{ao['name']}》條文內容（共 {len(all_ord_arts)} 條）：")
                            ord_kw = st.text_input("篩選命令條號或關鍵字：", key=f"ord_kw_{ao_i}", placeholder="輸入條號或關鍵字...")
                            if ord_kw.strip():
                                filtered_ord_arts = [
                                    a for a in all_ord_arts
                                    if ord_kw.strip() in (a.get("ArticleNo", "") + a.get("ArticleContent", ""))
                                ]
                            else:
                                filtered_ord_arts = all_ord_arts
                            page_sz = 25
                            total_pgs = max(1, (len(filtered_ord_arts) + page_sz - 1) // page_sz)
                            if f"ord_pg_{ao_i}" in st.session_state and int(st.session_state[f"ord_pg_{ao_i}"] or 1) > total_pgs:
                                st.session_state[f"ord_pg_{ao_i}"] = 1
                            cur_pg = st.number_input("頁碼：", min_value=1, max_value=total_pgs, value=1, step=1, key=f"ord_pg_{ao_i}") if total_pgs > 1 else 1
                            start_i = (int(cur_pg) - 1) * page_sz
                            with st.container(height=300):

                                for a_item in filtered_ord_arts[start_i:start_i + page_sz]:

                                    st.markdown(f"**{a_item.get('ArticleNo')}**")

                                    st.caption(a_item.get("ArticleContent", ""))

                                    st.markdown("---")



    elif m5_active_tab == M5_SUB_ISSUES or m5_active_tab == m5_sub_modes[5]:

        st.subheader("🤖 核心法學爭點剖析與實務判解歸納")

        st.caption("引領司律考生直通二試高分！結合本機權威判解庫與 Gemini 法學推論模型，自動輸出【法條構成要件】、【爭點所在】、【憲法法庭/大法庭/判例實務見解】、【學說肯否二說】及【俐落開標涵攝 IRAC 示範】。")



        # 考科選擇與模式

        col_q_domain, col_q_sub, col_q_mode = st.columns([1.1, 1.8, 1.4])

        with col_q_domain:

            q_domain = st.selectbox(

                "選擇考科學門大類：",

                list(LAW_DOMAIN_TAXONOMY.keys()),

                key="ai_query_domain"

            )

        with col_q_sub:

            domain_subjects = LAW_DOMAIN_TAXONOMY.get(q_domain, LAW_DOMAIN_TAXONOMY["🌟 全部學門 (跨領域綜合檢索與全考科自選)"])

            q_subject = st.selectbox(

                "選擇專屬考科範疇：",

                domain_subjects,

                key="ai_query_subject"

            )

        with col_q_mode:

            q_search_type = st.radio(

                "檢索類型：",

                ["🔍 爭點關鍵字 / 裁判字號", "📜 案件事實法律關係深度剖析"],

                horizontal=True,

                key="ai_query_mode"

            )



        # 雙層法學考點快選系統（選單一：體系章節分類 ➔ 選單二：大量預寫具體法學爭點庫）

        col_topic_c1, col_topic_c2 = st.columns([1.1, 2.2])

        with col_topic_c1:

            taxonomy_chapters = get_taxonomy_chapters_for_subject(q_subject)

            cur_ch_key = f"sel_issue_chapter_{q_subject}"

            sel_chapter = st.selectbox(

                f"1. 📚 爭點體系分類 / 章節專題：",

                taxonomy_chapters,

                key=cur_ch_key

            )



        with col_topic_c2:

            curated_issues_map = get_curated_issues_by_chapter(sel_chapter, q_subject)

            issue_title_list = list(curated_issues_map.keys())

            total_issue_cnt = len(issue_title_list)

            issue_options = [f"-- 💡 從預寫爭點庫快選（共 {total_issue_cnt} 則精選考點，點選自動帶入） --"] + issue_title_list

            cur_issue_key = f"sel_issue_item_{q_subject}_{sel_chapter}"

            sel_preset_issue = st.selectbox(

                f"2. 🎯 預先寫好之具體核心爭點庫（依【{sel_chapter.split('・')[0].replace('🌟', '').strip()[:8]}】）：",

                issue_options,

                key=cur_issue_key

            )



        if sel_preset_issue and not sel_preset_issue.startswith("-- 💡"):

            issue_info = curated_issues_map.get(sel_preset_issue, {})

            issue_query = issue_info.get("query", sel_preset_issue)

            issue_precedent = issue_info.get("precedent", "")

            issue_statute = issue_info.get("statute", "")

            issue_summary = issue_info.get("summary", "")



            st.session_state["ai_query_input_text"] = issue_query
            if st.session_state.get("_prev_sel_preset_issue") != sel_preset_issue:
                st.session_state["_prev_sel_preset_issue"] = sel_preset_issue
                set_pending_widget_value("ai_query_text_area", issue_query)

            st.caption(f"📌 **已載入考點**：`{sel_preset_issue}` ｜ 🏛️ **權威指標**：`{issue_precedent or issue_statute}`")

            if issue_summary:

                with st.expander("💡 查看此預寫爭點之法理核心要點與二試作答指引：", expanded=False):

                    st.info(f"**【爭點爭端】**：{sel_preset_issue}\n\n**【核心法理】**：{issue_summary}\n\n**【權威裁判】**：{issue_precedent}\n\n**【關聯法條】**：{issue_statute}")







        sync_pending_widget_keys(["ai_query_text_area"])
        if "ai_query_text_area" not in st.session_state:
            st.session_state["ai_query_text_area"] = st.session_state.get("ai_query_input_text", "")

        query_text = st.text_area(

            "請輸入欲查詢之爭點問題、裁判字號、法條或案件事實（支援布林精密運算與自然語言長句）：",

            height=100,

            placeholder="例如：(借名登記 ＋ 委任) ＆ (106年第3次民庭決議 － 善意受讓)、民法184純經濟損失、106亡40、111憲判16...",

            key="ai_query_text_area"

        )



        col_btn_search, col_btn_clear = st.columns([3, 1])

        with col_btn_search:

            btn_do_query = st.button("🚀 啟動 AI 爭點深度剖析與 IRAC 示範", type="primary", width="stretch", key="btn_do_ai_irac_query")

        with col_btn_clear:

            if st.button("✖️ 清除爭點條件", width="stretch", key="btn_clear_ai_query"):

                st.session_state["ai_query_input_text"] = ""
                set_pending_widget_value("ai_query_text_area", "")

                st.session_state.pop("ai_query_result", None)

                st.rerun()



        auto_exec_ai = st.session_state.pop("ai_query_auto_exec", False)

        if btn_do_query or auto_exec_ai:

            target_q = query_text.strip()

            if not target_q:

                st.warning("請先輸入欲查詢之爭點、判決字號或關鍵字！")

            else:

                with st.spinner("AI 司法典試顧問正在跨庫比對本機 權威裁判並提煉 IRAC 深度法理報告..."):

                    try:

                        engine = LegalIssueQueryEngine()

                        res = engine.query_legal_issue(query=target_q, subject=q_subject)

                        st.session_state["ai_query_result"] = res

                        st.session_state["ai_query_input_text"] = target_q

                    except Exception as qe:

                        st.error(f"爭點剖析失敗: {qe}")



        if "ai_query_result" in st.session_state:

            res = st.session_state["ai_query_result"]

            matched_cases = res.get("matched_local_precedents", [])

            ext_urls = res.get("external_search_urls", {})



            st.divider()

            st.subheader(f"📚 【{res.get('query', '')}】AI 深度爭點剖析報告")



            # 外部直連

            if ext_urls:

                with st.expander("🌐 外部權威資料庫直通", expanded=False):

                    e_col1, e_col2, e_col3 = st.columns(3)

                    url_items = list(ext_urls.items())

                    with e_col1:

                        for lbl, lnk in url_items[:3]:

                            st.link_button(lbl, lnk, width="stretch")

                    with e_col2:

                        for lbl, lnk in url_items[3:6]:

                            st.link_button(lbl, lnk, width="stretch")

                    with e_col3:

                        for lbl, lnk in url_items[6:]:

                            st.link_button(lbl, lnk, width="stretch")



            # 本地裁判

            if matched_cases:

                st.markdown(f"#### 🏛️ 本機命中之權威司法裁判 ({len(matched_cases)} 筆)")

                for m_idx, mc in enumerate(matched_cases):

                    c_id = mc.get("case_id", "")

                    lvl = mc.get("level", "")

                    tit = mc.get("title", "")

                    holding = mc.get("holding", "")



                    with st.expander(f"⚖️ 【{lvl}】`{c_id}` ｜ {tit}", expanded=(m_idx == 0)):

                        st.info(f"**核心主文 / 判決要旨：**\n{holding}")

                        if mc.get("scholarly_views"):

                            st.caption(f"📚 **學說實務對比：** {mc.get('scholarly_views')}")



                        btn_c0, btn_c1, btn_c2 = st.columns([1.5, 1.4, 1.4])

                        with btn_c0:

                            if st.button(f"🌿 審級更迭脈絡", key=f"btn_irac_hist_{m_idx}", width="stretch"):

                                navigate_to(
                                    MODE_SEARCH,
                                    sub_mode=M5_SUB_APPEAL_CHAIN,
                                    pending_widgets={"inp_history_case_id": c_id},
                                    extra_state={"target_history_case_id": c_id},
                                )

                        with btn_c1:

                            if st.button(f"⚡ AI 判解精鍊", key=f"btn_irac_sum_{m_idx}", width="stretch"):

                                navigate_to(
                                    MODE_SUMMARIZER,
                                    extra_state={
                                        "sum_citation_search": c_id,
                                        "citation_rev": st.session_state.get("citation_rev", 0) + 1,
                                    },
                                )

                        with btn_c2:

                            if st.button(f"🔄 案例橫向比對", key=f"btn_irac_cmp_{m_idx}", width="stretch"):

                                navigate_to(
                                    MODE_SEARCH,
                                    sub_mode=M5_SUB_DISTINGUISHING,
                                    pending_widgets={"inp_cmp_case_a": c_id},
                                    extra_state={"target_compare_case_a": c_id},
                                )



            # IRAC 報告內容

            st.markdown("#### 🤖 深度法理爭點剖析與高分示範報告")

            st.markdown(res.get("markdown_result", ""))



            st.divider()

            st.subheader("🔗 跨模組一鍵聯動：將此爭點解析轉化為實戰訓練")

            act_col1, act_col2 = st.columns(2)

            with act_col1:

                if st.button("📝 【一鍵帶入試卷評分】作為評分標準與參考答案", width="stretch", type="primary", key="btn_imp_eval_m5"):

                    st.session_state["question_text_content"] = f"【爭點研析題目】：\n{res.get('query', '')}"

                    st.session_state["rubric_text_content"] = res.get("markdown_result", "")

                    st.session_state["imported_from_bank_label"] = f"AI 爭點速查標準【{res.get('query', '')[:20]}...】"

                    st.session_state["app_mode"] = MODE_EVAL; st.session_state["nav_sidebar_radio_mode"] = MODE_EVAL

                    st.rerun()

            with act_col2:

                if st.button("📖 【一鍵帶入高分擬答生成】針對此爭點撰寫申論答題", width="stretch", key="btn_imp_ans_m5"):

                    _q_m5 = res.get("query", "")
                    navigate_to(
                        MODE_ANS,
                        pending_widgets={"m4_text_area_input": _q_m5},
                        extra_state={"m4_target_question": _q_m5},
                    )



    # ==================== 子功能 5: 🔄 案例橫向比對與實務分歧研析 ====================

    elif m5_active_tab == M5_SUB_DISTINGUISHING or m5_active_tab == m5_sub_modes[6]:

        st.subheader("🔄 裁判見解橫向比對與爭議分歧分析")

        st.caption("支援【輸入爭點・找出所有判決採何說】與【兩大裁判橫向精確對比】：深度解構實務學說頻譜（甲說、乙說、折衷說）、所有裁判採何說歸納清單、事實區別關鍵 (Case Distinguishing)、歷審見解變遷與司律二試作答進階心法！")



        distinguish_tab1, distinguish_tab2 = st.tabs([

            "🎯 依爭點歸納「所有判決採何說」矩陣 (Doctrine Spectrum by Issue)",

            "⚖️ 指定兩大裁判橫向精確比對 (Case A vs Case B Distinguishing)"

        ])



        # ----------------- 分頁 1: 輸入爭點・找出所有判決採何說 -----------------

        with distinguish_tab1:

            st.markdown("#### 🎯 輸入爭點・找出所有判決採何說 (實務各說頻譜與裁判歸納)")

            st.caption("輸入具體爭點，AI 將深入檢索本機裁判庫、大法庭裁定、歷審脈絡鏈與行政函釋，自動歸納【甲說、乙說、折衷說】各說核心論理，並精確梳理【哪些具體判決採何說】與【現行終局定錨見解】！")



            # 快捷熱門重大爭點晶片

            st.markdown("##### 📌 熱門重大法律爭點一鍵快捷體驗：")

            d_c1, d_c2, d_c3 = st.columns(3)

            with d_c1:

                if st.button("🏛️ 借名登記出名人未經同意處分不動產之效力\n(有權處分說 vs 無權處分說)", width="stretch", key="chip_issue_1"):

                    _t1 = "不動產借名登記出名人未經借名人同意擅自處分不動產之效力"
                    st.session_state["distinguish_issue_topic"] = _t1
                    set_pending_widget_value("txt_input_issue_doctrine_topic", _t1)

                    st.session_state.pop("issue_doctrine_analysis_res", None)

                    st.rerun()

                if st.button("⚖️ 販賣毒品罪既遂與未遂之認定標準\n(交付毒品說 vs 買賣合意說)", width="stretch", key="chip_issue_2"):

                    _t2 = "販賣毒品罪之既遂與未遂認定標準（交付毒品移轉所有權說 vs 買賣契約合意說）"
                    st.session_state["distinguish_issue_topic"] = _t2
                    set_pending_widget_value("txt_input_issue_doctrine_topic", _t2)

                    st.session_state.pop("issue_doctrine_analysis_res", None)

                    st.rerun()

            with d_c2:

                if st.button("📑 保險法第64條2年除斥期間經過後得否依民法第92條撤銷\n(特別法排他說 vs 競合說)", width="stretch", key="chip_issue_3"):

                    _t3 = "要保人詐欺未據實說明時，保險人於保險法2年除斥期間經過後，得否依民法第92條撤銷契約"
                    st.session_state["distinguish_issue_topic"] = _t3
                    set_pending_widget_value("txt_input_issue_doctrine_topic", _t3)

                    st.session_state.pop("issue_doctrine_analysis_res", None)

                    st.rerun()

                if st.button("💰 純粹經濟上損失是否為民法第184條第1項前段保護客體\n(權利侵害說 vs 法益擴張說)", width="stretch", key="chip_issue_4"):

                    _t4 = "純粹經濟上損失是否為民法第184條第1項前段之保護客體"
                    st.session_state["distinguish_issue_topic"] = _t4
                    set_pending_widget_value("txt_input_issue_doctrine_topic", _t4)

                    st.session_state.pop("issue_doctrine_analysis_res", None)

                    st.rerun()

            with d_c3:

                if st.button("📜 警察對肇事者強制抽血/採尿檢測合憲性與正當程序\n(違憲/法官保留說 vs 合憲說)", width="stretch", key="chip_issue_5"):

                    _t5 = "司法警察強制抽血或強制採尿取證之合憲性與正當法律程序（法官保留原則）"
                    st.session_state["distinguish_issue_topic"] = _t5
                    set_pending_widget_value("txt_input_issue_doctrine_topic", _t5)

                    st.session_state.pop("issue_doctrine_analysis_res", None)

                    st.rerun()

                if st.button("🏢 公司法第185條讓與主要部分營業或財產之審查標準\n(質與量雙重標準說 vs 純量化說)", width="stretch", key="chip_issue_6"):

                    _t6 = "公司法第185條讓與主要部分營業或財產之實質影響審查基準（質與量雙重標準說）"
                    st.session_state["distinguish_issue_topic"] = _t6
                    set_pending_widget_value("txt_input_issue_doctrine_topic", _t6)

                    st.session_state.pop("issue_doctrine_analysis_res", None)

                    st.rerun()



            st.write("")



            cur_issue_topic = st.session_state.get("distinguish_issue_topic", "")

            col_iq1, col_iq2 = st.columns([3, 1])

            with col_iq1:

                sync_pending_widget_keys(["txt_input_issue_doctrine_topic"])
                if "txt_input_issue_doctrine_topic" not in st.session_state:
                    st.session_state["txt_input_issue_doctrine_topic"] = cur_issue_topic

                inp_issue_topic = st.text_input(

                    "請輸入欲研析之法律爭點（例如：借名登記出名人未經同意處分標的物之效力、保險法64條除斥期間...）：",

                    placeholder="輸入具體法律爭點，系統將自動歸納各說並找出所有判決採何說...",

                    key="txt_input_issue_doctrine_topic"

                )

                if inp_issue_topic != cur_issue_topic:

                    st.session_state["distinguish_issue_topic"] = inp_issue_topic

            with col_iq2:

                inp_issue_sub = st.selectbox(

                    "所屬考科領域（選填）：",

                    ["民事法 (民總/債/物/身分)", "刑事法 (刑總/刑分/刑訴)", "公法 (憲法/行政法)", "商事法 (公司/證交/保險)", "智慧財產權法", "跨領域綜合實務"],

                    key="sel_issue_doctrine_sub"

                )



            with st.expander("📝 自訂補充事實脈絡或案情背景（選填）", expanded=False):

                inp_custom_issue_ctx = st.text_area(

                    "爭點背景、兩造爭議情境或特定法規補充：",

                    height=100,

                    placeholder="可在此補充具體案例事實（如：善意受讓、已登記但未交付、逾期二年等）...",

                    key="txt_custom_issue_ctx"

                )



            col_btn_doc1, col_btn_doc2 = st.columns([3, 1])

            with col_btn_doc1:

                btn_run_issue_doctrines = st.button("🚀 檢索並歸納所有判決採何說", type="primary", width="stretch", key="btn_exec_issue_doctrines")

            with col_btn_doc2:

                if st.button("✖️ 清除爭點分析結果", width="stretch", key="btn_clr_issue_doctrines"):

                    st.session_state.pop("issue_doctrine_analysis_res", None)

                    st.session_state["distinguish_issue_topic"] = ""
                    set_pending_widget_value("txt_input_issue_doctrine_topic", "")

                    st.rerun()



            if btn_run_issue_doctrines:

                if not inp_issue_topic.strip():

                    st.warning("請先輸入欲研析之法律爭點！")

                else:

                    with st.spinner(f"命題助手正在檢索本機裁判庫與大法庭裁定，歸納各說論理與【所有判決採何說】..."):

                        try:

                            engine = LegalIssueQueryEngine()

                            doc_res = engine.analyze_doctrines_by_issue(

                                issue_topic=inp_issue_topic.strip(),

                                subject=inp_issue_sub,

                                custom_context=inp_custom_issue_ctx

                            )

                            st.session_state["issue_doctrine_analysis_res"] = doc_res

                            st.session_state["distinguish_issue_topic"] = inp_issue_topic.strip()

                        except Exception as de:

                            st.error(f"爭點各說判決歸納失敗: {de}")



            if "issue_doctrine_analysis_res" in st.session_state:

                d_res = st.session_state["issue_doctrine_analysis_res"]

                d_md = d_res.get("markdown_result", "")

                d_top = d_res.get("issue_topic", "")



                st.divider()

                st.subheader(f"📊 【{d_top}】爭點各說頻譜與裁判採何說歸納報告")



                # 外部查詢直連

                st.caption("🌐 全國權威司法資料庫爭點直查：")

                ext_u = d_res.get("search_urls", {})

                if ext_u:

                    d_cols = st.columns(min(len(ext_u), 3))

                    for idx, (label, link) in enumerate(list(ext_u.items())[:3]):

                        with d_cols[idx]:

                            st.link_button(label, link, width="stretch")



                st.markdown(d_md)



                st.divider()

                st.markdown("##### 🔗 爭點各說成果轉化與實戰演練：")

                dr_c1, dr_c2, dr_c3 = st.columns(3)

                clean_d_top = re.sub(r'[^0-9a-zA-Z\u4e00-\u9fa5]', '_', d_top)[:15]

                with dr_c1:

                    st.download_button(

                        label="💾 下載爭點各說判決歸納報告 (.md)",

                        data=d_md,

                        file_name=f"爭點各說判決歸納_{clean_d_top}.md",

                        mime="text/markdown",

                        width="stretch"

                    )

                with dr_c2:

                    if st.button("📝 帶入試卷評分作為標準答案與評分標竿", width="stretch", key="btn_pass_doc_to_eval"):

                        st.session_state["question_text_content"] = f"【二試爭點各說申論題目】：\n請就【{d_top}】深入剖析實務各說見解（甲說、乙說、折衷說），列舉採各說之指標判決論據，並評述最高司法機關之終局定錨立場與事實涵攝。"

                        st.session_state["rubric_text_content"] = d_md

                        st.session_state["imported_from_bank_label"] = f"爭點各說判決標準【{d_top[:15]}】"

                        st.session_state["app_mode"] = MODE_EVAL; st.session_state["nav_sidebar_radio_mode"] = MODE_EVAL

                        st.rerun()

                with dr_c3:

                    if st.button("📖 帶入高分擬答生成 (依 IRAC 鋪陳各說與定錨)", width="stretch", key="btn_pass_doc_to_ans"):

                        m4_q_text = f"請針對【{d_top}】之爭議事實與法律爭執，依 IRAC 架構撰寫標準高分擬答，務必完整並列各說並涵攝最高法院定錨見解。"

                        navigate_to(
                            MODE_ANS,
                            pending_widgets={"m4_text_area_input": m4_q_text},
                            extra_state={"m4_target_question": m4_q_text},
                        )



        # ----------------- 分頁 2: 指定兩大裁判橫向精確比對 -----------------

        with distinguish_tab2:

            st.markdown("#### ⚖️ 指定兩大裁判橫向精確比對 (Case A vs Case B Distinguishing)")

            st.caption("深度對比兩則裁判或大法庭裁定之【事實情境異同】、【當事人主張】、【法院心證核心對比】、【法律見解分歧 (肯否兩說)】及【司律二試案例區別作答心法】。")

            all_precedents_tags = ["-- 📚 從本機權威庫中挑選裁判 --"] + get_all_precedent_options()



            c_a_val = st.session_state.get("target_compare_case_a", "最高法院 108 年度台抗大字第 897 號民事大法庭裁定")

            c_b_val = st.session_state.get("target_compare_case_b", "最高法院 96 年度台上字第 2851 號判決")

            c_top_val = st.session_state.get("target_compare_topic", "保險法第 64 條除斥期間與民法第 92 條撤銷權競合")

            sync_pending_widget_keys(["inp_cmp_case_a", "inp_cmp_case_b"])
            if "inp_cmp_case_a" not in st.session_state:
                st.session_state["inp_cmp_case_a"] = c_a_val
            if "inp_cmp_case_b" not in st.session_state:
                st.session_state["inp_cmp_case_b"] = c_b_val

            col_a_box, col_b_box = st.columns(2)

            with col_a_box:

                st.markdown("#### 🏛️ 【基準裁判 A】")

                def_idx_a = 0

                for idx_a, tag in enumerate(all_precedents_tags):

                    if c_a_val and c_a_val in tag:

                        def_idx_a = idx_a

                        break

                sel_tag_a = st.selectbox("從庫中選取裁判 A：", all_precedents_tags, index=def_idx_a, key="sel_cmp_tag_a")

                if sel_tag_a and sel_tag_a != "-- 📚 從本機權威庫中挑選裁判 --":

                    c_a_val = sel_tag_a.split(" ｜ ")[0].strip()
                    if st.session_state.get("_prev_sel_tag_a") != sel_tag_a:
                        st.session_state["_prev_sel_tag_a"] = sel_tag_a
                        st.session_state["inp_cmp_case_a"] = c_a_val

                inp_case_a = st.text_input("裁判 A 案號/字號：", key="inp_cmp_case_a")



            with col_b_box:

                st.markdown("#### 🏛️ 【比對裁判 B】")

                def_idx_b = 0

                for idx_b, tag in enumerate(all_precedents_tags):

                    if c_b_val and c_b_val in tag:

                        def_idx_b = idx_b

                        break

                sel_tag_b = st.selectbox("從庫中選取裁判 B：", all_precedents_tags, index=def_idx_b, key="sel_cmp_tag_b")

                if sel_tag_b and sel_tag_b != "-- 📚 從本機權威庫中挑選裁判 --":

                    c_b_val = sel_tag_b.split(" ｜ ")[0].strip()
                    if st.session_state.get("_prev_sel_tag_b") != sel_tag_b:
                        st.session_state["_prev_sel_tag_b"] = sel_tag_b
                        st.session_state["inp_cmp_case_b"] = c_b_val

                inp_case_b = st.text_input("裁判 B 案號/字號：", key="inp_cmp_case_b")



            inp_cmp_topic = st.text_input("核心比對爭點主題（選填）：", value=c_top_val, placeholder="例如：借名登記出名人處分權限、過失傷害注意義務標準...", key="inp_cmp_topic")



            with st.expander("📝 自訂補充兩案裁判內容或事實節錄（選填）", expanded=False):

                t_col1, t_col2 = st.columns(2)

                with t_col1:

                    custom_text_a = st.text_area("裁判 A 內容節錄：", height=100, key="custom_text_a")

                with t_col2:

                    custom_text_b = st.text_area("裁判 B 內容節錄：", height=100, key="custom_text_b")



            col_b_cmp, col_b_cclr = st.columns([3, 1])

            with col_b_cmp:

                btn_start_cmp = st.button("🚀 啟動 AI 裁判橫向比對與分歧研析", type="primary", width="stretch", key="btn_exec_case_cmp")

            with col_b_cclr:

                if st.button("✖️ 清除比對結果", width="stretch", key="btn_clr_case_cmp"):

                    st.session_state.pop("case_comparison_result", None)

                    st.rerun()



            if btn_start_cmp:

                if not inp_case_a.strip() or not inp_case_b.strip():

                    st.warning("請同時提供【裁判 A】與【裁判 B】之案號！")

                else:

                    with st.spinner(f"AI 司法典試顧問正在進行【{inp_case_a}】vs【{inp_case_b}】全方位事實區別與法理分歧研析..."):

                        try:

                            engine = LegalIssueQueryEngine()

                            cmp_res = engine.compare_precedents(

                                case_a=inp_case_a.strip(),

                                case_b=inp_case_b.strip(),

                                text_a=custom_text_a,

                                text_b=custom_text_b,

                                topic=inp_cmp_topic.strip()

                            )

                            st.session_state["case_comparison_result"] = cmp_res

                            st.session_state["target_compare_case_a"] = inp_case_a.strip()

                            st.session_state["target_compare_case_b"] = inp_case_b.strip()

                            st.session_state["target_compare_topic"] = inp_cmp_topic.strip()

                        except Exception as ce:

                            st.error(f"比對分析失敗: {ce}")



            if "case_comparison_result" in st.session_state:

                c_res = st.session_state["case_comparison_result"]

                c_md = c_res.get("markdown_result", "")

                ca_id = c_res.get("case_a", "")

                cb_id = c_res.get("case_b", "")



                st.divider()

                st.subheader(f"⚖️ 【{ca_id}】 vs 【{cb_id}】AI 裁判橫向比對研析報告")



                cb_col1, cb_col2 = st.columns(2)

                with cb_col1:

                    st.link_button(f"🏛️ 司法院裁判書直查【{ca_id}】", "https://judgment.judicial.gov.tw/FJUD/default.aspx", width="stretch")

                with cb_col2:

                    st.link_button(f"🏛️ 司法院裁判書直查【{cb_id}】", "https://judgment.judicial.gov.tw/FJUD/default.aspx", width="stretch")



                st.markdown(c_md)



                st.divider()

                st.markdown("##### 🔗 比對報告應用與後續演練：")

                clean_ca_id = re.sub(r'[^0-9a-zA-Z\u4e00-\u9fa5]', '_', ca_id)

                clean_cb_id = re.sub(r'[^0-9a-zA-Z\u4e00-\u9fa5]', '_', cb_id)

                cc_col1, cc_col2 = st.columns(2)

                with cc_col1:

                    st.download_button(

                        label="💾 下載兩大案例橫向比對報告 (.md)",

                        data=c_md,

                        file_name=f"案例橫向比對_{clean_ca_id}_vs_{clean_cb_id}.md",

                        mime="text/markdown",

                        width="stretch"

                    )

                with cc_col2:

                    if st.button("📝 帶入試卷評分作為進階對比評分標準", width="stretch", key="btn_pass_cmp_to_eval"):

                        st.session_state["question_text_content"] = f"【二試進階實例案例區別題目】：\n請就【{ca_id}】與【{cb_id}】所涉及之案件事實與法律見解分歧，深入剖析其法律爭點、各說立論與事實區別標準。"

                        st.session_state["rubric_text_content"] = c_md

                        st.session_state["imported_from_bank_label"] = f"案例橫向比對標準【{ca_id[:15]} vs {cb_id[:15]}】"

                        st.session_state["app_mode"] = MODE_EVAL; st.session_state["nav_sidebar_radio_mode"] = MODE_EVAL

                        st.rerun()





# ----------------- 模式 6: 法律問答 -----------------

elif app_mode == MODE_QA or any(k in app_mode for k in ["問答", "法律問題", "法律諮詢", "智慧問答", "生活法律", "一般法律", "全能法律", "專屬法學"]):

    st.markdown("""<div style="text-align: center; margin-top: 5px; margin-bottom: 20px;">
<h1 style="font-size: 2.2rem; margin-bottom: 6px;">🔍 司律與實務法學萬能檢索樞紐</h1>
<p style="color: #555; font-size: 1.05rem; margin-bottom: 0;">專為本專案特化之全能法學檢索系統：單一搜尋欄支援法條定位（這情況適用哪一條？）、爭點論辯、例題金錢精算或生活法律爭議</p>
</div>""", unsafe_allow_html=True)



    # 1. 專屬特化單一整體搜尋欄
    sync_pending_widget_keys(["txt_unified_law_search"])
    if "txt_unified_law_search" not in st.session_state:
        st.session_state["txt_unified_law_search"] = st.session_state.get("current_qa_question_input", "")

    col_search_box, col_search_act = st.columns([4.2, 1.2])

    with col_search_box:

        user_question = st.text_area(

            "請輸入欲搜尋之法律問題、條文疑義、爭點或計算例題：",

            height=95,

            placeholder="🔍 例如：\n1. 把別人的油漆塗在自己車上是民法哪一條？所有權歸誰？\n2. 借名登記出名人擅自出賣不動產之效力？實務與學說見解為何？\n3. 車齡2年8個月車禍零件14萬工資6萬，依定率遞減法折舊應賠償多少？\n4. 房東藉故扣留2個月押金不退還，我該如何合法要回？",

            key="txt_unified_law_search",

            label_visibility="collapsed"

        )

    with col_search_act:

        btn_start_qa = st.button("🔍 啟動全能法學檢索", type="primary", width="stretch", key="btn_run_legal_qa")

        if st.button("✖️ 清除搜尋", width="stretch", key="btn_clear_legal_qa"):

            st.session_state.pop("current_qa_result", None)

            st.session_state.pop("current_qa_question_input", None)

            st.session_state.pop("qa_conversation_history", None)

            st.session_state.pop("qa_generated_notice", None)

            st.session_state.pop("qa_generated_mediation", None)
            set_pending_widget_value("txt_unified_law_search", "")

            st.rerun()



    # 快捷檢索意圖分類標籤 (預設全自動偵測，亦可手動快切)

    cur_qt = st.session_state.get("rad_qa_query_type", QUERY_TYPES[0])

    cur_qt_idx = QUERY_TYPES.index(cur_qt) if cur_qt in QUERY_TYPES else 0

    qa_query_type = st.radio(

        "檢索意圖標籤：",

        QUERY_TYPES,

        horizontal=True,

        index=cur_qt_idx,

        key="rad_qa_query_type",

        label_visibility="collapsed"

    )



    # 🌟 人性化體驗升級：生活與實務高頻情境一鍵帶入

    st.markdown("**💡 常見實務情境範例（點擊一鍵帶入問題）**：")

    c_q1, c_q2, c_q3, c_q4, c_q5 = st.columns(5)

    sample_scenarios = [

        ("車齡2年8個月自用小客車發生車禍，修復工資6萬元、零件費用14萬元，依定率遞減法折舊應賠償多少？", "🚘 車輛折舊試算"),

        ("房東於租約到期後藉故屋況瑕疵苛扣2個月押金不還，承租人該如何依租賃條例合法要回？請草擬存證信函。", "🏠 租賃押金自救"),

        ("借名登記出名人擅自出賣登記於其名下之不動產給第三人，其處分效力如何？最高法院 106 年度第 3 次民事庭會議決議見解為何？", "🏷️ 借名登記爭點"),

        ("把別人的油漆塗在自己汽車上，依民法添附規定所有權歸誰？何人應向何人為償金請求？", "🎨 動產添附歸屬"),

        ("雇主以業務緊縮為由預告解雇勞工，勞工工作滿3年6個月，法定資遣費及預告工資應如何計算？", "💼 資遣費精算")

    ]

    for q_col, (s_txt, s_lbl) in zip([c_q1, c_q2, c_q3, c_q4, c_q5], sample_scenarios):

        with q_col:

            if st.button(s_lbl, key=f"btn_hot_qa_{s_lbl}", width="stretch"):

                st.session_state["current_qa_question_input"] = s_txt

                set_pending_widget_value("txt_unified_law_search", s_txt)

                st.rerun()

    # 2. 原本那個功能也不錯可以保留 (保留在優雅收合的進階設定與專屬精算工具箱中)

    if st.toggle("⚙️ 展開進階設定與專用金錢精算工具箱 (領域自選・立場選擇・輸出規格・五大多功能試算機)", value=False, key="tgl_qa_adv_calc_box"):

        st.markdown("##### 🎯 諮詢立場與報告規格設定：")

        col_q1, col_q2, col_q3 = st.columns([1.5, 1.2, 1.3])

        with col_q1:

            qa_domain = st.selectbox(

                "法律範疇分類（可自選或交由系統自動辨識）：",

                LEGAL_CONSULTATION_DOMAINS,

                index=0,

                key="sel_qa_domain"

            )

        with col_q2:

            qa_standpoint = st.selectbox(

                "諮詢立場與評估角度：",

                USER_STANDPOINTS,

                index=0,

                key="sel_qa_standpoint"

            )

        with col_q3:

            qa_output_mode = st.selectbox(

                "諮詢報告架構模式：",

                OUTPUT_MODES,

                index=0,

                key="sel_qa_output_mode"

            )



        st.divider()

        st.markdown("##### 🧮 專用法律金錢精算機（純 Python 零誤差精算法定公式，亦可點擊帶入上方搜尋欄進行 AI 深度剖析）：")

        calc_tab1, calc_tab2, calc_tab3, calc_tab4, calc_tab5, calc_tab6, calc_tab7, calc_tab8 = st.tabs([

            "🚗 車損零件折舊",

            "🩹 人身侵權霍夫曼",

            "💼 勞退新制資遣費",

            "🏭 勞基職災補償抵充",

            "👨‍👩‍👧 夫妻剩餘財產",

            "📜 遺產應繼與特留分",

            "💰 法定遲延利息",

            "⚖️ 約定利率與違約金"

        ])



        with calc_tab1:

            st.caption("依行政院固定資產耐用年數表與最高法院77年度第九次民事庭會議決議：工資全額賠償不折舊，零件依法折舊，殘值底線不低於取得原價10%。")

            cv_c1, cv_c2, cv_c3 = st.columns(3)

            with cv_c1:

                calc_v_part = st.number_input("零件維修費 (元)：", min_value=0.0, value=120000.0, step=1000.0, key="num_c_v_part")

            with cv_c2:

                calc_v_labor = st.number_input("工資板烤費 (元)：", min_value=0.0, value=40000.0, step=1000.0, key="num_c_v_labor")

            with cv_c3:

                calc_v_type = st.selectbox("車輛種類與耐用年數：", [

                    "自用小客車 (耐用年數5年，年折舊率 0.369)",

                    "營業小客車/計程車 (耐用年數4年，年折舊率 0.438)",

                    "機車 (耐用年數3年，年折舊率 0.536)",

                    "貨車 (耐用年數4年，年折舊率 0.438)"

                ], key="sel_c_v_type")



            cv_c4, cv_c5, cv_c6 = st.columns(3)

            with cv_c4:

                calc_v_years = st.number_input("出廠車齡（滿幾年）：", min_value=0, max_value=30, value=2, key="num_c_v_years")

            with cv_c5:

                calc_v_months = st.number_input("畸零月數（幾個月）：", min_value=0, max_value=11, value=6, key="num_c_v_months")

            with cv_c6:

                calc_v_method = st.selectbox("折舊計算方式：", [

                    "定率遞減法 (每年折舊率計算，殘值底線 10%)",

                    "平均法 (直線法，每年平均折舊)"

                ], key="sel_c_v_method")



            calc_v_neg = st.slider("我方過失相抵比例 (%)：", min_value=0, max_value=100, value=0, key="sli_c_v_neg")

            

            btn_run_v, btn_pass_v = st.columns([1, 1])

            with btn_run_v:

                if st.button("🧮 立即精算車損折舊", width="stretch", key="btn_calc_vehicle_run"):

                    res_v = calculate_vehicle_depreciation(

                        part_cost=calc_v_part,

                        labor_cost=calc_v_labor,

                        age_years=int(calc_v_years),

                        age_months=int(calc_v_months),

                        vehicle_type=calc_v_type,

                        method=calc_v_method,

                        comparative_negligence_pct=calc_v_neg

                    )

                    st.session_state["calc_v_result"] = res_v

            with btn_pass_v:

                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_v_search"):

                    _q_v = f"車輛車損賠償精算案例：車輛種類為【{calc_v_type.split(' ')[0]}】，車齡【{calc_v_years} 年 {calc_v_months} 個月】，維修支出：更換新零件 NT${calc_v_part:,.0f} 元，工資 NT${calc_v_labor:,.0f} 元，我方過失責任比例為 {calc_v_neg}%。請依【{calc_v_method.split(' ')[0]}】折舊計算，拆解得請求之損害賠償總金額與法理要件。"
                    st.session_state["current_qa_question_input"] = _q_v
                    set_pending_widget_value("txt_unified_law_search", _q_v)

                    st.session_state["qa_auto_run_trigger"] = True

                    st.rerun()



            if "calc_v_result" in st.session_state:

                vr = st.session_state["calc_v_result"]

                m1, m2, m3, m4 = st.columns(4)

                m1.metric("零件折舊後殘值", f"NT${vr['part_final_value']:,.0f}")

                m2.metric("工資不折舊", f"NT${vr['labor_cost']:,.0f}")

                m3.metric("折舊前損害總額", f"NT${(vr['part_original'] + vr['labor_cost']):,.0f}")

                m4.metric("最終應獲賠金額", f"NT${vr['final_award']:,.0f}", delta=f"-NT${vr['part_depreciation_total']:,.0f} (折舊)")

                with st.expander("🔍 查看詳細計算步驟與法院折舊明細", expanded=True):

                    for step in vr["steps"]:

                        st.write(f"- {step}")

                    st.caption(f"**法律依據**：{vr['legal_basis']}")



        with calc_tab2:

            st.caption("依民法第 191-2、193、195 條、最高法院 94 年度台上字第 1543 號判決（親屬看護比照常情）及司法院標準單利霍夫曼係數（年息 5% 扣除中間利息）精算人身侵權賠償。")

            pi_c1, pi_c2, pi_c3 = st.columns(3)

            with pi_c1:

                c_pi_med = st.number_input("實支醫療/輔具費用 (元)：", min_value=0.0, value=65000.0, step=5000.0, key="num_c_pi_med")

            with pi_c2:

                c_pi_care_days = st.number_input("需專人全日看護日數 (天)：", min_value=0, max_value=3650, value=30, key="num_c_pi_care_days")

            with pi_c3:

                c_pi_daily_care = st.number_input("每日看護費行情 (元)：", min_value=0.0, value=2200.0, step=100.0, key="num_c_pi_daily_care")



            pi_c4, pi_c5, pi_c6 = st.columns(3)

            with pi_c4:

                c_pi_wage = st.number_input("被害人受害前平均月薪 (元)：", min_value=0.0, value=45000.0, step=1000.0, key="num_c_pi_wage")

            with pi_c5:

                c_pi_lost_m = st.number_input("醫療休養不能工作月數：", min_value=0.0, max_value=60.0, value=3.0, step=0.5, key="num_c_pi_lost_m")

            with pi_c6:

                c_pi_age = st.number_input("被害人案發年齡 (歲)：", min_value=1, max_value=99, value=35, key="num_c_pi_age")



            pi_c7, pi_c8, pi_c9 = st.columns(3)

            with pi_c7:

                c_pi_dis_lvl = st.selectbox("勞工保險失能等級 (減損比例)：", [

                    "0級：無永久失能 (0%)",

                    "1級：全殘 (100%)", "2級：全殘 (100%)", "3級：全殘 (100%)",

                    "4級：重度失能 (92.28%)", "5級：重度失能 (84.59%)", "6級：中重度 (76.90%)",

                    "7級：顯著障害 (69.21%)", "8級：中度障害 (61.52%)", "9級：輕中度 (53.83%)",

                    "10級：輕度障害 (46.14%)", "11級：輕微失能 (38.45%)", "12級：輕微失能 (30.76%)",

                    "13級：局部失能 (23.07%)", "14級：局部失能 (15.38%)", "15級：輕微局部 (7.69%)"

                ], index=7, key="sel_c_pi_dis_lvl")

            with pi_c8:

                c_pi_pain = st.number_input("精神慰撫金請求額 (元)：", min_value=0.0, value=300000.0, step=50000.0, key="num_c_pi_pain")

            with pi_c9:

                c_pi_ins = st.number_input("強制責任險已獲理賠 (元)：", min_value=0.0, value=50000.0, step=10000.0, key="num_c_pi_ins")



            c_pi_neg = st.slider("被害人與有過失責任比例 (%)：", min_value=0, max_value=100, value=0, key="sli_c_pi_neg")



            lvl_num = 0 if str(c_pi_dis_lvl).startswith("0級") else int(str(c_pi_dis_lvl).split("級")[0])



            btn_run_pi, btn_pass_pi = st.columns([1, 1])

            with btn_run_pi:

                if st.button("🧮 立即精算人身侵權霍夫曼賠償", width="stretch", key="btn_calc_pi_run"):

                    res_pi = calculate_personal_injury_damages(

                        medical_cost=c_pi_med,

                        care_days=int(c_pi_care_days),

                        daily_care_rate=c_pi_daily_care,

                        lost_work_months=c_pi_lost_m,

                        monthly_wage=c_pi_wage,

                        victim_age=int(c_pi_age),

                        retirement_age=65,

                        disability_level=lvl_num,

                        pain_suffering_amount=c_pi_pain,

                        comparative_negligence_pct=c_pi_neg,

                        insurance_paid=c_pi_ins

                    )

                    st.session_state["calc_pi_result"] = res_pi

            with btn_pass_pi:

                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_pi_search"):

                    _q_pi = f"人身傷害侵權賠償案例：被害人現年 {c_pi_age} 歲，受害前月薪 NT${c_pi_wage:,.0f}，支出醫療費 NT${c_pi_med:,.0f}，需專人看護 {c_pi_care_days} 日（每日行情 NT${c_pi_daily_care:,.0f}），醫療休養 {c_pi_lost_m} 個月，經醫院評定為【{c_pi_dis_lvl}】，請求精神慰撫金 NT${c_pi_pain:,.0f}。請依民法第191-2、193、195條與司法院霍夫曼扣除中間利息公式，試算賠償清單與實務勝算。"
                    st.session_state["current_qa_question_input"] = _q_pi
                    set_pending_widget_value("txt_unified_law_search", _q_pi)

                    st.session_state["qa_auto_run_trigger"] = True

                    st.rerun()



            if "calc_pi_result" in st.session_state:

                pir = st.session_state["calc_pi_result"]

                pim1, pim2, pim3, pim4 = st.columns(4)

                pim1.metric("勞損總額 (霍夫曼)", f"NT${pir['labor_loss_cost']:,.0f}", help=f"係數 {pir['hoffman_factor']:.4f}")

                pim2.metric("看護與休養損失", f"NT${(pir['care_cost'] + pir['lost_work_cost']):,.0f}")

                pim3.metric("過失相抵前總計", f"NT${pir['subtotal']:,.0f}")

                pim4.metric("最終應獲賠金額", f"NT${pir['final_award']:,.0f}", delta=f"過失扣減 {pir['comparative_negligence_pct']}%")

                with st.expander("🔍 查看詳細精算公式步驟與司法院依據", expanded=True):

                    for s in pir["steps"]:

                        st.write(f"- {s}")

                    st.caption(f"**法律依據**：{pir['legal_basis']}")



        with calc_tab3:

            st.caption("依勞工退休金條例第 12 條（勞退新制）每滿 1 年發給 0.5 個月平均工資，未滿 1 年以比例計，最高 6 個月為限；及勞動基準法第 16 條預告期間工資。")

            cs_c1, cs_c2 = st.columns(2)

            with cs_c1:

                calc_s_wage = st.number_input("月平均工資 (元)：", min_value=0.0, value=65000.0, step=1000.0, key="num_c_s_wage")

            with cs_c2:

                calc_s_notice = st.checkbox("雇主是否已依法給足預告期？（若未給足依法應給付預告工資）", value=False, key="chk_c_s_notice")

            cs_c3, cs_c4, cs_c5 = st.columns(3)

            with cs_c3:

                calc_s_years = st.number_input("工作年資（滿幾年）：", min_value=0, max_value=50, value=3, key="num_c_s_years")

            with cs_c4:

                calc_s_months = st.number_input("畸零月數：", min_value=0, max_value=11, value=7, key="num_c_s_months")

            with cs_c5:

                calc_s_days = st.number_input("畸零天數：", min_value=0, max_value=30, value=15, key="num_c_s_days")



            btn_run_s, btn_pass_s = st.columns([1, 1])

            with btn_run_s:

                if st.button("🧮 立即精算資遣費與預告工資", width="stretch", key="btn_calc_sev_run"):

                    res_s = calculate_severance_pay(

                        monthly_wage=calc_s_wage,

                        years=int(calc_s_years),

                        months=int(calc_s_months),

                        days=int(calc_s_days),

                        has_advance_notice=calc_s_notice

                    )

                    st.session_state["calc_s_result"] = res_s

            with btn_pass_s:

                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_s_search"):

                    _q_s = f"勞工資遣費與預告工資精算案例：勞工月平均工資 NT${calc_s_wage:,.0f} 元，總年資【{calc_s_years} 年 {calc_s_months} 個月 {calc_s_days} 天】，雇主無預警終止勞動契約（{'已給預告期' if calc_s_notice else '未給預告期'}）。請依勞工退休金條例第12條與勞基法第16、17條，精算勞工依法應得之資遣費、預告工資及救濟途徑。"
                    st.session_state["current_qa_question_input"] = _q_s
                    set_pending_widget_value("txt_unified_law_search", _q_s)

                    st.session_state["qa_auto_run_trigger"] = True

                    st.rerun()



            if "calc_s_result" in st.session_state:

                sr = st.session_state["calc_s_result"]

                sm1, sm2, sm3, sm4 = st.columns(4)

                sm1.metric("新制資遣基數", f"{sr['capped_factor']:.3f} 個月")

                sm2.metric("新制資遣費", f"NT${sr['severance_amount']:,.0f}")

                sm3.metric("預告期工資", f"NT${sr['notice_pay']:,.0f}", help=f"法定預告期 {sr['notice_days']} 日")

                sm4.metric("合計應給付總額", f"NT${sr['total_due']:,.0f}")

                st.caption(f"**年資計算**：{sr['tenure_str']} ｜ **法條依據**：{sr['legal_basis']}")



        with calc_tab4:

            st.caption("依勞動基準法第 59 條職業災害補償規定：雇主負無過失之醫療費用、原領工資補償、失能與死亡補償責任；並依第 59 條但書由勞保局職災保險給付全額抵充。")

            occ_c1, occ_c2, occ_c3 = st.columns(3)

            with occ_c1:

                c_occ_med = st.number_input("必需醫療支出補償 (元)：", min_value=0.0, value=30000.0, step=5000.0, key="num_c_occ_med")

            with occ_c2:

                c_occ_wage = st.number_input("勞工原領月工資 (元)：", min_value=0.0, value=48000.0, step=1000.0, key="num_c_occ_wage")

            with occ_c3:

                c_occ_incap_m = st.number_input("醫療中不能工作月數：", min_value=0.0, max_value=60.0, value=6.0, step=0.5, key="num_c_occ_incap_m")



            occ_c4, occ_c5, occ_c6 = st.columns(3)

            with occ_c4:

                c_occ_dis_days = st.number_input("勞保失能給付標準日數 (日)：", min_value=0, max_value=1200, value=440, help="例如失能第7級為440日、第1級為1200日", key="num_c_occ_dis_days")

            with occ_c5:

                c_occ_death = st.checkbox("是否為罹難不幸死亡？（喪葬5個月+死亡40個月）", value=False, key="chk_c_occ_death")

            with occ_c6:

                c_occ_ins = st.number_input("勞保局已給付職災保險金額 (元)：", min_value=0.0, value=300000.0, step=20000.0, key="num_c_occ_ins")



            btn_run_occ, btn_pass_occ = st.columns([1, 1])

            with btn_run_occ:

                if st.button("🧮 立即精算職災補償與雇主責任", width="stretch", key="btn_calc_occ_run"):

                    res_occ = calculate_occupational_accident_compensation(

                        medical_cost=c_occ_med,

                        incapacity_months=c_occ_incap_m,

                        monthly_wage=c_occ_wage,

                        disability_days=0 if c_occ_death else int(c_occ_dis_days),

                        is_death=c_occ_death,

                        labor_insurance_payout=c_occ_ins

                    )

                    st.session_state["calc_occ_result"] = res_occ

            with btn_pass_occ:

                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_occ_search"):

                    _occ_status_txt = "勞工不幸罹難死亡（請求喪葬費 5 個月及死亡補償 40 個月）" if c_occ_death else f"勞保失能給付標準 {c_occ_dis_days} 日"
                    _q_occ = f"勞基法第59條職業災害雇主補償責任案例：勞工原領月工資 NT${c_occ_wage:,.0f} 元，醫療不能工作 {c_occ_incap_m} 個月，醫療費 NT${c_occ_med:,.0f}，{_occ_status_txt}，勞保局已理賠 NT${c_occ_ins:,.0f}。請依勞基法第59條第1款至第4款及但書抵充規定，精算雇主實質尚須給付之差額與勞資權利義務。"
                    st.session_state["current_qa_question_input"] = _q_occ
                    set_pending_widget_value("txt_unified_law_search", _q_occ)

                    st.session_state["qa_auto_run_trigger"] = True

                    st.rerun()



            if "calc_occ_result" in st.session_state:

                occr = st.session_state["calc_occ_result"]

                ocm1, ocm2, ocm3, ocm4 = st.columns(4)

                ocm1.metric("原領工資補償", f"NT${occr['wage_compensation']:,.0f}")

                ocm2.metric("失能/死亡補償", f"NT${(occr['disability_compensation'] + occr['death_compensation']):,.0f}")

                ocm3.metric("法定補償總額", f"NT${occr['statutory_total']:,.0f}")

                ocm4.metric("雇主實質應給付", f"NT${occr['employer_payable']:,.0f}", delta=f"-NT${occr['labor_insurance_offset']:,.0f} (勞保抵充)")

                with st.expander("🔍 查看詳細計算步驟與勞動部法理", expanded=True):

                    for stp in occr["steps"]:

                        st.write(f"- {stp}")

                    st.caption(f"**法律依據**：{occr['legal_basis']}")



        with calc_tab5:

            st.caption("民法第 1030 條之 1 法定財產制剩餘財產分配：婚後現存財產扣除婚後負債，並扣除因繼承、無償取得之財產與慰撫金後，計算雙方差額並平均分配。")

            cm_col1, cm_col2 = st.columns(2)

            with cm_col1:

                st.markdown("**【夫 (先生) 財產與負債】**")

                calc_h_assets = st.number_input("夫婚後現存財產總額 (元)：", min_value=0.0, value=8000000.0, step=100000.0, key="num_c_h_a")

                calc_h_debts = st.number_input("夫婚後所負債務總額 (元)：", min_value=0.0, value=2000000.0, step=100000.0, key="num_c_h_d")

                calc_h_exempt = st.number_input("夫因繼承/無償贈與/慰撫金取得 (元)：", min_value=0.0, value=1000000.0, step=50000.0, key="num_c_h_e")

            with cm_col2:

                st.markdown("**【妻 (太太) 財產與負債】**")

                calc_w_assets = st.number_input("妻婚後現存財產總額 (元)：", min_value=0.0, value=3000000.0, step=100000.0, key="num_c_w_a")

                calc_w_debts = st.number_input("妻婚後所負債務總額 (元)：", min_value=0.0, value=500000.0, step=50000.0, key="num_c_w_d")

                calc_w_exempt = st.number_input("妻因繼承/無償贈與/慰撫金取得 (元)：", min_value=0.0, value=0.0, step=50000.0, key="num_c_w_e")



            btn_run_m, btn_pass_m = st.columns([1, 1])

            with btn_run_m:

                if st.button("🧮 立即精算剩餘財產分配額", width="stretch", key="btn_calc_mar_run"):

                    res_m = calculate_marital_property_division(

                        husband_assets=calc_h_assets,

                        husband_debts=calc_h_debts,

                        husband_exempt=calc_h_exempt,

                        wife_assets=calc_w_assets,

                        wife_debts=calc_w_debts,

                        wife_exempt=calc_w_exempt

                    )

                    st.session_state["calc_m_result"] = res_m

            with btn_pass_m:

                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_m_search"):

                    _q_m = f"夫妻剩餘財產分配案例：夫婚後財產 NT${calc_h_assets:,.0f}，負債 NT${calc_h_debts:,.0f}，無償取得 NT${calc_h_exempt:,.0f}；妻婚後財產 NT${calc_w_assets:,.0f}，負債 NT${calc_w_debts:,.0f}，無償取得 NT${calc_w_exempt:,.0f}。請依民法第1030條之1分析雙方淨財產、差額分配金額、時效與抗辯事由。"
                    st.session_state["current_qa_question_input"] = _q_m
                    set_pending_widget_value("txt_unified_law_search", _q_m)

                    st.session_state["qa_auto_run_trigger"] = True

                    st.rerun()



            if "calc_m_result" in st.session_state:

                mr = st.session_state["calc_m_result"]

                mm1, mm2, mm3 = st.columns(3)

                mm1.metric("夫婚後淨財產", f"NT${mr['husband_net']:,.0f}")

                mm2.metric("妻婚後淨財產", f"NT${mr['wife_net']:,.0f}")

                mm3.metric("雙方差額", f"NT${mr['difference']:,.0f}")

                if float(mr.get("transfer_amount", 0) or 0) <= 0:
                    st.info("⚖️ 分配結論：雙方婚後淨財產相等，無剩餘財產差額可資分配（NT$0 元）。")
                else:
                    st.success(f"⚖️ 分配結論：由 **{mr['giver']}** 給付 **{mr['receiver']}** 剩餘財產差額半數 **NT${mr['transfer_amount']:,.0f}** 元！")



        with calc_tab6:

            st.caption("民法第 1138、1144 條法定應繼分與第 1223 條特留分精算。")

            ci_c1, ci_c2, ci_c3 = st.columns(3)

            with ci_c1:

                calc_i_estate = st.number_input("被繼承人遺產總淨額 (元)：", min_value=0.0, value=12000000.0, step=100000.0, key="num_c_i_estate")

            with ci_c2:

                calc_i_spouse = st.checkbox("配偶是否在世為共同繼承人？", value=True, key="chk_c_i_spouse")

            with ci_c3:

                calc_i_order = st.selectbox("其他順序繼承人血親類別：", [

                    "第一順序：子女 (直系血親卑親屬)",

                    "第二順序：父母",

                    "第三順序：兄弟姊妹",

                    "第四順序：祖父母",

                    "無其他順序血親繼承人 (僅配偶單獨繼承)"

                ], key="sel_c_i_order")

            

            calc_i_count = st.number_input("該順序血親繼承人人數（人）：", min_value=0, max_value=20, value=3, key="num_c_i_count")



            btn_run_i, btn_pass_i = st.columns([1, 1])

            with btn_run_i:

                if st.button("🧮 立即精算應繼分與特留分", width="stretch", key="btn_calc_inh_run"):

                    order_idx = 1

                    if "第二順序" in calc_i_order: order_idx = 2

                    elif "第三順序" in calc_i_order: order_idx = 3

                    elif "第四順序" in calc_i_order: order_idx = 4

                    elif "無其他" in calc_i_order: order_idx = 0

                    res_i = calculate_inheritance_shares(

                        estate_total=calc_i_estate,

                        has_spouse=calc_i_spouse,

                        order=order_idx,

                        heir_count=int(calc_i_count)

                    )

                    st.session_state["calc_i_result"] = res_i

            with btn_pass_i:

                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_i_search"):

                    _q_i = f"遺產繼承應繼分與特留分例題：被繼承人遺留遺產總額 NT${calc_i_estate:,.0f} 元，繼承人有配偶（{'有' if calc_i_spouse else '無'}）以及【{calc_i_order.split('：', 1)[1] if '：' in calc_i_order else calc_i_order}】共 {calc_i_count} 人。請依民法第1138、1144與1223條，逐一計算各繼承人之應繼分比例、金額與特留分扣減原則。"
                    st.session_state["current_qa_question_input"] = _q_i
                    set_pending_widget_value("txt_unified_law_search", _q_i)

                    st.session_state["qa_auto_run_trigger"] = True

                    st.rerun()



            if "calc_i_result" in st.session_state:

                ir = st.session_state["calc_i_result"]

                st.markdown("##### 📊 各繼承人應繼分與特留分試算分配清單：")

                i_rows = []

                for h in ir["heirs_summary"]:

                    i_rows.append({

                        "繼承人身分": h["role"],

                        "法定應繼分比例": h["fraction"],

                        "應繼分金額 (NT$)": f"{h['amount']:,.0f}",

                        "法定特留分金額 (NT$)": f"{h['reserved']:,.0f}",

                        "法律註記": h["note"]

                    })

                st.table(i_rows)

                st.caption(f"**法律依據**：{ir['legal_basis']}")



        with calc_tab7:

            st.caption("民法第 203 條：應付利息之債務，其利率未經約定，亦無法律可據者，週年利率為百分之五。")

            cnt_c1, cnt_c2, cnt_c3 = st.columns(3)

            with cnt_c1:

                calc_n_p = st.number_input("請求本金金額 (元)：", min_value=0.0, value=500000.0, step=10000.0, key="num_c_n_p")

            with cnt_c2:

                calc_n_d = st.number_input("經過天數（日）：", min_value=1, max_value=3650, value=180, key="num_c_n_d")

            with cnt_c3:

                calc_n_r = st.number_input("週年利率 (%)：", min_value=0.1, max_value=20.0, value=5.0, step=0.5, key="num_c_n_r")



            btn_run_int, btn_pass_int = st.columns([1, 1])

            with btn_run_int:

                if st.button("🧮 立即精算遲延利息", width="stretch", key="btn_calc_int_run"):

                    res_int = calculate_statutory_interest(
                        principal=calc_n_p,
                        days=int(calc_n_d),
                        annual_rate_pct=calc_n_r
                    )
                    st.session_state["calc_int_result"] = res_int

            with btn_pass_int:

                if st.button("📝 帶入上方搜尋欄進行法理剖析", width="stretch", key="btn_apply_int_search"):

                    _q_int = f"法定遲延利息試算案例：本金 NT${calc_n_p:,.0f} 元，經過 {int(calc_n_d)} 日，年利率 {calc_n_r}%。請依民法第203條及第233條分析法定遲延利息計算、起算日與請求權基礎。"
                    st.session_state["current_qa_question_input"] = _q_int
                    set_pending_widget_value("txt_unified_law_search", _q_int)
                    st.session_state["qa_auto_run_trigger"] = True
                    st.rerun()

            if "calc_int_result" in st.session_state:
                res_int = st.session_state["calc_int_result"]
                im1, im2, im3 = st.columns(3)
                im1.metric("請求本金", f"NT${res_int['principal']:,.0f}")
                im2.metric("法定利息金額", f"NT${res_int['interest_amount']:,.0f}", delta=f"{res_int['days']} 天")
                im3.metric("本利和總額", f"NT${res_int['total_amount']:,.0f}")



        with calc_tab8:

            st.caption("現行民法第 205 條（110 年 7 月 20 日施行）：約定最高利率週年 16%，超過部分之約定自始無效；及民法第 252 條約定違約金過高之法院職權酌減審查。")

            ex_c1, ex_c2 = st.columns(2)

            with ex_c1:

                c_ex_p = st.number_input("借款本金 (元)：", min_value=0.0, value=1000000.0, step=50000.0, key="num_c_ex_p")

                c_ex_days = st.number_input("約定借貸期 (天)：", min_value=1, max_value=3650, value=365, key="num_c_ex_days")

            with ex_c2:

                c_ex_rate = st.number_input("契約約定週年利率 (%)：", min_value=0.0, max_value=100.0, value=24.0, step=0.5, key="num_c_ex_rate")

                c_ex_pen = st.number_input("契約約定違約金金額 (元)：", min_value=0.0, value=200000.0, step=10000.0, key="num_c_ex_pen")



            btn_run_ex, btn_pass_ex = st.columns([1, 1])

            with btn_run_ex:

                if st.button("🧮 立即精算合法利息與無效超額", width="stretch", key="btn_calc_ex_run"):

                    res_ex = calculate_excessive_interest_and_penalty(

                        principal=c_ex_p,

                        agreed_annual_rate_pct=c_ex_rate,

                        duration_days=int(c_ex_days),

                        agreed_penalty_amount=c_ex_pen

                    )

                    st.session_state["calc_ex_result"] = res_ex

            with btn_pass_ex:

                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_ex_search"):

                    _q_ex = f"借貸約定利率與違約金爭議：借款本金 NT${c_ex_p:,.0f} 元，約定年利率 {c_ex_rate}%（借期 {c_ex_days} 天），違約金 NT${c_ex_pen:,.0f} 元。請依民國110年新修民法第205條16%上限與第252條，分析超過部分無效、不當得利返還及違約金酌減之實務主張。"
                    st.session_state["current_qa_question_input"] = _q_ex
                    set_pending_widget_value("txt_unified_law_search", _q_ex)

                    st.session_state["qa_auto_run_trigger"] = True

                    st.rerun()



            if "calc_ex_result" in st.session_state:

                exr = st.session_state["calc_ex_result"]

                exm1, exm2, exm3, exm4 = st.columns(4)

                exm1.metric("法定合法利息", f"NT${exr['lawful_interest']:,.0f}")

                exm2.metric("超額無效利息", f"NT${exr['excess_void_interest']:,.0f}", delta="自始無效" if exr['is_rate_excessive'] else "合法範圍")

                exm3.metric("合法受領本利和", f"NT${exr['total_lawful_claim']:,.0f}")

                exm4.metric("約定違約金比率", f"{exr['penalty_ratio']:.1f}%")

                if exr.get("penalty_risk_warning"):

                    st.warning(exr["penalty_risk_warning"])

                with st.expander("🔍 查看詳細計算步驟與民法第205條依據", expanded=True):

                    for stp in exr["steps"]:

                        st.write(f"- {stp}")

                    st.caption(f"**法律依據**：{exr['legal_basis']}")



    # 3. 執行檢索推論

    do_run_qa = btn_start_qa or st.session_state.pop("qa_auto_run_trigger", False)

    if do_run_qa:

        if not user_question.strip():

            st.warning("請先輸入具體法律問題、條文疑義、爭點或計算題目！")

        else:

            with st.status("正在進行法學檢索與爭點分析...", expanded=True) as _qa_status:
                try:
                    st.write("① 解析問題爭點與法條線索...")
                    engine = LegalQAEngine()
                    qa_hist = st.session_state.get("qa_conversation_history", [])
                    st.write("② 檢索六法、權威判解與個人筆記...")
                    qa_res = engine.answer_legal_question(
                        question=user_question.strip(),
                        domain=qa_domain,
                        standpoint=qa_standpoint,
                        output_mode=qa_output_mode,
                        query_type=qa_query_type,
                        history=qa_hist,
                    )
                    _hit_cnt = len(qa_res.get("sources") or [])
                    st.write(f"③ 完成 {_hit_cnt} 筆資料檢索，已撰寫附出處標記之分析並進行字號核對。")
                    st.session_state["current_qa_result"] = qa_res
                    st.session_state["current_qa_question_input"] = user_question.strip()
                    if "qa_conversation_history" not in st.session_state:
                        st.session_state["qa_conversation_history"] = []
                    st.session_state["qa_conversation_history"].append({
                        "question": user_question.strip(),
                        "answer": qa_res.get("content", ""),
                    })
                    if len(st.session_state["qa_conversation_history"]) > 20:
                        st.session_state["qa_conversation_history"] = st.session_state["qa_conversation_history"][-20:]
                    _qa_status.update(label=f"法學檢索與爭點分析完成（命中 {_hit_cnt} 筆來源）", state="complete", expanded=False)
                except Exception as qe:
                    _qa_status.update(label="法學檢索失敗", state="error", expanded=False)
                    st.error(f"法律檢索與諮詢分析失敗: {qe}")



    if "current_qa_result" in st.session_state:

        res = st.session_state["current_qa_result"]

        qa_ans = res.get("content", "")

        qa_q = res.get("question", "")

        q_dom = res.get("domain", "")

        q_mode_tag = res.get("query_type", "法理深度剖析")



        st.divider()

        st.markdown(f"### 📋 【專屬法學智慧檢索結果：{q_mode_tag.split(' ')[0]}】")



        # 實時資料庫真實性核實審計卡片 (防 LLM 數字與字號幻覺)

        audit = res.get("verification_audit", {})

        if audit:

            tot_cases = audit.get("total_cases_checked", 0)

            ver_cases = len(audit.get("verified_cases", []))

            tot_stats = audit.get("total_statutes_checked", 0)

            ver_stats = len(audit.get("verified_statutes", []))

            

            c_aud1, c_aud2, c_aud3 = st.columns([1.5, 1.5, 3.2])

            with c_aud1:

                st.metric("🏛️ 裁判案號大庫核實", f"{ver_cases} / {tot_cases} 筆", delta="本機權威庫命中" if ver_cases > 0 else None)

            with c_aud2:

                st.metric("📜 法規條號現行核實", f"{ver_stats} / {tot_stats} 條", delta="現行法規庫有效" if ver_stats > 0 else None)

            with c_aud3:

                if audit.get("has_unverified_case") or audit.get("has_unverified_statute"):
                    st.warning("⚠️ 含有未收錄於本機庫之裁判案號或法條引用，請透過官方檢索直連即時核對！")
                elif tot_cases == 0 and tot_stats == 0:
                    st.info("ℹ️ 本回覆未包含待查核之具體裁判案號或條號引用。")
                else:
                    st.success("🛡️ 實時資料庫真實性核實通過：引用之法條與先例均已由司法院大庫比對無誤！")



        try:
            from views.source_inspector import render_answer_with_source_inspector
            render_answer_with_source_inspector(qa_ans, res.get("sources") or [], session_prefix="m6_qa_insp")
        except Exception:
            st.markdown(qa_ans)



        # Lawsnote 互動裁判卡片 (QA 檢索核實字號)

        qa_ver_cases = audit.get("verified_cases", []) if audit else []

        if qa_ver_cases:

            render_citation_quick_cards(qa_ver_cases, key_prefix="qa_cit_cards")



        st.divider()

        st.markdown("##### 🛠️ 實務救濟文書生成與延伸工具：")



        # 存證信函生成區

        with st.expander("📮 一鍵自動草擬【郵局存證信函】正式草稿（可直接複製或發函）", expanded=False):

            n_c1, n_c2, n_c3 = st.columns([1.2, 1.2, 1])

            with n_c1:

                n_sender = st.text_input("寄件人姓名：", value="本人", key="inp_notice_sender")

            with n_c2:

                n_recv = st.text_input("相對人姓名/公司名稱：", value="相對人", key="inp_notice_recv")

            with n_c3:

                n_days = st.number_input("催告履行期限 (天)：", min_value=3, max_value=30, value=7, key="inp_notice_days")



            if st.button("📑 生成存證信函標準範本", key="btn_gen_notice", width="stretch"):

                with st.spinner("正在以專業律師函令規格草擬存證信函..."):

                    engine = LegalQAEngine()

                    notice_text = engine.generate_legal_notice(

                        question=qa_q,

                        legal_advice=qa_ans,

                        sender_name=n_sender,

                        receiver_name=n_recv,

                        deadline_days=int(n_days)

                    )

                    st.session_state["qa_generated_notice"] = notice_text
                    st.session_state["qa_notice_rev"] = int(st.session_state.get("qa_notice_rev", 0)) + 1



            if "qa_generated_notice" in st.session_state:

                st.text_area("存證信函草稿內文（可直接複製）：", value=st.session_state["qa_generated_notice"], height=260, key=f"txt_area_notice_out_{st.session_state.get('qa_notice_rev', 0)}")

                c_dl_txt, c_dl_doc, c_dl_pdf = st.columns(3)

                with c_dl_txt:

                    st.download_button(

                        "💾 下載存證信函 (.txt)",

                        data=st.session_state["qa_generated_notice"],

                        file_name="存證信函草稿.txt",

                        mime="text/plain",

                        width="stretch"

                    )

                with c_dl_doc:

                    try:

                        n_docx = export_legal_notice_docx(

                            st.session_state["qa_generated_notice"],

                            sender_name=n_sender,

                            receiver_name=n_recv,

                            subject="郵局存證信函"

                        )

                        st.download_button(

                            "📄 匯出 Word (.docx)",

                            data=n_docx,

                            file_name=f"郵局存證信函_{n_recv}.docx",

                            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",

                            width="stretch",

                            key="btn_dl_notice_docx"

                        )

                    except Exception as e_ndoc:

                        st.caption(f"Word 匯出待命：{e_ndoc}")

                with c_dl_pdf:

                    try:

                        n_pdf = export_legal_notice_pdf(

                            st.session_state["qa_generated_notice"],

                            sender_name=n_sender,

                            receiver_name=n_recv,

                            subject="郵局存證信函"

                        )

                        st.download_button(

                            "📕 匯出 PDF (.pdf)",

                            data=n_pdf,

                            file_name=f"郵局存證信函_{n_recv}.pdf",

                            mime="application/pdf",

                            width="stretch",

                            key="btn_dl_notice_pdf"

                        )

                    except Exception as e_npdf:

                        st.caption(f"PDF 匯出待命：{e_npdf}")



        # 調解聲請要旨區

        with st.expander("🏛️ 一鍵生成【鄉鎮市區調解聲請要旨與談判方案】（Word / PDF 匯出）", expanded=False):

            if st.button("📝 生成調解聲請要旨與和解方案", key="btn_gen_mediation", width="stretch"):

                with st.spinner("正在擬定公所調解委員會聲請要旨與談判退讓底線..."):

                    engine = LegalQAEngine()

                    med_text = engine.generate_mediation_summary(

                        question=qa_q,

                        legal_advice=qa_ans

                    )

                    st.session_state["qa_generated_mediation"] = med_text



            if "qa_generated_mediation" in st.session_state:

                st.markdown(st.session_state["qa_generated_mediation"])

                c_med_md, c_med_doc, c_med_pdf = st.columns(3)

                with c_med_md:

                    st.download_button(

                        "💾 下載調解要旨 (.md)",

                        data=st.session_state["qa_generated_mediation"],

                        file_name="調解委員會聲請要旨.md",

                        mime="text/markdown",

                        width="stretch"

                    )

                with c_med_doc:

                    try:

                        med_docx = export_legal_notice_docx(

                            st.session_state["qa_generated_mediation"],

                            sender_name="聲請人",

                            receiver_name="對造人",

                            subject="鄉鎮市區調解委員會聲請要旨"

                        )

                        st.download_button(

                            "📄 匯出 Word (.docx)",

                            data=med_docx,

                            file_name="鄉鎮市區調解委員會聲請要旨.docx",

                            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",

                            width="stretch",

                            key="btn_dl_med_docx"

                        )

                    except Exception as e_mdoc:

                        st.caption(f"Word 匯出待命：{e_mdoc}")

                with c_med_pdf:

                    try:

                        med_pdf = export_mediation_pdf(

                            st.session_state["qa_generated_mediation"],

                            applicant="聲請人",

                            respondent="對造人",

                            subject="鄉鎮市區調解委員會聲請要旨"

                        )

                        st.download_button(

                            "📕 匯出 PDF (.pdf)",

                            data=med_pdf,

                            file_name="鄉鎮市區調解委員會聲請要旨.pdf",

                            mime="application/pdf",

                            width="stretch",

                            key="btn_dl_med_pdf"

                        )

                    except Exception as e_mpdf:

                        st.caption(f"PDF 匯出待命：{e_mpdf}")



        # 訴訟建議與程序策略評估區（純訴訟策略評估與舉證責任指引，不提供起訴狀/答辯狀正式法院書類以杜絕濫訴風險）

        with st.expander("⚖️ 一鍵生成【訴訟程序策略、管轄指引與舉證實務評估】（Word / PDF 匯出）", expanded=False):

            st.info("💡 **【法務指引說明】**：本系統僅提供實體爭點分析、管轄法院評估、舉證責任分配及訴訟風險策略指引，**不提供直接向法院呈遞之訴訟書狀**。若需正式遞狀，請委任律師或洽法院訴訟輔導科依標準司法書狀例稿辦理。")



            la_col1, la_col2, la_col3 = st.columns(3)

            with la_col1:

                party_role = st.selectbox(

                    "當事人訴訟地位：",

                    ["原告 / 聲請人", "被告 / 相對人", "刑事告訴人 / 告訴代理人", "第三人 / 參加人"],

                    key="sel_la_party_role"

                )

            with la_col2:

                current_stage = st.selectbox(

                    "目前案件階段：",

                    ["起訴前評估與保全證據", "第一審地方法院審理中", "第二審高等法院上訴審", "督促程序（支付命令/本票裁定）", "強制執行階段"],

                    key="sel_la_stage"

                )

            with la_col3:

                case_claim_amt = st.text_input("爭議標的或標的金額（可選）：", value="新臺幣              元整", key="txt_la_claim_amt")



            if st.button("⚖️ 立即生成訴訟程序策略與實務指引評估", key="btn_gen_lit_advice", width="stretch", type="primary"):

                with st.spinner("AI 司法幕僚正在根據案件事實、訴訟法管轄規範與舉證責任分配擬定程序策略建議..."):

                    engine = LegalQAEngine()

                    advice_text = engine.generate_litigation_advice(

                        question=qa_q,

                        legal_advice=qa_ans,

                        party_role=party_role,

                        stage=current_stage,

                        case_type="民事/一般"

                    )

                    st.session_state["qa_generated_litigation_advice"] = advice_text

                    st.session_state["qa_litigation_advice_meta"] = {

                        "party_role": party_role,

                        "stage": current_stage,

                        "claim_amt": case_claim_amt,

                        "title": f"訴訟策略指引評估_{party_role.split('/')[0].strip()}"

                    }



            if "qa_generated_litigation_advice" in st.session_state and st.session_state["qa_generated_litigation_advice"]:

                st.markdown(st.session_state["qa_generated_litigation_advice"])

                c_la_md, c_la_doc, c_la_pdf = st.columns(3)

                la_meta = st.session_state.get("qa_litigation_advice_meta", {})

                with c_la_md:

                    st.download_button(

                        "💾 下載策略建議 (.md)",

                        data=st.session_state["qa_generated_litigation_advice"],

                        file_name=f"{la_meta.get('title', '訴訟策略建議')}.md",

                        mime="text/markdown",

                        width="stretch",

                        key="btn_dl_la_md"

                    )

                with c_la_doc:

                    try:

                        la_docx = export_litigation_advice_docx(

                            st.session_state["qa_generated_litigation_advice"],

                            party_role=la_meta.get("party_role", "當事人"),

                            stage=la_meta.get("stage", "程序評估"),

                            case_subject="法律諮詢案"

                        )

                        st.download_button(

                            "📄 匯出策略指引 Word (.docx)",

                            data=la_docx,

                            file_name=f"{la_meta.get('title', '訴訟策略建議')}.docx",

                            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",

                            width="stretch",

                            key="btn_dl_la_docx"

                        )

                    except Exception as e_ladoc:

                        st.caption(f"Word 匯出待命：{e_ladoc}")

                with c_la_pdf:

                    try:

                        la_pdf = export_litigation_advice_pdf(

                            st.session_state["qa_generated_litigation_advice"],

                            party_role=la_meta.get("party_role", "當事人"),

                            stage=la_meta.get("stage", "程序評估"),

                            case_subject="法律諮詢案"

                        )

                        st.download_button(

                            "📕 匯出策略指引 PDF (.pdf)",

                            data=la_pdf,

                            file_name=f"{la_meta.get('title', '訴訟策略建議')}.pdf",

                            mime="application/pdf",

                            width="stretch",

                            key="btn_dl_la_pdf"

                        )

                    except Exception as e_lapdf:

                        st.caption(f"PDF 匯出待命：{e_lapdf}")



        # 延伸連動導航

        st.write("")

        act_col1, act_col2, act_col3 = st.columns(3)

        with act_col1:

            st.download_button(

                "📥 下載本次法律諮詢報告 (.md)",

                data=f"# 法律諮詢意見書\n\n**諮詢問題**：\n{qa_q}\n\n**分析結論**：\n{qa_ans}",

                file_name="法律諮詢意見書.md",

                mime="text/markdown",

                width="stretch"

            )

        with act_col2:

            if st.button("⚖️ 帶入智慧六法查閱法條", width="stretch", key="btn_qa_to_six_codes"):

                navigate_to(MODE_SIX_CODES)

        with act_col3:

            if st.button("🔍 帶入統一法學樞紐檢索判決", width="stretch", key="btn_qa_to_search"):

                navigate_to(
                    MODE_SEARCH,
                    sub_mode=M5_SUB_HOT_SEARCH,
                    pending_widgets={"lp_search_input": qa_q[:40]},
                    extra_state={"lp_search_query": qa_q[:40], "lp_exec_search": True},
                )



        # 連續追問區

        st.divider()

        st.markdown("##### 💬 針對上述分析繼續追問（維持對話上下文）：")

        fu_c1, fu_c2 = st.columns([4, 1])

        with fu_c1:

            followup_input = st.text_input("輸入追問問題：", placeholder="例如：如果對方收到存證信函完全不理我，我下一步需要先去調解還是能直接提告？", key="txt_qa_followup_in")

        with fu_c2:

            st.write("")

            btn_followup = st.button("🚀 送出追問", type="primary", width="stretch", key="btn_exec_qa_followup")



        if btn_followup and followup_input.strip():

            with st.spinner("AI 顧問正在結合前述案情脈絡，為您深度回答追問..."):

                try:

                    engine = LegalQAEngine()

                    qa_hist = st.session_state.get("qa_conversation_history", [])

                    fu_res = engine.answer_legal_question(

                        question=followup_input.strip(),

                        domain=q_dom,

                        standpoint=res.get("standpoint", USER_STANDPOINTS[0]),

                        output_mode=res.get("output_mode", OUTPUT_MODES[0]),

                        history=qa_hist

                    )

                    st.session_state["current_qa_result"] = fu_res

                    if "qa_conversation_history" not in st.session_state:

                        st.session_state["qa_conversation_history"] = []

                    st.session_state["qa_conversation_history"].append({

                        "question": followup_input.strip(),

                        "answer": fu_res.get("content", "")

                    })
                    if len(st.session_state["qa_conversation_history"]) > 20:
                        st.session_state["qa_conversation_history"] = st.session_state["qa_conversation_history"][-20:]

                    st.rerun()

                except Exception as fe:

                    st.error(f"追問回答失敗: {fe}")



# ----------------- 模式 7: 裁判精鍊 -----------------

elif app_mode == MODE_SUMMARIZER or any(k in app_mode for k in ["精鍊", "裁判", "摘要", "函釋", "起訴書"]):

    st.header("📑 裁判與主管機關函釋核心要旨研析")

    st.caption("支援「先輸入字號快查」；若大庫未直接收錄，可貼上裁判／函釋全文，由 AI 萃取六大標準化法學要旨與司律 IRAC 論理！")

    st.divider()



    # 案號縮寫速查語法指引與常見格式說明

    with st.expander("💡 點此查看【案號縮寫速查語法指南】（支援法院簡稱如 SC/SC行/最高院/最高行/智商/智財/高院/台中高分院/各地院、判決/裁定/判例/院字/院解/更審/智財專利家事）", expanded=False):

        st.markdown("""

- **法院簡稱支援**：支援各級法院縮寫開頭或接於年份後，如：

  - `SC108台上908` / `最高院108台上908`（最高法院 108 年度台上字第 908 號判決）

  - `SC行110上15` / `最高行110上15`（最高行政法院 110 年度上字第 15 號判決）

  - `智商111民專上2` / `智財法院111民專上2`（智慧財產及商業法院 111 年度民專上字第 2 號民事判決）

  - `高院108上易50`（臺灣高等法院 108 年度上易字第 50 號判決）

  - `台中高分院107上更一20`（臺灣高等法院臺中分院 107 年度上更(一)字第 20 號判決）

  - `台北地院110重訴12` / `北院110重訴12`（臺灣臺北地方法院 110 年度重訴字第 12 號判決）

  - `士林地院109訴45` / `士院109訴45`（臺灣士林地方法院 109 年度訴字第 45 號判決）

  - `北高行109訴567`（臺北高等行政法院 109 年度訴字第 567 號判決）

  - `最高行109大1裁`（最高行政法院 109 年度大字第 1 號行政大法庭裁定）

- **基本案號縮寫**：如 `108台上908`（代表 108 年度台上字第 908 號民事或刑事裁判，判決與裁定均涵蓋）。

- **指定性質**：案號末尾加 `民`、`刑`、`行`（如 `108台上908民` 代表 108 年度台上字第 908 號民事判決）。

- **指定書類**：

  - 末尾加 `決`：代表判決（如 `108台上908決`、`108台上908民決`）。

  - 末尾加 `裁`：代表裁定（如 `108台抗大897裁`、`108台上908裁`）。

  - 末尾加 `例`：代表判例（如 `40台上86例`、`30上482例`、`65台上2440例`）。

- **司法院歷史核心解釋**：支援 `院字2949`（司法院院字第2949號解釋）、`院解字3001` 或 `院解3001`（院解字第3001號解釋）、`釋字785`、`111憲判16`。

- **更審字軌相容**：不拘括號與數字寫法，`重上更一15`、`重上更(一)15`、`重上更（一）15`、`重上更1` 等價兼容。

- **專業法院特殊字軌**：涵蓋 `加上` / `家上`（家事裁判）、`民著上`（智慧財產著作權）、`行專上`（專利行政訴訟）、`民專上`、`行商上`、`民商上` 等。

- **行政函釋字號**：支援機關字軌公文號與純流水號（如 `經商字第 10702425580 號`、`10702425580`、`金管保產字第 10904918231 號`）。

""")



    # 本機權威庫下拉選單快速挑選

    all_precedents_tags = ["-- 📚 或從本機權威庫中挑選裁判 --"] + get_all_precedent_options()

    default_tag_idx = 0

    cur_cite_val = st.session_state.get("sum_citation_search", "")

    if cur_cite_val:

        for opt_idx, opt in enumerate(all_precedents_tags):

            if cur_cite_val in opt:

                default_tag_idx = opt_idx

                break



    sel_prec_tag = st.selectbox(

        "📚 從本機權威裁判庫快速挑選（支援大法庭、憲判字、高等法院、地院實戰判決）：",

        all_precedents_tags,

        index=default_tag_idx,

        key="sel_prec_for_mode7"

    )

    if sel_prec_tag and sel_prec_tag != "-- 📚 或從本機權威庫中挑選裁判 --":

        selected_case_id = sel_prec_tag.split(" ｜ ")[0].strip()

        if selected_case_id != cur_cite_val:

            st.session_state["sum_citation_search"] = selected_case_id

            st.session_state["citation_rev"] = st.session_state.get("citation_rev", 0) + 1

            st.session_state["sum_input_title"] = ""

            st.session_state["sum_input_text"] = ""

            st.session_state.pop("last_ai_sum_res", None)

            st.rerun()



    # 🌟 人性化體驗升級：熱門權威裁判快速跳轉晶片

    st.markdown("**🔥 熱搜權威裁判一鍵速查（點擊立即載入精鍊與判旨）**：")

    c_p1, c_p2, c_p3, c_p4, c_p5 = st.columns(5)

    hot_precedents = [

        ("111憲判1", "⚖️ 111憲判1 (強制抽血檢測案)"),

        ("108台抗大897裁", "🏛️ 108台抗大897 (壽險解約金強制執行)"),

        ("釋字785", "🛡️ 釋字785 (公務員訴訟權)"),

        ("最高行109大1裁", "🏢 最高行109大1 (徵收補償課予義務)"),

        ("111憲判2", "📜 111憲判2 (強制登報道歉案)")

    ]

    for p_col, (p_id, p_label) in zip([c_p1, c_p2, c_p3, c_p4, c_p5], hot_precedents):

        with p_col:

            if st.button(p_label, key=f"btn_hot_prec_{p_id}", width="stretch"):

                st.session_state["sum_citation_search"] = p_id

                st.session_state["citation_rev"] = st.session_state.get("citation_rev", 0) + 1

                st.session_state["sum_input_title"] = ""

                st.session_state["sum_input_text"] = ""

                st.session_state.pop("last_ai_sum_res", None)

                st.rerun()

    # 第一步：先打字號 (裁判案號 / 行政函釋字號)

    cur_cite_val = st.session_state.get("sum_citation_search", "")

    cite_rev = st.session_state.get("citation_rev", 0)

    col_sc1, col_sc2, col_sc3 = st.columns([5, 1.2, 1])

    with col_sc1:

        citation_input = st.text_input(

            "🔍 第一步：請先輸入裁判案號或行政函釋字號（例如：最高行110上15、北高行109訴567、108台抗大897裁、40台上86例、院字2949、重上更一15、經商字第...）：",

            value=cur_cite_val,

            placeholder="輸入裁判字號縮寫或函釋公文字號（支援 最高行110上15、北高行109訴567、108台上908民、108台抗大897裁、40台上86例、院字2949、重上更一15、111憲判16、經商字第...）",

            key=f"txt_citation_search_input_{cite_rev}"

        )

    with col_sc2:

        btn_search_cite = st.button("🔍 查找字號", type="primary", width="stretch", key="btn_trigger_search_cite")

    with col_sc3:

        if st.button("✖️ 清除重置", width="stretch", key="btn_clear_citation_search"):

            st.session_state["sum_citation_search"] = ""

            st.session_state["citation_rev"] = st.session_state.get("citation_rev", 0) + 1

            st.session_state["sum_input_text"] = ""

            st.session_state["sum_input_title"] = ""

            st.session_state.pop("last_ai_sum_res", None)

            st.rerun()



    # 更新 session_state 中的字號值

    if citation_input != cur_cite_val:

        st.session_state["sum_citation_search"] = citation_input



    # 執行字號查找

    matched_doc = None

    if citation_input.strip():

        matched_doc = find_legal_doc_by_citation(citation_input.strip())



    to_summarize_text = ""

    to_summarize_type = "🏛️ 最高法院/高院裁判書"

    to_summarize_title = ""

    trigger_summarize = False



    # 分支 A：資料庫成功命中 (Found in Database)

    if matched_doc and matched_doc.get("found"):

        st.success(f"🎉 **【資料庫權威收錄命中】**：成功比對本機裁判庫【{matched_doc['title']}】！已即時載入案由爭點、主文心證與歷審完整論理。")



        with st.expander("🏛️ 【法源資訊規格】裁判排版詳情、引述工具列與關聯數據", expanded=True):

            render_lawsource_judgment_card(matched_doc, key_prefix="sum_hit_doc")



        with st.container(border=True):

            m_c1, m_c2, m_c3 = st.columns([2.2, 1.8, 3])

            m_c1.markdown(f"**🏛️ 機關 / 審理法院**：  \n`{matched_doc.get('court_or_agency', '司法/行政機關')}`")

            m_c2.markdown(f"**📜 文書類型**：  \n`{matched_doc.get('doc_type', '權威判解')}`")

            laws_str = "、".join(matched_doc.get("laws_cited", [])) if matched_doc.get("laws_cited") else "涉及實體法與程序法關鍵爭點法理"

            m_c3.markdown(f"**🎯 關聯重點法條**：  \n`{laws_str}`")



            if matched_doc.get("holding_snippet"):

                st.markdown(f"**💡 裁判 / 函釋核心要旨節錄**：  \n> {matched_doc.get('holding_snippet')}")



        # 官方權威外部資料庫即時查閱

        if matched_doc.get("search_urls"):

            with st.expander("🌐 官方與法學權威資料庫直通查閱（司法院判決書開放系統・法學資料庫・憲法法庭）", expanded=False):

                u_cols = st.columns(min(len(matched_doc["search_urls"]), 4))

                for idx, (label, u_link) in enumerate(list(matched_doc["search_urls"].items())[:4]):

                    with u_cols[idx]:

                        st.link_button(label, u_link, width="stretch")



        with st.expander(f"👁️ 檢視或增修自動載入之裁判全文內容（共 {len(matched_doc.get('text', ''))} 字）", expanded=False):

            loaded_text = st.text_area(

                "可直接在此檢視或微調載入之內文：",

                value=matched_doc.get("text", ""),

                height=240,

                key=f"txt_loaded_hit_text_{hashlib.sha1((str(matched_doc.get('title', '')) + str(matched_doc.get('text', ''))[:120]).encode('utf-8')).hexdigest()[:8]}"

            )



        col_act1, col_act2 = st.columns([3, 1])

        with col_act1:

            if st.button("⚡ 一鍵啟動 AI 核心要旨深度精鍊（提煉六大標準化精髓與 IRAC 金句）", type="primary", width="stretch", key="btn_run_from_hit"):

                to_summarize_text = loaded_text or matched_doc.get("text", "")

                to_summarize_type = matched_doc.get("doc_type", "裁判書")

                to_summarize_title = matched_doc.get("title", citation_input.strip())

                trigger_summarize = True

        with col_act2:

            if st.button("🔄 重新輸入字號", width="stretch", key="btn_reinput_hit"):

                st.session_state["sum_citation_search"] = ""
                st.session_state["citation_rev"] = int(st.session_state.get("citation_rev", 0)) + 1
                st.session_state.pop("last_ai_sum_res", None)
                st.session_state.pop("sum_input_title", None)
                st.session_state.pop("sum_input_text", None)

                st.rerun()



    # 分支 B：若輸入字號但資料庫未直接收錄 (Not Found in Database -> 顯示標準公文案號與精準直連導引)

    elif citation_input.strip():

        std_name = matched_doc.get("standard_title") if matched_doc else citation_input.strip()

        parsed_p = matched_doc.get("parsed_info", {}) if matched_doc else {}

        court_identified = parsed_p.get("court") or ("最高法院" if "台上" in std_name else "各級法院")

        

        st.warning(f"🔍 **案號已完成標準化辨識**：【{std_name}】（隸屬：{court_identified}）")

        st.caption("💡 提示：本機裁判庫尚未收錄此案之本機全文，但系統已為您自動組裝**標準法定公文全銜**與**官方司法院裁判書開放系統精準查詢直連**！請點擊下方直通按鈕複製全文，或直接貼於下方：")



        # 呈現直通檢索卡

        if matched_doc and matched_doc.get("search_urls"):

            st.markdown("##### 🌐 點擊以下權威官方資料庫，一鍵查找並複製全文：")

            u_cols = st.columns(min(len(matched_doc["search_urls"]), 4))

            for idx, (label, u_link) in enumerate(list(matched_doc["search_urls"].items())[:4]):

                with u_cols[idx]:

                    st.link_button(label, u_link, width="stretch")



        st.divider()

        st.subheader(f"📝 請貼上【{std_name}】之裁判全文或函釋內容")



        col_nf1, col_nf2 = st.columns([3, 1])

        with col_nf1:

            manual_title_in = st.text_input("文書名稱 / 案號全銜（已自動代入標準名稱）：", value=st.session_state.get("sum_input_title", std_name), key="txt_manual_title_nf")

        with col_nf2:

            type_options = ["🏛️ 最高法院/高院裁判書", "📜 憲法法庭判決/釋字", "📑 中央部會行政函釋 (經濟部/金管會)", "📋 行政訴願決定書", "🎓 法學期刊名家評釋論文"]

            suggested_type = matched_doc.get("doc_type") if matched_doc else type_options[0]

            t_idx = type_options.index(suggested_type) if suggested_type in type_options else 0

            manual_type_in = st.selectbox("文書種類：", type_options, index=t_idx, key="sel_manual_type_nf")



        # 支援上傳文字檔 / Word / PDF

        uploaded_doc_file = st.file_uploader("📂 或直接上傳裁判/函釋文字檔案 (.txt, .docx, .pdf)：", type=["txt", "docx", "pdf"], key="file_doc_uploader_nf")

        pasted_text = st.session_state.get("sum_input_text", "")

        if uploaded_doc_file is not None:

            try:

                from doc_parser import parse_document
                pasted_text, _ = parse_document(uploaded_doc_file.getvalue(), uploaded_doc_file.name)

                st.success(f"✅ 成功自檔案【{uploaded_doc_file.name}】讀取共 {len(pasted_text)} 字！")

            except Exception as fe:

                st.warning(f"檔案解析提示: {fe}")



        manual_full_text = st.text_area(

            "請在此貼上裁判全文、大法庭裁定理由或主管機關行政函釋全文：",

            value=pasted_text,

            height=300,

            placeholder=f"在此貼上【{std_name}】之裁判書全文、主文或事實與理由段落，AI 即刻為您解析...",

            key=f"txt_manual_full_text_nf_{hashlib.sha1((str(std_name) + str(pasted_text)[:120]).encode('utf-8')).hexdigest()[:8]}"

        )



        b_nf1, b_nf2 = st.columns([3, 1])

        with b_nf1:

            if st.button("⚡ 啟動專業級 AI 核心要旨深度精鍊（提煉六大標準化精髓與 IRAC 金句）", type="primary", width="stretch", key="btn_run_from_manual_nf"):

                if not manual_full_text.strip():

                    st.warning("請先貼上裁判全文或行政函釋！")

                else:

                    to_summarize_text = manual_full_text

                    to_summarize_type = manual_type_in

                    to_summarize_title = manual_title_in or std_name

                    trigger_summarize = True

        with b_nf2:

            if st.button("✖️ 清除內容", width="stretch", key="btn_clear_manual_nf"):

                st.session_state["sum_input_text"] = ""

                st.session_state["sum_input_title"] = ""

                st.session_state.pop("last_ai_sum_res", None)

                st.rerun()



    # 分支 C：使用者尚未輸入字號 (初始狀態)

    else:

        st.info("💡 **操作指引**：請於上方輸入裁判案號或部會長篇函釋字號進行快速查找；若手邊已有現成裁判書全文，亦可直接展開下方【直接手動貼上全文】區域直接貼入！")



        with st.expander("📝 直接手動貼上全文 / 上傳檔案（免輸入字號）", expanded=False):

            col_init1, col_init2 = st.columns([3, 1])

            with col_init1:

                init_title_in = st.text_input("文書名稱 / 案號字號：", value=st.session_state.get("sum_input_title", ""), placeholder="例如：最高法院 108 年度台上字第 908 號...", key="txt_init_title")

            with col_init2:

                type_options = ["🏛️ 最高法院/高院裁判書", "📜 憲法法庭判決/釋字", "📑 中央部會行政函釋 (經濟部/金管會)", "📋 行政訴願決定書", "🎓 法學期刊名家評釋論文"]

                init_type_in = st.selectbox("文書種類：", type_options, index=0, key="sel_init_type")



            init_uploaded_file = st.file_uploader("📂 上傳裁判/函釋文字檔案 (.txt, .docx, .pdf)：", type=["txt", "docx", "pdf"], key="file_init_uploader")

            init_pasted_text = st.session_state.get("sum_input_text", "")

            if init_uploaded_file is not None:

                try:

                    from doc_parser import parse_document
                    init_pasted_text, _ = parse_document(init_uploaded_file.getvalue(), init_uploaded_file.name)

                    st.success(f"✅ 成功自檔案讀取共 {len(init_pasted_text)} 字！")

                except Exception as fe:

                    st.warning(f"檔案解析提示: {fe}")



            init_full_text = st.text_area(

                "請貼上欲進行 AI 摘要之法學裁判全文或行政函釋：",

                value=init_pasted_text,

                height=280,

                placeholder="在此貼上數千至數萬字之法學裁判或公報釋令全文...",

                key=f"txt_init_full_text_{hashlib.sha1(str(init_pasted_text)[:120].encode('utf-8')).hexdigest()[:8]}"

            )



            if st.button("⚡ 啟動專業級 AI 核心要旨深度精鍊", type="primary", width="stretch", key="btn_run_init"):

                if not init_full_text.strip():

                    st.warning("請先貼上裁判全文或行政函釋！")

                else:

                    to_summarize_text = init_full_text

                    to_summarize_type = init_type_in

                    to_summarize_title = init_title_in

                    trigger_summarize = True



    # 共通執行 AI 核心要旨精鍊

    if trigger_summarize and to_summarize_text.strip():

        with st.spinner("裁判分析助手正在解構案情、主文心證、核心爭點、關鍵法理與二試高分 IRAC 金句..."):

            try:

                summarizer = AILegalSummarizer()

                sum_res = summarizer.summarize(

                    doc_text=to_summarize_text,

                    doc_type=to_summarize_type,

                    title=to_summarize_title

                )

                st.session_state["last_ai_sum_res"] = sum_res

                st.session_state["sum_input_title"] = to_summarize_title

                st.session_state["sum_input_text"] = to_summarize_text

            except Exception as se:

                st.error(f"AI 摘要失敗: {se}")



    # 成果展示區 (標準化六大核心要旨報告)

    if "last_ai_sum_res" in st.session_state:

        sum_res = st.session_state["last_ai_sum_res"]

        active_title = sum_res.get("title") or st.session_state.get("sum_input_title") or "法學文書"

        st.divider()



        # 實質爭點排除警示與原審判決導引卡 (貫徹指示：排除欠缺法律爭點之裁判，並注重歷審裁判)

        if sum_res.get("has_legal_issue") is False:

            if sum_res.get("is_pure_factual_dispute"):

                st.error(f"⚠️ **【爭點實質性檢驗：純事實爭點・已排除實體法學分析】**\n\n{sum_res.get('discard_reason', '')}")

            else:

                st.error(f"🚫 **【爭點實質性檢驗：無實質法律爭點・已排除實體 IRAC 分析】**\n\n{sum_res.get('discard_reason', '')}")

            substantive_prior = sum_res.get("substantive_prior_instance")

            if substantive_prior:

                prior_cid = substantive_prior.get("case_id", "")

                st.info(f"🌿 **關鍵原審實體裁判定位**：本件裁判欠缺實質法律爭點，其實質攻防事實與實體爭執完整記錄於原審【**{prior_cid}**】（{substantive_prior.get('role')}）！")

                if st.button(f"👉 一鍵切換並調閱此原審實體裁判【{prior_cid}】", type="primary", width="stretch", key="btn_jump_to_substantive_prior"):

                    st.session_state["sum_citation_search"] = prior_cid

                    st.session_state["citation_rev"] = st.session_state.get("citation_rev", 0) + 1

                    st.session_state["sum_input_title"] = prior_cid

                    st.session_state["sum_input_text"] = ""

                    st.session_state.pop("last_ai_sum_res", None)

                    st.rerun()



        history_instances = sum_res.get("history_instances", [])

        if history_instances:

            with st.expander(f"🌿 本案偵測之歷審審級脈絡鏈 (共 {len(history_instances)} 筆關聯審級)", expanded=True):

                st.caption("點擊下方任一審級案號，可直接切換至該審級裁判進行深度研析或追溯其審級心證變化：")

                h_cols = st.columns(min(len(history_instances), 3))

                for h_i, h_inst in enumerate(history_instances[:6]):

                    with h_cols[h_i % min(len(history_instances), 3)]:

                        h_cid = h_inst.get("case_id", "")

                        h_role = h_inst.get("role", "歷審")

                        h_act = h_inst.get("action", "")

                        st.markdown(f"**{h_role}**  \n`{h_cid}`  \n:blue[{h_act}]")

                        if st.button(f"🔍 研析此審級", key=f"btn_switch_sum_inst_{h_i}", width="stretch"):

                            st.session_state["sum_citation_search"] = h_cid

                            st.session_state["citation_rev"] = st.session_state.get("citation_rev", 0) + 1

                            st.session_state["sum_input_title"] = h_cid

                            st.session_state["sum_input_text"] = ""

                            st.session_state.pop("last_ai_sum_res", None)

                            st.rerun()



        st.markdown(f"### 📑 【{active_title}】AI 專業級 核心要旨精鍊報告")

        st.markdown(sum_res.get("markdown_result", ""))

        render_clickable_legal_entities(sum_res.get("markdown_result", ""), key_prefix="sum_res_ents")



        # 司法院官方裁判字號防偽核驗卡 (Case Citation Verifier)

        try:

            from case_citation_verifier import get_citation_verifier

            verifier = get_citation_verifier()

            if verifier:

                verified_cits = verifier.verify_text_citations(sum_res.get("markdown_result", ""))

                cit_list = verified_cits.get("citations", []) if isinstance(verified_cits, dict) else (verified_cits or [])
                if cit_list:

                    render_citation_quick_cards(cit_list, key_prefix="sum_verified_cits")

        except Exception:

            pass



        st.divider()

        st.subheader("🔗 摘要成果一鍵轉化為司律考卷戰力：")

        s_act1, s_act2, s_act2_pdf, s_act3, s_act4 = st.columns([1, 1, 1, 1, 1])

        clean_act_title = re.sub(r'[^0-9a-zA-Z\u4e00-\u9fa5]', '_', active_title)[:15]

        with s_act1:

            st.download_button(

                "📥 下載 Markdown",

                data=sum_res.get("markdown_result", ""),

                file_name=f"AI摘要_{clean_act_title}.md",

                mime="text/markdown",

                width="stretch"

            )

        with s_act2:

            docx_bytes = None

            try:

                summarizer_eng = get_judgment_summarizer()

                if summarizer_eng:

                    docx_bytes = summarizer_eng.generate_summary_docx(sum_res)

            except Exception:

                pass

            if docx_bytes:

                st.download_button(

                    "📄 下載 Word (.docx)",

                    data=docx_bytes,

                    file_name=f"AI裁判精鍊_{clean_act_title}.docx",

                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",

                    width="stretch"

                )

            else:

                st.button("📄 Word 暫無法匯出", disabled=True, width="stretch", help="無法建立 Word 檔案，請確認摘要內容非空或稍後重試")

        with s_act2_pdf:

            pdf_bytes = None

            try:

                summarizer_eng = get_judgment_summarizer()

                if summarizer_eng:

                    pdf_bytes = summarizer_eng.generate_summary_pdf(sum_res)

            except Exception:

                pass

            if pdf_bytes:

                st.download_button(

                    "📕 下載 PDF (.pdf)",

                    data=pdf_bytes,

                    file_name=f"AI裁判精鍊_{clean_act_title}.pdf",

                    mime="application/pdf",

                    width="stretch"

                )

            else:

                st.button("📕 PDF 暫無法匯出", disabled=True, width="stretch", help="無法建立 PDF 檔案，請確認摘要內容或字型環境")

        with s_act3:

            if st.button("📝 帶入試卷評分", width="stretch", key="btn_sum_to_eval"):

                st.session_state["question_text_content"] = f"【核心爭點題目】：\n請就【{active_title}】之案例事實與爭點深入申論其法律效果與實務見解。"

                st.session_state["rubric_text_content"] = sum_res.get("markdown_result", "")

                st.session_state["imported_from_bank_label"] = f"AI裁判摘要標準【{active_title[:15]}】"

                st.session_state["app_mode"] = MODE_EVAL; st.session_state["nav_sidebar_radio_mode"] = MODE_EVAL

                st.rerun()

        with s_act4:

            if st.button("📖 帶入高分擬答", width="stretch", key="btn_sum_to_ans"):

                m4_q_text = f"請就【{active_title}】所涉及之核心法律爭點，依 IRAC 架構撰寫標準高分擬答。"

                navigate_to(
                    MODE_ANS,
                    pending_widgets={"m4_text_area_input": m4_q_text},
                    extra_state={"m4_target_question": m4_q_text},
                )



    # 批次匯入司法院開放資料擴充大庫區塊（僅限開發者模式開啟）
    if is_developer():
        st.divider()
        with st.expander("📦 裁判資料庫擴充與管理", expanded=False):
            render_judgements_ingest_view()





# ----------------- 模式 8: 智慧六法 -----------------

elif app_mode == MODE_SIX_CODES or any(k in app_mode for k in ["六法", "法條"]):

    st.header("⚖️ 智慧六法與條文爭點標註系統")

    _sc_stats = get_cached_home_corpus_stats()
    _sc_laws = _sc_stats.get("laws", 0)
    _sc_arts = _sc_stats.get("articles", 0)
    _sc_ords = _sc_stats.get("orders_count", 0)
    st.write(f"全面收錄全台 **{_sc_laws:,} 部國家法律與法規命令（核心高頻條文庫共 {_sc_arts:,} 條，另貫穿 {_sc_ords:,} 部中央行政命令與施行細則）及權威行政函釋**，直接在條文下方完整串接**條文結構**、**立法理由與沿革**、**憲判字/最高法院大法庭權威裁判**、**學說肯否二說**、**法規命令施行細則全文點閱**、**主管機關權威函釋**及**考生個人手寫讀書筆記**！")



    # 1. 導航選擇列

    col_b, col_l, col_q = st.columns([1, 1, 2])

    with col_b:

        branch_options = list(SIX_CODES_TAXONOMY.keys())

        default_br = st.session_state.get("six_codes_branch", branch_options[0])

        br_idx = branch_options.index(default_br) if default_br in branch_options else 0

        selected_branch = st.selectbox("1. 選擇法學門類：", branch_options, index=br_idx, key=f"sel_br_widget_{default_br}")

        st.session_state["six_codes_branch"] = selected_branch

    with col_l:

        available_laws = get_laws_in_branch(selected_branch)

        default_law = st.session_state.get("six_codes_law", available_laws[0] if available_laws else "")

        law_idx = available_laws.index(default_law) if default_law in available_laws else 0

        selected_law = st.selectbox("2. 選擇法典名稱：", available_laws, index=law_idx, key=f"sel_law_widget_{default_law}")

        st.session_state["six_codes_law"] = selected_law

    with col_q:

        default_kw = st.session_state.get("six_codes_search_kw", "")

        search_kw = st.text_input(
            "3. 搜尋條號（如 184、19、64、759-1）或條文關鍵字：",
            value=default_kw,
            key=f"six_codes_search_kw_input_{st.session_state.get('six_codes_kw_rev', 0)}",
        )
        parent_candidate = ""
        if "selected_law" in locals() and selected_law:
            if "專利" in selected_law: parent_candidate = "專利法"
            elif "商標" in selected_law: parent_candidate = "商標法"

            elif "著作" in selected_law: parent_candidate = "著作權法"

            elif "勞動" in selected_law or "請假" in selected_law: parent_candidate = "勞動基準法"



        if parent_candidate:

            bc_col1, bc_col2 = st.columns([3, 1])

            with bc_col1:

                st.info(f"📘 您目前正在研讀法規命令/施行細則：**《{selected_law}》**（授權母法為【{parent_candidate}】）")

            with bc_col2:

                if st.button(f"🔙 返回母法【{parent_candidate}】", width="stretch"):

                    st.session_state["six_codes_law"] = parent_candidate

                    st.session_state["six_codes_search_kw"] = ""

                    st.session_state["six_codes_kw_rev"] = st.session_state.get("six_codes_kw_rev", 0) + 1

                    st.rerun()



    # 完整法律/法規命令立法沿革與歷次修正紀錄 (共 XX 次修正公報)

    law_hist_info = get_law_legislative_history(selected_law)

    total_amendments = law_hist_info.get("total_amendments", 0)

    timeline = law_hist_info.get("timeline", [])



    if total_amendments > 0:

        first_date = timeline[0].get("date", "") if timeline else ""

        latest_date = timeline[-1].get("date", "") if timeline else ""

        date_summary = f"（{first_date} 制定公布 ➔ {latest_date} 最新修正）" if first_date and latest_date else ""

        with st.expander(f"📜 【{selected_law}】完整立法沿革與歷次修正公報 ｜ 🏛️ 共歷經 {total_amendments} 次制定/修正公布 {date_summary}", expanded=False):

            st.markdown(f"#### 📜 《{selected_law}》法定沿革與歷次修正公報資料庫")

            st.caption(f"法規類別：`{law_hist_info.get('category', '全國法規')}` ｜ 法規性質：`{law_hist_info.get('type', '法律')}` ｜ 全國法規代碼 (PCode)：`{law_hist_info.get('pcode', 'N/A')}`")



            hist_kw = st.text_input(f"在《{selected_law}》歷次沿革公報中搜尋（如年份、條號、總統令號、修正要點）：", key=f"hist_kw_{selected_law}")

            filtered_timeline = timeline

            if hist_kw:

                filtered_timeline = [t for t in timeline if hist_kw in t.get("content", "") or hist_kw in t.get("date", "") or hist_kw in t.get("decree", "")]

                st.caption(f"找到 {len(filtered_timeline)} 筆符合「{hist_kw}」之修正紀錄：")



            with st.container(height=350):

                for t in reversed(filtered_timeline):

                    seq_badge = f"第 {t['seq']} 次修正" if t['seq'] > 1 else "制定發布"

                    st.markdown(f"**🏷️ 【{seq_badge}】📅 {t['date']} ｜ {t['decree']} ｜ `{t['action']}`**")

                    st.info(t['content'])

                    st.markdown("---")



    # 跨部會中央主管機關行政函釋快速檢索專區

    with st.expander("🏛️ 中央主管機關行政函釋（經濟部/智財局/金管會/法務部/勞動部/財政部）跨部會速查庫 (已收錄 600+ 則)", expanded=False):

        st.markdown("全面收錄中央主管機關之具拘束力行政指導、令函與重要解釋。您可直接依主管部會或關鍵字查詢：")

        all_rulings_pool = get_all_administrative_rulings()

        agencies_filter = ["全部機關", "經濟部商業司", "經濟部商業發展署", "經濟部智慧財產局", "金融監督管理委員會", "法務部", "勞動部", "財政部賦稅署"]

        c_a1, c_a2 = st.columns([1, 2])

        with c_a1:

            sel_agency = st.selectbox("主管機關篩選：", agencies_filter, key="browse_agency_filter")

        with c_a2:

            search_ruling_kw = st.text_input("輸入函釋字號、法條或關鍵字（如：大同條款、生成式AI、內線交易、合理保密措施...）：", key="browse_ruling_kw")



        filtered_rulings = all_rulings_pool

        if sel_agency != "全部機關":

            filtered_rulings = [r for r in filtered_rulings if sel_agency in r.get("agency", "")]

        if search_ruling_kw:

            filtered_rulings = [r for r in filtered_rulings if search_ruling_kw in r.get("doc_number", "") or search_ruling_kw in r.get("title", "") or search_ruling_kw in r.get("holding", "") or search_ruling_kw in r.get("law_name", "")]



        st.caption(f"共篩選出 **{len(filtered_rulings)} 筆** 主管機關行政函釋：")
        if len(filtered_rulings) > 50:
            st.caption("⚠️ 為維持頁面流暢，僅顯示前 50 筆；請使用上方機關篩選或關鍵字縮小查詢範圍。")

        with st.container(height=350):

            for r in filtered_rulings[:50]:

                st.markdown(f"**🏢 【{r.get('agency')}】`{r.get('doc_number')}` ｜ {r.get('law_name')} {r.get('article_target', '')}**")
                st.markdown(f"**🌟 {r.get('title')}** (📅 {r.get('date')})")
                if r.get("exam_point_hint"):
                    st.caption(f"✍️ **國考作答提示：** {r.get('exam_point_hint')}")
                st.markdown("---")

    matched_articles = search_articles(keyword=search_kw, selected_law=selected_law, selected_branch=selected_branch)
    st.markdown(f"**📚 當前檢索結果**：共找到 **{len(matched_articles)}** 條條文")

    if not matched_articles:
        st.info("查無符合條文，請嘗試更換條號數字或搜尋關鍵字。")
    else:
        cached_law_key_regs = get_law_key_regulations(selected_law)
        cached_law_matching_orders = []
        try:
            _cre = get_cross_reference_engine()
            if _cre:
                cached_law_matching_orders = _cre.search_administrative_orders(selected_law, limit=5)
        except Exception:
            pass

        display_limit = st.session_state.get("six_codes_display_limit", 5) if not search_kw else st.session_state.get("six_codes_search_limit", 15)
        articles_to_render = matched_articles[:display_limit]

        for idx, art in enumerate(articles_to_render):
            lname = art.get("law_name", "")
            ano = art.get("article_no", "")
            content = art.get("content", "")

            anno = get_article_annotations(law_name=lname, article_no=ano, content=content)
            precedents = anno.get("precedents", [])
            notes = anno.get("notes", [])

            # 整合預載之核心法規命令（優先使用法規級快取）

            raw_key_regs = cached_law_key_regs if lname == selected_law else get_law_key_regulations(lname)

            raw_mapped_orders = anno.get("orders", [])



            key_regulations = []

            seen_reg_names = set()

            for r in raw_key_regs:

                r_name = r.get("name")

                if r_name and r_name not in seen_reg_names:

                    seen_reg_names.add(r_name)

                    key_regulations.append(r)



            for o in raw_mapped_orders:

                o_name = o.get("name")

                if o_name and o_name not in seen_reg_names:

                    seen_reg_names.add(o_name)

                    o_arts = o.get("articles", [])

                    key_regulations.append({

                        "name": o_name,

                        "type": o.get("type", "法規命令"),

                        "desc": o.get("desc", ""),

                        "article_count": o.get("articles_count", len(o_arts)),

                        "articles": o_arts,

                        "details": {

                            "name": o_name,

                            "category": o.get("category", "中央行政部會"),

                            "modified_date": o.get("modified_date", ""),

                            "url": "",

                            "total_articles": len(o_arts),

                            "articles": [{"no": a.get("article_no", ""), "content": a.get("content", "")} for a in o_arts]

                        } if o_arts else get_regulation_full_details(o_name)

                    })



            admin_rulings = anno.get("admin_rulings", []) or get_admin_rulings_for_article(lname, ano)



            legis_data = anno.get("legislative_details", {}) or get_article_legislative_details(lname, ano, content)

            curated_amends = legis_data.get("curated_amendments", [])

            timeline_hits = legis_data.get("timeline_hits", [])

            total_amends_display = max(len(curated_amends), len(timeline_hits))

            is_initial_enactment = legis_data.get("is_initial_enactment", False) or (total_amends_display == 0) or (total_amends_display == 1 and timeline_hits and ("制定" in timeline_hits[0].get("action", "") or timeline_hits[0].get("seq") == 1))

            

            if is_initial_enactment or total_amends_display == 0:

                badge_legis = " ｜ 🕰️ 制定(未曾修正)"

                legis_tag = "0修·現行法"

                badge_legis_text = "制定公布（自制定迄今未曾修法，歷久彌新）"

            else:

                badge_legis = f" ｜ 🕰️ 沿革({total_amends_display}修)"

                legis_tag = f"{total_amends_display}修"

                badge_legis_text = f"{total_amends_display} 次修法對照"



            questions = anno.get("questions", [])

            handouts = anno.get("handouts", [])



            combined_materials = handouts + notes



            badge_amend = " ｜ 🆕修法" if art.get("is_latest_amendment") else ""

            badge_prec = f" ｜ 🏛️判解({len(precedents)})" if precedents else ""

            badge_orders_rulings = f" ｜ 📋法規({len(key_regulations)})·函釋({len(admin_rulings)})" if (key_regulations or admin_rulings) else ""

            badge_materials = f" ｜ 📘筆記({len(combined_materials)})" if combined_materials else ""



            clean_ano_num = normalize_article_no(ano) or str(ano).strip()
            ano_disp = f"第 {clean_ano_num} 條" if clean_ano_num else str(ano)
            _freq_info = {}
            badge_freq = ""
            try:
                from views.six_codes_study_tools import get_article_exam_frequency
                _freq_info = get_article_exam_frequency(lname, clean_ano_num)
                if _freq_info.get("tier"):
                    badge_freq = f" ｜ {_freq_info['tier']}({_freq_info['count']}次)"
            except Exception:
                _freq_info = {}

            exp_label = f"📖 【{lname} {ano_disp}】{badge_freq}{badge_amend}{badge_prec}{badge_orders_rulings}{badge_legis}{badge_materials}"

            if st.toggle(exp_label, value=bool(idx < 2 or art.get("is_latest_amendment")), key=f"tgl_six_art_card_{lname}_{clean_ano_num}_{idx}"):

                if art.get("is_latest_amendment"):

                    _esc_mod_date = html.escape(str(art.get("modified_date") or "最新公布"), quote=True)

                    st.markdown(

                        f'<div style="background: rgba(16, 185, 129, 0.08); border: 1px solid rgba(16, 185, 129, 0.3); border-radius: 6px; padding: 6px 14px; margin-bottom: 8px; color: #065f46; font-size: 0.9rem; font-weight: 600;">'

                        f'🆕 立法院最新修正公布條文（施行日期：{_esc_mod_date} ｜ 官方修正理由與對照請參見「立法理由與修法沿革」頁籤）</div>',

                        unsafe_allow_html=True

                    )



                # 📜 條文核心本文：以高階法學排版呈現（段落項款縮排、但書與準用高亮，徹底防禦第第與條條重複）

                _cloze_on = st.toggle("🧠 考前挖空默背模式", value=False, key=f"tgl_cloze_{lname}_{clean_ano_num}_{idx}")
                if _cloze_on:
                    try:
                        from views.six_codes_study_tools import render_cloze_article_html
                        st.markdown(render_cloze_article_html(content, f"【{lname} {ano_disp}】"), unsafe_allow_html=True)
                    except Exception:
                        st.markdown(render_formatted_article_html(content, f"📜 【{lname} {ano_disp}】現行有效條文全文"), unsafe_allow_html=True)
                else:
                    st.markdown(render_formatted_article_html(content, f"📜 【{lname} {ano_disp}】現行有效條文全文"), unsafe_allow_html=True)
                if _freq_info.get("exams"):
                    with st.expander(f"🎯 歷年考過【{lname} {ano_disp}】之真題反查（共 {_freq_info['count']} 題）", expanded=False):
                        for _ex in _freq_info["exams"][:5]:
                            st.markdown(f"- **[{_ex['year']}年] {_ex['school']}｜{_ex['subject']}**：{_ex['snippet']}…")

                render_clickable_legal_entities(content, key_prefix=f"six_art_{idx}_sticky")

                _bar_issues = anno.get("bar_exam_issues", [])
                if _bar_issues:
                    with st.expander(f"🎯 高頻考點與爭點 ({len(_bar_issues)})", expanded=False):
                        for _bi_idx, _bi in enumerate(_bar_issues[:8]):
                            _bi_txt = _bi.get("issue") or _bi.get("topic") or str(_bi)
                            _bi_col1, _bi_col2 = st.columns([4, 1])
                            with _bi_col1:
                                st.markdown(f"- **{_bi.get('topic', '')}**：{_bi_txt}")
                            with _bi_col2:
                                if st.button("💬 爭點問答", key=f"btn_bi_qa_{idx}_{_bi_idx}", width="stretch"):
                                    _q_bi = f"請剖析【{lname} {ano_disp}】爭點：{_bi_txt}"
                                    navigate_to(
                                        MODE_QA,
                                        pending_widgets={"txt_unified_law_search": _q_bi},
                                        extra_state={"current_qa_question_input": _q_bi, "qa_auto_run_trigger": True},
                                    )



                # ⚡ 條文專屬快捷工具列 (Quick Action Bar：複製條文、全國法規、立法院、司法院、憲法法庭、法源法律網)
                tbar1, tbar2, tbar3, tbar4, tbar5, tbar6 = st.columns([1.1, 1.1, 1.1, 1.1, 1.1, 1.1])
                with tbar1:
                    clean_copy_text = f"《{lname}》{ano_disp}：\n{content}"
                    with st.popover("📋 複製條文", width="stretch"):
                        st.caption("點選右上角圖示或框內反白即可一鍵複製標準法條引註格式：")
                        st.code(clean_copy_text, language="text")
                with tbar2:
                    st.link_button("📜 全國法規", get_moj_article_url(lname, clean_ano_num), width="stretch", help="直通法務部全國法規資料庫官方條文")
                with tbar3:
                    st.link_button("🏛️ 立院公報", get_ly_article_url(lname, clean_ano_num), width="stretch", help="直通立法院法律系統三讀審查與歷次公報")
                with tbar4:
                    st.link_button("⚖️ 司法院判解", get_judicial_article_url(lname, clean_ano_num), width="stretch", help="直通司法院法學檢索系統查詢本條文裁判")
                with tbar5:
                    st.link_button("🏛️ 憲法法庭", get_constitutional_article_url(lname, clean_ano_num), width="stretch", help="直通憲法法庭裁判及大法官解釋庫")
                with tbar6:
                    lawbank_query_url = f"https://www.lawbank.com.tw/treatise/plink.aspx?keyword={urllib.parse.quote(lname + ano_disp)}"
                    st.link_button("🌐 法源法律網", lawbank_query_url, width="stretch", help="外部直連法源法律網檢索本條文裁判與法學論文")

                st.markdown("---")



                # 🌟 人性化六法頁籤：將「修法沿革」單獨開闢為獨立專屬欄位，其餘項目全面支援可收合

                tab_prec, tab_orders_rulings, tab_intent, tab_history, tab_materials, tab_ai = st.tabs([

                    f"🏛️ 司法判解 ({len(precedents)})",

                    f"📋 行政函釋與法規 ({len(key_regulations)}規·{len(admin_rulings)}函)",

                    f"📜 立法理由 ({ '有' if (legis_data.get('legislative_intent') or legis_data.get('summary_reasons') or legis_data.get('enactment_card') or art.get('amendment_reason')) else '0' })",

                    f"📅 修法沿革 ({legis_tag})",

                    f"📘 講義筆記 ({len(combined_materials)})",

                    "🤖 AI 釋析"

                ])



                with tab_prec:

                    # 1. 動態合併跨庫實務裁判與權威判解庫

                    all_prec_pool = []

                    seen_p_cases = set()



                    # A. 標註判解

                    for p in precedents:

                        cid = p.get("case_id") or p.get("title") or ""

                        if cid and cid not in seen_p_cases:

                            seen_p_cases.add(cid)

                            all_prec_pool.append({

                                "case_id": p.get("case_id", cid),

                                "court": p.get("court") or ("憲法法庭" if "憲" in cid else "最高法院"),

                                "level": p.get("level", "裁判要旨"),

                                "date": p.get("date", "經典判解"),

                                "title": p.get("title", cid),

                                "holding": p.get("holding") or p.get("title") or p.get("issue") or "",

                                "laws_cited": p.get("laws_cited", f"{lname} {ano_disp}"),

                                "scholarly_views": p.get("scholarly_views", ""),

                                "exam_application_hint": p.get("exam_application_hint", ""),

                                "official_url": p.get("official_url", "https://judgment.judicial.gov.tw/FJUD/default.aspx")

                            })



                    # B. 若標註階段尚未收錄足夠實務裁判，僅於 precedents 為空時補充查詢一次（避免 N+1 重複查詢）
                    if not all_prec_pool:
                        try:
                            cre_engine = get_cross_reference_engine()
                            if cre_engine:
                                extra_judgments = cre_engine.get_landmark_judgments_for_statute(lname, ano, limit=30)
                                for sj in extra_judgments:
                                    s_cid = sj.get("case_id") or sj.get("title") or ""
                                    if s_cid and s_cid not in seen_p_cases:
                                        seen_p_cases.add(s_cid)
                                        all_prec_pool.append({
                                            "case_id": s_cid,
                                            "court": sj.get("court", "最高法院"),
                                            "level": sj.get("level", "實務精選"),
                                            "date": sj.get("date", "最新判解"),
                                            "title": sj.get("title", s_cid),
                                            "holding": sj.get("holding", ""),
                                            "laws_cited": sj.get("laws_cited", f"{lname} {ano_disp}"),
                                            "scholarly_views": sj.get("scholarly_views", ""),
                                            "exam_application_hint": sj.get("exam_application_hint", ""),
                                            "official_url": sj.get("official_url", "https://judgment.judicial.gov.tw/FJUD/default.aspx")
                                        })
                        except Exception:
                            pass



                    # 2. 檢索、審級分類篩選與排序控制列（比照七法 Lawsnote 與法律人 Lawman）

                    f_col1, f_col2, f_col3 = st.columns([2, 1.2, 1.2])

                    with f_col1:

                        prec_search_kw = st.text_input(

                            f"🔍 在本條判解中即時搜尋：",

                            placeholder="輸入字號（如 108台上大1636）、要旨或爭點關鍵詞...",

                            key=f"prec_search_kw_{idx}"

                        )

                    with f_col2:

                        court_filter_opts = ["全部審級", "憲判字 / 大法官解釋", "最高法院 大法庭/判例", "最高法院 裁判", "高等法院", "地方法院"]

                        sel_court_filter = st.selectbox("審級篩選：", court_filter_opts, key=f"prec_court_{idx}")

                    with f_col3:

                        sort_opts = ["🏆 權威層級優先", "📅 裁判日期（新至舊）", "📅 裁判日期（舊至新）"]

                        sel_sort = st.selectbox("排序方式：", sort_opts, key=f"prec_sort_{idx}")



                    # 3. 執行篩選

                    filtered_precs = list(all_prec_pool)

                    if prec_search_kw and prec_search_kw.strip():

                        skw = prec_search_kw.strip().lower()

                        filtered_precs = [

                            p for p in filtered_precs

                            if skw in p.get("case_id", "").lower()

                            or skw in p.get("holding", "").lower()

                            or skw in str(p.get("laws_cited", "")).lower()

                            or skw in p.get("title", "").lower()

                            or skw in p.get("court", "").lower()

                        ]



                    if sel_court_filter != "全部審級":

                        if "憲" in sel_court_filter:

                            filtered_precs = [p for p in filtered_precs if any(k in p.get("case_id", "") or k in p.get("level", "") or k in p.get("court", "") for k in ["憲", "釋字", "大法官"])]

                        elif "大法庭" in sel_court_filter:

                            filtered_precs = [p for p in filtered_precs if any(k in p.get("case_id", "") or k in p.get("level", "") for k in ["大字", "大法庭", "判例", "民刑庭總會"])]

                        elif "最高法院" in sel_court_filter:

                            filtered_precs = [p for p in filtered_precs if "最高" in p.get("court", "") or "台上" in p.get("case_id", "") or "台抗" in p.get("case_id", "")]

                        elif "高等法院" in sel_court_filter:

                            filtered_precs = [p for p in filtered_precs if any(k in p.get("court", "") or k in p.get("case_id", "") for k in ["高等", "上字", "上易", "抗字"])]

                        elif "地方法院" in sel_court_filter:

                            filtered_precs = [p for p in filtered_precs if any(k in p.get("court", "") or k in p.get("case_id", "") for k in ["地方法院", "訴字", "簡字", "簡上"])]



                    # 4. 執行排序

                    if sel_sort == "🏆 權威層級優先":

                        def _authority_score(p):

                            cid = p.get("case_id", "") + p.get("level", "")

                            if "憲判" in cid or "釋字" in cid: return 100

                            if "大法庭" in cid or "大字" in cid: return 90

                            if "判例" in cid or "總會決議" in cid: return 80

                            if "最高法院" in p.get("court", "") or "台上" in cid: return 70

                            if "高等法院" in p.get("court", ""): return 50

                            return 30

                        filtered_precs.sort(key=_authority_score, reverse=True)

                    elif sel_sort == "📅 裁判日期（新至舊）":

                        filtered_precs.sort(key=lambda p: str(p.get("date", "")), reverse=True)

                    elif sel_sort == "📅 裁判日期（舊至新）":

                        filtered_precs.sort(key=lambda p: str(p.get("date", "")))



                    st.caption(f"🏛️ 檢索篩選結果：共 **{len(filtered_precs)}** 則權威裁判（已跨庫關聯判例、大法庭與最新判決）")



                    if filtered_precs:
                        try:
                            from views.six_codes_study_tools import annotate_precedent_evolution
                            _evo_map = {
                                (ep.get("case_id") or ep.get("title") or ""): ep.get("evolution_badge", "")
                                for ep in annotate_precedent_evolution(filtered_precs)
                            }
                        except Exception:
                            _evo_map = {}

                        for p_idx, p in enumerate(filtered_precs[:25]):

                            p_cid = p.get("case_id", "")

                            p_court = p.get("court", "最高法院")

                            p_level = p.get("level", "裁判要旨")

                            p_date = p.get("date", "")

                            p_holding = p.get("holding", "")
                            # 針對大法庭裁定進行官方權威主文與理由無縫補強
                            if not p_holding or p_holding == p.get("title") or "未停止適用" in p_holding:
                                try:
                                    from landmark_grand_chamber_engine import get_grand_chamber_holding
                                    gc_holding = get_grand_chamber_holding(p_cid)
                                    if gc_holding:
                                        p_holding = gc_holding
                                except Exception:
                                    pass

                            p_laws = p.get("laws_cited", "")
                            # 動態深度萃取裁判使用之所有關聯法條（精準解析 OpenData 碎片為優雅徽章）
                            combined_laws = []
                            if p_laws:
                                try:
                                    from legal_cross_reference_engine import format_statute_citations_display
                                    combined_laws.extend(format_statute_citations_display(p_laws))
                                except Exception:
                                    if isinstance(p_laws, list):
                                        combined_laws.extend([str(x).strip() for x in p_laws if str(x).strip() and not str(x).strip().isdigit() and str(x).strip() not in ['第', '條']])
                                    else:
                                        combined_laws.extend([x.strip() for x in str(p_laws).split("、") if x.strip()])
                            if p_holding:
                                try:
                                    from legal_cross_reference_engine import extract_statute_citations_from_text
                                    extracted = extract_statute_citations_from_text(p_holding)
                                    for ex in extracted:
                                        canon = ex.get("canonical", "")
                                        if canon and canon not in combined_laws:
                                            combined_laws.append(canon)
                                except Exception:
                                    pass

                            p_disp = p_cid if p_cid.startswith(p_court) else f"{p_court} {p_cid}"
                            _evo_b = _evo_map.get(p_cid, "")
                            _evo_sfx = f" ｜ {_evo_b}" if _evo_b and _evo_b != "📄 實務裁判參考" else ""
                            card_title = f"📌 【{p_level}】`{p_disp}` ｜ 📅 {p_date}{_evo_sfx}"

                            with st.expander(card_title, expanded=(p_idx == 0)):
                                st.info(f"**核心裁判要旨 / 主文：**\n{p_holding}")

                                if combined_laws:
                                    law_chips_html = "".join([f'<span style="background: rgba(37,99,235,0.08); color: #1d4ed8; padding: 3px 10px; border-radius: 6px; border: 1px solid rgba(37,99,235,0.25); font-size: 0.84rem; font-weight: 600; margin-right: 8px; margin-bottom: 6px; display: inline-block;">📖 {html.escape(str(law_item), quote=True)}</span>' for law_item in combined_laws[:12]])
                                    st.markdown(f'<div style="margin: 8px 0;"><b>📋 本裁判引用法條依據（共 {len(combined_laws)} 條）：</b><br>{law_chips_html}</div>', unsafe_allow_html=True)



                                if p.get("scholarly_views"):

                                    st.caption(f"📚 **學說實務對比：** {p['scholarly_views']}")

                                if p.get("exam_application_hint"):

                                    st.success(f"✍️ **國考作答指示：** {p['exam_application_hint']}")



                                # 4 大實務行動按鈕

                                b_col1, b_col2, b_col3, b_col4 = st.columns([1.2, 1.2, 1.2, 1])

                                with b_col1:

                                    if st.button("⚡ AI 深度精鍊", key=f"btn_prec_sum_{idx}_{p_idx}", width="stretch"):

                                        st.session_state["sum_citation_search"] = p_cid

                                        st.session_state["citation_rev"] = st.session_state.get("citation_rev", 0) + 1

                                        st.session_state["sum_input_title"] = p_cid

                                        st.session_state["sum_input_text"] = p_holding

                                        st.session_state.pop("last_ai_sum_res", None)

                                        st.session_state["app_mode"] = MODE_SUMMARIZER

                                        st.session_state["nav_sidebar_radio_mode"] = MODE_SUMMARIZER

                                        st.rerun()

                                with b_col2:

                                    if st.button("🔍 另開法學研究頁", key=f"btn_prec_research_{idx}_{p_idx}", width="stretch"):

                                        navigate_to(
                                            MODE_SEARCH,
                                            sub_mode=M5_SUB_UNIFIED_CORPUS,
                                            extra_state={
                                                "ai_query_input_text": f"{p_cid} 裁判要旨與爭點研析",
                                                "lp_search_query": p_cid,
                                                "lb_input_statute": f"{lname} {ano_disp}",
                                            },
                                        )

                                with b_col3:

                                    if st.button("🌿 查看審級歷程", key=f"btn_prec_appeal_{idx}_{p_idx}", width="stretch"):

                                        navigate_to(
                                            MODE_SEARCH,
                                            sub_mode=M5_SUB_APPEAL_CHAIN,
                                            pending_widgets={"inp_history_case_id": p_cid},
                                            extra_state={"target_history_case_id": p_cid},
                                        )

                                with b_col4:

                                    st.link_button("🔗 司法院原文", p.get("official_url", "https://judgment.judicial.gov.tw/FJUD/default.aspx"), width="stretch")

                    else:

                        st.info("查無符合篩選條件之司法裁判，請更換關鍵字或審級篩選。")

                with tab_orders_rulings:

                    st.markdown("#### 📋 授權法規命令與主管機關函釋")

                    st.caption("授權法規命令/細則全文點閱、主管機關行政指導與令函解釋：")

                    try:

                        matching_orders = cached_law_matching_orders if lname == selected_law else (get_chorder_regulations_map().get(lname, []))

                        if matching_orders:

                            with st.expander(f"📋 全國行政法規命令庫中關聯部會規範（共 {len(matching_orders)} 部行政命令與要點）", expanded=False):

                                for mo in matching_orders:

                                    st.markdown(f"**📜 《{mo.get('name')}》** ｜ 主管機關：`{mo.get('category')}` ｜ 最新修正：`{mo.get('date')}`")

                                    if mo.get("snippet"):

                                        st.caption(f"要旨：{mo.get('snippet')}")

                                    if mo.get("url"):

                                        st.link_button("🌐 全國法規資料庫官方全文", mo.get("url"), width="stretch")

                                    st.markdown("---")

                    except Exception:

                        pass

                    st.markdown("##### 📘 一、授權法規命令與細則全文")

                    if key_regulations:

                        st.caption("已串接行政院及主管部會發布之法規命令與細則全文。點擊下方各命令卡片即可展開閱讀完整條文：")

                        for r_idx, reg in enumerate(key_regulations):

                            reg_name = reg["name"]

                            reg_type = reg["type"]

                            reg_desc = reg["desc"]

                            art_count = reg.get("article_count", 0)

                            reg_details = reg.get("details")

                            badge_count = f"共 {art_count} 條全文" if art_count > 0 else "施行細則"

                            with st.expander(f"📘 《{reg_name}》 (`{reg_type}`) ｜ 📚 {badge_count}", expanded=(r_idx == 0 and idx == 0)):

                                st.markdown(f"**規範主旨/適用範圍**：\n{reg_desc}")

                                if reg.get("key_articles_hint"):

                                    st.info(f"💡 **國考與實務核心考點條文**：\n{reg['key_articles_hint']}")

                                raw_arts = (reg_details.get("articles") if reg_details else None) or reg.get("articles", [])

                                arts = []

                                for a in raw_arts:

                                    a_no = a.get("no") or a.get("article_no") or ""

                                    a_c = a.get("content") or ""

                                    if a_no or a_c:

                                        arts.append({"no": a_no, "content": a_c})

                                if arts:

                                    st.markdown(f"##### 📖 《{reg_name}》條文全文點閱系統 (共收錄 {len(arts)} 條)")

                                    read_mode = st.radio(

                                        f"條文檢視模式 ({reg_name})：",

                                        ["🔍 依條號選取詳細研讀", "📜 展開瀏覽全法規所有條文", "🔎 條文內關鍵字搜尋"],

                                        horizontal=True,

                                        key=f"rad_order_mode_{idx}_{r_idx}"

                                    )

                                    if read_mode == "🔍 依條號選取詳細研讀":

                                        art_options = [f"{a['no']} ｜ {a['content'][:30]}..." if len(a['content']) > 30 else f"{a['no']} ｜ {a['content']}" for a in arts]

                                        sel_ord_art = st.selectbox("選擇欲研讀之條號：", art_options, key=f"sel_ord_art_{idx}_{r_idx}")

                                        sel_art_idx = art_options.index(sel_ord_art)

                                        sel_a = arts[sel_art_idx]

                                        st.markdown(render_formatted_article_quote(sel_a['content'], f"📜 《{reg_name}》{sel_a['no']}"), unsafe_allow_html=True)

                                    elif read_mode == "📜 展開瀏覽全法規所有條文":

                                        with st.container(height=350):

                                            for a in arts:

                                                st.markdown(render_formatted_article_quote(a['content'], f"📜 {a['no']}"), unsafe_allow_html=True)

                                                st.markdown("---")

                                    elif read_mode == "🔎 條文內關鍵字搜尋":

                                        sub_kw = st.text_input(f"輸入在《{reg_name}》內搜尋之文字：", key=f"sub_kw_ord_{idx}_{r_idx}")

                                        if sub_kw:

                                            hit_arts = [a for a in arts if sub_kw in a['no'] or sub_kw in a['content']]

                                            st.caption(f"在《{reg_name}》中找到 {len(hit_arts)} 條包含「{sub_kw}」之條文：")

                                            for a in hit_arts:

                                                st.markdown(render_formatted_article_quote(a['content'], f"📜 {a['no']}"), unsafe_allow_html=True)

                                                st.markdown("---")

                                        else:

                                            st.caption("請輸入關鍵字以即時過濾法規命令條文。")

                                btn_col1, btn_col2 = st.columns([1, 1])

                                with btn_col1:

                                    if st.button(f"📖 在六法主檢索區開啟《{reg_name}》全文", key=f"btn_jump_order_{idx}_{r_idx}", width="stretch"):

                                        st.session_state["six_codes_law"] = reg_name

                                        for br_name, br_laws in SIX_CODES_TAXONOMY.items():

                                            if reg_name in br_laws:

                                                st.session_state["six_codes_branch"] = br_name; break

                                        st.session_state["six_codes_search_kw"] = ""

                                        st.session_state["six_codes_kw_rev"] = st.session_state.get("six_codes_kw_rev", 0) + 1

                                        st.rerun()

                                Dangerously_url = reg_details.get("url") if reg_details else ""

                                with btn_col2:

                                    if Dangerously_url:

                                        st.link_button(f"🌐 前往全國法規資料庫官方查看《{reg_name}》", Dangerously_url, width="stretch")

                    else:

                        st.info("此法規母法目前無直接對應之核心法規命令，或直接以母法本體為規範依據。")

                    st.markdown("##### 🏛️ 二、主管機關權威行政函釋庫（含金管會、法務部、經濟部、勞動部令函）")

                    if admin_rulings:

                        st.caption(f"已收錄主管機關針對本條文發布之重要解釋令函與行政規則（共 {len(admin_rulings)} 則）：")

                        ar_q1, ar_q2 = st.columns([2, 1])

                        with ar_q1:

                            ruling_sub_kw = st.text_input(

                                "🔍 在本條函釋中搜尋：",

                                placeholder="輸入函釋字號、機關、要旨或爭點關鍵詞...",

                                key=f"ruling_sub_kw_{idx}"

                            )

                        with ar_q2:

                            ruling_agencies = ["全部主管機關"] + sorted(list(set([r.get("agency") or r.get("court", "主管機關") for r in admin_rulings])))

                            sel_ruling_agency = st.selectbox("機關篩選：", ruling_agencies, key=f"sel_ruling_agency_{idx}")



                        filtered_admin_rulings = list(admin_rulings)

                        if ruling_sub_kw and ruling_sub_kw.strip():

                            rkw = ruling_sub_kw.strip().lower()

                            filtered_admin_rulings = [

                                r for r in filtered_admin_rulings

                                if rkw in r.get("title", "").lower()

                                or rkw in r.get("holding", "").lower()

                                or rkw in r.get("doc_number", "").lower()

                                or rkw in str(r.get("laws_cited", "")).lower()

                                or rkw in r.get("agency", "").lower()

                            ]

                        if sel_ruling_agency != "全部主管機關":

                            filtered_admin_rulings = [

                                r for r in filtered_admin_rulings

                                if sel_ruling_agency in (r.get("agency") or r.get("court", ""))

                            ]



                        st.caption(f"已篩選出 **{len(filtered_admin_rulings)}** 則主管機關令函：")

                        for ar_i, ar in enumerate(filtered_admin_rulings):

                            r_title = ar.get("title", f"行政函釋第 {ar_i+1} 則")

                            r_court = ar.get("agency") or ar.get("court", "主管機關令函")

                            r_doc_no = ar.get("doc_number", "")

                            r_date = ar.get("date", "")

                            disp_head = f"📜 【{r_court}】`{r_doc_no}` ｜ {r_title}" if r_doc_no else f"📜 【{r_court}】{r_title} ｜ 📅 {r_date}"



                            with st.expander(disp_head, expanded=(ar_i == 0 and len(filtered_admin_rulings) <= 2)):

                                if ar.get("holding"):

                                    st.info(f"**核心行政指導要旨 / 處分意旨：**\n{ar['holding']}")



                                if ar.get("laws_cited"):

                                    st.caption(f"📋 **適用法規依據：** {ar['laws_cited']}")



                                if ar.get("exam_hint"):

                                    st.success(f"✍️ **國考與實務答題指引：** {ar['exam_hint']}")



                                if ar.get("full_analysis") or ar.get("content_analysis"):

                                    st.markdown(f"**機關詳細行政法理釋析：**\n{ar.get('full_analysis') or ar.get('content_analysis')}")



                                c_ar1, c_ar2 = st.columns([1, 1])

                                with c_ar1:

                                    if st.button(f"🔍 帶入法學檢索查詢此函釋", key=f"btn_ar_search_{idx}_{ar_i}", width="stretch"):

                                        navigate_to(
                                            MODE_SEARCH,
                                            sub_mode=M5_SUB_UNIFIED_CORPUS,
                                            pending_widgets={"corpus_search_input_widget": r_doc_no or r_title},
                                            extra_state={"corpus_search_query_val": r_doc_no or r_title, "corpus_trigger_search": True},
                                        )

                                with c_ar2:

                                    if st.button(f"📑 AI 精鍊此函釋", key=f"btn_ar_sum_{idx}_{ar_i}", width="stretch"):

                                        st.session_state["sum_input_title"] = f"{r_court} {r_doc_no} {r_title}"

                                        st.session_state["sum_input_text"] = ar.get("holding", "")

                                        st.session_state["app_mode"] = MODE_SUMMARIZER; st.session_state["nav_sidebar_radio_mode"] = MODE_SUMMARIZER; st.rerun()

                    else:

                        st.info("本機精選函釋庫中目前無直接標註此條文之主管機關令函，您可以點擊下方按鈕線上聯網自動擷取或由 AI 補強行政實務見解。")



                    crawl_btn_key = f"btn_crawl_rulings_{lname}_{clean_ano_num}_{idx}"

                    if is_developer() and st.button(f"🌐 連線主管機關資料庫即時爬取【{lname} {ano_disp}】最新主管機關函釋", key=crawl_btn_key):
                        with st.spinner(f"正在為【{lname} {ano_disp}】檢索主管機關（法務部/金管會/經濟部）最新行政解釋令函..."):
                            try:
                                newly_crawled = crawl_and_synthesize_admin_rulings(lname, clean_ano_num, content)
                                st.session_state[f"crawled_rulings_{lname}_{clean_ano_num}"] = newly_crawled
                                try:
                                    from six_codes_engine import clear_six_codes_cache
                                    clear_six_codes_cache()
                                except Exception:
                                    pass
                                st.success(f"🎉 成功完成檢索與結構化萃取！共取得 {len(newly_crawled)} 則主管機關權威函釋。")
                                st.rerun()
                            except Exception as _crawl_err:
                                st.error(f"主管機關函釋爬取失敗：{_crawl_err}")



                with tab_intent:
                    st.markdown("#### 📜 條文立法意旨與理由")
                    st.caption("立法院官方三讀理由、立法目的、規範架構與司律國考適用要點：")

                    moj_art_url = get_moj_article_url(lname, clean_ano_num)
                    ly_art_url = get_ly_article_url(lname, clean_ano_num)

                    intent = legis_data.get("legislative_intent", "")
                    summary_reasons = legis_data.get("summary_reasons", "")
                    enact_card = legis_data.get("enactment_card") or {}

                    # 1. 簡潔有力：上方僅呈現核心立法意旨導讀（1-2句），絕不佔滿螢幕
                    if intent:
                        st.markdown(f'<div style="background: rgba(16,185,129,0.07); border-left: 4px solid #10b981; padding: 10px 14px; border-radius: 4px; margin-bottom: 12px; font-size: 0.95rem; color: #065f46;"><b>🎯 立法核心意旨與保護法益：</b> {html.escape(str(intent), quote=True)}</div>', unsafe_allow_html=True)
                    elif summary_reasons:
                        st.markdown(f'<div style="background: rgba(59,130,246,0.07); border-left: 4px solid #3b82f6; padding: 10px 14px; border-radius: 4px; margin-bottom: 12px; font-size: 0.95rem; color: #1e40af;"><b>💡 規範重心導讀：</b> {html.escape(str(summary_reasons), quote=True)}</div>', unsafe_allow_html=True)

                    # 2. 立法與修法沿革來源區分（🏛️ 立法院／全國法規資料庫原始沿革 vs 🤖 AI 輔助整理）
                    source_badge = legis_data.get("source_label") or (
                        "🤖 AI 輔助整理（非官方公報原文）" if legis_data.get("is_ai_synthesized")
                        else "🏛️ 立法院／全國法規資料庫原始沿革"
                    )
                    st.caption(f"資料來源標示：`{source_badge}`")
                    with st.expander("📜 【點此展開立法理由整理與沿革說明】", expanded=False):
                        if art.get("is_latest_amendment") and (art.get("amendment_reason") or art.get("exam_points")):
                            st.markdown(f"##### 🆕 【最新公布施行】修正說明（{art.get('modified_date', '最新公布')}）")
                            if art.get("amendment_reason"):
                                st.info(f"📜 **修正理由／說明：**\n{art['amendment_reason']}")
                            if art.get("exam_points"):
                                st.success(f"✍️ **司律國考與實務適用要點：**\n{art['exam_points']}")
                            st.markdown("---")

                        if summary_reasons and summary_reasons != intent:
                            st.markdown(f"**{source_badge}・修法重點整理：**\n{summary_reasons}")

                        if is_initial_enactment or total_amends_display == 0 or not curated_amends:
                            enact_date = enact_card.get("date", "初次制定公布")
                            st.info(f"💡 **本條於{enact_date}後，文字未有紀錄顯示單獨修正。** 直接適用現行有效條文。")
                            if enact_card:
                                st.markdown(f"**📅 制定公布日期**：{enact_card.get('date', enact_date)} ｜ 發布字號：`{enact_card.get('gazette', '依全國法規資料庫沿革')}`")
                                st.markdown(f"**📝 制定緣由與法意旨整理（{source_badge}）**：\n{enact_card.get('reason', '')}")
                                if enact_card.get("exam_impact"):
                                    st.success(f"✍️ **司律國考適用要點**：\n{enact_card.get('exam_impact')}")
                        elif enact_card:
                            st.markdown(f"**📝 初次制定背景整理（{source_badge}）**：\n{enact_card.get('reason', '')}")
                            if enact_card.get("exam_impact"):
                                st.caption(f"✍️ 國考適用要點：{enact_card.get('exam_impact')}")

                    st.markdown("---")

                    st.markdown("##### 🔄 立法理由即時線上擷取與校對覆寫")

                    leg_col1, leg_col2 = st.columns([3, 2])

                    leg_btn_key = f"btn_fetch_legis_{lname}_{clean_ano_num}_{idx}"

                    force_chk_key = f"chk_force_legis_{lname}_{clean_ano_num}_{idx}"

                    with leg_col1:

                        btn_txt = "🔄 立即擷取/重新抓取此條文官方立法理由" if curated_amends else "✨ 線上即時擷取此條文立法理由與修法對照"

                        btn_leg_clicked = st.button(btn_txt, key=leg_btn_key, width="stretch")

                    with leg_col2:

                        force_leg_refresh = st.checkbox("強制重新擷取並覆寫現有快取（內容有誤時打勾）", value=False, key=force_chk_key)

                    fetch_msg_key = f"legis_fetch_result_{lname}_{clean_ano_num}"

                    if btn_leg_clicked:

                        with st.spinner(f"正在為【{lname} {ano_disp}】連線檢索立法院公報與法規資料庫，擷取官方三讀理由、修正對照與立法意旨..."):

                            is_force = force_leg_refresh or (not curated_amends and not intent)

                            succ, result_payload, target_moj_url = fetch_and_cache_article_legislative_details(

                                law_name=lname, article_no=clean_ano_num, content=content, force_refresh=is_force

                            )

                            if succ:

                                st.session_state[fetch_msg_key] = {

                                    "success": True,

                                    "msg": f"🎉 成功擷取【{lname} {ano_disp}】之立法院官方立法理由！已同步固化寫入資料庫，下次調閱將直接秒速載入。"

                                }

                                clear_six_codes_cache(); time.sleep(0.5); st.rerun()

                            else:

                                st.session_state[fetch_msg_key] = {

                                    "success": False,

                                    "msg": f"⚠️ 線上查無本條文之專屬立法理由或擷取失敗（原因：{result_payload}）。",

                                    "url": target_moj_url

                                }

                    if fetch_msg_key in st.session_state:

                        f_res = st.session_state[fetch_msg_key]

                        if f_res.get("success"):

                            st.success(f_res["msg"])

                        else:

                            st.error(f_res["msg"])

                            st.link_button(f"🌐 前往全國法規資料庫查看《{lname} {ano_disp}》官方條文", f_res.get("url", moj_art_url), width="stretch")

                    st.markdown("---")

                    st.markdown("##### 🏛️ 官方立法與條文資料庫直通門戶")

                    col_ext_1, col_ext_2 = st.columns(2)

                    with col_ext_1:

                        st.link_button(f"🏛️ 立法院法律系統《{lname} {ano_disp}》審查與修正理由", ly_art_url, width="stretch")

                    with col_ext_2:

                        st.link_button(f"📜 法務部全國法規資料庫《{lname} {ano_disp}》官方條文", moj_art_url, width="stretch")

                with tab_history:

                    st.markdown("#### 📅 條文修法沿革與新舊條文對照")

                    st.caption("歷次三讀修正之新舊法條文對照、官方公報公布令與規範演進軌跡：")

                    if curated_amends:

                        st.markdown(f"##### ⚖️ 歷次修法理由與新舊條文對照 (共 {len(curated_amends)} 次修正)")

                        for a_idx, amend in enumerate(curated_amends):

                            a_date = amend.get("date", "修法")

                            a_gaz = amend.get("gazette", "")

                            with st.expander(f"📅 【{a_date}】{a_gaz} ｜ 🌟 修正重點對照", expanded=bool(a_idx == 0)):

                                p_text = amend.get("previous_text", "")

                                c_text = amend.get("current_text", "")

                                if p_text or c_text:

                                    st.markdown("**⚖️ 新舊法條文文字對照（分項分款分行完整全文）：**")

                                    col_old, col_new = st.columns(2)

                                    with col_old:

                                        if p_text:

                                            st.markdown(render_formatted_article_quote(p_text, "🕰️ 修正前舊條文（舊法）"), unsafe_allow_html=True)

                                        else:

                                            st.info("*(初次制定公布，舊無此條文)*")

                                    with col_new:

                                        st.markdown(render_formatted_article_quote(c_text or content, "✨ 修正後現行條文（新法）"), unsafe_allow_html=True)

                                reason_title = (
                                    "🤖 AI 輔助整理之修法理由（非官方公報原文）："
                                    if (legis_data.get("is_ai_synthesized") or amend.get("is_curated") is True)
                                    else "🏛️ 立法院／全國法規資料庫原始沿革與修正紀錄："
                                )
                                st.markdown(f"**{reason_title}**")

                                st.info(amend.get("reason", ""))

                                if amend.get("exam_impact"):

                                    st.success(f"""✍️ **司律國考新舊法適用要點**：\n\n{amend.get('exam_impact')}""")

                    else:

                        st.info(f"💡 **《{lname}》{ano_disp}自制定公布以來未曾單獨修正文字**，全文直接適用現行法規。")

                    if timeline_hits:

                        with st.expander(f"🏛️ 查看本條於全法沿革中之歷次修正發布令（共 {len(timeline_hits)} 次）", expanded=False):

                            st.caption("以下為本條於法規歷次修正公報中直接列入修正之公布令：")

                            for h_i, h in enumerate(reversed(timeline_hits)):

                                seq_tag = f"第 {h['seq']} 次修正"

                                st.markdown(f"**🏷️ 【{seq_tag}】📅 {h['date']} ｜ {h['decree']} ｜ `{h['action']}`**")

                                st.caption(h["content"])

                                st.markdown("---")

                    with st.expander("🏛️ 查看全法歷次修正發布令背景紀錄（點擊展開/收合）", expanded=False):

                        st.caption("以下為整部法典歷次修正公布之總統令與院令公報紀錄，供查考修法歷史背景：")

                        full_hist = get_law_legislative_history(lname)

                        tl = full_hist.get("timeline", [])

                        if tl:

                            for entry in reversed(tl):

                                seq_str = f"第 {entry.get('seq', 1)} 次修正" if entry.get("seq", 1) > 1 else "制定發布"

                                st.markdown(f"**🏷️ 【{seq_str}】📅 {entry.get('date', '')} ｜ {entry.get('decree', '')} ｜ `{entry.get('action', '')}`**")

                                st.caption(entry["content"])

                                st.markdown("---")

                        else:

                            st.caption("目前無完整全法沿革公布令紀錄。")

                with tab_materials:
                    if not is_developer():

                        st.markdown("#### 📘 講義與讀書筆記")

                        st.warning("🔒 【版權與隱私保護鎖定】課輔講義與開發者個人手寫讀書筆記僅供授權開發者檢視，一般訪客模式不開放下載或瀏覽原始受保護檔案。您可前往【模式 9：法學筆記】上傳您自己的筆記檔案。")

                    else:

                        st.markdown("#### 📘 講義與讀書筆記")

                        st.caption(f"已將課輔講義、名師授課體系教材與個人手寫筆記全面整合（共 {len(combined_materials)} 份），點擊各卡片即可展開在線閱讀或下載：")

                        for m_idx, mat in enumerate(combined_materials):

                            m_fn = mat.get("filename", "")

                            m_tag = mat.get("tag", "講義")

                            m_reason = mat.get("match_reason", "")

                            m_size = mat.get("file_size_kb", 0)

                            m_path = mat.get("file_path", "")

                            semantic_disp_name = mat.get("semantic_display_name") or m_fn

                            with st.expander(f"📄 `{m_tag}` 《{m_fn}》 ｜ 🎯 {m_reason[:30]}", expanded=(m_idx == 0)):

                                st.info(f"🎯 **關聯章節與考點標註**：{m_reason}")

                                st.caption(f"🏷️ **智慧語義題名**：`{semantic_disp_name}` ｜ 檔案大小：`{m_size}` KB")

                                if m_fn.lower().endswith(".pdf"):

                                    if st.toggle("👁️ 展開 PDF 預覽與下載", value=False, key=f"tgl_pdf_{idx}_{m_idx}"):

                                        pdf_bytes = mat.get("pdf_bytes")
                                        _m_size = len(pdf_bytes) if pdf_bytes else 0
                                        if not pdf_bytes and m_path:
                                            try:
                                                _mp_obj = Path(m_path)
                                                if _mp_obj.exists() and _mp_obj.is_file():
                                                    _m_size = _mp_obj.stat().st_size
                                                    if _m_size <= 15 * 1024 * 1024:
                                                        pdf_bytes = _mp_obj.read_bytes()
                                            except Exception:
                                                pass
                                        if _m_size > 15 * 1024 * 1024:
                                            st.info("📄 本講義 PDF 超過 15 MB，請至本機開啟原檔以避免瀏覽器記憶體不足。")
                                        elif pdf_bytes:
                                            if st.toggle("📄 展開內嵌 PDF 預覽（按需載入）", value=False, key=f"tgl_m8_pdf_{idx}_{m_idx}"):
                                                base64_pdf = base64.b64encode(pdf_bytes).decode("utf-8")
                                                pdf_display = f'<iframe src="data:application/pdf;base64,{base64_pdf}" width="100%" height="500" type="application/pdf"></iframe>'
                                                st.markdown(pdf_display, unsafe_allow_html=True)
                                            st.download_button(label=f"💾 下載 PDF 原檔 ({m_fn})", data=pdf_bytes, file_name=m_fn, mime="application/pdf", key=f"dl_pdf_{idx}_{m_idx}")

                        if not combined_materials:

                            st.info(f"💡 目前您的資料庫中暫無直接對應【{lname} {ano_disp}】之專屬課輔講義或個人讀書筆記。您可前往【模式 9：法學筆記】上傳並自動歸納您的專屬讀書筆記！")

                with tab_ai:

                    ai_cache_key = f"ai_anno_{lname}_{clean_ano_num}"

                    if st.button(f"✨ 啟動 AI 深度釋析（立法理由、主管機關函釋、通說有力說）", key=f"btn_run_anno_{idx}"):

                        with st.spinner(f"正在由 Gemini Flash 為【{lname} {ano_disp}】生成立法沿革、法務部/金管會函釋與二試作答模版..."):

                            try:

                                annotator = SixCodesDeepAnnotator()

                                report = annotator.annotate_article(law_name=lname, article_no=clean_ano_num, content=content)

                                st.session_state[ai_cache_key] = report

                            except Exception as ee:

                                st.error(f"生成註釋失敗: {ee}")

                    if ai_cache_key in st.session_state:

                        st.markdown(st.session_state[ai_cache_key])

                st.divider()

                act1, act2, act3, act4, act5 = st.columns(5)

                with act1:

                    if st.button(f"📝 帶入試卷評分標準", key=f"btn_pass_eval_{idx}", width="stretch"):

                        st.session_state["question_text_content"] = f"【依據法規審理】：{lname} {ano_disp}\n\n【條文內容】：\n{format_legal_article_text(content)}"

                        st.session_state["rubric_text_content"] = f"【評分指標與法規依據】：\n1. 正確引述 {lname} {ano_disp} 之構成要件與法律效果。\n2. 參酌相關實務見解與立法理由進行涵攝。"

                        st.session_state["imported_from_bank_label"] = f"六法條文【{lname} {ano_disp}】"

                        st.session_state["app_mode"] = MODE_EVAL; st.session_state["nav_sidebar_radio_mode"] = MODE_EVAL

                        st.rerun()

                with act2:

                    if st.button(f"🔍 帶入法學檢索樞紐", key=f"btn_pass_query_{idx}", width="stretch"):

                        navigate_to(
                            MODE_SEARCH,
                            sub_mode=M5_SUB_UNIFIED_CORPUS,
                            extra_state={
                                "ai_query_input_text": f"{lname} {ano_disp} 相關核心爭點與實務裁判",
                                "lp_search_query": f"{lname} {ano_disp}",
                                "lb_input_statute": f"{lname} {ano_disp}",
                            },
                        )

                with act3:

                    if st.button(f"📖 出 1 題申論題", key=f"btn_pass_ans_{idx}", width="stretch"):

                        _q_s8 = f"請針對【{lname} {ano_disp}】之構成要件與實務重大爭議，設計一則二試案例題並給予標準高分擬答。\n條文：\n{format_legal_article_text(content)}"
                        navigate_to(
                            MODE_ANS,
                            pending_widgets={"m4_text_area_input": _q_s8},
                            extra_state={"m4_target_question": _q_s8},
                        )

                with act4:

                    if st.button("🎯 出 5 題選擇題", key=f"btn_six_mcq_{idx}", width="stretch"):

                        navigate_to(
                            MODE_GEN,
                            extra_state={"gen_from_statute_topic": f"{lname} {ano_disp}"},
                        )

                with act5:

                    if st.button("⭐ 收藏爭點本", key=f"btn_six_bm_{idx}", width="stretch"):

                        from views.bookmarks_helper import add_bookmark
                        add_bookmark(
                            item_id=f"statute_{lname}_{clean_ano_num}",
                            category="法條",
                            title=f"{lname} {ano_disp}",
                            content=content,
                            is_dev=is_developer(),
                        )
                        st.toast(f"已收藏【{lname} {ano_disp}】至考前爭點本！")



        if len(matched_articles) > len(articles_to_render):

            st.markdown("---")

            c_more1, c_more2, c_more3 = st.columns([1, 2, 1])

            with c_more2:

                remain_cnt = len(matched_articles) - len(articles_to_render)

                next_batch = min(10, remain_cnt)

                if st.button(f"⏬ 載入後續條文（已顯示 {len(articles_to_render)} / {len(matched_articles)} 條，點擊再載入 {next_batch} 條）", width="stretch", key="btn_load_more_six_codes_articles"):

                    if not search_kw:

                        st.session_state["six_codes_display_limit"] = len(articles_to_render) + 10

                    else:

                        st.session_state["six_codes_search_limit"] = len(articles_to_render) + 10

                    st.rerun()

# ----------------- 模式 9: AI 筆記智慧整理工坊 -----------------

elif app_mode == MODE_SFT or any(k in app_mode for k in ["筆記", "蒸餾", "微調", "SFT", "煉金"]):

    st.header("📥 個人法學筆記與考點爭點提煉")

    st.caption("拋棄死板的全文謄錄！三步智慧工作流：選擇筆記來源 ➔ 選擇提煉維度 ➔ 一鍵生成高階法學結構化筆記、Anki 閃卡、出題驗收或重點速查表。")



    # 三步工作流

    col_w1, col_w2 = st.columns([1, 1])



    with col_w1:

        st.subheader("步驟一：選擇筆記來源")

        sft_src_mode = st.radio(

            "筆記輸入方式：",

            ["✍️ 手動輸入或貼上筆記文字", "📁 上傳筆記檔案 (PDF / 圖片 / Word)", "📂 從雲端已歸檔筆記隨選"],

            horizontal=True,

            key="sft_src_mode_radio"

        )



        note_content_text = ""

        note_subject_hint = "民事實體法"



        if sft_src_mode == "✍️ 手動輸入或貼上筆記文字":

            note_content_text = st.text_area(

                "請貼入您的讀書筆記、爭點摘要或上課重點：",

                height=260,

                placeholder="例如：最高法院106年第3次民庭決議，借名登記出名人之處分行為為有權處分說...但學說上有無權處分說之強力批判...",

                key="sft_manual_text_area"

            )



        elif sft_src_mode == "📁 上傳筆記檔案 (PDF / 圖片 / Word)":

            up_note_file = st.file_uploader(

                "選取您的筆記檔案（支援多頁 PDF、手機拍照筆記圖、Word 檔）：",

                type=["pdf", "png", "jpg", "jpeg", "webp", "docx"],

                key="sft_up_file_uploader"

            )

            if up_note_file is not None:

                st.info(f"📄 已選取檔案：`{up_note_file.name}` ({len(up_note_file.getvalue()) / (1024*1024):.2f} MB)")

                if st.button("🔍 提取筆記文字與執行 OCR 辨識", key="btn_sft_ocr_extract"):

                    with st.spinner("正在使用OCR 文字辨識辨識筆記架構..."):

                        try:

                            txt_res, imgs_res = parse_document(up_note_file.getvalue(), up_note_file.name, auto_ocr_handwriting=True)

                            extracted_final = ""
                            if txt_res and len(txt_res.strip()) > 30:
                                extracted_final = txt_res.strip()
                            elif imgs_res:
                                extracted_final = (ocr_handwritten_images(imgs_res[:10], prompt_hint="這是一份法學考試讀書筆記，請完整謄錄其體系大綱、法條、實務判決與爭點分析。") or "").strip()
                            elif txt_res and txt_res.strip():
                                extracted_final = txt_res.strip()

                            if extracted_final:
                                st.session_state["sft_extracted_text"] = extracted_final
                                st.success(f"✅ 筆記文字提取成功（共 {len(extracted_final):,} 字）！")
                            else:
                                st.warning("⚠️ 未能自上傳檔案提取到有效文字，請確認檔案非空白掃描檔或改採手動貼上。")

                        except Exception as e_up:

                            st.error(f"提取失敗: {e_up}")

            

            note_content_text = st.session_state.get("sft_extracted_text", "")

            if note_content_text:

                note_content_text = st.text_area("確認提取之筆記文字（可自由微調）：", value=note_content_text, height=200, key=f"sft_extracted_text_area_{hashlib.sha1(str(note_content_text)[:120].encode('utf-8')).hexdigest()[:8]}")



        elif sft_src_mode == "📂 從雲端已歸檔筆記隨選":

            if not is_developer():

                st.warning("🔒 【雲端個人筆記庫已鎖定】個人法學手寫筆記庫受著作權與隱私保護，僅限開發者本人調閱。一般訪客請切換至【✍️ 手動輸入】或【📁 上傳筆記】進行體驗，或於左側邊欄輸入開發者金鑰解鎖。")

            else:

                from ingest_user_notes_to_sft import get_google_drive_notes_list, read_note_text

                d_notes = get_google_drive_notes_list()

                if d_notes:

                    subs = ["全部考科"] + sorted(list(set(x["subject"] for x in d_notes)))

                    c_ds1, c_ds2 = st.columns([1, 2])

                    with c_ds1:

                        sel_d_sub = st.selectbox("筆記考科：", subs, key="sft_d_sub_sel")

                    f_notes = [x for x in d_notes if sel_d_sub == "全部考科" or x["subject"] == sel_d_sub]

                    with c_ds2:
                        if "sft_sel_n_idx" in st.session_state and int(st.session_state.get("sft_sel_n_idx") or 0) >= len(f_notes):
                            st.session_state["sft_sel_n_idx"] = 0
                        sel_n_idx = st.selectbox("選擇雲端筆記：", range(len(f_notes)), format_func=lambda i: f"【{f_notes[i]['subject']}】{f_notes[i]['filename']}", key="sft_sel_n_idx") if f_notes else 0

                    chosen_note = f_notes[sel_n_idx] if (f_notes and 0 <= int(sel_n_idx) < len(f_notes)) else (f_notes[0] if f_notes else {"subject": "其他", "filename": "", "path": ""})

                    note_subject_hint = chosen_note["subject"]

                    if is_developer():

                        render_developer_pdf_action_bar(chosen_note, unique_key="sft_dev_pdf_bar")

                    if st.button("📥 一鍵載入此份筆記內容", key="btn_load_drive_note"):

                        with st.spinner(f"正在載入《{chosen_note['filename']}》..."):

                            n_txt = read_note_text(chosen_note["path"], max_pages=15, auto_ocr=True)

                            st.session_state["sft_drive_loaded_text"] = n_txt or f"【筆記】：{chosen_note['filename']}"

                            st.rerun()



                    note_content_text = st.session_state.get("sft_drive_loaded_text", "")

                    if note_content_text:

                        note_content_text = st.text_area("已載入筆記內容：", value=note_content_text, height=180, key=f"sft_drive_loaded_text_area_{hashlib.sha1(str(note_content_text)[:120].encode('utf-8')).hexdigest()[:8]}")



    with col_w2:

        st.subheader("步驟二：選擇提煉模式（四大實用維度）")

        distill_target_type = st.radio(

            "請選擇您期望產出的提煉成果：",

            [

                "📘 結構化數位筆記 (體系框架、核心爭點、實務與學說對照、事實涵攝關鍵詞)",

                "🗂️ Anki 爭點閃卡 (問答正反面、核心要件卡，支援 CSV 一鍵匯入 Anki)",

                "🎯 筆記出題驗收 (依據筆記爭點自動命製二試實例題與評分標竿)",

                "⚡ 一頁式考前重點整理 (考前 30 分鐘重點精華、記憶口訣速記與心智大綱)"

            ],

            key="sft_distill_target_type_radio"

        )



        st.subheader("步驟三：AI 提煉生成與成果匯出")

        btn_distill_exec = st.button("🚀 開始啟動 AI 筆記提煉", type="primary", width="stretch", key="btn_exec_distill")



    if btn_distill_exec:

        if not note_content_text.strip():

            st.error("請先提供或輸入【筆記內容】！")

        else:

            with st.spinner("⚖️ 個人法學筆記整理正在深度研讀筆記概念、比對實務學說並提煉成果..."):

                try:

                    from evaluator import LawExamEvaluator

                    ev = LawExamEvaluator()

                    prompt_instructions = ""

                    

                    if "結構化數位筆記" in distill_target_type:

                        prompt_instructions = """你是一位精通台灣法學與司律國考的頂級法學教授兼閱卷委員。請將以下筆記整理提煉為極具深度與條理的【結構化數位筆記】：

1. 【體系架構與核心條文】：指出該主題在民刑公商法典編章體系中的精準定位與關鍵條號。

2. 【核心實務爭點】：明確提煉 1~3 個最常出現在二試申論題的核心法律爭議。

3. 【實務與學說見解深入對照表】：

   - 實務多數見解（包含字號、原判例、決議、大法庭裁定意旨）

   - 學者有力見解（通說 vs 少數說核心論據）

4. 【事實涵攝操作關鍵詞與解題模版】：提供二試作答時可直接調用的大前提金句與事實涵攝技巧。

筆記內容如下：

"""

                    elif "Anki 爭點閃卡" in distill_target_type:

                        prompt_instructions = """你是一位司律考試高分考生兼 Anki 閃卡製作專家。請將以下筆記提煉為 5~8 組極具實戰記憶價值的【Anki 爭點閃卡】：

每張卡片必須包含：

- 【卡片編號與類型】：例如「要件記憶卡」、「爭點對立卡」、「實務判例卡」

- 【正面 (Question)】：簡短明確的提問或案例小情境。

- 【背面 (Answer)】：精準答案，標明關鍵條號、構成要件拆解、主流實務立場與關鍵字。

最後請附上「標準 CSV 格式區塊 (以 Tab 或分號分隔)」，以便使用者直接複製匯入 Anki 軟體！

筆記內容如下：

"""

                    elif "筆記出題驗收" in distill_target_type:

                        prompt_instructions = """你是一位國家考試司律二試典試委員。請根據以下筆記中涉及的核心法理或易混淆爭點，直接命製一道【100分制二試申論實例題】：

1. 【案例事實】：撰寫具備司律等級複雜度之完整事實（含甲乙丙三方利益衝突）。

2. 【本題問題】：設定 2~3 個精準子題。

3. 【評分大綱與爭點命中指標】：標列本題之破題關鍵、爭點配分比率。

4. 【高分示範擬答框架】：簡要示範各子題之開標、大前提與事實涵攝。

筆記內容如下：

"""

                    else: # 一頁式考前重點整理

                        prompt_instructions = """你是一位專為國考考生設計考前衝刺教材的名師。請將以下筆記細緻濃縮為【考前 30 分鐘救命一頁式大抄】：

1. 【體系骨架與秒記心智圖】：精簡條列該章節脈絡。

2. 【法條條號與構成要件速記】：不廢話，只列必背關鍵字。

3. 【各爭點正反說對立速覽表】：以 Markdown 表格呈現「爭點名稱 ｜ 實務見解（字號與結論） ｜ 學說見解 ｜ 考卷開標金句」。

4. 【避坑警示與閱卷扣分地雷】：提醒考生最常犯的邏輯混淆。

筆記內容如下：

"""

                        

                    from authority_engine import get_dynamic_legal_grounding, verify_case_citations

                    grounding_res = get_dynamic_legal_grounding(note_content_text[:2000], limit=4)

                    grounding_block = grounding_res.get("grounding_prompt_block", "")

                    full_prompt = prompt_instructions + ("\n\n" + grounding_block if grounding_block else "") + "\n\n【筆記內容如下】：\n" + note_content_text

                    from llm_client import generate_content
                    output_text = (generate_content(full_prompt, temperature=0.2) or "").strip()
                    if not output_text:
                        st.error("⚠️ 模型未回傳有效提煉內容，請確認 API Key 配額與網路連線後重試。")
                    else:
                        st.session_state["sft_last_distill_result"] = output_text
                        st.session_state["sft_last_distill_mode"] = distill_target_type



                except Exception as e_dist:

                    st.error(f"提煉失敗: {e_dist}")



    # 展示提煉成果

    if st.session_state.get("sft_last_distill_result"):

        st.divider()

        st.markdown(f"### 🏆 提煉成果：{st.session_state.get('sft_last_distill_mode', '')}")

        

        # 顯示真實性核實審計與實體跳轉

        try:

            from authority_engine import verify_case_citations

            v_res = verify_case_citations(st.session_state["sft_last_distill_result"])

            if v_res and v_res.get("all_citations"):

                tot_c = len(v_res.get("all_citations", []))

                ver_c = len(v_res.get("verified", []))
                unver_list = v_res.get("unverified", [])

                if ver_c > 0:

                    st.success(f"🛡️ 經司法院權威大庫核實：提煉成果中引用之 **{ver_c} / {tot_c}** 則司法裁判均真實無誤！")

                elif tot_c > 0:

                    st.info(f"💡 提煉內容中提及 {tot_c} 則實務字號，已啟用司法院直連檢索校驗。")

                if unver_list:

                    unver_names = "、".join(
                        str(u.get("case_id") or u.get("raw") or u) if isinstance(u, dict) else str(u)
                        for u in unver_list[:8]
                    )
                    st.warning(f"⚠️ 下列引用字號尚未在本機權威資料庫核實，請進一步查證：{unver_names}")

                try:
                    from case_citation_verifier import get_citation_verifier
                    c_ver = get_citation_verifier()
                    cit_check = c_ver.verify_text_citations(st.session_state["sft_last_distill_result"])
                    if cit_check and cit_check.get("citations"):
                        render_citation_quick_cards(cit_check.get("citations", []), key_prefix="sft_cit_cards")
                except Exception:
                    pass

        except Exception:

            pass

            

        st.markdown(st.session_state["sft_last_distill_result"])

        render_clickable_legal_entities(st.session_state["sft_last_distill_result"], key_prefix="sft_res_ents")

        

        c_down1, c_down2 = st.columns([1, 1])

        with c_down1:

            st.download_button(

                "📥 下載提煉成果 Markdown 檔 (.md)",

                data=st.session_state["sft_last_distill_result"].encode("utf-8"),

                file_name=f"legal_distilled_notes_{int(time.time())}.md",

                mime="text/markdown",

                width="stretch"

            )

        with c_down2:

            st.download_button(

                "📥 下載為純文字檔 (.txt)",

                data=st.session_state["sft_last_distill_result"].encode("utf-8"),

                file_name=f"legal_distilled_notes_{int(time.time())}.txt",

                mime="text/plain",

                width="stretch"

            )



    st.write("")

    st.divider()



    # 百萬筆 SFT 資料庫與微調管線（摺疊收納至底部）

    if st.toggle("🛠️ 進階：法學專業結構化資料調閱與匯出", value=False, key="tgl_sft_adv_panel"):

    

        sft_tab1, sft_tab2, sft_tab3, sft_tab4 = st.tabs([

            "📤 單份筆記匯入與即時蒸餾",

            "📚 全科文字自動提取與合併單一 PDF",

            "📂 已收錄手寫筆記與 SFT 樣本瀏覽",

            "📊 100 萬筆 SFT 總資料庫與 Colab 微調指南"

        ])

    

        with sft_tab1:

            st.subheader("1. 匯入個人法學筆記與考點智慧提煉")

            st.write("本系統直接支援將考生個人手寫/打字讀書筆記（PDF、掃描圖、Samsung Notes）透過 Gemini OCR 文字辨識進行法學架構辨識，並即時提煉蒸餾為高品質的司律二試 IRAC 實例題解、一試單選題與四維度評分微調語料。")

    

            distill_mode = st.radio(

                "請選擇匯入方式：",

                ["📂 方案 A：直接自 Google Drive 筆記庫挑選並蒸餾 (免上傳，動態去重最新版)", "📤 方案 B：手動上傳新筆記檔案 (PDF/圖片/Word)"],

                horizontal=True,

                key="distill_import_mode"

            )

    

            if "方案 A" in distill_mode:

                if not is_developer():

                    st.warning("🔒 【雲端個人筆記庫已鎖定】基於著作權與個人隱私保護，個人法學手寫筆記僅限開發者本人調閱與微調，請於左側邊欄輸入開發者金鑰解鎖。")

                else:

                    from ingest_user_notes_to_sft import get_google_drive_notes_list, distill_single_note_file, sync_all_drive_notes_to_samsung_notes
                    import distill_samsung_notes

                    # 增量同步與 Gemini SFT Chat JSONL 匯出專區
                    inc_c1, inc_c2 = st.columns(2)
                    with inc_c1:
                        if st.button("🔄 增量偵測並蒸餾新版 Samsung Notes", type="primary", width="stretch", key="btn_run_inc_samsung_distill"):
                            with st.spinner("正在掃描新版筆記、比對 SHA-256 異動並執行增量蒸餾..."):
                                try:
                                    inc_res = distill_samsung_notes.run_batch_distillation(incremental=True, max_pages=0)
                                    st.session_state["last_inc_distill_res"] = inc_res
                                    st.success(f"✅ 增量蒸餾完成！結果：{inc_res}")
                                except Exception as e_inc:
                                    st.error(f"增量蒸餾失敗: {e_inc}")
                    with inc_c2:
                        if st.button("🚀 匯出 Gemini SFT 微調訓練集 (Chat JSONL)", width="stretch", key="btn_export_gemini_sft_chat"):
                            with st.spinner("正在自筆記庫匯出 Gemini SFT Chat JSONL..."):
                                try:
                                    exp_res = distill_samsung_notes.export_gemini_sft_chat_jsonl()
                                    st.session_state["last_gemini_chat_exp"] = exp_res
                                    if exp_res.get("success"):
                                        st.success(f"🎉 已匯出 {exp_res.get('count', 0)} 筆對話訓練樣本！")
                                    else:
                                        st.warning(f"匯出未完成：{exp_res}")
                                except Exception as e_exp:
                                    st.error(f"匯出失敗: {e_exp}")

                    _g_exp = st.session_state.get("last_gemini_chat_exp")
                    if isinstance(_g_exp, dict) and _g_exp.get("success") and _g_exp.get("output_path"):
                        _g_path = Path(str(_g_exp["output_path"]))
                        if _g_path.exists():
                            st.download_button(
                                label=f"💾 下載 {_g_path.name} ({_g_exp.get('count', 0)} 筆)",
                                data=_g_path.read_bytes(),
                                file_name="law_exam_gemini_sft_chat.jsonl",
                                mime="application/jsonl",
                                key="dl_law_exam_gemini_sft_chat_jsonl",
                            )

                    drive_notes = get_google_drive_notes_list()

                    if drive_notes:

                        sub_counts_dict = {}

                        for n in drive_notes:

                            sub_counts_dict[n["subject"]] = sub_counts_dict.get(n["subject"], 0) + 1

                        cat_summary = "、".join(f"{s} {c} 份" for s, c in sorted(sub_counts_dict.items(), key=lambda x: -x[1])[:8])

                        st.caption(f"⚡ 目前已歸檔 **{len(drive_notes)} 份** 個人筆記（涵蓋 {cat_summary} 等全台法學考科）：")

    

                        CIVIL_GROUP = ["民總", "債總", "債各", "物權", "身分法", "民法", "民法考古題"]

                        CRIM_GROUP = ["刑總", "刑分", "刑法考古題"]

                        PUB_GROUP = ["憲法", "行政法", "公法考古題"]

                        COMM_GROUP = ["商事法", "保險法"]

                        IP_GROUP = ["專利法", "商標法", "著作權法", "智慧財產權法"]

    

                        civil_count = sum(1 for n in drive_notes if n["subject"] in CIVIL_GROUP)

                        crim_count = sum(1 for n in drive_notes if n["subject"] in CRIM_GROUP)

                        pub_count = sum(1 for n in drive_notes if n["subject"] in PUB_GROUP)

                        comm_count = sum(1 for n in drive_notes if n["subject"] in COMM_GROUP)

                        ip_count = sum(1 for n in drive_notes if n["subject"] in IP_GROUP)

    

                        sft_cat_opts = [

                            f"全部科目 (全庫共 {len(drive_notes)} 份)",

                            f"🌟 【民法全輯】(總則/債編/物權/身分 共 {civil_count} 份)",

                            f"🌟 【刑法全輯】(刑總/刑分 共 {crim_count} 份)",

                            f"🌟 【公法全輯】(憲法/行政法 共 {pub_count} 份)",

                            f"🌟 【商事法全輯】(公司/證交/保險 共 {comm_count} 份)",

                            f"🌟 【智財全輯】(專利/商標/著作權 共 {ip_count} 份)"

                        ]

                        for s, c in sorted(sub_counts_dict.items(), key=lambda x: -x[1]):

                            sft_cat_opts.append(f"【{s}】(共 {c} 份)")

    

                        col_d1, col_d2 = st.columns([1, 2])

                        with col_d1:

                            filter_sub_label = st.selectbox("筆記科目篩選：", sft_cat_opts, key="sft_filter_sub")

    

                        if "全部科目" in filter_sub_label:

                            sub_notes = drive_notes

                            filter_sub = "全部科目"

                        elif "民法全輯" in filter_sub_label:

                            sub_notes = [n for n in drive_notes if n["subject"] in CIVIL_GROUP]

                            filter_sub = "民法全輯"

                        elif "刑法全輯" in filter_sub_label:

                            sub_notes = [n for n in drive_notes if n["subject"] in CRIM_GROUP]

                            filter_sub = "刑法全輯"

                        elif "公法全輯" in filter_sub_label:

                            sub_notes = [n for n in drive_notes if n["subject"] in PUB_GROUP]

                            filter_sub = "公法全輯"

                        elif "商事法全輯" in filter_sub_label:

                            sub_notes = [n for n in drive_notes if n["subject"] in COMM_GROUP]

                            filter_sub = "商事法全輯"

                        elif "智財全輯" in filter_sub_label:

                            sub_notes = [n for n in drive_notes if n["subject"] in IP_GROUP]

                            filter_sub = "智慧財產權法全輯"

                        else:

                            filter_sub = filter_sub_label.split("【")[1].split("】")[0]

                            sub_notes = [n for n in drive_notes if n["subject"] == filter_sub]

    

                        with col_d2:

                            all_distill_label = f"🌟 【全部分析】批次分析並蒸餾此分類全部筆記 (共 {len(sub_notes)} 份)"

                            note_opts = [all_distill_label] + [

                                f"【{n['subject']}】{n['filename']} ({n['size_mb']:.2f} MB)" + (f" 🎯已提煉 {n['distilled_count']} 筆" if n['distilled_count'] > 0 else "")

                                for n in sub_notes

                            ]

                            sel_sft_note = st.selectbox("選擇欲蒸餾之雲端筆記：", note_opts, key="sft_sel_note")

    

                        if sel_sft_note == all_distill_label:

                            st.info(f"💡 已選擇【全部分析】！系統將批次遍歷【{filter_sub}】全部 **{len(sub_notes)} 份** 筆記，透過 Gemini Flash OCR 文字辨識執行高精度手寫辨識、爭點提煉與 SFT 微調語料蒸餾，並即時合併寫入 SFT 微調庫。")

                            c_btn_a1, c_btn_a2 = st.columns([2, 1])

                            with c_btn_a1:

                                if st.button(f"🚀 一鍵啟動全部分析：批次多模態 OCR 蒸餾並入庫 (共 {len(sub_notes)} 份)", type="primary", key="btn_distill_all_drive_sft"):

                                    prog_bar_dist = st.progress(0.0)

                                    status_dist = st.empty()

                                    total_new_samples = []

                                    success_files = 0

                                    failed_files = 0

    

                                    for idx_d, d_note in enumerate(sub_notes, 1):

                                        status_dist.text(f"正在蒸餾 [{idx_d}/{len(sub_notes)}]: 《{d_note['filename'][:25]}...》")

                                        prog_bar_dist.progress(idx_d / len(sub_notes))

                                        try:

                                            cur_samples = distill_single_note_file(d_note["path"], max_pages=0)

                                            if cur_samples:

                                                total_new_samples.extend(cur_samples)

                                                success_files += 1

                                        except Exception as e_dist_single:

                                            failed_files += 1

    

                                    prog_bar_dist.progress(1.0)

                                    status_dist.text("✅ 全選筆記批次蒸餾完成！")

                                    st.balloons()

                                    st.success(f"🎉 全部分析蒸餾完成！共處理 {len(sub_notes)} 份筆記（成功 {success_files} 份，失敗 {failed_files} 份），成功提煉出 **{len(total_new_samples)} 組** 高品質 SFT 法學微調樣本！")

                                    if total_new_samples:

                                        with st.expander("🔍 檢視本次提煉之精華考點預覽 (前 10 組)", expanded=True):

                                            for s_idx, s in enumerate(total_new_samples[:10], 1):

                                                st.markdown(f"**【樣本 {s_idx}】ID: `{s.get('id')}`**")

                                                st.caption(f"指令 (Instruction): {s.get('instruction')}")

                                                st.markdown(f"**題目情境 (Input)**：\n{s.get('input')}")

                                                st.markdown(f"**示範解答 (Output)**：\n{s.get('output')}")

                                                st.divider()

                            with c_btn_a2:

                                if st.button("🔄 同步 Google Drive 最新筆記", key="btn_sync_sft_notes"):

                                    with st.spinner("正在同步..."):

                                        c = sync_all_drive_notes_to_samsung_notes()

                                        load_all_drive_notes.clear()

                                        st.success(f"同步完成！新增/更新 {c} 份筆記。")

                                        st.rerun()

                        elif sel_sft_note:

                            sel_note_idx = note_opts.index(sel_sft_note) - 1

                            target_note = sub_notes[sel_note_idx]

    

                            c_btn_a1, c_btn_a2 = st.columns([2, 1])

                            with c_btn_a1:

                                if st.button("🚀 啟動此份雲端筆記多模態 OCR 蒸餾並寫入 SFT 微調庫", type="primary", key="btn_distill_drive_sft"):

                                    with st.spinner(f"⚖️ 正在運用 Gemini Flash 解析《{target_note['filename']}》手寫法條、爭點肯否二說與實務判例..."):

                                        try:

                                            new_samples = distill_single_note_file(target_note["path"], max_pages=0)

                                            if new_samples:

                                                st.balloons()

                                                st.success(f"🎉 蒸餾成功！自《{target_note['filename']}》中成功提煉出 **{len(new_samples)} 組** 高品質 SFT 法學微調樣本，並已自動同步合併至主微調大庫！")

                                                with st.expander("🔍 檢視本次提煉之精華考點預覽", expanded=True):

                                                    for s_idx, s in enumerate(new_samples, 1):

                                                        st.markdown(f"**【樣本 {s_idx}】ID: `{s.get('id')}`**")

                                                        st.caption(f"指令 (Instruction): {s.get('instruction')}")

                                                        st.markdown(f"**題目情境 (Input)**：\n{s.get('input')}")

                                                        st.markdown(f"**示範解答 (Output)**：\n{s.get('output')}")

                                                        st.divider()

                                            else:

                                                st.warning("未能從此檔案中辨識出足夠的法學爭點，請確認檔案內容或稍後重試。")

                                        except Exception as de:

                                            st.error(f"蒸餾處理失敗: {de}")

                            with c_btn_a2:

                                if st.button("🔄 同步 Google Drive 最新筆記", key="btn_sync_sft_notes_single"):

                                    with st.spinner("正在同步..."):

                                        c = sync_all_drive_notes_to_samsung_notes()

                                        load_all_drive_notes.clear()

                                        st.success(f"同步完成！新增/更新 {c} 份筆記。")

                                        st.rerun()

                    else:

                        st.info("💡 目前 Google Drive 尚無筆記檔案。")

                        if st.button("🔄 一鍵自 Google Drive「資源」目錄同步所有法學筆記"):

                            with st.spinner("正在同步..."):

                                c = sync_all_drive_notes_to_samsung_notes()

                                load_all_drive_notes.clear()

                                st.success(f"同步完成！共匯入 {c} 份筆記檔案。")

                                st.rerun()

    

            elif not is_developer():

                st.warning("🔒 【SFT 筆記蒸餾上傳已鎖定】寫入共用筆記庫與 SFT 微調庫僅限開發者本人操作，請於左側邊欄輸入開發者金鑰解鎖。")

            else:

                up_file = st.file_uploader(

                    "選擇手寫/打字筆記檔案（支援 PDF, PNG, JPG, WEBP, Word docx）：",

                    type=["pdf", "png", "jpg", "jpeg", "webp", "docx"],

                    key="sft_note_uploader"

                )

    

                if up_file is not None:

                    st.info(f"📄 已選擇檔案：`{up_file.name}` ({len(up_file.getvalue()) / (1024*1024):.2f} MB)")

                    if st.button("🚀 啟動多模態 OCR 辨識並蒸餾寫入 SFT 微調庫", type="primary", key="btn_distill_sft"):

                        with st.spinner("⚖️ 正在運用 Gemini Flash 解析手寫法條、爭點肯否二說與實務判例，並轉化為標準 SFT 資料..."):

                            try:

                                # 1. 建立獨立檔案永久典藏至社群筆記庫，並實時連動注入六法註記大典

                                arch_res = archive_uploaded_note(

                                    file_bytes=up_file.getvalue(),

                                    filename=up_file.name,

                                    subject="法學筆記",

                                    summary=f"考生上傳之《{up_file.name}》"

                                )

    

                                from ingest_user_notes_to_sft import ingest_single_uploaded_file

                                new_samples = ingest_single_uploaded_file(up_file.getvalue(), up_file.name)

                                if new_samples:

                                    st.balloons()

                                    st.success(f"🎉 蒸餾成功！自《{up_file.name}》中成功提煉出 **{len(new_samples)} 組** 高品質 SFT 法學微調樣本，並已自動新建獨立檔案 `{arch_res.get('archive_filename', up_file.name)}` 永久典藏至社群筆記庫與六法大典！")

                                    with st.expander("🔍 檢視本次提煉之精華考點預覽", expanded=True):

                                        for s_idx, s in enumerate(new_samples, 1):

                                            st.markdown(f"**【樣本 {s_idx}】ID: `{s.get('id')}`**")

                                            st.caption(f"指令 (Instruction): {s.get('instruction')}")

                                            st.markdown(f"**題目情境 (Input)**：\n{s.get('input')}")

                                            st.markdown(f"**示範解答 (Output)**：\n{s.get('output')}")

                                            st.divider()

                                else:

                                    st.warning("未能從此檔案中辨識出足夠的法學爭點，請確認檔案清晰度或是否包含法律筆記內容。但該檔案已成功新建獨立檔案典藏至社群庫！")

                            except Exception as de:

                                st.error(f"蒸餾處理失敗: {de}")

    

                # 社群考生共享講義與讀書筆記寶庫

                st.divider()

                comm_notes_all = load_community_notes()

                st.markdown(f"#### 👥 全民共享講義筆記寶庫（已永久典藏 {len(comm_notes_all)} 份社群筆記）")

                st.caption("所有考生手動上傳之手寫/PDF筆記均新建獨立檔案永久保存，供後人研讀並實時注入六法條文註記：")

                if comm_notes_all:

                    for c_note in comm_notes_all:

                        c_n_title = c_note.get("filename", "法學筆記")

                        c_n_sub = c_note.get("subject", "法學")

                        c_n_uploader = c_note.get("uploader", "社群考生")

                        c_n_time = c_note.get("uploaded_at", "")

                        c_n_path = c_note.get("file_path", "")

                        c_n_size = c_note.get("size_kb", 0)

    

                        with st.expander(f"📄 【{c_n_sub}】《{c_n_title}》 ｜ 👤 {c_n_uploader} ｜ 📅 {c_n_time} ({c_n_size} KB)"):

                            st.caption(f"檔案路徑：`{c_note.get('relative_path')}`")

                            if not is_developer():

                                st.warning("🔒 基於著作權保護，未獲授權僅能調閱法規與公開判決，筆記與教材請輸入開發者金鑰解鎖。")

                            elif c_n_path and Path(c_n_path).exists():

                                try:

                                    with open(c_n_path, "rb") as bf:

                                        st.download_button(

                                            label=f"💾 下載此份筆記檔案 ({c_n_size} KB)",

                                            data=bf.read(),

                                            file_name=c_n_title,

                                            key=f"dl_cn_{c_note.get('note_id')}"

                                        )

                                except Exception:

                                    pass

                else:

                    st.info("💡 目前社群筆記寶庫中暫無外部上傳檔案。您在此上傳的任何講義或手寫筆記，系統都將建立獨立檔案典藏入庫！")

    

        with sft_tab2:

            st.subheader("📚 全考科整合：依體系合併為單一完整 PDF 與全科文字自動提取")

            st.write("直接將一整個法學考科（如身分法 27 份、民總 21 份、刑分 16 份、商事法 20 份、保險法 17 份等）所有零散筆記依據法學章節體系邏輯順序，拼接合併為【單一完整 PDF】方便平日研讀，或啟動【全科文字自動提取】彙編為 Markdown 大典並直接批次入庫！")

    

            if not is_developer():

                st.warning("🔒 【全考科整合筆記受著作權保護】個人法學筆記合併與全科文字自動提取僅供開發者本人授權調閱。一般訪客請於左側邊欄輸入開發者金鑰解鎖。")

            else:

                from ingest_user_notes_to_sft import (

                    get_google_drive_notes_list, merge_subject_pdfs, extract_subject_text_corpus, get_chapter_sort_key

                )

    

                all_notes = get_google_drive_notes_list()

                sub_dict = {}

                for n in all_notes:

                    if "全科整合" not in n["filename"] and "全科體系" not in n["filename"] and not n["filename"].endswith("_全科筆記文字總彙編.md"):

                        sub_dict.setdefault(n["subject"], []).append(n)

    

                if sub_dict:

                    all_sub_count = sum(len(nlist) for nlist in sub_dict.values())

                    CIVIL_GROUP = ["民總", "債總", "債各", "物權", "身分法", "民法"]

                    CRIM_GROUP = ["刑總", "刑分", "刑法"]

                    PUB_GROUP = ["憲法", "行政法"]

                    COMM_GROUP = ["商事法", "保險法"]

                    IP_GROUP = ["專利法", "商標法", "著作權法", "智慧財產權法"]

    

                    civil_notes = [n for n in all_notes if n["subject"] in CIVIL_GROUP]

                    crim_notes = [n for n in all_notes if n["subject"] in CRIM_GROUP]

                    pub_notes = [n for n in all_notes if n["subject"] in PUB_GROUP]

                    comm_notes = [n for n in all_notes if n["subject"] in COMM_GROUP]

                    ip_notes = [n for n in all_notes if n["subject"] in IP_GROUP]

    

                    all_choice_label = f"🌟 【全部考科】全部分析 (全庫共 {all_sub_count} 份筆記 / 講義)"

                    civil_choice_label = f"🌟 【民法全輯】(總則/債總/債各/物權/身分 共 {len(civil_notes)} 份)"

                    crim_choice_label = f"🌟 【刑法全輯】(刑總/刑分 共 {len(crim_notes)} 份)"

                    pub_choice_label = f"🌟 【公法全輯】(憲法/行政法 共 {len(pub_notes)} 份)"

                    comm_choice_label = f"🌟 【商事法全輯】(公司/證交/保險 共 {len(comm_notes)} 份)"

                    ip_choice_label = f"🌟 【智財全輯】(專利/商標/著作權 共 {len(ip_notes)} 份)"

    

                    sub_options = [

                        all_choice_label,

                        civil_choice_label,

                        crim_choice_label,

                        pub_choice_label,

                        comm_choice_label,

                        ip_choice_label

                    ] + [

                        f"【{s}】(共 {len(nlist)} 份筆記 / 講義)"

                        for s, nlist in sorted(sub_dict.items(), key=lambda x: -len(x[1]))

                    ]

                    sel_sub_label = st.selectbox("請選擇欲處理的法學考科：", sub_options, key="merge_sub_select")

                    if sel_sub_label == all_choice_label:

                        sel_subject = "全部考科"

                        sub_notes = [n for nlist in sub_dict.values() for n in nlist]

                    elif sel_sub_label == civil_choice_label:

                        sel_subject = "民法全輯"

                        sub_notes = civil_notes

                    elif sel_sub_label == crim_choice_label:

                        sel_subject = "刑法全輯"

                        sub_notes = crim_notes

                    elif sel_sub_label == pub_choice_label:

                        sel_subject = "公法全輯"

                        sub_notes = pub_notes

                    elif sel_sub_label == comm_choice_label:

                        sel_subject = "商事法全輯"

                        sub_notes = comm_notes

                    elif sel_sub_label == ip_choice_label:

                        sel_subject = "智財全輯"

                        sub_notes = ip_notes

                    else:

                        sel_subject = sel_sub_label.split("【")[1].split("】")[0]

                        sub_notes = sub_dict[sel_subject]

    

                    with st.expander(f"📋 展開檢視【{sel_subject}】所收錄的 {len(sub_notes)} 份章節檔案清單（已依體系順序排列）", expanded=False):

                        sorted_sub_notes = sorted(sub_notes, key=lambda x: (x.get("subject", ""), get_chapter_sort_key(x["path"])))

                        for s_idx, sn in enumerate(sorted_sub_notes, 1):

                            badge = "⚡ 已快取" if sn["is_cached"] else "📄 待提取"

                            dist_badge = f" ｜ 🎯 已提煉 {sn['distilled_count']} 組 SFT" if sn["distilled_count"] > 0 else ""

                            st.write(f"{s_idx}. **《{sn['filename']}》** (`{sn['size_mb']:.2f} MB`) ｜ {badge}{dist_badge}")

    

                    st.divider()

    

                    c_op1, c_op2 = st.columns(2)

    

                    with c_op1:

                        st.markdown(f"### 📑 方案一：合併為《{sel_subject}》單一完整 PDF")

                        st.caption(f"自動依據章節法理順序（如親屬總論 -> 婚約 -> 婚姻...至扣減權）高速拼接本考科所有 {len(sub_notes)} 份 PDF，生成一個完整可離線劃記閱讀的超大 PDF。")

                        if st.button(f"🚀 開始合併【{sel_subject}】全科為單一 PDF", type="primary", key="btn_run_merge_pdf"):

                            with st.spinner(f"正在使用高精度 C++ 引擎依章節順序拼接【{sel_subject}】各章頁面..."):

                                try:

                                    merge_res = merge_subject_pdfs(sel_subject)

                                    st.session_state[f"merged_pdf_{sel_subject}"] = merge_res

                                    st.balloons()

                                    st.success(f"🎉 合併成功！已生成《{merge_res['output_path'].name}》")

                                except Exception as me:

                                    st.error(f"合併失敗: {me}")

    

                        if f"merged_pdf_{sel_subject}" in st.session_state:

                            m_info = st.session_state[f"merged_pdf_{sel_subject}"]

                            st.info(f"📄 總頁數：**{m_info['total_pages']} 頁** ｜ 檔案大小：**{m_info['file_size_mb']:.2f} MB**")

                            if not is_developer():

                                st.warning("🔒 基於著作權保護，未獲授權僅能調閱法規與公開判決，筆記與教材請輸入開發者金鑰解鎖。")

                            elif m_info["output_path"].exists():
                                try:
                                    with open(m_info["output_path"], "rb") as f_pdf:
                                        st.download_button(
                                            label=f"⬇️ 立即下載【{sel_subject}】全科整合手寫體系總筆記 PDF",
                                            data=f_pdf.read(),
                                            file_name=m_info["output_path"].name,
                                            mime="application/pdf",
                                            key="btn_dl_merged_pdf"
                                        )
                                except OSError as e_pdf_io:
                                    st.warning(f"讀取合併 PDF 失敗：{e_pdf_io}")

    

                    with c_op2:

                        st.markdown(f"### ⚡ 方案二：全科自動文字提取與彙編")

                        st.caption(f"自動遍歷【{sel_subject}】所有 {len(sub_notes)} 份檔案，優先調用高速快取與數位字；若為手寫筆記掃描檔則由 Gemini Flash 辨識並彙整為單一 Markdown 筆記大典。")

                        ocr_flag = st.checkbox("自動對手寫掃描檔啟用 Gemini Flash 多模態 OCR", value=True, key="chk_auto_ocr_full")

    

                        if st.button(f"⚡ 開始全自動文字提取【{sel_subject}】全科筆記", type="primary", key="btn_run_extract_corpus"):

                            prog_bar = st.progress(0.0)

                            status_text = st.empty()

    

                            def ui_progress(cur, total, fname):

                                prog_bar.progress(cur / total)

                                status_text.text(f"正在提取 [{cur}/{total}]: 《{fname[:25]}...》")

    

                            with st.spinner(f"正在遍歷與提取【{sel_subject}】全考科文字..."):

                                try:

                                    corpus_res = extract_subject_text_corpus(

                                        sel_subject,

                                        auto_ocr=ocr_flag,

                                        progress_callback=ui_progress

                                    )

                                    st.session_state[f"corpus_{sel_subject}"] = corpus_res

                                    prog_bar.progress(1.0)

                                    status_text.text("全科文字提取完成！")

                                    st.balloons()

                                    st.success(f"🎉 提取成功！全科彙整共提取 **{corpus_res['total_chars']:,} 字元**（共 {corpus_res['total_notes']} 份檔案）。")

                                except Exception as ce:

                                    st.error(f"文字提取失敗: {ce}")

    

                        if f"corpus_{sel_subject}" in st.session_state:

                            c_info = st.session_state[f"corpus_{sel_subject}"]

                            st.info(f"📝 總文字量：**{c_info['total_chars']:,} 字元** ｜ 收錄章節：**{c_info['total_notes']} 章**")

                            if not is_developer():

                                st.warning("🔒 基於著作權保護，未獲授權僅能調閱法規與公開判決，筆記與教材請輸入開發者金鑰解鎖。")

                            else:

                                st.download_button(

                                    label=f"⬇️ 立即下載【{sel_subject}】全科筆記文字總彙編 Markdown",

                                    data=c_info["full_text"].encode("utf-8"),

                                    file_name=f"{sel_subject}_全科筆記文字總彙編.md",

                                    mime="text/markdown",

                                    key="btn_dl_corpus_md"

                                )

                                with st.expander(f"🔍 檢視【{sel_subject}】全科文字彙總預覽 (前 2,000 字)", expanded=False):

                                    st.markdown(c_info["full_text"][:2000] + "\n\n*(篇幅過長，已截斷預覽，完整全文請點擊上方按鈕下載)*")

                else:

                    st.info("目前尚未偵測到任何法學筆記檔案。")

    

        with sft_tab3:

            if not is_developer():

                st.warning("🔒 【手寫筆記大庫受著作權保護】個人 Samsung Notes 手寫法學筆記檔案僅供開發者授權檢視。請於側邊欄輸入開發者金鑰解鎖。")

            else:

                from ingest_user_notes_to_sft import get_google_drive_notes_list

                all_dn = get_google_drive_notes_list()

                st.subheader(f"📂 SamsungNotes 已永久歸檔之個人法學筆記 ({len(all_dn)} 份)")

                if all_dn:

                    st.caption(f"目前已於雲端硬碟永久歸檔 **{len(all_dn)} 份** 手寫與打字法學筆記：")

                    sub_dict = {}

                    for n in all_dn:

                        sub_dict.setdefault(n["subject"], []).append(n)

    

                    for s_name, n_list in sub_dict.items():

                        with st.expander(f"📁 【{s_name}】共 {len(n_list)} 份筆記檔案", expanded=False):

                            for nf in n_list:

                                status_str = " | ⚡ 已快取" if nf["is_cached"] else ""

                                dist_str = f" | 🎯 已提煉 {nf['distilled_count']} 組 SFT" if nf["distilled_count"] > 0 else ""

                                st.write(f"- 📄 **《{nf['filename']}》** ｜ 大小：`{nf['size_mb']:.2f} MB`{status_str}{dist_str}")

                else:

                    st.info("目前尚未有手寫筆記檔案。")

    

                # 開發者檔案庫總管快捷展開入口

                st.markdown("---")

                c_dev_hub1, c_dev_hub2 = st.columns([2.5, 1.5])

                with c_dev_hub1:

                    st.markdown("#### 🛠️ 開發者檔案庫總管 (在線檢視・體系組織・依內容智慧重命名)")

                    st.caption("您已獲開發者授權，可直接於下方展開全功能檔案總管：支援在線 PDF / 圖片預覽閱讀、考科體系組織與依據內文爭點一鍵 AI 智慧重命名。")

                with c_dev_hub2:

                    toggle_dev_hub = st.toggle("📂 展開檔案庫總管與重命名面板", value=False, key="toggle_sft_dev_hub")

    

                if toggle_dev_hub:

                    from developer_file_manager import render_developer_file_manager

                    render_developer_file_manager()

    

                st.divider()

                st.subheader("📝 個人筆記核心精華考點庫")

                user_sft_file = Path(DATA_DIR) / "training_data" / "law_exam_user_notes_sft.jsonl"

                if user_sft_file.exists():

                    try:

                        user_samples = []

                        with open(user_sft_file, "r", encoding="utf-8") as f_us:

                            for line in f_us:

                                l = line.strip()

                                if l:

                                    user_samples.append(json.loads(l))

                        st.caption(f"已提煉 **{len(user_samples)} 組** 手寫筆記專屬微調題解：")

                        for u_idx, us in enumerate(user_samples[:10], 1):

                            with st.expander(f"📌 【筆記題解 {u_idx}】{us.get('input', '')[:40]}..."):

                                st.caption(f"**指令**：{us.get('instruction')}")

                                st.write(f"**題目**：\n{us.get('input')}")

                                st.info(f"**解答**：\n{us.get('output')}")

                    except Exception as ue:

                        st.error(f"讀取筆記微調資料失敗: {ue}")

                else:

                    st.info("目前尚未生成個人筆記 SFT 檔案。")

    

        with sft_tab4:

            if not is_developer():

                st.warning("🔒 【開發者資料庫總覽與規格已鎖定】伺服器本機資料集路徑與訓練規格僅供開發者授權檢視。請於左側邊欄輸入開發者金鑰解鎖。")

            else:

                st.subheader("📊 筆記精煉資料庫總覽與規格")

                def _count_jsonl_lines(fp: Path) -> Tuple[Optional[int], bool, int]:
                    """動態統計 JSONL 筆數：<=50MB 精確計算，超大檔案以 2MB 樣本動態推估並快取，避免阻塞 UI。"""
                    if not fp.exists():
                        return None, False, 0
                    try:
                        stt = fp.stat()
                        f_size = stt.st_size
                        cache_key = (str(fp), stt.st_mtime, f_size)
                        cache_dict = globals().setdefault("_SFT_JSONL_COUNT_CACHE", {})
                        if cache_key in cache_dict:
                            return cache_dict[cache_key]
                        if f_size == 0:
                            res = (0, False, 0)
                        elif f_size <= 50 * 1024 * 1024:
                            lines_n = 0
                            last_byte = b"\n"
                            with open(fp, "rb") as f_cnt:
                                while True:
                                    buf = f_cnt.read(4 * 1024 * 1024)
                                    if not buf:
                                        break
                                    lines_n += buf.count(b"\n")
                                    last_byte = buf[-1:]
                            if last_byte != b"\n":
                                lines_n += 1
                            res = (lines_n, False, f_size)
                        else:
                            sample_sz = 2 * 1024 * 1024
                            with open(fp, "rb") as f_cnt:
                                sample = f_cnt.read(sample_sz)
                            s_lines = sample.count(b"\n")
                            est = int(round(f_size * (s_lines / max(1, len(sample))))) if s_lines > 0 else 1
                            res = (est, True, f_size)
                        cache_dict[cache_key] = res
                        return res
                    except Exception:
                        return None, False, 0

                def _fmt_jsonl_stat(stat_tuple: Tuple[Optional[int], bool, int], fallback: str) -> str:
                    cnt, is_est, f_size = stat_tuple
                    if cnt is None:
                        return fallback
                    if not is_est:
                        return f"{cnt:,} 筆"
                    size_label = f"{f_size / (1024**3):.2f} GB" if f_size >= 1024**3 else f"{f_size / (1024**2):.0f} MB"
                    return f"約 {cnt:,} 筆 ({size_label})"

                ver_file = Path(DATA_DIR) / "training_data" / "law_exam_verified_sft.jsonl"

                mas_file = Path(DATA_DIR) / "training_data" / "law_exam_master_sft_unified.jsonl"

                bal_file = Path(DATA_DIR) / "training_data" / "law_exam_balanced_weighted_sft.jsonl"

                ver_stat = _count_jsonl_lines(ver_file)
                bal_stat = _count_jsonl_lines(bal_file)
                mas_stat = _count_jsonl_lines(mas_file)

                c1, c2, c3 = st.columns(3)

                c1.metric("純核實核心庫 (100% 真跡)", _fmt_jsonl_stat(ver_stat, "建構中 / 未放置於本機"))

                c2.metric("混合加權平衡庫 (推薦)", _fmt_jsonl_stat(bal_stat, "未放置於本機 (節省空間)"))

                c3.metric("全量統一大庫", _fmt_jsonl_stat(mas_stat, "未放置於本機 (節省空間)"))

                ver_str = _fmt_jsonl_stat(ver_stat, "動態統計")
                bal_str = _fmt_jsonl_stat(bal_stat, "動態統計")
                mas_str = _fmt_jsonl_stat(mas_stat, "動態統計")

                st.markdown(f"""

                #### 🛡️ Hugging Face Arrow 綱要相容保證：

                每一筆 SFT 樣本均嚴格標準化為 5 大核心欄位，徹底杜絕訓練資料載入與分詞之型別異常：

                - `id`: 樣本唯一識別碼

                - `source_type`: 資料來源識別（手寫筆記 / 真實判決 / 憲法法庭 / 名師講義 / 模擬題庫 / 合成推理底模）

                - `instruction`: 任務系統指令（IRAC 申論、一試單選、評分診斷）

                - `input`: 案例情境或題目題幹

                - `output`: 標準完整解答或標準試題解析

    

                #### ⚖️ 資料庫組成比例與實證透明度 (Synthesis Ratio Disclosure)：

                - **純核實核心庫 ({ver_str})**：取自真實實質裁判、憲法法庭判決、歷年司律真題及考生個人筆記。

                - **混合加權平衡庫 ({bal_str})**：依 `source_type` 加權平衡真實高價值核心資料與結構化推理模板 (`synthesized_judicial_reasoning`)。

                - **全量統一大庫 ({mas_str})**：依實際檔案統計筆數計算，使用者應依 `source_type` 欄位區隔真實裁判（`verified_*`）與模板（`synthetic_*`）。

                - **標籤語意說明**：`source_type` 欄位以 `verified_` 前綴標記，係指資料來自非合成之真實政府裁判或考題採集管道（相對於模板生成資料），非代表每筆法學論述經由國家考試閱卷委員逐字人工法學公證。

    

                #### 🔄 兩種「續訓」技術模式之嚴謹區別：

                1. **同環境 Checkpoint 斷點續訓 (In-Session Resumption)**：

                   - 透過 `RESUME_FROM_CHECKPOINT=True`；

                   - **完整恢復**：模型權重 + AdamW 優化器狀態矩陣 + 學習率排程步數 + 亂數種子，無損接續前次中斷點。

                2. **跨 Session LoRA 熱啟動微調 (Cross-Session Continual Warm Start)**：

                   - 透過 `EXISTING_LORA_PATH` 指定已導出之 LoRA 目錄或 Zip 檔；

                   - **僅繼承權重**：優化器與學習率會重新初始化，展開第二階段增量遷移微調。

    

                #### 📜 資料性質與著作權遵循界限 (Legal & Copyright Boundaries)：

                - **公開公務資訊 (公共領域)**：實務裁判書、憲法裁判、公報、法規命令及考選部公務真題，依《著作權法》第 9 條第 1 項規定依法不得為著作權之標的，屬開放公務資訊。

                - **私人研析與學術文獻**：個人手寫筆記為考生著作，名師講義學說為著作人版權；依《著作權法》第 52 條及第 65 條，合理使用（Fair Use）之成立須視具體利用之目的、性質、所利用之質與量及其對潛在市場之影響個案審酌，本專案聲明僅為內部工程用途與限制提示，非授權判定，亦不具法律豁免效力；未獲權利人授權嚴禁將受保護教材進行公開傳輸、發布或商業營利。

                - **用途與免責聲明**：本資料集與微調模型純屬內部學術研究與個人自律解題訓練，使用者應自負資料來源之合法性責任；模型產生之推論亦不得取代合格律師之正式法律諮詢。

    

                #### 🚀 Google Colab / Kaggle 雲端微調執行指南：

                1. **Colab 訓練**：開啟專案目錄下 `train_colab.ipynb`，直接掛載 Google Drive 讀取資料集；

                2. **Kaggle 訓練**：開啟 `train_kaggle.ipynb`，支援自訂/官方平衡庫（具備全檔串流校驗與 SHA-256 審計）或推薦使用 Private Dataset 本地掛載；

                3. **顯卡規格**：Unsloth 4-bit 顯存優化核心限定使用 NVIDIA GPU（T4 / V100 / A100 / L4），不支援 TPU。

                """)

    

    # ----------------- 模式: 裁判大庫擴充 (入庫/刪原檔) -----------------



elif (globals().get("MODE_INGEST") and app_mode == globals().get("MODE_INGEST")) or any(k in str(app_mode) for k in ["大庫", "入庫", "judgements", "judgments", "擴充", "刪原檔"]):

    if not is_developer():
        st.header("📦 裁判資料庫管理與入庫維護")
        st.warning("🔒 【開發者模式已鎖定】此區僅限系統開發者使用，請於左側邊欄輸入開發者金鑰解鎖。")
    else:
        render_judgements_ingest_view()



# ----------------- 模式 10: 檔案總管 -----------------

elif app_mode == MODE_DEV_MANAGER or any(k in app_mode for k in ["檔案總管", "檔案庫", "總管"]):

    if not is_developer():

        st.header("🛠️ 開發者檔案庫總管")

        st.warning("🔒 【開發者模式已鎖定】此功能專供系統管理員與開發者進行法學講義筆記在線檢視、考科組織與依內容智慧重命名。請於左側邊欄輸入開發者金鑰解鎖。")

    else:

        from developer_file_manager import render_developer_file_manager

        render_developer_file_manager()