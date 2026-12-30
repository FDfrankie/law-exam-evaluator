# -*- coding: utf-8 -*-
"""
views/issue_search_panel.py
===========================
P36 司律高頻爭點體系速查面板（整合 MASTER_CURATED_ISSUES、CORE_ISSUES_TAXONOMY 與全法門千級爭點庫）：
- 支援依考科、關鍵字或法條條號即時篩選
- 支援小六法風格「全部展開 / 全部收合」控制
- 每張爭點卡呈現核心剖析、實務指標裁判、關聯法條，並提供一鍵跳轉至智慧六法 / AI 深度解析
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List
import streamlit as st

from ui.navigation import navigate_to

logger = logging.getLogger(__name__)

_STATUTE_JUMP_RE = re.compile(
    r"(中華民國憲法增修條文|中華民國憲法|憲法訴訟法|民法|刑法|民事訴訟法|刑事訴訟法|"
    r"行政程序法|行政訴訟法|訴願法|行政執行法|行政罰法|國家賠償法|公司法|證券交易法|"
    r"保險法|票據法|強制執行法|消費者保護法|勞動基準法|著作權法|商標法|專利法)"
    r"\s*第?\s*([\d一二三四五六七八九十百千]+(?:\s*(?:之|-)\s*[\d一二三四五六七八九十百千]+)?)\s*條"
)


def _match_subject(subject_filter: str, domain_text: str) -> bool:
    if not subject_filter or subject_filter == "全部考科":
        return True
    if subject_filter in domain_text:
        return True
    if subject_filter == "商事法" and any(k in domain_text for k in ("公司法", "證券交易法", "票據法", "保險法", "商事")):
        return True
    if subject_filter == "智財法" and any(k in domain_text for k in ("專利", "商標", "著作權", "營業秘密", "智財")):
        return True
    return False


def _collect_taxonomy_issues(subject_filter: str, query: str) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    q_low = query.strip().lower()
    try:
        from core_issues_taxonomy import MASTER_CURATED_ISSUES, CORE_ISSUES_TAXONOMY

        # 1) 精選 83 項司律高頻爭點（含實務指標裁判與關聯法條）
        for chapter_name, issues_map in (MASTER_CURATED_ISSUES or {}).items():
            if not _match_subject(subject_filter, str(chapter_name)):
                continue
            if not isinstance(issues_map, dict):
                continue
            for title, meta in issues_map.items():
                if not isinstance(meta, dict):
                    continue
                detail = str(meta.get("summary") or "")
                statutes = str(meta.get("statute") or "")
                practice = str(meta.get("precedent") or "")
                search_q = str(meta.get("query") or "")
                blob = f"{chapter_name} {title} {detail} {statutes} {practice} {search_q}".lower()
                if q_low and q_low not in blob:
                    continue
                results.append({
                    "domain": str(chapter_name),
                    "title": str(title),
                    "detail": detail,
                    "statutes": statutes,
                    "practice": practice,
                    "theory": "",
                    "source": "精選高頻爭點庫",
                })

        # 2) 20 考科核心體系爭點樹
        for dom, issues_map in (CORE_ISSUES_TAXONOMY or {}).items():
            if not _match_subject(subject_filter, str(dom)):
                continue
            if not isinstance(issues_map, dict):
                continue
            for title, detail_val in issues_map.items():
                detail = str(detail_val or "")
                blob = f"{dom} {title} {detail}".lower()
                if q_low and q_low not in blob:
                    continue
                results.append({
                    "domain": str(dom),
                    "title": str(title),
                    "detail": detail,
                    "statutes": "",
                    "practice": "",
                    "theory": "",
                    "source": "核心體系爭點樹",
                })
    except Exception as _exc:
        logger.debug("suppressed: %s", _exc)
    return results


def _collect_db_issues(subject_filter: str, query: str, limit: int = 20) -> List[Dict[str, Any]]:
    q_low = query.strip().lower()
    if not q_low:
        return []
    results: List[Dict[str, Any]] = []
    try:
        from core_issues_taxonomy import get_all_issues_flat_for_subject

        probe_subjects = (
            [subject_filter]
            if subject_filter and subject_filter != "全部考科"
            else ["專利法", "商標法", "著作權法", "營業秘密法"]
        )
        for ps in probe_subjects:
            flat_map = get_all_issues_flat_for_subject(ps) or {}
            for title, desc in flat_map.items():
                blob = f"{ps} {title} {desc}".lower()
                if q_low not in blob:
                    continue
                results.append({
                    "domain": ps,
                    "title": str(title),
                    "detail": str(desc)[:480],
                    "statutes": "",
                    "practice": "",
                    "theory": "",
                    "source": "全法門千級爭點庫",
                })
                if len(results) >= limit:
                    return results
    except Exception as _exc:
        logger.debug("suppressed: %s", _exc)
    return results


def render_issue_search_panel(
    *,
    mode_six_codes: str,
    mode_qa: str,
    key_prefix: str = "isp",
) -> None:
    """渲染高階爭點體系速查面板（支援全部展開／收合與跨法典一鍵跳轉）。"""
    st.markdown("#### 🎯 司律高頻爭點體系速查（實務 × 學說 × 關聯法條）")
    st.caption("同步檢索精選高頻爭點庫、20 考科體系爭點樹與千級爭點庫，支援依考科、法條條號或關鍵字過濾，並一鍵跳轉至小六法或 AI 深度解析。")

    c_sub, c_kw, c_exp = st.columns([1.4, 2.6, 1.1])
    with c_sub:
        subj = st.selectbox(
            "考科篩選",
            ["全部考科", "民法", "民事訴訟法", "刑法", "刑事訴訟法", "憲法", "行政法", "公司法", "商事法", "智財法"],
            key=f"{key_prefix}_subj",
        )
    with c_kw:
        kw = st.text_input(
            "輸入爭點關鍵字或條號",
            placeholder="例如：借名登記、第184條、不作為犯、正當防衛、公法上不當得利...",
            key=f"{key_prefix}_kw",
        )
    with c_exp:
        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        expand_all = st.toggle("全部展開", value=False, key=f"{key_prefix}_expand_all")

    # Quick hot-issue chips
    hot_chips = ["借名登記", "第184條", "第227條", "正當防衛", "違法搜索", "行政處分"]
    chip_cols = st.columns(len(hot_chips))
    for ci, ch in enumerate(hot_chips):
        with chip_cols[ci]:
            if st.button(ch, key=f"{key_prefix}_chip_{ci}", width="stretch"):
                st.session_state[f"{key_prefix}_kw_clicked"] = ch
                st.rerun()

    if kw.strip():
        st.session_state.pop(f"{key_prefix}_kw_clicked", None)
    effective_kw = kw.strip() or str(st.session_state.get(f"{key_prefix}_kw_clicked", "") or "")
    f_col1, f_col2 = st.columns(2)
    with f_col1:
        only_notes = st.checkbox("僅顯示含個人筆記之爭點", value=False, key=f"{key_prefix}_only_notes")
    with f_col2:
        only_ref = st.checkbox("僅顯示官方具參考價值裁判", value=False, key=f"{key_prefix}_only_ref")

    # 雙向 FTS5：筆記融合爭點 × 全量標註／具參考價值判決
    try:
        from legal_issue_labeller import search_fused_issues_and_judgments

        fts_res = search_fused_issues_and_judgments(
            effective_kw,
            subject_filter="" if subj == "全部考科" else subj,
            only_with_notes=bool(only_notes),
            only_reference_worthy=bool(only_ref),
            limit=15,
        )
        fts_issues = fts_res.get("issues", [])
        fts_juds = fts_res.get("judgments", [])
        if fts_issues or fts_juds:
            st.markdown(f"**⚡ FTS5 雙向即時索引命中：{len(fts_issues)} 項筆記爭點 ／ {len(fts_juds)} 則標註裁判**")
            for f_i, fi in enumerate(fts_issues[:6]):
                n_badge = " 📒含筆記" if fi.get("has_user_note") else ""
                with st.expander(f"🧩 {fi.get('title')}{n_badge}（{fi.get('subject')}）", expanded=bool(expand_all)):
                    if fi.get("note_excerpt"):
                        st.info(f"📒 **個人筆記精華 ({fi.get('note_source')})：**\n{fi['note_excerpt']}")
                    st.caption(f"關聯法條：{fi.get('statutes_json', '[]')}")
            for fj in fts_juds[:6]:
                ref_tag = "🌟 官方具參考價值 ｜ " if fj.get("is_reference_worthy") else ""
                st.markdown(
                    f"- {ref_tag}**{fj.get('case_id')}** (`{fj.get('case_date') or '-'}`｜權威 `{fj.get('authority_score')}`｜立場 `{fj.get('stance_cluster')}`)\n"
                    f"  > {str(fj.get('holding_quote') or '')[:160]}"
                )
    except Exception as _exc:
        st.caption(f"FTS5 檢索提示：{_exc}")

    tax_hits = _collect_taxonomy_issues(subj, effective_kw)
    db_hits = _collect_db_issues(subj, effective_kw, limit=20)

    seen_titles = set()
    merged: List[Dict[str, Any]] = []
    for item in (tax_hits + db_hits):
        t_key = item["title"].strip().lower()
        if t_key and t_key not in seen_titles:
            seen_titles.add(t_key)
            merged.append(item)

    if not merged:
        st.info("查無符合條件之爭點，請調整關鍵字或切換考科篩選。")
        return

    active_kw_note = f"（篩選：`{effective_kw}`）" if effective_kw else ""
    st.caption(f"共命中 **{len(merged)} 則** 法學爭點{active_kw_note}（預設顯示前 15 則，可點擊各卡片展開／收合）：")
    for idx, item in enumerate(merged[:15]):
        dom = item["domain"]
        title = item["title"]
        src_lbl = item["source"]
        label = f"【{dom}】{title[:68]} ｜ {src_lbl}"
        with st.expander(label, expanded=bool(expand_all or (idx == 0 and bool(effective_kw)))):
            if item["detail"]:
                st.markdown(f"**核心爭點剖析：** {item['detail']}")
            if item["practice"]:
                st.markdown(f"**實務指標見解：** {item['practice']}")
            if item["theory"]:
                st.markdown(f"**學說對照：** {item['theory']}")
            if item["statutes"]:
                st.markdown(f"**關聯法條：** `{item['statutes']}`")

            # Extract first statute mention for direct 1-click jump to Pocket Six Codes
            m_st = _STATUTE_JUMP_RE.search(f"{item['statutes']} {item['title']} {item['detail']}")
            ac1, ac2 = st.columns(2)
            with ac1:
                if m_st:
                    j_law, j_art = m_st.group(1), m_st.group(2)
                    if st.button(f"📖 跳轉小六法：{j_law} 第{j_art}條", key=f"{key_prefix}_jlaw_{idx}", width="stretch"):
                        navigate_to(
                            mode_six_codes,
                            pending_widgets={"six_codes_law_selector": j_law, "six_codes_search_query": str(j_art)},
                        )
                else:
                    if st.button("📖 前往智慧六法查詢", key=f"{key_prefix}_jlaw_{idx}", width="stretch"):
                        navigate_to(mode_six_codes)
            with ac2:
                if st.button("💬 AI 深度解析（實務＋學說＋擬答）", key=f"{key_prefix}_jqa_{idx}", width="stretch"):
                    q_prompt = f"請以司律二試標準深度剖析【{dom}】爭點「{title}」，對照最新最高法院/大法庭/憲判字實務見解、通說與有力說，並列出核心法條依據與答題模板。"
                    navigate_to(
                        mode_qa,
                        pending_widgets={"txt_unified_law_search": q_prompt},
                        extra_state={"current_qa_question_input": q_prompt, "qa_auto_run_trigger": True},
                    )
