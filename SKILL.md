---
name: lawexamdata-platform
description: Master engineering skill, modular domain skill router, design system tokens, and 76-gate verification protocol for the LawExamData Taiwan judicial research and bar exam platform. Read BEFORE editing any file in code/.
---

# LawExamData Platform Engineering Skill

## 1. Read-First Protocol (AI-Native Workflow)
1. Read `code/AGENTS.md` for the 61-file map and `code/ARCHITECTURE.md` for data/state contracts before scanning source files.
2. Load the matching domain sub-skill before making edits:
   - UI / CSS / Streamlit layout: `code/skills/ui-design-system.md` (and `code/DESIGN.md`)
   - Legal RAG / citations / statutes / exams: `code/skills/legal-grounding-qa.md`
   - SQLite / ETL / multi-tenant security: `code/skills/sqlite-etl-ops.md`
3. Always execute Python with `-B` to prevent `__pycache__` sync noise in Google Drive.

## 2. Canonical Single-Source-of-Truth Contracts
- **Paths, Env, Models, Safe HTTP**: `config.py` (`get_db_path`, `DATA_DIR`, `DEFAULT_GEMINI_MODEL`, `safe_requests_get`)
- **LLM Client**: `llm_client.py` (`google.genai` primary, legacy fallback strictly on `ImportError`)
- **Issues Taxonomy**: `core_issues_taxonomy.py` (`comprehensive_issues_taxonomy.py` is a thin re-export shim; `app.py:get_subject_topics_taxonomy` delegates here)
- **Text Hashing**: `merge_all_sft_datasets.py` (`compute_text_hash`)
- **Navigation & Widget State**: `ui/navigation.py` (`navigate_to`, `set_pending_widget_value`)
- **Global Theme & Widgets**: `ui/styles.py` (`#0F0E0D` / `#FAF9F6` / `#1B365D` / `#8B2635`), `ui/components.py`

## 3. Mandatory Engineering & Verification Gates (76 Automated Gates)
- `test_2`: Zero hallucinated legal seeds (keep `111憲判1` separate from `強制道歉`/`強制登報道歉`).
- `test_40`: Repo hygiene (`.gitignore`, `archive_legacy/MOVED_FILES.md`, `code/README.md`).
- `test_49`: Preserve 4 sidebar group labels & 11 `sidebar_nav_slot_0..10` keys.
- `test_55`: `judgment_summarizer.generate_summary_docx()` MUST bind `w:eastAsia` CJK font XML.
- `test_58`: Zero hardcoded `G:/` drive paths in pipelines.
- `test_62` & `test_68`: Zero undefined names, zero missing local imports, zero signature mismatches.
- `test_64`: Zero nested `st.expander`.
- `test_69`: Every `sqlite3.connect()` in non-test files MUST specify `timeout=`.
- `test_70`: Multi-tenant guest isolation, `@st.cache_data` hot-path caching, UI persistence.
- `test_71`–`test_73`: Editorial Legal AI UI (`#0F0E0D` masthead, `#1B365D` navy, `Noto Serif TC`, `JetBrains Mono`, hidden `stDecoration`, zero `linear-gradient`, zero neon blue, zero `st.balloons()`, `app.py` < 11,500L, zero silent `except Exception: pass` in 8 core modules).
- `test_74`: Documentation & skill ecosystem completeness (`README.md`, `AGENTS.md`, `ARCHITECTURE.md`, `DESIGN.md`, `RUNBOOK.md`, `SKILL.md`, `skills/*.md`).
- `test_75`: Permanent zero duplicate static Streamlit widget keys (`app.py`, `ui/`, `views/`), zero Tailwind neon colors, and zero silent `except Exception: pass` across 20 core runtime modules.
- `test_76`: Pocket Six Codes collapsible UI + Statute System Network + Supercharged Issue Search + Enhanced Exam Grader (`issue_rubric_table`, `upgrade_sentences`).

## 4. Verification & Git Hygiene
Run from `code/`:
```powershell
python -B -c "import py_compile, pathlib; fs=sorted(pathlib.Path('.').rglob('*.py')); [py_compile.compile(str(f), doraise=True) for f in fs if '__pycache__' not in f.parts]; print(len(fs))"
python -B tests/verify_full_app.py
```
- **Git**: Strictly `git add <explicit files>` ONLY. NEVER run `git add -A` or `git add .`. NEVER commit `.env` or `__pycache__`.
