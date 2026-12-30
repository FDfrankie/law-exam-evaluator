# LawExamData Operations Runbook (`code/RUNBOOK.md`)

## 1. Zero-`.pyc` Verification Suite (Mandatory Before Push)
Always run from `code/` using `miniconda3` Python with `-B` (never `C:\msys64\mingw64\bin\python.exe`):

```powershell
$py = "$env:USERPROFILE\miniconda3\python.exe"
& $py -B -c "import py_compile, pathlib; fs=sorted(pathlib.Path('.').rglob('*.py')); [py_compile.compile(str(f), doraise=True) for f in fs if '__pycache__' not in f.parts]; print(f'py_compile OK: {len(fs)} files')"
& $py -B tests\verify_full_app.py
```

Expected: `82/82 PASSED` (`test_1`..`test_82`) and zero `__pycache__` folders left behind.

## 2. Offline Data, Official Reference Sync & AI Tooling Pipelines
- **Sync Official Reference Judgments & Exact Join**: `python -B crawler_reference_judgments.py --max-pdfs 10`
- **Personal Notes Fusion + Full-Corpus Labeling + Audit Sample**: `python -B legal_issue_labeller.py` (add `--llm-verify` when `GEMINI_API_KEY` is configured)
- **Rebuild Bidirectional Legal KG (`data/legal_kg.db`)**: `python -B legal_kg_builder.py --build`
- **Run 100-Case `TW-BarIssueBench v2.0`**: `python -B benchmarks/tw_bar_issue_bench.py`
- **Generate RLVR GRPO Dataset**: `python -B rlvr_issue_trainer.py`
- **Start Standard MCP Server (stdio)**: `python -B lawexam_mcp_server.py` (client config: `mcp_config_examples.json`)
- **Start 3-Pane Legal Fact X-Ray IDE**: `python -B api_server.py` (`http://127.0.0.1:8765`)
- **Update National Laws**: `python -B six_codes_updater.py --ingest-national`
- **Refresh Authority Precedents / Catalog**: `python -B crawler_authority.py --precedents` / `--catalog`
- **Rebuild Core Cloud Sub-DB**: `python -B export_exam_core_db.py`
- **Start Remote DB Bridge**: `python -B db_bridge_server.py`

## 3. Git & Secrets Hygiene
- NEVER run `git add -A` or `git add .`. Always stage explicit file paths (`git add app.py ui/styles.py ...`).
- NEVER store `.env` inside Google Drive `code/`. Keep local secrets in OS environment variables or `$env:USERPROFILE\.lawexam_secrets\.env`, and cloud secrets in Streamlit Cloud Secrets.
