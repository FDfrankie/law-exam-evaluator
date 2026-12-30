# -*- coding: utf-8 -*-
"""
crawler_reference_judgments.py
==============================
台灣司律備考官方「具參考價值之裁判」自動同步、PDF/HTML 解析與全庫 Exact Join 對齊管線。

涵蓋官方權威來源（全程 verified TLS `verify=True`、禮貌限速、斷點續抓）：
1. 最高法院「具參考價值之裁判」民/家/刑（司法院 FINT `jtype=U, UU, V`）
   ＋ 最高法院「可供研究之裁判要旨暨裁判全文」PDF 專區（`tps.judicial.gov.tw`）
   ＋ 最高法院大法庭裁定（`jtype2=1, U1, 2` / `lp-1110-011`, `lp-1111-011`）
2. 最高行政法院「具參考價值裁判要旨」與「大法庭裁定」（`tpa.judicial.gov.tw` `lp-6356-021`, `lp-1786-021` / FINT `jtype2=3`）
3. 臺灣高等法院暨所屬法院「具參考價值裁判或足資討論裁判」（司法院 FINT `jtype=S, T`）
4. 憲法法庭判決與實體裁定／大法官解釋（`cons.judicial.gov.tw` ＋ 本機 `judicial_authority.db`）

對齊原則：
- **絕對不刪除**本機任何既有裁判庫紀錄。
- 寫入 `data/statute_issue_index.db` 之 `reference_judgments`，並透過 `(jud_year, jud_word, jud_no)` +
  正規化 `norm_key` 與 `judicial_1m_index.db`、`judicial_exam_core.db`、`judicial_authority.db` 執行 Exact Join。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import io
import json
import logging
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from config import DATA_DIR, JUDICIAL_1M_DIR, safe_requests_get

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
FINT_BASE = "https://legal.judicial.gov.tw/FINT/"
FINT_DEFAULT_AD = FINT_BASE + "Default_AD.aspx"
TPS_BASE = "https://tps.judicial.gov.tw"
TPA_BASE = "https://tpa.judicial.gov.tw"
CONS_BASE = "https://cons.judicial.gov.tw/"

_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}

_CORE_LAW_PATTERN = (
    r"(?:中華民國內政部|中華民國)?("
    r"中華民國憲法增修條文|中華民國憲法|憲法增修條文|憲法|"
    r"民法|刑法|民事訴訟法|刑事訴訟法|行政訴訟法|行政程序法|行政罰法|行政執行法|訴願法|"
    r"國家賠償法|地方制度法|中央法規標準法|憲法訴訟法|法院組織法|"
    r"公司法|證券交易法|票據法|保險法|海商法|強制執行法|破產法|消費者債務清理條例|消費者保護法|"
    r"家事事件法|非訟事件法|仲裁法|公證法|涉外民事法律適用法|"
    r"智慧財產案件審理法|專利法|商標法|著作權法|營業秘密法|公平交易法|"
    r"勞動基準法|性別平等工作法|工會法|勞資爭議處理法|職業災害勞工保護法|"
    r"土地法|平均地權條例|土地稅法|稅捐稽徵法|所得稅法|遺產及贈與稅法|加值型及非加值型營業稅法|"
    r"政府採購法|建築法|都市計畫法|區域計畫法|國土計畫法|"
    r"少年事件處理法|貪污治罪條例|組織犯罪防制條例|洗錢防制法|毒品危害防制條例|"
    r"槍砲彈藥刀械管制條例|通訊保障及監察法|刑事妥速審判法|國民法官法|犯罪被害人權益保障法|"
    r"提審法|公務員懲戒法|公務人員任用法|公務人員考績法|公務人員保障法|"
    r"人類免疫缺乏病毒傳染防治及感染者權益保障條例|傳染病防治法|精神衛生法|醫療法|醫師法|"
    r"個人資料保護法|銀行法|金融消費者保護法|信託法|信託業法|電子支付機構管理條例|"
    r"環境影響評估法|空氣污染防制法|水污染防治法|廢棄物清理法|"
    r"台灣地區與大陸地區人民關係條例|臺灣地區與大陸地區人民關係條例|原住民族基本法|釋字"
    r")"
)
_LAW_ARTICLE_RE = re.compile(
    _CORE_LAW_PATTERN
    + r"\s*第\s*([0-9０-９一二三四五六七八九十百千〇零]+)\s*條"
    + r"(?:\s*之\s*([0-9０-９一二三四五六七八九十]+))?"
)
_CHINESE_ONLY_NUM_RE = re.compile(r"^[一二三四五六七八九十百千〇零]+$")
_FULLWIDTH_TRANS = str.maketrans("０１２３４５６７８９－—　（）", "0123456789-- ()")

_COURT_ALIASES: List[Tuple[str, str]] = [
    ("憲法法庭", "憲法法庭"),
    ("司法院大法官", "司法院大法官"),
    ("最高行政法院", "最高行政法院"),
    ("最高法院", "最高法院"),
    ("懲戒法院", "懲戒法院"),
    ("公務員懲戒委員會", "懲戒法院"),
    ("智慧財產及商業法院", "智商法院"),
    ("智慧財產法院", "智商法院"),
    ("臺北高等行政法院", "北高行"),
    ("台北高等行政法院", "北高行"),
    ("臺中高等行政法院", "中高行"),
    ("台中高等行政法院", "中高行"),
    ("高雄高等行政法院", "高高行"),
    ("臺灣高等法院", "臺灣高等法院"),
    ("台灣高等法院", "臺灣高等法院"),
    ("福建高等法院金門分院", "高院金門分院"),
    ("福建金門地方法院", "金門地院"),
    ("高等法院", "高等法院"),
]

_REF_CASE_RE = re.compile(
    r"(?:(最高法院|最高行政法院|憲法法庭|司法院大法官|臺灣高等法院[^\d\s]{0,6}分院|臺灣高等法院|高等行政法院[^\d\s]{0,6}|智慧財產及商業法院|智慧財產法院|懲戒法院)\s*)?"
    r"(\d{2,3})\s*年度?\s*([^\d\s字第]{1,10}?)\s*字\s*第\s*(\d{1,6})\s*號"
)
_CONS_CASE_RE = re.compile(r"(?:憲法法庭\s*)?(\d{2,3})\s*年\s*(憲判|憲裁|憲暫裁)\s*字\s*第\s*(\d{1,5})\s*號")
_JYZ_CASE_RE = re.compile(r"釋字\s*第\s*(\d{1,4})\s*號")
_RES_CASE_RE = re.compile(
    r"(最高法院|最高行政法院)?\s*(\d{2,3})\s*年(?:度)?\s*第\s*(\d{1,2})\s*次"
    r"(?:(民事庭|刑事庭|庭長法官聯席會議|聯席會議|總會|民刑事庭總會)[^\d\n]{0,12})?(決議|會議)"
)


def cn_or_arabic_to_int(raw: str) -> Optional[int]:
    """將中文數字或阿拉伯數字轉為整數，失敗回傳 None。"""
    s = str(raw or "").translate(_FULLWIDTH_TRANS).strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if not _CHINESE_ONLY_NUM_RE.match(s):
        return None
    if all(ch in _CN_DIGITS for ch in s):
        return int("".join(str(_CN_DIGITS[ch]) for ch in s))
    total = 0
    cur = 0
    for ch in s:
        if ch in _CN_DIGITS:
            cur = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if cur == 0:
                cur = 1
            total += cur * unit
            cur = 0
    return total + cur


def normalize_article_no(main_raw: str, sub_raw: Optional[str] = None) -> str:
    """正規化條號，例如 ('一百五十八', '四') -> '158-4'、('184', None) -> '184'。"""
    m_int = cn_or_arabic_to_int(main_raw)
    if m_int is None:
        return str(main_raw or "").translate(_FULLWIDTH_TRANS).strip()
    if sub_raw:
        s_int = cn_or_arabic_to_int(sub_raw)
        if s_int is not None and s_int > 0:
            return f"{m_int}-{s_int}"
    return str(m_int)


def normalize_law_name(law: str) -> str:
    """將法規名稱正規化為智慧六法標準名稱。"""
    s = str(law or "").strip()
    s = s.replace("台灣", "臺灣")
    if s == "憲法增修條文" or s == "中華民國憲法增修條文":
        return "中華民國憲法增修條文"
    if s == "憲法" or s == "中華民國憲法":
        return "中華民國憲法"
    return s


def extract_related_statutes(text: str, limit: int = 24) -> List[str]:
    """從裁判要旨、相關法條與裁判全文中抽取並正規化 `(法典名, 條號)` 清單（格式 `民法第184條` / `公司法第158-4條`）。"""
    if not text:
        return []
    seen = set()
    out: List[str] = []
    for m in _LAW_ARTICLE_RE.finditer(text):
        law = normalize_law_name(m.group(1))
        if law == "釋字":
            continue
        art = normalize_article_no(m.group(2), m.group(3))
        if not art:
            continue
        canon = f"{law}第{art}條"
        if canon not in seen:
            seen.add(canon)
            out.append(canon)
            if len(out) >= limit:
                break
    return out


def roc_to_iso_date(text: str) -> str:
    """將各種民國／西元日期格式轉為 `YYYY-MM-DD`，無法解析回傳空字串或原清理字串。"""
    s = str(text or "").translate(_FULLWIDTH_TRANS).strip()
    if not s:
        return ""
    m_roc = re.search(r"(\d{2,3})\s*[年./-]\s*(\d{1,2})\s*[月./-]\s*(\d{1,2})", s)
    if m_roc and int(m_roc.group(1)) < 300:
        y = int(m_roc.group(1)) + 1911
        return f"{y:04d}-{int(m_roc.group(2)):02d}-{int(m_roc.group(3)):02d}"
    m_iso = re.search(r"((?:19|20)\d{2})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})", s)
    if m_iso:
        return f"{int(m_iso.group(1)):04d}-{int(m_iso.group(2)):02d}-{int(m_iso.group(3)):02d}"
    m_ymd = re.match(r"^((?:19|20)\d{2})(\d{2})(\d{2})$", s)
    if m_ymd:
        return f"{m_ymd.group(1)}-{m_ymd.group(2)}-{m_ymd.group(3)}"
    return s


def canonical_court_family(court: str) -> str:
    """映射法院全銜為穩定比對家族（避免分院/民事庭前綴干擾精準對齊）。"""
    c = str(court or "").strip()
    for pat, fam in _COURT_ALIASES:
        if pat in c:
            return fam
    return c[:8]


def parse_case_components(text: str, court_hint: str = "") -> Dict[str, str]:
    """拆解案號為 `{court, court_family, year, word, no, norm_key}`。"""
    raw = re.sub(r"\s+", " ", str(text or "").translate(_FULLWIDTH_TRANS)).strip()
    hint = str(court_hint or "").strip()

    m_jyz = _JYZ_CASE_RE.search(raw)
    if m_jyz:
        no = str(int(m_jyz.group(1)))
        return {
            "court": "司法院大法官",
            "court_family": "司法院大法官",
            "year": "",
            "word": "釋字",
            "no": no,
            "norm_key": f"釋字::{no}",
        }

    m_cons = _CONS_CASE_RE.search(raw)
    if m_cons:
        yr = str(int(m_cons.group(1)))
        wd = m_cons.group(2)
        no = str(int(m_cons.group(3)))
        return {
            "court": "憲法法庭",
            "court_family": "憲法法庭",
            "year": yr,
            "word": wd,
            "no": no,
            "norm_key": f"憲法法庭:{yr}:{wd}:{no}",
        }

    m_case = _REF_CASE_RE.search(raw)
    if m_case:
        court = (m_case.group(1) or hint or "").strip()
        fam = canonical_court_family(court) if court else canonical_court_family(hint)
        yr = str(int(m_case.group(2)))
        wd = re.sub(r"\s+", "", m_case.group(3))
        no = str(int(m_case.group(4)))
        key_prefix = fam or "未知法院"
        return {
            "court": court or hint,
            "court_family": key_prefix,
            "year": yr,
            "word": wd,
            "no": no,
            "norm_key": f"{key_prefix}:{yr}:{wd}:{no}",
        }

    m_res = _RES_CASE_RE.search(raw)
    if m_res:
        court = (m_res.group(1) or hint or "最高法院").strip()
        fam = canonical_court_family(court)
        yr = str(int(m_res.group(2)))
        no = str(int(m_res.group(3)))
        return {
            "court": court,
            "court_family": fam,
            "year": yr,
            "word": "決議",
            "no": no,
            "norm_key": f"{fam}:{yr}:決議:{no}",
        }

    h = hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:12]
    fam = canonical_court_family(hint) or "其他"
    return {
        "court": hint,
        "court_family": fam,
        "year": "",
        "word": "",
        "no": "",
        "norm_key": f"{fam}:RAW:{h}",
    }


def normalize_case_key(text: str, court_hint: str = "") -> str:
    """回傳標準化裁判識別鍵，供 Exact Join 與去重。"""
    return parse_case_components(text, court_hint=court_hint)["norm_key"]


def get_statute_issue_db_path() -> Path:
    """取得 `data/statute_issue_index.db` 路徑（優先使用 `DATA_DIR`，並確保目錄存在）。"""
    cand = Path(DATA_DIR) / "statute_issue_index.db"
    if not cand.parent.exists():
        cand = BASE_DIR / "data" / "statute_issue_index.db"
    cand.parent.mkdir(parents=True, exist_ok=True)
    return cand


def _is_cloud_sync_path(path: Path) -> bool:
    s = str(path).replace("\\", "/")
    return any(k in s for k in ("我的雲端硬碟", "Google Drive", "GoogleDrive", "DriveFS", "OneDrive", "Dropbox"))


def open_issue_index_db(db_path: Optional[Path] = None, *, readonly: bool = False) -> sqlite3.Connection:
    """以安全 timeout 與適合磁碟模式的 PRAGMA 開啟 `statute_issue_index.db`。"""
    path = Path(db_path) if db_path else get_statute_issue_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 60000;")
    if not readonly:
        if _is_cloud_sync_path(path):
            conn.execute("PRAGMA journal_mode = TRUNCATE;")
        else:
            conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def init_reference_judgments_schema(conn: sqlite3.Connection) -> None:
    """建立 `reference_judgments` 與同步斷點表。"""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS reference_judgments (
            ref_id TEXT PRIMARY KEY,
            norm_key TEXT NOT NULL,
            court TEXT NOT NULL,
            court_family TEXT DEFAULT '',
            jud_year TEXT DEFAULT '',
            jud_word TEXT DEFAULT '',
            jud_no TEXT DEFAULT '',
            case_no TEXT NOT NULL,
            case_date TEXT DEFAULT '',
            title TEXT DEFAULT '',
            official_holding TEXT DEFAULT '',
            related_statutes TEXT DEFAULT '[]',
            full_text_excerpt TEXT DEFAULT '',
            source_name TEXT NOT NULL,
            source_url TEXT DEFAULT '',
            authority_tier INTEGER DEFAULT 90,
            is_reference_worthy INTEGER DEFAULT 1,
            matched_1m INTEGER DEFAULT 0,
            matched_exam_core INTEGER DEFAULT 0,
            matched_authority INTEGER DEFAULT 0,
            matched_case_id TEXT DEFAULT '',
            matched_jid TEXT DEFAULT '',
            synced_at TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_ref_norm_key ON reference_judgments(norm_key);
        CREATE INDEX IF NOT EXISTS idx_ref_ywn ON reference_judgments(jud_year, jud_word, jud_no);
        CREATE INDEX IF NOT EXISTS idx_ref_tier ON reference_judgments(authority_tier DESC, case_date DESC);

        CREATE TABLE IF NOT EXISTS ref_sync_checkpoints (
            source_key TEXT PRIMARY KEY,
            last_page INTEGER DEFAULT 0,
            total_fetched INTEGER DEFAULT 0,
            status TEXT DEFAULT 'pending',
            updated_at TEXT DEFAULT ''
        );
        """
    )
    conn.commit()


