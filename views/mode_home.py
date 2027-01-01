# -*- coding: utf-8 -*-
"""Mode view module extracted from app.py: mode_home."""
from __future__ import annotations
import html, json, logging, os, re, shutil, sqlite3, subprocess, sys, threading, time, urllib.parse, uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import pandas as pd
import streamlit as st
logger = logging.getLogger(__name__)


@st.cache_data(ttl=300, show_spinner=False)
def _cached_due_weak_issues_home(limit: int = 5):
    try:
        from engines.fact_reasoner import get_due_weak_issues
        return list(get_due_weak_issues(limit=limit) or [])
    except Exception as exc:
        logger.debug("due weak issues skipped: %s", exc)
        return []


@st.cache_data(ttl=300, show_spinner=False)
def _cached_blind_spot_radar_home(limit: int = 8, only_note_gap: bool = False):
    try:
        from legal_kg_builder import get_blind_spot_radar
        return list(get_blind_spot_radar(limit=limit, only_note_gap=only_note_gap) or [])
    except Exception as exc:
        logger.debug("blind spot radar skipped: %s", exc)
        return []


@st.cache_data(ttl=300, show_spinner=False)
def _cached_subject_accuracy_home(_fn_id: str, _fn):
    try:
        return dict(_fn() or {}) if callable(_fn) else {}
    except Exception as exc:
        logger.debug("subject accuracy stats skipped: %s", exc)
        return {}


@st.cache_data(ttl=300, show_spinner=False)
def _cached_db_note_meta_count_home() -> Optional[int]:
    try:
        import distill_samsung_notes as _dsn_wb
        return len(_dsn_wb.get_existing_db_note_meta())
    except Exception:
        return None


@st.cache_data(ttl=300, show_spinner=False)
def _cached_realtime_db_stats_home(_fn_id: str, _fn) -> Dict[str, Any]:
    try:
        return dict(_fn() or {}) if callable(_fn) else {}
    except Exception as exc:
        logger.debug("realtime db stats skipped: %s", exc)
        return {
            "total_precedents": 0,
            "total_constitutional": 0,
            "total_authority": 0,
            "total_judgments": 0,
            "db_mode": "core",
            "is_fallback": True,
            "is_cloud_fallback": True,
        }


