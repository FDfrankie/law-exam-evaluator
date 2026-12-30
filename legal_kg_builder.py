# -*- coding: utf-8 -*-
"""
legal_kg_builder.py
===================
建置台灣六法「準用／依第X條」、裁判共現、歷屆真題與個人筆記四維異質知識圖譜 (`data/legal_kg.db`)，
並提供「司律考點盲區熱力雷達」（Exam Heat × Practice Volatility × Note Coverage Gap）。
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
    if readonly and p.exists():
        conn = sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True, timeout=30.0)
    else:
        conn = sqlite3.connect(str(p), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 60000;")
    if not readonly:
        s = str(p).replace("\\", "/")
        is_cloud = any(k in s for k in ("我的雲端硬碟", "Google Drive", "GoogleDrive", "DriveFS", "OneDrive"))
        conn.execute("PRAGMA journal_mode = DELETE;" if is_cloud else "PRAGMA journal_mode = WAL;")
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

        CREATE TABLE IF NOT EXISTS kg_nodes (
            node_id TEXT PRIMARY KEY,
            node_type TEXT NOT NULL,
            label TEXT DEFAULT '',
            subject TEXT DEFAULT '',
            exam_heat REAL DEFAULT 0.0,
            practice_volatility REAL DEFAULT 0.0,
            note_coverage_gap REAL DEFAULT 1.0,
            blind_spot_score REAL DEFAULT 0.0,
            meta_json TEXT DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS idx_kgn_type ON kg_nodes(node_type);
        CREATE INDEX IF NOT EXISTS idx_kgn_blind ON kg_nodes(blind_spot_score DESC);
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


def _collect_exam_heat_by_statute() -> Dict[str, int]:
    """統計歷屆司律真題庫 (`GOLD_BAR_CASES` + `raw_exams`) 內各法條出現頻率。"""
    counts: Dict[str, int] = defaultdict(int)
    try:
        from benchmarks.tw_bar_issue_bench import GOLD_BAR_CASES
        for c in GOLD_BAR_CASES:
            for st in c.get("expected_statutes") or []:
                norm = extract_related_statutes(str(st), limit=1)
                if norm:
                    counts[norm[0]] += 2
    except Exception as exc:
        logger.debug("exam heat from gold bench skipped: %s", exc)

    for cand_dir in (Path(DATA_DIR) / "raw_exams", BASE_DIR / "data" / "raw_exams", BASE_DIR.parent / "raw_exams"):
        if not cand_dir.exists():
            continue
        for jp in list(cand_dir.glob("*.json"))[:30]:
            try:
                if jp.stat().st_size > 4 * 1024 * 1024:
                    continue
                txt = jp.read_text(encoding="utf-8", errors="ignore")
                for st in extract_related_statutes(txt[:200000], limit=300):
                    counts[st] += 1
            except Exception as exc:
                logger.debug("exam heat scan skipped %s: %s", jp.name, exc)
    return counts


def build_legal_kg(
    *,
    kg_db_path: Optional[Path] = None,
    issue_db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    建置四維異質法律知識圖譜 (`Statute ↔ Issue ↔ Precedent/RefJudgment ↔ PastExam/UserNote`)，
    並計算每個法條的 `Exam Heat × Practice Volatility × Note Coverage Gap` 盲區熱力分數。
    """
    edges: Dict[Tuple[str, str, str], List[Any]] = {}
    nodes: Dict[str, Dict[str, Any]] = {}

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

    def _touch_node(nid: str, ntype: str, label: str = "", subject: str = "") -> Dict[str, Any]:
        nd = nodes.get(nid)
        if nd is None:
            nd = {
                "node_id": nid,
                "node_type": ntype,
                "label": label or nid,
                "subject": subject,
                "exam_heat": 0.0,
                "practice_volatility": 0.0,
                "note_coverage_gap": 1.0,
                "blind_spot_score": 0.0,
                "note_count": 0,
                "ref_count": 0,
                "issue_count": 0,
            }
            nodes[nid] = nd
        return nd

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
                        from engines.statute_registry import get_statute_registry as _get_sreg
                        _sreg = _get_sreg()
                        src_valid = _sreg.resolve_and_validate_canonical(src_canon, for_display=True)
                        dst_valid = _sreg.resolve_and_validate_canonical(f"{target_law}第{target_art}條", for_display=True)
                        if not src_valid or not dst_valid:
                            continue
                        rel_name = "MUTATIS_MUTANDIS" if "準用" in jm.group(0) else "REFER_TO"
                        _touch_node(src_valid, "statute", src_valid, lname)
                        _touch_node(dst_valid, "statute", dst_valid, target_law)
                        _add_edge(src_valid, dst_valid, rel_name, 3.0, f"{src_valid}->{dst_valid}")
                        _add_edge(dst_valid, src_valid, f"REV_{rel_name}", 2.2, f"{src_valid}->{dst_valid}")
                        statute_ref_edges += 1
        except Exception as exc:
            logger.warning("ChLaw KG parse failed: %s", exc)

    # 2. 從 statute_issue_index.db 建立法條共現、爭點、具參考價值裁判與筆記四層連結
    co_cite_edges = 0
    iss_links = 0
    ref_links = 0
    note_links = 0
    idb = Path(issue_db_path) if issue_db_path else get_statute_issue_db_path()
    if idb.exists():
        ic = sqlite3.connect(str(idb), timeout=30.0)
        try:
            tbls = {r[0] for r in ic.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            issue_meta_map: Dict[str, Tuple[str, str, int]] = {}
            if "issues_catalog" in tbls:
                for iid, title, subj, note_src in ic.execute(
                    "SELECT issue_id, title, subject, note_source FROM issues_catalog"
                ).fetchall():
                    has_note = 1 if (note_src and str(note_src).strip()) else 0
                    issue_meta_map[str(iid)] = (str(title or iid), str(subj or ""), has_note)
                    _touch_node(f"issue:{iid}", "issue", str(title or iid), str(subj or ""))

            if "statute_issues_map" in tbls:
                for canon, iid, rel_w in ic.execute("SELECT canonical_statute, issue_id, relevance FROM statute_issues_map").fetchall():
                    cs, is_id = str(canon), str(iid)
                    w = min(4.0, float(rel_w or 1.0))
                    st_nd = _touch_node(cs, "statute", cs)
                    st_nd["issue_count"] += 1
                    im = issue_meta_map.get(is_id)
                    if im and im[2]:
                        st_nd["note_count"] += 1
                        _add_edge(cs, f"note:{is_id}", "NOTE_COVERS_STATUTE", 1.5, im[0][:60])
                        note_links += 1
                    _add_edge(cs, f"issue:{is_id}", "STATUTE_TO_ISSUE", w, is_id)
                    _add_edge(f"issue:{is_id}", cs, "ISSUE_TO_STATUTE", w, cs)
                    iss_links += 1

            # 具參考價值裁判：計算近期實務變動度（2020 年以後／大法庭／憲判加權）
            if "reference_judgments" in tbls:
                for cno, cdate, atier, stats_json in ic.execute(
                    "SELECT case_no, case_date, authority_tier, related_statutes FROM reference_judgments"
                ).fetchall():
                    try:
                        st_list = [s for s in json.loads(stats_json or "[]") if isinstance(s, str)]
                    except Exception:
                        st_list = []
                    st_list = list(dict.fromkeys(st_list))[:8]
                    yr_ok = 1.0
                    m_yr = re.match(r"(\d{4})", str(cdate or ""))
                    if m_yr and int(m_yr.group(1)) >= 2020:
                        yr_ok = 1.8
                    elif int(atier or 0) >= 95:
                        yr_ok = 2.0
                    if st_list:
                        _touch_node(f"jud:{cno}", "judgment", str(cno))
                    for st_s in st_list:
                        if st_s.endswith("第0條"):
                            continue
                        nd = _touch_node(st_s, "statute", st_s)
                        nd["ref_count"] += 1
                        nd["practice_volatility"] += yr_ok
                        _add_edge(st_s, f"jud:{cno}", "STATUTE_TO_REF_JUDGMENT", float(yr_ok), str(cno))
                        ref_links += 1
                    for i in range(len(st_list)):
                        for j in range(i + 1, len(st_list)):
                            _add_edge(st_list[i], st_list[j], "CO_CITED", 1.8, str(cno))
                            _add_edge(st_list[j], st_list[i], "CO_CITED", 1.8, str(cno))
                            co_cite_edges += 1

            if "judgment_issue_labels" in tbls:
                by_case: Dict[str, List[str]] = defaultdict(list)
                # 直接沿 idx_jil_ref_auth 順序讀取，零全表外排序（先全取官方具參考價值，再補高權威判決）
                has_idx = bool(ic.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_jil_ref_auth'").fetchone())
                if has_idx:
                    q_ref = (
                        "SELECT norm_key, canonical_statute FROM judgment_issue_labels INDEXED BY idx_jil_ref_auth "
                        "WHERE is_reference_worthy = 1 LIMIT 40000"
                    )
                    q_hi = (
                        "SELECT norm_key, canonical_statute FROM judgment_issue_labels INDEXED BY idx_jil_ref_auth "
                        "WHERE is_reference_worthy = 0 AND authority_score >= 60 LIMIT 40000"
                    )
                    rows_lbl = ic.execute(q_ref).fetchall() + ic.execute(q_hi).fetchall()
                else:
                    rows_lbl = ic.execute(
                        "SELECT norm_key, canonical_statute FROM judgment_issue_labels "
                        "WHERE authority_score >= 60 ORDER BY is_reference_worthy DESC, authority_score DESC, final_rank_score DESC LIMIT 80000"
                    ).fetchall()
                for nk, st in rows_lbl:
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

    # 3. 疊加歷屆考點熱度（Exam Heat）並計算司律考點盲區熱力分數
    exam_heat_map = _collect_exam_heat_by_statute()
    for st_s, freq in exam_heat_map.items():
        nd = _touch_node(st_s, "statute", st_s)
        nd["exam_heat"] = float(freq)
        _add_edge(f"exam:{st_s}", st_s, "EXAM_TESTS_STATUTE", float(min(10, freq)), "past_exams")

    for nd in nodes.values():
        if nd["node_type"] != "statute":
            continue
        heat = float(nd["exam_heat"])
        vol = round(min(5.0, float(nd["practice_volatility"]) / 5.0), 3)
        gap = 1.0 if nd["note_count"] == 0 else (0.5 if nd["note_count"] == 1 else 0.15)
        nd["practice_volatility"] = vol
        nd["note_coverage_gap"] = gap
        # Exam Heat × Practice Volatility × Note Coverage Gap
        nd["blind_spot_score"] = round((heat + 0.3 * nd["ref_count"]) * (1.0 + vol) * (0.4 + 0.6 * gap), 3)

    import shutil, tempfile
    target_p = Path(kg_db_path) if kg_db_path else get_legal_kg_db_path()
    # 本地 %TEMP% 建置完再原子搬移，避免 Google DriveFS 寫入大量 kg_edges 隨機 I/O 卡頓與殘留 WAL/journal
    stage_p = Path(tempfile.gettempdir()) / f"lawexam_kg_stage_{target_p.stem}.db"
    if stage_p.exists():
        try:
            stage_p.unlink()
        except OSError:
            pass
    kconn = sqlite3.connect(str(stage_p), timeout=30.0)
    try:
        kconn.execute("PRAGMA journal_mode = DELETE;")
        kconn.execute("PRAGMA synchronous = NORMAL;")
        init_legal_kg_schema(kconn)
        kconn.execute("DELETE FROM kg_edges")
        kconn.execute("DELETE FROM kg_nodes")
        kconn.executemany(
            "INSERT INTO kg_edges (src, dst, relation, weight, evidence_count, sample_source) VALUES (?, ?, ?, ?, ?, ?)",
            [(s, d, r, round(v[0], 3), int(v[1]), v[2]) for (s, d, r), v in edges.items()],
        )
        kconn.executemany(
            "INSERT INTO kg_nodes (node_id, node_type, label, subject, exam_heat, practice_volatility, note_coverage_gap, blind_spot_score, meta_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    nd["node_id"],
                    nd["node_type"],
                    nd["label"],
                    nd["subject"],
                    round(float(nd["exam_heat"]), 3),
                    round(float(nd["practice_volatility"]), 3),
                    round(float(nd["note_coverage_gap"]), 3),
                    round(float(nd["blind_spot_score"]), 3),
                    json.dumps(
                        {
                            "note_count": nd["note_count"],
                            "ref_count": nd["ref_count"],
                            "issue_count": nd["issue_count"],
                        },
                        ensure_ascii=False,
                    ),
                )
                for nd in nodes.values()
            ],
        )
        kconn.commit()
    finally:
        kconn.close()

    target_p.parent.mkdir(parents=True, exist_ok=True)
    for ext in ("-wal", "-shm", "-journal"):
        sc = Path(str(target_p) + ext)
        if sc.exists():
            try:
                sc.unlink()
            except OSError:
                pass
    shutil.copy2(str(stage_p), str(target_p))
    try:
        stage_p.unlink()
    except OSError:
        pass

    return {
        "total_nodes": len(nodes),
        "total_edges": len(edges),
        "statute_crossref_hits": statute_ref_edges,
        "co_citation_hits": co_cite_edges,
        "issue_statute_links": iss_links,
        "ref_judgment_links": ref_links,
        "note_links": note_links,
        "exam_heat_statutes": len(exam_heat_map),
        "db_path": str(target_p),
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


def get_blind_spot_radar(
    *,
    limit: int = 20,
    kg_db_path: Optional[Path] = None,
    only_note_gap: bool = False,
) -> List[Dict[str, Any]]:
    """回傳四維知識圖譜「高頻考點 × 近期實務變動 × 個人筆記缺漏」優先攻略清單。"""
    p = Path(kg_db_path) if kg_db_path else get_legal_kg_db_path()
    if not p.exists():
        return []
    conn = _open_kg_db(p, readonly=True)
    try:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "kg_nodes" not in tbls:
            return []
        where = "WHERE node_type = 'statute' AND blind_spot_score > 0 AND node_id NOT LIKE '%第0條'"
        if only_note_gap:
            where += " AND note_coverage_gap >= 0.8"
        rows = conn.execute(
            f"""
            SELECT node_id, label, subject, exam_heat, practice_volatility, note_coverage_gap, blind_spot_score, meta_json
            FROM kg_nodes {where}
            ORDER BY blind_spot_score DESC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["meta"] = json.loads(d.pop("meta_json") or "{}")
            except Exception:
                d["meta"] = {}
            out.append(d)
        return out
    finally:
        conn.close()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception as _exc:
            logger.debug("stdout reconfigure skipped: %s", _exc)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description="建置四維異質法學知識圖譜 data/legal_kg.db")
    parser.add_argument("--build", action="store_true", help="重新建置 legal_kg.db")
    args = parser.parse_args()
    res = build_legal_kg()
    print(json.dumps(res, ensure_ascii=False, indent=2))