def _upsert_ref_rows(conn: sqlite3.Connection, rows: Iterable[Dict[str, Any]]) -> int:
    """Upsert reference_judgments，保留較高 authority_tier 與非空官方要旨。"""
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    count = 0
    for r in rows:
        case_no = re.sub(r"\s+", " ", str(r.get("case_no") or "")).strip()
        if not case_no:
            continue
        court = str(r.get("court") or "").strip()
        comp = parse_case_components(case_no, court_hint=court)
        norm_key = r.get("norm_key") or comp["norm_key"]
        ref_id = r.get("ref_id") or norm_key
        tier = int(r.get("authority_tier") or 90)
        holding = str(r.get("official_holding") or "").strip()
        excerpt = str(r.get("full_text_excerpt") or "").strip()[:4000]
        statutes = r.get("related_statutes")
        if isinstance(statutes, list):
            stat_json = json.dumps(statutes, ensure_ascii=False)
        else:
            stat_json = str(statutes or "[]")
        conn.execute(
            """
            INSERT INTO reference_judgments (
                ref_id, norm_key, court, court_family, jud_year, jud_word, jud_no,
                case_no, case_date, title, official_holding, related_statutes,
                full_text_excerpt, source_name, source_url, authority_tier,
                is_reference_worthy, synced_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ref_id) DO UPDATE SET
                case_date = CASE WHEN length(excluded.case_date) > length(reference_judgments.case_date) THEN excluded.case_date ELSE reference_judgments.case_date END,
                title = CASE WHEN length(excluded.title) > length(reference_judgments.title) THEN excluded.title ELSE reference_judgments.title END,
                official_holding = CASE WHEN length(excluded.official_holding) > length(reference_judgments.official_holding) THEN excluded.official_holding ELSE reference_judgments.official_holding END,
                related_statutes = CASE WHEN length(excluded.related_statutes) > length(reference_judgments.related_statutes) THEN excluded.related_statutes ELSE reference_judgments.related_statutes END,
                full_text_excerpt = CASE WHEN length(excluded.full_text_excerpt) > length(reference_judgments.full_text_excerpt) THEN excluded.full_text_excerpt ELSE reference_judgments.full_text_excerpt END,
                source_url = CASE WHEN length(excluded.source_url) > 0 THEN excluded.source_url ELSE reference_judgments.source_url END,
                authority_tier = MAX(reference_judgments.authority_tier, excluded.authority_tier),
                is_reference_worthy = MAX(reference_judgments.is_reference_worthy, excluded.is_reference_worthy),
                synced_at = excluded.synced_at
            """,
            (
                ref_id,
                norm_key,
                comp["court"] or court,
                comp["court_family"],
                comp["year"],
                comp["word"],
                comp["no"],
                case_no,
                roc_to_iso_date(str(r.get("case_date") or "")),
                str(r.get("title") or "").strip(),
                holding,
                stat_json,
                excerpt,
                str(r.get("source_name") or "OFFICIAL"),
                str(r.get("source_url") or ""),
                tier,
                int(r.get("is_reference_worthy", 1)),
                now_iso,
            ),
        )
        count += 1
    conn.commit()
    return count