def render(ctx: Dict[str, Any]) -> None:
    MODE_ANS = ctx.get("MODE_ANS")
    MODE_BANK = ctx.get("MODE_BANK")
    MODE_EVAL = ctx.get("MODE_EVAL")
    MODE_GEN = ctx.get("MODE_GEN")
    MODE_QA = ctx.get("MODE_QA")
    MODE_SEARCH = ctx.get("MODE_SEARCH")
    MODE_SFT = ctx.get("MODE_SFT")
    MODE_SIX_CODES = ctx.get("MODE_SIX_CODES")
    MODE_SUMMARIZER = ctx.get("MODE_SUMMARIZER")
    MODE_TEXTBOOK = ctx.get("MODE_TEXTBOOK")
    _clear_stage1_exam_answers = ctx.get("_clear_stage1_exam_answers")
    get_cached_home_corpus_stats = ctx.get("get_cached_home_corpus_stats")
    get_cached_question_pool_stats = ctx.get("get_cached_question_pool_stats")
    get_cached_stage1_mcqs = ctx.get("get_cached_stage1_mcqs")
    get_realtime_database_stats = ctx.get("get_realtime_database_stats")
    get_subject_accuracy_stats = ctx.get("get_subject_accuracy_stats")
    get_wrong_mcqs = ctx.get("get_wrong_mcqs")
    is_developer = ctx.get("is_developer")
    navigate_to = ctx.get("navigate_to")
    save_author_feedback = ctx.get("save_author_feedback")
    set_pending_widget_value = ctx.get("set_pending_widget_value")
    sync_pending_widget_keys = ctx.get("sync_pending_widget_keys")

    # 先取得動態即時資料庫統計（快取 300s 避免每次 rerun 重開 SQLite 全表 COUNT）
    _db_fn_id = f"{getattr(get_realtime_database_stats, '__module__', '')}.{getattr(get_realtime_database_stats, '__qualname__', '')}"
    db_stats = _cached_realtime_db_stats_home(_db_fn_id, get_realtime_database_stats)
    _jud_cnt = int(db_stats.get("total_judgments", 0) or 0)
    _db_mode = db_stats.get("db_mode", "core")
    if _db_mode == "master" and _jud_cnt >= 1_000_000:
        _hero_status_badge = f"{_jud_cnt // 10000:,} 萬+ 裁判母庫即時連線"
        _hero_db_chip = f"{_jud_cnt:,} 筆實體裁判母庫"
    elif _db_mode == "remote":
        _hero_status_badge = "本機裁判母庫遠端橋接就緒"
        _hero_db_chip = "本機裁判母庫即時連線"
    elif _jud_cnt > 0:
        _hero_status_badge = f"{_jud_cnt:,} 筆司律精萃裁判子庫就緒"
        _hero_db_chip = f"{_jud_cnt:,} 筆實務精萃裁判"
    else:
        _hero_status_badge = "權威判例與憲判大庫就緒"
        _hero_db_chip = f"{db_stats.get('total_authority', 0):,} 筆釋字憲判與判例"
    hero_html = f"""<div class="law-masthead">
    <div class="law-masthead-top">
        <span class="law-masthead-brand">LAWEXAM // JUDICIAL RESEARCH &amp; BAR EXAM WORKSPACE</span>
        <span class="law-masthead-status"><span class="status-dot-live"></span><span>{_hero_status_badge}</span></span>
    </div>
    <h1>司律考試批閱、命題、判解檢索與六法研析平台</h1>
    <p class="law-masthead-sub">
        以實務判解、全國現行六法與歷屆司律真題為單一真源，整合手寫試卷批閱、IRAC 擬答推演與案號真實性查核的專業法學研究工作台。
    </p>
    <div class="law-masthead-pills">
        <span class="law-masthead-pill">{_hero_db_chip}</span>
        <span class="law-masthead-pill">全國六法與中央行政命令</span>
        <span class="law-masthead-pill">手寫試卷掃描批閱</span>
        <span class="law-masthead-pill">IRAC 結構化擬答</span>
        <span class="law-masthead-pill">裁判案號真實性核對</span>
    </div>
    </div>"""
    st.markdown(hero_html, unsafe_allow_html=True)
    # Harvey / Lawsnote AI 風格：首頁快速工作流入口（Dissolving Prompts）
    _ql_c1, _ql_c2, _ql_c3, _ql_c4 = st.columns(4)
    with _ql_c1:
        if st.button("實務判解檢索", key="btn_home_quick_search", width="stretch", type="primary"):
            navigate_to(MODE_SEARCH)
    with _ql_c2:
        if st.button("查閱智慧六法", key="btn_home_quick_six", width="stretch"):
            navigate_to(MODE_SIX_CODES)
    with _ql_c3:
        if st.button("AI 法律問答", key="btn_home_quick_qa", width="stretch"):
            navigate_to(MODE_QA)
    with _ql_c4:
        if st.button("手寫試卷批閱", key="btn_home_quick_eval", width="stretch"):
            navigate_to(MODE_EVAL)

    # 今日讀書工作台
    with st.container(border=True):
        st.markdown("#### 📅 今日讀書工作台")
        wb_c1, wb_c2, wb_c3 = st.columns(3)
        with wb_c1:
            try:
                _acc_fn_id = f"{getattr(get_subject_accuracy_stats, '__module__', '')}.{getattr(get_subject_accuracy_stats, '__qualname__', '')}"
                _acc_stats = _cached_subject_accuracy_home(_acc_fn_id, get_subject_accuracy_stats)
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
                _wb_meta_cnt = _cached_db_note_meta_count_home()
                st.metric("個人筆記庫", f"{_wb_meta_cnt} 份" if _wb_meta_cnt is not None else "—")
            else:
                st.metric("實務裁判收錄", f"{_jud_cnt:,} 筆")
            if st.button("⚖️ 查閱智慧六法", key="btn_wb_six", width="stretch"):
                navigate_to(MODE_SIX_CODES)
        with st.expander("🎯 考點盲區熱力雷達（高頻考點 × 實務變動 × 筆記缺口）", expanded=False):
            if not st.toggle("載入考點盲區熱力雷達（按需查詢，加速首屏）", value=False, key="tgl_home_load_radar"):
                st.caption("為加速首屏渲染，盲區雷達採按需載入；開啟上方開關即時計算。")
            else:
                _due_items = _cached_due_weak_issues_home(5)
                if _due_items:
                    st.markdown("**🔥 待複習個人弱點爭點（SM-2 遺忘曲線）：**")
                    for _di in _due_items:
                        st.caption(f"• `{_di.get('subject', '')}` **{_di.get('title', _di.get('issue_id'))}**（錯 `{_di.get('misses', 0)}` 次｜難度 `{_di.get('ease_factor', 2.5)}`）")
                    st.divider()
                _radar_rows = _cached_blind_spot_radar_home(8, False)
                if not _radar_rows:
                    st.caption("尚未建置四維知識圖譜盲區分數（可執行 `python legal_kg_builder.py --build` 生成）。")
                else:
                    st.caption("依 `Exam Heat × Practice Volatility × Note Coverage Gap` 排序之優先攻略法條：")
                    for _ri, _rr in enumerate(_radar_rows):
                        _rc1, _rc2, _rc3 = st.columns([3.5, 1.0, 1.0])
                        _rm = _rr.get("meta") or {}
                        with _rc1:
                            _gap_tag = "📝 筆記缺漏" if float(_rr.get("note_coverage_gap", 0)) >= 0.8 else "✅ 已有筆記"
                            st.markdown(
                                f"**{_ri + 1}. {_rr.get('label')}**｜熱力 `{_rr.get('blind_spot_score')}` "
                                f"（考頻 `{_rr.get('exam_heat')}` / 變動 `{_rr.get('practice_volatility')}` / {_gap_tag} / 參考 `{_rm.get('ref_count', 0)}`）"
                            )
                        with _rc2:
                            if st.button("查條文", key=f"btn_radar_six_{_ri}", width="stretch"):
                                _lbl = str(_rr.get("label") or "")
                                _m_rs = re.match(r"^(.+?)第([0-9]+(?:-[0-9]+)?)條$", _lbl)
                                if _m_rs:
                                    navigate_to(MODE_SIX_CODES, extra_state={"six_codes_search_kw": f"{_m_rs.group(1)}第{_m_rs.group(2)}條"})
                                else:
                                    navigate_to(MODE_SIX_CODES)
                        with _rc3:
                            if st.button("生題練", key=f"btn_radar_gen_{_ri}", width="stretch"):
                                navigate_to(MODE_GEN, extra_state={"gen_from_statute_topic": str(_rr.get("label") or "")})
        with st.expander("⭐ 我的考前爭點本", expanded=False):
            if st.toggle("載入我的考前爭點本（按需讀取，加速首屏）", value=False, key="tgl_home_load_bookmarks"):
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
                        except Exception as _exc:
                            logger.debug("suppressed: %s", _exc)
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
                        except Exception as _exc:
                            logger.debug("suppressed: %s", _exc)
                    with _bm_c3:
                        if st.button("🧹 清空全部", key="btn_clear_bookmarks_home", width="stretch"):
                            clear_bookmarks(is_dev=_dev_bm)
                            st.rerun()
            else:
                st.caption("為加速首屏渲染，爭點本與匯出工具採按需載入；開啟上方開關即可檢視與匯出。")

    # 內嵌歷次評分成長曲線與弱點診斷（Feature #4，按需載入避免首屏掃描 DriveFS）
    if st.toggle("📊 展開歷次評分成長曲線與弱點診斷（按需載入）", value=False, key="tgl_home_load_eval_analytics"):
        try:
            from views.analytics_helper import render_evaluation_analytics_panel
            render_evaluation_analytics_panel(expanded=True)
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)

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
        if st.toggle("📅 載入 SM-2 遺忘曲線到期／薄弱爭點複習清單", value=False, key="tgl_home_load_sm2_due"):
            try:
                weak_due = _cached_due_weak_issues_home(8)
                if weak_due:
                    with st.expander(f"📅 SM-2 遺忘曲線：今日到期／薄弱爭點複習 ({len(weak_due)} 項)", expanded=True):
                        for _wi, _wd in enumerate(weak_due):
                            st.markdown(
                                f"- **{_wd.get('subject')}｜{_wd.get('title') or _wd.get('issue_id')}** "
                                f"（漏誤 `{_wd.get('misses', 0)}` 次 ／ 命中 `{_wd.get('hits', 0)}` 次 ／ 複習間隔 `{_wd.get('interval_days', 1)}` 天）"
                            )
                else:
                    st.caption("目前尚無到期之薄弱爭點。")
            except Exception as _exc:
                logger.debug("SM-2 due issues load skipped: %s", _exc)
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
