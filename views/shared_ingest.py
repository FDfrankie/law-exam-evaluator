# -*- coding: utf-8 -*-
"""Shared OpenData / batch judgment ingest developer UI."""
# -*- coding: utf-8 -*-
"""Shared Streamlit UI rendering helpers (citations, entities, textbook, ingest)."""
from services.app_core import (
    Any,
    DATA_DIR,
    JudicialOpenDataClient,
    M5_SUB_APPEAL_CHAIN,
    MODE_SEARCH,
    MODE_SIX_CODES,
    MODE_SUMMARIZER,
    OUTPUT_CATALOG_PATH,
    Path,
    REPO_CATALOG_PATH,
    SIX_CODES_TAXONOMY,
    TextbookGenerator,
    base64,
    export_textbook_docx,
    export_textbook_pdf,
    fetch_topic_context,
    get_all_cached_chapter_ids,
    get_all_topics_for_subject,
    get_available_subjects,
    get_cached_chapter,
    get_subject_syllabus,
    html,
    json,
    logger,
    navigate_to,
    os,
    parse_official_opendata_record,
    re,
    st,
    sys,
    tempfile,
    time,
    verify_developer_password,
)
from services.db_service import (
    JudicialBatchMonthCrawler,
    _cached_get_full_text,
    get_million_db_engine,
)


from views.shared_entities import is_developer

