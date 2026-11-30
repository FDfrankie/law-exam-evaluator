# LawExamData 司律法學智慧備戰系統

## 核心模組一覽
- **前端入口**：`app.py`（Streamlit 多模式入口，涵蓋首頁、體系教科書、試卷批改、考題生成、歷年真題、示範擬答、統一檢索樞紐、法律問答精算、裁判精鍊、智慧六法、個人法學筆記工坊）
- **檢索與防偽引擎**：`authority_engine.py`、`case_citation_verifier.py`、`legal_cross_reference_engine.py`、`landmark_grand_chamber_engine.py`、`build_million_judgments_db.py`
- **六法與法規更新**：`six_codes_engine.py`、`six_codes_updater.py`、`admin_rulings_engine.py`
- **筆記蒸餾與 SFT 管線**：`distill_samsung_notes.py`、`ingest_user_notes_to_sft.py`、`developer_file_manager.py`、`doc_parser.py`
- **入庫與子庫提煉工具**：`crawler_authority.py`、`import_judicial_opendata.py`、`ingest_opendata_lowmem.py`、`legal_judgment_analyzer.py`、`export_exam_core_db.py`、`sync_gdrive_from_net.py`
- **自動化測試**：`tests/verify_full_app.py`（52 項全功能自動化驗收）

## 本機常用維運指令速查表
```powershell
# 1. 執行 52 項全功能自動化測試
python tests/verify_full_app.py

# 2. 司法院權威裁判爬蟲與清創
python crawler_authority.py

# 3. 低記憶體裁判壓縮檔串流入庫
python ingest_opendata_lowmem.py

# 4. Samsung Notes 增量去重蒸餾 + 匯出 Gemini SFT Chat JSONL
python distill_samsung_notes.py --incremental --export-sft-chat

# 5. 匯出 60MB 雲端精華子庫 (judicial_exam_core.db)
python export_exam_core_db.py
```

## 雲端部署注意事項
- **Streamlit Secrets**：請於雲端設定 `GEMINI_API_KEY` 與 `DEVELOPER_PASSWORD`，切勿將 `.env` 或 `.streamlit/secrets.toml` 提交至 Git。
- **雲端精華子庫同步**：大型母庫（`judicial_1m_index.db`、`judicial_authority.db`）已透過 `.gitignore` 排除，雲端環境由 `ensure_database_assets()` 自動自 GitHub Release 下載 `judicial_exam_core.db`；筆記快取則透過 `data/samsung_notes_cache.json` 與 `data/drive_notes_manifest.json` 同步。
