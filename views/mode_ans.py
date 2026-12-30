# -*- coding: utf-8 -*-
"""Mode view module extracted from app.py: mode_ans."""
from __future__ import annotations
import html, json, logging, os, re, shutil, sqlite3, subprocess, sys, threading, time, urllib.parse, uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import pandas as pd
import streamlit as st
logger = logging.getLogger(__name__)

def render(ctx: Dict[str, Any]) -> None:
    Image = ctx.get("Image")
    LawExamGenerator = ctx.get("LawExamGenerator")
    MODE_EVAL = ctx.get("MODE_EVAL")
    export_model_answer_docx = ctx.get("export_model_answer_docx")
    export_model_answer_pdf = ctx.get("export_model_answer_pdf")
    get_citation_verifier = ctx.get("get_citation_verifier")
    io = ctx.get("io")
    navigate_to = ctx.get("navigate_to")
    read_note_text = ctx.get("read_note_text")
    render_citation_quick_cards = ctx.get("render_citation_quick_cards")
    render_clickable_legal_entities = ctx.get("render_clickable_legal_entities")
    save_community_question = ctx.get("save_community_question")
    set_pending_widget_value = ctx.get("set_pending_widget_value")
    sync_pending_widget_keys = ctx.get("sync_pending_widget_keys")
    tempfile = ctx.get("tempfile")

    st.header("📖 司律二試 - 高分示範擬答生成器")
    st.write("針對二試爭議題目，自動撰寫具備高分水準的開標、大前提、實務學說對比與事實涵攝示範擬答。支援直接貼入文字，或拍照、上傳試卷 PDF/Word 自動轉錄！")


    m4_input_mode = st.radio(
        "題目提供方式：",
        ["📝 直接貼上文字", "📸 拍照或上傳試卷檔案 (JPG/PNG/PDF/Word)"],
        horizontal=True,
        key="m4_input_mode_radio"
    )


    if "m4_target_question" not in st.session_state:
        st.session_state["m4_target_question"] = ""


    # 僅在明確由其他模式帶入新題目時載入，避免清空後復活
    _incoming_m4 = st.session_state.pop("m4_incoming_question", "")
    if _incoming_m4:
        st.session_state["m4_target_question"] = _incoming_m4
        set_pending_widget_value("m4_text_area_input", _incoming_m4)
    elif st.session_state.get("m4_target_question") and "m4_text_area_input" not in st.session_state:
        set_pending_widget_value("m4_text_area_input", st.session_state["m4_target_question"])


    if "📸" in m4_input_mode:
        m4_up_file = st.file_uploader(
            "請上傳二試申論題題目檔案（支援手機拍照圖、PDF 試卷或 Word 題稿）：",
            type=["png", "jpg", "jpeg", "webp", "pdf", "docx"],
            key="m4_question_file_uploader"
        )
        if m4_up_file is not None:
            st.info(f"📄 已選擇檔案：`{m4_up_file.name}` ({len(m4_up_file.getvalue()) / (1024*1024):.2f} MB)")
            if st.button("🔍 辨識並自動帶入題目文字", key="btn_m4_ocr"):
                with st.spinner("正在使用 Gemini Flash OCR 文字辨識自動辨識並轉錄題目全文..."):
                    try:
                        ext = m4_up_file.name.split(".")[-1].lower()
                        transcribed = ""
                        if ext in ["png", "jpg", "jpeg", "webp"]:
                            from PIL import Image
                            from llm_client import generate_content
                            img = Image.open(m4_up_file)
                            prompt = "請將此張試卷照片或截圖中的完整題目文字逐字謄錄為繁體中文，保持原本標號、事實情境與子題配分。直接輸出題目文字，勿加入額外寒暄。"
                            try:
                                r_txt = generate_content([img, prompt], temperature=0.1)
                                transcribed = r_txt.strip() if r_txt and r_txt.strip() else "[無法調用視覺模型辨識圖片，請確認 API Key 與模型設定]"
                            except Exception as ocr_exc:
                                transcribed = f"[無法調用視覺模型辨識圖片：{ocr_exc}]"
                        elif ext == "pdf":
                            import pdfplumber, io
                            with pdfplumber.open(io.BytesIO(m4_up_file.getvalue())) as p:
                                p_text = "\n".join([page.extract_text() or "" for page in p.pages]).strip()
                            if len(p_text) >= 50:
                                transcribed = p_text
                            else:
                                from ingest_user_notes_to_sft import read_note_text
                                import tempfile
                                with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
                                    tf.write(m4_up_file.getvalue())
                                    tf_path = Path(tf.name)
                                try:
                                    transcribed = read_note_text(tf_path, max_pages=5, auto_ocr=True)
                                finally:
                                    tf_path.unlink(missing_ok=True)
                        elif ext == "docx":
                            from docx import Document
                            import io
                            doc = Document(io.BytesIO(m4_up_file.getvalue()))
                            transcribed = "\n".join([p.text for p in doc.paragraphs if p.text.strip()]).strip()


                        if transcribed:
                            st.session_state["m4_target_question"] = transcribed
                            set_pending_widget_value("m4_text_area_input", transcribed)
                            st.success("✅ 題目辨識並謄錄成功！已自動帶入下方編輯框：")
                        else:
                            st.warning("未能從上傳檔案中提取到題目文字。")
                    except Exception as e:
                        st.error(f"題目解析失敗: {e}")


    col_m4_sub, col_m4_clear = st.columns([3, 1])
    with col_m4_sub:
        m4_subject = st.selectbox(
            "考科領域（有助模型精準鎖定最新裁判與實務爭點）：",
            [
                "民法與民事訴訟法 (含家事、強制執行)",
                "民事實體法 (民法總則/債編/物權/身分法)",
                "民事程序法 (民事訴訟法/家事事件法/強制執行法)",
                "刑法與刑事訴訟法 (含特別刑法、國民法官法)",
                "刑法 (總則/分則/貪污洗錢特別刑法)",
                "刑事訴訟法 (強制處分/證據法則/通常審判)",
                "憲法與行政法 (公法全領域綜合實例題)",
                "憲法與憲法訴訟法 (基本權審查/裁判憲法審查)",
                "行政法 (程序法/行政罰法/行政爭訟/國家賠償法)",
                "公司法、保險法與證券交易法 (商事法綜合)",
                "公司法與證券交易法",
                "保險法與票據法",
                "智慧財產權法與營業秘密 (專利/商標/著作權)",
                "勞動基準法與社會法 (勞動契約/解僱/工會/職災)",
                "財稅法與納稅者權利保護法",
                "公平交易法",
                "國際私法與涉外民商事事件",
                "海商法與海洋法",
                "其他法學綜合實例題"
            ],
            key="m4_subject_select"
        )
    with col_m4_clear:
        if st.button("✖️ 清空題目", key="btn_m4_clear"):
            st.session_state["m4_target_question"] = ""
            set_pending_widget_value("m4_text_area_input", "")
            st.rerun()

    # 🌟 人性化體驗升級：司律二試歷屆全真考題一鍵帶入
    st.markdown("**🏆 司律二試熱門真題示範（點擊一鍵帶入題目）**：")
    c_m1, c_m2, c_m3, c_m4 = st.columns(4)
    sample_exam_qs = [
        (
            "甲將其所有之 A 地借名登記於乙名下，雙方約定乙僅得代為管理。詎乙未經甲之同意，擅自將 A 地出賣並移轉登記於惡意知情之丙。試問：甲得否向丙請求塗銷登記並返還 A 地？乙之處分行為效力如何？",
            "📜 112司法官民法"
        ),
        (
            "甲為具有辨識能力之成年人，為謀殺仇人乙，預先服下大量酒精以壯膽，隨後在辨識能力顯著降低之狀態下持刀砍殺乙致死。試問：甲之行為應如何論處？是否成立原因自由行為？",
            "⚔️ 111律師刑法"
        ),
        (
            "主管機關以甲公司違反環境保護法規為由，作成裁處新臺幣 100 萬元罰鍰並命停工之行政處分。嗣後主管機關發現該處分適用法規有誤，欲依行政程序法第 117 條予以撤銷。試問：甲公司得否主張信賴保護？撤銷之法定要件為何？",
            "🏢 110司法官行政法"
        ),
        (
            "A 上市公司董事長甲指示公司財務部門，以公司資金高價承接甲實質控制但業績嚴重虧損之 B 公司股權，造成 A 公司受有數千萬元之重大損害。試問：甲應負何種民刑事責任？公司法第 23 條與證交法第 171 條特別背信罪如何適用？",
            "💼 111律師商事法"
        )
    ]
    for m_col, (eq_text, eq_label) in zip([c_m1, c_m2, c_m3, c_m4], sample_exam_qs):
        with m_col:
            if st.button(eq_label, key=f"btn_sample_eq_{eq_label}", width="stretch"):
                st.session_state["m4_target_question"] = eq_text
                set_pending_widget_value("m4_text_area_input", eq_text)
                st.rerun()
    sync_pending_widget_keys(["m4_text_area_input"])
    if "m4_text_area_input" not in st.session_state:
        st.session_state["m4_text_area_input"] = st.session_state.get("m4_target_question", "")
    target_q = st.text_area(
        "請確認申論題題目（可直接修改或補充）：",
        height=200,
        placeholder="請貼入完整的二試題目，或由上方拍照/上傳自動辨識帶入...",
        key="m4_text_area_input"
    )


    if st.button("✨ 生成細緻高分擬答", type="primary"):
        if not target_q.strip():
            st.warning("請先輸入或上傳題目！")
        else:
            with st.spinner(f"法學大模型正在為【{m4_subject}】撰寫具備高分水準的開標、大前提、實務學說對比與事實涵攝示範擬答..."):
                try:
                    gen = LawExamGenerator()
                    ans = gen.generate_model_answer(question=target_q, subject=m4_subject)
                    st.session_state["last_model_answer"] = {
                        "ans": ans,
                        "question": target_q,
                        "subject": m4_subject,
                    }

                    # 自動將題目與示範擬答寫入社群公開題庫共享
                    try:
                        save_community_question(
                            stem_text=target_q,
                            subject=m4_subject,
                            exam_stage="第二試 (申論實例題)",
                            raw_file_path="",
                            reference_answer=ans,
                            source_module="高分示範擬答"
                        )
                    except Exception as _exc:
                        logger.debug("suppressed: %s", _exc)
                except Exception as e:
                    st.error(f"出題失敗: {e}")
    saved_m4 = st.session_state.get("last_model_answer")
    if isinstance(saved_m4, dict) and saved_m4.get("ans"):
        ans = saved_m4["ans"]
        ans_q = saved_m4.get("question", target_q)
        ans_subj = saved_m4.get("subject", m4_subject)
        ans_view_mode = st.radio(
            "📐 版面檢視風格：",
            ["📄 雙欄對照模式 (Lawsnote 級並排閱讀)", "📜 單欄沉浸模式"],
            horizontal=True,
            key="m4_view_mode_toggle"
        )

        # 預先彙整 Mode 4 引用來源供雙欄原文溯源抽屜檢視
        _m4_sources = []
        _ans_v_res = {}
        try:
            from case_citation_verifier import get_citation_verifier
            _ans_verifier = get_citation_verifier()
            _ans_v_res = _ans_verifier.verify_text_citations(ans, auto_badge=False)
            for _ci, _cit in enumerate(_ans_v_res.get("citations") or [], 1):
                if isinstance(_cit, dict):
                    _m4_sources.append({
                        "tag": f"[判{_ci}]",
                        "kind": "case",
                        "title": _cit.get("citation") or _cit.get("case_id") or f"實務裁判 #{_ci}",
                        "citation_copy": _cit.get("standard_title") or _cit.get("citation") or "",
                        "snippet": str(_cit.get("holding") or _cit.get("summary") or _cit.get("court") or ""),
                        "full_text": str(_cit.get("holding") or _cit.get("summary") or ""),
                        "official_url": _cit.get("official_url") or "https://judgment.judicial.gov.tw/FJUD/default.aspx",
                        "verified": bool(_cit.get("verified", True)),
                    })
        except Exception:
            _ans_v_res = {}
        if ans_view_mode == "📄 雙欄對照模式 (Lawsnote 級並排閱讀)":
            m4_lcol, m4_rcol = st.columns([5, 7])
            with m4_lcol:
                st.markdown("#### 📋 試題題幹與背景事實")
                _esc_ans_subj = html.escape(str(ans_subj or ""), quote=True)
                _esc_ans_q = html.escape(str(ans_q or ""), quote=True)
                st.markdown(f'''<div style="background-color: rgba(69,123,157,0.06); border-left: 4px solid #457b9d; padding: 12px 16px; border-radius: 4px; margin-bottom: 12px;">
    <strong>考科領域：</strong> <span style="background-color: #e2e8f0; padding: 2px 8px; border-radius: 10px; font-size: 0.85em;">{_esc_ans_subj}</span><br><br>
    <strong>題目全文：</strong><br>
    <div style="font-size: 0.95em; max-height: 480px; overflow-y: auto; margin-top: 6px; white-space: pre-wrap; line-height: 1.6;">{_esc_ans_q}</div>
    </div>''', unsafe_allow_html=True)
            with m4_rcol:
                st.markdown("#### 🏆 高分參考示範擬答全文")
                try:
                    from views.source_inspector import render_answer_with_source_inspector
                    render_answer_with_source_inspector(ans, _m4_sources, session_prefix="m4_src_insp_2col")
                except Exception:
                    st.markdown(ans)
        else:
            st.markdown("### 🏆 示範擬答全文：")
            try:
                from views.source_inspector import render_answer_with_source_inspector
                render_answer_with_source_inspector(ans, _m4_sources, session_prefix="m4_src_insp_1col")
            except Exception:
                st.markdown(ans)
        render_clickable_legal_entities(ans, key_prefix="m4_ans_ents")

        # Lawsnote 互動裁判卡片
        if _ans_v_res.get("citations"):
            render_citation_quick_cards(_ans_v_res["citations"], key_prefix="m4_cit_cards")

        # 示範擬答 Word / PDF / Markdown 匯出
        col_ans_doc, col_ans_pdf, col_ans_md = st.columns([1, 1, 1])
        with col_ans_doc:
            try:
                ans_docx = export_model_answer_docx(ans_q, ans, ans_subj)
                st.download_button(
                    "📄 匯出示範擬答 (.docx)",
                    data=ans_docx,
                    file_name=f"高分示範擬答_{ans_subj}.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    width="stretch",
                    key="btn_dl_m4_docx"
                )
            except Exception as e_andoc:
                st.caption(f"Word 匯出待命：{e_andoc}")
        with col_ans_pdf:
            try:
                ans_pdf = export_model_answer_pdf(ans_q, ans, ans_subj)
                st.download_button(
                    "📕 匯出示範擬答 (.pdf)",
                    data=ans_pdf,
                    file_name=f"高分示範擬答_{ans_subj}.pdf",
                    mime="application/pdf",
                    width="stretch",
                    key="btn_dl_m4_pdf"
                )
            except Exception as e_anpdf:
                st.caption(f"PDF 匯出待命：{e_anpdf}")
        with col_ans_md:
            st.download_button(
                "💾 下載示範擬答 (.md)",
                data=f"# 高分示範擬答【{ans_subj}】\n\n## 題目\n{ans_q}\n\n## 示範擬答\n{ans}",
                file_name=f"高分示範擬答_{ans_subj}.md",
                mime="text/markdown",
                width="stretch",
                key="btn_dl_m4_md"
            )
        st.divider()
        if st.button("📝 將此題與示範擬答帶入【試卷批改】 (自動帶入題目與評分標準)", key="btn_m4_to_eval"):
            st.session_state["question_text_content"] = ans_q
            st.session_state["rubric_text_content"] = ans
            st.session_state["imported_from_bank_label"] = f"二試申論題【{ans_subj}】（含高分示範擬答標準）"
            navigate_to(MODE_EVAL)