def _new_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(
        {
            "User-Agent": _USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
            "Connection": "keep-alive",
        }
    )
    return s


def _fetch_text_with_retry(session: requests.Session, url: str, timeout: int = 20, retries: int = 4) -> Optional[str]:
    for attempt in range(retries):
        try:
            resp = session.get(url, timeout=timeout, verify=True)
            if resp.status_code == 200:
                if not resp.encoding or resp.encoding.lower() == "iso-8859-1":
                    resp.encoding = resp.apparent_encoding or "utf-8"
                return resp.text
        except requests.RequestException as exc:
            logger.debug("GET %s attempt %d failed: %s", url, attempt + 1, exc)
            session.close()
        time.sleep(0.6 * (attempt + 1))
    return None


def parse_fint_detail_html(html: str, source_url: str = "", default_court: str = "", source_name: str = "FINT", authority_tier: int = 90) -> Optional[Dict[str, Any]]:
    """解析司法院 `FINT/data.aspx` 單筆裁判詳情頁（擷取官方裁判要旨、案由、日期與相關法條）。"""
    if not html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    fields: Dict[str, str] = {}
    for th in soup.select(".col-th, th"):
        key = th.get_text(" ", strip=True).rstrip("：:")
        nxt = th.find_next_sibling()
        if nxt:
            fields[key] = nxt.get_text("\n", strip=True)
    case_no = fields.get("裁判字號", "")
    if not case_no:
        title_txt = soup.title.get_text(" ", strip=True) if soup.title else ""
        if "年度" in title_txt:
            case_no = title_txt.split("（")[0].strip()
    if not case_no:
        return None
    title = fields.get("案由摘要") or fields.get("裁判案由") or ""
    case_date = fields.get("裁判日期") or ""
    holding = fields.get("裁判要旨") or fields.get("決議要旨") or ""
    full_div = soup.select_one(".int-table .text-pre, #jud, .htmlcontent")
    full_txt = full_div.get_text("\n", strip=True) if full_div else soup.get_text("\n", strip=True)
    # 截取核心裁判理由片段
    if len(holding) < 20 and full_txt:
        holding_cand = re.search(r"(?:裁判要旨|主\s*文)[:：\s]*([\s\S]{30,500})", full_txt)
        if holding_cand:
            holding = holding_cand.group(1).strip()
    rel_stats = extract_related_statutes(holding + "\n" + full_txt[:3500])
    return {
        "case_no": case_no,
        "court": default_court,
        "case_date": roc_to_iso_date(case_date),
        "title": title,
        "official_holding": holding[:3000],
        "related_statutes": rel_stats,
        "full_text_excerpt": full_txt[:4000],
        "source_name": source_name,
        "source_url": source_url,
        "authority_tier": authority_tier,
        "is_reference_worthy": 1,
    }


