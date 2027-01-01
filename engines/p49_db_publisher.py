# -*- coding: utf-8 -*-
"""
engines/p49_db_publisher.py
===========================
P49 Atomic DB Publication & Track 4 Dataset Deployment Publisher.

Safely publishes all 5 completed P49 tracks into `data/` via local SSD staging
(`%TEMP%\\p49_build\\`) so Google DriveFS never experiences row-by-row SQLite writes
or leftover `-wal`/`-shm`/`-journal`/`.tmp` sidecars:

1. `data/statute_issue_index.db`:
   - `refined_judgment_insights` (5,128 rows, PK=`norm_key`, idx on `jid`, `case_no`,
     `tier`, `stance_cluster_refined`, `authority_score`)
   - `distilled_exam_rubrics` (2,870 rows, PK=`rubric_id`, idx on `exam_year_subject`,
     `source_backend`, `subject`)
   - `statute_system_trees` (500 rows, PK=`statute_key`, idx on `(law_name, article_no)`,
     `(official_law_name, article_no)`, `subject`, `frequency_score`)
   - Upsert Track 2 chunks (`resource_chunks.jsonl` + `ocr_chunks.jsonl`, 4,237 rows) into
     `user_note_chunks` (strictly keeping `canonical_issues` untouched!)
   - Rebuild/sync `user_note_chunks_fts` 1:1 with `user_note_chunks` using FULL-chunk CJK
     n-gram tokenization (no 600-char or 80-token truncation so OCR terms like `差額理論`
     and alphanumeric case codes like `113台簡抗大246` are always retrievable)
   - Link new Track 2 chunks to existing `canonical_issues` in `note_issue_links`
2. Track 2 manifests & caches:
   - `data/unocr_media_manifest.json` from `updated_unocr_manifest.json` (45 ocr_done + 51 pending)
   - Merge newly extracted PDF + OCR entries into `data/samsung_notes_cache.json` (SHA-256 & key dedup)
3. Track 4 datasets:
   - Atomic deploy `law_exam_verified_sft.jsonl`, `dpo_preference_pairs.jsonl`,
     `grpo_user_feedback.jsonl` into `data/` (backing up prior P48 files to `%TEMP%\\p49_build\\`)
4. Strict safety gates:
   - Never touches the 3 mother DBs (`judicial_1m_index.db`, `judicial_exam_core.db`, `judicial_authority.db`)
   - Runs `PRAGMA wal_checkpoint(TRUNCATE)`, `PRAGMA journal_mode=DELETE`, `VACUUM`,
     `PRAGMA integrity_check(1)` both on local SSD and after DriveFS atomic replace
   - Clears stale RO mirror cache files for `statute_issue_index` in `%TEMP%\\lawexam_ro_cache`
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from config import DATA_DIR, JUDICIAL_1M_DIR
from engines.common_utils import (
    atomic_write_json as _cu_atomic_write_json,
    load_jsonl as _cu_load_jsonl,
    now_iso as _now_iso,
)
from engines.storage_manager import cleanup_sidecars
from engines.taxonomy_registry import link_notes_to_canonical_issues

_STOP_FTS_TOKENS = {"的", "之", "於", "與", "或", "及", "其", "該", "為", "是", "在", "由", "被", "依", "按", "就"}
_ALNUM_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
_MIXED_CASE_RE = re.compile(r"\d{2,4}[\u4e00-\u9fff]{1,6}\d{1,6}")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")

MOTHER_DBS = [
    ("judicial_1m_index.db", Path(JUDICIAL_1M_DIR) / "judicial_1m_index.db"),
    ("judicial_exam_core.db", Path(DATA_DIR) / "judicial_exam_core.db"),
    ("judicial_authority.db", Path(DATA_DIR) / "judicial_authority.db"),
]

TRACK4_FILES = [
    "law_exam_verified_sft.jsonl",
    "dpo_preference_pairs.jsonl",
    "grpo_user_feedback.jsonl",
]


def _load_jsonl(path: Path) -> List[Dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"JSONL file not found: {p}")
    return _cu_load_jsonl(p, skip_bad=False)


def _count_jsonl_lines(path: Path) -> int:
    cnt = 0
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                cnt += 1
    return cnt


def _snapshot_mother_db_sizes() -> Dict[str, int]:
    out: Dict[str, int] = {}
    for name, p in MOTHER_DBS:
        if not p.exists():
            raise FileNotFoundError(f"Mother DB missing: {p}")
        out[name] = int(p.stat().st_size)
    return out


def _atomic_copy_file(src: Path, dst: Path) -> None:
    """Copy `src` to a hidden temp file in `dst.parent`, verify byte size, then `os.replace`."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
    src_size = src.stat().st_size
    try:
        shutil.copy2(str(src), str(tmp_dst))
        if tmp_dst.stat().st_size != src_size:
            raise IOError(f"Size mismatch copying {src} -> {tmp_dst}")
        os.replace(str(tmp_dst), str(dst))
    finally:
        if tmp_dst.exists():
            try:
                tmp_dst.unlink()
            except OSError:
                pass


