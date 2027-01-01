# -*- coding: utf-8 -*-
"""Mode view module extracted from app.py: mode_six_codes."""
from __future__ import annotations
import html, json, logging, os, re, shutil, sqlite3, subprocess, sys, threading, time, urllib.parse, uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import pandas as pd
import streamlit as st
logger = logging.getLogger(__name__)


@st.cache_data(ttl=3600, show_spinner=False)
def _cached_search_articles_six(_kw: str, _lw: str, _br: str):
    from six_codes_engine import search_articles as _sa
    return _sa(keyword=_kw, selected_law=_lw, selected_branch=_br)


@st.cache_data(ttl=3600, show_spinner=False)
def _cached_law_hist_six(_lw: str):
    from six_codes_engine import get_law_legislative_history as _lh
    return _lh(_lw)


@st.cache_data(ttl=3600, show_spinner=False)
def _cached_law_key_regs_six(_lw: str):
    from six_codes_engine import get_law_key_regulations as _kr
    return _kr(_lw)


@st.cache_data(ttl=1800, show_spinner=False)
def _cached_art_anno_six(_lw: str, _an: str, _ct: str):
    from six_codes_engine import get_article_annotations as _aa
    return _aa(law_name=_lw, article_no=_an, content=_ct, skip_1m_fallback=True)


@st.cache_data(ttl=300, show_spinner=False)
def _cached_weak_map_six():
    from engines.feedback_flywheel import get_weak_statutes_from_mastery
    return get_weak_statutes_from_mastery()


@st.cache_data(ttl=600, show_spinner=False)
def _cached_unocr_manifest_six():
    from config import DATA_DIR
    mp = Path(DATA_DIR) / "unocr_media_manifest.json"
    if not mp.exists():
        return []
    try:
        return list(json.loads(mp.read_text(encoding="utf-8")).get("items") or [])
    except Exception:
        return []


@st.cache_data(ttl=1800, show_spinner=False)
def _cached_evo_for_six(_lw: str, _an: str):
    from jurisprudence_evolution import get_statute_evolution_report
    return get_statute_evolution_report(_lw, _an, max_records=40)


@st.cache_data(ttl=1800, show_spinner=False)
def _cached_fused_for_six(_lw: str, _an: str, _no: bool, _ro: bool, _kw: str):
    from legal_issue_labeller import get_statute_fused_issues_and_reps
    return get_statute_fused_issues_and_reps(
        _lw,
        _an,
        only_with_notes=_no,
        only_reference_worthy=_ro,
        search_kw=_kw,
        extra_limit=25,
        notes_limit=120,
    )


@st.cache_data(ttl=300, show_spinner=False)
def _cached_refined_insights_six(_lw: str, _an: str, _lim: int = 8):
    from engines.query_service import get_refined_insights_for_statute
    return get_refined_insights_for_statute(_lw, _an, limit=_lim)


@st.cache_data(ttl=300, show_spinner=False)
def _cached_refined_one_six(_jid: str, _cno: str):
    from engines.query_service import get_refined_judgment_insight
    return get_refined_judgment_insight(jid=_jid, case_no=_cno)


@st.cache_data(ttl=300, show_spinner=False)
def _cached_distilled_rubrics_six(_lw: str, _an: str, _lim: int = 6):
    from engines.query_service import get_distilled_rubrics_for_statute
    return get_distilled_rubrics_for_statute(_lw, _an, limit=_lim)


@st.cache_data(ttl=300, show_spinner=False)
def _cached_system_tree_six(_lw: str, _an: str):
    from engines.query_service import get_statute_system_tree
    return get_statute_system_tree(_lw, _an)


def _render_refined_insight_box(ri: Dict[str, Any], key_suffix: str) -> None:
    """渲染 Track 1 精煉裁判洞察卡片（使用 st.container，絕不使用巢狀 expander）。"""
    if not isinstance(ri, dict) or not (ri.get("core_issue_one_liner") or ri.get("exam_application_template")):
        return
    stance = str(ri.get("stance_cluster_refined") or "").strip()
    backend = str(ri.get("source_backend") or "").strip()
    badge_html = ""
    if stance:
        badge_html += (
            f'<span style="background:#EEF2FF;color:#1E3A8A;border:1px solid #C7D2FE;'
            f'border-radius:4px;padding:1px 8px;font-size:0.78rem;font-weight:700;margin-right:6px;">'
            f'⚖️ {html.escape(stance, quote=True)}</span>'
        )
    if backend:
        _blbl = "✨ native_llm" if backend == "native_llm" else backend
        badge_html += (
            f'<span style="background:#F0FDF4;color:#166534;border:1px solid #BBF7D0;'
            f'border-radius:4px;padding:1px 8px;font-size:0.76rem;font-weight:600;">'
            f'{html.escape(_blbl, quote=True)}</span>'
        )
    with st.container(border=True):
        st.markdown(
            f'<div style="margin-bottom:4px;"><b style="color:#1B365D;">✨ 精煉裁判洞察</b> {badge_html}</div>',
            unsafe_allow_html=True,
        )
        one_liner = str(ri.get("core_issue_one_liner") or "").strip()
        if one_liner:
            st.markdown(f"**核心爭點一句話：** {one_liner}")
        elements = [str(e).strip() for e in (ri.get("legal_test_elements") or []) if str(e).strip()]
        if elements:
            st.markdown("**判斷要件拆解：**\n" + "\n".join(f"- {el}" for el in elements[:6]))
        opp = str(ri.get("opposing_or_superseded_view") or "").strip()
        if opp:
            st.warning(f"🔄 **反面／被變更見解對照：** {opp}")
        tmpl = str(ri.get("exam_application_template") or "").strip()
        if tmpl:
            st.caption("📋 **國考涵攝作答模板（可一鍵複製）：**")
            st.code(tmpl, language="text")


