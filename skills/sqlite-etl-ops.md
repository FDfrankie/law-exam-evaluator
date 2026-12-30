---
name: lawexamdata-sqlite-etl-ops
description: SQLite concurrency, FTS5 indexing, DriveFS safety, and multi-tenant guest isolation rules for LawExamData data engines.
---

# LawExamData SQLite, ETL & Multi-Tenant Security Skill

1. Resolve all database paths via `config.get_db_path(...)` (never hardcode `G:/` drive paths; enforced by `test_58`).
2. Pass explicit `timeout=30.0` (or `timeout=`) to every `sqlite3.connect(...)` call across all non-test modules (`test_69`).
3. Replace any bare or silent `except Exception: pass` with `except Exception as _exc: logger.debug("suppressed: %s", _exc)` (`test_72`).
4. Enforce multi-tenant guest isolation (`test_70`): check `config.is_developer()` before any disk write (`exams_catalog.json`, `user_wrong_mcqs`, OCR persistence, SFT admin tab `sft_tab4`).
5. Always run offline ETL and verification scripts with `python -B` so no `__pycache__` pollutes Google Drive sync.
