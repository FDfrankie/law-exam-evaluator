"""雙欄原文溯源面板元件 (Lexpand-style Source Inspector)。"""
import hashlib as _hashlib
import html as _html
from typing import Any, Dict, List, Optional

import streamlit as st

_KIND_LABELS = {
    "statute": ("📜 現行法條", "source-pill-statute"),
    "case": ("🏛️ 司法實務", "source-pill-case"),
    "note": ("📒 個人筆記", "source-pill-note"),
}


def format_standard_citation(src: Dict[str, Any]) -> str:
    """格式化為台灣法學標準引註字串。"""
    explicit = str(src.get("citation_copy") or "").strip()
    if explicit:
        return explicit
    kind = str(src.get("kind") or "case").lower()
    title = str(src.get("title") or "").strip()
    if kind == "statute":
        return f"《{title}》" if title and not title.startswith("《") else title
    if kind == "note":
        return f"個人法學筆記《{title}》"
    return title or "司法實務裁判資料"


def normalize_source_item(raw: Dict[str, Any], idx: int = 1) -> Dict[str, Any]:
    """將法條／裁判／筆記來源標準化為溯源抽屜結構。"""
    kind = str(raw.get("kind") or "case").lower()
    if kind not in _KIND_LABELS:
        kind = "case"
    default_prefix = {"statute": "法", "case": "判", "note": "筆"}[kind]
    tag = str(raw.get("tag") or f"[{default_prefix}{idx}]").strip()
    if not tag.startswith("["):
        tag = f"[{tag}]"
    title = str(raw.get("title") or f"資料來源 #{idx}").strip()
    full_text = str(raw.get("full_text") or raw.get("snippet") or "").strip()
    snippet = str(raw.get("snippet") or full_text[:240]).strip()
    return {
        "tag": tag,
        "kind": kind,
        "title": title,
        "citation_copy": format_standard_citation({**raw, "kind": kind, "title": title}),
        "snippet": snippet,
        "full_text": full_text or snippet,
        "official_url": (
            str(raw.get("official_url") or "").strip()
            if str(raw.get("official_url") or "").strip().lower().startswith(("http://", "https://"))
            else ""
        ),
        "verified": (
            str(raw.get("verified")).strip().lower() not in ("false", "0", "no", "none", "")
            if isinstance(raw.get("verified"), str)
            else bool(raw.get("verified", True))
        ),
    }


def render_answer_with_source_inspector(
    answer_md: str,
    sources: Optional[List[Dict[str, Any]]] = None,
    session_prefix: str = "src_insp",
    allow_db_bookmark: Optional[bool] = None,
) -> None:
    """左側顯示分析內文與引用膠囊，右側顯示選中來源之原文溯源抽屜。"""
    norm_sources = [normalize_source_item(s, i) for i, s in enumerate(sources or [], 1) if isinstance(s, dict)]

    if not norm_sources:
        st.markdown(answer_md or "")
        return

    sel_key = f"{session_prefix}_selected_idx"
    if sel_key not in st.session_state or not (0 <= int(st.session_state[sel_key]) < len(norm_sources)):
        st.session_state[sel_key] = 0

    col_left, col_right = st.columns([1.8, 1.1], gap="medium")
    with col_left:
        st.markdown(answer_md or "")
        st.markdown("##### 📎 本篇引註與檢索來源（點選切換右側原文檢視）")
        pill_cols = st.columns(min(4, max(1, len(norm_sources))))
        cur_idx = int(st.session_state[sel_key])
        for idx, src in enumerate(norm_sources):
            with pill_cols[idx % len(pill_cols)]:
                short_title = src["title"][:16] + ("…" if len(src["title"]) > 16 else "")
                btn_label = f"{src['tag']} {short_title}"
                if st.button(
                    btn_label,
                    key=f"{session_prefix}_pill_{idx}",
                    use_container_width=True,
                    type="primary" if idx == cur_idx else "secondary",
                ):
                    st.session_state[sel_key] = idx
                    st.rerun()

    with col_right:
        cur_idx = int(st.session_state.get(sel_key, 0))
        if not (0 <= cur_idx < len(norm_sources)):
            cur_idx = 0
        src = norm_sources[cur_idx]
        kind_label, pill_cls = _KIND_LABELS.get(src["kind"], ("🏛️ 司法實務", "source-pill-case"))
        ver_text = "✅ 已核實" if src["verified"] else "⚠️ 待人工核對"
        safe_title = _html.escape(src["title"])
        safe_tag = _html.escape(src["tag"])

        st.markdown(
            f"""<div class="source-inspector-card">
<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
  <span class="{pill_cls}">{kind_label}</span>
  <span style="font-size:0.80rem;color:#475569;font-weight:600;">{ver_text}</span>
</div>
<div style="font-size:1.0rem;font-weight:700;margin-bottom:4px;">{safe_tag} {safe_title}</div>
</div>""",
            unsafe_allow_html=True,
        )
        st.caption("標準引註（點擊右上角即可複製）：")
        st.code(src["citation_copy"], language=None)

        show_full = st.toggle("顯示完整原文", value=False, key=f"{session_prefix}_full_toggle_{cur_idx}")
        body_txt = src["full_text"] if show_full else src["snippet"]
        st.markdown(body_txt or "（無額外原文內容）")

        act1, act2 = st.columns(2)
        with act1:
            if st.button("⭐ 收藏到考前爭點本", key=f"{session_prefix}_bm_{cur_idx}", use_container_width=True):
                try:
                    from views.bookmarks_helper import add_bookmark
                    is_dev = bool(allow_db_bookmark) if allow_db_bookmark is not None else bool(st.session_state.get("is_developer_authenticated", False))
                    add_bookmark(
                        item_id=f"src_{src['kind']}_{_hashlib.sha1(src['title'].encode('utf-8')).hexdigest()[:12]}",
                        category=kind_label,
                        title=src["title"],
                        content=src["full_text"] or src["snippet"],
                        is_dev=is_dev,
                    )
                    st.toast(f"已收藏「{src['title']}」至考前爭點本！")
                except Exception as exc:
                    st.warning(f"收藏失敗：{exc}")
        with act2:
            if src["official_url"]:
                st.link_button("🔗 官方檢索", src["official_url"], use_container_width=True)
