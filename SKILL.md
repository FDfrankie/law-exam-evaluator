---
name: lawexamdata-platform
description: Operating manual, Editorial Legal UI design system, single-source-of-truth contracts, and mandatory verification gates for the LawExamData Taiwan judicial research and bar exam platform. Read BEFORE editing any file in code/.
---

# LawExamData Platform Engineering Skill

## 1. Read-First Protocol (AI-Native Workflow)
1. Read `code/AGENTS.md` first for the 61-file line-count & role map. Do NOT blindly scan the entire repository.
2. Never edit business logic and UI styling in the same unverified sweep without running the 3-step verification suite (`python -B`).
3. Always use `python -B` when running checks to avoid generating `__pycache__` noise in Google Drive sync.

## 2. De-AI Editorial Legal UI Design System (MANDATORY)
This is a serious Taiwan judicial research & bar exam platform modeled after **Lawsnote / Westlaw / Archival Legal Print**.
- **Color Tokens**:
  - Canvas: `#FAF9F6` (Archival Warm Paper)
  - Card Surface: `#FFFFFF` with `1px solid #E4E0D8` hairlines
  - Sidebar / Subtle Surface: `#F2EFE9`
  - Primary Ink: `#1C1F24` | Secondary Ink: `#5A6270`
  - Primary Accent: `#1B365D` (Judicial Navy, solid flat — NEVER `#2563eb` neon blue)
  - Seal Accent: `#8B2635` (Burgundy Legal Seal for warnings/reversals/active legal markers)
- **Typography**: `Noto Serif TC` for headings (`h1`, `h2`, `h3`, `.editorial-serif`); `Noto Sans TC` for UI & long-form reading (`line-height: 1.75`, `font-variant-numeric: tabular-nums`).
- **Hard Bans (Locked by `test_71`)**:
  - **NO** `linear-gradient(...)` in `ui/styles.py`, `ui/components.py`, or `app.py` banners/buttons.
  - **NO** `st.balloons()` or `st.snow()`.
  - **NO** glowing `box-shadow`, `backdrop-filter` glassmorphism, `9999px` neon SaaS pills, or `translateY/translateX` hover-bounce animations.
  - **NO** emoji spam on new UI controls; preserve only existing test-asserted group strings (`test_49`) and `sidebar_nav_slot_0..10` keys.

## 3. Canonical Single-Source-of-Truth Contracts
- **Paths, Env, Models, Safe HTTP**: `config.py` (`get_db_path`, `DATA_DIR`, `DEFAULT_GEMINI_MODEL`, `safe_requests_get`)
- **LLM Client**: `llm_client.py` (`google.genai` primary, legacy fallback strictly on `ImportError`)
- **Issues Taxonomy**: `core_issues_taxonomy.py` (`comprehensive_issues_taxonomy.py` is a thin re-export shim)
- **Text Hashing**: `merge_all_sft_datasets.py` (`compute_text_hash`; `ingest_user_notes_to_sft.compute_hash` delegates here)
- **Navigation & Widget State**: `ui/navigation.py` (`navigate_to`, `set_pending_widget_value`)
- **Global Theme & Components**: `ui/styles.py`, `ui/components.py`

## 4. Mandatory Engineering & Security Invariants (71 Automated Gates)
- `test_49`: Preserve 4 sidebar group labels & 11 `sidebar_nav_slot_0..10` keys.
- `test_55`: `judgment_summarizer.generate_summary_docx()` MUST bind `w:eastAsia` CJK font XML.
- `test_58`: Zero hardcoded `G:/` drive paths in `export_exam_core_db.py` / pipelines.
- `test_62`: Zero undefined names & zero missing local modules across all 61 `.py` files.
- `test_64`: Zero nested `st.expander` across all 61 `.py` files.
- `test_68`: Zero cross-module missing import symbols & zero function signature mismatches.
- `test_69`: Every `sqlite3.connect()` across non-test files MUST specify `timeout=`.
- `test_70`: Multi-tenant guest isolation (guests never write to shared `user_wrong_mcqs` or `exams_catalog.json`, batch MCQ capped at 15), `@st.cache_data` hot-path caching, UI state persistence.
- `test_71`: Editorial UI invariants (zero `st.balloons()`, zero `linear-gradient` in UI, `SKILL.md` + `AGENTS.md` present).

## 5. Verification & Git Hygiene
Run from `code/`:
```
python -B verify_compile.py
python -B test_six_codes_comprehensive.py
python -B tests/verify_full_app.py
```
- **Git**: Strictly `git add <explicit files>` ONLY. NEVER run `git add -A` or `git add .`. NEVER commit `.env` or `__pycache__`.