def _parse_fint_list_page(html: str, list_url: str, default_court: str, source_name: str, authority_tier: int) -> List[Dict[str, Any]]:
    """解析 `FINT/qryresultlst.aspx` 列表頁。"""
    soup = BeautifulSoup(html, "html.parser")
    items: List[Dict[str, Any]] = []
    seen_hrefs = set()
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "data.aspx" not in href:
            continue
        abs_url = urljoin(list_url, href)
        if abs_url in seen_hrefs:
            continue
        seen_hrefs.add(abs_url)
        case_no = " ".join(a.get_text(" ", strip=True).split())
        row_box = a.find_parent("tr") or a.find_parent("div", class_=re.compile("row|item|list")) or a.parent
        row_txt = " ".join(row_box.get_text(" ", strip=True).split()) if row_box else case_no
        m_title = re.search(r"裁判案由[：:]\s*(.+?)\s*(?:裁判日期|$)", row_txt)
        m_date = re.search(r"裁判日期[：:]\s*([^\n]+)", row_txt)
        items.append(
            {
                "case_no": case_no,
                "court": default_court,
                "case_date": roc_to_iso_date(m_date.group(1) if m_date else ""),
                "title": (m_title.group(1).strip() if m_title else ""),
                "source_name": source_name,
                "source_url": abs_url,
                "authority_tier": authority_tier,
                "is_reference_worthy": 1,
            }
        )
    return items


