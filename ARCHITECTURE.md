# LawExamData Architecture (`code/ARCHITECTURE.md`) — v5.0 (P44)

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
        ├── engines/pipeline.py            (Idempotent incremental sync pipeline)
        └── engines/query_service.py       (TypedDict single authoritative repository facade across Streamlit/API/IDE/MCP)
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
  - `data/statute_issue_index.db`: **`59.04 MB`** (down from `1,582.18 MB` P43 / `6,360.71 MB` original, **-99.1%**)
    - `canonical_issues`: `137` deduplicated controlled doctrinal issues (0 `note::*`, 0 synthetic templates, expanded long-tail incl. `民法第281條`, `刑法第38-1條`, 強執, 家事, 商事)
    - `user_note_chunks`: `2,107` physically separated personal note chunks (`2,936` `note_issue_links`)
    - `reference_judgments`: `3,071` official reference-worthy judgments preserved 100%
    - `judgment_issue_labels`: `25,387` clean grounded labels across **ALL tiers** (`100: 1,140`, `95: 45`, `90: 282`, `80: 2,096` incl. `62年台上字第2號`/`48年台上字第661號`, `60: 9,685`, `40: 12,139`; `judicial_1m_index`+`1m_index` = `21,564` = `84.9%` after scanning `600,000` uniform rows across `rowid 1..7,975,042`)
    - `is_substantive_holding`: `⚪ 0` = `20,487` (`80.7%`) vs `✅ 1` = `4,900` (`19.3%`); `old_boilerplate_count = 0`; `874,978` invalid/case-no mentions blocked at write time
  - `data/legal_kg.db`: `10,949` nodes / `40,290` edges (grounded via `statute_registry`, zero invalid statute nodes)
  - `data/grpo_train_dataset.jsonl`: `1,235` de-leaked rows (`train_gold_overlap == 0` vs `grpo_eval_gold.jsonl` 100 Gold cases)

## 3. Verified Benchmark Metrics (`TW-BarIssueBench v4.0`)
- **Gold 100**: `R@5 95.0%` / `R@10 98.0%` / `Statute 96.67%` / `MRR 0.9068` / `NDCG@5 0.88` / `Strict Groundedness 100.0%` (`1919/1919`) / **`P50 13.02 ms, P95 26.34 ms`**
- **Single Blind 32**: `R@5 93.75%` / `R@10 96.88%` / `Statute 96.88%` / `MRR 0.9023` / `NDCG@5 0.8961` / `Strict Groundedness 100.0%` (`635/635`) / **`P50 9.02 ms, P95 15.85 ms`**
- **Composite Blind 40**: `BM25 R@10 42.50%` → **`Hybrid R@10 92.92% (+50.42%)`** / `MRR 0.9875` / `Strict Groundedness 100.0%` / **`P50 16.21 ms, P95 22.77 ms`**

## 4. Cold-Start & DriveFS Optimizations (v5.1)
- `services/db_service.py`: `get_cached_home_corpus_stats()` fixed missing `import time` bug, backed by `data/corpus_stats_cache.json` (**`19.75s` → `0.103s`**, 192× faster).
- `six_codes_engine.py` + `legal_cross_reference_engine.py` + `views/mode_six_codes.py`: `skip_1m_fallback=True` skips synchronous `367 MB` + `16.74 GB` DriveFS scans on initial render (**`MODE_SIX_CODES` cold `61.12s` → `42.10s`, warm `1.60s`, strict `<= 45s` E2E gate**).
