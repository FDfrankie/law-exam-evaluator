# -*- coding: utf-8 -*-
"""
legal_kg_builder.py
===================
建置台灣六法「準用／依第X條」與裁判共現雙向法學知識圖譜 (`data/legal_kg.db`)，
與 `data/statute_issue_index.db` 及 `fact_issue_engine.py` 四層混合引擎全面接通。
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import DATA_DIR, NATIONAL_LAWS_DIR
from crawler_reference_judgments import (
    cn_or_arabic_to_int,
    extract_related_statutes,
    get_statute_issue_db_path,
    normalize_article_no,
    normalize_law_name,
)

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent

_JUNYONG_RE = re.compile(
    r"(?:準用|適用|依|參照)\s*(?:(本法|同法|民法|刑法|民事訴訟法|刑事訴訟法|行政程序法|行政訴訟法|公司法|證券交易法|強制執行法|票據法|保險法))?"
    r"\s*第\s*([0-9一二三四五六七八九十百千〇零]+)\s*條(?:\s*之\s*([0-9一二三四五六七八九十]+))?"
)


def get_legal_kg_db_path() -> Path:
    cand = Path(DATA_DIR) / "legal_kg.db"
    if not cand.parent.exists():
        cand = BASE_DIR / "data" / "legal_kg.db"
    cand.parent.mkdir(parents=True, exist_ok=True)
    return cand


def _open_kg_db(db_path: Optional[Path] = None, *, readonly: bool = False) -> sqlite3.Connection:
    p = Path(db_path) if db_path else get_legal_kg_db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 60000;")
    if not readonly:
        s = str(p).replace("\\", "/")
        is_cloud = any(k in s for k in ("我的雲端硬碟", "Google Drive", "GoogleDrive", "DriveFS", "OneDrive"))
        conn.execute("PRAGMA journal_mode = TRUNCATE;" if is_cloud else "PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def init_legal_kg_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS kg_edges (
            src TEXT NOT NULL,
            dst TEXT NOT NULL,
            relation TEXT NOT NULL,
            weight REAL DEFAULT 1.0,
            evidence_count INTEGER DEFAULT 1,
            sample_source TEXT DEFAULT '',
            PRIMARY KEY (src, dst, relation)
        );
        CREATE INDEX IF NOT EXISTS idx_kg_src ON kg_edges(src, weight DESC);
        CREATE INDEX IF NOT EXISTS idx_kg_dst ON kg_edges(dst, weight DESC);
        """
    )
    conn.commit()


def _find_chlaw_path() -> Optional[Path]:
    for cand in (
        Path(NATIONAL_LAWS_DIR) / "ChLaw.json",
        Path(DATA_DIR) / "national_laws" / "ChLaw.json",
        BASE_DIR / "data" / "national_laws" / "ChLaw.json",
    ):
        if cand.exists():
            return cand
    return None


