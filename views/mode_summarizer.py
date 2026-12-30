# -*- coding: utf-8 -*-
"""Mode view module extracted from app.py: mode_summarizer."""
from __future__ import annotations
import html, json, logging, os, re, shutil, sqlite3, subprocess, sys, threading, time, urllib.parse, uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import pandas as pd
import streamlit as st
logger = logging.getLogger(__name__)

def render(ctx: Dict[str, Any]) -> None:
    AILegalSummarizer = ctx.get("AILegalSummarizer")
    MODE_ANS = ctx.get("MODE_ANS")
    MODE_EVAL = ctx.get("MODE_EVAL")
    find_legal_doc_by_citation = ctx.get("find_legal_doc_by_citation")
    get_all_precedent_options = ctx.get("get_all_precedent_options")
    get_citation_verifier = ctx.get("get_citation_verifier")
    get_judgment_summarizer = ctx.get("get_judgment_summarizer")
    hashlib = ctx.get("hashlib")
    is_developer = ctx.get("is_developer")
    navigate_to = ctx.get("navigate_to")
    parse_document = ctx.get("parse_document")
    render_citation_quick_cards = ctx.get("render_citation_quick_cards")
    render_clickable_legal_entities = ctx.get("render_clickable_legal_entities")
    render_judgements_ingest_view = ctx.get("render_judgements_ingest_view")
    render_lawsource_judgment_card = ctx.get("render_lawsource_judgment_card")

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
        ("111憲判2", "📜 111憲判2 (回復名譽處分案)")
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
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)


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
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)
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
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)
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

        if st.button("⭐ 將此摘要存為黃金 SFT 範例", key="btn_sum_save_gold_sft", width="stretch"):
            from engines.feedback_flywheel import record_feedback_event
            record_feedback_event(
                source_view="mode_summarizer",
                action_type="save_gold_sft",
                target_type="judgment_summary",
                target_id=active_title[:120],
                payload={"question": f"請精鍊【{active_title}】之核心爭點與裁判要旨。", "answer": str(sum_res.get("markdown_result") or "")[:4000]},
            )
            st.toast("已收錄為黃金 SFT 候選範例！")


    # 批次匯入司法院開放資料擴充大庫區塊（僅限開發者模式開啟）
    if is_developer():
        st.divider()
        with st.expander("📦 裁判資料庫擴充與管理", expanded=False):
            render_judgements_ingest_view()
