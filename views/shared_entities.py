# -*- coding: utf-8 -*-
"""Shared entity extraction, citation card, and judgment card UI helpers."""
# -*- coding: utf-8 -*-
"""Shared Streamlit UI rendering helpers (citations, entities, textbook, ingest)."""
from services.app_core import (
    Any,
    DATA_DIR,
    JudicialOpenDataClient,
    M5_SUB_APPEAL_CHAIN,
    MODE_SEARCH,
    MODE_SIX_CODES,
    MODE_SUMMARIZER,
    OUTPUT_CATALOG_PATH,
    Path,
    REPO_CATALOG_PATH,
    SIX_CODES_TAXONOMY,
    TextbookGenerator,
    base64,
    export_textbook_docx,
    export_textbook_pdf,
    fetch_topic_context,
    get_all_cached_chapter_ids,
    get_all_topics_for_subject,
    get_available_subjects,
    get_cached_chapter,
    get_subject_syllabus,
    html,
    json,
    logger,
    navigate_to,
    os,
    parse_official_opendata_record,
    re,
    st,
    sys,
    tempfile,
    time,
    verify_developer_password,
)
from services.db_service import (
    JudicialBatchMonthCrawler,
    _cached_get_full_text,
    get_million_db_engine,
)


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
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)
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
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)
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
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)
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

