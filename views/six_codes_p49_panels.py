# -*- coding: utf-8 -*-
"""
views/six_codes_p49_panels.py
=============================
從 `views/mode_six_codes.py` 抽離之 P49 Track 1 / Track 3 / Track 5 精煉面板與延遲載入抽屜：
- 單一 SSD 唯讀連線批次快取（收斂至 `engines/query_service.py`）
- Track 1 精煉裁判洞察卡片 (`_render_refined_insight_box`)
- Track 3 近十年司律必考給分點與扣分雷區 (`_render_distilled_rubrics_panel`)
- Track 5 請求權體系樹與實務演變時間軸 (`_render_system_tree_panel`)
- P49 整合面板 (`render_p49_statute_panels`)
- 延遲載入之手寫原圖／待 OCR 講義櫃 (`render_unocr_media_drawer`)
- 延遲載入之雙欄學習式六法 PDF 匯出列 (`render_study_pdf_export_bar`)

嚴格遵守：ZERO nested `st.expander`（統一採 `st.container(border=True)` / `st.toggle` / `st.checkbox` / `st.tabs`）。
"""

from __future__ import annotations

import html
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import streamlit as st

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Cached query helpers (converged onto query_service single SSD RO connection)
# ---------------------------------------------------------------------------

@st.cache_data(ttl=300, show_spinner=False)
def _cached_enrichment_bundle_six(_lw: str, _an: str, _r_lim: int = 8, _rb_lim: int = 6) -> Dict[str, Any]:
    from engines.query_service import get_statute_enrichment_bundle
    return get_statute_enrichment_bundle(_lw, _an, refined_limit=_r_lim, rubrics_limit=_rb_lim)


@st.cache_data(ttl=300, show_spinner=False)
def _cached_statute_detail_bundle_six(
    _lw: str,
    _an: str,
    _no: bool = False,
    _ro: bool = False,
    _kw: str = "",
) -> Dict[str, Any]:
    from engines.query_service import get_statute_detail_bundle
    return dict(
        get_statute_detail_bundle(
            _lw,
            _an,
            max_issues=12,
            per_issue_limit=100,
            include_evolution=True,
            only_with_notes=_no,
            only_reference_worthy=_ro,
            search_kw=_kw,
        )
        or {}
    )


@st.cache_data(ttl=300, show_spinner=False)
def _cached_refined_insights_six(_lw: str, _an: str, _lim: int = 8) -> List[Dict[str, Any]]:
    b = _cached_enrichment_bundle_six(_lw, _an, _r_lim=_lim, _rb_lim=6)
    return list(b.get("refined_insights") or [])


@st.cache_data(ttl=300, show_spinner=False)
def _cached_refined_one_six(_jid: str, _cno: str) -> Optional[Dict[str, Any]]:
    from engines.query_service import get_refined_judgment_insight
    return get_refined_judgment_insight(jid=_jid, case_no=_cno)


@st.cache_data(ttl=300, show_spinner=False)
def _cached_distilled_rubrics_six(_lw: str, _an: str, _lim: int = 6) -> List[Dict[str, Any]]:
    b = _cached_enrichment_bundle_six(_lw, _an, _r_lim=8, _rb_lim=_lim)
    return list(b.get("distilled_rubrics") or [])


@st.cache_data(ttl=300, show_spinner=False)
def _cached_system_tree_six(_lw: str, _an: str) -> Optional[Dict[str, Any]]:
    b = _cached_enrichment_bundle_six(_lw, _an, _r_lim=8, _rb_lim=6)
    return b.get("system_tree")


@st.cache_data(ttl=600, show_spinner=False)
def _cached_unocr_manifest_six() -> List[Dict[str, Any]]:
    from config import DATA_DIR
    mp = Path(DATA_DIR) / "unocr_media_manifest.json"
    if not mp.exists():
        return []
    try:
        return list(json.loads(mp.read_text(encoding="utf-8")).get("items") or [])
    except Exception:
        return []


def clear_p49_six_codes_caches() -> None:
    """清除 P49 面板相關之 Streamlit 快取。"""
    for fn in (
        _cached_enrichment_bundle_six,
        _cached_statute_detail_bundle_six,
        _cached_refined_insights_six,
        _cached_refined_one_six,
        _cached_distilled_rubrics_six,
        _cached_system_tree_six,
        _cached_unocr_manifest_six,
    ):
        try:
            fn.clear()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# P49 Panel Renderers (ZERO nested st.expander)
