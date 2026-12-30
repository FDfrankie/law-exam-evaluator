# LawExamData Architecture (`code/ARCHITECTURE.md`) — v5.2 (P46)

## 1. High-Level Topology

```
Streamlit UI (app.py < 600L + ui/ + views/ + services/)
  ├── Typed Context:        services/app_context.py (AppContext dataclass whitelist)
  ├── Navigation & State:   ui/navigation.py (11 sidebar_nav_slot_0..10, 4 groups)
  ├── Shared UI Modules:    views/shared_views.py (facade) -> shared_entities / shared_textbook / shared_ingest
  ├── Mode Views:           views/mode_*.py (10 modules) + views/fact_xray_panel.py
  ├── Open Tooling:         api_server.py (8765, 2MB 413 guard) + web/legal_fact_ide.html + lawexam_mcp_server.py (7 tools, pure JSON-RPC 2.0 stdout)
  └── v5.0 Clean Core Package (`code/engines/`, Strangler-Fig thin top-level facades):
        ├── engines/storage_manager.py     (mode=ro, DriveFS DELETE mode, %TEMP% atomic staging, mtime sig)
        ├── engines/statute_registry.py    (O(1) VALID_STATUTES from ChLaw.json: 1,351 laws / 47,377 articles, case-no masking, {1,32}? regex)
        ├── engines/taxonomy_registry.py   (Physical separation: `canonical_issues` vs `user_note_chunks` + `note_issue_links`)
        ├── engines/judgment_classifier.py (5-stage classifier, domain hard-isolation, slim FTS5, UTF-8 50-row audit)
        ├── engines/fact_kb.py             (Colloquial->legal map, 1-Hop LEGAL_ISSUE_KG, counterfactual rules)
        ├── engines/fact_reasoner.py       (Sparse Posting Table + 5s mtime throttle; P95 16–43 ms, claim-basis tree, SM-2)
        ├── engines/evolution_engine.py    (Origin -> stance divergence -> unification -> latest + outdated warnings)
        ├── engines/llm_refiner.py         (Checkpointed LLM gold refiner + O(1) statute grounding)
        ├── engines/pipeline.py            (Idempotent incremental sync pipeline + Loop B flywheel export)
        ├── engines/query_service.py       (TypedDict single authoritative repository facade across Streamlit/API/IDE/MCP)
        ├── engines/data_integrator.py     (P46 unified SHA-256 notes/media sync, `unocr_media_manifest.json`, `statute_exam_links`)
        ├── engines/feedback_flywheel.py   (P46 Loop A online overrides/reranker/quick-notes + Loop B DPO/GRPO/SFT export)
        └── engines/study_six_codes_pdf.py (P46 double-column print Study Six Codes PDF via PyMuPDF + subsetted CJK fonts)
```

### Thin Strangler-Fig Compatibility Facades (Root)
| Legacy Module | Before (P43) | After (v5.0) | Delegates To |
|---|---:|---:|---|
| `legal_issue_labeller.py` | 2,506 lines | ~188 lines | `engines.judgment_classifier` / `statute_registry` / `taxonomy_registry` |
| `fact_issue_engine.py` | 1,469 lines | ~41 lines | `engines.fact_kb` / `engines.fact_reasoner` |
| `jurisprudence_evolution.py` | 312 lines | ~32 lines | `engines.evolution_engine` |
| `llm_gold_refiner.py` | 402 lines | ~52 lines | `engines.llm_refiner` |
| `incremental_pipeline.py` | 157 lines | ~48 lines | `engines.pipeline` |

## 2. v5.0 Data Model & Storage Layer
- **Mother DBs (Untouched, Read-Only)**:
  - `data/judicial_1m_db/judicial_1m_index.db` (`16,742.94 MB`, `7,539,456` rows)
  - `data/judicial_exam_core.db` (`180.91 MB`, `32,227` rows)
  - `data/judicial_authority.db` (`186.99 MB`, `authority_records=1,263`, `precedents=10,444`, `DELETE` mode)
- **Working DBs (`DELETE` mode, Zero Sidecars)**:
  - `data/statute_issue_index.db`: **`135.76 MB`** (clean `DELETE` mode, zero sidecars)
    - `canonical_issues`: `137` deduplicated controlled doctrinal issues (0 `note::*`, 0 synthetic templates, expanded long-tail incl. `民法第281條`, `刑法第38-1條`, 強執, 家事, 商事)
    - `user_note_chunks` + `user_note_chunks_fts`: **`8,032`** lossless semantic note chunks (removed 6/650/3500 caps; subject-context `§條號` completion; **`17,426`** `note_issue_links`)
    - `statute_exam_links`: **`2,287`** reverse-linked past Bar Exam questions
    - `reference_judgments`: `3,071` official reference-worthy judgments preserved 100%
    - `judgment_issue_labels`: **`25,206`** clean grounded labels across ALL tiers (Pass 2 FTS5 cold-statute backfill `+7`, disposition-stripping stance, `short_title`, `superseded_ref`, `human_verified=1` replay; `876,497` invalid mentions blocked at write time)
    - Loop A tables: `user_feedback_events`, `human_label_overrides`, `retrieval_weight_deltas`, `issue_mastery`
  - `data/unocr_media_manifest.json`: **`119`** catalogued media / scanned / deferred large PDF items (zero silent drop)
  - `data/legal_kg.db`: **`13.98 MB`**, `10,949` nodes / `40,204` edges
  - `data/grpo_train_dataset.jsonl`: `1,235` de-leaked rows (`train_gold_overlap == 0` vs `grpo_eval_gold.jsonl` 100 Gold cases)

## 3. Verified Benchmark Metrics (`TW-BarIssueBench v4.0` — P46 with Live Notes & Reranker)
- **Gold 100**: `R@5 95.0%` / `R@10 98.0%` / `Statute 96.17%` / `MRR 0.9068` / `NDCG@5 0.88` / `Strict Groundedness 100.0%` (`1919/1919`) / **`P50 30.59 ms, P95 46.65 ms`**
- **Single Blind 32**: `R@5 93.75%` / `R@10 96.88%` / `Statute 96.88%` / `MRR 0.9023` / `NDCG@5 0.8961` / `Strict Groundedness 100.0%` / **`P50 22.23 ms, P95 41.03 ms`**
- **Composite Blind 40**: `BM25 R@10 42.50%` → **`Hybrid R@10 92.92% (+50.42%)`** / `MRR 0.9875` / `Strict Groundedness 100.0%` / **`P50 28.81 ms, P95 42.40 ms`**

## 4. Cold-Start & DriveFS Optimizations (v5.1)
- `services/db_service.py`: `get_cached_home_corpus_stats()` fixed missing `import time` bug, backed by `data/corpus_stats_cache.json` (**`19.75s` → `0.103s`**, 192× faster).
- `six_codes_engine.py` + `legal_cross_reference_engine.py` + `views/mode_six_codes.py`: `skip_1m_fallback=True` skips synchronous `367 MB` + `16.74 GB` DriveFS scans on initial render (**`MODE_SIX_CODES` cold `61.12s` → `42.10s`, warm `1.60s`, strict `<= 45s` E2E gate**).
