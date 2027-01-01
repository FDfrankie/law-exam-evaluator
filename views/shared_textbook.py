# -*- coding: utf-8 -*-
"""Shared textbook learning view and Stage 1 exam answer reset helper."""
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


from views.shared_entities import is_developer, render_citation_quick_cards


@st.cache_data(ttl=600, show_spinner=False)
def _cached_fetch_topic_context(
    topic_id: str,
    title: str,
    articles_t: tuple,
    concepts_t: tuple,
):
    return fetch_topic_context(
        {
            "id": topic_id,
            "title": title,
            "articles": list(articles_t),
            "core_concepts": list(concepts_t),
        }
    )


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


    # 自動預覽關聯條文與司法權威判例要旨（Lazy Load，避免首次進頁阻塞 80s+）
    with st.expander("🔍 預覽本講關聯法條全文與司法權威判例要旨（即時聯動六法大庫）", expanded=False):
        _load_tb_ctx = st.checkbox(
            "📡 立即聯動六法全書與裁判大庫載入預覽",
            value=False,
            key=f"chk_tb_preview_{sel_topic['id']}",
        )
        if _load_tb_ctx:
            with st.spinner("正在聯動六法全書與裁判大庫..."):
                ctx_preview = _cached_fetch_topic_context(
                    str(sel_topic.get("id", "")),
                    str(sel_topic.get("title", "")),
                    tuple(str(x) for x in sel_topic.get("articles", [])),
                    tuple(str(x) for x in sel_topic.get("core_concepts", [])),
                )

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
        else:
            st.caption("為維持頁面秒開，勾選上方開關後再即時查詢六法與裁判大庫（結果自動快取 10 分鐘）。")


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


