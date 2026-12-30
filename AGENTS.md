# LawExamData AI Codebase Index (AGENTS.md)

> Read `code/SKILL.md`, `code/ARCHITECTURE.md`, and `code/DESIGN.md` before editing.

## Verification (Zero .pyc)
- `python -B tests/verify_full_app.py` (76/76 PASS)

## Docs & Skills Map
- `README.md` | `ARCHITECTURE.md` | `DESIGN.md` | `RUNBOOK.md` | `SKILL.md`
- `skills/ui-design-system.md` | `skills/legal-grounding-qa.md` | `skills/sqlite-etl-ops.md`

## File Map (61 Python Modules)
### Runtime Entry & UI (14)
- `app.py` (10826L): 司律手寫試卷評分、出題、考古題庫與高分擬答大師 - Web 圖形介面 (Streamlit)
- `ui/__init__.py` (42L): UI helper package for Taiwan Judicial & Bar Exam LawAI Assistant
- `ui/components.py` (594L): Reusable client-side study/exam timers and wrong-MCQ review note
- `ui/navigation.py` (90L): Canonical cross-mode navigation & Streamlit widget-key pre-sync 
- `ui/styles.py` (535L): Global CSS theme & reading ergonomics helpers for Streamlit UI.
- `views/__init__.py` (1L): Modular Streamlit view components for LawExamData.
- `views/analytics_helper.py` (150L): 司律二試歷次評分成長曲線與弱點診斷儀表板（直接整合於 Mode 0 首頁與 Mode 1 試卷批改，不新增大功能）。
- `views/anki_exporter.py` (249L): 純 Python 標準庫（sqlite3 + zipfile + json）實作之標準 Anki 2.1 (.apkg) 閃卡匯
- `views/bookmarks_helper.py` (190L): 考前爭點本收藏與匯出模組 (SQLite user_bookmarks + Session Fallback)。
- `views/dev_ingest_view.py` (114L): 開發者資料健康度與一鍵同步儀表板 (Lazy-loaded view)。
- `views/issue_search_panel.py` (150L): 司律高頻爭點體系速查面板
- `views/eval_post_tools.py` (162L): 試卷批改後實戰體檢與閉環補洞工具（直接內嵌於 Mode 1 試卷批改結果頁，零新增頂層功能）：
- `views/judgment_matrix.py` (307L): 多裁判結構化比較矩陣元件 (Lexpand Matrix View & Multi-Format Export)。
- `views/six_codes_study_tools.py` (277L): 智慧六法進階備考工具組（零新增頂層功能，直接內嵌於 Mode 8 智慧六法與 Mode 5 實務檢索）：
- `views/source_inspector.py` (142L): 雙欄原文溯源面板元件 (Lexpand-style Source Inspector)。
### Core Engines (37)
- `admin_rulings_engine.py` (831L): 主管機關行政函釋庫與關聯法規命令檢索引擎 (Administrative Rulings & Executive Orders 
- `authority_engine.py` (911L): 權威法律見解與經典判例獨立資料庫引擎 (Judicial Authority Engine)
- `build_massive_issues_db.py` (564L): 千級全量法學爭點資料庫建置引擎 (Massive Legal Issues Taxonomy & Database Builde
- `build_million_judgments_db.py` (1969L): 百萬級裁判書 SQLite FTS5 全文檢索資料庫引擎 (Million Judgments DB Engine)
- `case_citation_verifier.py` (802L)
- `community_archive_engine.py` (353L): 社群考生共享題庫、講義與筆記實時典藏引擎 (Community Archive Engine)
- `comprehensive_issues_taxonomy.py` (28L): Backward-compatible re-export shim (Patch v27 Consolidation).
- `config.py` (304L)
- `core_issues_taxonomy.py` (1114L): 司律二試、法研所與司法特考 核心法學爭點大典 (Core Issues Taxonomy & Master Knowledge 
- `db_bridge_server.py` (240L): 輕量級 FastAPI 本機百萬裁判資料庫遠端橋接伺服器。
- `developer_file_manager.py` (1493L): 開發者專屬：檔案庫在線檢視、體系組織與依內容智慧重命名大典
- `distill_samsung_notes.py` (766L): Samsung Notes 增量法學手寫筆記批次 OCR 蒸餾、版本去重與雙路徑固化管線 (v3.0)
- `doc_parser.py` (223L): 文件解析模組：支援 PDF、Word (.docx)、文字檔以及手寫/掃描影像辨識 (Gemini Multimodal OCR
- `document_exporter.py` (2235L): 專業法學文書與國考成果 Word (.docx) / PDF (.pdf) 雙規格高階匯出引擎。
- `evaluator.py` (424L): 司律手寫試卷自動評分核心引擎
- `exam_bank_crawler.py` (881L): 全台法學考古題與考題庫專業爬蟲引擎 (Exam Bank Crawler)
- `exam_generator.py` (789L)
- `export_exam_core_db.py` (849L): 司法考試核心精華子庫一鍵提煉工具 (export_exam_core_db.py)
- `import_judicial_opendata.py` (1047L): 司法院裁判書開放資料 (Open Data) 與現存裁判大庫批次整合編纂管線
- `ingest_opendata_lowmem.py` (832L): 司法院裁判書開放資料 (Open Data) 極速超低記憶體串流匯入引擎 (High-Speed Low-Memory Stre
- `ingest_user_notes_to_sft.py` (1368L): 手寫筆記與個人法學筆記 SFT 資料蒸餾引擎 (Ingest User Notes to SFT)
- `judgment_summarizer.py` (624L): AI 裁判深度精華摘要與判旨提煉引擎（對標 Lawsnote 裁判摘要、法源法律網裁判要旨、Westlaw Headnotes）
- `judicial_appeal_chain.py` (419L): 審級脈絡與歷程關聯導航引擎（對標法源法律網、七法 Laws.club、Lawsnote 審級歷程）。
- `landmark_grand_chamber_engine.py` (201L): 最高法院大法庭裁定權威全文與裁判要旨即時查詢引擎。
- `legal_cross_reference_engine.py` (880L): 法條、行政命令與部會函釋交叉導航網絡引擎（對標法源法律網、七法 Laws.club、Lawsnote）。
- `legal_judgment_analyzer.py` (468L): 裁判法律爭點檢驗、程序駁回實質排除與歷審裁判脈絡鏈提取核心引擎
- `legal_qa_engine.py` (1490L): 專屬法學全能智慧問答與特化檢索引擎 (Dedicated Legal Search & Q&A Engine)
- `legal_query_engine.py` (2001L): 司律高階 AI 爭點查詢與權威判解・學說速查引擎 (Legal Issue & Precedent Query Engine)
- `legal_summarizer_engine.py` (1494L): 權威法學智慧引擎模組：
- `llm_client.py` (421L): Shared Gemini LLM client module for LawExamData.
- `mcq_bank_manager.py` (1130L): 司律一試選擇題全科題庫中央調配、社群共享、PDF試卷解析與試題疑義/報錯自動審查核心引擎
- `merge_all_sft_datasets.py` (310L): Master SFT Training Dataset Unified Merger & Quality Verifier
- `question_bank_engine.py` (1413L): question_bank_engine.py - 模擬命題共享題庫、社群題目共享、考生作答隔離與法務回報引擎
- `six_codes_engine.py` (2336L): 智慧六法全書與條文爭點判解註記引擎 (Annotated Six Codes & Judicial Interpretation
- `sync_gdrive_from_net.py` (232L): Google Drive CloudStorage Network Synchronizer & Materializer (C
- `textbook_generator.py` (779L): 體系導引式法學教科書自學引擎 (Structured Syllabus-Driven Legal Textbook Engine
- `unified_legal_corpus.py` (703L): 全方位法學大典藏快速檢索庫（對標法源法律網、七法 Laws.club）。
### Offline CLI / ETL (9)
- `build_legislative_catalog.py` (1136L): Generate and update curated legislative history & official reaso
- `crawl_all_precedents.py` (738L): 全量最高法院與行政法院判例本機入庫管線 (Precedent Crawler Pipeline)
- `crawler_authority.py` (1183L): 司法院高階權威見解全量採集與過濾管線（Authority Crawler Pipeline 2.0 Unified）
- `harvest_landmark_precedents.py` (291L): 權威判解庫爬取、整理與索引編纂引擎 (Harvest Landmark Precedents)
- `ingest_academic_resources.py` (414L): 法學名師與課輔講義資源整合管道 (Ingest Academic Resources)
- `ingest_exam_banks_to_sft.py` (223L): 國家考試與頂尖法研所真題題庫 SFT 訓練資料蒸餾引擎 (Ingest Exam Banks to SFT)
- `ingest_national_laws.py` (210L): National Laws and Regulations Ingestion Engine
- `judicial_open_data.py` (328L): Discover and download official Judicial Yuan open-data resources
- `six_codes_updater.py` (407L): 六法最新修法官方開放資料同步引擎 (Six Codes Amendment Updater Engine)
### Tests (1)
- `tests/verify_full_app.py` (2234L): LawExamData Full Audit Patch v6.0 — Comprehensive 40-Test Verifi
