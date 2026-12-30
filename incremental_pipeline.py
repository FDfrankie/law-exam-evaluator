# -*- coding: utf-8 -*-
"""
incremental_pipeline.py (v5.0 Strangler-Fig Compatibility Facade)
=================================================================
核心已遷入 `engines.pipeline`。
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from engines.pipeline import (
    check_sidecars_and_mother_dbs,
    collect_source_fingerprints,
    get_pipeline_status,
    run_incremental_pipeline,
)

__all__ = [
    "check_sidecars_and_mother_dbs",
    "collect_source_fingerprints",
    "get_pipeline_status",
    "run_incremental_pipeline",
]

if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description="LawExamData 一鍵冪等增量維運閉環 (v5.0)")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    if args.status:
        print(json.dumps(get_pipeline_status(), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(run_incremental_pipeline(force=args.force, dry_run=args.dry_run), ensure_ascii=False, indent=2))
