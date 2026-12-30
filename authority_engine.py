# -*- coding: utf-8 -*-
"""
權威法律見解與經典判例獨立資料庫引擎 (Judicial Authority Engine)
獨立資料庫：data/judicial_authority.db
修正重點（Patch v3.0）：
1. 修復 FTS5 rowid 錯位炸彈：search_authority() 與 search_precedents() 一律以主鍵 id 比對
   （WHERE r.id IN (SELECT id FROM ..._fts WHERE ... MATCH ?)），杜絕 UPSERT/DELETE 後張冠李戴。
2. 修復 get_precedents_by_law() 跨法典與條號前綴污染：移除無前綴 %第X條% 與過寬 %{law}第X%，
   以精確法典＋條號正則二次校驗（查民法18不中184、查公司法23不中刑法/憲法23）。
3. 修復 get_dynamic_legal_grounding()：支援「第X條之Y / 第X-Y條」及無空白中文片語擷取。
4. 修復 verify_case_citations()：嚴格案號比對，移除 title LIKE 誤核驗。
5. 防護 Google Drive WinError 183，並移除硬編碼 G:/ 路徑。
"""
import json
import os
import re
import sqlite3
import tempfile
import threading
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
import logging
logger = logging.getLogger(__name__)

try:
    from config import DATA_DIR
except ImportError:
    DATA_DIR = Path(__file__).resolve().parent / "data"

DB_PATHS = [
    Path(DATA_DIR) / "judicial_authority.db",
    Path(__file__).resolve().parent.parent / "data" / "judicial_authority.db",
    Path(__file__).resolve().parent / "data" / "judicial_authority.db",
    Path(DATA_DIR) / "judicial_exam_core.db",
    Path(__file__).resolve().parent / "data" / "judicial_exam_core.db",
    Path(tempfile.gettempdir()) / "judicial_exam_core.db",
]


def _safe_mkdir(p: Path) -> None:
    try:
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, OSError):
        pass


def get_authority_db_path() -> Path:
    for p in DB_PATHS:
        if p.exists() and p.stat().st_size > 1000:
            return p
    try:
        from build_million_judgments_db import MillionJudgmentsSQLiteEngine
        for cand_core in DB_PATHS[-3:]:
            unpacked = MillionJudgmentsSQLiteEngine._unpack_gz_if_needed(cand_core)
            if unpacked and unpacked.exists():
                return unpacked
    except Exception as _exc:
        logger.debug("suppressed: %s", _exc)
    target = DB_PATHS[0]
    _safe_mkdir(target.parent)
    return target


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


def _strict_law_article_match(text: str, law_name: str, clean_no: str) -> bool:
    """精確檢驗文本中是否確實出現 `law_name + 第 clean_no 條`，防跨法典與條號前綴誤中（如 18 vs 184、23 vs 23-1）。"""
    if not text or not law_name or not clean_no:
        return False
    aliases = [law_name]
    if law_name == "刑法":
        aliases.append("中華民國刑法")
    elif law_name == "中華民國刑法":
        aliases.append("刑法")
    elif law_name == "憲法":
        aliases.append("中華民國憲法")
    elif law_name == "中華民國憲法":
        aliases.append("憲法")

    law_alt = "|".join(re.escape(a) for a in aliases)
    no_norm = clean_no.replace("之", "-")
    if "-" in no_norm:
        main_no, sub_no = no_norm.split("-", 1)
        art_alt = (
            rf"(?:{re.escape(main_no)}\s*-\s*{re.escape(sub_no)}"
            rf"|{re.escape(main_no)}\s*之\s*{re.escape(sub_no)}"
            rf"|{re.escape(main_no)}\s*條\s*之\s*{re.escape(sub_no)})"
        )
    else:
        art_alt = re.escape(no_norm)

    # 法典名稱前不可緊接其他中文字（防「行政程序法」誤中「程序法」），條號後不可緊接數字或「之X/-X」
    pat = re.compile(
        rf"(?<![一-龥])(?:{law_alt})\s*(?:第\s*)?(?:{art_alt})(?:\s*條)?(?!\s*條?\s*之\s*[\d一二三四五六七八九十]|[\d\-])"
    )
    return bool(pat.search(text))


