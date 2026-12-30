# LawExamData Architecture (`code/ARCHITECTURE.md`)

## 1. High-Level Topology

```
Streamlit UI (app.py + ui/ + views/)
  ├── Navigation & State: ui/navigation.py (11 sidebar_nav_slot_0..10, 4 groups)
  ├── Theme & Widgets:    ui/styles.py (Harvey x Perplexity x Lawsnote x Linear), ui/components.py
  ├── LLM Gateway:        llm_client.py (google.genai primary, BYOK > Secrets > Env)
  ├── Retrieval & Legal Engines:
  │     ├── unified_legal_corpus.py -> build_million_judgments_db.py / authority_engine.py / admin_rulings_engine.py
  │     ├── six_codes_engine.py + legal_cross_reference_engine.py + judicial_appeal_chain.py
  │     ├── case_citation_verifier.py (anti-hallucination citation gate)
  │     └── legal_qa_engine.py / legal_query_engine.py / legal_summarizer_engine.py / judgment_summarizer.py
  ├── Bar Exam & Study Engines:
  │     ├── evaluator.py + doc_parser.py + document_exporter.py
  │     ├── exam_generator.py + question_bank_engine.py + mcq_bank_manager.py
  │     ├── core_issues_taxonomy.py (single source of truth; comprehensive_issues_taxonomy.py is shim)
  │     └── textbook_generator.py + views/anki_exporter.py + views/bookmarks_helper.py
  └── Storage Layer (config.py get_db_path):
        ├── Local Master DB / Remote Bridge (db_bridge_server.py)
        ├── Cloud Core Sub-DB (judicial_exam_core.db)
        └── User/Exam SQLite DBs (all sqlite3.connect enforce timeout=30.0)
```

## 2. Multi-Tenant & Security Boundaries
- **Developer vs. Guest (`config.is_developer()`)**:
  - Guests use `st.session_state["guest_wrong_mcqs"]` and session-scoped bookmarks; they NEVER mutate shared SQLite `user_wrong_mcqs` or `exams_catalog.json`.
  - Guest batch MCQ generation is capped at 15 questions per run.
  - Developer-only tabs (`sft_tab4`, `MODE_DEV_MANAGER`, `MODE_INGEST`, OCR disk persistence `persist=is_developer()`) are strictly gated.
- **Secrets Hygiene**:
  - Production keys live in Streamlit Cloud Secrets or local OS env vars (NEVER commit `.env` or leave `.env` in synced Google Drive folders).
  - All outbound HTTP calls use verified TLS (`verify=True`; `verify=False` is prohibited by `test_50`).

## 3. Performance & Caching
- Hot-path read functions (`_cached_get_full_text`, `_cached_get_order_details`, `get_cached_home_corpus_stats`, `get_cached_stage1_mcqs`) use `@st.cache_data` with explicit TTLs.
- All SQLite connections specify `timeout=` (`test_69`) to prevent `database is locked` under concurrent Streamlit sessions.

## 4. Navigation & State Contracts
- Sidebar preserves exactly 4 groups (`📚 法學研究`, `✍️ 司律實戰演練`, `⚖️ 法典與實務`, `🗂️ 個人筆記與管理`) and 11 slots (`sidebar_nav_slot_0`..`sidebar_nav_slot_10`) locked by `test_49`.
- Cross-page programmatic switches MUST call `ui.navigation.navigate_to(mode)` and pending widget mutations MUST use `set_pending_widget_value(...)` before widget instantiation.

## 5. Modular Router, Official Reference Pipeline, KG, MCP & Legal IDE
- **Modular Entrypoint (`app.py` < 1,000 lines)**: `app.py` (~517 lines) now serves exclusively as the page router & 4-group sidebar shell dispatching to `services/app_core.py`, `services/db_service.py`, `views/shared_views.py`, and `views/mode_*.py`.
- **Official Reference Judgments & Full-Corpus Labeling (`crawler_reference_judgments.py` + `legal_issue_labeller.py`)**:
  - Verified-TLS (`verify=True`) sync from Judicial Yuan FINT, Supreme Court PDFs, Supreme Administrative Court, and Constitutional Court into `data/statute_issue_index.db:reference_judgments`, aligned non-destructively via Exact Join (`jud_year, jud_word, jud_no` + `norm_key`) against local DBs without deleting any existing judgment record.
  - Personal notes (`user_notes` + `samsung_notes_cache.json`) fused into `issues_catalog`, `statute_issues_map`, and FTS5 (`issues_fts`), paired with multi-dimensional scoring (`authority_score`, `holding_score`, `citation_count`, `final_rank_score`, `stance_cluster`) and Smart Six Codes 3-Representative selection (🌟 Reference-Worthy × 🕰️ Earliest × 🆕 Latest + Collapsible Remainder).
- **Bidirectional Legal KG & 4-Layer Engine (`legal_kg_builder.py` -> `data/legal_kg.db`, `fact_issue_engine.py`)**:
  - Extracts `準用`/`依第X條` statutory links + judgment co-citations; verified on 100-case `TW-BarIssueBench v2.0` (`BENCHMARK_REPORT.md`).
- **Open Tooling & Learning Loop (`lawexam_mcp_server.py`, `api_server.py`, `web/legal_fact_ide.html`, `rlvr_issue_trainer.py`)**:
  - Standard 7-tool JSON-RPC 2.0 MCP stdio server + 3-Pane Legal Fact X-Ray IDE + `evaluator.sync_evaluation_to_sm2` -> `issue_mastery` + `data/grpo_train_dataset.jsonl`.
