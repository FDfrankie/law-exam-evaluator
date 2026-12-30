# -*- coding: utf-8 -*-
"""
LawExamData 主路由入口（< 1,000 行模組化架構）。
各功能頁面拆分至 `views/mode_*.py` 與 `views/shared_views.py`，核心快取與資料庫存取拆分至 `services/`。
"""

from services.app_core import (
    AILegalSummarizer,
    Any,
    COMMON_CASE_WORDS,
    CORE_EXAM_SUBJECTS,
    CORE_ISSUES_TAXONOMY,
    COURTS_TAXONOMY,
    DATA_DIR,
    Dict,
    Image,
    JUDICIAL_TIME_RANGES,
    JudicialOpenDataClient,
    LAW_DOMAIN_TAXONOMY,
    LEGAL_CONSULTATION_DOMAINS,
    LawExamBankCrawler,
    LawExamEvaluator,
    LawExamGenerator,
    LegalIssueQueryEngine,
    LegalQAEngine,
    M5_SUB_ADMIN_ORDERS,
    M5_SUB_ADVANCED_SEARCH,
    M5_SUB_APPEAL_CHAIN,
    M5_SUB_DISTINGUISHING,
    M5_SUB_HOT_SEARCH,
    M5_SUB_ISSUES,
    M5_SUB_MODES,
    M5_SUB_UNIFIED_CORPUS,
    MODE_ANS,
    MODE_BANK,
    MODE_DEV_MANAGER,
    MODE_EVAL,
    MODE_GEN,
    MODE_HOME,
    MODE_INGEST,
    MODE_QA,
    MODE_SEARCH,
    MODE_SFT,
    MODE_SIX_CODES,
    MODE_SUMMARIZER,
    MODE_TEXTBOOK,
    MillionJudgmentsSQLiteEngine,
    OUTPUT_CATALOG_PATH,
    OUTPUT_MODES,
    Optional,
    Path,
    QUERY_TYPES,
    RAW_DATA_DIR,
    REPO_CATALOG_PATH,
    SIX_CODES_TAXONOMY,
    SUBJECT_ADMIN_LAW,
    SUBJECT_CIVIL_LAW,
    SUBJECT_CIVIL_PROC,
    SUBJECT_COMMERCIAL_LAW,
    SUBJECT_CONST_LAW,
    SUBJECT_CRIMINAL_LAW,
    SUBJECT_CRIMINAL_PROC,
    SixCodesDeepAnnotator,
    TextbookGenerator,
    Tuple,
    USER_STANDPOINTS,
    _cur_dir,
    _raw_get_appeal_chain_engine,
    _raw_get_cross_reference_engine,
    _raw_get_judgment_summarizer,
    _raw_get_unified_corpus_engine,
    _six_codes_load_error,
    archive_uploaded_note,
    archive_uploaded_question,
    base64,
    calculate_excessive_interest_and_penalty,
    calculate_inheritance_shares,
    calculate_marital_property_division,
    calculate_occupational_accident_compensation,
    calculate_personal_injury_damages,
    calculate_severance_pay,
    calculate_statutory_interest,
    calculate_vehicle_depreciation,
    clear_six_codes_cache,
    crawl_and_synthesize_admin_rulings,
    export_evaluation_docx,
    export_evaluation_pdf,
    export_legal_notice_docx,
    export_legal_notice_pdf,
    export_litigation_advice_docx,
    export_litigation_advice_pdf,
    export_mcq_exam_docx,
    export_mcq_exam_pdf,
    export_mediation_pdf,
    export_model_answer_docx,
    export_model_answer_pdf,
    export_textbook_docx,
    export_textbook_pdf,
    export_wrong_mcqs_csv,
    fetch_and_cache_article_legislative_details,
    fetch_topic_context,
    find_legal_doc_by_citation,
    format_legal_article_text,
    generate_judicial_search_urls,
    get_admin_rulings_for_article,
    get_all_administrative_rulings,
    get_all_cached_chapter_ids,
    get_all_precedent_options,
    get_all_topics_for_subject,
    get_appeal_chain_engine,
    get_article_annotations,
    get_article_legislative_details,
    get_available_domains,
    get_available_subjects,
    get_cached_chapter,
    get_chapters,
    get_chorder_regulations_map,
    get_community_questions,
    get_constitutional_article_url,
    get_cross_reference_engine,
    get_curated_issues_by_chapter,
    get_gemini_api_key,
    get_gemini_api_key_source,
    get_issues,
    get_judgment_summarizer,
    get_judicial_article_url,
    get_law_articles,
    get_law_key_regulations,
    get_law_legislative_history,
    get_laws_in_branch,
    get_ly_article_url,
    get_mcq_bank_manager,
    get_moj_article_url,
    get_question_pool_stats,
    get_regulation_full_details,
    get_sections,
    get_statutes_by_domain,
    get_subject_accuracy_stats,
    get_subject_syllabus,
    get_subject_topics_taxonomy,
    get_taxonomy_chapters_for_subject,
    get_unified_corpus_engine,
    get_wrong_mcqs,
    hashlib,
    html,
    infer_subject_from_text,
    init_directories,
    inject_global_styles,
    inject_reading_font_size,
    io,
    json,
    load_all_existing_stage1_mcqs,
    load_community_notes,
    load_community_questions,
    load_six_codes_data,
    logger,
    logging,
    mark_wrong_mcq_mastered,
    navigate_to,
    normalize_article_no,
    normalize_subject_key,
    ocr_handwritten_images,
    os,
    parse_article_query,
    parse_document,
    parse_official_opendata_record,
    re,
    record_wrong_mcq,
    render_developer_submission_viewer_ui,
    render_exam_pacing_timer,
    render_formatted_article_html,
    render_formatted_article_quote,
    render_shared_question_pool_ui,
    render_stage2_mock_arena_panel,
    render_study_timer_widget,
    render_wrong_mcq_notebook_panel,
    resolve_m5_sub_mode,
    safe_requests_get,
    sanitize_article_title,
    save_author_feedback,
    save_community_question,
    save_questions_to_pool,
    save_user_exam_submission,
    search_articles,
    search_community_questions,
    search_precedents_advanced,
    set_pending_widget_value,
    sqlite3,
    st,
    sync_pending_widget_keys,
    synthesize_article_legislative_details,
    sys,
    tempfile,
    threading,
    time,
    urllib,
    verify_developer_password,
)
from services.db_service import (
    JudicialBatchMonthCrawler,
    MIN_VALID_DB_SIZE,
    RELEASE_DB_URL,
    RELEASE_DB_VERSION,
    RELEASE_TAG_URL,
    _DB_ASSETS_INITIALIZED,
    _DB_ASSETS_LOCK,
    _LazyDriveNotes,
    _cached_get_full_text,
    _cached_get_order_details,
    _config_get_db_path,
    distill_single_note_file,
    drive_notes,
    ensure_database_assets,
    get_cached_community_notes,
    get_cached_community_questions,
    get_cached_coursework_index,
    get_cached_home_corpus_stats,
    get_cached_question_pool_stats,
    get_cached_stage1_mcqs,
    get_cached_user_sft_samples,
    get_db_path,
    get_exam_bank_crawler,
    get_google_drive_notes_list,
    get_million_db_engine,
    get_realtime_database_stats,
    load_all_drive_notes,
    read_note_text,
    sync_all_drive_notes_to_samsung_notes,
)
from views.shared_views import (
    _clear_stage1_exam_answers,
    extract_legal_entities,
    get_semantic_file_name,
    is_developer,
    render_citation_quick_cards,
    render_clickable_legal_entities,
    render_developer_pdf_action_bar,
    render_judgements_ingest_view,
    render_lawsource_judgment_card,
    render_textbook_learning_view,
)
from core_issues_taxonomy import get_subject_topics_taxonomy as _core_get_taxonomy
from config import get_db_path as _config_get_db_path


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
    try:
        _db_info = get_million_db_engine().get_db_info()
        _db_mode = str(_db_info.get("mode", "none"))
        _db_cnt = int(_db_info.get("count", 0) or 0)
        _db_label_map = {
            "master": f"本機全量母庫 · {_db_cnt:,} 筆",
            "core": f"精萃核心子庫 · {_db_cnt:,} 筆",
            "remote": f"遠端橋接大庫 · {_db_cnt:,} 筆",
            "authority": f"權威判例憲判 · {_db_cnt:,} 筆",
        }
        _sb_db_text = _db_label_map.get(_db_mode, str(_db_info.get("title", "法學資料庫已連線")))
    except Exception as _exc:
        logger.debug("suppressed: %s", _exc)
        _sb_db_text = "法學資料庫已連線"
    st.markdown(
        f"""<div class="sidebar-brand-box">
            <div class="sidebar-wordmark">司律法學研究工作台</div>
            <div class="sidebar-tagline">LAWEXAM · LEGAL AI WORKSPACE</div>
            <div class="sidebar-db-pill"><span class="status-dot-live"></span><span>{html.escape(_sb_db_text)}</span></div>
        </div>""",
        unsafe_allow_html=True,
    )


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
    st.markdown("""<div style="font-size: 0.76rem; font-weight: 600; color: #5A6270; margin: 8px 0 10px 2px; padding-bottom: 6px; border-bottom: 1px solid #DDD8CE; letter-spacing: 0.08em;">
功能目錄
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
# 模組化功能模式分流路由 (12 Modes -> views/mode_*.py, 強型別 AppContext 白名單注入)
# ==============================================================================
from services.app_context import build_app_context as _build_app_context
_ctx = _build_app_context(globals(), app_mode=str(app_mode or ""), drive_notes=globals().get("drive_notes"))

if app_mode == MODE_HOME:
    from views.mode_home import render as _render_mode_home
    _render_mode_home(_ctx)
elif app_mode == MODE_TEXTBOOK or any(k in str(app_mode) for k in ["教科書", "體系教科書", "專題教科書", "自學", "教材"]):
    from views.mode_eval import render as _render_mode_eval
    _render_mode_eval(_ctx)
elif app_mode == MODE_EVAL or any(k in app_mode for k in ["試卷", "評分", "批改", "手寫"]):
    from views.mode_eval import render as _render_mode_eval
    _render_mode_eval(_ctx)
elif app_mode == MODE_GEN or any(k in app_mode for k in ["模擬", "命題", "出題"]):
    from views.mode_gen import render as _render_mode_gen
    _render_mode_gen(_ctx)
elif app_mode == MODE_BANK or any(k in app_mode for k in ["真題", "題庫"]):
    from views.mode_bank import render as _render_mode_bank
    _render_mode_bank(_ctx)
elif app_mode == MODE_ANS or any(k in app_mode for k in ["擬答", "示範擬答"]):
    from views.mode_ans import render as _render_mode_ans
    _render_mode_ans(_ctx)
elif app_mode == MODE_SEARCH or any(k in app_mode for k in ["法學檢索", "統一法學", "檢索", "爭點"]):
    from views.mode_search import render as _render_mode_search
    _render_mode_search(_ctx)
elif app_mode == MODE_QA or any(k in app_mode for k in ["問答", "法律問題", "法律諮詢", "智慧問答", "生活法律", "時事"]):
    from views.mode_qa import render as _render_mode_qa
    _render_mode_qa(_ctx)
elif app_mode == MODE_SUMMARIZER or any(k in app_mode for k in ["精鍊", "裁判", "摘要", "函釋", "起訴書"]):
    from views.mode_summarizer import render as _render_mode_summarizer
    _render_mode_summarizer(_ctx)
elif app_mode == MODE_SIX_CODES or any(k in app_mode for k in ["六法", "法條"]):
    from views.mode_six_codes import render as _render_mode_six_codes
    _render_mode_six_codes(_ctx)
elif app_mode == MODE_SFT or any(k in app_mode for k in ["筆記", "蒸餾", "微調", "SFT", "煉金"]):
    from views.mode_sft import render as _render_mode_sft
    _render_mode_sft(_ctx)
elif (globals().get("MODE_INGEST") and app_mode == globals().get("MODE_INGEST")) or any(k in str(app_mode) for k in ["判解匯入", "資料匯入", "備份"]):
    from views.mode_sft import render as _render_mode_sft
    _render_mode_sft(_ctx)
elif app_mode == MODE_DEV_MANAGER or any(k in app_mode for k in ["檔案總管", "檔案庫", "總管"]):
    from views.mode_sft import render as _render_mode_sft
    _render_mode_sft(_ctx)
