# -*- coding: utf-8 -*-
"""
views/fact_xray_panel.py
========================
P37 案例事實 X 光機（Legal Fact X-Ray）＋對抗式變形題引擎＋TW-BarIssueBench 實測面板（Streamlit 版）：
直接整合進既有 app.py 檢索頁，零巢狀 expander，支援毫秒級四層混合爭點編譯與一鍵跳轉小六法／AI 深度解析。
"""

from __future__ import annotations

import html
import logging
import re
import streamlit as st

from fact_issue_engine import get_fact_issue_engine
from ui.navigation import navigate_to

logger = logging.getLogger(__name__)

_JUMP_STATUTE_RE = re.compile(
    r"(中華民國憲法增修條文|中華民國憲法|憲法訴訟法|憲法|民法|刑法|民事訴訟法|刑事訴訟法|"
    r"行政程序法|行政訴訟法|訴願法|行政執行法|行政罰法|國家賠償法|公司法|證券交易法|"
    r"保險法|票據法|強制執行法|土地法|消費者保護法|勞動基準法|著作權法|商標法|專利法|"
    r"涉外民事法律適用法)"
    r"\s*第?\s*([\d一二三四五六七八九十百千]+(?:\s*(?:之|-)\s*[\d一二三四五六七八九十百千]+)?)\s*條"
)


@st.cache_data(ttl=300, show_spinner=False)
def _cached_system_tree_xray(_lw: str, _an: str):
    from engines.query_service import get_statute_system_tree
    return get_statute_system_tree(_lw, _an)


def _extract_statute_pairs_xray(statute_list, limit: int = 5):
    pairs = []
    seen = set()
    try:
        from engines.statute_registry import normalize_article_no, normalize_canonical_law
    except Exception:
        normalize_article_no = lambda s: str(s).replace("之", "-").strip()
        normalize_canonical_law = lambda s, for_display=True: str(s).strip()
    for raw in statute_list or []:
        m = _JUMP_STATUTE_RE.search(str(raw or ""))
        if not m:
            continue
        lw = normalize_canonical_law(m.group(1), for_display=True)
        ano = normalize_article_no(m.group(2))
        key = (lw, ano)
        if lw and ano and key not in seen:
            seen.add(key)
            pairs.append((f"{lw}第{ano}條", lw, ano))
        if len(pairs) >= limit:
            break
    return pairs


