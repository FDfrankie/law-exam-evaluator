# -*- coding: utf-8 -*-
"""
incremental_pipeline.py
=======================
Part D: 單一冪等「一鍵增量維運閉環」。

自動偵測：
- 個人筆記 (`user_notes` / `samsung_notes_cache.json`)
- 官方具參考價值裁判 (`statute_issue_index.db`)
- 全國法規 (`ChLaw.json`)
並依序執行：
1. 增量淨化與 schema 對齊 (`repair_and_purify_index_incremental`) — 免重跑 6,000–10,000 秒全庫
2. 重建四維異質知識圖譜與考點盲區熱力雷達 (`legal_kg_builder.build_legal_kg`)
3. 重產無洩漏 GRPO 訓練與評估集 (`rlvr_issue_trainer.build_grpo_dataset_from_local_dbs`)
4. 檢核三座原始母庫零減損與零 `-wal`/`-shm`/`-journal` sidecar 殘留
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from config import DATA_DIR, NATIONAL_LAWS_DIR
from crawler_reference_judgments import get_statute_issue_db_path
from legal_kg_builder import get_legal_kg_db_path

logger = logging.getLogger(__name__)


def _state_path() -> Path:
    return Path(DATA_DIR) / "incremental_pipeline_state.json"


def _file_sig(p: Path) -> Dict[str, Any]:
    if not p.exists():
        return {"exists": False, "size": 0, "mtime": 0.0}
    st = p.stat()
    return {"exists": True, "size": int(st.st_size), "mtime": round(float(st.st_mtime), 2)}


def collect_source_fingerprints() -> Dict[str, Dict[str, Any]]:
    data_root = Path(DATA_DIR)
    code_root = Path(__file__).resolve().parent
    return {
        "statute_issue_index": _file_sig(get_statute_issue_db_path()),
        "legal_kg": _file_sig(get_legal_kg_db_path()),
        "judicial_authority": _file_sig(data_root / "judicial_authority.db"),
        "samsung_notes_cache": _file_sig(data_root / "samsung_notes_cache.json"),
        "chlaw": _file_sig(Path(NATIONAL_LAWS_DIR) / "ChLaw.json"),
        "grpo_train": _file_sig(data_root / "grpo_train_dataset.jsonl"),
        "audit_sample_50": _file_sig(data_root / "label_audit_sample_50.md"),
        "code_root": {"exists": code_root.exists(), "size": 0, "mtime": 0.0},
    }


def check_sidecars_and_mother_dbs() -> Dict[str, Any]:
    data_root = Path(DATA_DIR)
    sidecars: List[str] = []
    for nm in ("judicial_authority.db", "statute_issue_index.db", "legal_kg.db"):
        p = data_root / nm
        if p.exists():
            for ext in ("-wal", "-shm", "-journal"):
                sc = Path(str(p) + ext)
                if sc.exists():
                    sidecars.append(sc.name)

    mother_stats = {
        "judicial_1m_index.db": _file_sig(data_root / "judicial_1m_db" / "judicial_1m_index.db"),
        "judicial_exam_core.db": _file_sig(data_root / "judicial_exam_core.db"),
        "judicial_authority.db": _file_sig(data_root / "judicial_authority.db"),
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
    from llm_gold_refiner import get_llm_refine_status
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

    purify_res = repair_and_purify_index_incremental()
    kg_res = build_legal_kg()
    grpo_res = build_grpo_dataset_from_local_dbs()
    integrity = check_sidecars_and_mother_dbs()

    out = {
        "status": "ok",
        "last_run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "purify": purify_res,
        "kg": kg_res,
        "grpo": grpo_res,
        "integrity": integrity,
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "fingerprints": collect_source_fingerprints(),
    }
    sp = _state_path()
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description="LawExamData 一鍵冪等增量維運閉環")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    if args.status:
        print(json.dumps(get_pipeline_status(), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(run_incremental_pipeline(force=args.force, dry_run=args.dry_run), ensure_ascii=False, indent=2))