def _render_distilled_rubrics_panel(
    rubrics: List[Dict[str, Any]],
    law_name: str,
    ano_disp: str,
    key_prefix: str,
) -> None:
    """渲染 Track 3【近十年司律必考給分點與扣分雷區】（零巢狀 expander）。"""
    if not rubrics:
        return
    with st.container(border=True):
        st.markdown(f"##### 🎯 【近十年司律必考給分點與扣分雷區】（{law_name} {ano_disp}｜共 {len(rubrics)} 組精粹）")
        show_all = len(rubrics) > 2 and st.toggle(
            f"展開全部 {len(rubrics)} 組必考給分點（預設顯示前 2 組）",
            value=False,
            key=f"{key_prefix}_show_all",
        )
        view_items = rubrics if show_all else rubrics[:2]
        for r_i, rb in enumerate(view_items):
            if not isinstance(rb, dict):
                continue
            src_lbl = str(rb.get("exam_year_subject") or rb.get("topic") or rb.get("domain") or "司律評分標準").strip()
            bk_lbl = str(rb.get("source_backend") or "").strip()
            bk_tag = " `✨native_llm`" if bk_lbl == "native_llm" else (f" `{bk_lbl}`" if bk_lbl else "")
            st.markdown(f"**{r_i + 1}. {src_lbl}**{bk_tag}")
            hook = str(rb.get("issue_spotting_hook") or "").strip()
            if hook:
                st.info(f"🪝 **審題觸發線索：** {hook}")
            kws = [str(k).strip() for k in (rb.get("must_hit_keywords") or []) if str(k).strip()]
            if kws:
                chips = "".join(
                    f'<span style="display:inline-block;background:#EFF6FF;color:#1D4ED8;border:1px solid #BFDBFE;'
                    f'border-radius:999px;padding:2px 9px;font-size:0.78rem;font-weight:600;margin:2px 5px 2px 0;">'
                    f'{html.escape(k, quote=True)}</span>'
                    for k in kws[:10]
                )
                st.markdown(f'<div style="margin:4px 0 6px 0;"><b>✅ 必踩給分關鍵字：</b><br>{chips}</div>', unsafe_allow_html=True)
            pitfalls = [str(pf).strip() for pf in (rb.get("common_pitfalls") or []) if str(pf).strip()]
            if pitfalls:
                st.markdown("**⚠️ 常見扣分雷區：**\n" + "\n".join(f"- :red[{pf}]" for pf in pitfalls[:5]))
            views = rb.get("majority_and_minority_views")
            if isinstance(views, dict) and views:
                v_lines = []
                for vk, vv in views.items():
                    if vv:
                        _vlbl = {"majority": "多數／實務說", "minority": "少數／學說有力說", "majority_view": "多數／實務說", "minority_view": "少數／學說有力說"}.get(str(vk), str(vk))
                        v_lines.append(f"- **{_vlbl}：** {vv}")
                if v_lines:
                    st.markdown("**⚖️ 實務與學說兩說對照：**\n" + "\n".join(v_lines[:4]))
            elif isinstance(views, list) and views:
                st.markdown("**⚖️ 實務與學說兩說對照：**\n" + "\n".join(f"- {v}" for v in views[:4] if v))
            elif isinstance(views, str) and views.strip():
                st.markdown(f"**⚖️ 實務與學說兩說對照：** {views.strip()}")
            if r_i < len(view_items) - 1:
                st.divider()


