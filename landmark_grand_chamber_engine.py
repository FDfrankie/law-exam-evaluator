# -*- coding: utf-8 -*-
"""
landmark_grand_chamber_engine.py
================================
最高法院大法庭裁定權威全文與裁判要旨即時查詢引擎。
所有大法庭裁定均直接由本地經核實之 SQLite 資料庫
（judicial_authority.db / judicial_exam_core.db）實時檢索，
嚴格停用未經司法院官方原文比對之硬編碼條目。
"""
import logging

import json
import re
import sqlite3
import tempfile
from pathlib import Path
from typing import Dict, Any, Optional, List

try:
    from config import DATA_DIR, JUDICIAL_1M_DIR
except ImportError:
    DATA_DIR = Path(__file__).resolve().parent / "data"
    JUDICIAL_1M_DIR = DATA_DIR / "judicial_1m_db"

# 已停用並清空所有未經司法院官方原文逐字比對之硬編碼大法庭條目
LANDMARK_GRAND_CHAMBER_DATABASE: Dict[str, Dict[str, Any]] = {}


def _candidate_db_paths() -> List[Path]:
    base_dir = Path(__file__).resolve().parent
    return [
        Path(DATA_DIR) / "judicial_authority.db",
        base_dir.parent / "data" / "judicial_authority.db",
        base_dir / "data" / "judicial_authority.db",
        Path(DATA_DIR) / "judicial_exam_core.db",
        base_dir / "data" / "judicial_exam_core.db",
        base_dir.parent / "data" / "judicial_exam_core.db",
        Path(JUDICIAL_1M_DIR) / "judicial_1m_index.db",
        Path(tempfile.gettempdir()) / "judicial_exam_core.db",
    ]


def _open_ro_conn(db_path: Path) -> sqlite3.Connection:
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=15.0)
    conn.row_factory = sqlite3.Row
    return conn


def _parse_laws(raw_laws: Any) -> List[str]:
    if isinstance(raw_laws, list):
        return [str(x).strip() for x in raw_laws if str(x).strip()]
    if not raw_laws:
        return []
    s = str(raw_laws).strip()
    if s.startswith("["):
        try:
            parsed = json.loads(s)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except Exception as _exc:
            logging.getLogger(__name__).debug("suppressed: %s", _exc)
    return [x.strip() for x in re.split(r"[,、\n]+", s) if x.strip()]


def _year_exact_match(case_no: str, target_y: str) -> bool:
    if not target_y:
        return True
    return bool(re.search(rf"(?<!\d){re.escape(target_y)}\s*年", case_no or ""))