# ---------------------------------------------------------------------------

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
                        _vlbl = {
                            "majority": "多數／實務說",
                            "minority": "少數／學說有力說",
                            "majority_view": "多數／實務說",
                            "minority_view": "少數／學說有力說",
                        }.get(str(vk), str(vk))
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


def render_p49_statute_panels(
    law_name: str,
    clean_ano_num: str,
    ano_disp: str,
    idx: int,
    *,
    preloaded_bundle: Optional[Dict[str, Any]] = None,
) -> None:
    """一次渲染 Track 5 體系樹、Track 3 必考給分點與 Track 1 精煉洞察彙整（共用單一連線 bundle）。"""
    bundle = preloaded_bundle if isinstance(preloaded_bundle, dict) else _cached_enrichment_bundle_six(law_name, clean_ano_num, 8, 6)
    try:
        _sys_tree = bundle.get("system_tree")
        if _sys_tree:
            _render_system_tree_panel(
                _sys_tree,
                law_name,
                ano_disp,
                key_prefix=f"six_t5_{law_name}_{clean_ano_num}_{idx}",
            )
    except Exception as _t5_exc:
        logger.debug("six_codes system_tree skipped: %s", _t5_exc)
    try:
        _distilled_rubrics = list(bundle.get("distilled_rubrics") or [])
        if _distilled_rubrics:
            _render_distilled_rubrics_panel(
                _distilled_rubrics,
                law_name,
                ano_disp,
                key_prefix=f"six_t3_{law_name}_{clean_ano_num}_{idx}",
            )
    except Exception as _t3_exc:
        logger.debug("six_codes distilled_rubrics skipped: %s", _t3_exc)
    try:
        _refined_list = list(bundle.get("refined_insights") or [])
        if _refined_list and st.toggle(
            f"✨ 檢視本條 Track 1 精煉裁判洞察彙整（共 {len(_refined_list)} 則）",
            value=False,
            key=f"tgl_six_t1_list_{law_name}_{clean_ano_num}_{idx}",
        ):
            for _ri_i, _ri_item in enumerate(_refined_list):
                st.caption(f"📌 **{_ri_item.get('case_no') or _ri_item.get('jid')}**（`{_ri_item.get('case_date') or '-'}`）")
                _render_refined_insight_box(
                    _ri_item,
                    key_suffix=f"t1_{law_name}_{clean_ano_num}_{idx}_{_ri_i}",
                )
    except Exception as _t1_exc:
        logger.debug("six_codes refined_insights list skipped: %s", _t1_exc)


# ---------------------------------------------------------------------------
# Lazy drawers extracted from mode_six_codes.py (avoid eager JSON/PDF work)
# ---------------------------------------------------------------------------

def render_study_pdf_export_bar(selected_law: str, search_kw: str) -> None:
    """按需展開雙欄學習式六法 PDF 匯出列（預設折疊，不影響首屏速度）。"""
    if not st.toggle(
        f"📕 開啟《{selected_law}》紙本雙欄學習式六法 PDF 匯出工具",
        value=False,
        key="tgl_six_open_pdf_export_bar",
    ):
        return
    with st.container(border=True):
        _pc1, _pc2, _pc3, _pc4, _pc5 = st.columns([1.8, 1.1, 1.1, 1.0, 0.9])
        with _pc1:
            _pdf_range_default = (
                search_kw.strip()
                if re.match(r"^\d+(?:[-~]\d+)?$", str(search_kw or "").strip())
                else ("184-188" if selected_law == "民法" else "1-5")
            )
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


def render_unocr_media_drawer(
    *,
    is_developer: Callable[[], bool],
    on_ocr_done: Optional[Callable[[], None]] = None,
) -> None:
    """延遲載入之手寫原圖／待 OCR 講義櫃（開啟 toggle 後才讀取 `unocr_media_manifest.json`）。"""
    if not st.toggle("📎 開啟手寫原圖／待 OCR 講義櫃（按需載入清單）", value=False, key="tgl_six_open_unocr_drawer"):
        return
    _unocr_items = _cached_unocr_manifest_six()
    if not _unocr_items:
        st.caption("目前無待 OCR 講義或手寫原圖項目。")
        return
    with st.container(border=True):
        _um_kw = st.text_input("搜尋待 OCR 檔名或科目：", value="", key="inp_six_unocr_kw")
        _um_hits = [
            x for x in _unocr_items
            if (not _um_kw or _um_kw.lower() in f"{x.get('filename','')} {x.get('subject','')}".lower())
        ]
        st.caption(f"符合條件：**{len(_um_hits)}** 件（總計 {len(_unocr_items)} 件）")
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
                    if callable(on_ocr_done):
                        on_ocr_done()
                    st.json(_ocr_r)