class JudicialAuthorityEngine:
    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path) if db_path else get_authority_db_path()
        self._law_prec_cache: Dict[tuple, List[Dict[str, Any]]] = {}
        self._law_prec_lock = threading.RLock()
        _safe_mkdir(self.db_path.parent)
        if not self.db_path.exists() or self.db_path.stat().st_size < 1000:
            self._init_db()

    def _get_conn(self, read_only: bool = False) -> sqlite3.Connection:
        if read_only and self.db_path.exists():
            uri = f"{self.db_path.resolve().as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=60.0, factory=ClosingConnection)
        else:
            conn = sqlite3.connect(str(self.db_path), timeout=60.0, factory=ClosingConnection)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout = 60000;")
            if not read_only:
                conn.execute("PRAGMA synchronous = NORMAL;")
                conn.execute("PRAGMA temp_store = MEMORY;")
        except Exception:
            conn.close()
            raise
        return conn

    @staticmethod
    def _extract_query_tokens(query: str) -> List[str]:
        if not query:
            return []
        cleaned = str(query).replace("\x00", " ")
        cleaned = re.sub(r'["\'*^:();{}\[\]<>+~|&]+', " ", cleaned)
        raw_tokens = [t.strip() for t in re.split(r"[\s,，、]+", cleaned) if t.strip()]
        return [t for t in raw_tokens if t.upper() not in ("AND", "OR", "NOT", "NEAR")]

    @classmethod
    def _build_fts5_query(cls, query: str) -> str:
        tokens = cls._extract_query_tokens(query)
        if not tokens:
            return ""
        return " AND ".join(f'"{tok}"' for tok in tokens[:8])

    def _init_db(self):
        with self._get_conn(read_only=False) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS authority_records (
                    id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    sub_type TEXT NOT NULL,
                    case_no TEXT NOT NULL,
                    date TEXT,
                    court TEXT,
                    title TEXT,
                    holding TEXT,
                    reasoning TEXT,
                    laws_cited TEXT,
                    status TEXT,
                    extra_meta TEXT
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_auth_cat ON authority_records(category);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_auth_subtype ON authority_records(sub_type);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_auth_caseno ON authority_records(case_no);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_auth_date ON authority_records(date);")

            conn.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS authority_fts USING fts5(
                    id UNINDEXED,
                    case_no,
                    title,
                    holding,
                    reasoning,
                    laws_cited,
                    tokenize='unicode61'
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS precedents (
                    id TEXT PRIMARY KEY,
                    sys_type TEXT NOT NULL,
                    case_no TEXT NOT NULL,
                    year TEXT,
                    court TEXT,
                    title TEXT,
                    holding TEXT,
                    reasoning TEXT,
                    laws_cited TEXT,
                    status TEXT,
                    subject TEXT,
                    sub_category TEXT,
                    date TEXT,
                    extra_meta TEXT
                )
            """)
            cur = conn.cursor()
            cur.execute("PRAGMA table_info(precedents);")
            existing_cols = {row[1] for row in cur.fetchall()}
            for col_name in [
                "id", "precedent_id", "case_no", "year", "court", "title", "reasoning",
                "full_text", "subject", "sub_category", "extra_meta", "abolition_note", "source_url",
            ]:
                if col_name not in existing_cols:
                    try:
                        conn.execute(f"ALTER TABLE precedents ADD COLUMN {col_name} TEXT;")
                        existing_cols.add(col_name)
                    except Exception as _exc:
                        logger.debug("suppressed: %s", _exc)

            try:
                conn.execute("UPDATE precedents SET case_no = precedent_id WHERE (case_no IS NULL OR case_no = '') AND precedent_id IS NOT NULL;")
                conn.execute("UPDATE precedents SET id = precedent_id WHERE (id IS NULL OR id = '') AND precedent_id IS NOT NULL;")
                conn.execute("UPDATE precedents SET reasoning = full_text WHERE (reasoning IS NULL OR reasoning = '') AND full_text IS NOT NULL;")
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)

            conn.execute("CREATE INDEX IF NOT EXISTS idx_prec_sys ON precedents(sys_type);")
            if "case_no" in existing_cols:
                conn.execute("CREATE INDEX IF NOT EXISTS idx_prec_caseno ON precedents(case_no);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_prec_status ON precedents(status);")

            conn.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS precedents_fts USING fts5(
                    id UNINDEXED,
                    case_no,
                    title,
                    holding,
                    reasoning,
                    laws_cited,
                    tokenize='unicode61'
                )
            """)

    def upsert_record(self, rec: Dict[str, Any]):
        rec_id = str(rec.get("id") or rec.get("case_no", "")).strip()
        if not rec_id:
            return
        cat = rec.get("category", "INTERPRETATION")
        sub_type = rec.get("sub_type", "精選判解")
        case_no = rec.get("case_no", rec_id)
        date = rec.get("date", "")
        court = rec.get("court", "最高法院")
        title = rec.get("title", "")
        holding = rec.get("holding", "")
        reasoning = rec.get("reasoning", "")
        laws = rec.get("laws_cited", "")
        if isinstance(laws, list):
            laws = json.dumps(laws, ensure_ascii=False)
        status = rec.get("status", "現行有效")
        meta = rec.get("extra_meta", "")
        if isinstance(meta, dict):
            meta = json.dumps(meta, ensure_ascii=False)

        with self._get_conn() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO authority_records (
                    id, category, sub_type, case_no, date, court, title,
                    holding, reasoning, laws_cited, status, extra_meta
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (rec_id, cat, sub_type, case_no, date, court, title, holding, reasoning, laws, status, meta))

            conn.execute("DELETE FROM authority_fts WHERE id = ?", (rec_id,))
            conn.execute("""
                INSERT INTO authority_fts (id, case_no, title, holding, reasoning, laws_cited)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (rec_id, case_no, title, holding, reasoning, laws))
        global _REF_KG_CACHE
        with _REF_KG_LOCK:
            _REF_KG_CACHE = None

    def search_records(self, *args, **kwargs):
        return self.search_authority(*args, **kwargs)

    def search_authority(
        self,
        query: str = "",
        category: Optional[str] = None,
        sub_type: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """全方位權威檢索：以主鍵 id 對齊 FTS5，徹底杜絕 rowid 錯位張冠李戴。"""
        query = (query or "").replace("\x00", "").strip()
        safe_limit = max(1, int(limit or 50))
        with self._get_conn(read_only=True) as conn:
            conditions = []
            params: List[Any] = []

            if category and category != "ALL":
                conditions.append("r.category = ?")
                params.append(category)

            if sub_type and sub_type != "ALL":
                conditions.append("r.sub_type = ?")
                params.append(sub_type)

            if query:
                merged: List[Dict[str, Any]] = []
                seen_ids = set()
                fts_query = self._build_fts5_query(query)
                if fts_query:
                    sql = """
                        SELECT r.*
                        FROM authority_records r
                        WHERE r.id IN (SELECT id FROM authority_fts WHERE authority_fts MATCH ?)
                    """
                    q_params: List[Any] = [fts_query] + params
                    if conditions:
                        sql += " AND " + " AND ".join(conditions)
                    sql += " ORDER BY r.date DESC LIMIT ?"
                    q_params.append(safe_limit)
                    try:
                        rows = conn.execute(sql, q_params).fetchall()
                        for row in rows:
                            rd = dict(row)
                            rid = rd.get("id") or rd.get("case_no")
                            if rid not in seen_ids:
                                seen_ids.add(rid)
                                merged.append(rd)
                    except Exception as _exc:
                        logger.debug("suppressed: %s", _exc)

                tokens = self._extract_query_tokens(query)[:6]
                if tokens and len(merged) < safe_limit:
                    like_conds = list(conditions)
                    like_params = list(params)
                    for tok in tokens:
                        like_conds.append("(r.case_no LIKE ? OR r.title LIKE ? OR r.holding LIKE ? OR r.laws_cited LIKE ?)")
                        pat = f"%{tok}%"
                        like_params.extend([pat, pat, pat, pat])
                    title_match_expr = " AND ".join("(r.case_no LIKE ? OR r.title LIKE ?)" for _ in tokens)
                    order_params = [f"%{tok}%" for tok in tokens for _ in (0, 1)]
                    where_clause = " WHERE " + " AND ".join(like_conds)
                    sql = (
                        f"SELECT * FROM authority_records r {where_clause} "
                        f"ORDER BY CASE WHEN {title_match_expr} THEN 0 ELSE 1 END, r.date DESC LIMIT ?"
                    )
                    try:
                        like_rows = conn.execute(sql, like_params + order_params + [safe_limit]).fetchall()
                        for row in like_rows:
                            rd = dict(row)
                            rid = rd.get("id") or rd.get("case_no")
                            if rid not in seen_ids:
                                seen_ids.add(rid)
                                merged.append(rd)
                    except Exception as _exc:
                        logger.debug("suppressed: %s", _exc)

                if merged and tokens:
                    low_tokens = [t.lower() for t in tokens]
                    merged.sort(
                        key=lambda rd: (
                            1 if all(t in str(rd.get("case_no") or "").lower() for t in low_tokens)
                            else (0 if all(t in f"{rd.get('case_no') or ''} {rd.get('title') or ''}".lower() for t in low_tokens) else -1),
                            str(rd.get("date") or ""),
                        ),
                        reverse=True,
                    )
                return merged[:safe_limit]
            else:
                where_clause = f" WHERE {' AND '.join(conditions)}" if conditions else ""
                sql = f"SELECT * FROM authority_records r {where_clause} ORDER BY r.date DESC LIMIT ?"
                return [dict(row) for row in conn.execute(sql, params + [safe_limit]).fetchall()]

    def upsert_precedent(self, rec: Dict[str, Any]):
        rec_id = str(rec.get("id") or rec.get("case_id") or rec.get("case_no", "")).strip()
        if not rec_id:
            return
        case_no = rec.get("case_no") or rec.get("case_id", rec_id)
        court = rec.get("court", "最高法院")
        title = rec.get("title", "")
        holding = rec.get("holding", "")
        reasoning = rec.get("reasoning") or rec.get("scholarly_views") or ""
        subject = rec.get("subject", "")
        sub_cat = rec.get("sub_category", "")
        date = rec.get("date", "")

        sys_type = rec.get("sys_type", "")
        if not sys_type:
            if any(k in (subject + court + case_no) for k in ["民事", "民法", "民訴", "家事", "商事", "公司", "票據", "海商", "保險"]):
                sys_type = "民事"
            elif any(k in (subject + court + case_no) for k in ["刑事", "刑法", "刑訴", "貪污", "毒品", "洗錢"]):
                sys_type = "刑事"
            elif any(k in (subject + court + case_no) for k in ["行政", "公法", "稅", "納保", "訴願"]):
                sys_type = "行政"
            elif any(k in (subject + court + case_no) for k in ["憲法", "憲判", "釋字"]):
                sys_type = "憲法"
            else:
                sys_type = "民事"

        year = rec.get("year", "")
        if not year:
            m_yr = re.search(r"(\d{2,3})\s*年", case_no)
            if m_yr:
                year = m_yr.group(1)
            elif date and len(date) >= 4:
                year = date[:4]

        status = rec.get("status", "")
        if not status:
            if "不再援用" in holding or "不再援用" in reasoning or "停止適用" in holding:
                status = "不再援用"
            elif "大字" in case_no or "大法庭" in court:
                status = "大字終局裁定"
            elif "憲判" in case_no:
                status = "憲判字判決"
            elif "釋字" in case_no:
                status = "司法院解釋"
            else:
                status = "未停止適用"

        laws = rec.get("laws_cited", "")
        if isinstance(laws, list):
            laws = json.dumps(laws, ensure_ascii=False)

        meta = rec.get("extra_meta", {})
        if not meta and (rec.get("scholarly_views") or rec.get("exam_application_hint") or rec.get("issue")):
            meta = {
                "scholarly_views": rec.get("scholarly_views", ""),
                "exam_application_hint": rec.get("exam_application_hint", ""),
                "issue": rec.get("issue", ""),
            }
        if isinstance(meta, dict):
            meta = json.dumps(meta, ensure_ascii=False)

        with self._get_conn() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO precedents (
                    id, sys_type, case_no, year, court, title,
                    holding, reasoning, laws_cited, status, subject,
                    sub_category, date, extra_meta
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (rec_id, sys_type, case_no, year, court, title, holding, reasoning, laws, status, subject, sub_cat, date, meta))

            conn.execute("DELETE FROM precedents_fts WHERE id = ?", (rec_id,))
            conn.execute("""
                INSERT INTO precedents_fts (id, case_no, title, holding, reasoning, laws_cited)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (rec_id, case_no, title, holding, reasoning, laws))
        with self._law_prec_lock:
            self._law_prec_cache.clear()
            self._prec_law_inv = None
            self._prec_rows_by_id = {}

    def import_precedents_from_catalog(self, catalog_path: Optional[Path] = None) -> int:
        candidate_paths = [
            catalog_path,
            Path(DATA_DIR) / "data" / "raw_exams" / "precedents_catalog.json",
            Path(DATA_DIR) / "raw_exams" / "precedents_catalog.json",
            Path(__file__).resolve().parent / "data" / "raw_exams" / "precedents_catalog.json",
            Path(__file__).resolve().parent.parent / "raw_exams" / "precedents_catalog.json",
        ]
        target = next((p for p in candidate_paths if p and p.exists()), None)
        if not target:
            return 0
        with open(target, "r", encoding="utf-8") as f:
            data = json.load(f)
        records_list = list(data.values()) if isinstance(data, dict) else data
        count = 0
        for item in records_list:
            self.upsert_precedent(item)
            count += 1
        return count

    def search_precedents(
        self,
        keyword: str = "",
        sys_type: str = "全部",
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """判例檢索：以主鍵 id 對齊 precedents_fts，徹底杜絕 rowid 錯位。"""
        keyword = (keyword or "").replace("\x00", "").strip()
        if not keyword:
            return []
        safe_limit = max(1, int(limit or 20))

        conditions = []
        params: List[Any] = []
        if sys_type and sys_type not in ["全部", "ALL"]:
            clean_sys = sys_type.replace("判例", "").replace("裁判", "")
            conditions.append("p.sys_type LIKE ?")
            params.append(f"%{clean_sys}%")

        with self._get_conn(read_only=True) as conn:
            fts_query = self._build_fts5_query(keyword)
            if fts_query:
                sql = """
                    SELECT p.id, p.precedent_id, p.case_no, p.court, p.year, p.holding, p.laws_cited, p.status, p.sys_type, p.date
                    FROM precedents p
                    WHERE p.id IN (SELECT id FROM precedents_fts WHERE precedents_fts MATCH ?)
                """
                q_params: List[Any] = [fts_query] + params
                if conditions:
                    sql += " AND " + " AND ".join(conditions)
                sql += " LIMIT ?"
                q_params.append(safe_limit)
                try:
                    rows = conn.execute(sql, q_params).fetchall()
                    if rows:
                        return [dict(r) for r in rows]
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)

            if any(k in keyword for k in ["字", "號", "年", "第"]):
                variants = [keyword, keyword.replace("第", ""), keyword.replace("年度", "年")]
                norm_v = re.sub(r"字(\d+)號", r"字第\1號", keyword)
                if norm_v not in variants:
                    variants.append(norm_v)
                placeholders = ",".join("?" for _ in variants)
                c_sql = (
                    "SELECT id, precedent_id, case_no, court, year, holding, laws_cited, status, sys_type, date "
                    f"FROM precedents WHERE case_no IN ({placeholders}) OR precedent_id IN ({placeholders}) LIMIT ?"
                )
                rows = conn.execute(c_sql, variants + variants + [safe_limit]).fetchall()
                if rows:
                    return [dict(r) for r in rows]

            tokens = self._extract_query_tokens(keyword)[:6]
            if tokens:
                like_conds = list(conditions)
                like_params = list(params)
                for tok in tokens:
                    like_conds.append("(p.case_no LIKE ? OR p.title LIKE ? OR p.holding LIKE ? OR p.laws_cited LIKE ?)")
                    pat = f"%{tok}%"
                    like_params.extend([pat, pat, pat, pat])
                like_params.append(safe_limit)
                where_clause = " WHERE " + " AND ".join(like_conds)
                l_sql = (
                    "SELECT id, precedent_id, case_no, court, year, holding, laws_cited, status, sys_type, date "
                    f"FROM precedents p {where_clause} LIMIT ?"
                )
                rows = conn.execute(l_sql, like_params).fetchall()
                if rows:
                    return [dict(r) for r in rows]

        return []

    def get_precedents_by_law(self, law_name: str, article_no: str, limit: int = 15) -> List[Dict[str, Any]]:
        """
        依據法典＋條號精準撈取關聯判例（移除跨法典無前綴 %第X條% 與過寬 %{law}第X%，
        並以嚴格法條邊界正則二次驗證，防範民法18誤中184、公司法23誤中刑法/憲法23）。
        """
        clean_law = (law_name or "").strip()
        clean_no = re.sub(r"[第條\s]", "", str(article_no or "")).replace("之", "-")
        if not clean_law or not clean_no:
            return []
        safe_limit = max(1, int(limit or 15))
        cache_key = (clean_law, clean_no, safe_limit)
        with self._law_prec_lock:
            cached = self._law_prec_cache.get(cache_key)
            if cached is not None:
                return [dict(x) for x in cached]
            inv = getattr(self, "_prec_law_inv", None)
            rows_map = getattr(self, "_prec_rows_by_id", None) or {}

        if inv is None:
            with self._get_conn(read_only=True) as conn:
                has_data = conn.execute("SELECT 1 FROM precedents LIMIT 1").fetchone()
            if not has_data:
                self.import_precedents_from_catalog()

            tmp_inv: Dict[str, List[Tuple[int, str]]] = {}
            tmp_rows: Dict[str, Dict[str, Any]] = {}
            try:
                with self._get_conn(read_only=True) as conn:
                    # 單次循序掃描輕量摘要欄位並快取於記憶體（10k 筆僅數 MB），避免 DriveFS 隨機讀取
                    for row in conn.execute(
                        "SELECT id, case_no, court, year, date, status, sys_type, laws_cited, title, holding FROM precedents"
                    ).fetchall():
                        rid = str(row["id"] or "")
                        if not rid:
                            continue
                        yr_raw = row["year"]
                        if yr_raw:
                            yr = int(yr_raw)
                        else:
                            m_yr = re.match(r"(\d{2,3})\s*年", rid)
                            yr = int(m_yr.group(1)) if m_yr else 0
                        d_item = {
                            "id": rid,
                            "case_no": str(row["case_no"] or rid),
                            "court": str(row["court"] or "最高法院"),
                            "year": row["year"] or (str(yr) if yr else ""),
                            "date": str(row["date"] or ""),
                            "status": str(row["status"] or ""),
                            "sys_type": str(row["sys_type"] or ""),
                            "laws_cited": str(row["laws_cited"] or ""),
                            "title": str(row["title"] or ""),
                            "holding": str(row["holding"] or ""),
                        }
                        tmp_rows[rid] = d_item
                        txt = f"{d_item['laws_cited']} {d_item['title']} {d_item['holding'][:240]}"
                        seen_kl = set()
                        for m in re.finditer(r"([\u4e00-\u9fff]{1,14}?(?:法|條例|規則|憲法))\s*第?\s*(\d+(?:[-之]\d+)?)\s*條(?:\s*之\s*(\d+))?", txt):
                            lw = re.sub(r"^(?:依|依據|按|違反|適用|參照|準用|就|於|及|與|或)", "", m.group(1)).strip()
                            if not lw:
                                continue
                            if lw == "中華民國刑法":
                                lw = "刑法"
                            elif lw == "憲法":
                                lw = "中華民國憲法"
                            ano = f"{m.group(2).replace('之','-')}-{m.group(3)}" if m.group(3) else m.group(2).replace("之", "-")
                            key_l = f"{lw}::{ano}"
                            if key_l not in seen_kl:
                                seen_kl.add(key_l)
                                tmp_inv.setdefault(key_l, []).append((yr, rid))
                for k_l, vals in tmp_inv.items():
                    vals.sort(reverse=True)
                with self._law_prec_lock:
                    self._prec_law_inv = tmp_inv
                    self._prec_rows_by_id = tmp_rows
                    inv = tmp_inv
                    rows_map = tmp_rows
            except Exception as _exc:
                logger.warning("prec_law_inv build skipped: %s", _exc)
                with self._law_prec_lock:
                    self._prec_law_inv = {}
                    self._prec_rows_by_id = {}
                inv = {}
                rows_map = {}

        canon_lookup = "刑法" if clean_law == "中華民國刑法" else ("中華民國憲法" if clean_law == "憲法" else clean_law)
        cand_pairs = (inv or {}).get(f"{canon_lookup}::{clean_no}", [])
        filtered: List[Dict[str, Any]] = []
        for _, rid in cand_pairs:
            d = rows_map.get(rid)
            if not d:
                continue
            blob = f"{d['laws_cited']} {d['holding']} {d['title']}"
            if _strict_law_article_match(blob, clean_law, clean_no):
                filtered.append(dict(d))
                if len(filtered) >= safe_limit:
                    break
        with self._law_prec_lock:
            if len(self._law_prec_cache) < 512:
                self._law_prec_cache[cache_key] = [dict(x) for x in filtered]
        return filtered

    def get_authority_stats(self, read_only: bool = True) -> Dict[str, Any]:
        with self._get_conn(read_only=read_only) as conn:
            total_auth = conn.execute("SELECT COUNT(*) FROM authority_records").fetchone()[0]
            total_prec = conn.execute("SELECT COUNT(*) FROM precedents").fetchone()[0]
            cat_rows = conn.execute("SELECT category, COUNT(*) FROM authority_records GROUP BY category").fetchall()
            sub_rows = conn.execute("SELECT sub_type, COUNT(*) FROM authority_records GROUP BY sub_type").fetchall()
            prec_sys_rows = conn.execute("SELECT sys_type, COUNT(*) FROM precedents GROUP BY sys_type").fetchall()
            prec_status_rows = conn.execute("SELECT status, COUNT(*) FROM precedents GROUP BY status").fetchall()
            return {
                "total_authority": total_auth,
                "total_precedents": total_prec,
                "categories": {r[0]: r[1] for r in cat_rows},
                "sub_types": {r[0]: r[1] for r in sub_rows},
                "precedent_systems": {r[0]: r[1] for r in prec_sys_rows},
                "precedent_statuses": {r[0]: r[1] for r in prec_status_rows},
            }

    def init_seed_data(self):
        prec_imported = self.import_precedents_from_catalog()
        if prec_imported == 0:
            print("[i] 未發現額外待匯入判例目錄；若需大法庭裁定或憲法法庭判決，請執行 crawler_authority.py 連線司法院 FINT 同步。")
        return prec_imported


_ENGINE_INSTANCE: Optional[JudicialAuthorityEngine] = None


def get_engine() -> JudicialAuthorityEngine:
    global _ENGINE_INSTANCE
    if _ENGINE_INSTANCE is None:
        _ENGINE_INSTANCE = JudicialAuthorityEngine()
    return _ENGINE_INSTANCE


def search_precedents(keyword: str = "", sys_type: str = "全部", limit: int = 20) -> List[Dict[str, Any]]:
    return get_engine().search_precedents(keyword=keyword, sys_type=sys_type, limit=limit)


def get_precedents_by_law(law_name: str, article_no: str, limit: int = 15) -> List[Dict[str, Any]]:
    return get_engine().get_precedents_by_law(law_name=law_name, article_no=article_no, limit=limit)


def _extract_cjk_fallback_terms(text: str, max_terms: int = 4) -> List[str]:
    """針對無空白中文敘述抽取核心法學片語，避免整句中文送入 FTS5 導致 0 筆命中。"""
    stop_words = {"甲向", "乙向", "丙向", "請問", "何者", "下列", "案例", "關於", "是否", "試問", "敘述", "行為", "主張"}
    chunks = re.findall(r"[一-龥]{2,10}", text or "")
    terms: List[str] = []
    for ch in chunks:
        if len(ch) <= 4:
            if ch not in stop_words and ch not in terms:
                terms.append(ch)
        else:
            # 切分 4 字與 2 字尾段高資訊詞
            for sub in (ch[:4], ch[-4:], ch[:2]):
                if len(sub) >= 2 and sub not in stop_words and sub not in terms:
                    terms.append(sub)
        if len(terms) >= max_terms:
            break
    return terms[:max_terms]


_REF_KG_LOCK = threading.RLock()
_REF_KG_CACHE: Optional[Dict[str, Any]] = None
_REF_KG_SIG: Tuple[float, float] = (-1.0, -1.0)


def _get_ref_and_kg_cache() -> Dict[str, Any]:
    """延遲載入官方 3,071 筆具參考價值裁判與 `legal_kg.db` 準用／共現鄰接快取（含 mtime 變更自動失效）。"""
    global _REF_KG_CACHE, _REF_KG_SIG
    try:
        from crawler_reference_judgments import get_statute_issue_db_path
        from legal_kg_builder import get_legal_kg_db_path
        _idb_p = get_statute_issue_db_path()
        _kg_p = get_legal_kg_db_path()
        cur_sig = (
            _idb_p.stat().st_mtime if _idb_p.exists() else -1.0,
            _kg_p.stat().st_mtime if _kg_p.exists() else -1.0,
        )
    except Exception:
        cur_sig = _REF_KG_SIG
    with _REF_KG_LOCK:
        if _REF_KG_CACHE is not None and cur_sig == _REF_KG_SIG:
            return _REF_KG_CACHE
        _REF_KG_SIG = cur_sig
        ref_by_statute: Dict[str, List[Dict[str, Any]]] = {}
        ref_all: List[Dict[str, Any]] = []
        kg_neighbors: Dict[str, List[str]] = {}
        try:
            from crawler_reference_judgments import get_statute_issue_db_path
            idb = get_statute_issue_db_path()
            if idb.exists():
                conn = sqlite3.connect(str(idb), timeout=15.0)
                conn.row_factory = sqlite3.Row
                try:
                    tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                    if "reference_judgments" in tbls:
                        for r in conn.execute(
                            "SELECT case_no, court, case_date, title, official_holding, related_statutes, authority_tier, source_name "
                            "FROM reference_judgments WHERE length(official_holding) >= 20 ORDER BY authority_tier DESC, case_date DESC"
                        ).fetchall():
                            try:
                                stats = json.loads(r["related_statutes"] or "[]")
                            except Exception:
                                stats = []
                            item = {
                                "case_no": str(r["case_no"] or ""),
                                "court": str(r["court"] or "最高法院"),
                                "date": str(r["case_date"] or ""),
                                "title": str(r["title"] or ""),
                                "category": f"官方具參考價值裁判（{r['source_name'] or '司法院'}）",
                                "holding": str(r["official_holding"] or "")[:260],
                                "laws_cited": "、".join(stats[:8]) if isinstance(stats, list) else "",
                                "statutes": stats if isinstance(stats, list) else [],
                                "authority_tier": int(r["authority_tier"] or 90),
                                "is_reference_worthy": True,
                            }
                            ref_all.append(item)
                            for st in item["statutes"]:
                                if isinstance(st, str) and st:
                                    ref_by_statute.setdefault(st, []).append(item)
                finally:
                    conn.close()
        except Exception as _exc:
            logger.debug("ref_judgments cache load skipped: %s", _exc)

        try:
            from legal_kg_builder import get_legal_kg_db_path
            kg_p = get_legal_kg_db_path()
            if kg_p.exists():
                kconn = sqlite3.connect(str(kg_p), timeout=15.0)
                try:
                    for src, dst in kconn.execute(
                        "SELECT src, dst FROM kg_edges WHERE relation IN ('MUTATIS_MUTANDIS', 'REFER_TO', 'CO_CITED') AND weight >= 1.5 ORDER BY weight DESC"
                    ).fetchall():
                        ds = str(dst)
                        if ds.startswith("issue:"):
                            continue
                        lst = kg_neighbors.setdefault(str(src), [])
                        if len(lst) < 6 and ds not in lst:
                            lst.append(ds)
                finally:
                    kconn.close()
        except Exception as _exc:
            logger.debug("legal_kg cache load skipped: %s", _exc)

        auth_all: List[Dict[str, Any]] = []
        try:
            eng = get_engine()
            with eng._get_conn(read_only=True) as aconn:
                for r in aconn.execute(
                    "SELECT case_no, title, court, date, sub_type, holding, reasoning, laws_cited FROM authority_records ORDER BY date DESC"
                ).fetchall():
                    h_txt = str(r["holding"] or r["reasoning"] or "")
                    auth_all.append({
                        "case_no": str(r["case_no"] or ""),
                        "title": str(r["title"] or ""),
                        "court": str(r["court"] or "憲法法庭/最高法院"),
                        "date": str(r["date"] or ""),
                        "category": str(r["sub_type"] or "權威裁決"),
                        "holding": h_txt[:260],
                        "laws_cited": str(r["laws_cited"] or ""),
                    })
        except Exception as _exc:
            logger.debug("authority_records cache load skipped: %s", _exc)

        _REF_KG_CACHE = {"ref_by_statute": ref_by_statute, "ref_all": ref_all, "kg_neighbors": kg_neighbors, "auth_all": auth_all}
        return _REF_KG_CACHE


def get_dynamic_legal_grounding(topic_or_facts: str, subject: str = "", limit: int = 5) -> Dict[str, Any]:
    """
    【AI 防字號幻覺動態 Grounding 檢索引擎】
    優先從記憶體快取檢索 3,071 筆官方具參考價值裁判與 `legal_kg.db` 準用／共現法條，
    不足再回退至 `judicial_authority.db` 與百萬裁判庫；支援「第X條之Y / 第X-Y條」。
    """
    if not topic_or_facts or not topic_or_facts.strip():
        return {"citations": [], "grounding_prompt_block": "", "kg_related_statutes": []}

    eng = get_engine()
    citations: List[Dict[str, Any]] = []
    seen_ids = set()
    kg_related: List[str] = []
    ref_cache = _get_ref_and_kg_cache()
    ref_by_stat = ref_cache["ref_by_statute"]
    ref_all = ref_cache["ref_all"]
    kg_map = ref_cache["kg_neighbors"]

    # 1. 萃取法條關鍵字（支援民法/刑法/憲法、第X條之Y與第X-Y條，並排除前置動詞/介詞）
    law_matches = re.findall(
        r"(?:中華民國)?(憲法增修條文|憲法訴訟法|民事訴訟法|刑事訴訟法|行政訴訟法|行政程序法|行政罰法|行政執行法|國家賠償法|勞動基準法|證券交易法|強制執行法|消費者保護法|土地法|公司法|票據法|保險法|海商法|智慧財產案件審理法|著作權法|商標法|專利法|營業秘密法|家事事件法|民法|刑法|憲法|[一-龥]{2,14}(?:法|條例))\s*第?\s*(\d+(?:之\d+|-\d+)?)\s*條(?:\s*之\s*(\d+))?",
        topic_or_facts,
    )
    parsed_statutes: List[str] = []
    for raw_law_name, art_no, post_sub in law_matches[:3]:
        law_name = re.sub(r"^(?:依|依據|按|違反|適用|參照|準用|就|於|及|與|或)", "", raw_law_name).strip() or raw_law_name
        full_no = f"{art_no}-{post_sub}" if post_sub and ("-" not in art_no and "之" not in art_no) else art_no.replace("之", "-")
        canon_st = f"{'中華民國憲法' if law_name == '憲法' else law_name}第{full_no}條"
        parsed_statutes.append(canon_st)
        for nb in kg_map.get(canon_st, [])[:4]:
            if nb not in kg_related and nb not in parsed_statutes:
                kg_related.append(nb)

        # Priority 0: 官方具參考價值裁判（毫秒級記憶體命中，最高權威）
        for r_item in ref_by_stat.get(canon_st, [])[:3]:
            if len(citations) >= limit:
                break
            cid = r_item["case_no"]
            if cid and cid not in seen_ids:
                seen_ids.add(cid)
                citations.append({k: v for k, v in r_item.items() if k != "statutes"})

        if len(citations) < limit:
            try:
                laws_p = eng.get_precedents_by_law(law_name, full_no, limit=3)
                for p in laws_p:
                    cid = p.get("case_no") or p.get("id")
                    if cid and cid not in seen_ids:
                        seen_ids.add(cid)
                        citations.append({
                            "case_no": p.get("case_no", ""),
                            "court": p.get("court", "最高法院"),
                            "date": p.get("date", ""),
                            "category": f"最高法院{p.get('status', '裁判')}",
                            "holding": (p.get("holding") or "")[:260],
                            "laws_cited": p.get("laws_cited", ""),
                        })
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)

    # 2. 萃取法律概念關鍵詞
    common_concepts = [
        "借名登記", "純經濟損失", "原因自由行為", "通謀虛偽", "表見代理", "無權處分", "善意受讓",
        "給付不能", "不完全給付", "瑕疵擔保", "危險負擔", "侵權行為", "不當得利", "代位權",
        "抵押權", "質權", "共有物分割", "夫妻財產", "剩餘財產", "特留分", "代位繼承",
        "客觀歸責", "正當防衛", "緊急避難", "未遂犯", "共犯", "想像競合", "法條競合",
        "保險代位", "據實說明", "惡意複保險", "董事責任", "內線交易", "財報不實",
        "信賴保護", "比例原則", "法律保留", "課予義務訴訟", "土地徵收", "既判力", "爭點效",
    ]
    concept_kw = [c for c in common_concepts if c in topic_or_facts]

    # Priority 0b: 以概念關鍵詞補掃官方具參考價值裁判要旨（避免長句落入百萬庫 FTS 慢查詢）
    for c_kw in concept_kw[:3]:
        if len(citations) >= limit:
            break
        for r_item in ref_all:
            if len(citations) >= limit:
                break
            cid = r_item["case_no"]
            if cid in seen_ids:
                continue
            if c_kw in r_item["holding"] or c_kw in r_item["title"]:
                seen_ids.add(cid)
                citations.append({k: v for k, v in r_item.items() if k != "statutes"})

    search_queries = concept_kw[:3]
    if not search_queries:
        search_queries = _extract_cjk_fallback_terms(topic_or_facts, max_terms=3)

    # Priority 0c: 記憶體權威庫 (1,263 筆) 與已載入判例摘要快取 (10,444 筆) 檢索，徹底消除 DriveFS 隨機 I/O 長尾
    auth_all = ref_cache.get("auth_all") or []
    with eng._law_prec_lock:
        prec_rows_mem = list((getattr(eng, "_prec_rows_by_id", None) or {}).values())
    sys_t = subject if subject in ["民事", "刑事", "行政"] else ""

    for q in search_queries:
        if len(citations) >= limit:
            break
        if auth_all:
            for r in auth_all:
                if len(citations) >= limit:
                    break
                cid = r["case_no"] or r["title"]
                if not cid or cid in seen_ids:
                    continue
                if q in r["title"] or q in r["holding"] or q in r["laws_cited"]:
                    seen_ids.add(cid)
                    citations.append({k: v for k, v in r.items() if k != "title"})
        else:
            try:
                for r in eng.search_authority(query=q, limit=2):
                    cid = r.get("case_no") or r.get("title")
                    if cid and cid not in seen_ids:
                        seen_ids.add(cid)
                        citations.append({
                            "case_no": r.get("case_no", ""),
                            "court": r.get("court", "憲法法庭/最高法院"),
                            "date": r.get("date", ""),
                            "category": r.get("sub_type", "權威裁決"),
                            "holding": (r.get("holding") or r.get("reasoning", ""))[:260],
                            "laws_cited": r.get("laws_cited", ""),
                        })
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)

        if len(citations) >= limit:
            break
        if prec_rows_mem:
            for p in prec_rows_mem:
                if len(citations) >= limit:
                    break
                if sys_t and sys_t not in p.get("sys_type", ""):
                    continue
                cid = p["case_no"] or p["id"]
                if not cid or cid in seen_ids:
                    continue
                if q in p["holding"] or q in p["title"] or q in p["laws_cited"]:
                    seen_ids.add(cid)
                    citations.append({
                        "case_no": p["case_no"],
                        "court": p["court"],
                        "date": p["date"],
                        "category": f"最高法院{p['status'] or '裁判'}",
                        "holding": p["holding"][:260],
                        "laws_cited": p["laws_cited"],
                    })
        else:
            try:
                for p in eng.search_precedents(keyword=q, sys_type=sys_t or "全部", limit=2):
                    cid = p.get("case_no") or p.get("id")
                    if cid and cid not in seen_ids:
                        seen_ids.add(cid)
                        citations.append({
                            "case_no": p.get("case_no", ""),
                            "court": p.get("court", "最高法院"),
                            "date": p.get("date", ""),
                            "category": f"最高法院{p.get('status', '裁判')}",
                            "holding": (p.get("holding") or p.get("reasoning", ""))[:260],
                            "laws_cited": p.get("laws_cited", ""),
                        })
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)

        if len(citations) < 2:
            try:
                from build_million_judgments_db import get_million_db_engine
                m_engine = get_million_db_engine()
                for mj in m_engine.search_fts_and_meta(query=q, top_k=2):
                    cid = mj.get("case_id") or mj.get("jid")
                    if cid and cid not in seen_ids:
                        seen_ids.add(cid)
                        laws_val = mj.get("laws_cited", "")
                        laws_str = "、".join(laws_val) if isinstance(laws_val, list) else str(laws_val or "")
                        citations.append({
                            "case_no": mj.get("case_id", ""),
                            "court": mj.get("court", "最高法院"),
                            "date": mj.get("date", ""),
                            "category": f"{mj.get('court', '')}{mj.get('case_type', '裁判')}",
                            "holding": (mj.get("holding") or mj.get("title", ""))[:260],
                            "laws_cited": laws_str,
                        })
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)

    final_citations = citations[:limit]

    if not final_citations:
        prompt_block = (
            "\n【實務裁判引用規範與字號防偽禁令（極度重要）】：\n"
            "本題目前無特定指定之裁判字號。若本解答論理需引用實務見解，請直接以「實務見解認為...」、「現行通說認為...」闡述法理論證！\n"
            "【嚴格禁令】：嚴禁自行拼湊、臆測或偽造任何不存在之年度或判決字號！凡捏造未經查證之字號一律視為重大瑕疵！\n"
        )
    else:
        lines = [
            "【官方資料庫已核定真實權威裁判（Grounding Sources - 唯一得引用之實質裁判字號）】：",
            "本系統已自司法院權威資料庫精準檢索下列真實裁判要旨，供本題作答與論理依據：",
        ]
        for idx, c in enumerate(final_citations, 1):
            lines.append(f"{idx}. 《{c['case_no']}》（{c['category']} ｜ {c['court']} ｜ 日期：{c['date']}）")
            lines.append(f"   - 核心裁判要旨：{c['holding']}")
            if c.get("laws_cited"):
                lines.append(f"   - 適用法條：{c['laws_cited']}")
        if kg_related:
            lines.append(f"\n🔗 知識圖譜關聯準用／共現法條：{', '.join(kg_related[:8])}")
        lines.append("\n【嚴格防幻覺遵循指令（極度重要）】：")
        lines.append("1. 本次論理、題目詳解、擬答或評閱中凡提及具體裁判字號者，必須【百分之百嚴格僅限引用上述真實裁判清單】！")
        lines.append("2. 嚴禁自行臆造、捏造或組合任何未包含於上述清單中的案號或字號！")
        lines.append("3. 若上述清單中無相應特定字號，請直接以「實務見解有認為...」、「多數實務見解認為...」或「學說見解...」直接敘述，切勿偽造假字號！")
        prompt_block = "\n".join(lines)

    return {
        "citations": final_citations,
        "grounding_prompt_block": prompt_block,
        "kg_related_statutes": kg_related[:8],
    }