def _render_system_tree_panel(
    sys_tree: Dict[str, Any],
    law_name: str,
    ano_disp: str,
    key_prefix: str,
) -> None:
    """渲染 Track 5 請求權體系樹與實務演變時間軸（採 checkbox/tabs，絕不使用巢狀 expander）。"""
    if not isinstance(sys_tree, dict):
        return
    req_tree = sys_tree.get("requirement_tree") if isinstance(sys_tree.get("requirement_tree"), dict) else {}
    timeline = list(sys_tree.get("evolution_timeline") or [])
    cross_links = list(sys_tree.get("cross_code_links") or req_tree.get("cross_code_links") or [])
    if not req_tree and not timeline and not cross_links:
        return
    alert_cnt = sum(1 for ev in timeline if isinstance(ev, dict) and ev.get("is_superseded_alert"))
    alert_sfx = f"｜⚠️ {alert_cnt} 筆演變／變更警示" if alert_cnt else ""
    with st.container(border=True):
        st.markdown(f"##### 🌳 請求權體系樹與實務演變時間軸（{law_name} {ano_disp}{alert_sfx}）")
        if st.checkbox("展開互動式請求權體系樹與跨法典演變時間軸", value=True, key=f"{key_prefix}_open"):
            st_tab_req, st_tab_link, st_tab_evo = st.tabs([
                "🧭 要件與抗辯階層",
                f"🔗 競合與跨法典連動 ({len(cross_links)})",
                f"⏳ 實務演變時間軸 ({len(timeline)})",
            ])
            with st_tab_req:
                prim_nodes = list(req_tree.get("primary_claim_or_rule") or [])
                def_nodes = list(req_tree.get("defenses_and_exceptions") or [])
                c_rq1, c_rq2 = st.columns(2)
                with c_rq1:
                    st.markdown("**📌 請求權基礎／核心構成要件**")
                    if prim_nodes:
                        for n in prim_nodes[:8]:
                            if isinstance(n, dict):
                                basis = f"（`{n.get('basis')}`）" if n.get("basis") else ""
                                detail = str(n.get("detail") or "").strip()
                                st.markdown(f"- **{n.get('node') or ''}**{basis}" + (f"：{detail}" if detail else ""))
                            else:
                                st.markdown(f"- {n}")
                    else:
                        st.caption("（無額外要件節點）")
                with c_rq2:
                    st.markdown("**🛡️ 抗辯事由與例外排除**")
                    if def_nodes:
                        for n in def_nodes[:8]:
                            if isinstance(n, dict):
                                basis = f"（`{n.get('basis')}`）" if n.get("basis") else ""
                                detail = str(n.get("detail") or "").strip()
                                st.markdown(f"- **{n.get('node') or ''}**{basis}" + (f"：{detail}" if detail else ""))
                            else:
                                st.markdown(f"- {n}")
                    else:
                        st.caption("（無額外抗辯節點）")
            with st_tab_link:
                conc_nodes = list(req_tree.get("concurrence_and_related") or [])
                if conc_nodes:
                    st.markdown("**同法典競合與關聯條文：**")
                    for cn in conc_nodes[:8]:
                        if isinstance(cn, dict):
                            st.markdown(f"- `{cn.get('statute_key') or ''}` ｜ **{cn.get('relation_label') or cn.get('relation') or ''}** — {cn.get('note') or ''}")
                        else:
                            st.markdown(f"- {cn}")
                if cross_links:
                    st.markdown("**跨法典連動節點：**")
                    for cl in cross_links[:10]:
                        if isinstance(cl, dict):
                            st.markdown(
                                f"- **`{cl.get('target_statute_key') or ''}`** (`{cl.get('link_pair') or cl.get('target_subject') or ''}`) "
                                f"— {cl.get('note') or cl.get('relation_label') or ''}"
                            )
                        else:
                            st.markdown(f"- {cl}")
                if not conc_nodes and not cross_links:
                    st.caption("（暫無競合或跨法典連動資料）")
            with st_tab_evo:
                if timeline:
                    for ev_i, ev in enumerate(timeline[:15]):
                        if not isinstance(ev, dict):
                            continue
                        dt = str(ev.get("date") or "日期未詳").strip()
                        cno = str(ev.get("case_no") or "").strip()
                        stg = str(ev.get("stage") or "").strip()
                        sm = str(ev.get("summary") or "").strip()
                        is_alert = bool(ev.get("is_superseded_alert"))
                        sup_by = str(ev.get("superseded_by") or "").strip()
                        if is_alert:
                            st.warning(
                                f"⚠️ **[{dt}] {cno}**（`{stg}`｜已受較新見解變更或限縮）\n\n{sm}"
                                + (f"\n\n↳ **後續指標見解：** `{sup_by}`" if sup_by else "")
                            )
                        else:
                            st.markdown(f"- **[{dt}] {cno}**（`{stg}`）：{sm}")
                        tmpl = str(ev.get("exam_application_template") or "").strip()
                        if tmpl and st.checkbox(
                            f"顯示答題模板：{cno[:18]}",
                            value=False,
                            key=f"{key_prefix}_evo_tmpl_{ev_i}",
                        ):
                            st.code(tmpl, language="text")
                else:
                    st.caption("（本條暫無實務演變時間軸節點）")


