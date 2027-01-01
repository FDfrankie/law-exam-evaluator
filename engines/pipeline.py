# -*- coding: utf-8 -*-
"""
engines/pipeline.py
===================
LawExamData v5.0 單一冪等「一鍵增量維運閉環」。
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from config import DATA_DIR, NATIONAL_LAWS_DIR
from engines.llm_refiner import get_llm_refine_status
from engines.storage_manager import file_signature_dict, find_sidecars

logger = logging.getLogger(__name__)


def _state_path() -> Path:
    return Path(DATA_DIR) / "incremental_pipeline_state.json"


def collect_source_fingerprints() -> Dict[str, Dict[str, Any]]:
    from crawler_reference_judgments import get_statute_issue_db_path
    from legal_kg_builder import get_legal_kg_db_path

    data_root = Path(DATA_DIR)
    code_root = Path(__file__).resolve().parent.parent
    return {
        "statute_issue_index": file_signature_dict(get_statute_issue_db_path()),
        "legal_kg": file_signature_dict(get_legal_kg_db_path()),
        "judicial_authority": file_signature_dict(data_root / "judicial_authority.db"),
        "samsung_notes_cache": file_signature_dict(data_root / "samsung_notes_cache.json"),
        "chlaw": file_signature_dict(Path(NATIONAL_LAWS_DIR) / "ChLaw.json"),
        "grpo_train": file_signature_dict(data_root / "grpo_train_dataset.jsonl"),
        "audit_sample_50": file_signature_dict(data_root / "label_audit_sample_50.md"),
        "code_root": {"exists": code_root.exists(), "size": 0, "mtime": 0.0},
    }


def check_sidecars_and_mother_dbs() -> Dict[str, Any]:
    data_root = Path(DATA_DIR)
    sidecars: List[str] = find_sidecars(
        (data_root / "judicial_authority.db", data_root / "statute_issue_index.db", data_root / "legal_kg.db")
    )
    mother_stats = {
        "judicial_1m_index.db": file_signature_dict(data_root / "judicial_1m_db" / "judicial_1m_index.db"),
        "judicial_exam_core.db": file_signature_dict(data_root / "judicial_exam_core.db"),
        "judicial_authority.db": file_signature_dict(data_root / "judicial_authority.db"),
    }
    return {
        "sidecars": sidecars,
        "sidecars_clean": len(sidecars) == 0,
        "mother_dbs": mother_stats,
    }


def get_pipeline_status() -> Dict[str, Any]:
    sp = _state_path()
    last_state: Dict[str, Any] = {}
    if sp.exists():
        try:
            last_state = json.loads(sp.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.debug("state read skipped: %s", exc)
    cur_fp = collect_source_fingerprints()
    prev_fp = last_state.get("fingerprints") or {}
    changed = [
        k for k in ("samsung_notes_cache", "chlaw", "statute_issue_index")
        if cur_fp.get(k) != prev_fp.get(k)
    ]
    return {
        "last_run_at": last_state.get("last_run_at", "尚未執行"),
        "changed_sources": changed,
        "needs_sync": bool(changed) or not last_state,
        "llm_refine": get_llm_refine_status(),
        "integrity": check_sidecars_and_mother_dbs(),
    }


def run_incremental_pipeline(*, force: bool = False, dry_run: bool = False) -> Dict[str, Any]:
    t0 = time.perf_counter()
    status_before = get_pipeline_status()
    if dry_run:
        return {"status": "dry_run", "would_run": bool(force or status_before["needs_sync"]), "before": status_before}
    if (not force) and (not status_before["needs_sync"]):
        return {"status": "up_to_date", "elapsed_sec": round(time.perf_counter() - t0, 2), "before": status_before}

    from legal_issue_labeller import repair_and_purify_index_incremental
    from legal_kg_builder import build_legal_kg
    from rlvr_issue_trainer import build_grpo_dataset_from_local_dbs
    from engines.data_integrator import sync_all_notes_and_media_manifest
    from engines.feedback_flywheel import export_flywheel_datasets, get_flywheel_metrics, seed_flywheel_from_existing_corpora

    notes_sync_res = sync_all_notes_and_media_manifest(max_new_pdfs=0, max_pdf_mb=0.0, max_pdf_pages=0, include_resource_lnk=True, max_resource_files=0, update_cache=True)
    purify_res = repair_and_purify_index_incremental()
    kg_res = build_legal_kg()
    grpo_res = build_grpo_dataset_from_local_dbs()
    flywheel_res = export_flywheel_datasets()
    seed_res = seed_flywheel_from_existing_corpora()
    flywheel_metrics = get_flywheel_metrics()
    integrity = check_sidecars_and_mother_dbs()

    out = {
        "status": "ok",
        "last_run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "notes_sync": notes_sync_res,
        "purify": purify_res,
        "kg": kg_res,
        "grpo": grpo_res,
        "flywheel_export": flywheel_res,
        "flywheel_seed": seed_res,
        "flywheel_metrics": flywheel_metrics,
        "integrity": integrity,
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "fingerprints": collect_source_fingerprints(),
    }
    sp = _state_path()
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out
