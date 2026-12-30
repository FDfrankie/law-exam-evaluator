# LawExamData Architecture (`code/ARCHITECTURE.md`)

## 1. High-Level Topology

```
Streamlit UI (app.py ~518 lines + ui/ + views/ + services/)
  ├── Typed Context:      services/app_context.py (AppContext dataclass whitelist, 163 keys vs 563 globals)
  ├── Navigation & State: ui/navigation.py (11 sidebar_nav_slot_0..10, 4 groups)
  ├── Shared UI Modules:  views/shared_views.py (facade) -> shared_entities.py / shared_textbook.py / shared_ingest.py
  ├── Mode Views:         views/mode_*.py (10 modules) + views/fact_xray_panel.py
  ├── Theme & Widgets:    ui/styles.py (Harvey x Perplexity x Lawsnote), ui/components.py
  ├── LLM Gateway:        llm_client.py (google.genai primary, BYOK > Secrets > Env)
  ├── Retrieval & Legal Engines:
  │     ├── unified_legal_corpus.py -> build_million_judgments_db.py / authority_engine.py (in-memory ref+KG+prec cache + mtime auto-invalidation)
  │     ├── six_codes_engine.py + legal_cross_reference_engine.py + judicial_appeal_chain.py
  │     ├── jurisprudence_evolution.py (origin -> stance divergence -> unification -> latest + outdated warnings)
  │     ├── fact_issue_engine.py (4-layer hybrid + Claim-Basis & Issue-Tree Reasoning + counterfactual mutator + SM-2)
  │     └── legal_qa_engine.py / legal_query_engine.py / legal_summarizer_engine.py / judgment_summarizer.py
  ├── Bar Exam & Study Engines:
  │     ├── evaluator.py + doc_parser.py + document_exporter.py
  │     ├── exam_generator.py + question_bank_engine.py + mcq_bank_manager.py
  │     ├── core_issues_taxonomy.py (single source of truth; comprehensive_issues_taxonomy.py is shim)
  │     └── textbook_generator.py + views/anki_exporter.py + views/bookmarks_helper.py
  └── Storage Layer (config.py get_db_path, DriveFS-safe DELETE/TRUNCATE mode):
        ├── Local Master DB / Remote Bridge (db_bridge_server.py)
        ├── Cloud Core Sub-DB (judicial_exam_core.db)
        ├── Authority DB (judicial_authority.db, DELETE mode, zero WAL/SHM residue)
        ├── Statute-Issue Index (data/statute_issue_index.db, ~2.2 GB slim DELETE mode)
        └── 4-Layer Legal KG (data/legal_kg.db, ~28.8k nodes / ~76.5k edges, %TEMP% atomic build)
```

## 2. Multi-Tenant & Security Boundaries
- **Developer vs. Guest (`config.is_developer()`)**: Guests use session-scoped wrong MCQs & bookmarks; developer-only tabs (`sft_tab4`, `MODE_DEV_MANAGER`, `MODE_INGEST`, OCR disk persistence) are strictly gated.
- **Secrets & TLS**: Production keys live in Streamlit Cloud Secrets or OS env vars (NEVER commit `.env`, `*.db*`, `*.jsonl`); all outbound HTTP uses `verify=True`.

## 3. Core Data & AI Tooling Pipelines
- **Official Reference Sync & Full-Corpus Labeling (`crawler_reference_judgments.py` + `legal_issue_labeller.py`)**:
  - Verified-TLS sync into `data/statute_issue_index.db:reference_judgments`, non-destructive Exact Join (`norm_key`) against local DBs.
  - Strict domain isolation, truncated long-statute prefix repair, case-story/lecture-fragment note title filtering, slim FTS5, and zero-downtime `repair_and_purify_index_incremental()`.
- **4-Layer Legal KG & Blind-Spot Radar (`legal_kg_builder.py` -> `data/legal_kg.db`)**:
  - Integrates `Statute ↔ Issue ↔ RefJudgment ↔ PastExam/UserNote` and computes `Exam Heat × Practice Volatility × Note Coverage Gap` (`MODE_HOME` + `MODE_SIX_CODES`).
- **Evaluation & RLVR (`benchmarks/tw_bar_issue_bench.py`, `rlvr_issue_trainer.py`)**:
  - `TW-BarIssueBench v3.0`: 100 Gold + 32 Blind Plain-Language cases, standard BM25 baseline, strict `six_codes_engine.get_article_content()` Groundedness (**100.0%**), deduplicated NDCG@5 `[0,1]`.
  - Strict GRPO Train/Eval separation: `data/grpo_train_dataset.jsonl` (`train_gold_overlap == 0`, de-leaked facts) vs `data/grpo_eval_gold.jsonl` (100 Gold cases).
- **Open Tooling (`lawexam_mcp_server.py`, `api_server.py`, `web/legal_fact_ide.html`)**:
  - 7-tool MCP stdio server with `redirect_stdout(sys.stderr)` pure JSON-RPC 2.0 stdout; 3-Pane Legal Fact X-Ray IDE with 2 MB POST limit (`413` + `Connection: close`), global `do_GET` guard, TTL-cached `/api/benchmark`, and live evolution timeline + claim tree rendering.

## 4. Navigation & State Contracts
- Sidebar preserves exactly 4 groups (`📚 法學研究`, `✍️ 司律實戰演練`, `⚖️ 法典與實務`, `🗂️ 個人筆記與管理`) and 11 slots (`sidebar_nav_slot_0`..`sidebar_nav_slot_10`), verified by `test_49`.
- Cross-page programmatic switches MUST call `ui.navigation.navigate_to(mode)` and pending widget mutations MUST use `set_pending_widget_value(...)` before widget instantiation.