def render_judgements_ingest_view():
    if not is_developer():
        st.header("📦 裁判資料庫管理與入庫維護")
        st.warning("🔒 【開發者模式已鎖定】裁判大庫入庫、刪原檔與資料庫維運工具僅限系統開發者使用。請於左側邊欄輸入開發者金鑰解鎖。")
        return
    st.header("📦 裁判資料庫管理與入庫維護")
    with st.expander("🩺 資料健康度與一鍵同步儀表板", expanded=False):
        from views.dev_ingest_view import render_dev_health_dashboard
        render_dev_health_dashboard()
    st.write("免開終端機、免本機打指令！只要將司法院裁判壓縮檔（`.rar`、`.7z`、`.zip`、`.json`）放入 `data/judgements`，點選按鈕即可全自動低記憶體串流解壓、完成法學實質爭點分析與 IRAC 萃取，並在入庫後自動刪除原始壓縮包以釋放雲端硬碟空間！")


    op_tab_folder, op_tab_zip, op_tab_api, op_tab_core = st.tabs([
        "📂 方式一：【一鍵極速入庫】雲端硬碟 data/judgements 資料夾自動掃描 ➔ 爭點分析 ➔ 自動刪除 RAR",
        "📤 方式二：手動上傳裁判檔案 (.zip, .json, .rar, .7z)",
        "🌐 方式三：使用司法院開放平臺帳號密碼 API 直接連線同步",
        "⚡ 方式四：【母子庫架構】一鍵自百萬母庫萃取 60MB 司律精華子庫 (export_exam_core_db)"
    ])


    with op_tab_folder:
        st.markdown("""

#### 📂 雲端硬碟 `data/judgements` 資料夾一鍵全自動串流入庫與實質爭點分析

系統直接鎖定本機/雲端硬碟專用收件匣，無需開啟終端機或手動上傳！只要將下載的裁判壓縮檔（`.rar`、`.7z`、`.zip`、`.json`）放入 `data/judgements`，點選下方按鈕即可全自動低記憶體串流解壓、完成法學實質爭點分析與 IRAC 萃取，並在入庫後自動刪除原始壓縮包以釋放雲端硬碟空間！

""")

        from config import JUDGEMENTS_DIR, OPENDATA_INBOX_DIR, DATA_DIR, DEFAULT_WINDOWS_JUDGEMENTS_DIR


        # 監控目錄路徑（支援自訂覆寫，預設為 config.JUDGEMENTS_DIR）
        custom_input_path = st.session_state.get("custom_judgements_path", "")
        active_monitored_dir = Path(custom_input_path) if custom_input_path else JUDGEMENTS_DIR


        # 確保本地監控目錄實體存在（若在 Linux / Streamlit Cloud 自動於專案建立 data/judgements）
        try:
            active_monitored_dir.mkdir(parents=True, exist_ok=True)
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)


        # 彙整所有可行的實體磁碟掃描候選目錄
        candidate_scan_dirs = [active_monitored_dir]
        for extra_p in [
            JUDGEMENTS_DIR,
            DATA_DIR / "judgements",
            Path(__file__).resolve().parent / "data" / "judgements",
            DATA_DIR / "data" / "judgements",
            OPENDATA_INBOX_DIR,
            DEFAULT_WINDOWS_JUDGEMENTS_DIR,
        ]:
            if extra_p not in candidate_scan_dirs:
                candidate_scan_dirs.append(extra_p)


        target_ingest_dirs = [d for d in candidate_scan_dirs if d.exists()]


        # 彙整待處理之壓縮檔案
        queued_files = []
        for t_dir in target_ingest_dirs:
            try:
                for f in t_dir.iterdir():
                    if f.is_file() and not f.name.startswith((".", "~")) and f.suffix.lower() in (".rar", ".7z", ".zip", ".json", ".jsonl"):
                        queued_files.append(f)
            except OSError:
                continue


        # 去除重複檔案
        seen_queued = set()
        unique_queued = []
        for qf in queued_files:
            rp = str(qf.resolve()) if qf.is_symlink() else str(qf)
            if rp not in seen_queued:
                seen_queued.add(rp)
                unique_queued.append(qf)


        if unique_queued:
            st.info(f"📁 **當前鎖定目錄**：`{active_monitored_dir}`（偵測到 **{len(unique_queued)} 個** 待處理裁判打包檔）")
            tot_mb = sum([f.stat().st_size for f in unique_queued if f.exists()]) / (1024 * 1024)
            st.caption(f"📦 待入庫總容量：`{tot_mb:.2f} MB` ｜ 格式支援：.rar, .7z, .zip, .json")


            for qf in unique_queued:
                sz_mb = qf.stat().st_size / (1024 * 1024) if qf.exists() else 0
                st.markdown(f"- 📄 **`{qf.name}`** ｜ 大小：`{sz_mb:.1f} MB` ｜ 格式：`{qf.suffix.upper()}` ｜ 狀態：⏳ **待解壓分析入庫**")


            col_del_opt, col_batch_opt = st.columns([2, 1])
            with col_del_opt:
                chk_del_source = st.checkbox(
                    "🗑️ **入庫與爭點分析完成後，自動刪除原始壓縮包（釋放雲端硬碟空間）**",
                    value=True,
                    key="chk_auto_del_rar_in_app",
                    help="勾選後，每個壓縮包內的裁判全數成功寫入 SQLite 大庫並完成實質爭點分析後，系統會自動在磁碟刪除該原始 .rar/.zip 檔案，避免佔用 Google Drive 雲端空間。"
                )
            with col_batch_opt:
                batch_sz_val = st.select_slider("寫入批次大小：", options=[100, 200, 500, 1000, 2000], value=500, key="sel_batch_sz_folder")


            if st.button("🚀 一鍵啟動：低記憶體解壓入庫 ➔ 爭點智能分析 ➔ 刪除原檔釋放空間", type="primary", width="stretch", key="btn_run_folder_ingest"):
                with st.spinner("正在啟動零拷貝串流解壓與爭點分析引擎..."):
                    import gc
                    from ingest_opendata_lowmem import low_memory_ingest


                    prog_bar = st.progress(0.0)
                    prog_txt = st.empty()


                    grand_added = 0
                    all_deleted_files = []
                    grand_freed_bytes = 0


                    for idx_f, target_f in enumerate(unique_queued, 1):
                        prog_txt.info(f"⚡ [檔案 {idx_f}/{len(unique_queued)}] 正在解析與實質爭點檢定：**{target_f.name}**...")


                        def _folder_prog_cb(n_curr, cur_doc_title, skipped=0):
                            prog_txt.info(f"⚡ [檔案 {idx_f}/{len(unique_queued)}] 已寫入 SQLite: **{grand_added + n_curr:,}** 筆（略過 {skipped:,}）｜ 分析中：`{cur_doc_title[:30]}`")


                        res_ingest = low_memory_ingest(
                            target_f,
                            batch_size=batch_sz_val,
                            progress_callback=_folder_prog_cb,
                            delete_source_after_ingest=chk_del_source
                        )


                        if res_ingest.get("success"):
                            grand_added += res_ingest.get("added", 0)
                            all_deleted_files.extend(res_ingest.get("deleted_files", []))
                            grand_freed_bytes += res_ingest.get("freed_bytes", 0)
                        else:
                            st.warning(f"處理檔案 {target_f.name} 時回報：{res_ingest.get('error')}")


                        prog_bar.progress(idx_f / len(unique_queued))


                    prog_bar.progress(1.0)
                    prog_txt.empty()
                    gc.collect()


                    pass  # editorial UI: no balloons
                    freed_mb = grand_freed_bytes / (1024 * 1024)
                    del_msg = f"\n\n🗑️ **已自動刪除原始壓縮包**：`{', '.join(all_deleted_files)}`（成功為您的雲端硬碟釋放 **{freed_mb:.1f} MB** 空間！）" if all_deleted_files else ""
                    st.success(f"🎉 **大庫擴充與爭點分析全部完成！**\n\n- 📊 本次成功寫入 SQLite 大庫：**{grand_added:,}** 筆真實裁判\n- 🏛️ 目前百萬裁判大庫總筆數已達：**{get_million_db_engine().get_total_count():,}** 筆{del_msg}")
                    time.sleep(2)
                    st.rerun()
        else:
            st.info(f"📁 **當前監控目錄**：`{active_monitored_dir}`")


            # 若處於遠端 Linux 雲端伺服器 (Streamlit Cloud)，提醒雲端伺服器無法直接穿透存取本地 Windows G 槽
            is_remote_cloud_host = (sys.platform != "win32" and not active_monitored_dir.exists() and (str(active_monitored_dir).startswith(("G:", "g:", "C:", "c:", "D:", "d:")) or ":" in str(active_monitored_dir)[:3]))
            if is_remote_cloud_host:
                st.warning("⚠️ **遠端雲端主機連線提示**：當前應用程式正在遠端雲端伺服器（Linux）上運行，遠端主機無法直接跨網際網路存取您個人電腦上的本機磁碟機。")
                st.markdown("""

> [!TIP]

> 💡 **如何立即處理您本機 `data/judgements` 內的裁判壓縮包？**

>

> 1. 📤 **免安裝在線即刻入庫（最推薦）**：請切換至上方 **【📤 方式二：手動上傳裁判檔案】** 標籤頁，點選檔案上傳並選取您電腦本機 `data/judgements` 內的 `.rar` 或 `.zip` 檔案，系統即可直接在瀏覽器端串流解析入庫！

> 2. 💻 **本機自動排程即時監控**：若您希望系統全自動偵測本機磁碟資料夾中的新增檔案，只要在您的電腦開啟終端機（cmd / PowerShell），切換至專案資料夾執行 `streamlit run app.py`。本機端將直接連通 `data/judgements`，每次下載新壓縮檔放入即可一鍵解壓入庫並自動刪除原始壓縮包！

""")

            else:
                st.success("✅ 目前該資料夾內尚無待處理的裁判壓縮包。")
                st.caption(f"💡 **使用說明**：您可以在司法院資料開放平臺下載歷年月份裁判書（如 `.rar`、`.7z`、`.zip`），並直接複製到監控資料夾 `{active_monitored_dir}` 中，或利用下方上傳框直接上傳。回到本頁面點擊按鈕，系統將全自動串流解壓、完成法學實質爭點分析，並自動刪除原始壓縮包以釋放雲端硬碟空間！")


                st.markdown("##### 📥 或直接在此將裁判壓縮包上傳至監控資料夾：")
                quick_up = st.file_uploader("選取欲放入監控目錄之裁判壓縮檔 (.rar, .7z, .zip, .json, .jsonl)：", type=["rar", "7z", "zip", "json", "jsonl"], key="quick_uploader_to_judgements")
                if quick_up is not None:
                    safe_up_name = Path(str(quick_up.name or "")).name
                    if not safe_up_name or safe_up_name.startswith(".") or ".." in safe_up_name:
                        st.error("❌ 無效的檔案名稱（禁止隱藏檔或路徑穿越字元）。")
                    else:
                        base_mon_dir = Path(active_monitored_dir).resolve()
                        save_dest = (base_mon_dir / safe_up_name).resolve()
                        if not save_dest.is_relative_to(base_mon_dir):
                            st.error("❌ 偵測到路徑穿越，已拒絕寫入。")
                        else:
                            with open(save_dest, "wb") as f_save:
                                f_save.write(quick_up.getbuffer())
                            st.success(f"✅ 檔案 `{safe_up_name}` 已成功放入 `{active_monitored_dir}`！點擊下方按鈕即可重新掃描入庫。")
                            st.rerun()


            if st.button("🔄 重新掃描裁判資料夾", key="btn_rescan_judgements_empty"):
                st.rerun()


        with st.expander("⚙️ 自訂或切換監控目錄路徑", expanded=False):
            col_p1, col_p2 = st.columns([4, 1])
            with col_p1:
                new_input_dir = st.text_input("自訂監控資料夾路徑：", value=str(active_monitored_dir), key="inp_monitored_judgements_dir")
            with col_p2:
                st.write("")
                st.write("")
                if st.button("套用路徑", key="btn_apply_monitored_dir"):
                    st.session_state["custom_judgements_path"] = new_input_dir.strip()
                    st.rerun()


    with op_tab_zip:
        st.markdown("""

#### 📤 瀏覽器手動上傳裁判檔案 (.zip, .json, .rar, .7z)

若您有單一裁判檔案欲直接上傳入庫，亦可在此直接拖放上傳。系統以超低記憶體串流逐筆寫入 SQLite，全程記憶體維持在低負載安全區間！

""")

        uploaded_op_file = st.file_uploader("📂 選擇司法院開放資料檔案 (.zip, .json, .jsonl, .rar, .7z)：", type=["zip", "json", "jsonl", "rar", "7z"], key="uploader_opendata_zip")
        if uploaded_op_file is not None:
            chk_del_upload = st.checkbox("🗑️ 入庫完成後自動刪除上傳暫存檔（釋放空間）", value=True, key="chk_del_upload_temp")
            if st.button("🚀 立即以低記憶體串流解析並擴充至裁判大庫", type="primary", width="stretch", key="btn_exec_opendata_expand"):
                with st.spinner(f"正在以低記憶體串流解析【{uploaded_op_file.name}】中的裁判書..."):
                    import gc, tempfile
                    from ingest_opendata_lowmem import low_memory_ingest


                    with tempfile.NamedTemporaryFile(delete=False, suffix=Path(uploaded_op_file.name).suffix) as tmp_f:
                        uploaded_op_file.seek(0)
                        while True:
                            chunk = uploaded_op_file.read(1024 * 1024)
                            if not chunk:
                                break
                            tmp_f.write(chunk)
                        tmp_path = Path(tmp_f.name)


                    p_bar = st.progress(0.0)
                    p_text = st.empty()


                    def _stream_cb(added_count, cur_file, skipped=0):
                        p_text.info(f"⚡ 已串流寫入 SQLite 資料庫: {added_count:,} 筆（略過 {skipped:,}，目前檔案: {cur_file[:25]}...）")


                    try:
                        res = low_memory_ingest(tmp_path, batch_size=50, progress_callback=_stream_cb, delete_source_after_ingest=chk_del_upload)
                        p_bar.progress(1.0)
                        p_text.empty()
                        if res.get("success"):
                            pass  # editorial UI: no balloons
                            st.success(f"🎉 串流匯入成功！本次成功寫入 {res.get('added', 0):,} 筆裁判至 SQLite 大庫，總計已達 {res.get('total_in_db', 0):,} 筆！全程記憶體維持在低負載安全區間。")
                            time.sleep(1.5)
                            st.rerun()
                        else:
                            st.error(f"串流解析失敗: {res.get('error')}")
                    except Exception as ue:
                        st.error(f"處理異常: {ue}")
                    finally:
                        tmp_path.unlink(missing_ok=True)
                        gc.collect()


    with op_tab_api:
        st.markdown("""

#### 🌐 司法院官方 API (RESTful) 直連登入同步

依照司法院官方 API 規範，只要輸入您在司法院資料開放平臺註冊之**帳號**與**密碼**，系統將自動向 `https://data.judicial.gov.tw/jdg/api/Auth` 換取官方驗證 Token，並直接透過官方 API 調閱最新裁判書存入本地大庫！



> ⚠️ **官方連線與憑證注意**：  

> 1. 司法院伺服器之 SSL 憑證缺少 Subject Key Identifier，系統已自動啟用安全略過模式確保暢通連線。  

> 2. 司法院官方 API 規範：伺服器每日僅於**凌晨 0 時至 6 時**提供大量下載與清單服務，其餘時段司法院端可能限制訪問。

""")

        col_api_u, col_api_p = st.columns(2)
        with col_api_u:
            api_user_in = st.text_input("司法院開放平臺帳號 (user)：", key="api_judicial_user")
        with col_api_p:
            api_pwd_in = st.text_input("司法院開放平臺密碼 (password)：", type="password", key="api_judicial_pwd")


        col_api_btn1, col_api_btn2 = st.columns([2, 1])
        with col_api_btn1:
            btn_test_auth = st.button("🔑 測試連線並換取 6 小時官方 Token", width="stretch", key="btn_test_judicial_auth")
        with col_api_btn2:
            btn_clear_token = st.button("✖️ 清除 Token", width="stretch", key="btn_clear_judicial_token")
            if btn_clear_token:
                st.session_state.pop("judicial_api_token", None)
                st.session_state.pop("opendata_platform_token", None)
                st.rerun()


        if btn_test_auth:
            if not api_user_in.strip() or not api_pwd_in.strip():
                st.warning("請先輸入司法院開放平臺帳號與密碼！")
            else:
                with st.spinner("正在連線至司法院驗證伺服器 (https://data.judicial.gov.tw/jdg/api/Auth)..."):
                    from import_judicial_opendata import JudicialOpenDataClient
                    client = JudicialOpenDataClient()
                    auth_res = client.authenticate(api_user_in.strip(), api_pwd_in.strip())
                    if auth_res.get("success"):
                        st.session_state["judicial_api_token"] = auth_res["token"]
                        try:
                            _mc = JudicialBatchMonthCrawler(account=api_user_in.strip(), password=api_pwd_in.strip())
                            _od_res = _mc.login()
                            _od_tok = _od_res.get("token") if isinstance(_od_res, dict) else ""
                            if _od_tok:
                                st.session_state["opendata_platform_token"] = _od_tok
                        except Exception as _exc:
                            logger.debug("suppressed: %s", _exc)
                        st.success(f"🎉 司法院官方驗證成功！取得 Token：`{auth_res['token'][:8]}...`（有效時間 6 小時）")
                    else:
                        st.error(f"❌ 司法院驗證失敗：{auth_res.get('error')}")


        cur_token = st.session_state.get("judicial_api_token", "")
        cur_opendata_token = st.session_state.get("opendata_platform_token", "") or cur_token
        if cur_token or cur_opendata_token:
            st.info(f"✅ **目前授權狀態**：已取得司法院官方通行 Token (`{(cur_token or cur_opendata_token)[:10]}...`)")


            crawler_mode_tab1, crawler_mode_tab2, crawler_mode_tab3 = st.tabs([
                "🚀 【全自動爬蟲】多月份裁判打包檔自動下載並入庫 (免手打案號)",
                "📋 【異動清單爬取】自動拉取司法院最新裁判清單 (JList)",
                "🔍 【單筆精確調閱】依完整裁判 JID 調閱全文 (JDoc)"
            ])


            with crawler_mode_tab1:
                st.markdown("##### 🚀 司法院開放平臺全月份裁判打包檔自動爬取與入庫")
                st.caption("登入成功後，爬蟲會自動連線司法院開放平臺資料目錄，自動抓取官方打包好的各月份裁判檔（每個月份約數萬至十餘萬筆判決），直接串流下載並自動解壓入庫！")


                if st.button("🔍 步驟一：自動爬取官方可用之月份裁判清單", width="stretch", key="btn_crawl_month_datasets"):
                    with st.spinner("爬蟲正在向司法院資料目錄查詢歷年月份裁判集..."):
                        month_crawler = JudicialBatchMonthCrawler(account=api_user_in, password=api_pwd_in)
                        res_ds = month_crawler.fetch_available_month_datasets(token=cur_opendata_token)
                        if res_ds.get("success"):
                            st.session_state["crawled_month_datasets"] = res_ds.get("datasets", [])
                            st.success(f"🎉 成功抓取到 {len(st.session_state['crawled_month_datasets'])} 項官方月份裁判資料集！")
                        else:
                            st.error(f"爬取資料集清單失敗: {res_ds.get('error')}")


                crawled_datasets = st.session_state.get("crawled_month_datasets", [])
                if crawled_datasets:
                    ds_titles = [f"{ds['title']} ｜ 格式: {ds['format']} (ID: {ds['fileSetId']})" for ds in crawled_datasets]
                    sel_ds_idx = st.selectbox(
                        "請選擇欲自動下載入庫之月份資料集：",
                        range(len(crawled_datasets)),
                        format_func=lambda i: ds_titles[i],
                        key="sel_crawled_ds_idx"
                    )
                    chosen_ds = crawled_datasets[sel_ds_idx]
                    st.write(f"**資料描述**：{chosen_ds.get('desc', '月份裁判全文打包檔')}")


                    if st.button(f"📥 步驟二：自動下載並入庫【{chosen_ds['title']}】", type="primary", width="stretch", key="btn_download_month_dataset"):
                        prog_dl = st.progress(0.0)
                        stat_dl = st.empty()
                        stat_dl.info("正在連線司法院伺服器，啟動串流下載壓縮包中...")

                        def _dl_cb(bytes_done):
                            mb = bytes_done / (1024 * 1024)
                            stat_dl.info(f"已下載: {mb:.1f} MB (背景解壓縮與解析中)...")


                        month_crawler = JudicialBatchMonthCrawler(account=api_user_in, password=api_pwd_in)
                        ingest_res = month_crawler.download_and_ingest_dataset(
                            file_set_id=chosen_ds["fileSetId"],
                            title=chosen_ds["title"],
                            token=cur_opendata_token,
                            progress_cb=_dl_cb
                        )
                        prog_dl.progress(1.0)
                        if ingest_res.get("success"):
                            pass  # editorial UI: no balloons
                            st.success(f"🎉 成功下載並解壓入庫！本次新增 {ingest_res['added']:,} 筆裁判，本機大庫總計已達 {ingest_res['total']:,} 筆！")
                        else:
                            st.error(f"下載入庫失敗: {ingest_res.get('error')}")


            with crawler_mode_tab2:
                st.markdown("##### 📋 自動拉取司法院最新異動裁判清單 (JList)")
                st.caption("由司法院官方 JList 介面自動拉取近 7 日裁判異動清單，免手動輸入案號即可批次調閱入庫。")
                if st.button("📥 自動拉取近 7 日 JList 清單", width="stretch", key="btn_fetch_jlist_auto"):
                    with st.spinner("正在向司法院 API 請求 JList 異動清單..."):
                        from import_judicial_opendata import JudicialOpenDataClient
                        client = JudicialOpenDataClient()
                        jlist_res = client.fetch_jlist(cur_token)
                        if jlist_res.get("success"):
                            raw_list = jlist_res.get("data", [])
                            if isinstance(raw_list, dict):
                                raw_list = raw_list.get("LIST") or raw_list.get("list") or []
                            st.session_state["cached_jlist"] = raw_list
                            st.success(f"✅ 成功取得最新異動清單，共 {len(raw_list)} 筆裁判！")
                        else:
                            st.error(f"拉取清單失敗：{jlist_res.get('error')}（提示：官方 API 僅於每日凌晨 00:00～06:00 開放）")


                cached_jlist = st.session_state.get("cached_jlist", [])
                if cached_jlist:
                    batch_count = 1 if len(cached_jlist) <= 1 else st.slider("選擇自動下載入庫筆數：", min_value=1, max_value=min(100, len(cached_jlist)), value=min(10, len(cached_jlist)))
                    if st.button(f"🚀 自動批次下載前 {batch_count} 筆裁判全文入庫", type="primary", width="stretch", key="btn_batch_jlist_ingest"):
                        from import_judicial_opendata import JudicialOpenDataClient, parse_official_opendata_record, OUTPUT_CATALOG_PATH, REPO_CATALOG_PATH
                        import json
                        client = JudicialOpenDataClient()
                        cur_c = json.loads(OUTPUT_CATALOG_PATH.read_text(encoding="utf-8")) if OUTPUT_CATALOG_PATH.exists() else []
                        existing_ids = {x.get("case_id") for x in cur_c if x.get("case_id")}
                        added_count = 0
                        p_bar = st.progress(0.0)
                        for idx_j, jid_item in enumerate(cached_jlist[:batch_count], 1):
                            jid_str = jid_item if isinstance(jid_item, str) else str(jid_item.get("JID") or "")
                            if jid_str:
                                doc_res = client.fetch_jdoc(jid_str, cur_token)
                                if doc_res.get("success"):
                                    p_doc = parse_official_opendata_record(doc_res.get("data", {}))
                                    if p_doc and p_doc.get("case_id") and p_doc["case_id"] not in existing_ids:
                                        cur_c.append(p_doc)
                                        existing_ids.add(p_doc["case_id"])
                                        added_count += 1
                            p_bar.progress(idx_j / batch_count)
                        for _cat_p in (OUTPUT_CATALOG_PATH.parent, REPO_CATALOG_PATH.parent):
                            try:
                                _cat_p.mkdir(parents=True, exist_ok=True)
                            except (FileExistsError, OSError):
                                pass
                        OUTPUT_CATALOG_PATH.write_text(json.dumps(cur_c, ensure_ascii=False, indent=2), encoding="utf-8")
                        REPO_CATALOG_PATH.write_text(json.dumps(cur_c, ensure_ascii=False, indent=2), encoding="utf-8")
                        try:
                            new_recs = [x for x in cur_c[-added_count:]] if added_count > 0 else []
                            if new_recs:
                                get_million_db_engine().batch_upsert_records(new_recs, batch_size=50, write_shards=False)
                        except Exception as _exc:
                            logger.debug("suppressed: %s", _exc)
                        st.success(f"🎉 批次同步完成！成功抓取並入庫 {added_count} 筆裁判全文！")


            with crawler_mode_tab3:
                st.markdown("##### 🚀 依指定裁判 JID 單筆抓取入庫：")
                col_jid_in, col_jid_act = st.columns([3, 1])
                with col_jid_in:
                    inp_api_jid = st.text_input(
                        "輸入欲調閱之裁判 JID (例如：`CHDM,100,訴,1552,20130517,2` 或 `TPAA,108,上,625,20191219,1`)：",
                        placeholder="例如：TPAA,108,上,625,20191219,1",
                        key="inp_api_fetch_jid"
                    )
                with col_jid_act:
                    btn_fetch_jdoc = st.button("📥 線上抓取入庫", type="primary", width="stretch", key="btn_fetch_api_jdoc")


                if btn_fetch_jdoc and inp_api_jid.strip():
                    with st.spinner(f"正在向司法院 API 調閱【{inp_api_jid.strip()}】裁判全文..."):
                        from import_judicial_opendata import JudicialOpenDataClient, parse_official_opendata_record, OUTPUT_CATALOG_PATH, REPO_CATALOG_PATH
                        import json
                        client = JudicialOpenDataClient()
                        doc_res = client.fetch_jdoc(inp_api_jid.strip(), cur_token)
                        if doc_res.get("success"):
                            doc_data = doc_res.get("data", {})
                            parsed_doc = parse_official_opendata_record(doc_data)
                            if parsed_doc and parsed_doc.get("case_id"):
                                for _cat_p in (OUTPUT_CATALOG_PATH.parent, REPO_CATALOG_PATH.parent):
                                    try:
                                        _cat_p.mkdir(parents=True, exist_ok=True)
                                    except (FileExistsError, OSError):
                                        pass
                                cur_c = json.loads(OUTPUT_CATALOG_PATH.read_text(encoding="utf-8")) if OUTPUT_CATALOG_PATH.exists() else []
                                cur_c.append(parsed_doc)
                                OUTPUT_CATALOG_PATH.write_text(json.dumps(cur_c, ensure_ascii=False, indent=2), encoding="utf-8")
                                REPO_CATALOG_PATH.write_text(json.dumps(cur_c, ensure_ascii=False, indent=2), encoding="utf-8")
                                try:
                                    get_million_db_engine().batch_upsert_records([parsed_doc], batch_size=10, write_shards=False)
                                except Exception as _exc:
                                    logger.debug("suppressed: %s", _exc)
                                st.success(f"🎉 成功由司法院 API 調閱並入庫：【{parsed_doc['title']}】！全文共 {len(parsed_doc.get('full_text',''))} 字。")
                            else:
                                st.warning("裁判資料已下載，但欄位格式解析異常。")
                        else:
                            st.error(f"調閱失敗：{doc_res.get('error')}（提示：官方 API 開放時段為每日凌晨 0 時至 6 時）")


    with op_tab_core:
        st.markdown("""

#### ⚡ 方式四：【母子庫架構】一鍵自百萬母庫萃取司律精華子庫 (Core Extraction)

本功能專為法學國考與 Streamlit 雲端極速部署設計。

直接自本機已結構化之百萬裁判母庫 (`judicial_1m_index.db`) 與權威判例庫 (`judicial_authority.db`)，一鍵提煉出專供國考複習、雲端部署與 AI 閱卷的輕量化子庫 (`judicial_exam_core.db` 與高壓縮 `.db.gz`)！



> **🌟 母子庫架構核心優勢**：

> 1. **全量國考法源 100% 完整收錄**：全量司法院大法官釋字、憲法法庭憲判字、最高法院經典判例要旨、大法庭裁定與庭會議決議。

> 2. **實質爭點純化去事實化**：按憲法法庭 ➔ 最高法院 ➔ 高等法院分層索引萃取，剔除程序瑣碎雜訊，GZIP 壓縮後體積可降至 25MB 內。

> 3. **唯讀防鎖作業 (Safe Read-Only)**：強制以唯讀 URI 模式連線母庫，絕不影響母庫安全與背景寫入。

> 4. **雲端 App 快速載入**：可直接隨 Git 儲存庫或 GitHub Release 部署，開機自動解壓掛載。

""")

        from config import DATA_DIR
        core_engine = get_million_db_engine()
        db_info = core_engine.get_db_info()
        core_path = DATA_DIR / "judicial_exam_core.db"
        core_exists = core_path.exists()
        core_sz_mb = (core_path.stat().st_size / (1024 * 1024)) if core_exists else 0


        c_col1, c_col2 = st.columns(2)
        with c_col1:
            st.markdown("**🏛️ 當前母庫狀態：**")
            st.info(f"- **名稱/狀態**：{db_info['title']}\n- **母庫路徑**：`{db_info.get('path', '')}`\n- **收錄總數**：`{db_info.get('count', 0):,}` 筆裁判")
        with c_col2:
            st.markdown("**⚖️ 司律精華子庫狀態：**")
            if core_exists:
                st.success(f"- **子庫檔案**：`judicial_exam_core.db`\n- **子庫容量**：`{core_sz_mb:.1f} MB` (符合雲端極速標準)\n- **狀態**：✅ 已就緒可供發布或使用")
            else:
                st.warning("- **子庫檔案**：尚未萃取\n- **預期容量**：約 20 ~ 60 MB (.db.gz < 25 MB)\n- **狀態**：⏳ 點選下方按鈕即可一鍵淬鍊提煉")


        st.markdown("##### ⚙️ 精華子庫萃取設定：")
        col_opt1, col_opt2 = st.columns([2, 1])
        with col_opt1:
            opt_filter_issue = st.checkbox("🎯 僅保留具備實質法律爭點裁判（自動排除純事實與程序裁定）", value=True, key="chk_core_filter_issue")
            opt_include_high = st.checkbox("🏛️ 優先收錄最高法院、最高行政法院與高等法院裁判要旨", value=True, key="chk_core_include_high")
        with col_opt2:
            opt_max_jud = st.selectbox(
                "萃取標竿裁判數量限制：",
                options=[35000, 50000, 100000, 10000, 0],
                format_func=lambda x: "旗艦預設上限 (100,000 筆)" if x == 0 else (f"前 {x:,} 筆 (雲端推薦)" if x == 35000 else f"前 {x:,} 筆"),
                key="sel_core_max_jud"
            )


        if st.button("🚀 立即啟動一鍵萃取：提煉司律精華子庫 + GZIP (export_exam_core_db)", type="primary", width="stretch", key="btn_run_core_export"):
            with st.spinner("正在以唯讀模式連線母庫並萃取國考精華子庫..."):
                try:
                    from export_exam_core_db import export_exam_core_database
                    out_p = export_exam_core_database(
                        output_path=core_path,
                        max_judgments=opt_max_jud,
                        dry_run=False,
                        verbose=False,
                        gzip_output=True,
                        filter_substantive_issue=opt_filter_issue,
                        prioritize_high_courts=opt_include_high,
                    )
                    pass  # editorial UI: no balloons
                    new_sz = out_p.stat().st_size / (1024 * 1024)
                    gz_p = Path(str(out_p) + ".gz")
                    gz_sz_txt = f"\n- 🗜️ 壓縮包容量：`{gz_p.stat().st_size / (1024 * 1024):.1f} MB`" if gz_p.exists() else ""
                    st.success(f"🎉 **司律核心精華子庫提煉成功！**\n\n- 📁 子庫路徑：`{out_p}`\n- 📦 子庫容量：`{new_sz:.1f} MB`{gz_sz_txt}\n- ⚡ 涵蓋全量釋字、憲判字、經典判例與分層實務標竿裁判！")
                    time.sleep(2)
                    st.rerun()
                except Exception as ce:
                    st.error(f"萃取作業失敗: {ce}")