def build_legal_kg(
    *,
    kg_db_path: Optional[Path] = None,
    issue_db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """從 ChLaw.json「準用／依第X條」與 `statute_issue_index.db` 裁判共現統計建置雙向知識圖譜。"""
    edges: Dict[Tuple[str, str, str], List[Any]] = {}

    def _add_edge(src: str, dst: str, rel: str, w: float, src_note: str = "") -> None:
        if not src or not dst or src == dst:
            return
        k = (src, dst, rel)
        if k in edges:
            edges[k][0] += w
            edges[k][1] += 1
            if not edges[k][2] and src_note:
                edges[k][2] = src_note
        else:
            edges[k] = [float(w), 1, src_note[:120]]

    # 1. 解析 ChLaw.json 六法內部/跨法「準用 / 依第X條」
    statute_ref_edges = 0
    chlaw_p = _find_chlaw_path()
    if chlaw_p:
        try:
            raw = json.loads(chlaw_p.read_text(encoding="utf-8-sig"))
            laws = raw.get("Laws") or raw.get("laws") or (raw if isinstance(raw, list) else [])
            for law_obj in laws:
                lname = normalize_law_name(str(law_obj.get("LawName") or ""))
                if not lname:
                    continue
                for art in law_obj.get("LawArticles") or []:
                    ano_raw = str(art.get("ArticleNo") or "")
                    m_no = re.search(r"第\s*(\d+)(?:\s*-\s*(\d+))?\s*條", ano_raw)
                    if not m_no:
                        continue
                    ano = f"{m_no.group(1)}-{m_no.group(2)}" if m_no.group(2) else m_no.group(1)
                    src_canon = f"{lname}第{ano}條"
                    content = str(art.get("ArticleContent") or "")
                    if not content:
                        continue
                    for jm in _JUNYONG_RE.finditer(content):
                        target_law_raw = jm.group(1)
                        target_law = lname if target_law_raw in (None, "", "本法", "同法") else normalize_law_name(target_law_raw)
                        target_art = normalize_article_no(jm.group(2), jm.group(3))
                        if not target_art:
                            continue
                        dst_canon = f"{target_law}第{target_art}條"
                        rel_name = "MUTATIS_MUTANDIS" if "準用" in jm.group(0) else "REFER_TO"
                        _add_edge(src_canon, dst_canon, rel_name, 3.0, f"{src_canon}->{dst_canon}")
                        _add_edge(dst_canon, src_canon, f"REV_{rel_name}", 2.2, f"{src_canon}->{dst_canon}")
                        statute_ref_edges += 1
        except Exception as exc:
            logger.warning("ChLaw KG parse failed: %s", exc)

    # 2. 從 statute_issue_index.db 建立法條共現與爭點雙向連結
    co_cite_edges = 0
    iss_links = 0
    idb = Path(issue_db_path) if issue_db_path else get_statute_issue_db_path()
    if idb.exists():
        ic = sqlite3.connect(str(idb), timeout=30.0)
        try:
            tbls = {r[0] for r in ic.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "statute_issues_map" in tbls:
                for canon, iid, rel_w in ic.execute("SELECT canonical_statute, issue_id, relevance FROM statute_issues_map").fetchall():
                    w = min(4.0, float(rel_w or 1.0))
                    _add_edge(str(canon), f"issue:{iid}", "STATUTE_TO_ISSUE", w, str(iid))
                    _add_edge(f"issue:{iid}", str(canon), "ISSUE_TO_STATUTE", w, str(canon))
                    iss_links += 1

            # 同一份具參考價值裁判／高權威判決所引法條共現統計
            if "reference_judgments" in tbls:
                for cno, stats_json in ic.execute("SELECT case_no, related_statutes FROM reference_judgments").fetchall():
                    try:
                        st_list = [s for s in json.loads(stats_json or "[]") if isinstance(s, str)]
                    except Exception:
                        st_list = []
                    st_list = list(dict.fromkeys(st_list))[:8]
                    for i in range(len(st_list)):
                        for j in range(i + 1, len(st_list)):
                            _add_edge(st_list[i], st_list[j], "CO_CITED", 1.8, str(cno))
                            _add_edge(st_list[j], st_list[i], "CO_CITED", 1.8, str(cno))
                            co_cite_edges += 1

            if "judgment_issue_labels" in tbls:
                by_case: Dict[str, List[str]] = defaultdict(list)
                for nk, st in ic.execute(
                    "SELECT norm_key, canonical_statute FROM judgment_issue_labels WHERE authority_score >= 60 LIMIT 80000"
                ).fetchall():
                    if st and st != "綜合爭點":
                        by_case[str(nk)].append(str(st))
                for nk, st_list in by_case.items():
                    uniq = list(dict.fromkeys(st_list))[:6]
                    for i in range(len(uniq)):
                        for j in range(i + 1, len(uniq)):
                            _add_edge(uniq[i], uniq[j], "CO_CITED", 1.0, nk)
                            _add_edge(uniq[j], uniq[i], "CO_CITED", 1.0, nk)
                            co_cite_edges += 1
        finally:
            ic.close()

    kconn = _open_kg_db(kg_db_path)
    try:
        init_legal_kg_schema(kconn)
        kconn.execute("DELETE FROM kg_edges")
        kconn.executemany(
            "INSERT INTO kg_edges (src, dst, relation, weight, evidence_count, sample_source) VALUES (?, ?, ?, ?, ?, ?)",
            [(s, d, r, round(v[0], 3), int(v[1]), v[2]) for (s, d, r), v in edges.items()],
        )
        kconn.commit()
    finally:
        kconn.close()

    return {
        "total_edges": len(edges),
        "statute_crossref_hits": statute_ref_edges,
        "co_citation_hits": co_cite_edges,
        "issue_statute_links": iss_links,
        "db_path": str(kg_db_path or get_legal_kg_db_path()),
    }


def get_kg_neighbors(
    node: str,
    *,
    kg_db_path: Optional[Path] = None,
    limit: int = 12,
) -> List[Dict[str, Any]]:
    """查詢圖譜節點（如 `民法第184條` 或 `issue:civil_184`）的雙向高權重鄰接點。"""
    p = Path(kg_db_path) if kg_db_path else get_legal_kg_db_path()
    if not p.exists() or not node:
        return []
    conn = _open_kg_db(p, readonly=True)
    try:
        rows = conn.execute(
            "SELECT dst, relation, weight, evidence_count, sample_source FROM kg_edges WHERE src = ? ORDER BY weight DESC LIMIT ?",
            (str(node).strip(), int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception as _exc:
            logger.debug("stdout reconfigure skipped: %s", _exc)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description="建置雙向法學知識圖譜 data/legal_kg.db")
    parser.add_argument("--build", action="store_true", help="重新建置 legal_kg.db")
    args = parser.parse_args()
    res = build_legal_kg()
    print(json.dumps(res, ensure_ascii=False, indent=2))
