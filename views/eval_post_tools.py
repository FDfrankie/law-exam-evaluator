# -*- coding: utf-8 -*-
"""
views/eval_post_tools.py
========================
試卷批改後實戰體檢與閉環補洞工具（直接內嵌於 Mode 1 試卷批改結果頁，零新增頂層功能）：
  B. 二試手寫「字數／篇幅配比」實戰體檢 (analyze_handwriting_pacing)
  C. 漏寫爭點一鍵存入考前爭點本 & 一鍵匯出 Anki (.apkg) (render_missed_issues_to_study_bar)
"""

import hashlib
import re
from typing import Any, Dict, List


_SUBQ_SPLIT_RE = re.compile(
    r"(?:^|\n)\s*(?:第[一二三四五六七八九十\d]+題|[一二三四五六七八九十]+、|[\(（][一二三四五六七八九十\d]+[\)）])"
)


def analyze_handwriting_pacing(
    transcription: str,
    allocated_mins: int = 90,
    chars_per_min: int = 27,
) -> Dict[str, Any]:
    """
    分析二試手寫謄錄稿之有效字數、預估手寫耗時與各小題篇幅均衡度（Feature B）。
    司律二試手寫均速約 25–30 字/分鐘，預設採 27 字/分鐘。
    """
    text = str(transcription or "").strip()
    effective_chars = len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", text))
    safe_cpm = max(15, int(chars_per_min or 27))
    safe_alloc = max(15, int(allocated_mins or 90))
    est_writing_mins = round(effective_chars / safe_cpm, 1) if effective_chars else 0.0

    # 切分各大題／小題段落計算篇幅占比
    matches = list(_SUBQ_SPLIT_RE.finditer(text))
    sections: List[Dict[str, Any]] = []
    if len(matches) >= 2:
        for i, m in enumerate(matches):
            start = m.start()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            seg = text[start:end].strip()
            lbl = m.group(0).strip()
            seg_chars = len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", seg))
            if seg_chars > 0:
                sections.append({"label": lbl, "chars": seg_chars})

    imbalance_warning = ""
    if len(sections) >= 2:
        counts = [s["chars"] for s in sections]
        min_c, max_c = min(counts), max(counts)
        if min_c > 0 and (max_c / min_c) >= 2.2:
            imbalance_warning = (
                f"⚠️ **篇幅頭重腳輕預警**：最長段落（{max_c} 字）為最短段落（{min_c} 字）的 "
                f"**{max_c / min_c:.1f} 倍**，考場上請注意依配分比例分配各小題字數。"
            )

    if effective_chars == 0:
        pacing_verdict = "無有效作答文字可供評估。"
    elif est_writing_mins > safe_alloc * 0.85:
        pacing_verdict = f"⚠️ 預估純手寫即需 {est_writing_mins} 分鐘（超過 {safe_alloc} 分鐘考場寫作安全線），建議精簡大前提抄寫、直切爭點開標。"
    elif effective_chars < safe_alloc * 12:
        pacing_verdict = f"💡 篇幅偏精簡（{effective_chars} 字），建議補強「小前提事實涵攝」與肯否兩說論據以拉高分數。"
    else:
        pacing_verdict = f"✅ 字數與考場手寫時間（約 {est_writing_mins} 分 / {safe_alloc} 分）配比均衡。"

    return {
        "effective_chars": effective_chars,
        "est_writing_mins": est_writing_mins,
        "allocated_mins": safe_alloc,
        "sections": sections,
        "imbalance_warning": imbalance_warning,
        "pacing_verdict": pacing_verdict,
    }


def build_missed_issues_anki_cards(
    eval_result: Dict[str, Any],
    question_text: str = "",
) -> List[Dict[str, Any]]:
    """將評分報告中之 missed_issues 與 suggested_revision 轉為標準 Anki 閃卡結構（Feature C）。"""
    missed = [str(x).strip() for x in (eval_result.get("missed_issues") or []) if str(x).strip()]
    rev = str(eval_result.get("suggested_revision") or "").strip()
    q_preview = str(question_text or "").strip()[:120]
    cards: List[Dict[str, Any]] = []
    for idx, issue in enumerate(missed, 1):
        front = f"【二試漏寫爭點 #{idx}】{issue}"
        if q_preview:
            front += f"\n（題幹摘要：{q_preview}…）"
        back = f"【閱卷建議與涵攝範本】\n{rev[:900]}" if rev else f"請回顧本爭點之法條依據、通說與實務見解：{issue}"
        cards.append({
            "front": front,
            "back": back,
            "tags": ["二試漏寫爭點", "試卷批改補洞"],
        })
    return cards


def render_eval_post_tools_panel(
    eval_result: Dict[str, Any],
    question_text: str = "",
    is_dev: bool = False,
    allocated_mins: int = 90,
) -> None:
    """於 Mode 1 批改結果頁渲染：手寫字數配速體檢 + 漏寫爭點一鍵入爭點本／匯出 Anki。"""
    import streamlit as st

    transcription = str(eval_result.get("transcription") or "")
    if transcription.strip():
        pacing = analyze_handwriting_pacing(transcription, allocated_mins=allocated_mins)
        with st.expander(
            f"📏 二試手寫篇幅與考場時間體檢（有效字數 {pacing['effective_chars']:,} 字｜預估手寫 {pacing['est_writing_mins']} 分）",
            expanded=False,
        ):
            c1, c2, c3 = st.columns(3)
            c1.metric("有效作答字數", f"{pacing['effective_chars']:,} 字")
            c2.metric("預估手寫耗時 (27字/分)", f"{pacing['est_writing_mins']} 分鐘")
            c3.metric("偵測小題段落數", f"{len(pacing['sections'])} 段")
            st.info(pacing["pacing_verdict"])
            if pacing["imbalance_warning"]:
                st.warning(pacing["imbalance_warning"])
            if pacing["sections"]:
                st.caption("各段落字數分布：" + " ｜ ".join(f"{s['label']} {s['chars']}字" for s in pacing["sections"][:8]))

    missed = [str(x).strip() for x in (eval_result.get("missed_issues") or []) if str(x).strip()]
    if missed:
        b1, b2 = st.columns(2)
        with b1:
            if st.button(
                f"⭐ 將 {len(missed)} 項漏寫爭點一鍵存入考前爭點本",
                key="btn_save_missed_issues_bm",
                width="stretch",
            ):
                from views.bookmarks_helper import add_bookmark

                rev = str(eval_result.get("suggested_revision") or "")
                for issue in missed:
                    item_id = f"missed_{hashlib.sha1(issue.encode('utf-8')).hexdigest()[:12]}"
                    add_bookmark(
                        item_id=item_id,
                        category="二試漏寫爭點",
                        title=issue,
                        content=f"【題幹摘要】{str(question_text or '')[:200]}\n\n【閱卷改寫示範】\n{rev[:1200]}",
                        is_dev=is_dev,
                    )
                st.success(f"✅ 已將 {len(missed)} 項漏寫爭點加入考前爭點本！")
        with b2:
            try:
                from views.anki_exporter import build_anki_apkg

                cards = build_missed_issues_anki_cards(eval_result, question_text=question_text)
                apkg_data = build_anki_apkg(cards, deck_name="司律二試漏寫爭點補洞")
                st.download_button(
                    "🃏 漏寫爭點一鍵匯出 Anki (.apkg)",
                    data=apkg_data,
                    file_name="missed_issues_flashcards.apkg",
                    mime="application/octet-stream",
                    key="dl_missed_issues_anki",
                    width="stretch",
                )
            except Exception as exc:
                st.caption(f"⚠️ Anki 匯出暫時不可用：{exc}")
