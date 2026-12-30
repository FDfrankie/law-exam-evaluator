# -*- coding: utf-8 -*-
"""
llm_gold_refiner.py (v5.0 Strangler-Fig Compatibility Facade)
=============================================================
核心已遷入 `engines.llm_refiner`。
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from engines.llm_refiner import (
    _build_refine_prompt,
    _extract_json_dict,
    _strict_verify_statute,
    ensure_llm_refiner_schema,
    get_llm_refine_status,
    refine_gold_judgments,
    validate_and_ground_llm_payload,
)

__all__ = [
    "_build_refine_prompt",
    "_extract_json_dict",
    "_strict_verify_statute",
    "ensure_llm_refiner_schema",
    "get_llm_refine_status",
    "refine_gold_judgments",
    "validate_and_ground_llm_payload",
]

if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description="Top 3,000-5,000 黃金裁判 LLM 語意精標管線 (v5.0)")
    ap.add_argument("--limit", type=int, default=3000)
    ap.add_argument("--rate-limit", type=float, default=0.25)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()
    if args.status:
        print(json.dumps(get_llm_refine_status(), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(refine_gold_judgments(limit=args.limit, rate_limit_sec=args.rate_limit, dry_run=args.dry_run), ensure_ascii=False, indent=2))