def _query_db_grand_chamber(clean: str, db_paths_override: Optional[List[Path]] = None) -> Optional[Dict[str, Any]]:
    """從 judicial_authority.db / judicial_exam_core.db 實時查詢真實大法庭裁定。"""
    m_case = re.search(r"(\d{2,3})\s*(?:年(?:度)?)?\s*(台上大|台抗大|台聲大|大)\s*(?:字)?\s*(?:第)?\s*(\d+)\s*號?", clean) or re.search(r"(\d{2,3})\s*年(?:度)?\s*(台上大|台抗大|台聲大|大)?\s*(?:字)?\s*(?:第)?\s*(\d+)\s*號?", clean)
    target_y = m_case.group(1) if m_case else ""
    target_w = (m_case.group(2) or "").strip() if m_case else ""
    target_n = m_case.group(3) if m_case else ""

    seen_paths = set()
    for db_path in (db_paths_override if db_paths_override is not None else _candidate_db_paths()):
        if not db_path.exists() or db_path.stat().st_size < 1000:
            continue
        rpath = str(db_path.resolve())
        if rpath in seen_paths:
            continue
        seen_paths.add(rpath)

        conn = None
        try:
            conn = _open_ro_conn(db_path)
            tables = {
                r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }

            if "authority_records" in tables:
                rows = []
                if target_y and target_n:
                    rows = conn.execute(
                        "SELECT id, category, sub_type, case_no, date, court, title, holding, reasoning, laws_cited, status "
                        "FROM authority_records "
                        "WHERE (category = 'GRAND_BENCH' OR case_no LIKE '%大字%' OR sub_type LIKE '%大法庭%') "
                        "AND (case_no LIKE ? OR case_no LIKE ?) AND (case_no LIKE ? OR case_no LIKE ?) LIMIT 10",
                        (f"%{target_y}年%", f"%{target_y} 年%", f"%第{target_n}號%", f"%第 {target_n} 號%"),
                    ).fetchall()
                if not rows and not (target_y and target_n):
                    kw_like = f"%{clean}%"
                    rows = conn.execute(
                        "SELECT id, category, sub_type, case_no, date, court, title, holding, reasoning, laws_cited, status "
                        "FROM authority_records "
                        "WHERE (category = 'GRAND_BENCH' OR case_no LIKE '%大字%' OR sub_type LIKE '%大法庭%') "
                        "AND (case_no LIKE ? OR title LIKE ? OR holding LIKE ?) LIMIT 5",
                        (kw_like, kw_like, kw_like),
                    ).fetchall()

                for row in rows:
                    c_no = row["case_no"] or row["id"] or ""
                    if target_y and not _year_exact_match(c_no, target_y):
                        continue
                    if target_w:
                        if target_w == "大":
                            if not re.search(r"(?<![台臺抗聲上])大字", c_no):
                                continue
                        elif target_w not in c_no:
                            continue
                    holding = row["holding"] or ""
                    reasoning = row["reasoning"] or ""
                    full_text = "\n\n".join([x for x in (c_no, holding, reasoning) if x])
                    return {
                        "case_id": c_no,
                        "date": row["date"] or "",
                        "court": row["court"] or "最高法院大法庭",
                        "sys_type": row["sub_type"] or "大法庭",
                        "level": "最高法院大法庭裁定",
                        "title": row["title"] or c_no,
                        "legal_issue": row["title"] or "",
                        "holding": holding,
                        "laws_cited": _parse_laws(row["laws_cited"]),
                        "full_text": full_text,
                        "source": db_path.name,
                    }

            for meta_tbl in ("judgments_meta", "exam_judgments_meta"):
                if meta_tbl not in tables:
                    continue
                cols = {r[1] for r in conn.execute(f"PRAGMA table_info({meta_tbl})").fetchall()}
                holding_col = "holding_preview" if "holding_preview" in cols else ("holding" if "holding" in cols else "title")
                level_col = "level" if "level" in cols else "'' AS level"
                laws_col = "laws_cited" if "laws_cited" in cols else "'' AS laws_cited"
                row = None
                if target_y and target_n:
                    word_cond = "jud_word = ?" if target_w else "jud_word IN ('台上大', '台抗大', '台聲大', '大')"
                    params = (target_y, target_w, target_n) if target_w else (target_y, target_n)
                    row = conn.execute(
                        f"SELECT case_id, court, date, title, {holding_col} AS h_text, {laws_col}, {level_col} "
                        f"FROM {meta_tbl} WHERE jud_year = ? AND {word_cond} AND jud_no = ? LIMIT 1",
                        params,
                    ).fetchone()
                # 嚴守鐵律四：無明確年度與案號時，禁止對 797 萬筆 judgments_meta 執行無索引 LIKE 全表掃描
                if row:
                    c_id = row["case_id"] or ""
                    h_txt = row["h_text"] or ""
                    return {
                        "case_id": c_id,
                        "date": row["date"] or "",
                        "court": row["court"] or "最高法院",
                        "sys_type": row["level"] or "大法庭",
                        "level": row["level"] or "最高法院大法庭裁定",
                        "title": row["title"] or c_id,
                        "legal_issue": row["title"] or "",
                        "holding": h_txt,
                        "laws_cited": _parse_laws(row["laws_cited"]),
                        "full_text": h_txt or c_id,
                        "source": f"{db_path.name}:{meta_tbl}",
                    }
        except Exception:
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception as _exc:
                    logging.getLogger(__name__).debug("suppressed: %s", _exc)
    return None


def get_grand_chamber_ruling(case_id_or_keyword: str) -> Optional[Dict[str, Any]]:
    if not case_id_or_keyword:
        return None
    clean = case_id_or_keyword.strip()
    if not clean:
        return None
    return _query_db_grand_chamber(clean)


def get_grand_chamber_full_text(case_id_or_keyword: str) -> str:
    doc = get_grand_chamber_ruling(case_id_or_keyword)
    return doc.get("full_text", "") if doc else ""


def get_grand_chamber_holding(case_id_or_keyword: str) -> str:
    doc = get_grand_chamber_ruling(case_id_or_keyword)
    return doc.get("holding", "") if doc else ""