def _atomic_write_json(obj: Any, dst: Path, stage_dir: Path) -> int:
    """Serialize JSON to local SSD first (via common_utils), verify parseable, then atomically replace on DriveFS."""
    staged = stage_dir / f"staged_{dst.name}"
    _cu_atomic_write_json(staged, obj, indent=None, ensure_ascii=False)
    # Sanity verify staged JSON parses back cleanly
    json.loads(staged.read_text(encoding="utf-8"))
    _atomic_copy_file(staged, dst)
    return int(dst.stat().st_size)


def build_full_cjk_search_tokens(text: str) -> str:
    """
    Extract ALL unique CJK 2-grams, mixed case codes (e.g. `113台簡抗大246`), and alphanumeric
    tokens across the ENTIRE text with no 600-char or 80-token truncation.
    """
    src = str(text or "")
    toks: List[str] = []
    seen: Set[str] = set()

    def _add(tok: str) -> None:
        if tok and tok not in seen and tok not in _STOP_FTS_TOKENS:
            seen.add(tok)
            toks.append(tok)

    # 1) Mixed alphanumeric + CJK case numbers (e.g. 113台簡抗大246)
    for m in _MIXED_CASE_RE.findall(src):
        _add(m.lower())

    # 2) Pure alphanumeric words (>=2 chars)
    for m in _ALNUM_TOKEN_RE.findall(src):
        if len(m) >= 2:
            _add(m.lower())

    # 3) All CJK 2-grams across full text (aligns with `build_fts_query_expression`)
    for run in _CJK_RUN_RE.findall(src):
        n = len(run)
        if n >= 2:
            for i in range(n - 1):
                _add(run[i : i + 2])

    return " ".join(toks)


def _clear_stale_ro_mirrors(db_stem: str = "statute_issue_index") -> List[str]:
    mirror_dir = Path(tempfile.gettempdir()) / "lawexam_ro_cache"
    removed: List[str] = []
    if not mirror_dir.exists():
        return removed
    for p in list(mirror_dir.glob(f"{db_stem}_*.db*")):
        try:
            p.unlink()
            removed.append(p.name)
        except OSError:
            pass
    return removed


def _create_and_load_refined_insights(conn: sqlite3.Connection, rows: List[Dict[str, Any]]) -> int:
    conn.execute("DROP TABLE IF EXISTS refined_judgment_insights;")
    conn.execute(
        """
        CREATE TABLE refined_judgment_insights (
            norm_key TEXT PRIMARY KEY,
            jid TEXT NOT NULL DEFAULT '',
            case_no TEXT DEFAULT '',
            court TEXT DEFAULT '',
            case_date TEXT DEFAULT '',
            tier INTEGER DEFAULT 2,
            authority_score REAL DEFAULT 0.0,
            statute_refs_json TEXT DEFAULT '[]',
            core_issue_one_liner TEXT DEFAULT '',
            stance_cluster_refined TEXT DEFAULT '',
            legal_test_elements_json TEXT DEFAULT '[]',
            opposing_or_superseded_view TEXT DEFAULT '',
            exam_application_template TEXT DEFAULT '',
            source_backend TEXT DEFAULT '',
            source_name TEXT DEFAULT '',
            issue_ids_json TEXT DEFAULT '[]',
            grounded_ok INTEGER DEFAULT 1
        );
        """
    )
    conn.executemany(
        """
        INSERT INTO refined_judgment_insights (
            norm_key, jid, case_no, court, case_date, tier, authority_score,
            statute_refs_json, core_issue_one_liner, stance_cluster_refined,
            legal_test_elements_json, opposing_or_superseded_view,
            exam_application_template, source_backend, source_name,
            issue_ids_json, grounded_ok
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        [
            (
                str(r.get("norm_key") or r.get("jid") or ""),
                str(r.get("jid") or ""),
                str(r.get("case_no") or ""),
                str(r.get("court") or ""),
                str(r.get("case_date") or ""),
                int(r.get("tier") or 2),
                float(r.get("authority_score") or 0.0),
                json.dumps(r.get("statute_refs") or [], ensure_ascii=False),
                str(r.get("core_issue_one_liner") or ""),
                str(r.get("stance_cluster_refined") or ""),
                json.dumps(r.get("legal_test_elements") or [], ensure_ascii=False),
                str(r.get("opposing_or_superseded_view") or ""),
                str(r.get("exam_application_template") or ""),
                str(r.get("source_backend") or ""),
                str(r.get("source_name") or ""),
                json.dumps(r.get("issue_ids") or [], ensure_ascii=False),
                1 if r.get("grounded_ok", True) else 0,
            )
            for r in rows
        ],
    )
    conn.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_rji_jid ON refined_judgment_insights(jid);
        CREATE INDEX IF NOT EXISTS idx_rji_case_no ON refined_judgment_insights(case_no);
        CREATE INDEX IF NOT EXISTS idx_rji_tier ON refined_judgment_insights(tier);
        CREATE INDEX IF NOT EXISTS idx_rji_stance ON refined_judgment_insights(stance_cluster_refined);
        CREATE INDEX IF NOT EXISTS idx_rji_auth ON refined_judgment_insights(authority_score DESC);
        """
    )
    return int(conn.execute("SELECT COUNT(*) FROM refined_judgment_insights").fetchone()[0])