def render_fact_xray_panel(
    *,
    mode_six_codes: str,
    mode_qa: str,
    key_prefix: str = "fxray",
) -> None:
    st.markdown("#### 🔬 案例事實 X 光機（四層混合爭點編譯 × 對抗式變形題）")
    st.caption("不依賴純 LLM 盲猜：毫秒級白話正規化 ＋ BM25/向量/多標籤三路召回 ＋ 1-Hop 法條體系圖譜，輸出零幻覺爭點與受控涵攝清單。")

    default_case = (
        "甲出資購買A屋，但為了避稅找人頭買房，將A屋借名登記在好友乙名下。"
        "事後乙缺錢，竟未經甲同意擅自出售並移轉登記給明知借名情事的惡意買受人丙。"
        "問甲得否向丙請求塗銷登記？"
    )
    fact_txt = st.text_area(
        "貼上司律實例題或白話案例事實",
        value=default_case,
        height=115,
        key=f"{key_prefix}_fact_input",
    )

    c_run, c_mut, c_bench, c_exp = st.columns([1.2, 1.2, 1.3, 1.0])
    with c_run:
        run_btn = st.button("⚡ 毫秒級爭點編譯", key=f"{key_prefix}_run", type="primary", width="stretch")
    with c_mut:
        mut_btn = st.button("🧬 生成對抗式變形題", key=f"{key_prefix}_mut", width="stretch")
    with c_bench:
        bench_btn = st.button("📊 跑 100 題基準評測", key=f"{key_prefix}_bench", width="stretch")
    with c_exp:
        expand_all = st.toggle("全部展開", value=False, key=f"{key_prefix}_exp_all")

    if bench_btn:
        from benchmarks.tw_bar_issue_bench import run_benchmark
        rep = run_benchmark(top_k=10)
        b, h = rep["baseline"], rep["hybrid"]
        st.success(
            f"TW-BarIssueBench v1.0（{h['cases_count']} 題黃金司律集）："
            f"Issue Recall@5 **{h['issue_recall_at_5']}%**（基線 {b['issue_recall_at_5']}%）、"
            f"Statute Recall **{h['statute_recall']}%**、零幻覺率 **{h['citation_groundedness']}%**、"
            f"P50 耗時 **{h['p50_latency_ms']} ms**"
        )

    if run_btn or st.session_state.get(f"{key_prefix}_last_fact") == fact_txt:
        st.session_state[f"{key_prefix}_last_fact"] = fact_txt
        engine = get_fact_issue_engine()
        res = engine.analyze_case(fact_txt, top_k=10)

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("推論耗時", f"{res['latency_ms']} ms")
        m2.metric("鎖定爭點", f"{len(res['issues'])} 項")
        m3.metric("1-Hop 法條", f"{len(res['statutes'])} 條")
        m4.metric("辨識當事人", "、".join(res["fact_graph"]["actors"][:4]) or "-")

        # Interactive X-Ray HTML Highlight
        html_parts = []
        for s in res["fact_graph"]["sentences"]:
            esc = html.escape(s["text"])
            if s["legal_concepts"]:
                tip = html.escape("觸發概念：" + "、".join(s["legal_concepts"][:5]))
                html_parts.append(
                    f"<span title='{tip}' style='background:#FEF3C7;border-bottom:2px solid #B45309;padding:1px 4px;border-radius:4px'>{esc}</span>"
                )
            else:
                html_parts.append(esc)
        st.markdown(
            "<div style='padding:12px 14px;background:#F8FAFC;border:1px solid #E4E4E7;border-radius:10px;line-height:1.9'>"
            + " ".join(html_parts)
            + "</div>",
            unsafe_allow_html=True,
        )

        if res["claim_order"]:
            st.markdown("**🧭 建議請求權基礎／審查順序：** " + " → ".join(res["claim_order"][:5]))

        sev = res.get("sentence_evidence") or []
        if sev and any(x.get("triggered_issues") for x in sev):
            with st.container(border=True):
                st.markdown("**🧩 子句級證據對應（Sentence → Triggered Issues & Statutes）**")
                for _sv in sev[:6]:
                    if _sv.get("triggered_issues"):
                        st.caption(
                            f"子句 #{_sv['clause_index'] + 1}：{_sv['text'][:48]}… → "
                            f"爭點：{'、'.join(_sv['triggered_issues'][:3])}｜"
                            f"法條：{'、'.join(_sv['triggered_statutes'][:4]) or '-'}"
                        )

        ctree = res.get("claim_tree") or {}
        if ctree.get("tiers"):
            with st.container(border=True):
                st.markdown(f"**🏛️ {ctree.get('domain', '綜合')} 請求權基礎／審查階層樹（當事人：{'、'.join((ctree.get('parties_and_timeline') or {}).get('parties') or ['-'])}）**")
                for _tr in ctree["tiers"]:
                    _badge = "🔥" if _tr["status"] == "命中核心" else ("🟡" if _tr["status"] == "潛在檢討" else "⚪")
                    _iss_txt = "、".join(_tr.get("matched_issues") or []) or "—"
                    _st_txt = "、".join((_tr.get("matched_statutes") or [])[:4]) or "—"
                    st.markdown(f"- {_badge} **{_tr['order']}. {_tr['tier']}** `[{_tr['status']}]` ｜ 爭點：{_iss_txt} ｜ 法條：{_st_txt}")
                _ex1, _ex2 = st.columns(2)
                with _ex1:
                    if st.button("📝 一鍵匯出擬答架構至示範擬答", key=f"{key_prefix}_exp_ans", width="stretch"):
                        from services.app_core import MODE_ANS
                        _ol = ctree.get("mode_ans_outline") or ""
                        navigate_to(MODE_ANS, pending_widgets={"m4_text_area_input": _ol}, extra_state={"m4_target_question": _ol})
                with _ex2:
                    if st.button("🎯 一鍵匯出薄弱爭點至命題練習", key=f"{key_prefix}_exp_gen", width="stretch"):
                        from services.app_core import MODE_GEN
                        navigate_to(MODE_GEN, extra_state={"gen_from_statute_topic": ctree.get("mode_gen_prompt") or ""})

        # Track 5 跨法典請求權體系與演變警示（最多前 5 條命中法條，零巢狀 expander）
        _top_st_pairs = _extract_statute_pairs_xray(res.get("statutes") or [], limit=5)
        _xray_trees = []
        for _st_canon, _st_lw, _st_an in _top_st_pairs:
            try:
                _tr = _cached_system_tree_xray(_st_lw, _st_an)
                if isinstance(_tr, dict) and (_tr.get("requirement_tree") or _tr.get("evolution_timeline")):
                    _xray_trees.append((_st_canon, _tr))
            except Exception as _tr_exc:
                logger.debug("xray system tree skipped for %s: %s", _st_canon, _tr_exc)
        if _xray_trees:
            with st.container(border=True):
                st.markdown(f"**🌐 跨法典請求權體系與演變警示（命中 {len(_xray_trees)} 條核心體系樹）**")
                for _xc_i, (_xc_canon, _xc_tr) in enumerate(_xray_trees):
                    _xreq = _xc_tr.get("requirement_tree") if isinstance(_xc_tr.get("requirement_tree"), dict) else {}
                    _xprim = list(_xreq.get("primary_claim_or_rule") or [])
                    _xlinks = list(_xc_tr.get("cross_code_links") or _xreq.get("cross_code_links") or [])
                    _xalerts = [
                        ev for ev in (_xc_tr.get("evolution_timeline") or [])
                        if isinstance(ev, dict) and ev.get("is_superseded_alert")
                    ]
                    _prim_txt = "；".join(
                        f"{n.get('node') or ''}（{n.get('basis') or ''}）" if isinstance(n, dict) else str(n)
                        for n in _xprim[:3] if n
                    )
                    _link_txt = "、".join(
                        f"`{c.get('target_statute_key')}`" if isinstance(c, dict) else f"`{c}`"
                        for c in _xlinks[:5] if c
                    )
                    st.markdown(f"- **`{_xc_canon}`**" + (f"｜核心要件：{_prim_txt}" if _prim_txt else ""))
                    if _link_txt:
                        st.caption(f"  🔗 跨法典連動：{_link_txt}")
                    for _al in _xalerts[:2]:
                        st.warning(
                            f"  ⚠️ 實務演變警示：`{_al.get('case_no') or ''}` ({_al.get('date') or '-'})"
                            + (f" → 後續見解：`{_al.get('superseded_by')}`" if _al.get("superseded_by") else "")
                        )

        for idx, it in enumerate(res["issues"][:8]):
            lbl = f"{idx + 1}. {it['title']} ｜ {it['subject']}（綜合分 {it['score']}）"
            with st.expander(lbl, expanded=bool(expand_all or idx == 0)):
                if it["summary"]:
                    st.markdown(f"**核心爭點剖析：** {it['summary']}")
                if it["statutes"]:
                    st.markdown("**1-Hop 關聯法條：** " + "、".join(f"`{s}`" for s in it["statutes"]))
                if it["precedents"]:
                    st.markdown("**指標實務見解：** " + "；".join(it["precedents"]))
                if it["evidence_spans"]:
                    st.caption("📍 原題對應事實：" + " ／ ".join(sp["text"][:60] for sp in it["evidence_spans"][:2]))

                ac1, ac2, ac3, ac4 = st.columns([1.4, 1.4, 0.7, 0.7])
                with ac1:
                    m_st = _JUMP_STATUTE_RE.search(" ".join(it["statutes"]))
                    if m_st:
                        jl, ja = m_st.group(1), m_st.group(2)
                        if st.button(f"📖 小六法：{jl}§{ja}", key=f"{key_prefix}_jl_{idx}", width="stretch"):
                            navigate_to(
                                mode_six_codes,
                                pending_widgets={"six_codes_law_selector": jl, "six_codes_search_query": str(ja)},
                            )
                with ac2:
                    if st.button("💬 AI 受控涵攝", key=f"{key_prefix}_jqa_{idx}", width="stretch"):
                        navigate_to(
                            mode_qa,
                            pending_widgets={"txt_unified_law_search": res["llm_checklist_prompt"]},
                            extra_state={"current_qa_question_input": res["llm_checklist_prompt"], "qa_auto_run_trigger": True},
                        )
                with ac3:
                    if st.button("✅ 精準", key=f"{key_prefix}_fb_pos_{idx}", width="stretch"):
                        from engines.feedback_flywheel import record_xray_feedback
                        record_xray_feedback(fact_text=fact_txt, issue_id=str(it["id"]), is_positive=True, source_view="fact_xray")
                        st.toast(f"已記錄正回饋：提升「{it['title'][:16]}」排序權重")
                with ac4:
                    if st.button("❌ 誤判", key=f"{key_prefix}_fb_neg_{idx}", width="stretch"):
                        from engines.feedback_flywheel import record_xray_feedback
                        record_xray_feedback(fact_text=fact_txt, issue_id=str(it["id"]), is_positive=False, source_view="fact_xray")
                        st.toast(f"已記錄負回饋並寫入回歸測試集：{it['title'][:16]}")

        # P46 顯示對應的個人筆記／講義補充 + 補漏爭點回饋
        _x_notes = res.get("user_notes") or []
        if _x_notes:
            with st.container(border=True):
                st.markdown(f"**📒 你的個人筆記／講義補充（命中 {len(_x_notes)} 則）**")
                for _xn in _x_notes:
                    st.caption(f"《{_xn.get('source_file', '個人筆記')}》｜{_xn.get('statutes_text', '')}")
                    st.markdown(str(_xn.get("chunk_text") or "")[:360])

        with st.container(border=True):
            _mc1, _mc2 = st.columns([3.0, 1.0])
            with _mc1:
                _missed_txt = st.text_input("漏抓重要爭點？輸入爭點關鍵字或 ID（即時強化線上重排）", key=f"{key_prefix}_missed_inp")
            with _mc2:
                st.markdown("<div style='height:26px'></div>", unsafe_allow_html=True)
                if st.button("➕ 補漏爭點", key=f"{key_prefix}_missed_btn", width="stretch"):
                    if _missed_txt.strip():
                        from engines.feedback_flywheel import record_xray_feedback
                        record_xray_feedback(
                            fact_text=fact_txt,
                            issue_id=_missed_txt.strip(),
                            is_positive=True,
                            missed_positive=True,
                            source_view="fact_xray",
                        )
                        st.success(f"已補漏爭點「{_missed_txt.strip()}」並沉澱至 user_regression_bench.jsonl")

    if mut_btn:
        engine = get_fact_issue_engine()
        muts = engine.mutate_case_facts(fact_txt)
        if not muts:
            st.info("目前題幹未命中可自動翻轉之標準要件（如善意／惡意、不動產／動產、有償／無償、有／無搜索票）。")
        else:
            st.markdown("##### 🧬 對抗式變形題差異對照（Counterfactual Diff）")
            for mi, mt in enumerate(muts):
                with st.expander(f"{mt['label']}（{mt['applied_change']}）", expanded=(mi == 0)):
                    st.markdown(f"**法理翻轉效果：** {mt['legal_impact']}")
                    st.markdown(f"**變形後題幹：** {mt['mutated_fact']}")
                    if mt["added_statutes"]:
                        st.markdown("**➕ 新增觸發法條：** " + "、".join(f"`{s}`" for s in mt["added_statutes"]))
                    if mt["removed_statutes"]:
                        st.markdown("**➖ 消失法條：** " + "、".join(f"`{s}`" for s in mt["removed_statutes"]))
