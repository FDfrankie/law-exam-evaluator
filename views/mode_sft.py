# -*- coding: utf-8 -*-
"""Mode view module extracted from app.py: mode_sft."""
from __future__ import annotations
import html, json, logging, os, re, shutil, sqlite3, subprocess, sys, threading, time, urllib.parse, uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import pandas as pd
import streamlit as st
logger = logging.getLogger(__name__)


def _fast_count_jsonl(fp: Path) -> Optional[int]:
    if not fp.exists() or not fp.is_file():
        return None
    try:
        sz = fp.stat().st_size
        if sz == 0:
            return 0
        if sz <= 50 * 1024 * 1024:
            n = 0
            last_b = b"\n"
            with open(fp, "rb") as f:
                while True:
                    buf = f.read(4 * 1024 * 1024)
                    if not buf:
                        break
                    n += buf.count(b"\n")
                    last_b = buf[-1:]
            return n + (0 if last_b == b"\n" else 1)
        with open(fp, "rb") as f:
            samp = f.read(2 * 1024 * 1024)
        sl = samp.count(b"\n")
        return int(round(sz * (sl / max(1, len(samp))))) if sl > 0 else 1
    except Exception:
        return None


@st.cache_data(ttl=60, show_spinner=False)
def _load_p49_console_stats(data_dir_str: str) -> Dict[str, Any]:
    dd = Path(data_dir_str)
    sft_cands = [dd / "law_exam_verified_sft.jsonl", dd / "training_data" / "law_exam_verified_sft.jsonl"]
    sft_path = next((p for p in sft_cands if p.exists()), sft_cands[1])
    dpo_path = dd / "dpo_preference_pairs.jsonl"
    grpo_path = dd / "grpo_user_feedback.jsonl"
    t4_summary_path = dd / "llm_enrichment" / "track4_datasets" / "summary.json"
    t4_summary: Dict[str, Any] = {}
    if t4_summary_path.exists():
        try:
            t4_summary = json.loads(t4_summary_path.read_text(encoding="utf-8"))
        except Exception:
            t4_summary = {}
    return {
        "sft_count": _fast_count_jsonl(sft_path),
        "sft_rel": str(sft_path.relative_to(dd)) if sft_path.exists() and str(sft_path).startswith(str(dd)) else sft_path.name,
        "dpo_count": _fast_count_jsonl(dpo_path),
        "grpo_count": _fast_count_jsonl(grpo_path),
        "t4_summary": t4_summary,
        "t4_summary_exists": bool(t4_summary),
    }


def _render_p49_console_panel(data_dir_val: Any, is_dev: bool) -> None:
    """P49 訓練集與精煉管線控制台（唯讀統計＋CLI 指引，絕不在頁面載入時執行重管線）。"""
    dd_str = str(data_dir_val or (Path(__file__).resolve().parent.parent.parent / "data"))
    stats = _load_p49_console_stats(dd_str)
    t4 = stats.get("t4_summary") or {}
    t4_ds = t4.get("datasets") or {}
    sft_n = stats["sft_count"] if stats["sft_count"] is not None else (t4_ds.get("law_exam_verified_sft") or {}).get("rows")
    dpo_n = stats["dpo_count"] if stats["dpo_count"] is not None else (t4_ds.get("dpo_preference_pairs") or {}).get("rows")
    grpo_n = stats["grpo_count"] if stats["grpo_count"] is not None else (t4_ds.get("grpo_user_feedback") or {}).get("rows")
    g_pct = (t4_ds.get("law_exam_verified_sft") or {}).get("grounded_pct")
    ov_cnt = (t4_ds.get("law_exam_verified_sft") or {}).get("train_gold_overlap")

    with st.container(border=True):
        st.markdown("#### 🧪 P49 訓練集與精煉管線控制台")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Verified SFT", f"{sft_n:,} 筆" if isinstance(sft_n, int) else "尚未產出")
        c2.metric("DPO 偏好對", f"{dpo_n:,} 筆" if isinstance(dpo_n, int) else "尚未產出")
        c3.metric("GRPO 回饋集", f"{grpo_n:,} 筆" if isinstance(grpo_n, int) else "尚未產出")
        c4.metric(
            "品質閘門",
            f"Grounded {g_pct:.0f}%" if isinstance(g_pct, (int, float)) else "待彙總",
            f"Gold Overlap = {ov_cnt}" if ov_cnt is not None else None,
        )
        if stats.get("t4_summary_exists"):
            _ex_sets = t4.get("eval_exclusion_sets") or {}
            st.caption(
                f"Track 4 合成總量：**{int(t4.get('total_examples') or 0):,}** 筆｜"
                f"排除評測集：{int(_ex_sets.get('unique_eval_facts') or 0)} 題（Gold 100 / Blind 32 / Composite 40）｜"
                f"SFT 主檔：`{stats.get('sft_rel')}`"
            )
        if is_dev:
            if st.toggle("📋 檢視 Track 1–5 離線精煉管線 CLI 指令（不自動執行）", value=False, key="tgl_sft_p49_cli"):
                st.code(
                    "\n".join([
                        "# Track 1 — 高權威裁判精煉洞察",
                        r"C:\Users\mis\miniconda3\python.exe -B -m engines.llm_judgment_refiner --api-max-items 0",
                        "# Track 2 — 斷點續跑批次 OCR / 跨庫整合",
                        r"C:\Users\mis\miniconda3\python.exe -B -m engines.batch_ocr_pipeline",
                        r"C:\Users\mis\miniconda3\python.exe -B -m engines.data_integrator",
                        "# Track 3 — 司律評分標準蒸餾 (distilled_exam_rubrics)",
                        r"C:\Users\mis\miniconda3\python.exe -B -m engines.rubric_distiller --backend auto --resume",
                        "# Track 4 — 零幻覺 SFT / DPO / GRPO 訓練集合成",
                        r"C:\Users\mis\miniconda3\python.exe -B -m engines.dataset_synthesizer",
                        "# Track 5 — Top 500 請求權體系樹與演變時間軸（整合 Track 1）",
                        r"C:\Users\mis\miniconda3\python.exe -B -m engines.statute_system_tree --top-k 500 --track1-path ..\data\llm_enrichment\track1_judgments\refined_judgment_insights.jsonl",
                    ]),
                    language="powershell",
                )
        else:
            st.caption("🔒 開發者離線管線 CLI 指令已保護，請於側邊欄解鎖開發者模式後檢視。")

