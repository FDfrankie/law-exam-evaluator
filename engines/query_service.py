# -*- coding: utf-8 -*-
"""
engines/query_service.py
========================
LawExamData v5.0 全棧單一權威查詢契約（Typed Repository Facade）。
統一供應：
- Streamlit 13 模式 (`views/mode_*.py`)
- REST API (`api_server.py`)
- 獨立三欄式 IDE (`web/legal_fact_ide.html`)
- 標準 MCP Server (`lawexam_mcp_server.py`)

以強型別 `TypedDict` 鎖定跨端回傳欄位，杜絕欄位飄移。
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, TypedDict

from engines.evolution_engine import get_statute_evolution_report
from engines.fact_reasoner import (
    get_due_weak_issues,
    get_fact_issue_engine,
    record_issue_mastery,
)
from engines.judgment_classifier import (
    get_statute_fused_issues_and_reps,
    search_fused_issues_and_judgments,
)
from engines.statute_registry import extract_grounded_statutes, get_statute_registry, normalize_article_no, normalize_canonical_law
from engines.storage_manager import open_sqlite_ro

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# P49 LLM Enrichment Read-Only Cache Layer (60s stat TTL for DriveFS safety)
# ---------------------------------------------------------------------------
_ENRICH_CACHE_LOCK = threading.Lock()
_ENRICH_DB_STATE: Dict[str, Dict[str, Any]] = {}
_ENRICH_VALUE_CACHE: Dict[Tuple[Any, ...], Any] = {}
_ENRICH_STAT_TTL_SEC = 60.0
_ENRICH_VALUE_CACHE_MAX = 2048
_ENRICH_TABLES = (
    "refined_judgment_insights",
    "distilled_exam_rubrics",
    "statute_system_trees",
)


def _default_index_db_path() -> Path:
    from crawler_reference_judgments import get_statute_issue_db_path
    return Path(get_statute_issue_db_path())


def _safe_json_loads(raw: Any, default: Any) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (list, dict)):
        return raw
    s = str(raw).strip()
    if not s:
        return default
    try:
        val = json.loads(s)
        return val if isinstance(val, type(default)) else default
    except (ValueError, TypeError):
        return default


def _normalize_statute_keys(law_name: str, article_no: str) -> Tuple[str, str, str, List[str]]:
    disp_lw = normalize_canonical_law(law_name, for_display=True)
    off_lw = normalize_canonical_law(law_name, for_display=False)
    ano = normalize_article_no(article_no)
    canons: List[str] = []
    if disp_lw and ano:
        canons.append(f"{disp_lw}第{ano}條")
    if off_lw and ano and f"{off_lw}第{ano}條" not in canons:
        canons.append(f"{off_lw}第{ano}條")
    return disp_lw, off_lw, ano, canons


def _get_enrichment_db_meta(db_path: Optional[Path] = None) -> Tuple[Path, Tuple[bool, int, int], Dict[str, Set[str]]]:
    """回傳 `(path, file_sig, {table_name: set(columns)})`；預設資料庫每 60 秒才 `stat()` 一次避免 DriveFS 抖動。"""
    is_default = db_path is None
    p = _default_index_db_path() if is_default else Path(db_path)
    key = str(p)
    now = time.monotonic()

    with _ENRICH_CACHE_LOCK:
        cached = _ENRICH_DB_STATE.get(key)
        if cached and is_default and (now - cached["stat_ts"]) < _ENRICH_STAT_TTL_SEC:
            return p, cached["sig"], cached["tables"]

    try:
        if p.exists():
            st = p.stat()
            sig: Tuple[bool, int, int] = (True, int(st.st_size), int(st.st_mtime_ns))
        else:
            sig = (False, 0, 0)
    except OSError:
        sig = (False, 0, 0)

    with _ENRICH_CACHE_LOCK:
        cached = _ENRICH_DB_STATE.get(key)
        if cached and cached["sig"] == sig:
            cached["stat_ts"] = now
            return p, sig, cached["tables"]

    tables_map: Dict[str, Set[str]] = {}
    if sig[0]:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = open_sqlite_ro(p, timeout=15.0, use_ssd_mirror=is_default)
            existing = {
                r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            for tbl in _ENRICH_TABLES:
                if tbl in existing:
                    cols = {str(r[1]) for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                    tables_map[tbl] = cols
        except Exception as exc:
            logger.debug("enrichment table probe skipped (%s): %s", p, exc)
            tables_map = {}
        finally:
            if conn is not None:
                conn.close()

    with _ENRICH_CACHE_LOCK:
        if len(_ENRICH_VALUE_CACHE) > _ENRICH_VALUE_CACHE_MAX or (cached and cached["sig"] != sig):
            # 僅清除該路徑之舊值快取，確保 DB 更新後立即反映
            stale_keys = [k for k in _ENRICH_VALUE_CACHE if len(k) >= 2 and k[1] == key]
            for sk in stale_keys:
                _ENRICH_VALUE_CACHE.pop(sk, None)
        _ENRICH_DB_STATE[key] = {"stat_ts": now, "sig": sig, "tables": tables_map}
    return p, sig, tables_map


def _cache_get(ck: Tuple[Any, ...]) -> Tuple[bool, Any]:
    with _ENRICH_CACHE_LOCK:
        if ck in _ENRICH_VALUE_CACHE:
            return True, _ENRICH_VALUE_CACHE[ck]
    return False, None


def _cache_set(ck: Tuple[Any, ...], val: Any) -> Any:
    with _ENRICH_CACHE_LOCK:
        if len(_ENRICH_VALUE_CACHE) >= _ENRICH_VALUE_CACHE_MAX:
            _ENRICH_VALUE_CACHE.clear()
        _ENRICH_VALUE_CACHE[ck] = val
    return val


def _row_to_refined_insight(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    statute_refs = _safe_json_loads(d.get("statute_refs_json"), [])
    if not statute_refs and isinstance(d.get("statute_refs"), list):
        statute_refs = d["statute_refs"]
    legal_test_elements = _safe_json_loads(d.get("legal_test_elements_json"), [])
    if not legal_test_elements and isinstance(d.get("legal_test_elements"), list):
        legal_test_elements = d["legal_test_elements"]
    out: Dict[str, Any] = {
        "jid": str(d.get("jid") or ""),
        "case_no": str(d.get("case_no") or ""),
        "court": str(d.get("court") or ""),
        "case_date": str(d.get("case_date") or ""),
        "tier": int(d.get("tier") or 0),
        "authority_score": float(d.get("authority_score") or 0.0),
        "statute_refs": statute_refs,
        "core_issue_one_liner": str(d.get("core_issue_one_liner") or ""),
        "stance_cluster_refined": str(d.get("stance_cluster_refined") or ""),
        "legal_test_elements": legal_test_elements,
        "opposing_or_superseded_view": str(d.get("opposing_or_superseded_view") or ""),
        "exam_application_template": str(d.get("exam_application_template") or ""),
        "source_backend": str(d.get("source_backend") or ""),
        "grounded_ok": bool(d.get("grounded_ok")),
    }
    if "norm_key" in d and d["norm_key"]:
        out["norm_key"] = str(d["norm_key"])
    if "issue_ids_json" in d:
        out["issue_ids"] = _safe_json_loads(d.get("issue_ids_json"), [])
    return out


def _row_to_distilled_rubric(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    out: Dict[str, Any] = {
        "rubric_id": str(d.get("rubric_id") or ""),
        "source_id": str(d.get("source_id") or ""),
        "source_file": str(d.get("source_file") or ""),
        "statute_refs": _safe_json_loads(d.get("statute_refs_json"), []),
        "exam_year_subject": str(d.get("exam_year_subject") or ""),
        "question_no": str(d.get("question_no") or ""),
        "issue_spotting_hook": str(d.get("issue_spotting_hook") or ""),
        "majority_and_minority_views": _safe_json_loads(d.get("majority_and_minority_views_json"), {}),
        "key_subsumption_facts": _safe_json_loads(d.get("key_subsumption_facts_json"), []),
        "must_hit_keywords": _safe_json_loads(d.get("must_hit_keywords_json"), []),
        "common_pitfalls": _safe_json_loads(d.get("common_pitfalls_json"), []),
        "source_backend": str(d.get("source_backend") or ""),
        "grounded_ok": bool(d.get("grounded_ok")),
    }
    for opt_k in ("case_no", "subject", "domain", "topic", "precedent_reference"):
        if opt_k in d and d[opt_k]:
            out[opt_k] = str(d[opt_k])
    return out


def _row_to_system_tree(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    req_tree = _safe_json_loads(d.get("requirement_tree_json"), {})
    out: Dict[str, Any] = {
        "statute_key": str(d.get("statute_key") or ""),
        "law_name": str(d.get("law_name") or ""),
        "article_no": str(d.get("article_no") or ""),
        "subject": str(d.get("subject") or ""),
        "frequency_score": float(d.get("frequency_score") or 0.0),
        "signal_breakdown": _safe_json_loads(d.get("signal_breakdown_json"), {}),
        "article_excerpt": str(d.get("article_excerpt") or ""),
        "requirement_tree": req_tree,
        "cross_code_links": list(req_tree.get("cross_code_links") or []) if isinstance(req_tree, dict) else [],
        "evolution_timeline": _safe_json_loads(d.get("evolution_timeline_json"), []),
        "grounded_ok": bool(d.get("grounded_ok")),
        "source_backend": str(d.get("source_backend") or ""),
    }
    if "rank" in d and d["rank"] is not None:
        out["rank"] = int(d["rank"])
    if "official_law_name" in d and d["official_law_name"]:
        out["official_law_name"] = str(d["official_law_name"])
    return out


def get_refined_judgment_insight(
    jid: str = "",
    case_no: str = "",
    *,
    db_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """查詢單一裁判之 Track 1 精煉洞察；表不存在或查無資料時安全回傳 `None`。"""
    j = str(jid or "").strip()
    cno = str(case_no or "").strip()
    if not j and not cno:
        return None
    p, sig, tables_map = _get_enrichment_db_meta(db_path)
    cols = tables_map.get("refined_judgment_insights")
    if not cols:
        return None

    ck = ("refined_one", str(p), sig, j, cno)
    hit, val = _cache_get(ck)
    if hit:
        return val

    order_clause = "ORDER BY tier ASC, authority_score DESC" if {"tier", "authority_score"}.issubset(cols) else ""
    conn = open_sqlite_ro(p, timeout=15.0, use_ssd_mirror=(db_path is None))
    try:
        row = None
        if j and "jid" in cols:
            row = conn.execute(
                f"SELECT * FROM refined_judgment_insights WHERE jid = ? {order_clause} LIMIT 1",
                (j,),
            ).fetchone()
        if row is None and cno and "case_no" in cols:
            row = conn.execute(
                f"SELECT * FROM refined_judgment_insights WHERE case_no = ? {order_clause} LIMIT 1",
                (cno,),
            ).fetchone()
        if row is None and (j or cno) and "norm_key" in cols:
            try:
                from crawler_reference_judgments import normalize_case_key
                nk = normalize_case_key(cno or j)
            except Exception:
                nk = ""
            if nk:
                row = conn.execute(
                    f"SELECT * FROM refined_judgment_insights WHERE norm_key = ? {order_clause} LIMIT 1",
                    (nk,),
                ).fetchone()
        if row is None:
            probe = cno or j
            compact_probe = re.sub(r"\s+", "", probe)
            if len(compact_probe) >= 4:
                like_pat = f"%{probe}%"
                row = conn.execute(
                    f"SELECT * FROM refined_judgment_insights WHERE case_no LIKE ? OR jid LIKE ? {order_clause} LIMIT 1",
                    (like_pat, like_pat),
                ).fetchone()
        res = _row_to_refined_insight(row) if row is not None else None
        return _cache_set(ck, res)
    except Exception as exc:
        logger.debug("get_refined_judgment_insight skipped: %s", exc)
        return None
    finally:
        conn.close()


def get_refined_insights_for_statute(
    law_name: str,
    article_no: str,
    limit: int = 8,
    *,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """查詢指定法條關聯之 Track 1 精煉實務洞察清單（依權威階級與分數排序）。"""
    disp_lw, off_lw, ano, canons = _normalize_statute_keys(law_name, article_no)
    if not canons:
        return []
    lim = max(1, min(int(limit or 8), 50))
    p, sig, tables_map = _get_enrichment_db_meta(db_path)
    cols = tables_map.get("refined_judgment_insights")
    if not cols or "statute_refs_json" not in cols:
        return []

    ck = ("refined_stat", str(p), sig, disp_lw, off_lw, ano, lim)
    hit, val = _cache_get(ck)
    if hit:
        return val

    where_parts = ["statute_refs_json LIKE ?" for _ in canons]
    params: List[Any] = [f'%"{c}"%' for c in canons]
    order_parts = []
    if "tier" in cols:
        order_parts.append("tier ASC")
    if "authority_score" in cols:
        order_parts.append("authority_score DESC")
    if "case_date" in cols:
        order_parts.append("case_date DESC")
    order_sql = ("ORDER BY " + ", ".join(order_parts)) if order_parts else ""
    params.append(lim)

    conn = open_sqlite_ro(p, timeout=15.0, use_ssd_mirror=(db_path is None))
    try:
        rows = conn.execute(
            f"SELECT * FROM refined_judgment_insights WHERE {' OR '.join(where_parts)} {order_sql} LIMIT ?",
            params,
        ).fetchall()
        res = [_row_to_refined_insight(r) for r in rows]
        return _cache_set(ck, res)
    except Exception as exc:
        logger.debug("get_refined_insights_for_statute skipped: %s", exc)
        return []
    finally:
        conn.close()


def get_distilled_rubrics_for_statute(
    law_name: str,
    article_no: str,
    limit: int = 6,
    *,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """查詢指定法條關聯之 Track 3 司律必考給分點與扣分雷區（優先 `native_llm` 精粹）。"""
    disp_lw, off_lw, ano, canons = _normalize_statute_keys(law_name, article_no)
    if not canons:
        return []
    lim = max(1, min(int(limit or 6), 50))
    p, sig, tables_map = _get_enrichment_db_meta(db_path)
    cols = tables_map.get("distilled_exam_rubrics")
    if not cols or "statute_refs_json" not in cols:
        return []

    ck = ("rubrics_stat", str(p), sig, disp_lw, off_lw, ano, lim)
    hit, val = _cache_get(ck)
    if hit:
        return val

    where_parts = ["statute_refs_json LIKE ?" for _ in canons]
    params: List[Any] = [f'%"{c}"%' for c in canons]
    order_sql = (
        "ORDER BY CASE WHEN source_backend = 'native_llm' THEN 0 ELSE 1 END, rubric_id ASC"
        if "source_backend" in cols and "rubric_id" in cols
        else ""
    )
    params.append(lim)

    conn = open_sqlite_ro(p, timeout=15.0, use_ssd_mirror=(db_path is None))
    try:
        rows = conn.execute(
            f"SELECT * FROM distilled_exam_rubrics WHERE {' OR '.join(where_parts)} {order_sql} LIMIT ?",
            params,
        ).fetchall()
        res = [_row_to_distilled_rubric(r) for r in rows]
        return _cache_set(ck, res)
    except Exception as exc:
        logger.debug("get_distilled_rubrics_for_statute skipped: %s", exc)
        return []
    finally:
        conn.close()


def get_statute_system_tree(
    law_name: str,
    article_no: str,
    *,
    db_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """查詢指定法條之 Track 5 請求權體系樹、跨法典連結與實務演變時間軸；無資料時回傳 `None`。"""
    disp_lw, off_lw, ano, canons = _normalize_statute_keys(law_name, article_no)
    if not canons:
        return None
    p, sig, tables_map = _get_enrichment_db_meta(db_path)
    cols = tables_map.get("statute_system_trees")
    if not cols:
        return None

    ck = ("systree_stat", str(p), sig, disp_lw, off_lw, ano)
    hit, val = _cache_get(ck)
    if hit:
        return val

    conn = open_sqlite_ro(p, timeout=15.0, use_ssd_mirror=(db_path is None))
    try:
        row = conn.execute(
            """
            SELECT * FROM statute_system_trees
            WHERE statute_key IN (?, ?) OR (law_name IN (?, ?) AND article_no = ?)
            LIMIT 1
            """,
            (canons[0], canons[-1], disp_lw, off_lw, ano),
        ).fetchone()
        res = _row_to_system_tree(row) if row is not None else None
        return _cache_set(ck, res)
    except Exception as exc:
        logger.debug("get_statute_system_tree skipped: %s", exc)
        return None
    finally:
        conn.close()


def _query_refined_insights_for_statute_conn(
    conn: sqlite3.Connection,
    cols: Set[str],
    canons: List[str],
    lim: int,
) -> List[Dict[str, Any]]:
    if not cols or "statute_refs_json" not in cols or not canons:
        return []
    where_parts = ["statute_refs_json LIKE ?" for _ in canons]
    params: List[Any] = [f'%"{c}"%' for c in canons]
    order_parts = []
    if "tier" in cols:
        order_parts.append("tier ASC")
    if "authority_score" in cols:
        order_parts.append("authority_score DESC")
    if "case_date" in cols:
        order_parts.append("case_date DESC")
    order_sql = ("ORDER BY " + ", ".join(order_parts)) if order_parts else ""
    params.append(lim)
    rows = conn.execute(
        f"SELECT * FROM refined_judgment_insights WHERE {' OR '.join(where_parts)} {order_sql} LIMIT ?",
        params,
    ).fetchall()
    return [_row_to_refined_insight(r) for r in rows]


def _query_distilled_rubrics_for_statute_conn(
    conn: sqlite3.Connection,
    cols: Set[str],
    canons: List[str],
    lim: int,
) -> List[Dict[str, Any]]:
    if not cols or "statute_refs_json" not in cols or not canons:
        return []
    where_parts = ["statute_refs_json LIKE ?" for _ in canons]
    params: List[Any] = [f'%"{c}"%' for c in canons]
    order_sql = (
        "ORDER BY CASE WHEN source_backend = 'native_llm' THEN 0 ELSE 1 END, rubric_id ASC"
        if "source_backend" in cols and "rubric_id" in cols
        else ""
    )
    params.append(lim)
    rows = conn.execute(
        f"SELECT * FROM distilled_exam_rubrics WHERE {' OR '.join(where_parts)} {order_sql} LIMIT ?",
        params,
    ).fetchall()
    return [_row_to_distilled_rubric(r) for r in rows]


def _query_system_tree_conn(
    conn: sqlite3.Connection,
    cols: Set[str],
    canons: List[str],
    disp_lw: str,
    off_lw: str,
    ano: str,
) -> Optional[Dict[str, Any]]:
    if not cols or not canons:
        return None
    row = conn.execute(
        """
        SELECT * FROM statute_system_trees
        WHERE statute_key IN (?, ?) OR (law_name IN (?, ?) AND article_no = ?)
        LIMIT 1
        """,
        (canons[0], canons[-1], disp_lw, off_lw, ano),
    ).fetchone()
    return _row_to_system_tree(row) if row is not None else None


def _batch_attach_refined_insights_conn(
    issues: List[Dict[str, Any]],
    *,
    conn: Optional[sqlite3.Connection],
    p: Path,
    sig: Tuple[bool, int, int],
    cols: Set[str],
) -> None:
    """在單一已開啟的唯讀連線內批次查詢並附掛各立場代表判決之精煉洞察，消除 N+1 連線開關。"""
    if not issues or not cols:
        return

    targets: List[Tuple[Dict[str, Any], str, str]] = []
    missing_jids: Set[str] = set()
    missing_cnos: Set[str] = set()
    resolved_map: Dict[Tuple[str, str], Optional[Dict[str, Any]]] = {}

    for iss in issues:
        for sg in iss.get("stance_groups") or []:
            for rep_key in ("reference_rep", "earliest_rep", "latest_rep"):
                rp = sg.get(rep_key)
                if not isinstance(rp, dict):
                    continue
                cid = str(rp.get("case_id") or rp.get("case_no") or "").strip()
                jid = str(rp.get("jid") or "").strip()
                if not cid and not jid:
                    continue
                pair = (jid, cid)
                targets.append((rp, jid, cid))
                ck = ("refined_one", str(p), sig, jid, cid)
                hit, val = _cache_get(ck)
                if hit:
                    resolved_map[pair] = val
                else:
                    if jid:
                        missing_jids.add(jid)
                    if cid:
                        missing_cnos.add(cid)

    if not targets:
        return

    if (missing_jids or missing_cnos) and conn is not None:
        order_clause = "ORDER BY tier ASC, authority_score DESC" if {"tier", "authority_score"}.issubset(cols) else ""
        by_jid: Dict[str, Dict[str, Any]] = {}
        by_cno: Dict[str, Dict[str, Any]] = {}
        by_nk: Dict[str, Dict[str, Any]] = {}

        if missing_jids and "jid" in cols:
            jid_list = list(missing_jids)
            for i in range(0, len(jid_list), 200):
                chunk = jid_list[i:i + 200]
                ph = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT * FROM refined_judgment_insights WHERE jid IN ({ph}) {order_clause}",
                    chunk,
                ).fetchall()
                for r in rows:
                    item = _row_to_refined_insight(r)
                    if item["jid"] and item["jid"] not in by_jid:
                        by_jid[item["jid"]] = item
                    if item["case_no"] and item["case_no"] not in by_cno:
                        by_cno[item["case_no"]] = item
                    if item.get("norm_key") and item["norm_key"] not in by_nk:
                        by_nk[item["norm_key"]] = item

        rem_cnos = [c for c in missing_cnos if c not in by_cno]
        if rem_cnos and "case_no" in cols:
            for i in range(0, len(rem_cnos), 200):
                chunk = rem_cnos[i:i + 200]
                ph = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT * FROM refined_judgment_insights WHERE case_no IN ({ph}) {order_clause}",
                    chunk,
                ).fetchall()
                for r in rows:
                    item = _row_to_refined_insight(r)
                    if item["case_no"] and item["case_no"] not in by_cno:
                        by_cno[item["case_no"]] = item
                    if item["jid"] and item["jid"] not in by_jid:
                        by_jid[item["jid"]] = item
                    if item.get("norm_key") and item["norm_key"] not in by_nk:
                        by_nk[item["norm_key"]] = item

        # Optional norm_key lookup only for still-unmatched entries
        if "norm_key" in cols:
            unmatched_pairs = [
                (jid, cid) for (_rp, jid, cid) in targets
                if (jid, cid) not in resolved_map and (jid not in by_jid) and (cid not in by_cno)
            ]
            if unmatched_pairs:
                try:
                    from crawler_reference_judgments import normalize_case_key
                    nk_set = {normalize_case_key(c or j) for (j, c) in unmatched_pairs}
                    nk_list = [nk for nk in nk_set if nk and nk not in by_nk]
                    for i in range(0, len(nk_list), 200):
                        chunk = nk_list[i:i + 200]
                        ph = ",".join("?" for _ in chunk)
                        rows = conn.execute(
                            f"SELECT * FROM refined_judgment_insights WHERE norm_key IN ({ph}) {order_clause}",
                            chunk,
                        ).fetchall()
                        for r in rows:
                            item = _row_to_refined_insight(r)
                            if item.get("norm_key") and item["norm_key"] not in by_nk:
                                by_nk[item["norm_key"]] = item
                except Exception:
                    pass

        nk_fn = None
        if "norm_key" in cols:
            try:
                from crawler_reference_judgments import normalize_case_key as _nk_fn
                nk_fn = _nk_fn
            except Exception:
                nk_fn = None

        for _rp, jid, cid in targets:
            pair = (jid, cid)
            if pair in resolved_map:
                continue
            found = by_jid.get(jid) if jid else None
            if found is None and cid:
                found = by_cno.get(cid)
            if found is None and nk_fn is not None:
                nk = nk_fn(cid or jid)
                if nk:
                    found = by_nk.get(nk)
            resolved_map[pair] = found
            _cache_set(("refined_one", str(p), sig, jid, cid), found)

    for rp, jid, cid in targets:
        ins = resolved_map.get((jid, cid))
        if ins:
            rp["refined_insight"] = ins


def _load_enrichment_bundle_single_conn(
    law_name: str,
    article_no: str,
    *,
    refined_limit: int = 8,
    rubrics_limit: int = 6,
    issues_to_attach: Optional[List[Dict[str, Any]]] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """以單一 SSD 唯讀連線批次載入 Track 1/3/5 三表資料並附掛代表判決洞察（含 60s stat TTL 快取）。"""
    disp_lw, off_lw, ano, canons = _normalize_statute_keys(law_name, article_no)
    empty: Dict[str, Any] = {
        "refined_insights": [],
        "distilled_rubrics": [],
        "system_tree": None,
    }
    if not canons:
        return empty
    r_lim = max(1, min(int(refined_limit or 8), 50))
    rb_lim = max(1, min(int(rubrics_limit or 6), 50))
    p, sig, tables_map = _get_enrichment_db_meta(db_path)
    if not tables_map:
        return empty

    ri_cols = tables_map.get("refined_judgment_insights") or set()
    rb_cols = tables_map.get("distilled_exam_rubrics") or set()
    st_cols = tables_map.get("statute_system_trees") or set()

    ck_ri = ("refined_stat", str(p), sig, disp_lw, off_lw, ano, r_lim)
    ck_rb = ("rubrics_stat", str(p), sig, disp_lw, off_lw, ano, rb_lim)
    ck_st = ("systree_stat", str(p), sig, disp_lw, off_lw, ano)

    hit_ri, val_ri = _cache_get(ck_ri) if ri_cols else (True, [])
    hit_rb, val_rb = _cache_get(ck_rb) if rb_cols else (True, [])
    hit_st, val_st = _cache_get(ck_st) if st_cols else (True, None)

    need_conn = (not hit_ri) or (not hit_rb) or (not hit_st) or bool(issues_to_attach and ri_cols)
    if not need_conn:
        return {
            "refined_insights": val_ri,
            "distilled_rubrics": val_rb,
            "system_tree": val_st,
        }

    conn: Optional[sqlite3.Connection] = None
    try:
        conn = open_sqlite_ro(p, timeout=15.0, use_ssd_mirror=(db_path is None))
        if not hit_ri:
            try:
                val_ri = _query_refined_insights_for_statute_conn(conn, ri_cols, canons, r_lim)
                _cache_set(ck_ri, val_ri)
            except Exception as exc:
                logger.debug("batched refined_insights skipped: %s", exc)
                val_ri = []
        if not hit_rb:
            try:
                val_rb = _query_distilled_rubrics_for_statute_conn(conn, rb_cols, canons, rb_lim)
                _cache_set(ck_rb, val_rb)
            except Exception as exc:
                logger.debug("batched distilled_rubrics skipped: %s", exc)
                val_rb = []
        if not hit_st:
            try:
                val_st = _query_system_tree_conn(conn, st_cols, canons, disp_lw, off_lw, ano)
                _cache_set(ck_st, val_st)
            except Exception as exc:
                logger.debug("batched system_tree skipped: %s", exc)
                val_st = None
        if issues_to_attach and ri_cols:
            try:
                _batch_attach_refined_insights_conn(
                    issues_to_attach,
                    conn=conn,
                    p=p,
                    sig=sig,
                    cols=ri_cols,
                )
            except Exception as exc:
                logger.debug("batched attach refined insights skipped: %s", exc)
    except Exception as exc:
        logger.debug("enrichment single-conn load skipped: %s", exc)
    finally:
        if conn is not None:
            conn.close()

    return {
        "refined_insights": val_ri if val_ri is not None else [],
        "distilled_rubrics": val_rb if val_rb is not None else [],
        "system_tree": val_st,
    }


def get_statute_enrichment_bundle(
    law_name: str,
    article_no: str,
    *,
    refined_limit: int = 8,
    rubrics_limit: int = 6,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """單一 SSD 唯讀連線一次讀取 Track 1 / Track 3 / Track 5 三表精煉資料（含 60s stat TTL 快取）。"""
    return _load_enrichment_bundle_single_conn(
        law_name,
        article_no,
        refined_limit=refined_limit,
        rubrics_limit=rubrics_limit,
        db_path=db_path,
    )


def _attach_refined_insights_to_issues(issues: List[Dict[str, Any]]) -> None:
    """僅於 `refined_judgment_insights` 存在時，於單一唯讀連線批次附掛精煉洞察。"""
    p, sig, tables_map = _get_enrichment_db_meta(None)
    ri_cols = tables_map.get("refined_judgment_insights")
    if not ri_cols or not issues:
        return
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = open_sqlite_ro(p, timeout=15.0, use_ssd_mirror=True)
        _batch_attach_refined_insights_conn(issues, conn=conn, p=p, sig=sig, cols=ri_cols)
    finally:
        if conn is not None:
            conn.close()


class StatuteDetailBundle(TypedDict, total=False):
    law_name: str
    article_no: str
    canonical_statute: str
    article_text: str
    issues: List[Dict[str, Any]]
    user_notes: List[Dict[str, Any]]
    notes_total_count: int
    exam_links: List[Dict[str, Any]]
    scoring_standards: List[Dict[str, Any]]
    weak_info: Optional[Dict[str, Any]]
    total_judgments: int
    evolution_timeline: Dict[str, Any]
    is_valid_statute: bool
    refined_insights: List[Dict[str, Any]]
    distilled_rubrics: List[Dict[str, Any]]
    system_tree: Optional[Dict[str, Any]]


class SearchBundle(TypedDict):
    query: str
    issues: List[Dict[str, Any]]
    judgments: List[Dict[str, Any]]


class CaseAnalysisBundle(TypedDict, total=False):
    latency_ms: float
    fact_graph: Dict[str, Any]
    issues: List[Dict[str, Any]]
    statutes: List[str]
    verified_statutes: List[str]
    citation_groundedness: float
    precedents: List[str]
    claim_order: List[str]
    claim_tree: Dict[str, Any]
    sentence_evidence: List[Dict[str, Any]]
    llm_checklist_prompt: str
    statute_bundles: Dict[str, StatuteDetailBundle]


def get_statute_detail_bundle(
    law_name: str,
    article_no: str,
    *,
    max_issues: int = 12,
    per_issue_limit: int = 100,
    include_evolution: bool = True,
    only_with_notes: bool = False,
    only_reference_worthy: bool = False,
    search_kw: str = "",
) -> StatuteDetailBundle:
    """全棧單一法條詳情查詢契約（含條文全文、正規爭點、獨立個人筆記、三代表與演變譜系）。"""
    disp_lw = normalize_canonical_law(law_name, for_display=True)
    ano = normalize_article_no(article_no)
    canon = f"{disp_lw}第{ano}條"
    reg = get_statute_registry()
    is_valid = reg.is_valid_statute(disp_lw, ano)

    article_text = ""
    if is_valid:
        article_text = reg.get_article_text(disp_lw, ano)
        if not article_text:
            try:
                from six_codes_engine import get_article_content
                article_text = get_article_content(disp_lw, ano) or ""
            except Exception as exc:
                logger.debug("six_codes get_article_content skipped: %s", exc)

    fused = get_statute_fused_issues_and_reps(
        disp_lw,
        ano,
        only_with_notes=only_with_notes,
        only_reference_worthy=only_reference_worthy,
        search_kw=search_kw,
        extra_limit=20,
        max_issues=max_issues,
        per_issue_limit=per_issue_limit,
    )
    issues_list = fused.get("issues", [])
    enrich_bundle = _load_enrichment_bundle_single_conn(
        disp_lw,
        ano,
        refined_limit=8,
        rubrics_limit=6,
        issues_to_attach=issues_list,
    )

    bundle: StatuteDetailBundle = {
        "law_name": disp_lw,
        "article_no": ano,
        "canonical_statute": canon,
        "article_text": article_text,
        "issues": issues_list,
        "user_notes": fused.get("user_notes", []),
        "notes_total_count": int(fused.get("notes_total_count") or len(fused.get("user_notes") or [])),
        "exam_links": fused.get("exam_links", []),
        "scoring_standards": fused.get("scoring_standards", []),
        "weak_info": fused.get("weak_info"),
        "total_judgments": int(fused.get("total_judgments") or 0),
        "is_valid_statute": is_valid,
        "refined_insights": enrich_bundle.get("refined_insights") or [],
        "distilled_rubrics": enrich_bundle.get("distilled_rubrics") or [],
        "system_tree": enrich_bundle.get("system_tree"),
    }
    if include_evolution:
        try:
            bundle["evolution_timeline"] = get_statute_evolution_report(disp_lw, ano)
        except Exception as exc:
            logger.debug("evolution timeline skipped: %s", exc)
    return bundle


def analyze_case_bundle(
    facts_text: str,
    *,
    top_k: int = 10,
    subject_filter: str = "",
    attach_statute_bundles: bool = False,
    max_bundles: int = 4,
) -> CaseAnalysisBundle:
    """全棧單一案例事實剖析查詢契約。"""
    engine = get_fact_issue_engine()
    res: CaseAnalysisBundle = engine.analyze_case(facts_text, top_k=top_k, subject_filter=subject_filter)  # type: ignore[assignment]
    if attach_statute_bundles:
        statute_bundles: Dict[str, StatuteDetailBundle] = {}
        cand_stats: List[str] = list(res.get("statutes") or [])
        for iss in (res.get("issues") or [])[:6]:
            for st in iss.get("statutes") or []:
                if st not in cand_stats:
                    cand_stats.append(st)
        for st in cand_stats[:max_bundles]:
            grounded = extract_grounded_statutes(st, limit=1, for_display=True)
            st_str = grounded[0] if grounded else st
            if "第" in st_str and st_str.endswith("條"):
                lw, rest = st_str.split("第", 1)
                ano = rest[:-1]
                statute_bundles[st_str] = get_statute_detail_bundle(lw, ano, max_issues=5, per_issue_limit=40)
        res["statute_bundles"] = statute_bundles
    return res


def search_issues_and_judgments_bundle(
    query: str,
    *,
    statute_filter: str = "",
    subject_filter: str = "",
    only_with_notes: bool = False,
    only_reference_worthy: bool = False,
    limit: int = 25,
) -> SearchBundle:
    res = search_fused_issues_and_judgments(
        query,
        statute_filter=statute_filter,
        subject_filter=subject_filter,
        only_with_notes=only_with_notes,
        only_reference_worthy=only_reference_worthy,
        limit=limit,
    )
    return {
        "query": query,
        "issues": res.get("issues", []),
        "judgments": res.get("judgments", []),
    }


def mutate_case_bundle(facts_text: str, *, mutation_id: Optional[str] = None) -> Dict[str, Any]:
    muts = get_fact_issue_engine().mutate_case_facts(facts_text, mutation_id=mutation_id)
    return {"mutations": muts, "primary": (muts[0] if muts else {})}


def get_mastery_due_bundle(*, limit: int = 12) -> Dict[str, Any]:
    return {"due_issues": get_due_weak_issues(limit=limit)}


def record_mastery_bundle(
    *,
    issue_id: str,
    subject: str = "綜合",
    title: str = "",
    quality: int = 3,
) -> Dict[str, Any]:
    from crawler_reference_judgments import get_statute_issue_db_path
    return record_issue_mastery(
        get_statute_issue_db_path(),
        issue_id=issue_id,
        subject=subject,
        title=title,
        quality=quality,
    )