def _create_and_load_distilled_rubrics(conn: sqlite3.Connection, rows: List[Dict[str, Any]]) -> int:
    conn.execute("DROP TABLE IF EXISTS distilled_exam_rubrics;")
    conn.execute(
        """
        CREATE TABLE distilled_exam_rubrics (
            rubric_id TEXT PRIMARY KEY,
            source_id TEXT DEFAULT '',
            source_file TEXT DEFAULT '',
            statute_refs_json TEXT DEFAULT '[]',
            exam_year_subject TEXT DEFAULT '',
            question_no TEXT DEFAULT '',
            case_no TEXT DEFAULT '',
            subject TEXT DEFAULT '',
            domain TEXT DEFAULT '',
            topic TEXT DEFAULT '',
            precedent_reference TEXT DEFAULT '',
            issue_spotting_hook TEXT DEFAULT '',
            majority_and_minority_views_json TEXT DEFAULT '{}',
            key_subsumption_facts_json TEXT DEFAULT '[]',
            must_hit_keywords_json TEXT DEFAULT '[]',
            common_pitfalls_json TEXT DEFAULT '[]',
            source_backend TEXT DEFAULT '',
            topic_rubric_source TEXT DEFAULT '',
            grounded_ok INTEGER DEFAULT 1,
            dropped_invalid_statutes_json TEXT DEFAULT '[]'
        );
        """
    )
    conn.executemany(
        """
        INSERT INTO distilled_exam_rubrics (
            rubric_id, source_id, source_file, statute_refs_json,
            exam_year_subject, question_no, case_no, subject, domain, topic,
            precedent_reference, issue_spotting_hook, majority_and_minority_views_json,
            key_subsumption_facts_json, must_hit_keywords_json, common_pitfalls_json,
            source_backend, topic_rubric_source, grounded_ok, dropped_invalid_statutes_json
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        [
            (
                str(r.get("rubric_id") or ""),
                str(r.get("source_id") or ""),
                str(r.get("source_file") or ""),
                json.dumps(r.get("statute_refs") or [], ensure_ascii=False),
                str(r.get("exam_year_subject") or ""),
                str(r.get("question_no") or ""),
                str(r.get("case_no") or ""),
                str(r.get("subject") or ""),
                str(r.get("domain") or ""),
                str(r.get("topic") or ""),
                str(r.get("precedent_reference") or ""),
                str(r.get("issue_spotting_hook") or ""),
                json.dumps(r.get("majority_and_minority_views") or {}, ensure_ascii=False),
                json.dumps(r.get("key_subsumption_facts") or [], ensure_ascii=False),
                json.dumps(r.get("must_hit_keywords") or [], ensure_ascii=False),
                json.dumps(r.get("common_pitfalls") or [], ensure_ascii=False),
                str(r.get("source_backend") or ""),
                str(r.get("topic_rubric_source") or ""),
                1 if r.get("grounded_ok", True) else 0,
                json.dumps(r.get("dropped_invalid_statutes") or [], ensure_ascii=False),
            )
            for r in rows
        ],
    )
    conn.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_der_exam_ys ON distilled_exam_rubrics(exam_year_subject);
        CREATE INDEX IF NOT EXISTS idx_der_backend ON distilled_exam_rubrics(source_backend);
        CREATE INDEX IF NOT EXISTS idx_der_subject ON distilled_exam_rubrics(subject);
        """
    )
    return int(conn.execute("SELECT COUNT(*) FROM distilled_exam_rubrics").fetchone()[0])


