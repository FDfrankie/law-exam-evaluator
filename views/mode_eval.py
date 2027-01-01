# -*- coding: utf-8 -*-
"""Mode view module extracted from app.py: mode_eval."""
from __future__ import annotations
import html, json, logging, os, re, shutil, sqlite3, subprocess, sys, threading, time, urllib.parse, uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import pandas as pd
import streamlit as st
logger = logging.getLogger(__name__)

_EVAL_STATUTE_RE = re.compile(
    r"(中華民國憲法增修條文|中華民國憲法|憲法訴訟法|憲法|民法|刑法|民事訴訟法|刑事訴訟法|"
    r"行政程序法|行政訴訟法|訴願法|行政執行法|行政罰法|國家賠償法|公司法|證券交易法|"
    r"保險法|票據法|強制執行法|土地法|消費者保護法|勞動基準法|著作權法|商標法|專利法|"
    r"涉外民事法律適用法)"
    r"\s*第?\s*([\d一二三四五六七八九十百千]+(?:\s*(?:之|-)\s*[\d一二三四五六七八九十百千]+)?)\s*條"
)


def _detect_statute_pairs(text: str, limit: int = 6) -> List[tuple]:
    """從題目與考生作答文字中偵測實存法條 `(canonical, law_name, article_no)`。"""
    src = str(text or "").strip()
    if not src:
        return []
    pairs: List[tuple] = []
    seen = set()
    try:
        from engines.statute_registry import extract_grounded_statutes, normalize_article_no, normalize_canonical_law
        for canon in extract_grounded_statutes(src, limit=limit, for_display=True):
            if "第" in canon and canon.endswith("條"):
                lw, rest = canon.split("第", 1)
                ano = normalize_article_no(rest[:-1])
                dlw = normalize_canonical_law(lw, for_display=True)
                key = (dlw, ano)
                if dlw and ano and key not in seen:
                    seen.add(key)
                    pairs.append((f"{dlw}第{ano}條", dlw, ano))
    except Exception as exc:
        logger.debug("extract_grounded_statutes fallback: %s", exc)
    if not pairs:
        try:
            from engines.statute_registry import normalize_article_no, normalize_canonical_law
        except Exception:
            normalize_article_no = lambda s: str(s).replace("之", "-").strip()
            normalize_canonical_law = lambda s, for_display=True: str(s).strip()
        for m in _EVAL_STATUTE_RE.finditer(src):
            dlw = normalize_canonical_law(m.group(1), for_display=True)
            ano = normalize_article_no(m.group(2))
            key = (dlw, ano)
            if dlw and ano and key not in seen:
                seen.add(key)
                pairs.append((f"{dlw}第{ano}條", dlw, ano))
            if len(pairs) >= limit:
                break
    return pairs[:limit]


@st.cache_data(ttl=300, show_spinner=False)
def _cached_distilled_rubrics_eval(_lw: str, _an: str, _lim: int = 3):
    from engines.query_service import get_distilled_rubrics_for_statute
    return get_distilled_rubrics_for_statute(_lw, _an, limit=_lim)


def _norm_eval_txt(s: str) -> str:
    return re.sub(r"[\s，。、；：「」『』（）()【】\[\],.;:!?！？\-_]+", "", str(s or "")).lower()


def _pitfall_triggered(norm_student: str, pitfall_text: str) -> bool:
    """檢查學生作答是否觸及常見扣分雷區（比對引號內誤區關鍵詞，避免泛詞誤報）。"""
    if not norm_student or not pitfall_text:
        return False
    quoted = re.findall(r"[「『]([^」』]{2,14})[」』]", pitfall_text)
    if quoted:
        return any(_norm_eval_txt(q) and _norm_eval_txt(q) in norm_student for q in quoted)
    return False