def _normalize_citation_key(cite: str) -> str:
    s = re.sub(r"\s+", "", str(cite or ""))
    s = s.replace("年度", "年").replace("司法院", "").replace("憲法法庭", "")
    s = re.sub(r"(?:民事|刑事|行政)?(?:判決|裁定|解釋|大法庭裁定)$", "", s)
    return s


def _exact_authority_case_match(query_cite: str, db_case_no: str) -> bool:
    q_norm = _normalize_citation_key(query_cite)
    d_norm = _normalize_citation_key(db_case_no)
    if not q_norm or not d_norm:
        return False
    if q_norm == d_norm:
        return True
    # 釋字精準比對
    mq = re.search(r"釋字第?(\d+)號", q_norm)
    md = re.search(r"釋字第?(\d+)號", d_norm)
    if mq and md:
        return mq.group(1) == md.group(1)
    # 年度＋字別＋號數三要素嚴格一致
    m_q = re.search(r"(?<!\d)(\d{2,3})年([^\d號]+?)字第?(\d+)號", q_norm)
    m_d = re.search(r"(?<!\d)(\d{2,3})年([^\d號]+?)字第?(\d+)號", d_norm)
    if m_q and m_d:
        return (
            m_q.group(1) == m_d.group(1)
            and m_q.group(2) == m_d.group(2)
            and m_q.group(3) == m_d.group(3)
        )
    return False