def render(ctx: Dict[str, Any]) -> None:
    app_mode = ctx.get("app_mode", "")
    DATA_DIR = ctx.get("DATA_DIR")
    LawExamEvaluator = ctx.get("LawExamEvaluator")
    MODE_DEV_MANAGER = ctx.get("MODE_DEV_MANAGER")
    MODE_SFT = ctx.get("MODE_SFT")
    Tuple = ctx.get("Tuple")
    archive_uploaded_note = ctx.get("archive_uploaded_note")
    distill_single_note_file = ctx.get("distill_single_note_file")
    drive_notes = ctx.get("drive_notes")
    get_citation_verifier = ctx.get("get_citation_verifier")
    get_google_drive_notes_list = ctx.get("get_google_drive_notes_list")
    hashlib = ctx.get("hashlib")
    is_developer = ctx.get("is_developer")
    load_all_drive_notes = ctx.get("load_all_drive_notes")
    load_community_notes = ctx.get("load_community_notes")
    ocr_handwritten_images = ctx.get("ocr_handwritten_images")
    parse_document = ctx.get("parse_document")
    read_note_text = ctx.get("read_note_text")
    render_citation_quick_cards = ctx.get("render_citation_quick_cards")
    render_clickable_legal_entities = ctx.get("render_clickable_legal_entities")
    render_developer_pdf_action_bar = ctx.get("render_developer_pdf_action_bar")
    render_judgements_ingest_view = ctx.get("render_judgements_ingest_view")
    sync_all_drive_notes_to_samsung_notes = ctx.get("sync_all_drive_notes_to_samsung_notes")
    if app_mode == MODE_SFT or any(k in app_mode for k in ["筆記", "蒸餾", "微調", "SFT", "煉金"]):

        st.header("📥 個人法學筆記與考點爭點提煉")
        st.caption("拋棄死板的全文謄錄！三步智慧工作流：選擇筆記來源 ➔ 選擇提煉維度 ➔ 一鍵生成高階法學結構化筆記、Anki 閃卡、出題驗收或重點速查表。")


        # 三步工作流
        col_w1, col_w2 = st.columns([1, 1])


        with col_w1:
            st.subheader("步驟一：選擇筆記來源")
            sft_src_mode = st.radio(
                "筆記輸入方式：",
                ["✍️ 手動輸入或貼上筆記文字", "📁 上傳筆記檔案 (PDF / 圖片 / Word)", "📂 從雲端已歸檔筆記隨選"],
                horizontal=True,
                key="sft_src_mode_radio"
            )


            note_content_text = ""
            note_subject_hint = "民事實體法"


            if sft_src_mode == "✍️ 手動輸入或貼上筆記文字":
                note_content_text = st.text_area(
                    "請貼入您的讀書筆記、爭點摘要或上課重點：",
                    height=260,
                    placeholder="例如：最高法院106年第3次民庭決議，借名登記出名人之處分行為為有權處分說...但學說上有無權處分說之強力批判...",
                    key="sft_manual_text_area"
                )


            elif sft_src_mode == "📁 上傳筆記檔案 (PDF / 圖片 / Word)":
                up_note_file = st.file_uploader(
                    "選取您的筆記檔案（支援多頁 PDF、手機拍照筆記圖、Word 檔）：",
                    type=["pdf", "png", "jpg", "jpeg", "webp", "docx"],
                    key="sft_up_file_uploader"
                )
                if up_note_file is not None:
                    st.info(f"📄 已選取檔案：`{up_note_file.name}` ({len(up_note_file.getvalue()) / (1024*1024):.2f} MB)")
                    if st.button("🔍 提取筆記文字與執行 OCR 辨識", key="btn_sft_ocr_extract"):
                        with st.spinner("正在使用OCR 文字辨識辨識筆記架構..."):
                            try:
                                txt_res, imgs_res = parse_document(up_note_file.getvalue(), up_note_file.name, auto_ocr_handwriting=True)
                                extracted_final = ""
                                if txt_res and len(txt_res.strip()) > 30:
                                    extracted_final = txt_res.strip()
                                elif imgs_res:
                                    extracted_final = (ocr_handwritten_images(imgs_res[:10], prompt_hint="這是一份法學考試讀書筆記，請完整謄錄其體系大綱、法條、實務判決與爭點分析。") or "").strip()
                                elif txt_res and txt_res.strip():
                                    extracted_final = txt_res.strip()
                                if extracted_final:
                                    st.session_state["sft_extracted_text"] = extracted_final
                                    st.success(f"✅ 筆記文字提取成功（共 {len(extracted_final):,} 字）！")
                                else:
                                    st.warning("⚠️ 未能自上傳檔案提取到有效文字，請確認檔案非空白掃描檔或改採手動貼上。")
                            except Exception as e_up:
                                st.error(f"提取失敗: {e_up}")


                note_content_text = st.session_state.get("sft_extracted_text", "")
                if note_content_text:
                    note_content_text = st.text_area("確認提取之筆記文字（可自由微調）：", value=note_content_text, height=200, key=f"sft_extracted_text_area_{hashlib.sha1(str(note_content_text)[:120].encode('utf-8')).hexdigest()[:8]}")


            elif sft_src_mode == "📂 從雲端已歸檔筆記隨選":
                if not is_developer():
                    st.warning("🔒 【雲端個人筆記庫已鎖定】個人法學手寫筆記庫受著作權與隱私保護，僅限開發者本人調閱。一般訪客請切換至【✍️ 手動輸入】或【📁 上傳筆記】進行體驗，或於左側邊欄輸入開發者金鑰解鎖。")
                else:
                    from ingest_user_notes_to_sft import get_google_drive_notes_list, read_note_text
                    d_notes = get_google_drive_notes_list()
                    if d_notes:
                        subs = ["全部考科"] + sorted(list(set(x["subject"] for x in d_notes)))
                        c_ds1, c_ds2 = st.columns([1, 2])
                        with c_ds1:
                            sel_d_sub = st.selectbox("筆記考科：", subs, key="sft_d_sub_sel")
                        f_notes = [x for x in d_notes if sel_d_sub == "全部考科" or x["subject"] == sel_d_sub]
                        with c_ds2:
                            if "sft_sel_n_idx" in st.session_state and int(st.session_state.get("sft_sel_n_idx") or 0) >= len(f_notes):
                                st.session_state["sft_sel_n_idx"] = 0
                            sel_n_idx = st.selectbox("選擇雲端筆記：", range(len(f_notes)), format_func=lambda i: f"【{f_notes[i]['subject']}】{f_notes[i]['filename']}", key="sft_sel_n_idx") if f_notes else 0
                        chosen_note = f_notes[sel_n_idx] if (f_notes and 0 <= int(sel_n_idx) < len(f_notes)) else (f_notes[0] if f_notes else {"subject": "其他", "filename": "", "path": ""})
                        note_subject_hint = chosen_note["subject"]
                        if is_developer():
                            render_developer_pdf_action_bar(chosen_note, unique_key="sft_dev_pdf_bar")
                        if st.button("📥 一鍵載入此份筆記內容", key="btn_load_drive_note"):
                            with st.spinner(f"正在載入《{chosen_note['filename']}》..."):
                                n_txt = read_note_text(chosen_note["path"], max_pages=15, auto_ocr=True)
                                st.session_state["sft_drive_loaded_text"] = n_txt or f"【筆記】：{chosen_note['filename']}"
                                st.rerun()


                        note_content_text = st.session_state.get("sft_drive_loaded_text", "")
                        if note_content_text:
                            note_content_text = st.text_area("已載入筆記內容：", value=note_content_text, height=180, key=f"sft_drive_loaded_text_area_{hashlib.sha1(str(note_content_text)[:120].encode('utf-8')).hexdigest()[:8]}")


        with col_w2:
            st.subheader("步驟二：選擇提煉模式（四大實用維度）")
            distill_target_type = st.radio(
                "請選擇您期望產出的提煉成果：",
                [
                    "📘 結構化數位筆記 (體系框架、核心爭點、實務與學說對照、事實涵攝關鍵詞)",
                    "🗂️ Anki 爭點閃卡 (問答正反面、核心要件卡，支援 CSV 一鍵匯入 Anki)",
                    "🎯 筆記出題驗收 (依據筆記爭點自動命製二試實例題與評分標竿)",
                    "⚡ 一頁式考前重點整理 (考前 30 分鐘重點精華、記憶口訣速記與心智大綱)"
                ],
                key="sft_distill_target_type_radio"
            )


            st.subheader("步驟三：AI 提煉生成與成果匯出")
            btn_distill_exec = st.button("🚀 開始啟動 AI 筆記提煉", type="primary", width="stretch", key="btn_exec_distill")


        if btn_distill_exec:
            if not note_content_text.strip():
                st.error("請先提供或輸入【筆記內容】！")
            else:
                with st.spinner("⚖️ 個人法學筆記整理正在深度研讀筆記概念、比對實務學說並提煉成果..."):
                    try:
                        from evaluator import LawExamEvaluator
                        ev = LawExamEvaluator()
                        prompt_instructions = ""


                        if "結構化數位筆記" in distill_target_type:
                            prompt_instructions = """你是一位精通台灣法學與司律國考的頂級法學教授兼閱卷委員。請將以下筆記整理提煉為極具深度與條理的【結構化數位筆記】：

    1. 【體系架構與核心條文】：指出該主題在民刑公商法典編章體系中的精準定位與關鍵條號。

    2. 【核心實務爭點】：明確提煉 1~3 個最常出現在二試申論題的核心法律爭議。

    3. 【實務與學說見解深入對照表】：

       - 實務多數見解（包含字號、原判例、決議、大法庭裁定意旨）

       - 學者有力見解（通說 vs 少數說核心論據）

    4. 【事實涵攝操作關鍵詞與解題模版】：提供二試作答時可直接調用的大前提金句與事實涵攝技巧。

    筆記內容如下：

    """

                        elif "Anki 爭點閃卡" in distill_target_type:
                            prompt_instructions = """你是一位司律考試高分考生兼 Anki 閃卡製作專家。請將以下筆記提煉為 5~8 組極具實戰記憶價值的【Anki 爭點閃卡】：

    每張卡片必須包含：

    - 【卡片編號與類型】：例如「要件記憶卡」、「爭點對立卡」、「實務判例卡」

    - 【正面 (Question)】：簡短明確的提問或案例小情境。

    - 【背面 (Answer)】：精準答案，標明關鍵條號、構成要件拆解、主流實務立場與關鍵字。

    最後請附上「標準 CSV 格式區塊 (以 Tab 或分號分隔)」，以便使用者直接複製匯入 Anki 軟體！

    筆記內容如下：

    """

                        elif "筆記出題驗收" in distill_target_type:
                            prompt_instructions = """你是一位國家考試司律二試典試委員。請根據以下筆記中涉及的核心法理或易混淆爭點，直接命製一道【100分制二試申論實例題】：

    1. 【案例事實】：撰寫具備司律等級複雜度之完整事實（含甲乙丙三方利益衝突）。

    2. 【本題問題】：設定 2~3 個精準子題。

    3. 【評分大綱與爭點命中指標】：標列本題之破題關鍵、爭點配分比率。

    4. 【高分示範擬答框架】：簡要示範各子題之開標、大前提與事實涵攝。

    筆記內容如下：

    """

                        else: # 一頁式考前重點整理
                            prompt_instructions = """你是一位專為國考考生設計考前衝刺教材的名師。請將以下筆記細緻濃縮為【考前 30 分鐘救命一頁式大抄】：

    1. 【體系骨架與秒記心智圖】：精簡條列該章節脈絡。

    2. 【法條條號與構成要件速記】：不廢話，只列必背關鍵字。

    3. 【各爭點正反說對立速覽表】：以 Markdown 表格呈現「爭點名稱 ｜ 實務見解（字號與結論） ｜ 學說見解 ｜ 考卷開標金句」。

    4. 【避坑警示與閱卷扣分地雷】：提醒考生最常犯的邏輯混淆。

    筆記內容如下：

    """


                        from authority_engine import get_dynamic_legal_grounding, verify_case_citations
                        grounding_res = get_dynamic_legal_grounding(note_content_text[:2000], limit=4)
                        grounding_block = grounding_res.get("grounding_prompt_block", "")
                        full_prompt = prompt_instructions + ("\n\n" + grounding_block if grounding_block else "") + "\n\n【筆記內容如下】：\n" + note_content_text
                        from llm_client import generate_content
                        output_text = (generate_content(full_prompt, temperature=0.2) or "").strip()
                        if not output_text:
                            st.error("⚠️ 模型未回傳有效提煉內容，請確認 API Key 配額與網路連線後重試。")
                        else:
                            st.session_state["sft_last_distill_result"] = output_text
                            st.session_state["sft_last_distill_mode"] = distill_target_type


                    except Exception as e_dist:
                        st.error(f"提煉失敗: {e_dist}")


        # 展示提煉成果
        if st.session_state.get("sft_last_distill_result"):
            st.divider()
            st.markdown(f"### 🏆 提煉成果：{st.session_state.get('sft_last_distill_mode', '')}")


            # 顯示真實性核實審計與實體跳轉
            try:
                from authority_engine import verify_case_citations
                v_res = verify_case_citations(st.session_state["sft_last_distill_result"])
                if v_res and v_res.get("all_citations"):
                    tot_c = len(v_res.get("all_citations", []))
                    ver_c = len(v_res.get("verified", []))
                    unver_list = v_res.get("unverified", [])
                    if ver_c > 0:
                        st.success(f"🛡️ 經司法院權威大庫核實：提煉成果中引用之 **{ver_c} / {tot_c}** 則司法裁判均真實無誤！")
                    elif tot_c > 0:
                        st.info(f"💡 提煉內容中提及 {tot_c} 則實務字號，已啟用司法院直連檢索校驗。")
                    if unver_list:
                        unver_names = "、".join(
                            str(u.get("case_id") or u.get("raw") or u) if isinstance(u, dict) else str(u)
                            for u in unver_list[:8]
                        )
                        st.warning(f"⚠️ 下列引用字號尚未在本機權威資料庫核實，請進一步查證：{unver_names}")
                    try:
                        from case_citation_verifier import get_citation_verifier
                        c_ver = get_citation_verifier()
                        cit_check = c_ver.verify_text_citations(st.session_state["sft_last_distill_result"])
                        if cit_check and cit_check.get("citations"):
                            render_citation_quick_cards(cit_check.get("citations", []), key_prefix="sft_cit_cards")
                    except Exception as _exc:
                        logger.debug("suppressed: %s", _exc)
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)


            st.markdown(st.session_state["sft_last_distill_result"])
            render_clickable_legal_entities(st.session_state["sft_last_distill_result"], key_prefix="sft_res_ents")


            c_down1, c_down2 = st.columns([1, 1])
            with c_down1:
                st.download_button(
                    "📥 下載提煉成果 Markdown 檔 (.md)",
                    data=st.session_state["sft_last_distill_result"].encode("utf-8"),
                    file_name=f"legal_distilled_notes_{int(time.time())}.md",
                    mime="text/markdown",
                    width="stretch"
                )
            with c_down2:
                st.download_button(
                    "📥 下載為純文字檔 (.txt)",
                    data=st.session_state["sft_last_distill_result"].encode("utf-8"),
                    file_name=f"legal_distilled_notes_{int(time.time())}.txt",
                    mime="text/plain",
                    width="stretch"
                )


        st.write("")
        st.divider()
        _render_p49_console_panel(DATA_DIR, is_developer())
        st.write("")


        # 百萬筆 SFT 資料庫與微調管線（摺疊收納至底部）
        if st.toggle("🛠️ 進階：法學專業結構化資料調閱與匯出", value=False, key="tgl_sft_adv_panel"):


            sft_tab1, sft_tab2, sft_tab3, sft_tab4 = st.tabs([
                "📤 單份筆記匯入與即時蒸餾",
                "📚 全科文字自動提取與合併單一 PDF",
                "📂 已收錄手寫筆記與 SFT 樣本瀏覽",
                "📊 100 萬筆 SFT 總資料庫與 Colab 微調指南"
            ])


            with sft_tab1:
                st.subheader("1. 匯入個人法學筆記與考點智慧提煉")
                st.write("本系統直接支援將考生個人手寫/打字讀書筆記（PDF、掃描圖、Samsung Notes）透過 Gemini OCR 文字辨識進行法學架構辨識，並即時提煉蒸餾為高品質的司律二試 IRAC 實例題解、一試單選題與四維度評分微調語料。")


                distill_mode = st.radio(
                    "請選擇匯入方式：",
                    ["📂 方案 A：直接自 Google Drive 筆記庫挑選並蒸餾 (免上傳，動態去重最新版)", "📤 方案 B：手動上傳新筆記檔案 (PDF/圖片/Word)"],
                    horizontal=True,
                    key="distill_import_mode"
                )


                if "方案 A" in distill_mode:
                    if not is_developer():
                        st.warning("🔒 【雲端個人筆記庫已鎖定】基於著作權與個人隱私保護，個人法學手寫筆記僅限開發者本人調閱與微調，請於左側邊欄輸入開發者金鑰解鎖。")
                    else:
                        from ingest_user_notes_to_sft import get_google_drive_notes_list, distill_single_note_file, sync_all_drive_notes_to_samsung_notes
                        import distill_samsung_notes

                        # 增量同步與 Gemini SFT Chat JSONL 匯出專區
                        inc_c1, inc_c2 = st.columns(2)
                        with inc_c1:
                            if st.button("🔄 增量偵測並蒸餾新版 Samsung Notes", type="primary", width="stretch", key="btn_run_inc_samsung_distill"):
                                with st.spinner("正在掃描新版筆記、比對 SHA-256 異動並執行增量蒸餾..."):
                                    try:
                                        inc_res = distill_samsung_notes.run_batch_distillation(incremental=True, max_pages=0)
                                        st.session_state["last_inc_distill_res"] = inc_res
                                        st.success(f"✅ 增量蒸餾完成！結果：{inc_res}")
                                    except Exception as e_inc:
                                        st.error(f"增量蒸餾失敗: {e_inc}")
                        with inc_c2:
                            if st.button("🚀 匯出 Gemini SFT 微調訓練集 (Chat JSONL)", width="stretch", key="btn_export_gemini_sft_chat"):
                                with st.spinner("正在自筆記庫匯出 Gemini SFT Chat JSONL..."):
                                    try:
                                        exp_res = distill_samsung_notes.export_gemini_sft_chat_jsonl()
                                        st.session_state["last_gemini_chat_exp"] = exp_res
                                        if exp_res.get("success"):
                                            st.success(f"🎉 已匯出 {exp_res.get('count', 0)} 筆對話訓練樣本！")
                                        else:
                                            st.warning(f"匯出未完成：{exp_res}")
                                    except Exception as e_exp:
                                        st.error(f"匯出失敗: {e_exp}")
                        _g_exp = st.session_state.get("last_gemini_chat_exp")
                        if isinstance(_g_exp, dict) and _g_exp.get("success") and _g_exp.get("output_path"):
                            _g_path = Path(str(_g_exp["output_path"]))
                            if _g_path.exists():
                                st.download_button(
                                    label=f"💾 下載 {_g_path.name} ({_g_exp.get('count', 0)} 筆)",
                                    data=_g_path.read_bytes(),
                                    file_name="law_exam_gemini_sft_chat.jsonl",
                                    mime="application/jsonl",
                                    key="dl_law_exam_gemini_sft_chat_jsonl",
                                )
                        drive_notes = get_google_drive_notes_list()
                        if drive_notes:
                            sub_counts_dict = {}
                            for n in drive_notes:
                                sub_counts_dict[n["subject"]] = sub_counts_dict.get(n["subject"], 0) + 1
                            cat_summary = "、".join(f"{s} {c} 份" for s, c in sorted(sub_counts_dict.items(), key=lambda x: -x[1])[:8])
                            st.caption(f"⚡ 目前已歸檔 **{len(drive_notes)} 份** 個人筆記（涵蓋 {cat_summary} 等全台法學考科）：")


                            CIVIL_GROUP = ["民總", "債總", "債各", "物權", "身分法", "民法", "民法考古題"]
                            CRIM_GROUP = ["刑總", "刑分", "刑法考古題"]
                            PUB_GROUP = ["憲法", "行政法", "公法考古題"]
                            COMM_GROUP = ["商事法", "保險法"]
                            IP_GROUP = ["專利法", "商標法", "著作權法", "智慧財產權法"]


                            civil_count = sum(1 for n in drive_notes if n["subject"] in CIVIL_GROUP)
                            crim_count = sum(1 for n in drive_notes if n["subject"] in CRIM_GROUP)
                            pub_count = sum(1 for n in drive_notes if n["subject"] in PUB_GROUP)
                            comm_count = sum(1 for n in drive_notes if n["subject"] in COMM_GROUP)
                            ip_count = sum(1 for n in drive_notes if n["subject"] in IP_GROUP)


                            sft_cat_opts = [
                                f"全部科目 (全庫共 {len(drive_notes)} 份)",
                                f"🌟 【民法全輯】(總則/債編/物權/身分 共 {civil_count} 份)",
                                f"🌟 【刑法全輯】(刑總/刑分 共 {crim_count} 份)",
                                f"🌟 【公法全輯】(憲法/行政法 共 {pub_count} 份)",
                                f"🌟 【商事法全輯】(公司/證交/保險 共 {comm_count} 份)",
                                f"🌟 【智財全輯】(專利/商標/著作權 共 {ip_count} 份)"
                            ]
                            for s, c in sorted(sub_counts_dict.items(), key=lambda x: -x[1]):
                                sft_cat_opts.append(f"【{s}】(共 {c} 份)")


                            col_d1, col_d2 = st.columns([1, 2])
                            with col_d1:
                                filter_sub_label = st.selectbox("筆記科目篩選：", sft_cat_opts, key="sft_filter_sub")


                            if "全部科目" in filter_sub_label:
                                sub_notes = drive_notes
                                filter_sub = "全部科目"
                            elif "民法全輯" in filter_sub_label:
                                sub_notes = [n for n in drive_notes if n["subject"] in CIVIL_GROUP]
                                filter_sub = "民法全輯"
                            elif "刑法全輯" in filter_sub_label:
                                sub_notes = [n for n in drive_notes if n["subject"] in CRIM_GROUP]
                                filter_sub = "刑法全輯"
                            elif "公法全輯" in filter_sub_label:
                                sub_notes = [n for n in drive_notes if n["subject"] in PUB_GROUP]
                                filter_sub = "公法全輯"
                            elif "商事法全輯" in filter_sub_label:
                                sub_notes = [n for n in drive_notes if n["subject"] in COMM_GROUP]
                                filter_sub = "商事法全輯"
                            elif "智財全輯" in filter_sub_label:
                                sub_notes = [n for n in drive_notes if n["subject"] in IP_GROUP]
                                filter_sub = "智慧財產權法全輯"
                            else:
                                filter_sub = filter_sub_label.split("【")[1].split("】")[0]
                                sub_notes = [n for n in drive_notes if n["subject"] == filter_sub]


                            with col_d2:
                                all_distill_label = f"🌟 【全部分析】批次分析並蒸餾此分類全部筆記 (共 {len(sub_notes)} 份)"
                                note_opts = [all_distill_label] + [
                                    f"【{n['subject']}】{n['filename']} ({n['size_mb']:.2f} MB)" + (f" 🎯已提煉 {n['distilled_count']} 筆" if n['distilled_count'] > 0 else "")
                                    for n in sub_notes
                                ]
                                sel_sft_note = st.selectbox("選擇欲蒸餾之雲端筆記：", note_opts, key="sft_sel_note")


                            if sel_sft_note == all_distill_label:
                                st.info(f"💡 已選擇【全部分析】！系統將批次遍歷【{filter_sub}】全部 **{len(sub_notes)} 份** 筆記，透過 Gemini Flash OCR 文字辨識執行高精度手寫辨識、爭點提煉與 SFT 微調語料蒸餾，並即時合併寫入 SFT 微調庫。")
                                c_btn_a1, c_btn_a2 = st.columns([2, 1])
                                with c_btn_a1:
                                    if st.button(f"🚀 一鍵啟動全部分析：批次多模態 OCR 蒸餾並入庫 (共 {len(sub_notes)} 份)", type="primary", key="btn_distill_all_drive_sft"):
                                        prog_bar_dist = st.progress(0.0)
                                        status_dist = st.empty()
                                        total_new_samples = []
                                        success_files = 0
                                        failed_files = 0


                                        for idx_d, d_note in enumerate(sub_notes, 1):
                                            status_dist.text(f"正在蒸餾 [{idx_d}/{len(sub_notes)}]: 《{d_note['filename'][:25]}...》")
                                            prog_bar_dist.progress(idx_d / len(sub_notes))
                                            try:
                                                cur_samples = distill_single_note_file(d_note["path"], max_pages=0)
                                                if cur_samples:
                                                    total_new_samples.extend(cur_samples)
                                                    success_files += 1
                                            except Exception as e_dist_single:
                                                failed_files += 1


                                        prog_bar_dist.progress(1.0)
                                        status_dist.text("✅ 全選筆記批次蒸餾完成！")
                                        pass  # editorial UI: no balloons
                                        st.success(f"🎉 全部分析蒸餾完成！共處理 {len(sub_notes)} 份筆記（成功 {success_files} 份，失敗 {failed_files} 份），成功提煉出 **{len(total_new_samples)} 組** 高品質 SFT 法學微調樣本！")
                                        if total_new_samples:
                                            with st.expander("🔍 檢視本次提煉之精華考點預覽 (前 10 組)", expanded=True):
                                                for s_idx, s in enumerate(total_new_samples[:10], 1):
                                                    st.markdown(f"**【樣本 {s_idx}】ID: `{s.get('id')}`**")
                                                    st.caption(f"指令 (Instruction): {s.get('instruction')}")
                                                    st.markdown(f"**題目情境 (Input)**：\n{s.get('input')}")
                                                    st.markdown(f"**示範解答 (Output)**：\n{s.get('output')}")
                                                    st.divider()
                                with c_btn_a2:
                                    if st.button("🔄 同步 Google Drive 最新筆記", key="btn_sync_sft_notes"):
                                        with st.spinner("正在同步..."):
                                            c = sync_all_drive_notes_to_samsung_notes()
                                            load_all_drive_notes.clear()
                                            st.success(f"同步完成！新增/更新 {c} 份筆記。")
                                            st.rerun()
                            elif sel_sft_note:
                                sel_note_idx = note_opts.index(sel_sft_note) - 1
                                target_note = sub_notes[sel_note_idx]


                                c_btn_a1, c_btn_a2 = st.columns([2, 1])
                                with c_btn_a1:
                                    if st.button("🚀 啟動此份雲端筆記多模態 OCR 蒸餾並寫入 SFT 微調庫", type="primary", key="btn_distill_drive_sft"):
                                        with st.spinner(f"⚖️ 正在運用 Gemini Flash 解析《{target_note['filename']}》手寫法條、爭點肯否二說與實務判例..."):
                                            try:
                                                new_samples = distill_single_note_file(target_note["path"], max_pages=0)
                                                if new_samples:
                                                    pass  # editorial UI: no balloons
                                                    st.success(f"🎉 蒸餾成功！自《{target_note['filename']}》中成功提煉出 **{len(new_samples)} 組** 高品質 SFT 法學微調樣本，並已自動同步合併至主微調大庫！")
                                                    with st.expander("🔍 檢視本次提煉之精華考點預覽", expanded=True):
                                                        for s_idx, s in enumerate(new_samples, 1):
                                                            st.markdown(f"**【樣本 {s_idx}】ID: `{s.get('id')}`**")
                                                            st.caption(f"指令 (Instruction): {s.get('instruction')}")
                                                            st.markdown(f"**題目情境 (Input)**：\n{s.get('input')}")
                                                            st.markdown(f"**示範解答 (Output)**：\n{s.get('output')}")
                                                            st.divider()
                                                else:
                                                    st.warning("未能從此檔案中辨識出足夠的法學爭點，請確認檔案內容或稍後重試。")
                                            except Exception as de:
                                                st.error(f"蒸餾處理失敗: {de}")
                                with c_btn_a2:
                                    if st.button("🔄 同步 Google Drive 最新筆記", key="btn_sync_sft_notes_single"):
                                        with st.spinner("正在同步..."):
                                            c = sync_all_drive_notes_to_samsung_notes()
                                            load_all_drive_notes.clear()
                                            st.success(f"同步完成！新增/更新 {c} 份筆記。")
                                            st.rerun()
                        else:
                            st.info("💡 目前 Google Drive 尚無筆記檔案。")
                            if st.button("🔄 一鍵自 Google Drive「資源」目錄同步所有法學筆記"):
                                with st.spinner("正在同步..."):
                                    c = sync_all_drive_notes_to_samsung_notes()
                                    load_all_drive_notes.clear()
                                    st.success(f"同步完成！共匯入 {c} 份筆記檔案。")
                                    st.rerun()


                elif not is_developer():
                    st.warning("🔒 【SFT 筆記蒸餾上傳已鎖定】寫入共用筆記庫與 SFT 微調庫僅限開發者本人操作，請於左側邊欄輸入開發者金鑰解鎖。")
                else:
                    up_file = st.file_uploader(
                        "選擇手寫/打字筆記檔案（支援 PDF, PNG, JPG, WEBP, Word docx）：",
                        type=["pdf", "png", "jpg", "jpeg", "webp", "docx"],
                        key="sft_note_uploader"
                    )


                    if up_file is not None:
                        st.info(f"📄 已選擇檔案：`{up_file.name}` ({len(up_file.getvalue()) / (1024*1024):.2f} MB)")
                        if st.button("🚀 啟動多模態 OCR 辨識並蒸餾寫入 SFT 微調庫", type="primary", key="btn_distill_sft"):
                            with st.spinner("⚖️ 正在運用 Gemini Flash 解析手寫法條、爭點肯否二說與實務判例，並轉化為標準 SFT 資料..."):
                                try:

                                    # 1. 建立獨立檔案永久典藏至社群筆記庫，並實時連動注入六法註記大典
                                    arch_res = archive_uploaded_note(
                                        file_bytes=up_file.getvalue(),
                                        filename=up_file.name,
                                        subject="法學筆記",
                                        summary=f"考生上傳之《{up_file.name}》"
                                    )


                                    from ingest_user_notes_to_sft import ingest_single_uploaded_file
                                    new_samples = ingest_single_uploaded_file(up_file.getvalue(), up_file.name)
                                    if new_samples:
                                        pass  # editorial UI: no balloons
                                        st.success(f"🎉 蒸餾成功！自《{up_file.name}》中成功提煉出 **{len(new_samples)} 組** 高品質 SFT 法學微調樣本，並已自動新建獨立檔案 `{arch_res.get('archive_filename', up_file.name)}` 永久典藏至社群筆記庫與六法大典！")
                                        with st.expander("🔍 檢視本次提煉之精華考點預覽", expanded=True):
                                            for s_idx, s in enumerate(new_samples, 1):
                                                st.markdown(f"**【樣本 {s_idx}】ID: `{s.get('id')}`**")
                                                st.caption(f"指令 (Instruction): {s.get('instruction')}")
                                                st.markdown(f"**題目情境 (Input)**：\n{s.get('input')}")
                                                st.markdown(f"**示範解答 (Output)**：\n{s.get('output')}")
                                                st.divider()
                                    else:
                                        st.warning("未能從此檔案中辨識出足夠的法學爭點，請確認檔案清晰度或是否包含法律筆記內容。但該檔案已成功新建獨立檔案典藏至社群庫！")
                                except Exception as de:
                                    st.error(f"蒸餾處理失敗: {de}")


                    # 社群考生共享講義與讀書筆記寶庫
                    st.divider()
                    comm_notes_all = load_community_notes()
                    st.markdown(f"#### 👥 全民共享講義筆記寶庫（已永久典藏 {len(comm_notes_all)} 份社群筆記）")
                    st.caption("所有考生手動上傳之手寫/PDF筆記均新建獨立檔案永久保存，供後人研讀並實時注入六法條文註記：")
                    if comm_notes_all:
                        for c_note in comm_notes_all:
                            c_n_title = c_note.get("filename", "法學筆記")
                            c_n_sub = c_note.get("subject", "法學")
                            c_n_uploader = c_note.get("uploader", "社群考生")
                            c_n_time = c_note.get("uploaded_at", "")
                            c_n_path = c_note.get("file_path", "")
                            c_n_size = c_note.get("size_kb", 0)


                            with st.expander(f"📄 【{c_n_sub}】《{c_n_title}》 ｜ 👤 {c_n_uploader} ｜ 📅 {c_n_time} ({c_n_size} KB)"):
                                st.caption(f"檔案路徑：`{c_note.get('relative_path')}`")
                                if not is_developer():
                                    st.warning("🔒 基於著作權保護，未獲授權僅能調閱法規與公開判決，筆記與教材請輸入開發者金鑰解鎖。")
                                elif c_n_path and Path(c_n_path).exists():
                                    try:
                                        with open(c_n_path, "rb") as bf:
                                            st.download_button(
                                                label=f"💾 下載此份筆記檔案 ({c_n_size} KB)",
                                                data=bf.read(),
                                                file_name=c_n_title,
                                                key=f"dl_cn_{c_note.get('note_id')}"
                                            )
                                    except Exception as _exc:
                                        logger.debug("suppressed: %s", _exc)
                    else:
                        st.info("💡 目前社群筆記寶庫中暫無外部上傳檔案。您在此上傳的任何講義或手寫筆記，系統都將建立獨立檔案典藏入庫！")


            with sft_tab2:
                st.subheader("📚 全考科整合：依體系合併為單一完整 PDF 與全科文字自動提取")
                st.write("直接將一整個法學考科（如身分法 27 份、民總 21 份、刑分 16 份、商事法 20 份、保險法 17 份等）所有零散筆記依據法學章節體系邏輯順序，拼接合併為【單一完整 PDF】方便平日研讀，或啟動【全科文字自動提取】彙編為 Markdown 大典並直接批次入庫！")


                if not is_developer():
                    st.warning("🔒 【全考科整合筆記受著作權保護】個人法學筆記合併與全科文字自動提取僅供開發者本人授權調閱。一般訪客請於左側邊欄輸入開發者金鑰解鎖。")
                else:
                    from ingest_user_notes_to_sft import (
                        get_google_drive_notes_list, merge_subject_pdfs, extract_subject_text_corpus, get_chapter_sort_key
                    )


                    all_notes = get_google_drive_notes_list()
                    sub_dict = {}
                    for n in all_notes:
                        if "全科整合" not in n["filename"] and "全科體系" not in n["filename"] and not n["filename"].endswith("_全科筆記文字總彙編.md"):
                            sub_dict.setdefault(n["subject"], []).append(n)


                    if sub_dict:
                        all_sub_count = sum(len(nlist) for nlist in sub_dict.values())
                        CIVIL_GROUP = ["民總", "債總", "債各", "物權", "身分法", "民法"]
                        CRIM_GROUP = ["刑總", "刑分", "刑法"]
                        PUB_GROUP = ["憲法", "行政法"]
                        COMM_GROUP = ["商事法", "保險法"]
                        IP_GROUP = ["專利法", "商標法", "著作權法", "智慧財產權法"]


                        civil_notes = [n for n in all_notes if n["subject"] in CIVIL_GROUP]
                        crim_notes = [n for n in all_notes if n["subject"] in CRIM_GROUP]
                        pub_notes = [n for n in all_notes if n["subject"] in PUB_GROUP]
                        comm_notes = [n for n in all_notes if n["subject"] in COMM_GROUP]
                        ip_notes = [n for n in all_notes if n["subject"] in IP_GROUP]


                        all_choice_label = f"🌟 【全部考科】全部分析 (全庫共 {all_sub_count} 份筆記 / 講義)"
                        civil_choice_label = f"🌟 【民法全輯】(總則/債總/債各/物權/身分 共 {len(civil_notes)} 份)"
                        crim_choice_label = f"🌟 【刑法全輯】(刑總/刑分 共 {len(crim_notes)} 份)"
                        pub_choice_label = f"🌟 【公法全輯】(憲法/行政法 共 {len(pub_notes)} 份)"
                        comm_choice_label = f"🌟 【商事法全輯】(公司/證交/保險 共 {len(comm_notes)} 份)"
                        ip_choice_label = f"🌟 【智財全輯】(專利/商標/著作權 共 {len(ip_notes)} 份)"


                        sub_options = [
                            all_choice_label,
                            civil_choice_label,
                            crim_choice_label,
                            pub_choice_label,
                            comm_choice_label,
                            ip_choice_label
                        ] + [
                            f"【{s}】(共 {len(nlist)} 份筆記 / 講義)"
                            for s, nlist in sorted(sub_dict.items(), key=lambda x: -len(x[1]))
                        ]
                        sel_sub_label = st.selectbox("請選擇欲處理的法學考科：", sub_options, key="merge_sub_select")
                        if sel_sub_label == all_choice_label:
                            sel_subject = "全部考科"
                            sub_notes = [n for nlist in sub_dict.values() for n in nlist]
                        elif sel_sub_label == civil_choice_label:
                            sel_subject = "民法全輯"
                            sub_notes = civil_notes
                        elif sel_sub_label == crim_choice_label:
                            sel_subject = "刑法全輯"
                            sub_notes = crim_notes
                        elif sel_sub_label == pub_choice_label:
                            sel_subject = "公法全輯"
                            sub_notes = pub_notes
                        elif sel_sub_label == comm_choice_label:
                            sel_subject = "商事法全輯"
                            sub_notes = comm_notes
                        elif sel_sub_label == ip_choice_label:
                            sel_subject = "智財全輯"
                            sub_notes = ip_notes
                        else:
                            sel_subject = sel_sub_label.split("【")[1].split("】")[0]
                            sub_notes = sub_dict[sel_subject]


                        with st.expander(f"📋 展開檢視【{sel_subject}】所收錄的 {len(sub_notes)} 份章節檔案清單（已依體系順序排列）", expanded=False):
                            sorted_sub_notes = sorted(sub_notes, key=lambda x: (x.get("subject", ""), get_chapter_sort_key(x["path"])))
                            for s_idx, sn in enumerate(sorted_sub_notes, 1):
                                badge = "⚡ 已快取" if sn["is_cached"] else "📄 待提取"
                                dist_badge = f" ｜ 🎯 已提煉 {sn['distilled_count']} 組 SFT" if sn["distilled_count"] > 0 else ""
                                st.write(f"{s_idx}. **《{sn['filename']}》** (`{sn['size_mb']:.2f} MB`) ｜ {badge}{dist_badge}")


                        st.divider()


                        c_op1, c_op2 = st.columns(2)


                        with c_op1:
                            st.markdown(f"### 📑 方案一：合併為《{sel_subject}》單一完整 PDF")
                            st.caption(f"自動依據章節法理順序（如親屬總論 -> 婚約 -> 婚姻...至扣減權）高速拼接本考科所有 {len(sub_notes)} 份 PDF，生成一個完整可離線劃記閱讀的超大 PDF。")
                            if st.button(f"🚀 開始合併【{sel_subject}】全科為單一 PDF", type="primary", key="btn_run_merge_pdf"):
                                with st.spinner(f"正在使用高精度 C++ 引擎依章節順序拼接【{sel_subject}】各章頁面..."):
                                    try:
                                        merge_res = merge_subject_pdfs(sel_subject)
                                        st.session_state[f"merged_pdf_{sel_subject}"] = merge_res
                                        pass  # editorial UI: no balloons
                                        st.success(f"🎉 合併成功！已生成《{merge_res['output_path'].name}》")
                                    except Exception as me:
                                        st.error(f"合併失敗: {me}")


                            if f"merged_pdf_{sel_subject}" in st.session_state:
                                m_info = st.session_state[f"merged_pdf_{sel_subject}"]
                                st.info(f"📄 總頁數：**{m_info['total_pages']} 頁** ｜ 檔案大小：**{m_info['file_size_mb']:.2f} MB**")
                                if not is_developer():
                                    st.warning("🔒 基於著作權保護，未獲授權僅能調閱法規與公開判決，筆記與教材請輸入開發者金鑰解鎖。")
                                elif m_info["output_path"].exists():
                                    try:
                                        with open(m_info["output_path"], "rb") as f_pdf:
                                            st.download_button(
                                                label=f"⬇️ 立即下載【{sel_subject}】全科整合手寫體系總筆記 PDF",
                                                data=f_pdf.read(),
                                                file_name=m_info["output_path"].name,
                                                mime="application/pdf",
                                                key="btn_dl_merged_pdf"
                                            )
                                    except OSError as e_pdf_io:
                                        st.warning(f"讀取合併 PDF 失敗：{e_pdf_io}")


                        with c_op2:
                            st.markdown(f"### ⚡ 方案二：全科自動文字提取與彙編")
                            st.caption(f"自動遍歷【{sel_subject}】所有 {len(sub_notes)} 份檔案，優先調用高速快取與數位字；若為手寫筆記掃描檔則由 Gemini Flash 辨識並彙整為單一 Markdown 筆記大典。")
                            ocr_flag = st.checkbox("自動對手寫掃描檔啟用 Gemini Flash 多模態 OCR", value=True, key="chk_auto_ocr_full")


                            if st.button(f"⚡ 開始全自動文字提取【{sel_subject}】全科筆記", type="primary", key="btn_run_extract_corpus"):
                                prog_bar = st.progress(0.0)
                                status_text = st.empty()


                                def ui_progress(cur, total, fname):
                                    prog_bar.progress(cur / total)
                                    status_text.text(f"正在提取 [{cur}/{total}]: 《{fname[:25]}...》")


                                with st.spinner(f"正在遍歷與提取【{sel_subject}】全考科文字..."):
                                    try:
                                        corpus_res = extract_subject_text_corpus(
                                            sel_subject,
                                            auto_ocr=ocr_flag,
                                            progress_callback=ui_progress
                                        )
                                        st.session_state[f"corpus_{sel_subject}"] = corpus_res
                                        prog_bar.progress(1.0)
                                        status_text.text("全科文字提取完成！")
                                        pass  # editorial UI: no balloons
                                        st.success(f"🎉 提取成功！全科彙整共提取 **{corpus_res['total_chars']:,} 字元**（共 {corpus_res['total_notes']} 份檔案）。")
                                    except Exception as ce:
                                        st.error(f"文字提取失敗: {ce}")


                            if f"corpus_{sel_subject}" in st.session_state:
                                c_info = st.session_state[f"corpus_{sel_subject}"]
                                st.info(f"📝 總文字量：**{c_info['total_chars']:,} 字元** ｜ 收錄章節：**{c_info['total_notes']} 章**")
                                if not is_developer():
                                    st.warning("🔒 基於著作權保護，未獲授權僅能調閱法規與公開判決，筆記與教材請輸入開發者金鑰解鎖。")
                                else:
                                    st.download_button(
                                        label=f"⬇️ 立即下載【{sel_subject}】全科筆記文字總彙編 Markdown",
                                        data=c_info["full_text"].encode("utf-8"),
                                        file_name=f"{sel_subject}_全科筆記文字總彙編.md",
                                        mime="text/markdown",
                                        key="btn_dl_corpus_md"
                                    )
                                    with st.expander(f"🔍 檢視【{sel_subject}】全科文字彙總預覽 (前 2,000 字)", expanded=False):
                                        st.markdown(c_info["full_text"][:2000] + "\n\n*(篇幅過長，已截斷預覽，完整全文請點擊上方按鈕下載)*")
                    else:
                        st.info("目前尚未偵測到任何法學筆記檔案。")


            with sft_tab3:
                if not is_developer():
                    st.warning("🔒 【手寫筆記大庫受著作權保護】個人 Samsung Notes 手寫法學筆記檔案僅供開發者授權檢視。請於側邊欄輸入開發者金鑰解鎖。")
                else:
                    from ingest_user_notes_to_sft import get_google_drive_notes_list
                    all_dn = get_google_drive_notes_list()
                    st.subheader(f"📂 SamsungNotes 已永久歸檔之個人法學筆記 ({len(all_dn)} 份)")
                    if all_dn:
                        st.caption(f"目前已於雲端硬碟永久歸檔 **{len(all_dn)} 份** 手寫與打字法學筆記：")
                        sub_dict = {}
                        for n in all_dn:
                            sub_dict.setdefault(n["subject"], []).append(n)


                        for s_name, n_list in sub_dict.items():
                            with st.expander(f"📁 【{s_name}】共 {len(n_list)} 份筆記檔案", expanded=False):
                                for nf in n_list:
                                    status_str = " | ⚡ 已快取" if nf["is_cached"] else ""
                                    dist_str = f" | 🎯 已提煉 {nf['distilled_count']} 組 SFT" if nf["distilled_count"] > 0 else ""
                                    st.write(f"- 📄 **《{nf['filename']}》** ｜ 大小：`{nf['size_mb']:.2f} MB`{status_str}{dist_str}")
                    else:
                        st.info("目前尚未有手寫筆記檔案。")


                    # 開發者檔案庫總管快捷展開入口
                    st.markdown("---")
                    c_dev_hub1, c_dev_hub2 = st.columns([2.5, 1.5])
                    with c_dev_hub1:
                        st.markdown("#### 🛠️ 開發者檔案庫總管 (在線檢視・體系組織・依內容智慧重命名)")
                        st.caption("您已獲開發者授權，可直接於下方展開全功能檔案總管：支援在線 PDF / 圖片預覽閱讀、考科體系組織與依據內文爭點一鍵 AI 智慧重命名。")
                    with c_dev_hub2:
                        toggle_dev_hub = st.toggle("📂 展開檔案庫總管與重命名面板", value=False, key="toggle_sft_dev_hub")


                    if toggle_dev_hub:
                        from developer_file_manager import render_developer_file_manager
                        render_developer_file_manager()


                    st.divider()
                    st.subheader("📝 個人筆記核心精華考點庫")
                    user_sft_file = Path(DATA_DIR) / "training_data" / "law_exam_user_notes_sft.jsonl"
                    if user_sft_file.exists():
                        try:
                            user_samples = []
                            with open(user_sft_file, "r", encoding="utf-8") as f_us:
                                for line in f_us:
                                    l = line.strip()
                                    if l:
                                        user_samples.append(json.loads(l))
                            st.caption(f"已提煉 **{len(user_samples)} 組** 手寫筆記專屬微調題解：")
                            for u_idx, us in enumerate(user_samples[:10], 1):
                                with st.expander(f"📌 【筆記題解 {u_idx}】{us.get('input', '')[:40]}..."):
                                    st.caption(f"**指令**：{us.get('instruction')}")
                                    st.write(f"**題目**：\n{us.get('input')}")
                                    st.info(f"**解答**：\n{us.get('output')}")
                        except Exception as ue:
                            st.error(f"讀取筆記微調資料失敗: {ue}")
                    else:
                        st.info("目前尚未生成個人筆記 SFT 檔案。")


            with sft_tab4:
                if not is_developer():
                    st.warning("🔒 【開發者資料庫總覽與規格已鎖定】伺服器本機資料集路徑與訓練規格僅供開發者授權檢視。請於左側邊欄輸入開發者金鑰解鎖。")
                else:
                    st.subheader("📊 筆記精煉資料庫總覽與規格")

                    def _count_jsonl_lines(fp: Path) -> Tuple[Optional[int], bool, int]:
                        """動態統計 JSONL 筆數：<=50MB 精確計算，超大檔案以 2MB 樣本動態推估並快取，避免阻塞 UI。"""
                        if not fp.exists():
                            return None, False, 0
                        try:
                            stt = fp.stat()
                            f_size = stt.st_size
                            cache_key = (str(fp), stt.st_mtime, f_size)
                            cache_dict = globals().setdefault("_SFT_JSONL_COUNT_CACHE", {})
                            if cache_key in cache_dict:
                                return cache_dict[cache_key]
                            if f_size == 0:
                                res = (0, False, 0)
                            elif f_size <= 50 * 1024 * 1024:
                                lines_n = 0
                                last_byte = b"\n"
                                with open(fp, "rb") as f_cnt:
                                    while True:
                                        buf = f_cnt.read(4 * 1024 * 1024)
                                        if not buf:
                                            break
                                        lines_n += buf.count(b"\n")
                                        last_byte = buf[-1:]
                                if last_byte != b"\n":
                                    lines_n += 1
                                res = (lines_n, False, f_size)
                            else:
                                sample_sz = 2 * 1024 * 1024
                                with open(fp, "rb") as f_cnt:
                                    sample = f_cnt.read(sample_sz)
                                s_lines = sample.count(b"\n")
                                est = int(round(f_size * (s_lines / max(1, len(sample))))) if s_lines > 0 else 1
                                res = (est, True, f_size)
                            cache_dict[cache_key] = res
                            return res
                        except Exception:
                            return None, False, 0

                    def _fmt_jsonl_stat(stat_tuple: Tuple[Optional[int], bool, int], fallback: str) -> str:
                        cnt, is_est, f_size = stat_tuple
                        if cnt is None:
                            return fallback
                        if not is_est:
                            return f"{cnt:,} 筆"
                        size_label = f"{f_size / (1024**3):.2f} GB" if f_size >= 1024**3 else f"{f_size / (1024**2):.0f} MB"
                        return f"約 {cnt:,} 筆 ({size_label})"
                    ver_file = Path(DATA_DIR) / "training_data" / "law_exam_verified_sft.jsonl"
                    mas_file = Path(DATA_DIR) / "training_data" / "law_exam_master_sft_unified.jsonl"
                    bal_file = Path(DATA_DIR) / "training_data" / "law_exam_balanced_weighted_sft.jsonl"
                    ver_stat = _count_jsonl_lines(ver_file)
                    bal_stat = _count_jsonl_lines(bal_file)
                    mas_stat = _count_jsonl_lines(mas_file)
                    c1, c2, c3 = st.columns(3)
                    c1.metric("純核實核心庫 (100% 真跡)", _fmt_jsonl_stat(ver_stat, "建構中 / 未放置於本機"))
                    c2.metric("混合加權平衡庫 (推薦)", _fmt_jsonl_stat(bal_stat, "未放置於本機 (節省空間)"))
                    c3.metric("全量統一大庫", _fmt_jsonl_stat(mas_stat, "未放置於本機 (節省空間)"))
                    ver_str = _fmt_jsonl_stat(ver_stat, "動態統計")
                    bal_str = _fmt_jsonl_stat(bal_stat, "動態統計")
                    mas_str = _fmt_jsonl_stat(mas_stat, "動態統計")
                    st.markdown(f"""

                    #### 🛡️ Hugging Face Arrow 綱要相容保證：

                    每一筆 SFT 樣本均嚴格標準化為 5 大核心欄位，徹底杜絕訓練資料載入與分詞之型別異常：

                    - `id`: 樣本唯一識別碼

                    - `source_type`: 資料來源識別（手寫筆記 / 真實判決 / 憲法法庭 / 名師講義 / 模擬題庫 / 合成推理底模）

                    - `instruction`: 任務系統指令（IRAC 申論、一試單選、評分診斷）

                    - `input`: 案例情境或題目題幹

                    - `output`: 標準完整解答或標準試題解析



                    #### ⚖️ 資料庫組成比例與實證透明度 (Synthesis Ratio Disclosure)：

                    - **純核實核心庫 ({ver_str})**：取自真實實質裁判、憲法法庭判決、歷年司律真題及考生個人筆記。

                    - **混合加權平衡庫 ({bal_str})**：依 `source_type` 加權平衡真實高價值核心資料與結構化推理模板 (`synthesized_judicial_reasoning`)。

                    - **全量統一大庫 ({mas_str})**：依實際檔案統計筆數計算，使用者應依 `source_type` 欄位區隔真實裁判（`verified_*`）與模板（`synthetic_*`）。

                    - **標籤語意說明**：`source_type` 欄位以 `verified_` 前綴標記，係指資料來自非合成之真實政府裁判或考題採集管道（相對於模板生成資料），非代表每筆法學論述經由國家考試閱卷委員逐字人工法學公證。



                    #### 🔄 兩種「續訓」技術模式之嚴謹區別：

                    1. **同環境 Checkpoint 斷點續訓 (In-Session Resumption)**：

                       - 透過 `RESUME_FROM_CHECKPOINT=True`；

                       - **完整恢復**：模型權重 + AdamW 優化器狀態矩陣 + 學習率排程步數 + 亂數種子，無損接續前次中斷點。

                    2. **跨 Session LoRA 熱啟動微調 (Cross-Session Continual Warm Start)**：

                       - 透過 `EXISTING_LORA_PATH` 指定已導出之 LoRA 目錄或 Zip 檔；

                       - **僅繼承權重**：優化器與學習率會重新初始化，展開第二階段增量遷移微調。



                    #### 📜 資料性質與著作權遵循界限 (Legal & Copyright Boundaries)：

                    - **公開公務資訊 (公共領域)**：實務裁判書、憲法裁判、公報、法規命令及考選部公務真題，依《著作權法》第 9 條第 1 項規定依法不得為著作權之標的，屬開放公務資訊。

                    - **私人研析與學術文獻**：個人手寫筆記為考生著作，名師講義學說為著作人版權；依《著作權法》第 52 條及第 65 條，合理使用（Fair Use）之成立須視具體利用之目的、性質、所利用之質與量及其對潛在市場之影響個案審酌，本專案聲明僅為內部工程用途與限制提示，非授權判定，亦不具法律豁免效力；未獲權利人授權嚴禁將受保護教材進行公開傳輸、發布或商業營利。

                    - **用途與免責聲明**：本資料集與微調模型純屬內部學術研究與個人自律解題訓練，使用者應自負資料來源之合法性責任；模型產生之推論亦不得取代合格律師之正式法律諮詢。



                    #### 🚀 Google Colab / Kaggle 雲端微調執行指南：

                    1. **Colab 訓練**：開啟專案目錄下 `train_colab.ipynb`，直接掛載 Google Drive 讀取資料集；

                    2. **Kaggle 訓練**：開啟 `train_kaggle.ipynb`，支援自訂/官方平衡庫（具備全檔串流校驗與 SHA-256 審計）或推薦使用 Private Dataset 本地掛載；

                    3. **顯卡規格**：Unsloth 4-bit 顯存優化核心限定使用 NVIDIA GPU（T4 / V100 / A100 / L4），不支援 TPU。

                    """)

    elif (globals().get("MODE_INGEST") and app_mode == globals().get("MODE_INGEST")) or any(k in str(app_mode) for k in ["大庫", "入庫", "judgements", "judgments", "擴充", "刪原檔"]):

        if not is_developer():
            st.header("📦 裁判資料庫管理與入庫維護")
            st.warning("🔒 【開發者模式已鎖定】此區僅限系統開發者使用，請於左側邊欄輸入開發者金鑰解鎖。")
        else:
            render_judgements_ingest_view()

    elif app_mode == MODE_DEV_MANAGER or any(k in app_mode for k in ["檔案總管", "檔案庫", "總管"]):

        if not is_developer():
            st.header("🛠️ 開發者檔案庫總管")
            st.warning("🔒 【開發者模式已鎖定】此功能專供系統管理員與開發者進行法學講義筆記在線檢視、考科組織與依內容智慧重命名。請於左側邊欄輸入開發者金鑰解鎖。")
        else:
            with st.expander("🛠️ 一鍵增量維運閉環 ＆ 雙層訓練飛輪 ＆ Top 黃金裁判 LLM 精標", expanded=False):
                _c_inc, _c_llm = st.columns(2)
                with _c_inc:
                    st.markdown("**🔄 一鍵增量維運閉環 (`incremental_pipeline.py`)**")
                    try:
                        from incremental_pipeline import get_pipeline_status
                        _pstat = get_pipeline_status()
                        st.caption(
                            f"上次同步：`{_pstat.get('last_run_at')}`｜"
                            f"需同步：`{'是' if _pstat.get('needs_sync') else '否'}`｜"
                            f"Sidecar：`{'乾淨' if (_pstat.get('integrity') or {}).get('sidecars_clean') else '有殘留'}`"
                        )
                    except Exception as _pe:
                        st.caption(f"狀態載入失敗：{_pe}")
                    if st.button("🚀 執行增量維運（淨化→KG→GRPO→飛輪）", key="btn_dev_run_incremental", width="stretch"):
                        with st.spinner("正在執行增量淨化、四維圖譜、GRPO 與飛輪資料更新..."):
                            from incremental_pipeline import run_incremental_pipeline
                            st.json(run_incremental_pipeline(force=True))
                with _c_llm:
                    st.markdown("**✨ 黃金裁判 LLM 精標 (`llm_gold_refiner.py`)**")
                    try:
                        from llm_gold_refiner import get_llm_refine_status
                        _lstat = get_llm_refine_status()
                        st.caption(
                            f"已精標：`{_lstat.get('llm_verified_rows', 0):,}` 筆｜"
                            f"檢查點：`{_lstat.get('checkpoint_rows', 0):,}` 筆"
                        )
                    except Exception as _le:
                        st.caption(f"狀態載入失敗：{_le}")
                    _llm_lim = st.number_input("單批上限筆數", min_value=5, max_value=5000, value=50, step=25, key="inp_dev_llm_refine_lim")
                    if st.button("✨ 啟動 LLM 精標（自動檢查 API Key）", key="btn_dev_run_llm_refine", width="stretch"):
                        with st.spinner("正在執行黃金裁判 LLM 精標..."):
                            from llm_gold_refiner import refine_gold_judgments
                            st.json(refine_gold_judgments(limit=int(_llm_lim)))

                st.divider()
                st.markdown("**🔁 P46 雙層自驅動閉環 Training 飛輪儀表板 (`engines/feedback_flywheel.py`)**")
                try:
                    from engines.feedback_flywheel import get_flywheel_metrics
                    _fm = get_flywheel_metrics()
                    _fc1, _fc2, _fc3, _fc4, _fc5 = st.columns(5)
                    _fc1.metric("回饋事件", f"{_fm.get('feedback_events', 0):,}")
                    _fc2.metric("人工覆寫", f"{_fm.get('human_overrides', 0):,}")
                    _fc3.metric("線上權重", f"{_fm.get('rerank_weights', 0):,}")
                    _fc4.metric("DPO / GRPO", f"{_fm.get('dpo_pairs', 0)} / {_fm.get('grpo_feedback_rows', 0)}")
                    _fc5.metric("待OCR媒體", f"{_fm.get('unocr_media_count', 0):,}")
                    st.caption(
                        f"無損筆記切片：`{_fm.get('user_note_chunks', 0):,}`｜"
                        f"考題反查連結：`{_fm.get('statute_exam_links', 0):,}`｜"
                        f"弱點追蹤：`{_fm.get('weak_mastery_issues', 0):,}`｜"
                        f"回歸測試集：`{_fm.get('user_regression_cases', 0):,}`｜"
                        f"驗證SFT：`{_fm.get('sft_verified_rows', 0):,}`"
                    )
                except Exception as _fme:
                    st.caption(f"飛輪指標載入失敗：{_fme}")
                if st.button("🔄 吸收閉環回饋 & 更新訓練飛輪", key="btn_dev_run_flywheel_export", type="primary", width="stretch"):
                    with st.spinner("正在將人工標註／X光糾錯／問答回饋匯出為 DPO / GRPO / SFT..."):
                        from engines.feedback_flywheel import export_flywheel_datasets
                        st.json(export_flywheel_datasets())
                try:
                    from engines.batch_ocr_pipeline import detect_available_ocr_backends
                    _ocr_info = detect_available_ocr_backends()
                    st.caption(f"🔎 批次 OCR 後端偵測：`{', '.join(_ocr_info.get('available_backends') or ['無'])}`（首選：`{_ocr_info.get('preferred')}`）")
                except Exception:
                    pass
                if st.button("🔎 執行斷點續跑批次 OCR（每次 5 份）", key="btn_dev_run_batch_ocr", width="stretch"):
                    with st.spinner("正在執行手寫筆記／掃描 PDF 批次 OCR..."):
                        from engines.batch_ocr_pipeline import run_batch_ocr
                        st.json(run_batch_ocr(max_files=5, max_pages_per_pdf=2))
            from developer_file_manager import render_developer_file_manager
            render_developer_file_manager()