def _evaluate_rubric_checklist(question_text: str, student_text: str) -> Dict[str, Any]:
    """依據題幹與作答偵測法條，比對 Track 3 `distilled_exam_rubrics` 產出紅筆逐點給分表。"""
    combined = f"{question_text or ''}\n{student_text or ''}"
    statutes = _detect_statute_pairs(combined, limit=5)
    norm_stu = _norm_eval_txt(student_text)
    entries: List[Dict[str, Any]] = []
    seen_rid = set()
    kw_hits = 0
    kw_total = 0
    pitfall_alerts = 0
    missed_issues: List[Dict[str, Any]] = []

    for canon, lw, ano in statutes:
        try:
            rbs = _cached_distilled_rubrics_eval(lw, ano, 2)
        except Exception as exc:
            logger.debug("distilled rubrics eval lookup skipped: %s", exc)
            rbs = []
        for rb in rbs:
            rid = str(rb.get("rubric_id") or "")
            if rid and rid in seen_rid:
                continue
            if rid:
                seen_rid.add(rid)
            kws = [str(k).strip() for k in (rb.get("must_hit_keywords") or []) if str(k).strip()]
            kw_rows = []
            missed_kws = []
            for k in kws[:10]:
                hit = bool(norm_stu and _norm_eval_txt(k) in norm_stu)
                kw_total += 1
                if hit:
                    kw_hits += 1
                else:
                    missed_kws.append(k)
                kw_rows.append({"keyword": k, "hit": hit})
            pitfalls = [str(pf).strip() for pf in (rb.get("common_pitfalls") or []) if str(pf).strip()]
            pf_rows = []
            for pf in pitfalls[:5]:
                triggered = _pitfall_triggered(norm_stu, pf)
                if triggered:
                    pitfall_alerts += 1
                pf_rows.append({"pitfall": pf, "triggered": triggered})
            entries.append({
                "statute": canon,
                "rubric_id": rid,
                "title": str(rb.get("exam_year_subject") or rb.get("topic") or canon),
                "issue_spotting_hook": str(rb.get("issue_spotting_hook") or ""),
                "keywords": kw_rows,
                "pitfalls": pf_rows,
                "source_backend": str(rb.get("source_backend") or ""),
            })
            if missed_kws:
                missed_issues.append({
                    "issue_id": f"rubric::{canon}::{rid or ano}",
                    "subject": str(rb.get("subject") or rb.get("domain") or "綜合"),
                    "title": f"{canon}｜漏寫：{'、'.join(missed_kws[:4])}",
                })
    return {
        "statutes": [s[0] for s in statutes],
        "entries": entries,
        "kw_hits": kw_hits,
        "kw_total": kw_total,
        "pitfall_alerts": pitfall_alerts,
        "missed_issues": missed_issues,
    }


