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
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)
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
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)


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
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)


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
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)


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


                    pass  # editorial UI: no balloons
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
                            pass  # editorial UI: no balloons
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
                        except Exception as _exc:
                            logger.debug("suppressed: %s", _exc)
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
                            pass  # editorial UI: no balloons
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
                        except Exception as _exc:
                            logger.debug("suppressed: %s", _exc)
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
                                except Exception as _exc:
                                    logger.debug("suppressed: %s", _exc)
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
                    pass  # editorial UI: no balloons
                    new_sz = out_p.stat().st_size / (1024 * 1024)
                    gz_p = Path(str(out_p) + ".gz")
                    gz_sz_txt = f"\n- 🗜️ 壓縮包容量：`{gz_p.stat().st_size / (1024 * 1024):.1f} MB`" if gz_p.exists() else ""
                    st.success(f"🎉 **司律核心精華子庫提煉成功！**\n\n- 📁 子庫路徑：`{out_p}`\n- 📦 子庫容量：`{new_sz:.1f} MB`{gz_sz_txt}\n- ⚡ 涵蓋全量釋字、憲判字、經典判例與分層實務標竿裁判！")
                    time.sleep(2)
                    st.rerun()
                except Exception as ce:
                    st.error(f"萃取作業失敗: {ce}")
