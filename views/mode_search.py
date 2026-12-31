# -*- coding: utf-8 -*-
"""Mode view module extracted from app.py: mode_search."""
from __future__ import annotations
import html, json, logging, os, re, shutil, sqlite3, subprocess, sys, threading, time, urllib.parse, uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import pandas as pd
import streamlit as st
logger = logging.getLogger(__name__)

def render(ctx: Dict[str, Any]) -> None:
    COMMON_CASE_WORDS = ctx.get("COMMON_CASE_WORDS")
    COURTS_TAXONOMY = ctx.get("COURTS_TAXONOMY")
    JUDICIAL_TIME_RANGES = ctx.get("JUDICIAL_TIME_RANGES")
    LAW_DOMAIN_TAXONOMY = ctx.get("LAW_DOMAIN_TAXONOMY")
    LegalIssueQueryEngine = ctx.get("LegalIssueQueryEngine")
    M5_SUB_ADMIN_ORDERS = ctx.get("M5_SUB_ADMIN_ORDERS")
    M5_SUB_ADVANCED_SEARCH = ctx.get("M5_SUB_ADVANCED_SEARCH")
    M5_SUB_APPEAL_CHAIN = ctx.get("M5_SUB_APPEAL_CHAIN")
    M5_SUB_DISTINGUISHING = ctx.get("M5_SUB_DISTINGUISHING")
    M5_SUB_HOT_SEARCH = ctx.get("M5_SUB_HOT_SEARCH")
    M5_SUB_ISSUES = ctx.get("M5_SUB_ISSUES")
    M5_SUB_MODES = ctx.get("M5_SUB_MODES")
    M5_SUB_UNIFIED_CORPUS = ctx.get("M5_SUB_UNIFIED_CORPUS")
    MODE_ANS = ctx.get("MODE_ANS")
    MODE_EVAL = ctx.get("MODE_EVAL")
    MODE_QA = ctx.get("MODE_QA")
    MODE_SEARCH = ctx.get("MODE_SEARCH")
    MODE_SIX_CODES = ctx.get("MODE_SIX_CODES")
    MODE_SUMMARIZER = ctx.get("MODE_SUMMARIZER")
    _cached_get_full_text = ctx.get("_cached_get_full_text")
    _cached_get_order_details = ctx.get("_cached_get_order_details")
    generate_judicial_search_urls = ctx.get("generate_judicial_search_urls")
    get_all_precedent_options = ctx.get("get_all_precedent_options")
    get_appeal_chain_engine = ctx.get("get_appeal_chain_engine")
    get_cross_reference_engine = ctx.get("get_cross_reference_engine")
    get_curated_issues_by_chapter = ctx.get("get_curated_issues_by_chapter")
    get_million_db_engine = ctx.get("get_million_db_engine")
    get_taxonomy_chapters_for_subject = ctx.get("get_taxonomy_chapters_for_subject")
    get_unified_corpus_engine = ctx.get("get_unified_corpus_engine")
    navigate_to = ctx.get("navigate_to")
    normalize_article_no = ctx.get("normalize_article_no")
    render_formatted_article_quote = ctx.get("render_formatted_article_quote")
    render_lawsource_judgment_card = ctx.get("render_lawsource_judgment_card")
    resolve_m5_sub_mode = ctx.get("resolve_m5_sub_mode")
    search_precedents_advanced = ctx.get("search_precedents_advanced")
    set_pending_widget_value = ctx.get("set_pending_widget_value")
    sync_pending_widget_keys = ctx.get("sync_pending_widget_keys")
    st.header("🔍 全國法學判解檢索與深度研析中心")
    st.caption("全面整合【專業布林邏輯精準檢索】、【全方位法學統一檢索】、【AI 判決精華深度摘要】與【案例橫向比對 (Case Distinguishing)】，直通審級脈絡、權威法學庫與司法院 30 年判決，支援一站式爭點與判解秒級研析。")
    st.divider()
    m5_sub_modes = M5_SUB_MODES
    resolved_sub_label = resolve_m5_sub_mode(st.session_state.get("m5_sub_mode_idx", 0))
    sync_pending_widget_keys(["m5_sub_module_radio"])
    if st.session_state.get("m5_sub_module_radio") not in m5_sub_modes:
        st.session_state["m5_sub_module_radio"] = resolved_sub_label
    if st.toggle("🎯 開啟「司律高頻爭點體系速查」（實務 × 學說 × 關聯法條一鍵跳轉）", value=False, key="tgl_m5_issue_search_panel"):
        with st.container(border=True):
            try:
                from views.issue_search_panel import render_issue_search_panel
                render_issue_search_panel(mode_six_codes=MODE_SIX_CODES, mode_qa=MODE_QA, key_prefix="m5_isp")
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)
    # [P37_FACT_XRAY_WIRED]
    if st.toggle("🔬 開啟案例事實 X 光機（四層混合爭點編譯 × 對抗式變形題）", value=False, key="p37_open_fact_xray"):
        with st.container(border=True):
            try:
                from views.fact_xray_panel import render_fact_xray_panel
                render_fact_xray_panel(mode_six_codes=MODE_SIX_CODES, mode_qa=MODE_QA, key_prefix="m5_fxray")
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)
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
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)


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
                                except Exception as _exc:
                                    logger.debug("suppressed: %s", _exc)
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

                        # P47 Loop A：檢索結果即時正負回饋與黃金 SFT 收錄（寫入 user_feedback_events 與 retrieval_weight_deltas）
                        _sfb1, _sfb2, _sfb3 = st.columns(3)
                        _q_ctx_str = f"{lb_cause} {lb_argument} {lb_statute} {lb_opinion}".strip() or c_id
                        with _sfb1:
                            if st.button("👍 精準命中", key=f"btn_m5_fb_pos_{idx}", width="stretch"):
                                from engines.feedback_flywheel import record_xray_feedback
                                record_xray_feedback(fact_text=_q_ctx_str, issue_id=c_id, is_positive=True, source_view="mode_search")
                                st.toast(f"已記錄精準命中並強化權重：{c_id}")
                        with _sfb2:
                            if st.button("👎 離題降權", key=f"btn_m5_fb_neg_{idx}", width="stretch"):
                                from engines.feedback_flywheel import record_xray_feedback
                                record_xray_feedback(fact_text=_q_ctx_str, issue_id=c_id, is_positive=False, source_view="mode_search")
                                st.toast(f"已記錄離題降權：{c_id}")
                        with _sfb3:
                            if st.button("⭐ 存為黃金 SFT", key=f"btn_m5_fb_sft_{idx}", width="stretch"):
                                from engines.feedback_flywheel import record_feedback_event
                                record_feedback_event(
                                    source_view="mode_search",
                                    action_type="save_gold_sft",
                                    target_type="search_result",
                                    target_id=c_id,
                                    payload={"question": _q_ctx_str, "answer": f"{c_id}：{str(r.get('holding') or r.get('issue') or r.get('title') or '')[:2000]}"},
                                )
                                st.toast(f"已收錄為黃金 SFT 樣本：{c_id}")
                try:
                    from views.judgment_matrix import render_judgment_matrix_section
                    render_judgment_matrix_section(lb_results, session_prefix="m5_adv_matrix")
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)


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
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)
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
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)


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
                                except Exception as _exc:
                                    logger.debug("suppressed: %s", _exc)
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