def _create_and_load_system_trees(conn: sqlite3.Connection, rows: List[Dict[str, Any]]) -> int:
    conn.execute("DROP TABLE IF EXISTS statute_system_trees;")
    conn.execute(
        """
        CREATE TABLE statute_system_trees (
            statute_key TEXT PRIMARY KEY,
            rank INTEGER DEFAULT 0,
            law_name TEXT NOT NULL,
            official_law_name TEXT DEFAULT '',
            article_no TEXT NOT NULL,
            subject TEXT DEFAULT '',
            frequency_score REAL DEFAULT 0.0,
            signal_breakdown_json TEXT DEFAULT '{}',
            article_excerpt TEXT DEFAULT '',
            requirement_tree_json TEXT DEFAULT '{}',
            evolution_timeline_json TEXT DEFAULT '[]',
            grounded_ok INTEGER DEFAULT 1,
            source_backend TEXT DEFAULT ''
        );
        """
    )
    conn.executemany(
        """
        INSERT INTO statute_system_trees (
            statute_key, rank, law_name, official_law_name, article_no,
            subject, frequency_score, signal_breakdown_json, article_excerpt,
            requirement_tree_json, evolution_timeline_json, grounded_ok, source_backend
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        [
            (
                str(r.get("statute_key") or ""),
                int(r.get("rank") or 0),
                str(r.get("law_name") or ""),
                str(r.get("official_law_name") or ""),
                str(r.get("article_no") or ""),
                str(r.get("subject") or ""),
                float(r.get("frequency_score") or 0.0),
                json.dumps(r.get("signal_breakdown") or {}, ensure_ascii=False),
                str(r.get("article_excerpt") or ""),
                json.dumps(r.get("requirement_tree") or {}, ensure_ascii=False),
                json.dumps(r.get("evolution_timeline") or [], ensure_ascii=False),
                1 if r.get("grounded_ok", True) else 0,
                str(r.get("source_backend") or ""),
            )
            for r in rows
        ],
    )
    conn.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_sst_law_art ON statute_system_trees(law_name, article_no);
        CREATE INDEX IF NOT EXISTS idx_sst_official_art ON statute_system_trees(official_law_name, article_no);
        CREATE INDEX IF NOT EXISTS idx_sst_subject ON statute_system_trees(subject);
        CREATE INDEX IF NOT EXISTS idx_sst_freq ON statute_system_trees(frequency_score DESC);
        """
    )
    return int(conn.execute("SELECT COUNT(*) FROM statute_system_trees").fetchone()[0])


