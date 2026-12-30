# LawExamData Operations Runbook (`code/RUNBOOK.md`)

## 1. Zero-`.pyc` Verification Suite (Mandatory Before Push)
Always run from `code/` using `miniconda3` Python with `-B` (never `C:\msys64\mingw64\bin\python.exe`):

```powershell
$py = "$env:USERPROFILE\miniconda3\python.exe"
& $py -B -c "import py_compile, pathlib; fs=sorted(pathlib.Path('.').rglob('*.py')); [py_compile.compile(str(f), doraise=True) for f in fs if '__pycache__' not in f.parts and 'archive_legacy' not in f.parts]; print(f'py_compile OK: {len(fs)} files')"
& $py -B tests\verify_full_app.py
& $py -B tests\e2e_streamlit_audit.py
```

Expected: `verify_full_app.py` **100% PASS (91+ tests, 0 FAIL)**, `e2e_streamlit_audit.py` **13/13 PASS (0 FAIL)**, and zero `__pycache__` / `.pyc` residue.

## 2. Offline Data, Official Reference Sync & AI Tooling Pipelines
- **One-Click Idempotent Incremental Maintenance (`incremental_pipeline.py`)**: `python -B incremental_pipeline.py --status` / `--dry-run` / `--force` (runs incremental purify -> 4-layer `legal_kg.db` -> de-leaked `grpo_train_dataset.jsonl` -> mother-DB & sidecar check)
- **Top 3,000–5,000 Golden Judgments LLM Refiner (`llm_gold_refiner.py`)**: set `GEMINI_API_KEY`, then `python -B llm_gold_refiner.py --limit 3000` (check progress via `--status`, preview via `--dry-run`)
- **Incremental Index Purification (fast, `%TEMP%` atomic)**: `python -B -c "from legal_issue_labeller import repair_and_purify_index_incremental; print(repair_and_purify_index_incremental())"`
- **Sync Official Reference Judgments & Exact Join**: `python -B crawler_reference_judgments.py --max-pdfs 10`
- **Full Notes Fusion + Corpus Labeling + Audit Sample**: `python -B legal_issue_labeller.py` (add `--llm-verify` when `GEMINI_API_KEY` is configured)
- **Rebuild 4-Layer Legal KG & Blind-Spot Radar (`data/legal_kg.db`)**: `python -B legal_kg_builder.py --build`
- **Run `TW-BarIssueBench v3.0` (100 Gold + 32 Blind)**: `python -B benchmarks/tw_bar_issue_bench.py`
- **Generate De-Leaked RLVR GRPO Dataset (`train_gold_overlap == 0`)**: `python -B rlvr_issue_trainer.py`
- **Start Standard MCP Server (stdio, pure JSON-RPC 2.0)**: `python -B lawexam_mcp_server.py` (client config: `mcp_config_examples.json`)
- **Start 3-Pane Legal Fact X-Ray IDE**: `python -B api_server.py` (`http://127.0.0.1:8765`)
- **Start Live Streamlit App**: `python -B -m streamlit run app.py --server.port 8501 --server.address 127.0.0.1`
- **Update National Laws**: `python -B six_codes_updater.py --ingest-national`
- **Refresh Authority Precedents / Catalog**: `python -B crawler_authority.py --precedents` / `--catalog`
- **Rebuild Core Cloud Sub-DB**: `python -B export_exam_core_db.py`
- **Start Remote DB Bridge**: `python -B db_bridge_server.py`

## 3. DriveFS SQLite & Git Hygiene
- All DriveFS-hosted DBs (`judicial_authority.db`, `statute_issue_index.db`, `legal_kg.db`) should stay in `DELETE` journal mode with zero `-wal`/`-shm`/`-journal` sidecars; stage heavy rebuilds in `%TEMP%` before atomic copy back.
- NEVER run `git add -A` or `git add .`. Always stage explicit file paths (`git add ...`).
- NEVER store `.env` inside Google Drive `code/` or commit `*.db*` / `*.jsonl`. Use `git_push.bat` only for already-tracked updates (`git add -u` -> `origin main`).
