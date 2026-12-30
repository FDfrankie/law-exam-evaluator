# -*- coding: utf-8 -*-
"""
views/six_codes_study_tools.py
==============================
智慧六法進階備考工具組（零新增頂層功能，直接內嵌於 Mode 8 智慧六法與 Mode 5 實務檢索）：
  A. 法條歷年命題熱度徽章與真題反查 (get_article_exam_frequency)
  D. 法條構成要件考前挖空默背渲染 (render_cloze_article_html)
  E. 實務見解演變時間軸標記：舊制判例／決議 vs 大法庭／憲判字 (annotate_precedent_evolution)
"""

from datetime import datetime
from functools import lru_cache
import html as _html
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

try:
    from config import DATA_DIR, RAW_DATA_DIR
except Exception:
    DATA_DIR = Path(__file__).resolve().parent.parent / "data"
    RAW_DATA_DIR = Path(__file__).resolve().parent.parent.parent / "raw_exams"

try:
    from six_codes_engine import normalize_article_no, normalize_law_name, sanitize_article_title
except Exception:
    def _zh_num_to_int(tok: str) -> str:
        tok = str(tok or "").strip()
        if not tok or tok.isdigit():
            return tok
        digits = {"零": 0, "〇": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
        units = {"十": 10, "百": 100, "千": 1000}
        if not all(ch in digits or ch in units for ch in tok):
            return tok
        total, cur = 0, 0
        for ch in tok:
            if ch in digits:
                cur = digits[ch]
            elif ch in units:
                total += (cur if cur else 1) * units[ch]
                cur = 0
        total += cur
        return str(total) if total > 0 else tok

    def normalize_article_no(s: str) -> str:
        cleaned = re.sub(r"[第條\s]", "", str(s or "")).replace("之", "-")
        return "-".join(_zh_num_to_int(part) for part in cleaned.split("-") if part)

    def normalize_law_name(s: str) -> str:
        return str(s or "").strip()

    def sanitize_article_title(s: str) -> str:
        return str(s or "").strip()


_EXAM_STATUTE_RE = re.compile(
    r"(中華民國憲法增修條文|中華民國憲法|憲法訴訟法|民法|刑法|民事訴訟法|刑事訴訟法|行政程序法|行政訴訟法|訴願法|行政執行法|行政罰法|國家賠償法|公司法|證券交易法|保險法|票據法|強制執行法|消費者保護法|勞動基準法|智慧財產案件審理法|著作權法|商標法|專利法)"
    r"\s*第\s*([\d一二三四五六七八九十百千]+(?:\s*(?:之|-)\s*[\d一二三四五六七八九十百千]+)?)\s*條"
)


def _find_exams_catalog_path() -> Optional[Path]:
    code_dir = Path(__file__).resolve().parent.parent
    for cand in (
        Path(RAW_DATA_DIR) / "exams_catalog.json",
        Path(DATA_DIR) / "raw_exams" / "exams_catalog.json",
        code_dir / "data" / "raw_exams" / "exams_catalog.json",
        code_dir.parent / "raw_exams" / "exams_catalog.json",
    ):
        if cand.exists() and cand.is_file():
            return cand
    return None


@lru_cache(maxsize=2)
def _build_exam_statute_index(catalog_path_str: str) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
    """掃描歷年真題目錄建立 (法規標準名, 標準條號) -> 真題清單倒排索引。"""
    index: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    if not catalog_path_str:
        return index
    p = Path(catalog_path_str)
    if not p.exists():
        return index
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return index
    items = raw if isinstance(raw, list) else (raw.get("exams", []) if isinstance(raw, dict) else [])
    for ex in items:
        if not isinstance(ex, dict):
            continue
        text = str(ex.get("exam_text") or ex.get("content") or "")
        if not text:
            continue
        yr_raw = str(ex.get("year") or "")
        m_yr = re.search(r"(\d{2,4})", yr_raw)
        yr_roc = int(m_yr.group(1)) if m_yr else 0
        if yr_roc >= 1912:
            yr_roc -= 1911
        seen_in_exam = set()
        for m in _EXAM_STATUTE_RE.finditer(text):
            lname = normalize_law_name(m.group(1))
            ano = normalize_article_no(m.group(2))
            if not lname or not ano:
                continue
            key = (lname, ano)
            if key in seen_in_exam:
                continue
            seen_in_exam.add(key)
            start_i = max(0, m.start() - 30)
            end_i = min(len(text), m.end() + 90)
            index.setdefault(key, []).append({
                "year": yr_roc,
                "school": str(ex.get("school") or "考選部／法研所"),
                "subject": str(ex.get("subject") or ""),
                "department": str(ex.get("department") or ""),
                "snippet": text[start_i:end_i].replace("\n", " ").strip(),
                "pdf_url": str(ex.get("pdf_url") or ""),
            })
    for k in index:
        index[k].sort(key=lambda x: x.get("year", 0), reverse=True)
    return index


def get_article_exam_frequency(
    law_name: str,
    article_no: str,
    catalog_path: Optional[Path] = None,
    current_roc_year: Optional[int] = None,
) -> Dict[str, Any]:
    """回傳指定條文之歷年命題熱度分級與對應真題清單（Feature A）。"""
    if current_roc_year is None:
        current_roc_year = max(110, datetime.now().year - 1911)
    cpath = catalog_path if catalog_path is not None else _find_exams_catalog_path()
    idx = _build_exam_statute_index(str(cpath) if cpath else "")
    key = (normalize_law_name(law_name), normalize_article_no(article_no))
    hits = idx.get(key, [])
    recent_10y = [h for h in hits if h.get("year", 0) >= (current_roc_year - 10)]
    cnt = len(hits)
    if cnt >= 5 or len(recent_10y) >= 3:
        tier = "🔥 A級必背"
    elif cnt >= 2:
        tier = "⭐ B級高頻"
    elif cnt == 1:
        tier = "📌 C級曾考"
    else:
        tier = ""
    return {
        "count": cnt,
        "recent_10y_count": len(recent_10y),
        "tier": tier,
        "exams": hits[:10],
    }


_CLOZE_PATTERNS = [
    r"(?:故意或過失|故意|過失|重大過失|善良管理人之注意)",
    r"(?:不法侵害他人之權利|負損害賠償責任|損害賠償|無法律上之原因)",
    r"(?:無效|得撤銷|效力未定|不得對抗善意第三人|不在此限|準用之|準用)",
    r"(?:推定|視為|舉證責任|消滅時效|除斥期間|正當防衛|緊急避難|阻卻違法)",
    r"(?:非經[^。；，]{2,12}|於[^。；，]{1,8}內|逾[^。；，]{1,8})",
]
_CLOZE_RE = re.compile("|".join(f"({p})" for p in _CLOZE_PATTERNS))


def render_cloze_article_html(content: str, title: str = "") -> str:
    """
    將法條構成要件關鍵字遮蔽為點擊展開式挖空卡（Feature D，純 HTML/CSS 零 JS，分段 html.escape 防 XSS 且絕不切斷 HTML 實體）。
    """
    if not content or not isinstance(content, str):
        return ""
    safe_title = _html.escape(sanitize_article_title(title), quote=True)
    raw_body = content.replace("\r\n", "\n").replace("\r", "\n")

    blank_count = 0
    parts: List[str] = []
    last_end = 0
    for match in _CLOZE_RE.finditer(raw_body):
        if match.start() > last_end:
            parts.append(_html.escape(raw_body[last_end:match.start()], quote=True))
        blank_count += 1
        raw_word = match.group(0)
        safe_word = _html.escape(raw_word, quote=True)
        dots = "＿" * max(2, min(6, len(raw_word)))
        parts.append(
            f'<details style="display:inline-block;vertical-align:baseline;margin:0 2px;">'
            f'<summary style="display:inline-block;cursor:pointer;list-style:none;'
            f'background:#fef3c7;color:#92400e;border:1px dashed #d97706;border-radius:4px;'
            f'padding:0 6px;font-weight:700;font-size:0.92em;">{dots}（點看）</summary>'
            f'<span style="background:#dcfce7;color:#166534;border-radius:4px;padding:1px 6px;'
            f'font-weight:700;margin-left:3px;">{safe_word}</span></details>'
        )
        last_end = match.end()
    if last_end < len(raw_body):
        parts.append(_html.escape(raw_body[last_end:], quote=True))

    masked_html = "".join(parts).replace("\n", "<br>")
    header = (
        f'<div style="font-weight:700;color:#0f172a;margin-bottom:8px;display:flex;justify-content:space-between;">'
        f'<span>🧠 {safe_title}（挖空默背模式）</span>'
        f'<span style="font-size:0.82em;color:#b45309;">共 {blank_count} 處構成要件遮罩｜點擊黃框顯示答案</span></div>'
        if safe_title
        else ""
    )
    return (
        f'<div style="background:#fffbeb;border:1px solid #fcd34d;border-left:4px solid #d97706;'
        f'border-radius:8px;padding:14px 16px;line-height:1.9;color:#1e293b;">'
        f'{header}<div>{masked_html}</div></div>'
    )


def _extract_roc_year_from_precedent(item: Dict[str, Any]) -> int:
    for field in ("year", "date", "case_id", "title", "citation"):
        val = str(item.get(field) or "")
        m_west = re.search(r"(?<!\d)(20\d{2}|19\d{2})(?!\d)", val)
        if m_west:
            return int(m_west.group(1)) - 1911
        m_roc = re.search(r"(?<!\d)(1?\d{2})\s*年", val)
        if m_roc:
            return int(m_roc.group(1))
    return 0


def annotate_precedent_evolution(precedents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    實務見解演變時間軸標記（Feature E）：
    1. 依年份由新到舊排序。
    2. 偵測同批實務中是否存在較新之大法庭裁定或憲法法庭判決（憲判字）。
    3. 對已停止適用／宣告違憲，或早於大法庭新制（民國 108 年）之舊判例／決議自動附加風險標記。
    """
    if not precedents:
        return []

    enriched: List[Dict[str, Any]] = []
    max_modern_authority_yr = 0
    for p in precedents:
        if not isinstance(p, dict):
            continue
        blob = " ".join(str(p.get(k) or "") for k in ("case_id", "title", "citation", "type", "holding"))
        yr = _extract_roc_year_from_precedent(p)
        is_modern = bool(re.search(r"(大法庭|台上大|台抗大|台聲大|大字|憲判字)", blob))
        if is_modern and yr > max_modern_authority_yr:
            max_modern_authority_yr = yr

    for p in precedents:
        if not isinstance(p, dict):
            continue
        item = dict(p)
        blob = " ".join(str(p.get(k) or "") for k in ("case_id", "title", "citation", "type", "holding", "status"))
        yr = _extract_roc_year_from_precedent(item)
        item["roc_year"] = yr

        if re.search(r"(?<!未)(?<!並未)(?<!尚未)(?<!不)(不再援用|停止適用|宣告違憲|失其效力)", blob):
            item["evolution_badge"] = "⛔ 見解已停止適用／違憲（切勿誤引）"
            item["evolution_level"] = "superseded"
        elif re.search(r"(憲判字)", blob):
            item["evolution_badge"] = "🏛️ 憲法法庭最新見解（最高位階）"
            item["evolution_level"] = "constitutional"
        elif re.search(r"(大法庭|台上大|台抗大|台聲大|大字)", blob):
            item["evolution_badge"] = "⚖️ 最高法院大法庭統一見解"
            item["evolution_level"] = "grand_chamber"
        elif re.search(r"(判例|決議)", blob) and (max_modern_authority_yr > yr or (0 < yr < 108)):
            item["evolution_badge"] = (
                f"⚠️ 舊制判例／決議（已有 {max_modern_authority_yr} 年大法庭／憲判字新見解，請優先核對）"
                if max_modern_authority_yr > yr
                else "⚠️ 舊制判例／決議（法院組織法 108 年修法前，引註請併查最新實務）"
            )
            item["evolution_level"] = "legacy_caution"
        else:
            item["evolution_badge"] = "📄 實務裁判參考"
            item["evolution_level"] = "standard"

        enriched.append(item)

    enriched.sort(key=lambda x: (x.get("roc_year", 0), x.get("evolution_level") in ("constitutional", "grand_chamber")), reverse=True)
    return enriched


_SAME_LAW_ART_RE = re.compile(r"第\s*([\d一二三四五六七八九十百千]+(?:\s*(?:之|-)\s*[\d一二三四五六七八九十百千]+)?)\s*條")


def extract_statute_system_links(
    law_name: str,
    article_no: str,
    content: str,
    precedents: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, List[Tuple[str, str]]]:
    """萃取本條文之相關法條體系：(1) 本條明示準用／引用、(2) 實務判解共引法條、(3) 同法前後相鄰條文。"""
    cur_law = normalize_law_name(law_name)
    cur_no = normalize_article_no(article_no)
    explicit_refs: List[Tuple[str, str]] = []
    co_cited_refs: List[Tuple[str, str]] = []
    neighbor_refs: List[Tuple[str, str]] = []
    seen = {(cur_law, cur_no)}

    def _add(bucket: List[Tuple[str, str]], ln: str, an: str) -> None:
        nl = normalize_law_name(ln)
        na = normalize_article_no(an)
        if nl and na and (nl, na) not in seen:
            seen.add((nl, na))
            bucket.append((nl, na))

    # 1. Cross-law & explicit citations inside article text
    for m in _EXAM_STATUTE_RE.finditer(content or ""):
        _add(explicit_refs, m.group(1), m.group(2))
    # Same-law references (e.g. "依第一百八十四條規定", "準用前條")
    for m in _SAME_LAW_ART_RE.finditer(content or ""):
        _add(explicit_refs, cur_law, m.group(1))

    # 2. Adjacent articles in the same statute (Pocket Six Codes flipping)
    m_base = re.match(r"^(\d+)", cur_no)
    if m_base:
        base_num = int(m_base.group(1))
        if base_num > 1:
            _add(neighbor_refs, cur_law, str(base_num - 1))
        _add(neighbor_refs, cur_law, str(base_num + 1))

    # 3. Co-cited statutes mined from linked precedents
    for pr in (precedents or [])[:12]:
        blob = " ".join(str(pr.get(k) or "") for k in ("summary", "core_issue", "title", "related_laws"))
        for m in _EXAM_STATUTE_RE.finditer(blob):
            _add(co_cited_refs, m.group(1), m.group(2))
            if len(co_cited_refs) >= 8:
                break
        if len(co_cited_refs) >= 8:
            break

    return {
        "explicit": explicit_refs[:8],
        "co_cited": co_cited_refs[:8],
        "neighbors": neighbor_refs[:4],
    }


def render_statute_system_network_panel(
    *,
    law_name: str,
    article_no: str,
    content: str,
    precedents: Optional[List[Dict[str, Any]]] = None,
    expanded: bool = False,
    key_prefix: str = "sysnet",
) -> None:
    """渲染小六法「相關法條體系與一鍵跳轉」收合面板，點擊任一條文立即切換檢閱。"""
    import streamlit as st
    from ui.navigation import set_pending_widget_value

    links = extract_statute_system_links(law_name, article_no, content, precedents=precedents)
    total_cnt = len(links["explicit"]) + len(links["co_cited"]) + len(links["neighbors"])
    if total_cnt == 0:
        return

    with st.expander(f"🔗 相關法條體系與一鍵跳轉（明示準用 {len(links['explicit'])} · 判解共引 {len(links['co_cited'])} · 前後條 {len(links['neighbors'])}）", expanded=expanded):
        sections = [
            ("本條明示引用／準用條文", links["explicit"], "exp"),
            ("實務判解共引相關法條體系", links["co_cited"], "co"),
            ("同法前後相鄰條文（快速翻閱）", links["neighbors"], "nb"),
        ]
        for sec_title, items, sec_tag in sections:
            if not items:
                continue
            st.caption(sec_title)
            cols = st.columns(min(4, max(1, len(items))))
            for i, (t_law, t_art) in enumerate(items[:8]):
                with cols[i % len(cols)]:
                    if st.button(f"{t_law} 第{t_art}條", key=f"{key_prefix}_{sec_tag}_{i}_{t_law}_{t_art}", width="stretch"):
                        set_pending_widget_value("six_codes_law_selector", t_law)
                        set_pending_widget_value("six_codes_search_query", str(t_art))
                        st.rerun()