def _upsert_track2_notes_and_sync_fts(
    conn: sqlite3.Connection,
    resource_chunks: List[Dict[str, Any]],
    ocr_chunks: List[Dict[str, Any]],
) -> Dict[str, int]:
    now_iso = _now_iso()
    existing_ids = {r[0] for r in conn.execute("SELECT chunk_id FROM user_note_chunks").fetchall()}
    existing_count = len(existing_ids)

    seen_new: Set[str] = set()
    all_t2: List[Dict[str, Any]] = []
    inserted_chunks: List[Dict[str, Any]] = []
    for c in resource_chunks + ocr_chunks:
        cid = str(c.get("chunk_id") or "").strip()
        if not cid or cid in seen_new:
            continue
        seen_new.add(cid)
        statutes = [str(s) for s in (c.get("statutes") or []) if s]
        rec = {
            "chunk_id": cid,
            "source_file": str(c.get("source_file") or ""),
            "subject": str(c.get("subject") or ""),
            "chunk_index": int(c.get("chunk_index") or 0),
            "chunk_text": str(c.get("chunk_text") or ""),
            "statutes": statutes,
        }
        all_t2.append(rec)
        if cid not in existing_ids:
            inserted_chunks.append(rec)

    # Idempotent upsert into user_note_chunks (NEVER modifies canonical_issues!)
    conn.executemany(
        """
        INSERT OR REPLACE INTO user_note_chunks
            (chunk_id, source_file, subject, chunk_index, chunk_text, statutes_json, updated_at)
        VALUES (?,?,?,?,?,?,?)
        """,
        [
            (
                c["chunk_id"],
                c["source_file"],
                c["subject"],
                c["chunk_index"],
                c["chunk_text"],
                json.dumps(c["statutes"], ensure_ascii=False),
                now_iso,
            )
            for c in all_t2
        ],
    )

    # Link ALL Track 2 chunks against existing canonical_issues (read-only on canonical_issues)
    canon_rows = conn.execute(
        "SELECT issue_id, subject, title, statutes_json, keywords_json FROM canonical_issues"
    ).fetchall()
    canonical_issues = [
        {
            "issue_id": r[0],
            "subject": r[1] or "",
            "title": r[2] or "",
            "statutes": json.loads(r[3] or "[]"),
            "keywords": json.loads(r[4] or "[]"),
        }
        for r in canon_rows
    ]
    new_links = link_notes_to_canonical_issues(all_t2, canonical_issues)
    if new_links:
        conn.executemany(
            "INSERT OR REPLACE INTO note_issue_links (chunk_id, issue_id, score) VALUES (?,?,?)",
            [(lk["chunk_id"], lk["issue_id"], lk["score"]) for lk in new_links],
        )

    # Full rebuild of user_note_chunks_fts from user_note_chunks so counts match 1:1
    conn.execute("DROP TABLE IF EXISTS user_note_chunks_fts;")
    conn.execute(
        """
        CREATE VIRTUAL TABLE user_note_chunks_fts USING fts5(
            chunk_id UNINDEXED,
            source_file,
            subject,
            statutes_text,
            chunk_text,
            search_tokens
        );
        """
    )
    all_rows = conn.execute(
        "SELECT chunk_id, source_file, subject, chunk_text, statutes_json FROM user_note_chunks"
    ).fetchall()
    fts_batch: List[Tuple[str, str, str, str, str, str]] = []
    for cid, src_file, subj, ctext, sjson in all_rows:
        try:
            st_list = json.loads(sjson or "[]")
        except (ValueError, TypeError):
            st_list = []
        st_text = " ".join(str(x) for x in st_list if x)
        # Full-chunk tokenization (no 600-char or 80-token truncation!)
        tokens = build_full_cjk_search_tokens(f"{src_file} {subj} {st_text} {ctext}")
        fts_batch.append((cid, src_file or "", subj or "", st_text, ctext or "", tokens))
    conn.executemany(
        """
        INSERT INTO user_note_chunks_fts
            (chunk_id, source_file, subject, statutes_text, chunk_text, search_tokens)
        VALUES (?,?,?,?,?,?)
        """,
        fts_batch,
    )

    total_unc = int(conn.execute("SELECT COUNT(*) FROM user_note_chunks").fetchone()[0])
    total_fts = int(conn.execute("SELECT COUNT(*) FROM user_note_chunks_fts").fetchone()[0])
    total_nil = int(conn.execute("SELECT COUNT(*) FROM note_issue_links").fetchone()[0])
    return {
        "existing_before": existing_count,
        "track2_upserted": len(all_t2),
        "track2_newly_added": len(inserted_chunks),
        "user_note_chunks_total": total_unc,
        "user_note_chunks_fts_total": total_fts,
        "note_issue_links_added_or_replaced": len(new_links),
        "note_issue_links_total": total_nil,
    }