def render(ctx: Dict[str, Any]) -> None:
    M5_SUB_APPEAL_CHAIN = ctx.get("M5_SUB_APPEAL_CHAIN")
    M5_SUB_UNIFIED_CORPUS = ctx.get("M5_SUB_UNIFIED_CORPUS")
    MODE_ANS = ctx.get("MODE_ANS")
    MODE_EVAL = ctx.get("MODE_EVAL")
    MODE_GEN = ctx.get("MODE_GEN")
    MODE_QA = ctx.get("MODE_QA")
    MODE_SEARCH = ctx.get("MODE_SEARCH")
    MODE_SUMMARIZER = ctx.get("MODE_SUMMARIZER")
    SIX_CODES_TAXONOMY = ctx.get("SIX_CODES_TAXONOMY") or {}
    SixCodesDeepAnnotator = ctx.get("SixCodesDeepAnnotator")
    base64 = ctx.get("base64")
    clear_six_codes_cache = ctx.get("clear_six_codes_cache")
    crawl_and_synthesize_admin_rulings = ctx.get("crawl_and_synthesize_admin_rulings")
    fetch_and_cache_article_legislative_details = ctx.get("fetch_and_cache_article_legislative_details")
    format_legal_article_text = ctx.get("format_legal_article_text")
    get_admin_rulings_for_article = ctx.get("get_admin_rulings_for_article")
    get_all_administrative_rulings = ctx.get("get_all_administrative_rulings")
    get_article_annotations = ctx.get("get_article_annotations")
    get_article_legislative_details = ctx.get("get_article_legislative_details")
    get_cached_home_corpus_stats = ctx.get("get_cached_home_corpus_stats")
    get_chorder_regulations_map = ctx.get("get_chorder_regulations_map")
    get_constitutional_article_url = ctx.get("get_constitutional_article_url")
    get_cross_reference_engine = ctx.get("get_cross_reference_engine")
    get_judicial_article_url = ctx.get("get_judicial_article_url")
    get_law_key_regulations = ctx.get("get_law_key_regulations")
    get_law_legislative_history = ctx.get("get_law_legislative_history")
    get_laws_in_branch = ctx.get("get_laws_in_branch")
    get_ly_article_url = ctx.get("get_ly_article_url")
    get_moj_article_url = ctx.get("get_moj_article_url")
    get_regulation_full_details = ctx.get("get_regulation_full_details")
    is_developer = ctx.get("is_developer")
    navigate_to = ctx.get("navigate_to")
    normalize_article_no = ctx.get("normalize_article_no")
    render_clickable_legal_entities = ctx.get("render_clickable_legal_entities")
    render_formatted_article_html = ctx.get("render_formatted_article_html")
    render_formatted_article_quote = ctx.get("render_formatted_article_quote")
    search_articles = ctx.get("search_articles")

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


    # 1.5 P47 紙本雙欄「學習式六法」精準排版 PDF 一鍵匯出（解除 max_articles=25，支援完整精讀版／整章／弱點急救版）
    with st.container(border=True):
        _pc1, _pc2, _pc3, _pc4, _pc5 = st.columns([1.8, 1.1, 1.1, 1.0, 0.9])
        with _pc1:
            _pdf_range_default = search_kw.strip() if re.match(r"^\d+(?:[-~]\d+)?$", str(search_kw or "").strip()) else "184-188" if selected_law == "民法" else "1-5"
            _pdf_range = st.text_input(
                "📕 匯出學習式六法 PDF（範圍如 `184-227`、`all`）：",
                value=_pdf_range_default,
                key="six_codes_pdf_range_inp",
            )
        with _pc2:
            _pdf_scope = st.selectbox(
                "範圍模式",
                ["range", "chapter", "weak_and_notes"],
                format_func=lambda x: {"range": "自訂區間", "chapter": "整章(多條)", "weak_and_notes": "弱點+筆記急救"}[x],
                key="six_codes_pdf_scope_sel",
            )
        with _pc3:
            _pdf_detail = st.selectbox(
                "排版詳度",
                ["full", "compact"],
                format_func=lambda x: "完整精讀版" if x == "full" else "精簡速查版",
                key="six_codes_pdf_detail_sel",
            )
        with _pc4:
            st.markdown("<div style='height:26px'></div>", unsafe_allow_html=True)
            _pdf_gen_btn = st.button("🖨️ 產生雙欄 PDF", key="btn_six_gen_study_pdf", width="stretch")
        with _pc5:
            st.markdown("<div style='height:26px'></div>", unsafe_allow_html=True)
            _pdf_cache_k = f"six_study_pdf_{selected_law}_{_pdf_range}_{_pdf_scope}_{_pdf_detail}"
            if _pdf_gen_btn:
                with st.spinner(f"正在排版《{selected_law}》{_pdf_range}（{_pdf_detail}/{_pdf_scope}）..."):
                    try:
                        from engines.study_six_codes_pdf import export_study_six_codes_pdf_bytes
                        st.session_state[_pdf_cache_k] = export_study_six_codes_pdf_bytes(
                            selected_law, _pdf_range, max_articles=120, detail_mode=_pdf_detail, scope_mode=_pdf_scope
                        )
                    except Exception as _pe:
                        st.error(f"PDF 匯出失敗：{_pe}")
            _ready_pdf = st.session_state.get(_pdf_cache_k)
            if _ready_pdf:
                st.download_button(
                    "💾 下載",
                    data=_ready_pdf,
                    file_name=f"學習式六法_{selected_law}_{_pdf_scope}_{_pdf_detail}.pdf",
                    mime="application/pdf",
                    key="dl_six_study_pdf_btn",
                    width="stretch",
                )

    # 1.6 P47 個人弱點快速篩選 & 未 OCR 手寫原圖／講義檢視櫃
    _weak_map_global = _cached_weak_map_six()
    _unocr_items = _cached_unocr_manifest_six()
    _fbar1, _fbar2 = st.columns([1.4, 2.6])
    with _fbar1:
        _only_weak_toggle = st.toggle(
            f"🔥 只看我的個人弱點條文（已追蹤 {len(_weak_map_global)} 項）",
            value=False,
            key="tgl_six_only_weak_articles",
        )
    with _fbar2:
        if _unocr_items:
            with st.expander(f"📎 手寫原圖／待 OCR 講義櫃（共 {len(_unocr_items)} 件）", expanded=False):
                _um_kw = st.text_input("搜尋待 OCR 檔名或科目：", value="", key="inp_six_unocr_kw")
                _um_hits = [x for x in _unocr_items if (not _um_kw or _um_kw.lower() in f"{x.get('filename','')} {x.get('subject','')}".lower())]
                st.caption(f"符合條件：**{len(_um_hits)}** 件")
                for _ui, _ux in enumerate(_um_hits[:12]):
                    _upath = Path(str(_ux.get("path") or ""))
                    _ust = _ux.get("ocr_status", "pending_ocr")
                    st.markdown(f"- `[{_ux.get('subject','綜合')}]` **{_ux.get('filename')}**（`{_ux.get('kind')}` / `{_ust}` / {_ux.get('size_mb',0)} MB）")
                    if _ux.get("kind") == "image" and _upath.exists() and is_developer():
                        if st.toggle(f"👁️ 預覽縮圖：{_ux.get('filename','')[:20]}", value=False, key=f"tgl_six_um_img_{_ui}"):
                            st.image(str(_upath), width=360)
                if is_developer():
                    if st.button("🔎 啟動離線批次 OCR（每次處理 3 份）", key="btn_six_run_batch_ocr", width="stretch"):
                        with st.spinner("正在執行斷點續跑離線 OCR..."):
                            from engines.batch_ocr_pipeline import run_batch_ocr
                            _ocr_r = run_batch_ocr(max_files=3, max_pages_per_pdf=2)
                            _cached_unocr_manifest_six.clear()
                            _cached_fused_for_six.clear()
                            st.json(_ocr_r)

    # 完整法律/法規命令立法沿革與歷次修正紀錄 (共 XX 次修正公報)
    law_hist_info = _cached_law_hist_six(selected_law)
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
    matched_articles = _cached_search_articles_six(search_kw, selected_law, selected_branch)
    if _only_weak_toggle and _weak_map_global:
        matched_articles = [
            a for a in matched_articles
            if f"{a.get('law_name','')}第{normalize_article_no(a.get('article_no','')) or str(a.get('article_no','')).strip()}條" in _weak_map_global
        ]
    st.markdown(f"**📚 當前檢索結果**：共找到 **{len(matched_articles)}** 條條文")
    if not matched_articles:
        st.info("查無符合條文，請嘗試更換條號數字或搜尋關鍵字。")
    else:
        cached_law_key_regs = _cached_law_key_regs_six(selected_law)
        cached_law_matching_orders = []
        try:
            _cre = get_cross_reference_engine()
            if _cre:
                cached_law_matching_orders = _cre.search_administrative_orders(selected_law, limit=5)
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)
        display_limit = st.session_state.get("six_codes_display_limit", 3) if not search_kw else st.session_state.get("six_codes_search_limit", 12)
        articles_to_render = matched_articles[:display_limit]
        for idx, art in enumerate(articles_to_render):
            lname = art.get("law_name", "")
            ano = art.get("article_no", "")
            content = art.get("content", "")
            anno = _cached_art_anno_six(lname, ano, content)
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
            if idx == 0:
                _pc_c1, _pc_c2 = st.columns([3.5, 1.5])
                with _pc_c1:
                    st.caption("📖 小六法閱讀模式：點擊任一條文展開全文、相關法條體系與實務判解，或使用右側一鍵全部展開／收合。")
                with _pc_c2:
                    st.toggle("全部展開條文與體系", value=False, key="tgl_six_pocket_expand_all")
            _six_expand_all = bool(st.session_state.get("tgl_six_pocket_expand_all", False))
            _art_canon_key = f"{lname}第{clean_ano_num}條"
            _weak_badge_hdr = f" ｜ 🔥弱點(錯{_weak_map_global[_art_canon_key].get('misses', 0)}次)" if _art_canon_key in _weak_map_global else ""
            exp_label = f"📖 【{lname} {ano_disp}】{_weak_badge_hdr}{badge_freq}{badge_amend}{badge_prec}{badge_orders_rulings}{badge_legis}{badge_materials}"
            if st.toggle(exp_label, value=bool(_six_expand_all or idx < 1 or art.get("is_latest_amendment")), key=f"tgl_six_art_card_{lname}_{clean_ano_num}_{idx}"):
                if art.get("is_latest_amendment"):
                    _esc_mod_date = html.escape(str(art.get("modified_date") or "最新公布"), quote=True)
                    st.markdown(
                        f'<div style="background: #F2F7F4; border: 1px solid #B7D4C3; border-left: 3px solid #1E6B45; border-radius: 3px; padding: 6px 14px; margin-bottom: 8px; color: #164E32; font-size: 0.9rem; font-weight: 600;">'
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
                try:
                    from views.six_codes_study_tools import render_statute_system_network_panel
                    render_statute_system_network_panel(
                        law_name=lname,
                        article_no=clean_ano_num,
                        content=content,
                        precedents=precedents,
                        expanded=bool(st.session_state.get("tgl_six_pocket_expand_all", False)),
                        key_prefix=f"six_sysnet_{idx}",
                    )
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)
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
                tab_prec, tab_fused_issues, tab_orders_rulings, tab_intent, tab_history, tab_materials, tab_ai = st.tabs([
                    f"🏛️ 司法判解 ({len(precedents)})",
                    f"🌟 筆記爭點與三代表 ({len(anno.get('fused_issues', []))})",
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
                                # 首屏略過同步 16.74 GB 1M 母庫冷查（改走快取與 59MB SSD 鏡像索引，消除 44s 瓶頸）
                                extra_judgments = cre_engine.get_landmark_judgments_for_statute(
                                    lname, ano, limit=30, skip_1m_fallback=True
                                )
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
                        except Exception as _exc:
                            logger.debug("suppressed: %s", _exc)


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
                                except Exception as _exc:
                                    logger.debug("suppressed: %s", _exc)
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
                                except Exception as _exc:
                                    logger.debug("suppressed: %s", _exc)
                            p_disp = p_cid if p_cid.startswith(p_court) else f"{p_court} {p_cid}"
                            _evo_b = _evo_map.get(p_cid, "")
                            _evo_sfx = f" ｜ {_evo_b}" if _evo_b and _evo_b != "📄 實務裁判參考" else ""
                            card_title = f"📌 【{p_level}】`{p_disp}` ｜ 📅 {p_date}{_evo_sfx}"
                            with st.expander(card_title, expanded=(p_idx == 0)):
                                st.info(f"**核心裁判要旨 / 主文：**\n{p_holding}")
                                if combined_laws:
                                    law_chips_html = "".join([f'<span style="background: #F4F6F9; color: #1B365D; padding: 3px 10px; border-radius: 3px; border: 1px solid #C5D1E0; font-size: 0.84rem; font-weight: 600; margin-right: 8px; margin-bottom: 6px; display: inline-block;">📖 {html.escape(str(law_item), quote=True)}</span>' for law_item in combined_laws[:12]])
                                    st.markdown(f'<div style="margin: 8px 0;"><b>📋 本裁判引用法條依據（共 {len(combined_laws)} 條）：</b><br>{law_chips_html}</div>', unsafe_allow_html=True)


                                if p.get("scholarly_views"):
                                    st.caption(f"📚 **學說實務對比：** {p['scholarly_views']}")
                                if p.get("exam_application_hint"):
                                    st.success(f"✍️ **國考作答指示：** {p['exam_application_hint']}")

                                # Track 1 精煉裁判洞察（按需顯示／前 3 則自動查詢，零巢狀 expander）
                                _show_ri = (p_idx < 3) or st.toggle(
                                    "✨ 顯示精煉裁判洞察",
                                    value=False,
                                    key=f"tgl_six_prec_ri_{lname}_{clean_ano_num}_{idx}_{p_idx}",
                                )
                                if _show_ri:
                                    try:
                                        _ri_one = _cached_refined_one_six("", p_cid)
                                        if _ri_one:
                                            _render_refined_insight_box(
                                                _ri_one,
                                                key_suffix=f"prec_{lname}_{clean_ano_num}_{idx}_{p_idx}",
                                            )
                                    except Exception as _ri_exc:
                                        logger.debug("refined_insight lookup skipped: %s", _ri_exc)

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
                    except Exception as _exc:
                        logger.debug("suppressed: %s", _exc)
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
                                except Exception as _exc:
                                    logger.debug("suppressed: %s", _exc)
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
                        st.markdown(f'<div style="background: #F2F7F4; border-left: 3px solid #1E6B45; padding: 10px 14px; border-radius: 3px; margin-bottom: 12px; font-size: 0.95rem; color: #164E32;"><b>🎯 立法核心意旨與保護法益：</b> {html.escape(str(intent), quote=True)}</div>', unsafe_allow_html=True)
                    elif summary_reasons:
                        st.markdown(f'<div style="background: #F4F6F9; border-left: 3px solid #1B365D; padding: 10px 14px; border-radius: 3px; margin-bottom: 12px; font-size: 0.95rem; color: #1B365D;"><b>💡 規範重心導讀：</b> {html.escape(str(summary_reasons), quote=True)}</div>', unsafe_allow_html=True)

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
                                            except Exception as _exc:
                                                logger.debug("suppressed: %s", _exc)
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
                with tab_fused_issues:
                    st.markdown(f"#### 🌟 【{lname} {ano_disp}】筆記融合爭點 × 三代表實務精選")
                    _fi_auto = (idx == 0)
                    _fi_load = _fi_auto or st.toggle(
                        f"載入【{lname} {ano_disp}】筆記融合爭點與實務演變譜系",
                        value=False,
                        key=f"tgl_six_fi_load_{idx}",
                    )
                    if not _fi_load:
                        st.caption("為維持六法秒開速度，第 2 條以後之融合爭點與譜系採按需載入（點擊上方開關即時展開）。")
                        fused_list = []
                    else:
                        try:
                            _evo = _cached_evo_for_six(lname, clean_ano_num)
                            if _evo.get("total_cases", 0) > 0:
                                if _evo.get("has_outdated_risk"):
                                    st.warning(
                                        f"{_evo.get('warning_badge')} — 偵測到 **{len(_evo.get('warnings') or [])}** 筆早期見解已有較新大法庭／決議／憲判節點"
                                    )
                                _unifs = _evo.get("unification_nodes") or []
                                _div_c = {k: len(v) for k, v in (_evo.get("divergence_clusters") or {}).items() if v}
                                with st.container(border=True):
                                    st.caption(
                                        f"📈 **實務見解演變譜系**（共 {_evo['total_cases']} 篇）｜"
                                        f"開創：`{(_evo.get('origin') or {}).get('case_no') or '-'}` → "
                                        f"分歧分群：{('、'.join(f'{k} {v}' for k, v in _div_c.items()) or '單一主軸')} → "
                                        f"統一節點：`{(_unifs[0].get('case_no') if _unifs else '尚無')}` → "
                                        f"最新：`{(_evo.get('latest') or {}).get('case_no') or '-'}`"
                                    )
                        except Exception as _evo_exc:
                            logger.debug("six_codes evolution skipped: %s", _evo_exc)
                        # Track 5 請求權體系樹與實務演變時間軸 + Track 3 近十年必考給分點與扣分雷區 + Track 1 精煉實務洞察彙整
                        try:
                            _sys_tree_six = _cached_system_tree_six(lname, clean_ano_num)
                            if _sys_tree_six:
                                _render_system_tree_panel(
                                    _sys_tree_six,
                                    lname,
                                    ano_disp,
                                    key_prefix=f"six_t5_{lname}_{clean_ano_num}_{idx}",
                                )
                        except Exception as _t5_exc:
                            logger.debug("six_codes system_tree skipped: %s", _t5_exc)
                        try:
                            _distilled_rubrics_six = _cached_distilled_rubrics_six(lname, clean_ano_num, 6)
                            if _distilled_rubrics_six:
                                _render_distilled_rubrics_panel(
                                    _distilled_rubrics_six,
                                    lname,
                                    ano_disp,
                                    key_prefix=f"six_t3_{lname}_{clean_ano_num}_{idx}",
                                )
                        except Exception as _t3_exc:
                            logger.debug("six_codes distilled_rubrics skipped: %s", _t3_exc)
                        try:
                            _refined_list_six = _cached_refined_insights_six(lname, clean_ano_num, 8)
                            if _refined_list_six and st.toggle(
                                f"✨ 檢視本條 Track 1 精煉裁判洞察彙整（共 {len(_refined_list_six)} 則）",
                                value=False,
                                key=f"tgl_six_t1_list_{lname}_{clean_ano_num}_{idx}",
                            ):
                                for _ri_i, _ri_item in enumerate(_refined_list_six):
                                    st.caption(f"📌 **{_ri_item.get('case_no') or _ri_item.get('jid')}**（`{_ri_item.get('case_date') or '-'}`）")
                                    _render_refined_insight_box(
                                        _ri_item,
                                        key_suffix=f"t1_{lname}_{clean_ano_num}_{idx}_{_ri_i}",
                                    )
                        except Exception as _t1_exc:
                            logger.debug("six_codes refined_insights list skipped: %s", _t1_exc)
                        fi_c1, fi_c2, fi_c3 = st.columns([2.2, 1.0, 1.0])
                        with fi_c1:
                            fi_kw = st.text_input("關鍵字／白話詞篩選爭點：", value="", key=f"six_fi_kw_{idx}")
                        with fi_c2:
                            fi_notes_only = st.checkbox("僅含個人筆記", value=False, key=f"six_fi_notes_{idx}")
                        with fi_c3:
                            fi_ref_only = st.checkbox("僅官方具參考價值", value=False, key=f"six_fi_ref_{idx}")
                        try:
                            fused_data = _cached_fused_for_six(
                                lname,
                                clean_ano_num,
                                bool(fi_notes_only),
                                bool(fi_ref_only),
                                fi_kw,
                            )
                            fused_list = fused_data.get("issues", [])
                        except Exception as _exc:
                            fused_list = list(anno.get("fused_issues") or [])
                            logger.debug("fused issues fallback: %s", _exc)

                    if _fi_load and not fused_list and not (locals().get("fused_data") or {}).get("user_notes") and not (locals().get("fused_data") or {}).get("exam_links"):
                        st.info("本條尚無符合條件之正規爭點、個人筆記、歷屆考題或標註判決。")
                    elif fused_list:
                        _fd_obj = locals().get("fused_data") or {}
                        _w_info = _fd_obj.get("weak_info")
                        if _w_info:
                            st.error(f"🔥 **個人弱點／曾錯考點預警**：本條關聯爭點曾答錯 `{_w_info.get('misses', 0)}` 次（SM-2 難度 `{_w_info.get('ease_factor', 2.5)}`），建議優先精讀並實作變形題！")
                        st.caption("🧭 已啟用 **v5.0 物理分離資料模型 + P46 雙層閉環**：正規爭點（`canonical_issues`）與無損個人筆記獨立呈現，下方按鍵可即時覆寫代表判決、立場與新增筆記。")
                        for f_i, f_item in enumerate(fused_list[:15]):
                            n_flag = " 📒含筆記" if f_item.get("has_user_note") else ""
                            w_flag = " 🔥弱點" if f_item.get("weak_info") else ""
                            st.markdown(f"##### {f_i + 1}. {f_item.get('title')}{n_flag}{w_flag}（`{f_item.get('subject')}`｜判解 {f_item.get('judgment_count', 0)} 篇）")
                            if f_item.get("note_excerpt"):
                                st.success(f"📒 **個人筆記融合（{f_item.get('note_source', 'Notes')}）：**\n{f_item['note_excerpt']}")
                            for s_i, sg in enumerate(f_item.get("stance_groups", [])):
                                st.markdown(f"**【立場分群：{sg.get('stance')}】**（本見解共 {sg.get('total_count', 0)} 篇）")
                                for rep_i, (rep_lbl, rep_obj) in enumerate((
                                    ("🌟 具參考價值／最高權威代表", sg.get("reference_rep")),
                                    ("🕰️ 最開始（源頭確立判決）", sg.get("earliest_rep")),
                                    ("🆕 最新實務見解", sg.get("latest_rep")),
                                )):
                                    if rep_obj:
                                        ref_b = "【官方具參考價值】" if rep_obj.get("is_reference_worthy") else ""
                                        llm_b = " ✨LLM精標" if rep_obj.get("llm_verified") else ""
                                        hv_b = " ✅人工核定" if rep_obj.get("human_verified") else ""
                                        st_1line = str(rep_obj.get("short_title") or "").strip()
                                        sup_ref = str(rep_obj.get("superseded_ref") or "").strip()
                                        disp_quote = str(rep_obj.get("llm_summary") or rep_obj.get("holding_quote") or "")[:180]
                                        sup_md = f"\n  - ⚠️ **變更見解提示**：`{sup_ref}`" if sup_ref else ""
                                        st.markdown(
                                            f"- {rep_lbl}：**{rep_obj.get('case_id')}** {st_1line} (`{rep_obj.get('case_date') or '日期未詳'}`) {ref_b}{llm_b}{hv_b} "
                                            f"｜ 權威 `{rep_obj.get('authority_score')}`\n"
                                            f"  > {disp_quote}{sup_md}"
                                        )
                                        _rep_ri = rep_obj.get("refined_insight") if isinstance(rep_obj.get("refined_insight"), dict) else None
                                        if not _rep_ri and rep_i == 0:
                                            try:
                                                _rep_ri = _cached_refined_one_six(
                                                    str(rep_obj.get("jid") or ""),
                                                    str(rep_obj.get("case_id") or rep_obj.get("case_no") or ""),
                                                )
                                            except Exception as _rep_ri_exc:
                                                logger.debug("rep refined insight skipped: %s", _rep_ri_exc)
                                        if _rep_ri:
                                            _render_refined_insight_box(
                                                _rep_ri,
                                                key_suffix=f"fi_{lname}_{clean_ano_num}_{idx}_{f_i}_{s_i}_{rep_i}",
                                            )
                                        _nk_r = str(rep_obj.get("norm_key") or "")
                                        _iid_r = str(f_item.get("issue_id") or "")
                                        if _nk_r and _iid_r and rep_i == 0:
                                            _lb1, _lb2, _lb3, _lb4 = st.columns([1.0, 0.9, 1.3, 0.9])
                                            with _lb1:
                                                if st.button("⭐ 核心代表", key=f"btn_six_boost_{idx}_{f_i}_{s_i}_{rep_i}", width="stretch"):
                                                    from engines.feedback_flywheel import set_label_override
                                                    set_label_override(norm_key=_nk_r, issue_id=_iid_r, rank_delta=25.0)
                                                    _cached_fused_for_six.clear()
                                                    st.toast(f"已設為核心代表：{rep_obj.get('case_id')}")
                                                    st.rerun()
                                            with _lb2:
                                                if st.button("👎 剔除錯標", key=f"btn_six_excl_{idx}_{f_i}_{s_i}_{rep_i}", width="stretch"):
                                                    from engines.feedback_flywheel import set_label_override
                                                    set_label_override(norm_key=_nk_r, issue_id=_iid_r, is_excluded=True)
                                                    _cached_fused_for_six.clear()
                                                    st.toast(f"已永久排除錯標：{rep_obj.get('case_id')}")
                                                    st.rerun()
                                            with _lb3:
                                                _new_st = st.selectbox(
                                                    "修正立場",
                                                    ["肯定說／認成立或具請求權", "否定說／認不成立或阻卻效力", "折衷說／個案利益衡量", "變更見解／不再援用先例", "主流實務見解"],
                                                    label_visibility="collapsed",
                                                    key=f"sel_six_st_{idx}_{f_i}_{s_i}_{rep_i}",
                                                )
                                            with _lb4:
                                                if st.button("✏️ 覆寫", key=f"btn_six_st_{idx}_{f_i}_{s_i}_{rep_i}", width="stretch"):
                                                    from engines.feedback_flywheel import set_label_override
                                                    set_label_override(norm_key=_nk_r, issue_id=_iid_r, override_stance=_new_st)
                                                    _cached_fused_for_six.clear()
                                                    st.toast(f"已修正立場為「{_new_st}」")
                                                    st.rerun()
                                others = sg.get("others", [])
                                if others:
                                    if st.toggle(f"📂 展開其餘 {len(others)} 篇同見解判決（依綜合分排序）", value=False, key=f"tgl_six_rep_others_{idx}_{f_i}_{s_i}"):
                                        for ot in others:
                                            st.caption(
                                                f"• {ot.get('case_id')} {ot.get('short_title') or ''} ({ot.get('case_date') or '-'}) ｜ 綜合分 {ot.get('final_rank_score')} ｜ {str(ot.get('holding_quote') or '')[:120]}"
                                            )
                    if _fi_load:
                        _fd_cur = locals().get("fused_data") or {}
                        _exam_links = list(_fd_cur.get("exam_links") or [])
                        _sc_stds = list(_fd_cur.get("scoring_standards") or [])
                        if _sc_stds:
                            st.divider()
                            st.markdown(f"##### 📋 本條歷屆評分標準給分點（`exam_scoring_standards`｜共 {len(_sc_stds)} 則）")
                            for _sci, _sc in enumerate(_sc_stds[:4]):
                                with st.container(border=True):
                                    st.caption(f"🎯 **{_sc.get('topic') or _sc.get('keyword')}**（`{_sc.get('domain') or ''}`）")
                                    st.markdown(str(_sc.get("rubric_excerpt") or "")[:600])
                        if _exam_links:
                            st.divider()
                            st.markdown(f"##### 🎯 本條歷屆司律考題反查（`statute_exam_links`｜共 {len(_exam_links)} 題）")
                            for _ei, _ex in enumerate(_exam_links[:6]):
                                st.caption(f"• [{_ex.get('exam_year') or '-'} {_ex.get('subject') or ''} #{_ex.get('question_no') or '-'}] {str(_ex.get('question_preview') or '')[:110]}（{_ex.get('source_file') or ''}）")
                            if st.button("📚 前往歷屆真題題庫練習", key=f"btn_six_go_bank_{idx}", width="stretch"):
                                navigate_to(MODE_SEARCH, sub_mode=M5_SUB_UNIFIED_CORPUS, extra_state={"ai_query_input_text": f"{lname} {ano_disp}"})

                        _sep_notes = list(_fd_cur.get("user_notes") or [])
                        _notes_total = int(_fd_cur.get("notes_total_count") or len(_sep_notes))
                        if _sep_notes:
                            st.divider()
                            st.markdown(f"##### 📒 獨立關聯個人筆記（`user_note_chunks`｜全庫共 {_notes_total} 則）")
                            _show_all_notes = len(_sep_notes) > 6 and st.toggle(
                                f"展開全部 {len(_sep_notes)} 則筆記（預設顯示前 6 則）",
                                value=False,
                                key=f"tgl_six_all_notes_{idx}",
                            )
                            _notes_view = _sep_notes if _show_all_notes else _sep_notes[:6]
                            for _ni, _nc in enumerate(_notes_view):
                                with st.container(border=True):
                                    st.caption(f"📝 **{_nc.get('source_file', '個人筆記')}**（`{_nc.get('subject', '')}`）")
                                    st.markdown(str(_nc.get("chunk_text") or "")[:900])

                        st.divider()
                        with st.container(border=True):
                            st.markdown(f"**➕ 即時新增／補充【{lname} {ano_disp}】個人筆記（立即寫入無損庫與 FTS5）**")
                            _qnote_txt = st.text_area(
                                "輸入本條個人筆記、解題口訣或補充爭點",
                                height=80,
                                key=f"txt_six_quick_note_{idx}",
                                label_visibility="collapsed",
                                placeholder=f"例如：{lname} {ano_disp} 易錯陷阱、老師上課口訣、最高法院最新見解對照...",
                            )
                            if st.button("💾 儲存並立即掛載本條", key=f"btn_six_quick_note_save_{idx}", width="stretch"):
                                if _qnote_txt.strip():
                                    from engines.feedback_flywheel import add_quick_user_note
                                    _qres = add_quick_user_note(law_name=lname, article_no=clean_ano_num, note_text=_qnote_txt.strip())
                                    if _qres.get("status") == "ok":
                                        _cached_fused_for_six.clear()
                                        st.success("已立即寫入 `user_note_chunks` 與 `user_note_chunks_fts`！")
                                        st.rerun()
                                    else:
                                        st.error(_qres.get("error", "儲存失敗"))
                st.divider()
                act1, act2, act3, act4, act5 = st.columns(5)
                with act1:
                    if st.button(f"📝 帶入試卷評分標準", key=f"btn_pass_eval_{idx}", width="stretch"):
                        navigate_to(
                            MODE_EVAL,
                            extra_state={
                                "question_text_content": f"【依據法規審理】：{lname} {ano_disp}\n\n【條文內容】：\n{format_legal_article_text(content)}",
                                "rubric_text_content": f"【評分指標與法規依據】：\n1. 正確引述 {lname} {ano_disp} 之構成要件與法律效果。\n2. 參酌相關實務見解與立法理由進行涵攝。",
                                "imported_from_bank_label": f"六法條文【{lname} {ano_disp}】",
                            },
                        )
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