def _record_missed_rubric_mastery(checklist: Dict[str, Any]) -> int:
    """僅於使用者主動送出評閱時寫入 `issue_mastery`（timeout=15, journal_mode=DELETE, 零 sidecar）。"""
    missed = list(checklist.get("missed_issues") or [])
    if not missed:
        return 0
    conn = None
    recorded = 0
    try:
        from crawler_reference_judgments import get_statute_issue_db_path
        from engines.storage_manager import open_sqlite_rw
        db_p = Path(get_statute_issue_db_path())
        if not db_p.exists():
            return 0
        now_ts = int(time.time())
        conn = open_sqlite_rw(db_p, timeout=15.0, force_delete_journal=True)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS issue_mastery (
                issue_id TEXT PRIMARY KEY,
                subject TEXT,
                title TEXT,
                reps INTEGER DEFAULT 0,
                interval_days REAL DEFAULT 1.0,
                ease_factor REAL DEFAULT 2.5,
                hits INTEGER DEFAULT 0,
                misses INTEGER DEFAULT 0,
                last_review_ts INTEGER,
                next_review_ts INTEGER
            )
            """
        )
        for item in missed[:6]:
            iid = str(item.get("issue_id") or "").strip()
            if not iid:
                continue
            subj = str(item.get("subject") or "綜合")[:40]
            title = str(item.get("title") or iid)[:120]
            row = conn.execute(
                "SELECT ease_factor, hits, misses FROM issue_mastery WHERE issue_id = ?",
                (iid,),
            ).fetchone()
            if row:
                ef = max(1.3, round(float(row[0] or 2.5) - 0.14, 3))
                hits = int(row[1] or 0)
                misses = int(row[2] or 0) + 1
            else:
                ef = 2.36
                hits = 0
                misses = 1
            next_ts = now_ts + 86400
            conn.execute(
                """
                INSERT INTO issue_mastery (issue_id, subject, title, reps, interval_days, ease_factor, hits, misses, last_review_ts, next_review_ts)
                VALUES (?, ?, ?, 0, 1.0, ?, ?, ?, ?, ?)
                ON CONFLICT(issue_id) DO UPDATE SET
                    subject=excluded.subject, title=excluded.title,
                    reps=0, interval_days=1.0, ease_factor=excluded.ease_factor,
                    misses=excluded.misses, last_review_ts=excluded.last_review_ts,
                    next_review_ts=excluded.next_review_ts
                """,
                (iid, subj, title, ef, hits, misses, now_ts, next_ts),
            )
            recorded += 1
        conn.commit()
    except Exception as exc:
        logger.debug("record missed rubric mastery skipped: %s", exc)
    finally:
        if conn is not None:
            conn.close()
    return recorded


def _render_red_pen_rubric_table(checklist: Dict[str, Any]) -> None:
    """渲染「閱卷委員紅筆逐點給分表」（零巢狀 expander，純 read-only 顯示）。"""
    statutes = list(checklist.get("statutes") or [])
    entries = list(checklist.get("entries") or [])
    with st.container(border=True):
        st.markdown("#### 🖊️ 閱卷委員紅筆逐點給分表（自動偵測法條 × Track 3 必考給分標準）")
        if statutes:
            st.caption("偵測到之相關法條：" + "、".join(f"`{s}`" for s in statutes))
        if not entries:
            st.caption("目前題目／作答所涉及法條尚無對應 `distilled_exam_rubrics` 結構化評分表（待離線 Track 3 入庫後自動顯示）。")
            return
        kw_hits = int(checklist.get("kw_hits") or 0)
        kw_total = int(checklist.get("kw_total") or 0)
        pf_alerts = int(checklist.get("pitfall_alerts") or 0)
        pct = f"{(kw_hits * 100.0 / kw_total):.0f}%" if kw_total else "—"
        c1, c2, c3 = st.columns(3)
        c1.metric("必踩關鍵字命中率", f"{kw_hits}/{kw_total} ({pct})")
        c2.metric("扣分雷區觸發", f"{pf_alerts} 項")
        c3.metric("比對評分組數", f"{len(entries)} 組")
        for ei, ent in enumerate(entries):
            st.markdown(f"**{ei + 1}. 【{ent['statute']}】{ent['title']}**")
            if ent.get("issue_spotting_hook"):
                st.info(f"🪝 **審題觸發線索：** {ent['issue_spotting_hook']}")
            if ent.get("keywords"):
                kw_df = pd.DataFrame([
                    {"判定": ("✅ 命中" if r["hit"] else "❌ 遺漏"), "必踩給分關鍵字": r["keyword"]}
                    for r in ent["keywords"]
                ])
                st.dataframe(kw_df, width="stretch", hide_index=True)
            if ent.get("pitfalls"):
                pf_df = pd.DataFrame([
                    {"警示": ("⚠️ 踩雷警示" if r["triggered"] else "🟢 未觸發"), "常見扣分雷區": r["pitfall"]}
                    for r in ent["pitfalls"]
                ])
                st.dataframe(pf_df, width="stretch", hide_index=True)
            if ei < len(entries) - 1:
                st.divider()

def render(ctx: Dict[str, Any]) -> None:
    app_mode = ctx.get("app_mode", "")
    Image = ctx.get("Image")
    LawExamEvaluator = ctx.get("LawExamEvaluator")
    MODE_EVAL = ctx.get("MODE_EVAL")
    MODE_SIX_CODES = ctx.get("MODE_SIX_CODES")
    MODE_TEXTBOOK = ctx.get("MODE_TEXTBOOK")
    drive_notes = ctx.get("drive_notes")
    export_evaluation_docx = ctx.get("export_evaluation_docx")
    export_evaluation_pdf = ctx.get("export_evaluation_pdf")
    get_community_questions = ctx.get("get_community_questions")
    infer_subject_from_text = ctx.get("infer_subject_from_text")
    is_developer = ctx.get("is_developer")
    navigate_to = ctx.get("navigate_to")
    ocr_handwritten_images = ctx.get("ocr_handwritten_images")
    parse_document = ctx.get("parse_document")
    read_note_text = ctx.get("read_note_text")
    render_citation_quick_cards = ctx.get("render_citation_quick_cards")
    render_developer_pdf_action_bar = ctx.get("render_developer_pdf_action_bar")
    render_developer_submission_viewer_ui = ctx.get("render_developer_submission_viewer_ui")
    render_stage2_mock_arena_panel = ctx.get("render_stage2_mock_arena_panel")
    render_textbook_learning_view = ctx.get("render_textbook_learning_view")
    save_community_question = ctx.get("save_community_question")
    save_user_exam_submission = ctx.get("save_user_exam_submission")
    if app_mode == MODE_TEXTBOOK or any(k in str(app_mode) for k in ["教科書", "體系教科書", "專題教科書", "自學"]):

        render_textbook_learning_view()

    elif app_mode == MODE_EVAL or any(k in app_mode for k in ["試卷", "評分", "批改", "手寫"]):

        st.header("📝 司律申論試卷 - 智慧擬真批改與深度診斷")
        st.write("上傳考生的手寫試卷照片、PDF 檔或 Word 電子稿，系統將自動進行 OCR 辨識、爭點比對與四大維度評分。")
        with st.expander("⏱️ 二試全真限時模擬考場與配速診斷", expanded=False):
            render_stage2_mock_arena_panel(key_prefix="m1_s2")
        try:
            from views.analytics_helper import render_evaluation_analytics_panel
            render_evaluation_analytics_panel(expanded=False)
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)


        col1, col2 = st.columns([1, 1])


        with col1:
            st.subheader("1. 題目與標準")
            if "question_text_content" not in st.session_state:
                st.session_state.question_text_content = ""
            if "rubric_text_content" not in st.session_state:
                st.session_state.rubric_text_content = ""


            if st.session_state.get("imported_from_bank_label"):
                c_info1, c_info2 = st.columns([4, 1])
                with c_info1:
                    st.success(f"🎉 已成功自題庫帶入：**{st.session_state['imported_from_bank_label']}**！\n試題已自動填入下方，請於右側直接上傳考生作答即可開始評閱。")
                with c_info2:
                    if st.button("✖️ 清除題目", key="btn_clear_imported_q"):
                        st.session_state.question_text_content = ""
                        st.session_state.rubric_text_content = ""
                        st.session_state.imported_from_bank_label = ""
                        st.session_state["chosen_eval_lecture_full_text"] = ""
                        st.rerun()


            q_input_mode = st.radio(
                "題目提供方式：",
                ["✍️ 手動輸入題目文字", "📷 拍照 / 圖片上傳試題 (AI 自動 OCR)", "🎯 從雲端實戰試題與百題演練挑選 (含民法百題/考古題)", "👥 從社群考生共享題庫挑選題目"],
                horizontal=True
            )


            new_extracted_q = None
            if q_input_mode == "🎯 從雲端實戰試題與百題演練挑選 (含民法百題/考古題)":
                if not is_developer():
                    st.warning("🔒 【個人雲端實戰試題庫已受保護】基於著作權與個人資料保護，個人雲端實戰試題與百題演練庫僅限開發者本人授權調閱。一般訪客請使用【✍️ 手動輸入】、【📷 拍照上傳】或【👥 社群共享題庫】進行作答與評分，或於左側邊欄輸入開發者金鑰解鎖。")
                else:
                    drive_questions = [x for x in drive_notes if x.get("doc_nature") == "question"]
                    if drive_questions:
                        q_subs = ["全部考科"] + sorted(list(set(x["subject"] for x in drive_questions)))
                        c_dq1, c_dq2 = st.columns([1, 2])
                        with c_dq1:
                            sel_dq_sub = st.selectbox("題目考科篩選：", q_subs, key="sel_drive_q_sub")
                        filtered_dqs = [x for x in drive_questions if sel_dq_sub == "全部考科" or x["subject"] == sel_dq_sub]
                        with c_dq2:
                            q_labels = [f"{q.get('tag', '【實戰試題】')} 【{q['subject']}】{q['filename']}" for q in filtered_dqs]
                            sel_dq_idx = st.selectbox("選擇實戰試題或百題檔案：", range(len(filtered_dqs)), format_func=lambda i: q_labels[i], key="sel_drive_q_file")


                        chosen_dq = filtered_dqs[sel_dq_idx]
                        if st.button("📥 一鍵帶入此試題進行作答與評分", type="primary", key="btn_apply_drive_q"):
                            with st.spinner(f"正在自雲端試題庫載入《{chosen_dq['filename']}》..."):
                                q_extracted_text = read_note_text(chosen_dq["path"], max_pages=10, auto_ocr=True)
                                st.session_state.question_text_content = q_extracted_text if q_extracted_text else f"【實戰試題】：{chosen_dq['filename']}"
                                st.session_state.imported_from_bank_label = f"{chosen_dq.get('tag', '【實戰試題】')}《{chosen_dq['filename']}》"
                                st.rerun()
                    else:
                        st.info("💡 目前雲端硬碟中暫未偵測到實戰試題或百題檔案。")


            elif q_input_mode == "👥 從社群考生共享題庫挑選題目":
                comm_questions = get_community_questions(limit=100)
                if comm_questions:
                    q_titles = [f"【{q.get('subject', '法學')}】{q.get('stem_text', '')[:42]}... ({q.get('created_at', '')[:10]})" for q in comm_questions]
                    sel_comm_q_idx = st.selectbox("選擇社群考生共享試題：", range(len(comm_questions)), format_func=lambda i: q_titles[i], key="sel_comm_q_m1")
                    if st.button("📥 帶入此題進行評分", key="btn_apply_comm_q"):
                        chosen_q = comm_questions[sel_comm_q_idx]
                        st.session_state.question_text_content = chosen_q.get("stem_text", "")
                        st.session_state.rubric_text_content = chosen_q.get("reference_answer", "")
                        st.session_state.imported_from_bank_label = f"社群題庫【{chosen_q.get('subject')}】"
                        st.rerun()
                else:
                    st.info("💡 目前社群共享庫中暫無試題，您所輸入或上傳之試題評分後將自動典藏共享！")


            elif q_input_mode == "📷 拍照 / 圖片上傳試題 (AI 自動 OCR)":
                q_tab_cam, q_tab_file = st.tabs(["📸 即時拍照", "📁 上傳照片 / PDF"])
                with q_tab_cam:
                    cam_pic = st.camera_input("使用相機拍攝試題：", key="camera_question_input")
                    if cam_pic is not None:
                        try:
                            pil_cam = Image.open(cam_pic)
                            with st.spinner("🔍 正在使用 Gemini OCR 文字辨識辨識試題照片..."):
                                new_extracted_q = ocr_handwritten_images(
                                    [pil_cam],
                                    prompt_hint="這是一份國家考試或法學考試之試題題幹，請精準辨識並謄錄其案件事實、當事人主張與問題子題。"
                                )
                        except Exception as ce:
                            st.error(f"相機照片辨識失敗: {ce}")
                with q_tab_file:
                    q_up = st.file_uploader(
                        "選取試題照片或 PDF 檔：",
                        type=["jpg", "jpeg", "png", "webp", "pdf", "docx"],
                        key="uploader_question_input"
                    )
                    if q_up is not None:
                        try:
                            with st.spinner("🔍 正在解析試題檔案與執行 OCR 辨識..."):
                                txt_q, imgs_q = parse_document(q_up.getvalue(), q_up.name, auto_ocr_handwriting=True)
                                if txt_q and len(txt_q.strip()) > 20:
                                    new_extracted_q = txt_q.strip()
                                elif imgs_q:
                                    new_extracted_q = ocr_handwritten_images(
                                        imgs_q,
                                        prompt_hint="這是一份法學考試試卷題目，請精確謄錄案件事實、問題與子題配分。"
                                    )
                        except Exception as qfe:
                            st.error(f"試題檔案解析失敗: {qfe}")


                if new_extracted_q:
                    if new_extracted_q != st.session_state.get("last_extracted_q"):
                        st.session_state.question_text_content = new_extracted_q
                        st.session_state.last_extracted_q = new_extracted_q
                        st.success("✅ 題目已成功辨識！內容已自動填入下方，您可直接檢視或微調：")


            question_text = st.text_area(
                "請輸入或確認考試題目內容：",
                value=st.session_state.question_text_content,
                height=180,
                placeholder="例如：甲向乙借款新臺幣1000萬元，並將其所有之A屋設定普通抵押權予乙以供擔保..."
            )
            st.session_state.question_text_content = question_text


            # 開發者專屬：自 Google Drive 講義庫選取評分標準 (真傳講義給 AI 閱卷)
            chosen_eval_lecture_text = ""
            if is_developer() and drive_notes:
                with st.expander("📚 從 Google Drive 講義挑選評分標準 (真傳講義給 AI 閱卷)", expanded=False):
                    st.caption("選取 Google Drive 中的名師講義或手寫筆記，系統將提取其真實全文作為閱卷最高法理標準，杜絕 AI 憑空瞎編！")
                    eval_note_opts = ["(不指定講義，由 AI 自行推導)"] + [f"【{n['subject']}】{n['filename']}" for n in drive_notes]
                    sel_eval_note_str = st.selectbox("挑選評分依據講義：", eval_note_opts, key="sel_eval_drive_note")
                    if sel_eval_note_str != "(不指定講義，由 AI 自行推導)":
                        chosen_eval_note = drive_notes[eval_note_opts.index(sel_eval_note_str) - 1]
                        render_developer_pdf_action_bar(chosen_eval_note, unique_key="eval_note_bar")
                        from ingest_user_notes_to_sft import get_full_drive_note_content
                        n_peek = get_full_drive_note_content(chosen_eval_note, auto_ocr=False)
                        if n_peek.get("char_count", 0) > 0:
                            st.caption(f"⚡ 本講義已就緒（收錄 **{n_peek['char_count']:,}** 字元法學精華要旨，點擊下方即可立即套用）")
                            if st.toggle("👁️ 預覽此講義已提取之爭點與精華摘要", value=False, key="tgl_eval_rubric_preview"):
                                st.text_area("講義摘要預覽：", value=n_peek["text"][:2000] + ("..." if len(n_peek["text"]) > 2000 else ""), height=120, disabled=True)
                        else:
                            st.caption("ℹ️ 本講義為手寫或掃描原稿，點擊下方將自動調用 Gemini 多模態視覺 OCR 進行高解析辨識並建立快取。")


                        if st.button("📥 一鍵將此講義全文帶入評分標準", key="btn_apply_eval_note"):
                            with st.spinner(f"正在自 Google Drive 提取《{chosen_eval_note['filename']}》全文..."):
                                n_info = get_full_drive_note_content(chosen_eval_note, auto_ocr=True)
                                if n_info.get("text"):
                                    st.session_state["rubric_text_content"] = f"【官方評分標準依據 - 《{chosen_eval_note['filename']}》】：\n" + n_info["text"][:30000]
                                    st.session_state["chosen_eval_lecture_full_text"] = n_info["text"]
                                    st.success(f"已成功提取《{chosen_eval_note['filename']}》全文（{n_info['char_count']:,} 字元）作為評分依據！")
                                    st.rerun()


            rubric_text = st.text_area(
                "評分標準 / 參考擬答 (選填，留空則由 AI 自律法學知識庫推導)：",
                value=st.session_state.get("rubric_text_content", ""),
                height=110,
                placeholder="可貼入補習班爭點、評分大綱或最高法院判決字號..."
            )
            st.session_state.rubric_text_content = rubric_text


        with col2:
            st.subheader("2. 上傳考生作答")
            uploaded_files = st.file_uploader(
                "拖曳或選取檔案 (支援 JPG, PNG, PDF, Word docx，可多選)：",
                type=["jpg", "jpeg", "png", "webp", "pdf", "docx"],
                accept_multiple_files=True
            )


            all_images = []
            all_texts = []


            if uploaded_files:
                for f in uploaded_files:
                    txt, imgs = parse_document(f.getvalue(), f.name)
                    if txt:
                        all_texts.append(txt)
                    if imgs:
                        all_images.extend(imgs)


                total_extracted_chars = sum(len(t) for t in all_texts if not t.startswith("["))
                if total_extracted_chars > 0:
                    st.success(f"已成功解析：{len(all_images)} 頁影像/試卷圖，累計精確萃取 **{total_extracted_chars:,}** 字答題文本！")
                    with st.expander("📝 預覽已辨識出的考生作答內容 (點擊展開核對)", expanded=False):
                        st.text_area("作答文本：", value="\n\n---\n\n".join(all_texts), height=140, disabled=True)
                else:
                    st.success(f"已成功解析：{len(all_images)} 頁試卷影像。")
                if all_images:
                    with st.expander("👁️ 預覽已上傳試卷第一頁", expanded=False):
                        st.image(all_images[0], width="stretch")


        start_eval = st.button("🚀 開始評閱試卷", type="primary", width="stretch")


        if start_eval:
            if not question_text.strip():
                st.error("請先輸入【考試題目內容】！")
            elif not all_images and not all_texts:
                st.error("請至少上傳一張手寫試卷圖、PDF 或 Word 檔案！")
            else:

                # 1. 題目自動寫入社群公開題庫（community_shared_questions 表）
                comm_qid = ""
                try:
                    comm_qid = save_community_question(
                        stem_text=question_text,
                        subject=infer_subject_from_text(question_text, "司律二試申論題"),
                        exam_stage="第二試 (申論實例題)",
                        raw_file_path="",
                        reference_answer=rubric_text,
                        source_module="試卷批改"
                    )
                except Exception as e_cq:
                    logger.debug("suppressed: %s", e_cq)


                with st.spinner("⚖️ 正在運用 Gemini 視覺OCR 文字辨識進行手寫辨識、三段論法邏輯檢驗與爭點比對..."):
                    try:
                        evaluator = LawExamEvaluator()
                        combined_text = "\n\n".join(all_texts) if all_texts else None
                        chosen_lecture_full = st.session_state.get("chosen_eval_lecture_full_text", "")
                        result = evaluator.evaluate_submission(
                            images=all_images if all_images else None,
                            submission_text=combined_text,
                            question_text=question_text,
                            standard_rubric=rubric_text if rubric_text.strip() else None,
                            lecture_notes=chosen_lecture_full if chosen_lecture_full else None
                        )
                        st.session_state["last_eval_result"] = result
                        st.session_state["last_eval_question"] = question_text
                        # 主動送出評閱時比對 Track 3 評分標準並將漏寫關鍵字寫入 issue_mastery（絕不在被動載入時寫入）
                        try:
                            _stu_ans_txt = str(result.get("transcription") or combined_text or "")
                            _rb_chk = _evaluate_rubric_checklist(question_text, _stu_ans_txt)
                            st.session_state["last_eval_rubric_checklist"] = _rb_chk
                            _rec_cnt = _record_missed_rubric_mastery(_rb_chk)
                            if _rec_cnt > 0:
                                st.toast(f"已將 {_rec_cnt} 項漏寫必考給分點排入 SM-2 弱點複習清單")
                        except Exception as _e_rb:
                            logger.debug("rubric mastery loop skipped: %s", _e_rb)
                        pass  # editorial UI: no balloons
                        st.success("評閱完成！診斷報告已即時同步至 Google Drive！")

                        # 2. 考生作答與診斷報告加密寫入隔離典藏庫（user_exam_submissions 表 - 🔒 嚴格限開發者調閱）
                        try:
                            eval_md_rep = f"### 總得分：{result.get('total_score', 0)} / 100 ｜ 等第：{result.get('grade_level', '未定')}\n\n"
                            eval_md_rep += f"**【閱卷委員優化建議】**：\n{result.get('suggested_revision', '')}\n\n"
                            eval_md_rep += f"**【命中核心爭點】**：{', '.join(result.get('identified_issues', []))}\n\n"
                            eval_md_rep += f"**【漏論爭點】**：{', '.join(result.get('missed_issues', []))}"


                            uploaded_fnames = [f.name for f in uploaded_files] if uploaded_files else []
                            save_user_exam_submission(
                                q_id=comm_qid or f"eval_{int(time.time())}",
                                subject=infer_subject_from_text(question_text, "民事實體法"),
                                answer_text=result.get("transcription", "") or (combined_text or ""),
                                answer_files=uploaded_fnames,
                                ai_evaluation_md=eval_md_rep
                            )
                        except Exception as e_sub:
                            logger.debug("suppressed: %s", e_sub)
                    except Exception as e:
                        st.error(f"評閱失敗: {e}")
        if isinstance(st.session_state.get("last_eval_result"), dict):
            result = st.session_state["last_eval_result"]
            eval_q_text = st.session_state.get("last_eval_question") or st.session_state.get("question_text_content", "")

            # 司法裁判字號真偽核驗報告
            if result.get("citation_verification"):
                cv = result["citation_verification"]
                with st.expander("🛡️ 司法院權威裁判庫・字號真偽審查報告", expanded=True):
                    if cv.get("verified"):
                        st.success("✅ **經資料庫核定真跡裁判字號**：\n" + "\n".join([f"- 《{v['citation']}》（匹配庫內：`{v['db_match']}`）" for v in cv["verified"]]))
                    if cv.get("unverified"):
                        st.warning("⚠️ **未於權威庫中精確比對之字號（請以實務法理為準，切勿盲目書寫）**：\n" + "\n".join([f"- 《{u}》" for u in cv["unverified"]]))

            # 法條存在性查核清單 (statute_verification)
            st_ver = result.get("statute_verification")
            if isinstance(st_ver, dict) and st_ver.get("checked") and st_ver.get("statutes"):
                with st.expander(
                    f"📜 評閱引用法條存在性查核清單（核對通過 {st_ver.get('verified_count', 0)} 條 ／ 未命中 {st_ver.get('unverified_count', 0)} 條）",
                    expanded=bool(st_ver.get("unverified_count", 0) > 0),
                ):
                    for s_item in st_ver["statutes"]:
                        icon = "✅" if s_item.get("verified") else "⚠️"
                        status_lbl = "現行六法條文存在" if s_item.get("verified") else "查無此條號（請複核條號與法規名稱）"
                        st.markdown(f"- {icon} **{s_item.get('raw_mention') or (s_item.get('law_name', '') + '第' + str(s_item.get('article_no', '')) + '條')}** — `{status_lbl}`")

            # 評分結果面板
            mcol1, mcol2, mcol3, mcol4, mcol5 = st.columns(5)
            mcol1.metric("總得分", f"{result.get('total_score', 0)} / 100")
            mcol2.metric("等第評級", result.get("grade_level", "未定"))
            mcol3.metric("爭點意識與開標", f"{result.get('issue_spotting_score', 0)} / 25")
            mcol4.metric("三段論法與邏輯", f"{result.get('legal_reasoning_score', 0)} / 25")
            mcol5.metric("實務學說與涵攝", f"{result.get('precedent_scholarship_score', 0) + result.get('subsumption_score', 0)} / 50")
            st.divider()
            rcol1, rcol2 = st.columns(2)
            with rcol1:
                st.subheader("🎯 核心爭點命中分析")
                st.write("**✅ 成功命中之爭點：**")
                for item in result.get("identified_issues", []):
                    st.write(f"- :green[{item}]")
                st.write("**❌ 漏未論述之核心爭點：**")
                for item in result.get("missed_issues", []):
                    st.write(f"- :red[{item}]")
            with rcol2:
                st.subheader("💡 卷面優劣診斷")
                st.write("**🌟 試卷亮點：**")
                for item in result.get("strengths", []):
                    st.write(f"- {item}")
                st.write("**⚠️ 論述盲點與缺失：**")
                for item in result.get("weaknesses", []):
                    st.write(f"- {item}")
            st.subheader("🔍 手寫謄錄作答內容")
            st.text_area("考生試卷文字排版還原：", value=result.get("transcription", ""), height=150, key="txt_eval_transcription_view")
            # Track 3 閱卷委員紅筆逐點給分表（零巢狀 expander、純 read-only）
            try:
                _cur_rb_chk = st.session_state.get("last_eval_rubric_checklist")
                if not isinstance(_cur_rb_chk, dict):
                    _cur_rb_chk = _evaluate_rubric_checklist(eval_q_text, str(result.get("transcription") or ""))
                _render_red_pen_rubric_table(_cur_rb_chk)
            except Exception as _rb_ui_exc:
                logger.debug("red pen rubric UI skipped: %s", _rb_ui_exc)
            try:
                from views.eval_post_tools import render_eval_post_tools_panel
                render_eval_post_tools_panel(
                    result,
                    question_text=st.session_state.get("question_text_content", ""),
                    is_dev=is_developer(),
                    allocated_mins=int(st.session_state.get("m1_s2_allocated_mins", 90) or 90),
                )
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)
            _rubric_rows = result.get("issue_rubric_table") or []
            if isinstance(_rubric_rows, list) and _rubric_rows:
                with st.expander(f"📊 爭點配分拆解診斷表（共 {len(_rubric_rows)} 項爭點）", expanded=True):
                    st.dataframe(_rubric_rows, width="stretch", hide_index=True)
            _missed_refs = result.get("missed_statutes_and_cases") or []
            if isinstance(_missed_refs, list) and _missed_refs:
                with st.expander(f"🔗 漏引法條與判解快速補課（{len(_missed_refs)} 項）", expanded=False):
                    for _mr_i, _mr in enumerate(_missed_refs[:8]):
                        st.markdown(f"- `{_mr}`")
                    if st.button("📖 前往小六法補查漏引條文", key="btn_eval_jump_missed_six", width="stretch"):
                        navigate_to(MODE_SIX_CODES)
            _upgrades = result.get("upgrade_sentences") or []
            if isinstance(_upgrades, list) and _upgrades:
                with st.expander(f"✨ 逐句升分改寫對照（{len(_upgrades)} 則上榜示範）", expanded=True):
                    for _up in _upgrades[:5]:
                        if isinstance(_up, dict):
                            _orig = html.escape(str(_up.get("original") or ""))
                            _upg = html.escape(str(_up.get("upgraded") or ""))
                            _why = html.escape(str(_up.get("why") or ""))
                            st.markdown(
                                f'<div class="eval-upgrade-box"><b>原句：</b>{_orig}<br/><b>高分改寫：</b>{_upg}<br/><small>升分關鍵：{_why}</small></div>',
                                unsafe_allow_html=True,
                            )
            st.subheader("✍️ 閱卷委員優化重構建議")
            rev_text = result.get("suggested_revision_annotated") or result.get("suggested_revision", "")
            st.markdown(rev_text)

            # 裁判引用真實性查核與官方正本直連 (Ground Truth Case Audit)
            audit_md = result.get("audit_markdown", "")
            if audit_md:
                with st.expander("🏛️ 裁判引用真實性查核與司法院正本檢索", expanded=True):
                    st.markdown(audit_md)

            # 考生原卷字號真偽診斷
            student_ver = result.get("student_citation_verification", {})
            if student_ver and student_ver.get("hallucination_count", 0) > 0:
                st.warning(f"⚠️ **【考生作答防偽警示】**：考生原卷引述之字號中，經比對司法院實體裁判與判例大庫偵測到 **{student_ver['hallucination_count']} 筆** 查無實體文書之案號！國家考試正式作答切勿憑空捏造字號。")
            try:
                from fact_issue_engine import get_due_weak_issues

                sm2_due = get_due_weak_issues(limit=6)
                if sm2_due:
                    with st.expander(f"📅 SM-2 薄弱爭點已自動排入遺忘曲線清單 ({len(sm2_due)} 項)", expanded=False):
                        for _sd in sm2_due:
                            st.caption(f"• {_sd.get('subject')}｜{_sd.get('title')}（錯 {_sd.get('misses', 0)} / 對 {_sd.get('hits', 0)} / 下次複習間隔 {_sd.get('interval_days', 1)} 天）")
            except Exception as _exc:
                logger.debug("SM-2 display skipped: %s", _exc)

            # Lawsnote 等級互動判解卡片
            eval_cits = result.get("citations", [])
            if eval_cits:
                render_citation_quick_cards(eval_cits, key_prefix="eval_cit_cards")

            # 閱卷診斷報告 Word / PDF / Markdown 匯出
            st.divider()
            col_ev_doc, col_ev_pdf, col_ev_md = st.columns([1, 1, 1])
            with col_ev_doc:
                try:
                    eval_docx = export_evaluation_docx(result, eval_q_text)
                    st.download_button(
                        "📄 匯出閱卷診斷報告 (.docx)",
                        data=eval_docx,
                        file_name="司律申論試卷_閱卷診斷報告.docx",
                        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        width="stretch",
                        key="btn_dl_eval_docx"
                    )
                except Exception as e_evd:
                    st.caption(f"Word 匯出待命：{e_evd}")
            with col_ev_pdf:
                try:
                    eval_pdf = export_evaluation_pdf(result, eval_q_text)
                    st.download_button(
                        "📕 匯出閱卷診斷報告 (.pdf)",
                        data=eval_pdf,
                        file_name="司律申論試卷_閱卷診斷報告.pdf",
                        mime="application/pdf",
                        width="stretch",
                        key="btn_dl_eval_pdf"
                    )
                except Exception as e_evp:
                    st.caption(f"PDF 匯出待命：{e_evp}")
            with col_ev_md:
                st.download_button(
                    "💾 匯出評閱報告 (.md)",
                    data=f"# 司律試卷評閱診斷報告\n\n- 總得分：{result.get('total_score', 0)}\n- 等第：{result.get('grade_level', '')}\n\n## 改寫示範\n{rev_text}\n\n{audit_md}",
                    file_name="司律申論試卷_閱卷診斷報告.md",
                    mime="text/markdown",
                    width="stretch",
                    key="btn_dl_eval_md"
                )
            if st.button("⭐ 將高分改寫範例存為黃金 SFT 訓練樣本", key="btn_eval_save_gold_sft", width="stretch"):
                from engines.feedback_flywheel import record_feedback_event
                record_feedback_event(
                    source_view="mode_eval",
                    action_type="save_gold_sft",
                    target_type="essay_revision",
                    target_id=str(eval_q_text or "")[:120],
                    payload={"question": str(eval_q_text or "")[:1500], "answer": str(rev_text or "")[:4000]},
                )
                st.toast("已收錄此評閱高分改寫示範至黃金 SFT 候選池！")


        # 3. 若為開發者本人，展示作答與評閱深度調閱室（一般訪客不可見）
        if is_developer():
            st.divider()
            render_developer_submission_viewer_ui()