def verify_case_citations(text: str) -> Dict[str, Any]:
    """
    【後置防偽校驗】掃描文本中出現的所有判決與解釋字號，以嚴格三要素（年度／字別／號數）比對資料庫，
    嚴禁以 title LIKE 或年度子字串造成跨年度／假字號誤通過。
    """
    if not text:
        return {"all_citations": [], "verified": [], "unverified": [], "is_authentic": True}

    pattern = (
        r"((?:憲法法庭\s*)?\d{2,3}\s*年(?:度)?\s*(?:憲判|憲裁|憲暫裁|台上大|台抗大|台上特別|台上|台抗|台非|台上破|訴|更|大)?\s*字第\s*\d+\s*號(?:判決|裁定)?|"
        r"釋字第\s*\d+\s*號(?:解釋)?)"
    )
    matches = list(dict.fromkeys(re.findall(pattern, text)))

    eng = get_engine()
    verified = []
    unverified = []

    try:
        from build_million_judgments_db import get_million_db_engine
        m_engine = get_million_db_engine()
    except Exception:
        m_engine = None

    with eng._get_conn(read_only=True) as conn:
        for m in matches:
            clean = m.strip()
            is_found = False

            # 1. 權威庫精準三要素比對（絕不比對 title LIKE）
            m_no = re.search(r"第\s*(\d+)\s*號", clean)
            if m_no:
                no_val = m_no.group(1)
                cand_rows = conn.execute(
                    "SELECT case_no, title FROM authority_records WHERE case_no = ? OR case_no LIKE ? OR case_no LIKE ? LIMIT 20",
                    (clean, f"%第{no_val}號%", f"%第 {no_val} 號%"),
                ).fetchall()
                for r1 in cand_rows:
                    if _exact_authority_case_match(clean, r1[0]):
                        is_found = True
                        verified.append({"citation": clean, "db_match": r1[0], "source": "authority_records"})
                        break

            # 2. 百萬裁判大庫 O(1) 精準索引比對
            if not is_found and m_engine:
                try:
                    m_res = m_engine.find_by_citation(clean)
                    if m_res and m_res.get("found"):
                        is_found = True
                        verified.append({"citation": clean, "db_match": m_res.get("case_id", ""), "source": "million_judgments_db"})
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)

            # 3. 判例庫精準比對
            if not is_found:
                try:
                    variants = [clean, clean.replace("第", ""), clean.replace("年度", "年")]
                    norm_v = re.sub(r"字(\d+)號", r"字第\1號", clean)
                    if norm_v not in variants:
                        variants.append(norm_v)
                    placeholders = ",".join("?" for _ in variants)
                    r2 = conn.execute(
                        f"SELECT case_no, title FROM precedents WHERE case_no IN ({placeholders}) OR precedent_id IN ({placeholders}) LIMIT 1",
                        variants + variants,
                    ).fetchone()
                    if r2:
                        is_found = True
                        verified.append({"citation": clean, "db_match": r2[0], "source": "precedents"})
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)

            if not is_found:
                unverified.append(clean)

    return {
        "all_citations": matches,
        "verified": verified,
        "unverified": unverified,
        "is_authentic": len(unverified) == 0,
    }


if __name__ == "__main__":
    engine = JudicialAuthorityEngine()
    added = engine.init_seed_data()
    print(f"Successfully initialized authority engine with {added} records.")
    stats = engine.get_authority_stats()
    print("Authority Stats:", json.dumps(stats, ensure_ascii=False, indent=2))