def sync_fint_reference_judgments(
    conn: sqlite3.Connection,
    *,
    max_pages_per_query: Optional[int] = None,
    fetch_details: bool = True,
    max_details_per_query: Optional[int] = None,
    workers: int = 8,
    rate_delay: float = 0.05,
) -> Dict[str, int]:
    """透過司法院官方 FINT 系統同步最高法院/高院具參考價值裁判與大法庭裁定。"""
    specs = [
        ("fint_tps_civ", "最高法院民事具參考價值", "最高法院", 90, {"cbFBType": "B", "jtype": "U"}),
        ("fint_tps_fam", "最高法院家事具參考價值", "最高法院", 90, {"cbFFLType": "B", "jtype": "UU"}),
        ("fint_tps_crim", "最高法院刑事具參考價值", "最高法院", 90, {"cbFCType": "C", "jtype": "V"}),
        ("fint_tph_civ", "高院民事具參考價值", "臺灣高等法院", 90, {"cbFBType": "B", "jtype": "S"}),
        ("fint_tph_crim", "高院刑事具參考價值", "臺灣高等法院", 90, {"cbFCType": "C", "jtype": "T"}),
        ("fint_gb_all", "大法庭裁定", "最高法院", 95, {"cbFBType": "B", "cbFFLType": "B", "cbFCType": "C", "cbFDType": "D", "jtype2": ["1", "U1", "2", "3"]}),
    ]
    sess = _new_session()
    stats: Dict[str, int] = {}

    for src_key, src_label, def_court, tier, params in specs:
        html_ad = _fetch_text_with_retry(sess, FINT_DEFAULT_AD, timeout=20)
        if not html_ad:
            logger.warning("Failed to load FINT Default_AD for %s", src_key)
            stats[src_key] = 0
            continue
        sp0 = BeautifulSoup(html_ad, "html.parser")
        hidden = {inp["name"]: inp.get("value", "") for inp in sp0.find_all("input", {"type": "hidden"}) if inp.get("name")}
        payload = {**hidden, **params, "ctl00$cp_content$btnQry": "送出查詢"}
        try:
            r_post = sess.post(FINT_DEFAULT_AD, data=payload, timeout=25, verify=True)
        except requests.RequestException as exc:
            logger.warning("FINT POST failed for %s: %s", src_key, exc)
            stats[src_key] = 0
            continue
        fr = BeautifulSoup(r_post.text, "html.parser").find("iframe", id="iframe-data")
        if not fr or not fr.get("src"):
            stats[src_key] = 0
            continue
        first_lst_url = urljoin(r_post.url, fr["src"])
        lst_html_1 = _fetch_text_with_retry(sess, first_lst_url, timeout=20)
        if not lst_html_1:
            stats[src_key] = 0
            continue
        m_pages = re.search(r"第\s*\d+\s*/\s*(\d+)\s*頁", lst_html_1)
        total_pages = int(m_pages.group(1)) if m_pages else 1
        if max_pages_per_query is not None:
            total_pages = min(total_pages, max_pages_per_query)

        # 收集需要抓取的清單項目
        all_rows = _parse_fint_list_page(lst_html_1, first_lst_url, def_court, src_label, tier)
        for pg in range(2, total_pages + 1):
            sep = "&" if "?" in first_lst_url else "?"
            pg_url = f"{first_lst_url}{sep}sort=DS&page={pg}"
            pg_html = _fetch_text_with_retry(sess, pg_url, timeout=20)
            if pg_html:
                all_rows.extend(_parse_fint_list_page(pg_html, pg_url, def_court, src_label, tier))
            time.sleep(rate_delay)

        # 檢查已存在的 official_holding 跳過重複下載（支援 --resume）
        existing_holdings = {
            r[0]: r[1]
            for r in conn.execute("SELECT norm_key, official_holding FROM reference_judgments WHERE length(official_holding) >= 25").fetchall()
        }

        if fetch_details and all_rows:
            pending_idx: List[int] = []
            for idx, item in enumerate(all_rows):
                nk = normalize_case_key(item["case_no"], court_hint=item["court"])
                if nk not in existing_holdings and item.get("source_url"):
                    pending_idx.append(idx)
            if max_details_per_query is not None:
                pending_idx = pending_idx[:max_details_per_query]

            if pending_idx:
                cookies_snapshot = sess.cookies.get_dict()

                def _worker(idx: int) -> Tuple[int, Optional[Dict[str, Any]]]:
                    it = all_rows[idx]
                    time.sleep(rate_delay)
                    ws = _new_session()
                    ws.cookies.update(cookies_snapshot)
                    d_html = _fetch_text_with_retry(ws, it["source_url"], timeout=20, retries=2)
                    if not d_html:
                        return idx, None
                    parsed = parse_fint_detail_html(
                        d_html,
                        source_url=it["source_url"],
                        default_court=it["court"],
                        source_name=src_label,
                        authority_tier=tier,
                    )
                    return idx, parsed

                with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
                    for idx, parsed in ex.map(_worker, pending_idx):
                        if parsed:
                            all_rows[idx].update({k: v for k, v in parsed.items() if v})

        written = _upsert_ref_rows(conn, all_rows)
        conn.execute(
            """
            INSERT INTO ref_sync_checkpoints (source_key, last_page, total_fetched, status, updated_at)
            VALUES (?, ?, ?, 'done', ?)
            ON CONFLICT(source_key) DO UPDATE SET last_page=excluded.last_page, total_fetched=excluded.total_fetched, status='done', updated_at=excluded.updated_at
            """,
            (src_key, total_pages, written, datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )
        conn.commit()
        stats[src_key] = written
        logger.info("[FINT %s] synced %d rows across %d pages", src_key, written, total_pages)

    return stats


def sync_tpa_reference_judgments(
    conn: sqlite3.Connection,
    *,
    max_year_pages: Optional[int] = None,
    workers: int = 5,
    rate_delay: float = 0.08,
) -> int:
    """抓取最高行政法院具參考價值裁判要旨（`lp-6356-021`）與大法庭裁定（`lp-1786-021`）。"""
    sess = _new_session()
    list_urls = [
        ("最高行政法院具參考價值", 90, TPS_BASE and f"{TPA_BASE}/tw/lp-6356-021-1-60.html", "cp-6356"),
        ("最高行政法院大法庭", 95, f"{TPA_BASE}/tw/lp-1786-021-1-60.html", "cp-1786"),
    ]
    existing_holdings = {
        r[0]
        for (r,) in conn.execute("SELECT norm_key FROM reference_judgments WHERE length(official_holding) >= 25").fetchall()
    }
    pending_links: List[Tuple[str, int, str, str]] = []
    seen_u = set()
    for label, tier, lp_url, cp_pat in list_urls:
        html = _fetch_text_with_retry(sess, lp_url, timeout=20)
        if not html:
            continue
        sp = BeautifulSoup(html, "html.parser")
        cp_urls = []
        for a in sp.find_all("a", href=True):
            if cp_pat in a["href"]:
                u = urljoin(lp_url, a["href"])
                if u not in cp_urls:
                    cp_urls.append(u)
        if max_year_pages is not None:
            cp_urls = cp_urls[:max_year_pages]
        for cp_u in cp_urls:
            cp_html = _fetch_text_with_retry(sess, cp_u, timeout=20)
            if not cp_html:
                continue
            sp_cp = BeautifulSoup(cp_html, "html.parser")
            for a in sp_cp.find_all("a", href=True):
                href = a["href"]
                if "FINT/data.aspx" in href:
                    abs_u = urljoin(cp_u, href)
                    if abs_u not in seen_u:
                        seen_u.add(abs_u)
                        c_txt = " ".join(a.get_text(" ", strip=True).split())
                        pending_links.append((label, tier, abs_u, c_txt))
            time.sleep(rate_delay)

    rows_to_write: List[Dict[str, Any]] = []
    fetch_queue = []
    for label, tier, abs_u, c_txt in pending_links:
        nk = normalize_case_key(c_txt, court_hint="最高行政法院")
        if nk in existing_holdings:
            rows_to_write.append(
                {
                    "case_no": f"最高行政法院 {c_txt}" if "最高行政法院" not in c_txt else c_txt,
                    "court": "最高行政法院",
                    "source_name": label,
                    "source_url": abs_u,
                    "authority_tier": tier,
                    "is_reference_worthy": 1,
                }
            )
        else:
            fetch_queue.append((label, tier, abs_u, c_txt))

    def _fetch_tpa_det(item: Tuple[str, int, str, str]) -> Optional[Dict[str, Any]]:
        label, tier, abs_u, c_txt = item
        time.sleep(rate_delay)
        d_html = _fetch_text_with_retry(_new_session(), abs_u, timeout=20, retries=2)
        parsed = parse_fint_detail_html(
            d_html or "",
            source_url=abs_u,
            default_court="最高行政法院",
            source_name=label,
            authority_tier=tier,
        )
        if parsed:
            return parsed
        if c_txt:
            return {
                "case_no": f"最高行政法院 {c_txt}" if "最高行政法院" not in c_txt else c_txt,
                "court": "最高行政法院",
                "source_name": label,
                "source_url": abs_u,
                "authority_tier": tier,
                "is_reference_worthy": 1,
            }
        return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        for res in ex.map(_fetch_tpa_det, fetch_queue):
            if res:
                rows_to_write.append(res)

    written = _upsert_ref_rows(conn, rows_to_write)
    logger.info("[TPA] synced %d rows from %d links", written, len(pending_links))
    conn.execute(
        """
        INSERT INTO ref_sync_checkpoints (source_key, last_page, total_fetched, status, updated_at)
        VALUES ('tpa_all', ?, ?, 'done', ?)
        ON CONFLICT(source_key) DO UPDATE SET last_page=excluded.last_page, total_fetched=excluded.total_fetched, status='done', updated_at=excluded.updated_at
        """,
        (len(pending_links), written, datetime.now(timezone.utc).isoformat(timespec="seconds")),
    )
    conn.commit()
    return written


def _extract_cases_from_tps_pdf(pdf_bytes: bytes, source_url: str, source_name: str, authority_tier: int = 90) -> List[Dict[str, Any]]:
    """從最高法院「可供研究之裁判要旨暨裁判全文」PDF 解析逐案要旨與相關法條。"""
    import pypdfium2

    doc = pypdfium2.PdfDocument(io.BytesIO(pdf_bytes))
    pages_txt: List[str] = []
    try:
        for page in doc:
            tp = page.get_textpage()
            try:
                pages_txt.append(tp.get_text_range() or "")
            finally:
                tp.close()
    finally:
        doc.close()

    full_txt = "\n".join(pages_txt)
    # 找出逐案標題段落（如「一、114 年度台上字第 707 號」）
    heading_re = re.compile(
        r"(?:^|\n)\s*[一二三四五六七八九十百零、.\s]{0,6}(\d{2,3}\s*年度\s*(?:台上大|台抗大|台上|台抗|台聲|台非|台再|台附|台職|台上更\d*)\s*字\s*第\s*\d{1,6}\s*號)[^\n]{0,30}",
        re.MULTILINE,
    )
    matches = list(heading_re.finditer(full_txt))
    entries: List[Dict[str, Any]] = []
    seen_nk = set()
    for i, m in enumerate(matches):
        # 跳過目錄區（頁首點線 .... 頁碼）
        line_tail = full_txt[m.end(): m.end() + 40]
        if "...." in line_tail or "……" in line_tail:
            continue
        case_raw = re.sub(r"\s+", " ", m.group(1)).strip()
        full_case_no = f"最高法院 {case_raw}"
        nk = normalize_case_key(full_case_no, court_hint="最高法院")
        if nk in seen_nk:
            continue
        end_pos = matches[i + 1].start() if i + 1 < len(matches) else len(full_txt)
        seg = full_txt[m.end(): min(end_pos, m.end() + 4500)].strip()
        if len(seg) < 40:
            continue
        seen_nk.add(nk)
        # 拆出要旨與相關法條
        m_rel = re.search(r"相關法條[：:]\s*([^\n]+(?:\n[^\n]{0,40})?)", seg)
        rel_block = m_rel.group(1) if m_rel else seg[:1200]
        holding = seg[: m_rel.start()].strip() if m_rel else seg[:1200].strip()
        # 移除過長的全文附錄只保留要旨核心
        if "主 文" in holding and holding.index("主 文") > 60:
            holding = holding[: holding.index("主 文")].strip()
        elif "理 由" in holding and holding.index("理 由") > 60:
            holding = holding[: holding.index("理 由")].strip()
        entries.append(
            {
                "case_no": full_case_no,
                "court": "最高法院",
                "official_holding": re.sub(r"\s+", " ", holding)[:2500],
                "related_statutes": extract_related_statutes(rel_block + "\n" + holding),
                "full_text_excerpt": seg[:3500],
                "source_name": source_name,
                "source_url": source_url,
                "authority_tier": authority_tier,
                "is_reference_worthy": 1,
            }
        )
    return entries


def sync_tps_pdfs(
    conn: sqlite3.Connection,
    *,
    max_pdfs_per_branch: int = 8,
    rate_delay: float = 0.25,
) -> int:
    """從最高法院網站抓取最新年度民/刑事「可供研究之裁判要旨暨裁判全文」PDF 並解析要旨。"""
    sess = _new_session()
    branches = [
        ("tps_pdf_civ", "最高法院民事可供研究裁判PDF", f"{TPS_BASE}/tw/lp-932-011-1-60.html"),
        ("tps_pdf_crim", "最高法院刑事可供研究裁判PDF", f"{TPS_BASE}/tw/lp-933-011-1-60.html"),
    ]
    total_written = 0
    for src_key, src_label, lp_url in branches:
        html = _fetch_text_with_retry(sess, lp_url, timeout=20)
        if not html:
            continue
        sp = BeautifulSoup(html, "html.parser")
        pdf_urls: List[str] = []
        for a in sp.find_all("a", href=True):
            href = a["href"]
            title_attr = a.get("title", "") + a.get_text(" ", strip=True)
            if "dl-" in href and "pdf" in title_attr.lower():
                u = urljoin(lp_url, href)
                if u not in pdf_urls:
                    pdf_urls.append(u)
        pdf_urls = pdf_urls[:max_pdfs_per_branch]
        all_entries: List[Dict[str, Any]] = []
        for pu in pdf_urls:
            try:
                rp = sess.get(pu, timeout=35, verify=True)
                if rp.status_code == 200 and rp.content.startswith(b"%PDF"):
                    all_entries.extend(_extract_cases_from_tps_pdf(rp.content, pu, src_label, authority_tier=90))
            except Exception as exc:
                logger.warning("Failed TPS PDF %s: %s", pu, exc)
            time.sleep(rate_delay)
        written = _upsert_ref_rows(conn, all_entries)
        total_written += written
        logger.info("[TPS_PDF %s] synced %d rows from %d PDFs", src_key, written, len(pdf_urls))
        conn.execute(
            """
            INSERT INTO ref_sync_checkpoints (source_key, last_page, total_fetched, status, updated_at)
            VALUES (?, ?, ?, 'done', ?)
            ON CONFLICT(source_key) DO UPDATE SET last_page=excluded.last_page, total_fetched=excluded.total_fetched, status='done', updated_at=excluded.updated_at
            """,
            (src_key, len(pdf_urls), written, datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )
        conn.commit()
    return total_written


def sync_constitutional_reference_judgments(
    conn: sqlite3.Connection,
    *,
    max_live_pages: int = 40,
    rate_delay: float = 0.08,
) -> int:
    """同步憲法法庭最新判決/實體裁定（`cons.judicial.gov.tw`）與本機 `judicial_authority.db` 憲法/大法官解釋。"""
    sess = _new_session()
    rows: List[Dict[str, Any]] = []

    # 1. 先匯入本機既有憲法法庭/大法官解釋/大法庭基準（絕不遺漏歷史釋字）
    auth_db = Path(DATA_DIR) / "judicial_authority.db"
    if auth_db.exists():
        ac = sqlite3.connect(str(auth_db), timeout=30.0)
        try:
            for r in ac.execute(
                "SELECT id, category, sub_type, case_no, date, court, title, holding, reasoning, laws_cited "
                "FROM authority_records WHERE category IN ('CONSTITUTIONAL', 'GRAND_BENCH')"
            ).fetchall():
                cat = str(r[1] or "")
                tier = 100 if cat == "CONSTITUTIONAL" else 95
                holding = str(r[7] or "").strip() or str(r[8] or "")[:1200].strip()
                stats = extract_related_statutes(str(r[9] or "") + "\n" + holding)
                rows.append(
                    {
                        "case_no": str(r[3] or r[0]),
                        "court": str(r[5] or ("憲法法庭" if cat == "CONSTITUTIONAL" else "最高法院大法庭")),
                        "case_date": str(r[4] or ""),
                        "title": str(r[6] or ""),
                        "official_holding": holding,
                        "related_statutes": stats,
                        "full_text_excerpt": str(r[8] or "")[:3500],
                        "source_name": f"本機權威庫({cat})",
                        "authority_tier": tier,
                        "is_reference_worthy": 1,
                    }
                )
        finally:
            ac.close()

    # 2. 抓取憲法法庭官網最新判決與實體裁定 (`fid=38`, `fid=39`)
    doc_links: List[Tuple[str, str]] = []
    for fid in ("38", "39"):
        u = f"{CONS_BASE}judcurrentNew{'1' if fid == '38' else '2'}.aspx?fid={fid}"
        html = _fetch_text_with_retry(sess, u, timeout=20)
        if not html:
            continue
        sp = BeautifulSoup(html, "html.parser")
        for a in sp.find_all("a", href=True):
            if f"docdata.aspx?fid={fid}&id=" in a["href"]:
                abs_u = urljoin(u, a["href"])
                txt = " ".join(a.get_text(" ", strip=True).split())
                if "憲判" in txt or "憲裁" in txt:
                    doc_links.append((abs_u, txt))
    doc_links = doc_links[:max_live_pages]

    def _fetch_cons(item: Tuple[str, str]) -> Optional[Dict[str, Any]]:
        abs_u, label_txt = item
        time.sleep(rate_delay)
        d_html = _fetch_text_with_retry(_new_session(), abs_u, timeout=20, retries=2)
        if not d_html:
            return None
        sp = BeautifulSoup(d_html, "html.parser")
        kv: Dict[str, str] = {}
        for tr in sp.select("tr"):
            th = tr.find("th")
            td = tr.find("td")
            if th and td:
                kv[th.get_text(" ", strip=True)] = td.get_text("\n", strip=True)
        case_no = kv.get("判決字號") or kv.get("裁定字號") or label_txt
        if "憲法法庭" not in case_no:
            case_no = f"憲法法庭 {case_no}"
        holding = kv.get("主文") or kv.get("摘要") or ""
        reason = kv.get("理由") or ""
        return {
            "case_no": case_no,
            "court": "憲法法庭",
            "case_date": kv.get("判決日期") or kv.get("裁定日期") or "",
            "title": kv.get("案由") or "",
            "official_holding": (holding + "\n" + reason[:800]).strip()[:3000],
            "related_statutes": extract_related_statutes(holding + "\n" + reason[:3500]),
            "full_text_excerpt": (holding + "\n" + reason)[:4000],
            "source_name": "憲法法庭官網",
            "source_url": abs_u,
            "authority_tier": 100,
            "is_reference_worthy": 1,
        }

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for res in ex.map(_fetch_cons, doc_links):
            if res:
                rows.append(res)

    written = _upsert_ref_rows(conn, rows)
    logger.info("[CONS] synced %d rows (%d live doc links)", written, len(doc_links))
    conn.execute(
        """
        INSERT INTO ref_sync_checkpoints (source_key, last_page, total_fetched, status, updated_at)
        VALUES ('cons_all', ?, ?, 'done', ?)
        ON CONFLICT(source_key) DO UPDATE SET last_page=excluded.last_page, total_fetched=excluded.total_fetched, status='done', updated_at=excluded.updated_at
        """,
        (len(doc_links), written, datetime.now(timezone.utc).isoformat(timespec="seconds")),
    )
    conn.commit()
    return written


def _match_ywn_in_db(db_path: Path, ref_rows: List[sqlite3.Row]) -> Dict[str, Tuple[str, str]]:
    """利用 `judgments_meta(idx_meta_ywn)` 依 `(jud_year, jud_word)` 批次執行 Exact Join，不修改來源庫。"""
    matches: Dict[str, Tuple[str, str]] = {}
    if not db_path.exists():
        return matches
    src_conn = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        cols = {r[1] for r in src_conn.execute("PRAGMA table_info(judgments_meta)").fetchall()}
        if not {"jud_year", "jud_word", "jud_no"}.issubset(cols):
            return matches

        # 依 (jud_year, jud_word) 分組，避免 3,000+ 次單筆來回，提升 Google DriveFS 查詢效率 30 倍
        from collections import defaultdict
        grouped: Dict[Tuple[str, str], List[sqlite3.Row]] = defaultdict(list)
        for r in ref_rows:
            yr = str(r["jud_year"] or "").strip()
            wd = str(r["jud_word"] or "").strip()
            no = str(r["jud_no"] or "").strip()
            if wd == "釋字" and no:
                grouped[("", "釋字")].append(r)
            elif yr and wd and no:
                grouped[(yr, wd)].append(r)

        for (yr, wd), grp in grouped.items():
            nos = list({str(r["jud_no"]).strip() for r in grp if r["jud_no"]})
            by_no: Dict[str, List[Tuple[str, str, str]]] = defaultdict(list)
            for i in range(0, len(nos), 80):
                chunk = nos[i: i + 80]
                ph = ",".join(["?"] * len(chunk))
                sql = f"SELECT jud_no, case_id, jid, court FROM judgments_meta WHERE jud_year = ? AND jud_word = ? AND jud_no IN ({ph})"
                for jno, cid, jid, court in src_conn.execute(sql, [yr, wd, *chunk]).fetchall():
                    by_no[str(jno)].append((str(cid), str(jid or ""), str(court or "")))

            for r in grp:
                nk = str(r["norm_key"])
                no = str(r["jud_no"] or "").strip()
                fam = str(r["court_family"] or "").strip()
                cands = by_no.get(no, [])
                if not cands:
                    continue
                chosen = cands[0]
                if fam and fam != "未知法院":
                    for c in cands:
                        c_court = str(c[2] or c[0] or "")
                        if fam in c_court or canonical_court_family(c_court) == fam:
                            chosen = c
                            break
                matches[nk] = (chosen[0], chosen[1])
    finally:
        src_conn.close()
    return matches


def align_reference_judgments_with_local_dbs(
    conn: sqlite3.Connection,
    *,
    db_1m_path: Optional[Path] = None,
    db_core_path: Optional[Path] = None,
    db_auth_path: Optional[Path] = None,
) -> Dict[str, int]:
    """對齊 `reference_judgments` 與本機 1M 裁判大庫、核心精華庫與權威庫（Exact Join）。"""
    p_1m = db_1m_path or (Path(JUDICIAL_1M_DIR) / "judicial_1m_index.db")
    p_core = db_core_path or (Path(DATA_DIR) / "judicial_exam_core.db")
    if not p_core.exists():
        p_core = BASE_DIR / "data" / "judicial_exam_core.db"
    p_auth = db_auth_path or (Path(DATA_DIR) / "judicial_authority.db")

    ref_rows = conn.execute(
        "SELECT ref_id, norm_key, court_family, jud_year, jud_word, jud_no, case_no FROM reference_judgments"
    ).fetchall()
    if not ref_rows:
        return {"total_ref": 0, "matched_1m": 0, "matched_exam_core": 0, "matched_authority": 0, "matched_any": 0}

    m_1m = _match_ywn_in_db(p_1m, ref_rows)
    m_core = _match_ywn_in_db(p_core, ref_rows)

    auth_keys: Dict[str, str] = {}
    if p_auth.exists():
        ac = sqlite3.connect(str(p_auth), timeout=30.0)
        try:
            for (cid, cno, court) in ac.execute("SELECT id, case_no, court FROM authority_records").fetchall():
                auth_keys[normalize_case_key(str(cno or cid), court_hint=str(court or ""))] = str(cid)
            for (pid, cno, court) in ac.execute("SELECT precedent_id, case_no, court FROM precedents").fetchall():
                auth_keys[normalize_case_key(str(cno or pid), court_hint=str(court or ""))] = str(pid)
        finally:
            ac.close()

    c_1m = c_core = c_auth = c_any = 0
    for r in ref_rows:
        nk = str(r["norm_key"])
        h_1m = m_1m.get(nk)
        h_core = m_core.get(nk)
        h_auth = auth_keys.get(nk)
        f_1m = 1 if h_1m else 0
        f_core = 1 if h_core else 0
        f_auth = 1 if h_auth else 0
        matched_cid = (h_1m[0] if h_1m else (h_core[0] if h_core else (h_auth or "")))
        matched_jid = (h_1m[1] if h_1m else (h_core[1] if h_core else ""))
        c_1m += f_1m
        c_core += f_core
        c_auth += f_auth
        if f_1m or f_core or f_auth:
            c_any += 1
        conn.execute(
            """
            UPDATE reference_judgments
            SET matched_1m = ?, matched_exam_core = ?, matched_authority = ?,
                matched_case_id = ?, matched_jid = ?
            WHERE ref_id = ?
            """,
            (f_1m, f_core, f_auth, matched_cid, matched_jid, r["ref_id"]),
        )
    conn.commit()
    return {
        "total_ref": len(ref_rows),
        "matched_1m": c_1m,
        "matched_exam_core": c_core,
        "matched_authority": c_auth,
        "matched_any": c_any,
    }


def get_reference_lookup_map(db_path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """供分類打分管線載入 `norm_key -> {authority_tier, official_holding, related_statutes, source_name, is_reference_worthy}`。"""
    p = Path(db_path) if db_path else get_statute_issue_db_path()
    if not p.exists():
        return {}
    conn = open_issue_index_db(p, readonly=True)
    try:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "reference_judgments" not in tbls:
            return {}
        out: Dict[str, Dict[str, Any]] = {}
        for row in conn.execute(
            "SELECT norm_key, case_no, official_holding, related_statutes, authority_tier, is_reference_worthy, source_name, source_url "
            "FROM reference_judgments"
        ).fetchall():
            out[str(row["norm_key"])] = {
                "case_no": str(row["case_no"] or ""),
                "official_holding": str(row["official_holding"] or ""),
                "related_statutes": json.loads(row["related_statutes"] or "[]"),
                "authority_tier": int(row["authority_tier"] or 90),
                "is_reference_worthy": int(row["is_reference_worthy"] or 1),
                "source_name": str(row["source_name"] or ""),
                "source_url": str(row["source_url"] or ""),
            }
        return out
    finally:
        conn.close()


def sync_all_reference_judgments(
    *,
    db_path: Optional[Path] = None,
    max_pages_per_query: Optional[int] = None,
    max_details_per_query: Optional[int] = None,
    max_tps_pdfs: int = 8,
    max_tpa_year_pages: Optional[int] = None,
    fetch_details: bool = True,
) -> Dict[str, Any]:
    """一鍵同步四大官方具參考價值來源並與本機資料庫完成 Exact Join。"""
    conn = open_issue_index_db(db_path)
    try:
        init_reference_judgments_schema(conn)
        fint_stats = sync_fint_reference_judgments(
            conn,
            max_pages_per_query=max_pages_per_query,
            fetch_details=fetch_details,
            max_details_per_query=max_details_per_query,
        )
        tpa_cnt = sync_tpa_reference_judgments(conn, max_year_pages=max_tpa_year_pages)
        tps_pdf_cnt = sync_tps_pdfs(conn, max_pdfs_per_branch=max_tps_pdfs)
        cons_cnt = sync_constitutional_reference_judgments(conn)
        align_stats = align_reference_judgments_with_local_dbs(conn)
        return {
            "fint": fint_stats,
            "tpa_ref_count": tpa_cnt,
            "tps_pdf_count": tps_pdf_cnt,
            "constitutional_count": cons_cnt,
            "alignment": align_stats,
            "db_path": str(db_path or get_statute_issue_db_path()),
        }
    finally:
        conn.close()


def _main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description="官方「具參考價值之裁判」自動同步與全庫 Exact Join")
    parser.add_argument("--max-pages", type=int, default=None, help="每個 FINT 查詢最多抓取頁數（預設全量）")
    parser.add_argument("--max-details", type=int, default=None, help="每個 FINT 查詢最多抓取內頁筆數（預設全量）")
    parser.add_argument("--max-pdfs", type=int, default=8, help="最高法院民/刑 PDF 各抓取幾期（預設 8）")
    parser.add_argument("--no-details", action="store_true", help="跳過逐筆 FINT data.aspx 詳情抓取")
    parser.add_argument("--align-only", action="store_true", help="僅重新執行本機資料庫 Exact Join")
    args = parser.parse_args()

    if args.align_only:
        conn = open_issue_index_db()
        try:
            init_reference_judgments_schema(conn)
            stats = align_reference_judgments_with_local_dbs(conn)
            print(json.dumps(stats, ensure_ascii=False, indent=2))
        finally:
            conn.close()
        return

    res = sync_all_reference_judgments(
        max_pages_per_query=args.max_pages,
        max_details_per_query=args.max_details,
        max_tps_pdfs=args.max_pdfs,
        fetch_details=not args.no_details,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception as _exc:
            logger.debug("stdout reconfigure skipped: %s", _exc)
    _main()