def _merge_samsung_notes_cache(
    cache_path: Path,
    resource_pdfs: List[Dict[str, Any]],
    ocr_results: List[Dict[str, Any]],
    stage_dir: Path,
) -> Dict[str, Any]:
    cache: Dict[str, Any] = json.loads(cache_path.read_text(encoding="utf-8"))
    before_count = len(cache)
    seen_shas: Set[str] = {
        str(v.get("sha256") or "")
        for v in cache.values()
        if isinstance(v, dict) and v.get("sha256")
    }
    seen_paths: Set[str] = {
        str(v.get("source_path") or "").lower()
        for v in cache.values()
        if isinstance(v, dict) and v.get("source_path")
    }

    added_pdfs = 0
    for r in resource_pdfs:
        sha = str(r.get("sha256") or "")
        fpath = str(r.get("path") or "")
        if (sha and sha in seen_shas) or (fpath and fpath.lower() in seen_paths):
            continue
        key = str(r.get("filename") or f"resource_{sha[:12]}.pdf")
        if key in cache:
            subj = str(r.get("subject") or "綜合")
            key = f"{subj}_{key}"
        if key in cache:
            key = f"{key}__{sha[:8]}"
        cache[key] = {
            "subject": str(r.get("subject") or "綜合"),
            "text": str(r.get("text") or ""),
            "size_mb": float(r.get("size_mb") or 0.0),
            "logical_key": str(r.get("logical_key") or key),
            "sha256": sha,
            "source_path": fpath,
            "source_origin": "track2_resource_pdf",
        }
        if sha:
            seen_shas.add(sha)
        if fpath:
            seen_paths.add(fpath.lower())
        added_pdfs += 1

    added_ocr = 0
    for r in ocr_results:
        status = str(r.get("ocr_status") or "")
        if status not in ("ocr_done", "partial_ocr"):
            continue
        sha = str(r.get("sha256") or "")
        fpath = str(r.get("path") or "")
        if (sha and sha in seen_shas) or (fpath and fpath.lower() in seen_paths):
            continue
        key = str(r.get("filename") or f"ocr_{sha[:12]}")
        if key in cache:
            subj = str(r.get("subject") or "綜合")
            key = f"{subj}_{key}"
        if key in cache:
            key = f"{key}__{sha[:8]}"
        md_text = str(r.get("markdown_text") or "")
        size_mb = round(len(md_text.encode("utf-8")) / (1024 * 1024), 4)
        cache[key] = {
            "subject": str(r.get("subject") or "綜合"),
            "text": md_text,
            "size_mb": size_mb,
            "logical_key": f"{r.get('subject') or '綜合'}::ocr::{r.get('filename') or sha[:12]}",
            "sha256": sha,
            "source_path": fpath,
            "ocr_backend": str(r.get("ocr_backend") or "native_vision"),
            "ocr_status": status,
            "source_origin": "track2_ocr",
        }
        if sha:
            seen_shas.add(sha)
        if fpath:
            seen_paths.add(fpath.lower())
        added_ocr += 1

    out_bytes = _atomic_write_json(cache, cache_path, stage_dir)
    # Verify persisted JSON on DriveFS
    verify_obj = json.loads(cache_path.read_text(encoding="utf-8"))
    return {
        "before_count": before_count,
        "added_resource_pdfs": added_pdfs,
        "added_ocr_entries": added_ocr,
        "after_count": len(verify_obj),
        "bytes": out_bytes,
    }


def _deploy_manifest(src: Path, dst: Path, stage_dir: Path) -> Dict[str, Any]:
    obj = json.loads(src.read_text(encoding="utf-8"))
    items = obj.get("items") or []
    status_counts = Counter(x.get("ocr_status") for x in items if isinstance(x, dict))
    out_bytes = _atomic_write_json(obj, dst, stage_dir)
    verify = json.loads(dst.read_text(encoding="utf-8"))
    v_items = verify.get("items") or []
    v_counts = Counter(x.get("ocr_status") for x in v_items if isinstance(x, dict))
    return {
        "total_items": len(v_items),
        "ocr_done": int(v_counts.get("ocr_done", 0)),
        "partial_ocr": int(v_counts.get("partial_ocr", 0)),
        "pending_ocr": int(v_counts.get("pending_ocr", 0)),
        "backend_breakdown": verify.get("backend_breakdown") or {},
        "bytes": out_bytes,
    }


def _deploy_track4_datasets(src_dir: Path, data_dir: Path, backup_dir: Path) -> Dict[str, Any]:
    backup_dir.mkdir(parents=True, exist_ok=True)
    report: Dict[str, Any] = {}
    for fn in TRACK4_FILES:
        src = src_dir / fn
        dst = data_dir / fn
        if not src.exists():
            raise FileNotFoundError(f"Track 4 source missing: {src}")
        old_info: Dict[str, Any] = {"existed": dst.exists()}
        if dst.exists():
            bkp = backup_dir / fn
            shutil.copy2(str(dst), str(bkp))
            old_info["bytes"] = int(dst.stat().st_size)
            old_info["rows"] = _count_jsonl_lines(dst)
        _atomic_copy_file(src, dst)
        new_rows = _count_jsonl_lines(dst)
        new_bytes = int(dst.stat().st_size)
        if new_bytes != int(src.stat().st_size):
            raise IOError(f"Track 4 DriveFS byte mismatch for {fn}: {new_bytes} != {src.stat().st_size}")
        report[fn] = {"old": old_info, "rows": new_rows, "bytes": new_bytes}
    return report


