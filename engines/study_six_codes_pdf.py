# -*- coding: utf-8 -*-
"""
engines/study_six_codes_pdf.py
==============================
LawExamData P46 紙本「學習式六法」雙欄精準排版 PDF 匯出引擎（PyMuPDF `fitz` + 內嵌繁中字型）。

版面規格（對齊台灣經典學習式六法書）：
1. A4 直式雙欄排版（左／右欄自動流動換頁，奇偶頁對稱交替頁首與置中頁碼）
2. 外側頁邊直排條號標籤（例：`第 / 一 / 八 / 四 / 條`）
3. 灰底框線法條本文區塊（`Ⅰ Ⅱ Ⅲ Ⅳ` 項次標記，條號＋粗體標題）
4. `• 相關條文`、`◆ 修正理由`、`▲ 學說爭點與個人筆記`、`* 實務見解`（簡稱字號＋括號一句話＋變更見解提示）、`【參考資料】`
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from engines.query_service import get_statute_detail_bundle
from engines.statute_registry import get_statute_registry, normalize_article_no, normalize_canonical_law

logger = logging.getLogger(__name__)

_FONT_DIR = Path(r"C:\Windows\Fonts")
_ROMAN_NUMS = ("Ⅰ", "Ⅱ", "Ⅲ", "Ⅳ", "Ⅴ", "Ⅵ", "Ⅶ", "Ⅷ", "Ⅸ", "Ⅹ", "Ⅺ", "Ⅻ")
_ZH_DIGITS = {"0": "〇", "1": "一", "2": "二", "3": "三", "4": "四", "5": "五", "6": "六", "7": "七", "8": "八", "9": "九"}

# 顏色盤（低飽和專業法學書籍印刷色）
_COL_NAVY = (0.11, 0.22, 0.37)
_COL_TEXT = (0.12, 0.13, 0.16)
_COL_MUTED = (0.36, 0.40, 0.46)
_COL_BG_BOX = (0.945, 0.957, 0.976)
_COL_BORDER = (0.20, 0.33, 0.50)
_COL_RULE = (0.76, 0.80, 0.86)
_COL_ACCENT_NOTE = (0.55, 0.33, 0.04)
_COL_ACCENT_WARN = (0.68, 0.14, 0.14)
_COL_WHITE = (1.0, 1.0, 1.0)


def _pick_cjk_fonts() -> Tuple[Optional[str], Optional[str]]:
    """優先挑選 Windows 微軟正黑體靜態繁中字型（完整 CJK Unicode 覆蓋、零缺字、零 tofu）。"""
    reg_cands = ("msjh.ttc", "NotoSansTC-VF.ttf", "mingliu.ttc")
    bold_cands = ("msjhbd.ttc", "msjh.ttc", "NotoSansTC-VF.ttf")
    reg_p = next((str(_FONT_DIR / n) for n in reg_cands if (_FONT_DIR / n).exists()), None)
    bold_p = next((str(_FONT_DIR / n) for n in bold_cands if (_FONT_DIR / n).exists()), reg_p)
    return reg_p, bold_p


def format_short_citation(case_id: str) -> str:
    """將正式案號精簡為台灣學習式六法常見簡稱字號（如 `109台上大2169`、`111憲判1`、`釋771`）。"""
    s = re.sub(r"\s+", "", str(case_id or ""))
    if not s:
        return ""
    m_sy = re.search(r"釋字第(\d+)號", s)
    if m_sy:
        return f"釋{m_sy.group(1)}"
    m_cp = re.search(r"(\d{2,3})年?憲判字第(\d+)號", s)
    if m_cp:
        return f"{m_cp.group(1)}憲判{m_cp.group(2)}"
    m_std = re.search(r"(\d{2,3})年度?(台上大|台抗大|台上|台抗|台非|台簡抗|台上字|台抗字|渝上|重上|上訴|上更|家上|判)字?第?(\d+)號", s)
    if m_std:
        wd = m_std.group(2).replace("字", "")
        return f"{m_std.group(1)}{wd}{m_std.group(3)}"
    s = re.sub(r"^(?:最高法院|最高行政法院|臺灣高等法院|憲法法庭|司法院)(?:民事|刑事|行政)?(?:判決|裁定)?", "", s)
    return s[:22]


def _article_vertical_label(article_no: str) -> List[str]:
    ano = normalize_article_no(article_no)
    if "-" in ano:
        a, b = ano.split("-", 1)
        chars = ["第"] + [_ZH_DIGITS.get(c, c) for c in a] + ["條", "之"] + [_ZH_DIGITS.get(c, c) for c in b]
    else:
        chars = ["第"] + [_ZH_DIGITS.get(c, c) for c in ano] + ["條"]
    return chars[:10]


def _format_article_paragraphs(article_text: str) -> List[str]:
    raw_lines = [re.sub(r"\s+", " ", ln).strip() for ln in str(article_text or "").splitlines() if ln.strip()]
    if not raw_lines:
        return ["（查無條文內容，請確認法典名稱與條號是否正確）"]
    out: List[str] = []
    para_idx = 0
    for ln in raw_lines:
        # 條文款次（如 `一、`）不加項次符號；一般段落於 ≥2 段時加上 Ⅰ Ⅱ Ⅲ
        if re.match(r"^(?:[一二三四五六七八九十]+[、.]|\(\d+\)|（[一二三四五六七八九十]+）)", ln):
            out.append(f"  {ln}")
        else:
            if len(raw_lines) >= 2 and para_idx < len(_ROMAN_NUMS):
                out.append(f"{_ROMAN_NUMS[para_idx]} {ln}")
            else:
                out.append(ln)
            para_idx += 1
    return out


def parse_article_spec(law_name: str, article_spec: str, *, max_articles: int = 40) -> List[str]:
    """解析 `184`、`184-188`、`30~35`、`184,185,188` 或 `all` 為實存有序條號清單。"""
    reg = get_statute_registry()
    disp_lw = normalize_canonical_law(law_name, for_display=True)
    off_lw = normalize_canonical_law(law_name, for_display=False)
    reg._ensure_loaded()
    exact_set: set[str] = reg._valid_articles.get(off_lw) or reg._valid_articles.get(disp_lw) or set()

    spec = str(article_spec or "").strip().replace("～", "-").replace("~", "-").replace("、", ",").replace("，", ",")
    if not spec or spec.lower() in ("all", "整部", "全部"):
        arts = sorted(
            list(exact_set),
            key=lambda x: tuple(int(p) if p.isdigit() else 0 for p in x.split("-")),
        )
        return arts[:max_articles]

    picked: List[str] = []
    seen = set()
    for part in spec.split(","):
        pt = part.strip()
        if not pt:
            continue
        m_rng = re.match(r"^(\d{1,4})\s*-\s*(\d{1,4})$", pt)
        if m_rng:
            a, b = int(m_rng.group(1)), int(m_rng.group(2))
            if a > b:
                a, b = b, a
            for n in range(a, min(b + 1, a + max_articles)):
                ns = str(n)
                if ns not in seen and ((not exact_set) or (ns in exact_set)):
                    seen.add(ns)
                    picked.append(ns)
                # 僅納入 ChLaw.json 確實存在之枝條（杜絕 184-1..184-4 幽靈空條文！）
                if exact_set:
                    for sub in range(1, 10):
                        ss = f"{n}-{sub}"
                        if ss in exact_set and ss not in seen:
                            seen.add(ss)
                            picked.append(ss)
                if len(picked) >= max_articles:
                    return picked
        else:
            ns = normalize_article_no(pt)
            if ns and ns not in seen:
                seen.add(ns)
                picked.append(ns)
                if len(picked) >= max_articles:
                    return picked
    return picked


def _wrap_text(text: str, font_obj: Any, fontsize: float, max_width: float) -> List[str]:
    """支援繁中與英數混合之精準像素寬度斷行。"""
    s = str(text or "").replace("\r", "")
    lines: List[str] = []
    for para in s.split("\n"):
        if not para:
            continue
        cur = ""
        for ch in para:
            cand = cur + ch
            if font_obj.text_length(cand, fontsize=fontsize) <= max_width:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                cur = ch
        if cur:
            lines.append(cur)
    return lines


def _fetch_article_meta(law_name: str, article_no: str) -> Dict[str, Any]:
    """補充相關條文（`legal_kg_builder.get_kg_neighbors`）與修正理由（`six_codes_engine.get_article_legislative_details`）。"""
    out: Dict[str, Any] = {"related_articles": [], "revision_reason": ""}
    try:
        from six_codes_engine import get_article_legislative_details
        det = get_article_legislative_details(law_name, article_no) or {}
        if isinstance(det, dict):
            amends = det.get("amendments") or []
            if amends and isinstance(amends[0], dict):
                rr = str(amends[0].get("reason") or "").strip()
            else:
                rr = str(det.get("summary_reasons") or det.get("intent") or "").strip()
            if rr:
                out["revision_reason"] = rr  # P47 移除 [:360] 硬截斷
    except Exception:
        pass
    try:
        from legal_kg_builder import get_kg_neighbors
        rel = get_kg_neighbors(f"{law_name}第{article_no}條", limit=6) or []
        out["related_articles"] = [
            str(r.get("label") or r.get("target") or r.get("dst") or r.get("node") or r.get("id") if isinstance(r, dict) else r)
            for r in rel if r
        ][:6]
    except Exception:
        pass
    return out


class _DoubleColWriter:
    """PyMuPDF 雙欄自動流動排版器（含奇偶頁頁首、頁尾頁碼、外側直排條號標籤）。"""

    def __init__(self, doc: Any, reg_font_path: Optional[str], bold_font_path: Optional[str], doc_title: str) -> None:
        import pymupdf as fitz
        self.fitz = fitz
        self.doc = doc
        self.doc_title = doc_title
        self.page_w = 595.0
        self.page_h = 842.0
        self.margin_inner = 42.0
        self.margin_outer = 46.0
        self.margin_top = 48.0
        self.margin_bottom = 44.0
        self.col_gap = 18.0

        self.reg_font_path = reg_font_path
        self.bold_font_path = bold_font_path
        self.reg_font = fitz.Font(fontfile=reg_font_path) if reg_font_path else fitz.Font("china-t")
        self.bold_font = fitz.Font(fontfile=bold_font_path) if bold_font_path else self.reg_font

        self.page: Any = None
        self.page_no = 0
        self.col_idx = 0
        self.y = self.margin_top
        self.outer_badge_drawn_for: set[str] = set()
        self.outer_badge_bottom_y: Dict[int, float] = {}
        self._new_page()

    def _col_rect(self, col_i: int) -> Tuple[float, float]:
        # 奇數頁右側為外側頁邊；偶數頁左側為外側頁邊
        is_odd = (self.page_no % 2 == 1)
        left_m = self.margin_inner if is_odd else self.margin_outer
        right_m = self.margin_outer if is_odd else self.margin_inner
        usable_w = self.page_w - left_m - right_m - self.col_gap
        col_w = usable_w / 2.0
        x0 = left_m if col_i == 0 else (left_m + col_w + self.col_gap)
        return x0, col_w

    def _new_page(self) -> None:
        self.page = self.doc.new_page(width=self.page_w, height=self.page_h)
        self.page_no += 1
        self.col_idx = 0
        self.y = self.margin_top
        if self.reg_font_path:
            self.page.insert_font(fontname="FREG", fontfile=self.reg_font_path)
            self.fname_reg = "FREG"
        else:
            self.fname_reg = "china-t"
        if self.bold_font_path:
            self.page.insert_font(fontname="FBOLD", fontfile=self.bold_font_path)
            self.fname_bold = "FBOLD"
        else:
            self.fname_bold = self.fname_reg

        is_odd = (self.page_no % 2 == 1)
        left_m = self.margin_inner if is_odd else self.margin_outer
        right_m = self.margin_outer if is_odd else self.margin_inner
        # 奇偶交替頁首
        hdr_x = self.page_w - right_m - self.bold_font.text_length(self.doc_title, fontsize=8.0) if is_odd else left_m
        self.page.insert_text((hdr_x, 28.0), self.doc_title, fontname=self.fname_bold, fontsize=8.0, color=_COL_NAVY)
        self.page.draw_line((left_m, 34.0), (self.page_w - right_m, 34.0), color=_COL_RULE, width=0.6)
        # 欄間細分隔線
        mid_x = left_m + (self.page_w - left_m - right_m - self.col_gap) / 2.0 + self.col_gap / 2.0
        self.page.draw_line((mid_x, self.margin_top), (mid_x, self.page_h - self.margin_bottom), color=_COL_RULE, width=0.4)
        # 頁碼
        pg_lbl = f"— {self.page_no} —"
        pg_w = self.reg_font.text_length(pg_lbl, fontsize=8.0)
        self.page.insert_text(((self.page_w - pg_w) / 2.0, self.page_h - 22.0), pg_lbl, fontname=self.fname_reg, fontsize=8.0, color=_COL_MUTED)

    def _next_col_or_page(self) -> None:
        if self.col_idx == 0:
            self.col_idx = 1
            self.y = self.margin_top
        else:
            self._new_page()

    def ensure_space(self, height_pt: float) -> None:
        if self.y + height_pt > self.page_h - self.margin_bottom:
            self._next_col_or_page()

    def draw_outer_margin_badge(self, article_no: str) -> None:
        key = f"{self.page_no}:{article_no}"
        if key in self.outer_badge_drawn_for:
            return
        is_odd = (self.page_no % 2 == 1)
        bx = self.page_w - 28.0 if is_odd else 10.0
        chars = _article_vertical_label(article_no)
        bh = max(44.0, len(chars) * 10.0 + 10.0)
        prev_bottom = self.outer_badge_bottom_y.get(self.page_no, self.margin_top - 4.0)
        by = max(self.margin_top, self.y, prev_bottom + 6.0)
        if by + bh > self.page_h - self.margin_bottom:
            return  # 本頁頁邊空間已滿則不再堆疊重疊
        self.outer_badge_drawn_for.add(key)
        self.outer_badge_bottom_y[self.page_no] = by + bh
        rect = self.fitz.Rect(bx, by, bx + 18.0, by + bh)
        self.page.draw_rect(rect, color=_COL_NAVY, fill=_COL_NAVY, width=0.4)
        cy = by + 11.0
        for ch in chars:
            cw = self.bold_font.text_length(ch, fontsize=7.4)
            self.page.insert_text((bx + (18.0 - cw) / 2.0, cy), ch, fontname=self.fname_bold, fontsize=7.4, color=_COL_WHITE)
            cy += 9.8

    def draw_article_box(self, title: str, paragraphs: List[str]) -> None:
        x0, col_w = self._col_rect(self.col_idx)
        pad_x = 6.0
        pad_y = 5.0
        inner_w = col_w - pad_x * 2
        body_lines: List[str] = []
        for p in paragraphs:
            body_lines.extend(_wrap_text(p, self.reg_font, 8.2, inner_w))
        box_h = pad_y * 2 + 14.0 + len(body_lines) * 11.8 + 2.0
        if box_h < (self.page_h - self.margin_top - self.margin_bottom) * 0.85:
            self.ensure_space(box_h + 6.0)
            x0, col_w = self._col_rect(self.col_idx)
        rect = self.fitz.Rect(x0, self.y, x0 + col_w, self.y + box_h)
        self.page.draw_rect(rect, color=_COL_BORDER, fill=_COL_BG_BOX, width=0.8)
        self.page.insert_text((x0 + pad_x, self.y + pad_y + 9.0), title, fontname=self.fname_bold, fontsize=9.2, color=_COL_NAVY)
        cur_y = self.y + pad_y + 22.0
        for ln in body_lines:
            self.page.insert_text((x0 + pad_x, cur_y), ln, fontname=self.fname_reg, fontsize=8.2, color=_COL_TEXT)
            cur_y += 11.8
        self.y = rect.y1 + 5.0

    def draw_section_heading(self, text: str, *, color: Tuple[float, float, float] = _COL_NAVY) -> None:
        self.ensure_space(22.0)
        x0, _col_w = self._col_rect(self.col_idx)
        self.page.insert_text((x0, self.y + 8.5), text, fontname=self.fname_bold, fontsize=7.8, color=color)
        self.y += 12.0

    def draw_text_block(
        self,
        text: str,
        *,
        fontsize: float = 7.2,
        leading: float = 10.2,
        color: Tuple[float, float, float] = _COL_TEXT,
        bold: bool = False,
        indent: float = 0.0,
    ) -> None:
        fobj = self.bold_font if bold else self.reg_font
        fname = self.fname_bold if bold else self.fname_reg
        x0, col_w = self._col_rect(self.col_idx)
        lines = _wrap_text(text, fobj, fontsize, col_w - indent)
        for ln in lines:
            if self.y + leading > self.page_h - self.margin_bottom:
                self._next_col_or_page()
                x0, col_w = self._col_rect(self.col_idx)
            self.page.insert_text((x0 + indent, self.y + fontsize), ln, fontname=fname, fontsize=fontsize, color=color)
            self.y += leading
        self.y += 1.5

    def add_spacer(self, pt: float = 6.0) -> None:
        self.y += pt


def resolve_scope_articles(
    law_name: str,
    article_spec: str,
    *,
    scope_mode: str = "range",
    max_articles: int = 120,
) -> List[str]:
    """支援三種匯出範圍：`range`（自訂條號/區間）、`chapter`（整章/預設大範圍）、`weak_and_notes`（個人弱點＋有筆記急救六法）。"""
    disp_lw = normalize_canonical_law(law_name, for_display=True)
    if scope_mode == "weak_and_notes":
        from engines.feedback_flywheel import get_weak_statutes_from_mastery
        from engines.storage_manager import open_sqlite_ro
        from crawler_reference_judgments import get_statute_issue_db_path

        picked: List[str] = []
        seen = set()
        for iid in get_weak_statutes_from_mastery().keys():
            m = re.match(rf"^{re.escape(disp_lw)}第([0-9]+(?:-[0-9]+)?)條$", str(iid))
            if m and m.group(1) not in seen:
                seen.add(m.group(1))
                picked.append(m.group(1))
        idx_p = get_statute_issue_db_path()
        if idx_p.exists():
            conn = open_sqlite_ro(idx_p, timeout=15.0, use_ssd_mirror=True)
            try:
                for (sj,) in conn.execute(
                    "SELECT statutes_json FROM user_note_chunks WHERE statutes_json LIKE ? LIMIT 400",
                    (f'%"{disp_lw}第%',),
                ).fetchall():
                    for m in re.finditer(rf"{re.escape(disp_lw)}第([0-9]+(?:-[0-9]+)?)條", str(sj or "")):
                        if m.group(1) not in seen:
                            seen.add(m.group(1))
                            picked.append(m.group(1))
                            if len(picked) >= max_articles:
                                break
                    if len(picked) >= max_articles:
                        break
            finally:
                conn.close()
        if picked:
            return sorted(picked, key=lambda x: tuple(int(p) if p.isdigit() else 0 for p in x.split("-")))[:max_articles]
        return parse_article_spec(disp_lw, article_spec or "184-188", max_articles=max_articles)
    if scope_mode == "chapter":
        return parse_article_spec(disp_lw, article_spec or "all", max_articles=max_articles)
    return parse_article_spec(disp_lw, article_spec, max_articles=max_articles)


def export_study_six_codes_pdf_bytes(
    law_name: str,
    article_spec: str,
    *,
    max_articles: int = 120,
    max_issues_per_art: int = 8,
    max_notes_per_art: int = 8,
    max_reps_per_stance: int = 3,
    include_notes: bool = True,
    include_exam_links: bool = True,
    detail_mode: str = "full",
    scope_mode: str = "range",
) -> bytes:
    """
    P47 雙欄紙本排版學習式六法 PDF 匯出（保留 `doc.subset_fonts()` 向量輕量化）：
    - `detail_mode="full"`（預設完整精讀版）：解除筆記 `[:180]`、立法理由 `[:360]`、裁判要旨 `[:110]` 硬截斷，動態多頁流式排版。
    - `detail_mode="compact"`（精簡速查版）：適度精簡供考前衝刺翻閱。
    - `scope_mode`: `"range"`（條號區間）、`"chapter"`（整章/大範圍）、`"weak_and_notes"`（弱點＋筆記急救六法）。
    """
    import pymupdf as fitz

    is_full = (str(detail_mode or "full") != "compact")
    disp_lw = normalize_canonical_law(law_name, for_display=True)
    articles = resolve_scope_articles(disp_lw, article_spec, scope_mode=scope_mode, max_articles=max_articles)
    if not articles:
        raise ValueError(f"找不到符合條件的法條：{law_name} {article_spec}")

    mode_lbl = "完整精讀版" if is_full else "精簡速查版"
    scope_lbl = {"range": "自訂範圍", "chapter": "整章/多條", "weak_and_notes": "弱點＋筆記急救"}[
        scope_mode if scope_mode in ("range", "chapter", "weak_and_notes") else "range"
    ]
    range_lbl = f"第 {articles[0]} 條" if len(articles) == 1 else f"第 {articles[0]}–{articles[-1]} 條（共 {len(articles)} 條）"
    doc_title = f"{disp_lw}　{range_lbl}｜學習式六法（{mode_lbl}）"

    reg_fp, bold_fp = _pick_cjk_fonts()
    doc = fitz.open()
    writer = _DoubleColWriter(doc, reg_fp, bold_fp, doc_title)

    # 首頁標題條
    writer.draw_text_block(f"《{disp_lw}》學習式六法（{mode_lbl}）", fontsize=11.0, leading=15.0, color=_COL_NAVY, bold=True)
    writer.draw_text_block(f"範圍：{range_lbl}（{scope_lbl}）　｜　雙欄紙本印製版（LawExamData P47）", fontsize=7.0, leading=10.5, color=_COL_MUTED)
    writer.add_spacer(4.0)

    for ano in articles:
        bundle = get_statute_detail_bundle(
            disp_lw,
            ano,
            max_issues=max_issues_per_art,
            per_issue_limit=60,
            include_evolution=False,
        )
        meta = _fetch_article_meta(disp_lw, ano)
        art_txt = str(bundle.get("article_text") or "")
        paras = _format_article_paragraphs(art_txt)

        # 灰底框線條文本文 + 外側直排條號 + 個人弱點標記
        w_info = bundle.get("weak_info")
        weak_tag = f"  [弱點 錯{w_info.get('misses', 0)}次]" if w_info else ""
        writer.draw_outer_margin_badge(ano)
        writer.draw_article_box(f"{disp_lw} 第 {ano} 條{weak_tag}", paras)

        # • 相關條文
        rel_arts = meta.get("related_articles") or []
        if rel_arts:
            writer.draw_section_heading("• 相關條文")
            writer.draw_text_block("、".join(rel_arts), fontsize=7.0, leading=9.8, color=_COL_MUTED, indent=4.0)

        # ◆ 修正理由（完整精讀版不截斷！）
        rev_reason = str(meta.get("revision_reason") or "").strip()
        if rev_reason:
            writer.draw_section_heading("◆ 修正理由")
            rr_disp = rev_reason if is_full else rev_reason[:260]
            writer.draw_text_block(rr_disp, fontsize=7.0, leading=9.8, color=_COL_TEXT, indent=4.0)

        # 【評分標準給分點】
        sc_stds = list(bundle.get("scoring_standards") or [])
        if sc_stds:
            writer.draw_section_heading("【評分標準給分點】", color=_COL_ACCENT_WARN)
            for sc_item in sc_stds[: (4 if is_full else 2)]:
                sc_t = str(sc_item.get("topic") or sc_item.get("keyword") or "").strip()
                sc_r = re.sub(r"\s+", " ", str(sc_item.get("rubric_excerpt") or "")).strip()
                sc_r_disp = sc_r if is_full else sc_r[:200]
                writer.draw_text_block(f"▪ {sc_t}：{sc_r_disp}" if sc_t else sc_r_disp, fontsize=6.9, leading=9.6, color=_COL_TEXT, indent=4.0)

        # 【近十年司律必考給分點與扣分雷區】（Track 3 distilled_exam_rubrics）
        distilled_rubrics = list(bundle.get("distilled_rubrics") or [])
        if distilled_rubrics:
            writer.draw_section_heading("【近十年司律必考給分點與扣分雷區】", color=_COL_ACCENT_WARN)
            for rb in distilled_rubrics[: (3 if is_full else 2)]:
                hdr = "｜".join(p for p in (str(rb.get("exam_year_subject") or "").strip(), str(rb.get("topic") or "").strip()) if p)
                if hdr:
                    writer.draw_text_block(f"▸ {hdr}", fontsize=7.0, leading=9.8, color=_COL_NAVY, bold=True, indent=3.0)
                hook = re.sub(r"\s+", " ", str(rb.get("issue_spotting_hook") or "")).strip()
                if hook:
                    hook_d = hook if is_full else hook[:140]
                    writer.draw_text_block(f"開標偵測：{hook_d}", fontsize=6.8, leading=9.5, color=_COL_TEXT, indent=6.0)
                kws = [str(k).strip() for k in (rb.get("must_hit_keywords") or []) if str(k).strip()]
                if kws:
                    writer.draw_text_block(f"必踩關鍵字：{'、'.join(kws[:8])}", fontsize=6.7, leading=9.3, color=_COL_NAVY, indent=6.0)
                pitfalls = [re.sub(r"\s+", " ", str(pf)).strip() for pf in (rb.get("common_pitfalls") or []) if str(pf).strip()]
                for pf in pitfalls[: (3 if is_full else 2)]:
                    pf_d = pf if is_full else pf[:110]
                    writer.draw_text_block(f"✗ 扣分雷區：{pf_d}", fontsize=6.7, leading=9.3, color=_COL_ACCENT_WARN, indent=6.0)

        # 【請求權體系與實務演變時間軸】（Track 5 statute_system_trees）
        sys_tree = bundle.get("system_tree")
        if isinstance(sys_tree, dict) and (sys_tree.get("requirement_tree") or sys_tree.get("evolution_timeline")):
            writer.draw_section_heading("【請求權體系與實務演變時間軸】", color=_COL_NAVY)
            req_tree = sys_tree.get("requirement_tree") if isinstance(sys_tree.get("requirement_tree"), dict) else {}
            prim_nodes = list(req_tree.get("primary_claim_or_rule") or [])
            if prim_nodes:
                prim_txt = "；".join(
                    f"{str(n.get('node') or '').strip()}（{str(n.get('basis') or '').strip()}）" if isinstance(n, dict) else str(n)
                    for n in prim_nodes[: (4 if is_full else 2)]
                    if n
                )
                if prim_txt:
                    writer.draw_text_block(f"要件：{prim_txt}", fontsize=6.8, leading=9.4, color=_COL_TEXT, indent=4.0)
            def_nodes = list(req_tree.get("defenses_and_exceptions") or [])
            if def_nodes:
                def_txt = "；".join(
                    f"{str(n.get('node') or '').strip()}（{str(n.get('basis') or '').strip()}）" if isinstance(n, dict) else str(n)
                    for n in def_nodes[: (3 if is_full else 2)]
                    if n
                )
                if def_txt:
                    writer.draw_text_block(f"抗辯：{def_txt}", fontsize=6.7, leading=9.3, color=_COL_MUTED, indent=4.0)
            cross_links = list(sys_tree.get("cross_code_links") or req_tree.get("cross_code_links") or [])
            if cross_links:
                cl_txt = "、".join(
                    str(c.get("target_statute_key") or "") if isinstance(c, dict) else str(c)
                    for c in cross_links[:6]
                    if c
                )
                if cl_txt:
                    writer.draw_text_block(f"跨法典連動：{cl_txt}", fontsize=6.7, leading=9.2, color=_COL_NAVY, indent=4.0)
            evo_items = list(sys_tree.get("evolution_timeline") or [])
            for ev in evo_items[: (5 if is_full else 3)]:
                if not isinstance(ev, dict):
                    continue
                dt = str(ev.get("date") or "").strip()
                sc = format_short_citation(str(ev.get("case_no") or "")) or str(ev.get("case_no") or "")[:18]
                stg = str(ev.get("stage") or "").strip()
                alert_mark = " ⚠已變更" if ev.get("is_superseded_alert") else ""
                ev_line = f"→ [{dt}] {sc}（{stg}）{alert_mark}"
                ev_col = _COL_ACCENT_WARN if ev.get("is_superseded_alert") else _COL_TEXT
                writer.draw_text_block(ev_line, fontsize=6.6, leading=9.0, color=ev_col, indent=4.0)

        # ▲ 學說爭點與個人筆記（完整精讀版解除 [:180] 硬截斷！）
        issues = bundle.get("issues") or []
        user_notes = (bundle.get("user_notes") or [])[: (max_notes_per_art if is_full else 3)] if include_notes else []
        if issues or user_notes:
            writer.draw_section_heading("▲ 學說爭點與個人筆記")
            for iss in issues[:max_issues_per_art]:
                ititle = str(iss.get("title") or "").strip()
                isum = str(iss.get("summary") or "").strip()
                writer.draw_text_block(f"・{ititle}", fontsize=7.2, leading=10.0, color=_COL_NAVY, bold=True, indent=3.0)
                if isum:
                    writer.draw_text_block(isum if is_full else isum[:150], fontsize=6.9, leading=9.6, color=_COL_TEXT, indent=8.0)
            for nc in user_notes:
                src = str(nc.get("source_file") or "個人筆記")[:34]
                txt_clean = re.sub(r"[\s\ufffd\ue000-\uf8ff]+", " ", str(nc.get("chunk_text") or "")).strip()
                txt_disp = txt_clean if is_full else txt_clean[:180]
                writer.draw_text_block(f"[筆記] {src}：{txt_disp}", fontsize=6.8, leading=9.5, color=_COL_ACCENT_NOTE, indent=4.0)

        # * 實務見解（依立場分群 + 簡稱字號 + 完整精讀版不硬砍 [:110]）
        has_practice = any(bool(iss.get("stance_groups")) for iss in issues)
        refined_list = list(bundle.get("refined_insights") or [])
        if has_practice or refined_list:
            writer.draw_section_heading("* 實務見解")
            for iss in issues[:max_issues_per_art]:
                for sg in (iss.get("stance_groups") or [])[:3]:
                    st_name = str(sg.get("stance") or "主流實務見解")
                    reps = [sg.get("reference_rep"), sg.get("earliest_rep"), sg.get("latest_rep")]
                    seen_c = set()
                    clean_reps = []
                    for rp in reps:
                        if isinstance(rp, dict):
                            ck = str(rp.get("case_id") or "")
                            if ck and ck not in seen_c:
                                seen_c.add(ck)
                                clean_reps.append(rp)
                    if not clean_reps:
                        continue
                    writer.draw_text_block(f"〔{st_name}〕", fontsize=7.0, leading=9.8, color=_COL_NAVY, bold=True, indent=3.0)
                    for rp in clean_reps[:max_reps_per_stance]:
                        short_cit = format_short_citation(str(rp.get("case_id") or ""))
                        stitle = str(rp.get("short_title") or "").strip()
                        sup_r = str(rp.get("superseded_ref") or "").strip()
                        ri = rp.get("refined_insight") if isinstance(rp.get("refined_insight"), dict) else None
                        full_q = str(
                            (ri.get("core_issue_one_liner") if ri else "")
                            or rp.get("llm_summary")
                            or rp.get("holding_quote")
                            or stitle
                            or ""
                        ).strip()
                        qtxt = full_q if is_full else (stitle or full_q[:110])
                        if qtxt and not qtxt.startswith("（") and len(qtxt) <= 44:
                            qtxt = f"（{qtxt}）"
                        badge = "★ " if int(rp.get("is_reference_worthy") or 0) else "· "
                        ri_stance = f"〔{ri.get('stance_cluster_refined')}〕" if (ri and ri.get("stance_cluster_refined")) else ""
                        writer.draw_text_block(f"{badge}{short_cit}{ri_stance}：{qtxt}", fontsize=6.9, leading=9.6, color=_COL_TEXT, indent=7.0)
                        if ri and ri.get("exam_application_template"):
                            tmpl = re.sub(r"\s+", " ", str(ri["exam_application_template"])).strip()
                            writer.draw_text_block(f"↳ 答題模板：{tmpl if is_full else tmpl[:120]}", fontsize=6.6, leading=9.1, color=_COL_NAVY, indent=11.0)
                        if sup_r:
                            writer.draw_text_block(f"⚠ {sup_r}", fontsize=6.6, leading=9.0, color=_COL_ACCENT_WARN, indent=11.0)
            if refined_list:
                writer.draw_text_block("〔精煉實務核心爭點與答題模板〕", fontsize=6.9, leading=9.6, color=_COL_NAVY, bold=True, indent=3.0)
                for ri in refined_list[: (3 if is_full else 2)]:
                    cit = format_short_citation(str(ri.get("case_no") or ri.get("jid") or ""))
                    st_lbl = str(ri.get("stance_cluster_refined") or "").strip()
                    one_liner = re.sub(r"\s+", " ", str(ri.get("core_issue_one_liner") or "")).strip()
                    ol_d = one_liner if is_full else one_liner[:110]
                    writer.draw_text_block(f"✦ {cit}〔{st_lbl}〕：{ol_d}", fontsize=6.8, leading=9.4, color=_COL_TEXT, indent=6.0)
                    tmpl = re.sub(r"\s+", " ", str(ri.get("exam_application_template") or "")).strip()
                    if tmpl:
                        writer.draw_text_block(f"↳ 模板：{tmpl if is_full else tmpl[:120]}", fontsize=6.6, leading=9.0, color=_COL_MUTED, indent=10.0)

        # 【參考資料】
        refs: List[str] = []
        if include_exam_links:
            for ex in (bundle.get("exam_links") or [])[:6]:
                refs.append(f"歷屆：{ex.get('exam_year') or ''}{ex.get('subject') or ''}#{ex.get('question_no') or ''}")
        for nc in user_notes[:4]:
            refs.append(f"筆記：{str(nc.get('source_file') or '')[:28]}")
        if refs:
            writer.draw_section_heading("【參考資料】", color=_COL_MUTED)
            writer.draw_text_block("；".join(refs), fontsize=6.6, leading=9.0, color=_COL_MUTED, indent=4.0)

        writer.add_spacer(10.0)

    # 嵌入字型子集化（將 23 MB 壓縮至 ~150 KB，同時保留完整清晰向量文字！）
    try:
        doc.subset_fonts()
    except Exception as _sf_exc:
        logger.debug("subset_fonts skipped: %s", _sf_exc)
    pdf_bytes = doc.tobytes(deflate=True, garbage=4)
    doc.close()
    return pdf_bytes


def export_study_six_codes_pdf_file(
    law_name: str,
    article_spec: str,
    out_path: Path,
    **kwargs: Any,
) -> Path:
    pdf_bytes = export_study_six_codes_pdf_bytes(law_name, article_spec, **kwargs)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(pdf_bytes)
    return out
