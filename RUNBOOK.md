# LawExamData Operations Runbook (`code/RUNBOOK.md`) — v5.2 (P46)

## 1. Zero-`.pyc` Verification Suite (Mandatory Before Push)
Always run from `code/` using `miniconda3` Python with `-B`:

```powershell
$py = "$env:USERPROFILE\miniconda3\python.exe"
& $py -B -c "import py_compile, pathlib; fs=sorted(pathlib.Path('.').rglob('*.py')); [py_compile.compile(str(f), doraise=True) for f in fs if '__pycache__' not in f.parts and 'archive_legacy' not in f.parts]; print(f'py_compile OK: {len(fs)} files')"
& $py -B tests\verify_full_app.py
& $py -B tests\e2e_streamlit_audit.py
```

Expected: `verify_full_app.py` **119/119 PASS (0 FAIL)**, `e2e_streamlit_audit.py` **13/13 PASS (strict <= 45s) + rapid_switch + 34/34 extreme_stress PASS**, and zero `__pycache__` / `.pyc` residue.

## 2. v5.2 (P46) Data, Flywheel, PDF & AI Tooling Pipelines
- **Lossless Notes Sync & Media Manifest**: `python -B -c "from engines.data_integrator import sync_all_notes_and_media_manifest; print(sync_all_notes_and_media_manifest())"`
- **Loop B Flywheel Export (DPO / GRPO / Verified SFT)**: `python -B -c "from engines.feedback_flywheel import export_flywheel_datasets; print(export_flywheel_datasets())"`
- **Double-Column Study Six Codes Print PDF**: `python -B -c "from engines.study_six_codes_pdf import export_study_six_codes_pdf_file; print(export_study_six_codes_pdf_file('民法', '184-188', 'study_184_188.pdf'))"`
- **Clean Rebuild v5.0 `statute_issue_index.db` (`%TEMP%` SSD staged, zero sidecars)**: `python -B legal_issue_labeller.py --rebuild-v5 --max-existing 350000`
- **One-Click Idempotent Incremental Maintenance (`engines.pipeline`)**: `python -B incremental_pipeline.py --status` / `--dry-run` / `--force`
- **Top 3,000 Golden Judgments LLM Refiner (`engines.llm_refiner`)**: set `GEMINI_API_KEY`, then `python -B llm_gold_refiner.py --limit 3000` (`--status` / `--dry-run`)
- **Rebuild 4-Layer Legal KG & Blind-Spot Radar (`data/legal_kg.db`)**: `python -B legal_kg_builder.py --build`
- **Generate De-Leaked RLVR GRPO Dataset (`train_gold_overlap == 0`)**: `python -B rlvr_issue_trainer.py`
- **Run `TW-BarIssueBench v4.0` (100 Gold + 32 Single Blind + 40 Composite Blind)**: `python -B benchmarks/tw_bar_issue_bench.py`
- **Sync Official Reference Judgments**: `python -B crawler_reference_judgments.py --max-pdfs 10`
- **Start Standard MCP Server (stdio, pure JSON-RPC 2.0)**: `python -B lawexam_mcp_server.py` (client config: `mcp_config_examples.json`)
- **Start 3-Pane Legal Fact X-Ray IDE**: `python -B api_server.py` (`http://127.0.0.1:8765`)
- **Start Live Streamlit App**: `python -B -m streamlit run app.py --server.port 8501 --server.address 127.0.0.1`
- **Update National Laws**: `python -B six_codes_updater.py --ingest-national`
- **Rebuild Core Cloud Sub-DB**: `python -B export_exam_core_db.py`
- **Start Remote DB Bridge**: `python -B db_bridge_server.py`

## 3. DriveFS SQLite & Git Hygiene
- All working DriveFS DBs (`judicial_authority.db`, `statute_issue_index.db`, `legal_kg.db`) use `DELETE` journal mode with zero `-wal`/`-shm`/`-journal` sidecars; heavy writes stage through `engines.storage_manager.temp_staged_sqlite_build()`.
- NEVER run `git add -A` or `git add .`. Always stage explicit paths (`git add ...`).
- NEVER commit `.env`, `*.db*`, or `data/grpo_*.jsonl`.