def publish_all(
    *,
    data_dir: Path = Path(DATA_DIR),
    skip_db: bool = False,
    skip_caches: bool = False,
    skip_track4: bool = False,
    stage_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    data_dir = Path(data_dir)
    enr = data_dir / "llm_enrichment"
    db_path = data_dir / "statute_issue_index.db"
    stage_dir = Path(stage_dir) if stage_dir else (Path(tempfile.gettempdir()) / "p50_build")
    stage_dir.mkdir(parents=True, exist_ok=True)

    mother_before = _snapshot_mother_db_sizes()
    result: Dict[str, Any] = {
        "published_at": _now_iso(),
        "stage_dir": str(stage_dir),
        "mother_dbs_before": mother_before,
    }

    if not skip_db:
        print("[1/5] Loading P49 Track 1/2/3/5 JSONL inputs...", flush=True)
        t1_rows = _load_jsonl(enr / "track1_judgments" / "refined_judgment_insights.jsonl")
        t2_res = _load_jsonl(enr / "track2_ocr" / "resource_chunks.jsonl")
        t2_ocr = _load_jsonl(enr / "track2_ocr" / "ocr_chunks.jsonl")
        t3_rows = _load_jsonl(enr / "track3_rubrics" / "distilled_exam_rubrics.jsonl")
        t5_rows = _load_jsonl(enr / "track5_systree" / "statute_system_trees.jsonl")
        print(
            f"  Loaded: T1={len(t1_rows)}, T2_res={len(t2_res)}, T2_ocr={len(t2_ocr)}, "
            f"T3={len(t3_rows)}, T5={len(t5_rows)}",
            flush=True,
        )

        # Stage copy to local SSD (NEVER write row-by-row on DriveFS!)
        staged_db = stage_dir / "statute_issue_index.db"
        backup_db = stage_dir / "backup_statute_issue_index.db"
        cleanup_sidecars(staged_db)
        print(f"[2/5] Copying {db_path} -> {staged_db} (and backup)...", flush=True)
        shutil.copy2(str(db_path), str(backup_db))
        shutil.copy2(str(db_path), str(staged_db))

        conn = sqlite3.connect(str(staged_db), timeout=60.0)
        try:
            conn.execute("PRAGMA busy_timeout = 60000;")
            conn.execute("PRAGMA journal_mode = OFF;")
            conn.execute("PRAGMA synchronous = OFF;")
            conn.execute("PRAGMA temp_store = MEMORY;")

            starting_counts = {
                tbl: int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
                for tbl in (
                    "user_note_chunks",
                    "user_note_chunks_fts",
                    "note_issue_links",
                    "canonical_issues",
                    "judgment_issue_labels",
                    "reference_judgments",
                    "exam_scoring_standards",
                )
            }
            print("  Starting counts:", starting_counts, flush=True)

            print("[3/5] Building new P49 tables & syncing Track 2 notes/FTS...", flush=True)
            c_rji = _create_and_load_refined_insights(conn, t1_rows)
            c_der = _create_and_load_distilled_rubrics(conn, t3_rows)
            c_sst = _create_and_load_system_trees(conn, t5_rows)
            t2_stats = _upsert_track2_notes_and_sync_fts(conn, t2_res, t2_ocr)
            conn.commit()

            # Verify canonical_issues strictly untouched!
            canon_after = int(conn.execute("SELECT COUNT(*) FROM canonical_issues").fetchone()[0])
            if canon_after != starting_counts["canonical_issues"]:
                raise RuntimeError(
                    f"canonical_issues mutated! {starting_counts['canonical_issues']} -> {canon_after}"
                )

            print("  Checkpointing, switching to DELETE mode, VACUUM, integrity_check...", flush=True)
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            jm = conn.execute("PRAGMA journal_mode = DELETE;").fetchone()[0]
            conn.execute("PRAGMA synchronous = NORMAL;")
            conn.execute("VACUUM;")
            ic = conn.execute("PRAGMA integrity_check(1);").fetchone()[0]
            if str(ic).lower() != "ok":
                raise RuntimeError(f"Staged DB integrity_check failed: {ic}")

            final_counts = {
                tbl: int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
                for tbl in (
                    "refined_judgment_insights",
                    "distilled_exam_rubrics",
                    "statute_system_trees",
                    "user_note_chunks",
                    "user_note_chunks_fts",
                    "note_issue_links",
                    "canonical_issues",
                    "judgment_issue_labels",
                    "reference_judgments",
                    "exam_scoring_standards",
                )
            }
            conn.close()
        except Exception:
            conn.close()
            raise

        # Atomic swap back to DriveFS
        print(f"  Atomically replacing {db_path} ({staged_db.stat().st_size:,} bytes)...", flush=True)
        cleanup_sidecars(db_path)
        _atomic_copy_file(staged_db, db_path)
        removed_sc = cleanup_sidecars(db_path)

        # Verify on DriveFS directly (read-only)
        v_conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True, timeout=30.0)
        try:
            drivefs_ic = v_conn.execute("PRAGMA integrity_check(1);").fetchone()[0]
            if str(drivefs_ic).lower() != "ok":
                raise RuntimeError(f"DriveFS DB integrity_check failed: {drivefs_ic}")
            drivefs_counts = {
                tbl: int(v_conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
                for tbl in final_counts
            }
        finally:
            v_conn.close()

        cleared_mirrors = _clear_stale_ro_mirrors("statute_issue_index")
        result["db"] = {
            "path": str(db_path),
            "size_bytes": int(db_path.stat().st_size),
            "size_mb": round(db_path.stat().st_size / (1024 * 1024), 2),
            "journal_mode": str(jm).lower(),
            "staged_integrity_check": str(ic),
            "drivefs_integrity_check": str(drivefs_ic),
            "removed_sidecars": removed_sc,
            "cleared_ro_mirrors": cleared_mirrors,
            "starting_counts": starting_counts,
            "final_counts": drivefs_counts,
            "track2_sync": t2_stats,
        }
        print(
            f"  DB published OK! {result['db']['size_mb']} MB | "
            f"RJI={c_rji}, DER={c_der}, SST={c_sst}, "
            f"UNC={drivefs_counts['user_note_chunks']}, FTS={drivefs_counts['user_note_chunks_fts']}, "
            f"NIL={drivefs_counts['note_issue_links']}",
            flush=True,
        )

    if not skip_caches:
        print("[4/5] Deploying Track 2 manifest & merging samsung_notes_cache.json...", flush=True)
        manifest_stats = _deploy_manifest(
            enr / "track2_ocr" / "updated_unocr_manifest.json",
            data_dir / "unocr_media_manifest.json",
            stage_dir,
        )
        res_pdfs = _load_jsonl(enr / "track2_ocr" / "resource_pdfs_extracted.jsonl")
        ocr_res = _load_jsonl(enr / "track2_ocr" / "ocr_results.jsonl")
        cache_stats = _merge_samsung_notes_cache(
            data_dir / "samsung_notes_cache.json",
            res_pdfs,
            ocr_res,
            stage_dir,
        )
        result["unocr_manifest"] = manifest_stats
        result["samsung_notes_cache"] = cache_stats
        print(
            f"  Manifest: {manifest_stats['ocr_done']} ocr_done / {manifest_stats['partial_ocr']} partial_ocr / "
            f"{manifest_stats['pending_ocr']} pending ({manifest_stats['total_items']} total) | "
            f"Cache: {cache_stats['before_count']} -> {cache_stats['after_count']}",
            flush=True,
        )

    if not skip_track4:
        print("[5/5] Deploying Track 4 SFT/DPO/GRPO datasets...", flush=True)
        t4_stats = _deploy_track4_datasets(
            enr / "track4_datasets",
            data_dir,
            stage_dir / "backup_datasets",
        )
        result["track4_datasets"] = t4_stats
        for fn, info in t4_stats.items():
            print(f"  {fn}: {info['rows']:,} rows ({info['bytes']:,} bytes)", flush=True)

    mother_after = _snapshot_mother_db_sizes()
    if mother_after != mother_before:
        raise RuntimeError(f"MOTHER DB SIZE CHANGED! {mother_before} -> {mother_after}")
    stray_sidecars = [
        f for f in os.listdir(data_dir) if f.endswith(("-wal", "-shm", "-journal", ".tmp"))
    ]
    result["mother_dbs_after"] = mother_after
    result["mother_dbs_unchanged"] = True
    result["data_dir_sidecars"] = stray_sidecars

    if stray_sidecars:
        print(f"  WARNING: stray sidecars found in {data_dir}: {stray_sidecars}", flush=True)

    report_path = stage_dir / "p49_publish_report.json"
    report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    result["report_path"] = str(report_path)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Atomic P49 DB & Track 4 dataset publisher")
    parser.add_argument("--skip-db", action="store_true")
    parser.add_argument("--skip-caches", action="store_true")
    parser.add_argument("--skip-track4", action="store_true")
    args = parser.parse_args()
    res = publish_all(
        skip_db=args.skip_db,
        skip_caches=args.skip_caches,
        skip_track4=args.skip_track4,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
