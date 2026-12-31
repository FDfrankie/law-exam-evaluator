# -*- coding: utf-8 -*-
"""
engines/judgment_classifier.py
==============================
LawExamData v5.0 潔淨五階段裁判分類打分與資料庫重建引擎：
- Stage 1: 法院／案號法域硬隔離 (`constitutional`, `admin`, `criminal`, `civil`)
- Stage 2: 寫入期強制實存白名單法條抽取 (`engines.statute_registry`，案號數字隔離 + 51,450 條實存驗證)
- Stage 3: **僅從物理分離之 `canonical_issues` 選標籤**（絕不讀取 `user_note_chunks` 或合成樣板）
- Stage 4: 嚴格 `is_substantive_holding` 判定（區分實質法理 vs 純程序／裁判費／撤回裁定）
- Stage 5: 分層權威排序 (`100 憲判/釋字 > 95 大法庭/決議 > 90 官方具參考價值 > 80 最高 > 60 高院 > 40 地院`)

同時提供運行期共用查詢 API（三代表挑選、六法爭點＋獨立個人筆記融合查詢、FTS5 雙向搜尋）。
"""

from __future__ import annotations

import json
import logging
import math
import random
import re
import sqlite3
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from config import DATA_DIR
from engines.statute_registry import (
    extract_grounded_statutes,
    get_statute_registry,
    normalize_article_no,
    normalize_canonical_law,
    repair_truncated_law_name,
)
from engines.storage_manager import open_sqlite_ro, temp_staged_sqlite_build
from engines.taxonomy_registry import (
    build_canonical_issues_list,
    is_clean_canonical_title,
    link_notes_to_canonical_issues,
    load_user_note_chunks,
)

logger = logging.getLogger(__name__)

# ==============================================================================
# Stage 1 / 4 / 5 規則常數
# ==============================================================================
_CRIMINAL_LAWS = (
    "刑法", "中華民國刑法", "刑事訴訟法", "毒品危害防制條例", "槍砲彈藥刀械管制條例",
    "懲治走私條例", "洗錢防制法", "藥事法", "貪污治罪條例", "組織犯罪防制條例",
)
_CIVIL_LAWS = (
    "民法", "民事訴訟法", "家事事件法", "強制執行法", "公司法", "證券交易法", "票據法",
    "保險法", "消費者保護法", "破產法", "涉外民事法律適用法", "勞動基準法", "土地法",
)
_ADMIN_LAWS = (
    "行政程序法", "行政訴訟法", "訴願法", "行政罰法", "行政執行法", "國家賠償法",
    "公務員懲戒法", "稅捐稽徵法", "所得稅法", "土地稅法", "房屋稅條例", "都市計畫法",
    "建築法", "政府採購法", "人類免疫缺乏病毒傳染防治及感染者權益保障條例",
)
_CONST_LAWS = ("中華民國憲法", "中華民國憲法增修條文", "憲法訴訟法", "司法院大法官審理案件法")

_FAKE_CASE_RE = re.compile(r"(?:_sample_|^核實實務判決_|^mock_|^dummy_|^test_case_|^憲法法庭判決_\d+$)", re.I)
_SYNTHETIC_PROMPT_RE = re.compile(r"^你是一位(?:憲法|民法|刑法|公法|商法|司律)")

_DISPOSITION_ONLY_RE = re.compile(
    r"(?:^|\s|一、|二、)(?:被告.{0,25}給付原告|原判決(?:及第一審判決)?關於.{0,120}(?:廢棄|駁回|發回)|"
    r"訴願決定.{0,100}撤銷|原處分.{0,100}撤銷|"
    r"本件(?:聲請|關於.{0,30})?不受理|上訴駁回|抗告駁回|聲請駁回|暫時處分之聲請駁回|"
    r"第二審訴訟費用.{0,60}負擔|訴訟費用.{0,40}負擔|"
    r"查本\s*件訴訟標的(?:金\s*額|價\s*額)核定為|應徵第[一二三]審裁判費|未繳納裁判費|補繳裁判費|"
    r"核定訴訟標的價額)"
)
_SUBSTANTIVE_REASON_RE = re.compile(
    r"(?:次?按(?!(?:年息|週年|月給付|比例計算|日計算))|惟查|蓋|要之|係指|意旨|立法目的|法理|"
    r"比例原則|信賴保護|法律保留|正當法律程序|類推適用|目的性限縮|構成要件|違法性|有責性|"
    r"因果關係|舉證責任|權力分立|平等原則|罪刑法定|不當得利|背於善良風俗|侵權行為|"
    r"無權處分|善意取得|交互詰問|再審之要件|行政處分|溯及力|制度性保障|定有明文|自得(?:依|請求|提起))"
)
_FEE_ONLY_RE = re.compile(r"(?:訴訟標的價額|訴訟標的金額|核定裁判費|補繳裁判費|應徵第[一二三]審裁判費)")
_OLD_BOILERPLATE_PREFIX_RE = re.compile(
    r"(?:【(?:案件)?爭執主題】：[^\n。]*。?\s*(?:涉及主管機關法定構成要件、權利義務歸屬與法條涵攝折衝。?)?\s*"
    r"|【爭點主題】：[^\n。]*。?\s*(?:本案核心在於事實涵攝、法律效果判定及實務見解適用。?)?\s*)+"
)
_LEADING_COURT_HDR_RE = re.compile(
    r"^(?:臺灣[^\d]{2,12}法院|智慧財產及商業法院|最高行政法院|最高法院)\s*(?:民事|刑事|行政)?\s*(?:判決|裁定)\s*\d{2,3}\s*年度?[^\s]{1,14}字\s*第\s*\d+\s*號\s*"
)


def strip_boilerplate_summary(text: str) -> str:
    """徹底剝除舊版合成罐頭前綴（`【案件爭執主題】`、`【爭點主題】`）與重複法院案號抬頭。"""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    s = _OLD_BOILERPLATE_PREFIX_RE.sub("", s).strip()
    s = _LEADING_COURT_HDR_RE.sub("", s).strip()
    return s


_STOP_FTS_TOKENS = {"的", "之", "於", "與", "或", "及", "其", "該", "為", "是", "在", "由", "被", "依", "按", "就"}


def detect_case_domain(court: str, case_id: str, text: str = "") -> str:
    c = f"{court} {case_id}"
    if any(k in c for k in ("憲法法庭", "大法官", "釋字", "憲判", "憲裁", "憲暫裁")):
        return "constitutional"
    if any(k in c for k in ("行政法院", "最高行政", "高行", "懲戒法院")):
        return "admin"
    if any(k in c for k in ("刑事判決", "刑事裁定", "台非", "上訴字", "上易字", "簡字", "交簡", "易字", "訴緝", "附民")):
        if "民事" not in c:
            return "criminal"
    if any(k in c for k in ("民事判決", "民事裁定", "台上大", "台抗大", "台上字", "台簡抗", "家訴", "家上", "重簡", "小上")):
        if "刑事" not in c and "刑庭" not in c:
            return "civil"
    if "刑事" in c or "台非" in c:
        return "criminal"
    if "民事" in c:
        return "civil"
    t = str(text or "")[:300]
    if any(k in t for k in ("公訴人", "被告因", "有期徒刑", "拘役", "罰金", "檢察官")):
        return "criminal"
    if any(k in t for k in ("訴願決定", "原處分", "行政處分", "撤銷訴訟")):
        return "admin"
    return "civil"


def detect_law_domain(law_name: str) -> str:
    lw = normalize_canonical_law(law_name, for_display=False)
    if any(k in lw for k in _CONST_LAWS):
        return "constitutional"
    if any(k in lw for k in _ADMIN_LAWS):
        return "admin"
    if any(k in lw for k in _CRIMINAL_LAWS):
        return "criminal"
    if any(k in lw for k in _CIVIL_LAWS):
        return "civil"
    return "other"


def detect_issue_domain(issue: Dict[str, Any]) -> str:
    subj = str(issue.get("subject") or "")
    title = str(issue.get("title") or "")
    if any(k in subj for k in ("憲法",)) or any(k in title for k in ("違憲", "憲判", "憲訴法", "釋字")):
        return "constitutional"
    if any(k in subj for k in ("行政", "公法", "稅法")):
        return "admin"
    if any(k in subj for k in ("刑訴", "刑事訴訟", "刑法", "刑總", "刑分")):
        return "criminal"
    if any(k in subj for k in ("民法", "民總", "債", "物權", "身分", "民訴", "民事訴訟", "商事", "公司", "證交", "票據", "保險", "勞動")):
        return "civil"
    return "other"


def is_domain_compatible(case_domain: str, issue_domain: str) -> bool:
    if case_domain == "other" or issue_domain == "other":
        return True
    if case_domain == issue_domain:
        return True
    # 憲法法庭判決可跨審民／刑／行法規範
    if case_domain == "constitutional":
        return True
    # 民事／刑事爭議得併觸憲法基本權（如強制道歉、強制抽血）
    if issue_domain == "constitutional":
        return True
    # 行政法院偶涉民法不當得利／時效或行政罰法一行為不二罰
    return False


_PROC_DISMISS_HEAD_RE = re.compile(
    r"(?:本件(?:聲請|關於.{0,40})?不受理|聲請不受理|均不受理|顯無理由|程序不合|應不受理|暫時處分之聲請駁回)"
)
_CONST_DOCTRINAL_SUBSTANTIVE_RE = re.compile(
    r"(?:暫時處分|急迫必要性|難以回復之重大損害|重要程序法理|受理標準|基本權利之保護義務|權力分立界限|憲法原則之闡釋)"
)


def is_constitutional_procedural_dismissal(case_id: str, text: str = "") -> bool:
    """判定是否為憲法法庭程序不受理裁定（`憲裁字` / `憲暫裁` 或開頭即「本件不受理」）。"""
    cid = str(case_id or "")
    head = re.sub(r"\s+", "", str(text or ""))[:220]
    is_const_ruling = ("憲裁" in cid or "憲暫裁" in cid or "審裁" in cid)
    has_dismiss_head = bool(_PROC_DISMISS_HEAD_RE.search(head))
    if is_const_ruling:
        # 僅在無明確「本件不受理」開頭且具實質重要程序/暫時處分法理時才排除於純程序不受理外
        if has_dismiss_head:
            return True
        if not _CONST_DOCTRINAL_SUBSTANTIVE_RE.search(text or ""):
            return True
    elif ("憲法法庭" in cid or "憲" in cid) and has_dismiss_head and "憲判" not in cid and "釋字" not in cid:
        return True
    return False


def is_substantive_legal_holding(
    text: str,
    *,
    is_ref: int = 0,
    auth_score: float = 40.0,
    case_id: str = "",
) -> bool:
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(t) < 28:
        return False
    # P47：憲裁字／憲暫裁程序不受理裁定強制標記為非實質核心 (0)
    if is_constitutional_procedural_dismissal(case_id, t):
        return False
    if _PROC_DISMISS_HEAD_RE.search(t[:80]) and not _CONST_DOCTRINAL_SUBSTANTIVE_RE.search(t):
        return False
    # 單純訴訟標的價額／裁判費裁定，即使高院或最高法院也屬程序裁定
    if _FEE_ONLY_RE.search(t) and len(t) < 260 and not re.search(r"(?:法理|比例原則|信賴保護|構成要件|訴訟標的理論)", t):
        return False
    if _DISPOSITION_ONLY_RE.search(t[:180]) and not _SUBSTANTIVE_REASON_RE.search(t):
        return False
    if _SUBSTANTIVE_REASON_RE.search(t) and len(t) >= 30:
        return True
    if is_ref and len(t) >= 60 and not _DISPOSITION_ONLY_RE.search(t[:120]):
        return True
    if auth_score >= 95 and len(t) >= 40:
        return True
    return False


def compute_authority_score(
    court: str,
    case_id: str = "",
    *,
    is_ref: int = 0,
    is_ref_worthy: Optional[int] = None,
    text: str = "",
) -> float:
    eff_ref = int(is_ref_worthy) if is_ref_worthy is not None else int(is_ref or 0)
    blob = f"{court} {case_id}"
    # P47 嚴格區分「憲判字／釋字 (100)」vs「憲裁字／憲暫裁程序不受理 (30；具實質法理則 70)」
    if ("憲裁" in blob or "憲暫裁" in blob or ("憲法法庭" in blob and "審裁" in blob)):
        if is_constitutional_procedural_dismissal(case_id, text):
            return 30.0
        return 70.0
    if "憲法法庭" in blob and "憲判" not in blob and "釋字" not in blob:
        if is_constitutional_procedural_dismissal(case_id, text):
            return 30.0
        return 70.0
    if any(k in blob for k in ("憲判", "釋字", "大法官解釋")):
        return 100.0
    if any(k in blob for k in ("大法庭", "台上大", "台抗大", "聯席會議", "庭會議決議", "決議")):
        return 95.0
    if eff_ref:
        return 90.0
    if any(k in blob for k in ("最高法院", "最高行政法院", "判例", "台上字", "台抗字", "台上大", "台抗大", "台非字", "渝上字")):
        return 80.0
    if re.search(r"^\s*(?:1[0-9]|2[0-9]|3[0-8])\s*年\s*上字\s*第\s*\d+\s*號", str(case_id or "")):
        return 80.0
    if any(k in blob for k in ("高等法院", "高等行政法院", "智慧財產", "智商法院", "懲戒法院")):
        return 60.0
    return 40.0


_DISPOSITION_STRIP_RE = re.compile(
    r"(?:原判決(?:及第一審判決)?(?:關於.{0,120})?(?:廢棄|駁回|發回)|"
    r"訴願決定(?:及原處分)?(?:關於.{0,80})?撤銷|原處分(?:關於.{0,80})?撤銷|"
    r"上訴(?:及附帶上訴)?(?:均)?駁回|抗告(?:均)?駁回|聲請(?:均)?駁回|再審之訴駁回|"
    r"上訴(?:均)?無理由|抗告(?:均)?無理由|聲請(?:均)?無理由|於法不合|應予駁回|"
    r"第二審訴訟費用.{0,60}負擔|第三審訴訟費用.{0,60}負擔|訴訟費用.{0,50}負擔|"
    r"暫時處分之聲請駁回|本件(?:聲請|上訴|抗告)?不受理|"
    r"準此.{0,4}(?:上訴|抗告|聲請)(?:均)?(?:為)?無理由|綜上.{0,20}(?:上訴|抗告)(?:為)?無理由)"
)
_DOCTRINAL_CORE_RE = re.compile(r"(?:(?:次?按|惟查|本院(?:見解|認為|按)|經核|決議文|主文)[：:，,、\s]*)")
_SUPERSEDED_REF_RE = re.compile(
    r"((?:變更|不再援用|廢棄|推翻|取代|修正)(?:本院|最高法院|最高行政法院|司法院)?\s*"
    r"(?:\d{2,3}\s*年度?[^\s，。；、]{1,12}字第\s*\d+\s*號(?:判決|裁定|判例)?|釋字第\s*\d+\s*號(?:解釋)?|(?:\d{2,3}\s*年)?[^\s，。；、]{0,10}決議))"
)
_CORE_BACKFILL_LAWS: Tuple[str, ...] = (
    "民法", "中華民國刑法", "民事訴訟法", "刑事訴訟法", "行政程序法", "行政訴訟法",
    "公司法", "證券交易法", "票據法", "保險法", "商標法", "專利法", "著作權法",
    "強制執行法", "家事事件法", "國家賠償法", "消費者保護法", "勞動基準法",
)


def detect_superseded_ref(text: str) -> str:
    """萃取判決明示之「變更見解／不再援用／變更釋字或決議」指標字號。"""
    t = re.sub(r"\s+", "", str(text or ""))
    if not t:
        return ""
    m = _SUPERSEDED_REF_RE.search(t)
    return m.group(1)[:64] if m else ""


def extract_short_title(text: str, issue_title: str = "") -> str:
    """產生簡潔的一句話括號核心標題（`（...）`），剝除程序主文與舊罐頭模板。"""
    t = strip_boilerplate_summary(text)
    t = _DISPOSITION_STRIP_RE.sub(" ", t)
    t = re.sub(r"^[一二三四五六七八九十\d]+[、.)．]\s*", "", t).strip()
    t = re.sub(r"^(?:按|次按|惟查|蓋|查|經查|又|復按|要旨|主文|理由)[：:，,\s]*", "", t).strip()
    # 取第一段具法理意涵之短句
    parts = [p.strip() for p in re.split(r"[。；\n]", t) if len(p.strip()) >= 10]
    best = ""
    for p in parts:
        if _FEE_ONLY_RE.search(p) and len(p) < 60:
            continue
        p_clean = re.sub(r"^[一二三四五六七八九十\d]+[、.)．]\s*", "", p).strip()
        p_clean = re.sub(r"^(?:按|次按|惟查|蓋|查|經查|又|復按)[：:，,\s]*", "", p_clean).strip()
        if len(p_clean) >= 10:
            best = p_clean
            break
    if not best and issue_title:
        best = re.sub(r"^【[^】]+】\s*", "", str(issue_title)).strip()
    best = re.sub(r"\s+", "", best)
    if len(best) > 36:
        best = best[:35] + "…"
    return f"（{best}）" if best else ""


def detect_stance_cluster(
    text: str,
    *,
    court: str = "",
    auth_score: float = 40.0,
    case_id: str = "",
) -> str:
    """
    P47 立場語意精析：
    1) 憲裁字／憲暫裁／開頭即「本件不受理」強制歸為「程序不受理／駁回聲請」，絕不誤標宣告違憲！
    2) 先剝離「上訴駁回／上訴無理由／抗告無理由／訴訟費用由上訴人負擔」等程序結論句。
    """
    raw = str(text or "")
    if is_constitutional_procedural_dismissal(case_id or court, raw):
        return "程序不受理／駁回聲請"
    if _PROC_DISMISS_HEAD_RE.search(re.sub(r"\s+", "", raw)[:120]):
        return "程序不受理／駁回聲請"

    # Step 1: 剝離「上訴駁回／上訴無理由／抗告無理由／訴訟費用由上訴人負擔」等程序結論句
    stripped = _DISPOSITION_STRIP_RE.sub(" ", raw)
    # Step 2: 若含法律見解核心標記（按／惟查／本院見解／經核／決議文），優先鎖定核心段判定立場
    m_core = _DOCTRINAL_CORE_RE.search(stripped)
    core = stripped[m_core.start(): m_core.start() + 500] if m_core else stripped[:500]

    is_substantive_const = (
        auth_score >= 100
        and ("憲裁" not in f"{court} {case_id}")
        and ("憲暫裁" not in f"{court} {case_id}")
    )
    if is_substantive_const:
        if any(k in core for k in ("違憲", "失其效力", "不符憲法", "牴觸憲法", "變更釋字", "應即失效")):
            return "違憲審查／宣告違憲或限期失效"
        if any(k in core for k in ("合憲", "未違憲", "尚無違憲", "不生牴觸")):
            return "違憲審查／宣告合憲或限縮解釋"
        return "憲法實務指標見解"

    if any(k in core for k in ("變更本院先前", "變更見解", "不再援用", "變更前述決議", "不再供參考")):
        return "變更見解／不再援用先例"
    if any(k in core for k in ("折衷", "視個案", "利益衡量", "權衡", "原則上", "惟於例外", "例外得")):
        return "折衷說／個案利益衡量"
    if any(k in core for k in ("否定說", "不得請求", "不得提起", "不成立", "無權處分說", "不具證據能力", "無效", "應予排除", "不負賠償", "不構成")):
        return "否定說／認不成立或阻卻效力"
    if any(k in core for k in ("肯定說", "應負", "有權處分說", "具證據能力", "得請求", "得提起", "應予准許", "構成", "仍屬有效")):
        return "肯定說／認成立或具請求權"
    return "主流實務見解"


def extract_cjk_search_tokens(text: str, limit: int = 40) -> str:
    clean = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", " ", str(text or ""))
    toks: List[str] = []
    seen: Set[str] = set()
    for part in clean.split():
        if re.match(r"^[A-Za-z0-9]+$", part):
            low = part.lower()
            if len(low) >= 2 and low not in seen:
                seen.add(low)
                toks.append(low)
            continue
        if len(part) >= 2:
            for sz in (2, 3):
                for i in range(0, len(part) - sz + 1):
                    w = part[i : i + sz]
                    if w not in _STOP_FTS_TOKENS and w not in seen:
                        seen.add(w)
                        toks.append(w)
                        if len(toks) >= limit:
                            return " ".join(toks)
    return " ".join(toks)


def build_fts_query_expression(query: str) -> str:
    q = str(query or "").strip()
    if not q:
        return ""
    safe = re.sub(r'["*\(\):\^\-+~<>]', " ", q)
    parts = [p.strip() for p in re.split(r"\s+", safe) if p.strip()]
    if not parts:
        return ""
    terms: List[str] = []
    for p in parts[:6]:
        if p.upper() in ("AND", "OR", "NOT"):
            continue
        if re.match(r"^[\u4e00-\u9fff]{3,}$", p):
            # 拆成 2-gram 以對齊 issues_fts / labeled_judgments_fts 的 search_tokens 分詞格式
            for i in range(0, min(len(p) - 1, 6)):
                terms.append(f'"{p[i:i+2]}"')
        else:
            terms.append(f'"{p}"')
    return " AND ".join(list(dict.fromkeys(terms))[:6])


# ==============================================================================
# Schema 初始化（v5.0 物理分離）
# ==============================================================================
def init_statute_issue_index_schema(conn: sqlite3.Connection) -> None:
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
        CREATE INDEX IF NOT EXISTS idx_ref_tier ON reference_judgments(authority_tier DESC, case_date DESC);

        -- v5.0 物理分離表 1：受控正規爭點本體表
        CREATE TABLE IF NOT EXISTS canonical_issues (
            issue_id TEXT PRIMARY KEY,
            subject TEXT DEFAULT '',
            title TEXT NOT NULL,
            query_text TEXT DEFAULT '',
            summary TEXT DEFAULT '',
            statutes_json TEXT DEFAULT '[]',
            keywords_json TEXT DEFAULT '[]',
            precedents_json TEXT DEFAULT '[]',
            origin TEXT DEFAULT 'CURATED_TAXONOMY',
            weight REAL DEFAULT 1.0,
            updated_at TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_canon_subj ON canonical_issues(subject);

        -- v5.0 物理分離表 2：獨立個人筆記切片庫（永不進入裁判分類器）
        CREATE TABLE IF NOT EXISTS user_note_chunks (
            chunk_id TEXT PRIMARY KEY,
            source_file TEXT DEFAULT '',
            subject TEXT DEFAULT '',
            chunk_index INTEGER DEFAULT 0,
            chunk_text TEXT NOT NULL,
            statutes_json TEXT DEFAULT '[]',
            updated_at TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_unc_subj ON user_note_chunks(subject);

        -- v5.0 物理分離表 3：筆記 ↔ 正規爭點多對多關聯表
        CREATE TABLE IF NOT EXISTS note_issue_links (
            chunk_id TEXT NOT NULL,
            issue_id TEXT NOT NULL,
            score REAL DEFAULT 1.0,
            PRIMARY KEY (chunk_id, issue_id)
        );
        CREATE INDEX IF NOT EXISTS idx_nil_issue ON note_issue_links(issue_id);

        -- 向下相容鏡像表：issues_catalog（100% 源自 canonical_issues + 關聯筆記摘要）
        CREATE TABLE IF NOT EXISTS issues_catalog (
            issue_id TEXT PRIMARY KEY,
            subject TEXT DEFAULT '',
            title TEXT NOT NULL,
            query_text TEXT DEFAULT '',
            summary TEXT DEFAULT '',
            statutes_json TEXT DEFAULT '[]',
            keywords_json TEXT DEFAULT '[]',
            note_excerpt TEXT DEFAULT '',
            note_source TEXT DEFAULT '',
            has_user_note INTEGER DEFAULT 0,
            weight REAL DEFAULT 1.0,
            origin TEXT DEFAULT 'CORE',
            updated_at TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_issues_subj ON issues_catalog(subject);
        CREATE INDEX IF NOT EXISTS idx_issues_note ON issues_catalog(has_user_note DESC, weight DESC);

        CREATE TABLE IF NOT EXISTS statute_issues_map (
            law_name TEXT NOT NULL,
            article_no TEXT NOT NULL,
            canonical_statute TEXT NOT NULL,
            issue_id TEXT NOT NULL,
            relevance REAL DEFAULT 1.0,
            has_user_note INTEGER DEFAULT 0,
            PRIMARY KEY (law_name, article_no, issue_id)
        );
        CREATE INDEX IF NOT EXISTS idx_sim_canon ON statute_issues_map(canonical_statute);
        CREATE INDEX IF NOT EXISTS idx_sim_issue ON statute_issues_map(issue_id);
        CREATE INDEX IF NOT EXISTS idx_sim_law_art ON statute_issues_map(law_name, article_no);

        CREATE TABLE IF NOT EXISTS judgment_issue_labels (
            label_id INTEGER PRIMARY KEY AUTOINCREMENT,
            jid TEXT NOT NULL,
            norm_key TEXT NOT NULL,
            case_id TEXT NOT NULL,
            court TEXT DEFAULT '',
            case_date TEXT DEFAULT '',
            law_name TEXT DEFAULT '',
            article_no TEXT DEFAULT '',
            canonical_statute TEXT DEFAULT '',
            issue_id TEXT NOT NULL,
            authority_score REAL DEFAULT 40.0,
            holding_score REAL DEFAULT 0.0,
            is_substantive_holding INTEGER DEFAULT 0,
            is_reference_worthy INTEGER DEFAULT 0,
            citation_count INTEGER DEFAULT 0,
            final_rank_score REAL DEFAULT 0.0,
            stance_cluster TEXT DEFAULT '主流實務見解',
            holding_quote TEXT DEFAULT '',
            subject TEXT DEFAULT '',
            source_db TEXT DEFAULT '',
            llm_verified INTEGER DEFAULT 0,
            llm_issue_name TEXT DEFAULT '',
            llm_stance TEXT DEFAULT '',
            llm_superseded INTEGER DEFAULT 0,
            llm_superseded_reason TEXT DEFAULT '',
            llm_summary TEXT DEFAULT '',
            llm_keywords_json TEXT DEFAULT '[]',
            llm_statutes_json TEXT DEFAULT '[]',
            short_title TEXT DEFAULT '',
            superseded_ref TEXT DEFAULT '',
            human_verified INTEGER DEFAULT 0,
            UNIQUE(norm_key, canonical_statute, issue_id)
        );
        CREATE INDEX IF NOT EXISTS idx_jil_stat_rank ON judgment_issue_labels(canonical_statute, issue_id, final_rank_score DESC);
        CREATE INDEX IF NOT EXISTS idx_jil_norm_key ON judgment_issue_labels(norm_key);
        CREATE INDEX IF NOT EXISTS idx_jil_issue_stance_date ON judgment_issue_labels(issue_id, stance_cluster, case_date);
        CREATE INDEX IF NOT EXISTS idx_jil_ref_auth ON judgment_issue_labels(is_reference_worthy DESC, authority_score DESC, final_rank_score DESC);

        CREATE TABLE IF NOT EXISTS issue_mastery (
            issue_id TEXT PRIMARY KEY,
            subject TEXT DEFAULT '',
            title TEXT DEFAULT '',
            reps INTEGER DEFAULT 0,
            interval_days INTEGER DEFAULT 1,
            ease_factor REAL DEFAULT 2.5,
            hits INTEGER DEFAULT 0,
            misses INTEGER DEFAULT 0,
            last_review_ts INTEGER DEFAULT 0,
            next_review_ts INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS llm_refine_checkpoints (
            norm_key TEXT PRIMARY KEY,
            case_id TEXT,
            status TEXT,
            grounded_ratio REAL DEFAULT 1.0,
            rejected_statutes_json TEXT DEFAULT '[]',
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS ref_sync_checkpoints (
            source_key TEXT PRIMARY KEY,
            last_page INTEGER DEFAULT 0,
            total_fetched INTEGER DEFAULT 0,
            status TEXT DEFAULT 'pending',
            updated_at TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS label_sync_checkpoints (
            source_key TEXT PRIMARY KEY,
            last_rowid INTEGER DEFAULT 0,
            processed_judgments INTEGER DEFAULT 0,
            written_labels INTEGER DEFAULT 0,
            status TEXT DEFAULT 'pending',
            updated_at TEXT DEFAULT ''
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS issues_fts USING fts5(
            issue_id UNINDEXED,
            subject,
            title,
            statutes_text,
            note_excerpt,
            search_tokens
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS labeled_judgments_fts USING fts5(
            norm_key UNINDEXED,
            case_id,
            court,
            case_date UNINDEXED,
            canonical_statute,
            issue_id UNINDEXED,
            subject,
            stance_cluster,
            holding_quote,
            search_tokens
        );
        """
    )
    conn.commit()
    # P46 雙層飛輪、考試連結與無損筆記 FTS5 資料表（冪等建立）
    from engines.feedback_flywheel import ensure_flywheel_schema
    ensure_flywheel_schema(conn)


# ==============================================================================
# Stage 3: 純淨五階段匹配器
# ==============================================================================
class _CanonicalMatcher:
    def __init__(self, canonical_issues: List[Dict[str, Any]]) -> None:
        self.issues = canonical_issues
        self.by_id: Dict[str, Dict[str, Any]] = {iss["issue_id"]: iss for iss in canonical_issues}
        self.by_statute: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        self.domain_map: Dict[str, str] = {}
        self.kw_map: Dict[str, Tuple[str, ...]] = {}
        for iss in canonical_issues:
            iid = iss["issue_id"]
            self.domain_map[iid] = detect_issue_domain(iss)
            kws = [k for k in iss.get("keywords") or [] if len(k) >= 3]
            if not kws:
                t_clean = re.sub(r"^【[^】]+】", "", iss["title"]).strip()
                if len(t_clean) >= 3:
                    kws = [t_clean]
            self.kw_map[iid] = tuple(kws[:10])
            for st in iss.get("statutes") or []:
                self.by_statute[st].append(iss)

    def match(
        self,
        *,
        case_id: str,
        court: str,
        text: str,
        raw_statutes: List[str],
        is_ref: int = 0,
        max_labels: int = 2,
    ) -> List[Tuple[str, str, float]]:
        """
        回傳 `[(canonical_statute, issue_id, match_score), ...]`：
        - 嚴格通過 `statute_registry` O(1) 實存白名單驗證
        - 嚴格隔離法域
        - 嚴格互斥閘門（訴訟標的價額 vs 理論、強制道歉、強制抽血、贓物 vs 毒品）
        - 無匹配則回傳空清單（寧缺勿濫，絕不灌水到錯誤爭點！）
        """
        if not case_id or _FAKE_CASE_RE.search(case_id):
            return []
        reg = get_statute_registry()
        case_dom = detect_case_domain(court, case_id, text)
        is_fee_case = bool(_FEE_ONLY_RE.search(text)) and not bool(
            re.search(r"(?:訴訟標的理論|舊訴訟標的|新訴訟標的|二分肢說|一肢說)", text)
        )

        # 驗證判決實存引用條文
        grounded_stats: List[str] = []
        seen_st: Set[str] = set()
        for rs in raw_statutes:
            vs = reg.resolve_and_validate_canonical(rs, for_display=True)
            if vs and vs not in seen_st:
                seen_st.add(vs)
                grounded_stats.append(vs)
        for ex in extract_grounded_statutes(text[:2000], limit=10, for_display=True):
            if ex not in seen_st:
                seen_st.add(ex)
                grounded_stats.append(ex)

        candidates: Dict[Tuple[str, str], float] = {}
        t_head = text[:1600]

        for st in grounded_stats[:10]:
            st_dom = detect_law_domain(st.split("第", 1)[0])
            for iss in self.by_statute.get(st, ()):
                iid = iss["issue_id"]
                iss_dom = self.domain_map[iid]
                iss_title = iss["title"]

                if not is_domain_compatible(case_dom, iss_dom):
                    continue
                if st_dom in ("criminal", "civil", "admin") and case_dom in ("criminal", "civil", "admin") and st_dom != case_dom:
                    continue
                # 專項互斥閘門
                if is_fee_case and "訴訟標的理論" in iss_title:
                    continue
                if "強制道歉" in iss_title and not any(k in t_head for k in ("道歉", "不表意", "111年憲判字第2號", "釋字第656號", "回復名譽")):
                    continue
                if "立法委員聲請" in iss_title and "立法委員" not in t_head:
                    continue
                if "贓物" in iss_title and "贓物" not in t_head:
                    continue
                if "借名登記" in iss_title and "借名" not in t_head:
                    continue
                if "通謀虛偽" in iss_title and not any(k in t_head for k in ("通謀", "虛偽")):
                    continue
                # 血液強制檢驗類爭點須含對應事實詞（與上列其他互斥項分離）
                if "強制抽血" in iss_title and not any(k in t_head for k in ("抽血", "酒精濃度", "111年憲判字第1號", "血液")):
                    continue
                if ("人頭帳戶" in iss_title or "洗錢防制法第19條" in st) and not any(k in t_head for k in ("人頭帳戶", "提供帳戶", "金融帳戶", "洗錢")):
                    continue
                if "犯罪利得沒收" in iss_title and not any(k in t_head for k in ("沒收", "犯罪所得")):
                    continue

                # 專有爭點詞真實命中計分（只計 >=3 字專有詞，杜絕 2 字泛用停用詞）
                kw_hits = sum(1 for kw in self.kw_map[iid] if kw in t_head)
                base_st_sc = 3.0 if iss.get("origin") == "CORE_KG" else (2.8 if iss.get("origin") == "LONG_TAIL_CURATED" else (2.5 if iss.get("origin") == "CURATED_TAXONOMY" else 2.0))
                score = base_st_sc + kw_hits * 2.5
                # 若內文同時出現連帶債務＋求償權，優先歸位至民法第281條而非通用第125條
                if st == "民法第281條" and "連帶債務" in t_head and "求償" in t_head:
                    score += 8.0
                if st == "民法第125條" and "連帶債務" in t_head and "求償" in t_head:
                    score -= 4.0
                # 若為超寬泛憲法/程序法條且無任何爭點詞命中，禁止硬配
                if re.match(r"^(?:中華民國憲法|憲法訴訟法|民事訴訟法|刑事訴訟法|行政訴訟法)第", st) and kw_hits == 0:
                    continue
                # 若無任何專有詞命中且非單一專屬條文（該法條下有 >3 個爭點），避免瞎猜
                if kw_hits == 0 and len(self.by_statute.get(st, ())) > 3:
                    continue
                if kw_hits == 0 and iss.get("origin") == "CORE_KG" and not any(
                    k in t_head for k in (iid[:2],) if len(iid) >= 2 and iid not in ("違憲", "既判")
                ):
                    continue

                key = (st, iid)
                if score > candidates.get(key, 0.0):
                    candidates[key] = score

        if not candidates:
            return []
        ranked = sorted(candidates.items(), key=lambda x: -x[1])
        out: List[Tuple[str, str, float]] = []
        used_issues: Set[str] = set()
        used_statutes: Set[str] = set()
        for (st, iid), sc in ranked:
            if iid in used_issues or st in used_statutes:
                continue
            used_issues.add(iid)
            used_statutes.add(st)
            out.append((st, iid, sc))
            if len(out) >= max_labels:
                break
        return out


# ==============================================================================
# Phase 1 全乾淨重建（%TEMP% 原子替換 + 零 sidecar）
# ==============================================================================
def rebuild_clean_v5_statute_index(
    db_path: Optional[Path] = None,
    *,
    audit_out_path: Optional[Path] = None,
    max_existing_judgments: int = 350000,
    scan_1m_db: bool = True,
    max_1m_rows: int = 600000,
) -> Dict[str, Any]:
    """
    於本地 `%TEMP%` SSD 全乾淨重建 v5.1 `statute_issue_index.db`：
    1. 保留 100% 既有 `reference_judgments` (3,071)、`issue_mastery`、`llm_refine_checkpoints`、sync checkpoints
    2. 物理分離 `canonical_issues`（語意去重 + 長尾擴充）vs `user_note_chunks` + `note_issue_links`
    3. 寫入期 O(1) `statute_registry` 實存白名單驗證 + 徹底剝除舊版罐頭摘要前綴
    4. 正式納管 `judicial_1m_index.db`（750 萬母庫全範圍分層唯讀串流 + 既有高價值分層）與最新判例權威分（80.0）
    5. 原子覆蓋回目標 DB（`DELETE` 模式、零 sidecar），並產出零重複、具 `✅`/`⚪` 區辨之 UTF-8 50 列抽檢表
    """
    from crawler_reference_judgments import get_statute_issue_db_path, normalize_case_key

    t0 = time.perf_counter()
    target_db = Path(db_path) if db_path else get_statute_issue_db_path()
    reg = get_statute_registry()
    reg.reset_blocked_counter()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # 讀取既有受保護資料與非模板專題 MASSIVE 爭點 — 若為大型 DriveFS DB，先順序複製到 %TEMP% 本機 SSD 再讀取（快 20x！）
    import shutil, tempfile
    ref_rows: List[Dict[str, Any]] = []
    mastery_rows: List[Tuple[Any, ...]] = []
    llm_cp_rows: List[Tuple[Any, ...]] = []
    ref_cp_rows: List[Tuple[Any, ...]] = []
    label_cp_rows: List[Tuple[Any, ...]] = []
    ufe_rows: List[Tuple[Any, ...]] = []
    override_rows: List[Tuple[Any, ...]] = []
    rwd_rows: List[Tuple[Any, ...]] = []
    existing_massive: List[Dict[str, Any]] = []
    local_read_db: Optional[Path] = None
    tmp_src_db: Optional[Path] = None

    if target_db.exists():
        if target_db.stat().st_size > 20 * 1024 * 1024:
            tmp_src_db = Path(tempfile.gettempdir()) / f"lawexam_v5_src_{target_db.stem}.db"
            logger.info("Staging source DB sequentially to %s ...", tmp_src_db)
            shutil.copy2(str(target_db), str(tmp_src_db))
            local_read_db = tmp_src_db
        else:
            local_read_db = target_db

        ro = open_sqlite_ro(local_read_db, timeout=30.0)
        try:
            tbls = {r[0] for r in ro.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "reference_judgments" in tbls:
                ref_rows = [dict(r) for r in ro.execute("SELECT * FROM reference_judgments").fetchall()]
            if "issue_mastery" in tbls:
                mastery_rows = ro.execute("SELECT * FROM issue_mastery").fetchall()
            if "llm_refine_checkpoints" in tbls:
                llm_cp_rows = ro.execute("SELECT * FROM llm_refine_checkpoints").fetchall()
            if "ref_sync_checkpoints" in tbls:
                ref_cp_rows = ro.execute("SELECT * FROM ref_sync_checkpoints").fetchall()
            if "label_sync_checkpoints" in tbls:
                label_cp_rows = ro.execute("SELECT * FROM label_sync_checkpoints").fetchall()
            if "user_feedback_events" in tbls:
                ufe_rows = ro.execute(
                    "SELECT source_view, action_type, target_type, target_id, payload_json, created_at FROM user_feedback_events"
                ).fetchall()
            if "human_label_overrides" in tbls:
                override_rows = ro.execute(
                    "SELECT norm_key, issue_id, override_stance, rank_delta, is_excluded, short_title_override, updated_at FROM human_label_overrides"
                ).fetchall()
            if "retrieval_weight_deltas" in tbls:
                rwd_rows = ro.execute(
                    "SELECT token, issue_id, weight_delta, hit_count, updated_at FROM retrieval_weight_deltas"
                ).fetchall()
            if "issues_catalog" in tbls:
                existing_massive = [
                    dict(r) for r in ro.execute(
                        "SELECT issue_id, subject, title, summary, statutes_json, origin FROM issues_catalog WHERE origin IN ('MASSIVE', 'SPECIALTY_CURATED') AND title NOT LIKE '%・%'"
                    ).fetchall()
                ]
        finally:
            ro.close()
        logger.info(
            "Loaded metadata: ref=%d, mastery=%d, massive_non_tpl=%d, overrides=%d, ufe=%d",
            len(ref_rows), len(mastery_rows), len(existing_massive), len(override_rows), len(ufe_rows),
        )

    # Step 1: 建置物理分離的 canonical_issues 與 P46 100% 無損 user_note_chunks（移除 6/650/3500 硬截斷！）
    canonical_issues = build_canonical_issues_list(existing_massive)
    note_chunks = load_user_note_chunks(
        max_chunks_per_file=None,
        max_total_chunks=None,
        target_chunk_chars=1100,
        overlap_chars=120,
    )
    note_links = link_notes_to_canonical_issues(note_chunks, canonical_issues)

    # 彙整每個 canonical_issue 的關聯筆記摘要（寫入 backward-compat `issues_catalog`）
    chunk_by_id = {c["chunk_id"]: c for c in note_chunks}
    issue_note_agg: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for lk in note_links:
        ch = chunk_by_id.get(lk["chunk_id"])
        if ch:
            issue_note_agg[lk["issue_id"]].append(ch)

    # Step 2: 建置匹配器
    matcher = _CanonicalMatcher(canonical_issues)

    # Step 3: 蒐集來源裁判（優先 100% 處理 reference_judgments + judicial_authority + exam_core + 1M 母庫全範圍分層 + 既有高價值）
    staged_labels: Dict[Tuple[str, str, str], Tuple[Any, ...]] = {}
    bucket_counts: Dict[Tuple[str, str, int, int], int] = defaultdict(int)
    blocked_fake = 0
    blocked_invalid_stat = 0
    scanned_1m_rows = 0
    ingested_1m_labels = 0
    max_1m_rowid_total = 0

    def _bucket_cap(auth_sc: float, is_sub: int) -> int:
        if auth_sc >= 90.0:
            return 999999
        if auth_sc >= 80.0:
            return 450 if is_sub else 120
        if auth_sc >= 60.0:
            return 350 if is_sub else 150
        return 250 if is_sub else 150

    def _emit_labels(
        *,
        jid: str,
        norm_key: str,
        case_id: str,
        court: str,
        case_date: str,
        text: str,
        raw_statutes: List[str],
        is_ref: int,
        source_db: str,
        citation_count: int = 0,
        enforce_bucket_cap: bool = False,
    ) -> int:
        nonlocal blocked_fake, blocked_invalid_stat
        if not case_id or _FAKE_CASE_RE.search(case_id):
            blocked_fake += 1
            return 0
        clean_text = strip_boilerplate_summary(text)
        if len(clean_text) < 8 or _SYNTHETIC_PROMPT_RE.search(clean_text[:40]):
            blocked_fake += 1
            return 0
        is_const_dismiss = is_constitutional_procedural_dismissal(case_id, clean_text)
        eff_is_ref = 0 if is_const_dismiss else int(is_ref)
        auth_sc = compute_authority_score(court, case_id, is_ref=eff_is_ref, text=clean_text)
        matches = matcher.match(
            case_id=case_id,
            court=court,
            text=clean_text,
            raw_statutes=raw_statutes,
            is_ref=eff_is_ref,
            max_labels=1,
        )
        if not matches:
            return 0
        is_sub = 1 if is_substantive_legal_holding(clean_text, is_ref=eff_is_ref, auth_score=auth_sc, case_id=case_id) else 0
        hold_sc = 30.0 if is_sub else 5.0
        stance = detect_stance_cluster(clean_text, court=court, auth_score=auth_sc, case_id=case_id)
        sup_ref = detect_superseded_ref(clean_text)
        quote = clean_text[:280]
        nk = norm_key or normalize_case_key(case_id, court_hint=court)
        emitted = 0
        for canon_st, iid, m_sc in matches:
            valid_st = reg.resolve_and_validate_canonical(canon_st, for_display=True)
            if not valid_st:
                blocked_invalid_stat += 1
                continue
            bkey = (valid_st, iid, int(auth_sc), is_sub)
            if enforce_bucket_cap and bucket_counts[bkey] >= _bucket_cap(auth_sc, is_sub):
                continue
            lw, rest = valid_st.split("第", 1)
            ano = rest[:-1]
            rank_sc = round(auth_sc + hold_sc + (15.0 if eff_is_ref else 0.0) + min(15.0, m_sc * 1.8) + math.log1p(citation_count) * 4.0, 2)
            iss_obj = matcher.by_id[iid]
            subj = str(iss_obj.get("subject") or "綜合")
            s_title = extract_short_title(clean_text, str(iss_obj.get("title") or ""))
            key = (nk, valid_st, iid)
            prev = staged_labels.get(key)
            if prev is None or rank_sc > prev[14]:
                if prev is None:
                    bucket_counts[bkey] += 1
                    emitted += 1
                staged_labels[key] = (
                    jid or nk, nk, case_id, court, case_date,
                    lw, ano, valid_st, iid,
                    auth_sc, hold_sc, is_sub, eff_is_ref, int(citation_count),
                    rank_sc, stance, quote, subj, source_db,
                    s_title, sup_ref, 0,
                )
        return emitted

    # 3a) 官方具參考價值裁判（3,071 筆，最高優先級）
    for rr in ref_rows:
        try:
            raw_s = json.loads(rr.get("related_statutes") or "[]")
        except Exception:
            raw_s = []
        fixed_s = [repair_truncated_law_name(x) for x in raw_s if isinstance(x, str)]
        rr["related_statutes"] = json.dumps(
            [v for v in (reg.resolve_and_validate_canonical(x, for_display=True) for x in fixed_s) if v],
            ensure_ascii=False,
        )
        body = f"{rr.get('official_holding') or ''}\n{rr.get('full_text_excerpt') or ''}".strip()
        _emit_labels(
            jid=str(rr.get("matched_jid") or rr.get("ref_id") or ""),
            norm_key=str(rr.get("norm_key") or ""),
            case_id=str(rr.get("case_no") or ""),
            court=str(rr.get("court") or ""),
            case_date=str(rr.get("case_date") or ""),
            text=body,
            raw_statutes=fixed_s,
            is_ref=1,
            source_db="reference_judgments",
        )

    # 3b) 本機 judicial_authority.db（唯讀，絕不更動原母庫）
    auth_db = Path(DATA_DIR) / "judicial_authority.db"
    if auth_db.exists():
        aro = open_sqlite_ro(auth_db, timeout=30.0)
        try:
            for r in aro.execute("SELECT id, case_no, court, date, holding, reasoning, laws_cited FROM authority_records").fetchall():
                txt = f"{r['holding'] or ''}\n{r['reasoning'] or ''}".strip()
                raw_s = re.split(r"[、,，;；\s]+", str(r["laws_cited"] or ""))
                _emit_labels(
                    jid=str(r["id"] or ""),
                    norm_key=normalize_case_key(str(r["case_no"] or r["id"] or ""), court_hint=str(r["court"] or "")),
                    case_id=str(r["case_no"] or r["id"] or ""),
                    court=str(r["court"] or ""),
                    case_date=str(r["date"] or ""),
                    text=txt,
                    raw_statutes=[x for x in raw_s if x],
                    is_ref=1 if any(k in str(r["case_no"] or "") for k in ("憲判", "釋字", "大")) else 0,
                    source_db="judicial_authority",
                )
            for r in aro.execute("SELECT id, case_no, court, date, holding, laws_cited FROM precedents").fetchall():
                raw_s = re.split(r"[、,，;；\s]+", str(r["laws_cited"] or ""))
                _emit_labels(
                    jid=str(r["id"] or ""),
                    norm_key=normalize_case_key(str(r["case_no"] or r["id"] or ""), court_hint=str(r["court"] or "")),
                    case_id=str(r["case_no"] or r["id"] or ""),
                    court=str(r["court"] or ""),
                    case_date=str(r["date"] or ""),
                    text=str(r["holding"] or ""),
                    raw_statutes=[x for x in raw_s if x],
                    is_ref=0,
                    source_db="judicial_precedents",
                )
        finally:
            aro.close()

    # 3c) 本機 judicial_exam_core.db（32,227 筆精華裁判，唯讀）
    exam_db = Path(DATA_DIR) / "judicial_exam_core.db"
    if exam_db.exists():
        ero = open_sqlite_ro(exam_db, timeout=30.0)
        try:
            for r in ero.execute("SELECT case_id, court, date, laws_cited, issue, holding_preview FROM judgments_meta").fetchall():
                txt = f"{r['issue'] or ''}\n{r['holding_preview'] or ''}".strip()
                raw_s = re.split(r"[、,，;；\s]+", str(r["laws_cited"] or ""))
                _emit_labels(
                    jid=str(r["case_id"] or ""),
                    norm_key=normalize_case_key(str(r["case_id"] or ""), court_hint=str(r["court"] or "")),
                    case_id=str(r["case_id"] or ""),
                    court=str(r["court"] or ""),
                    case_date=str(r["date"] or ""),
                    text=txt,
                    raw_statutes=[x for x in raw_s if x],
                    is_ref=0,
                    source_db="judicial_exam_core",
                )
        finally:
            ero.close()

    # 3d) 既有高價值 judgment_issue_labels（從本機 SSD 暫存副本順序讀取，零 DriveFS 隨機 I/O！）
    if local_read_db is not None and local_read_db.exists() and max_existing_judgments > 0:
        ro = open_sqlite_ro(local_read_db, timeout=30.0)
        try:
            tbls = {r[0] for r in ro.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "judgment_issue_labels" in tbls:
                seen_old: Set[str] = set()
                cur = ro.execute(
                    """
                    SELECT jid, norm_key, case_id, court, case_date, canonical_statute,
                           is_reference_worthy, citation_count, holding_quote, source_db
                    FROM judgment_issue_labels INDEXED BY idx_jil_ref_auth
                    ORDER BY is_reference_worthy DESC, authority_score DESC, final_rank_score DESC
                    LIMIT ?
                    """,
                    (int(max_existing_judgments),),
                )
                n_scan = 0
                for r in cur:
                    n_scan += 1
                    nk = str(r["norm_key"] or "")
                    if not nk or nk in seen_old:
                        continue
                    seen_old.add(nk)
                    _emit_labels(
                        jid=str(r["jid"] or ""),
                        norm_key=nk,
                        case_id=str(r["case_id"] or ""),
                        court=str(r["court"] or ""),
                        case_date=str(r["case_date"] or ""),
                        text=str(r["holding_quote"] or ""),
                        raw_statutes=[str(r["canonical_statute"] or "")],
                        is_ref=int(r["is_reference_worthy"] or 0),
                        source_db=str(r["source_db"] or "1m_index"),
                        citation_count=int(r["citation_count"] or 0),
                    )
                    if n_scan % 50000 == 0:
                        logger.info("Re-scored %d / %d rows -> %d clean labels so far", n_scan, max_existing_judgments, len(staged_labels))
        finally:
            ro.close()
    if tmp_src_db is not None and tmp_src_db.exists():
        try:
            tmp_src_db.unlink()
        except OSError:
            pass

    # 3e) 正式納管 judicial_1m_index.db（750 萬母庫全範圍均勻分層唯讀串流，絕不改動原母庫！）
    db1m = Path(DATA_DIR) / "judicial_1m_db" / "judicial_1m_index.db"
    if scan_1m_db and db1m.exists() and max_1m_rows > 0:
        logger.info("Streaming 1M mother DB read-only across full rowid range (cap=%d rows)...", max_1m_rows)
        mro = sqlite3.connect(f"{db1m.resolve().as_uri()}?mode=ro&immutable=1", uri=True, timeout=30.0)
        try:
            max_1m_rowid_total = int(mro.execute("SELECT MAX(rowid) FROM judgments_meta").fetchone()[0] or 0)
            if max_1m_rowid_total > 0:
                n_slices = 60
                per_slice = max(500, int(max_1m_rows // n_slices))
                step = max(1, max_1m_rowid_total // n_slices)
                for s_i in range(n_slices):
                    start_rid = s_i * step + 1
                    cur = mro.execute(
                        """
                        SELECT jid, case_id, court, date, laws_cited, issue, holding_preview
                        FROM judgments_meta
                        WHERE rowid >= ? AND rowid < ? AND has_legal_issue = 1
                        LIMIT ?
                        """,
                        (start_rid, start_rid + step, per_slice),
                    )
                    for jid, cid, court, dt, laws, iss, hold in cur:
                        scanned_1m_rows += 1
                        if not cid:
                            continue
                        laws_s = str(laws or "")
                        if not laws_s or "第" not in laws_s:
                            continue
                        raw_s = re.split(r"[、,，;；\s]+", laws_s)
                        txt = f"{hold or ''}\n{iss or ''}".strip()
                        ingested_1m_labels += _emit_labels(
                            jid=str(jid or cid),
                            norm_key=normalize_case_key(str(cid), court_hint=str(court or "")),
                            case_id=str(cid),
                            court=str(court or ""),
                            case_date=str(dt or ""),
                            text=txt,
                            raw_statutes=[x for x in raw_s if x],
                            is_ref=0,
                            source_db="judicial_1m_index",
                            enforce_bucket_cap=True,
                        )
                    if (s_i + 1) % 10 == 0:
                        logger.info("1M stream slice %d/%d: scanned=%d, ingested_1m=%d, total_labels=%d", s_i + 1, n_slices, scanned_1m_rows, ingested_1m_labels, len(staged_labels))

            # Pass 2：針對考選核心法典內標註數 < 5 之冷門法條進行唯讀定向補掃（優先走 FTS5，絕不做全表掃描！）
            stat_counts: Dict[str, int] = defaultdict(int)
            for _k, _v in staged_labels.items():
                stat_counts[str(_v[7])] += 1
            cold_targets: List[str] = [
                st_key for st_key in matcher.by_statute.keys()
                if st_key.startswith(_CORE_BACKFILL_LAWS) and stat_counts.get(st_key, 0) < 5
            ]
            cold_backfilled = 0
            if cold_targets:
                m_tbls = {r[0] for r in mro.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                fts_tbl = next((t for t in ("judgments_fts", "meta_fts") if t in m_tbls), "")
                logger.info("Pass 2 cold-statute backfill: %d cold core statutes, fts=%s", len(cold_targets), fts_tbl or "none")
                if fts_tbl:
                    # P47 解除 [:35] 硬截斷：全掃所有冷門核心法條（搭配 180s 安全時間預算與彈性 LIMIT 80）
                    p2_t0 = time.perf_counter()
                    p2_scanned = 0
                    for ct in sorted(cold_targets):
                        if stat_counts.get(ct, 0) >= 5:
                            continue
                        if (time.perf_counter() - p2_t0) > 180.0:
                            logger.info("Pass 2 reached 180s budget at %d/%d cold statutes", p2_scanned, len(cold_targets))
                            break
                        p2_scanned += 1
                        try:
                            cur_p2 = mro.execute(
                                f"""
                                SELECT m.jid, m.case_id, m.court, m.date, m.laws_cited, m.issue, m.holding_preview
                                FROM {fts_tbl} f
                                JOIN judgments_meta m ON m.rowid = f.rowid
                                WHERE {fts_tbl} MATCH ?
                                LIMIT 80
                                """,
                                (f'"{ct}"',),
                            )
                            for jid, cid, court, dt, laws, iss, hold in cur_p2:
                                if not cid:
                                    continue
                                if not any(ck in str(court or "") for ck in ("最高", "高等", "智慧財產", "憲法")):
                                    continue
                                raw_s = re.split(r"[、,，;；\s]+", str(laws or ""))
                                txt = f"{hold or ''}\n{iss or ''}".strip()
                                em = _emit_labels(
                                    jid=str(jid or cid),
                                    norm_key=normalize_case_key(str(cid), court_hint=str(court or "")),
                                    case_id=str(cid),
                                    court=str(court or ""),
                                    case_date=str(dt or ""),
                                    text=txt,
                                    raw_statutes=[ct] + [x for x in raw_s if x],
                                    is_ref=0,
                                    source_db="judicial_1m_pass2",
                                    enforce_bucket_cap=True,
                                )
                                cold_backfilled += em
                                stat_counts[ct] += em
                                if stat_counts[ct] >= 5:
                                    break
                        except Exception as p2_exc:
                            logger.debug("Pass 2 FTS skipped for %s: %s", ct, p2_exc)
                    logger.info("Pass 2 FTS scanned %d/%d cold statutes in %.1fs (+%d labels)", p2_scanned, len(cold_targets), time.perf_counter() - p2_t0, cold_backfilled)
                else:
                    # 無 FTS 時改用單次輕量額外分片（80,000 rowids）一次命中冷門法條，絕不重複全表掃描
                    cold_set = set(cold_targets)
                    extra_step = max(1, max_1m_rowid_total // 25)
                    for e_i in range(25):
                        s_rid = e_i * extra_step + int(extra_step * 0.35)
                        cur_e = mro.execute(
                            """
                            SELECT jid, case_id, court, date, laws_cited, issue, holding_preview
                            FROM judgments_meta
                            WHERE rowid >= ? AND rowid < ? AND has_legal_issue = 1
                            LIMIT 3000
                            """,
                            (s_rid, s_rid + extra_step),
                        )
                        for jid, cid, court, dt, laws, iss, hold in cur_e:
                            laws_s = str(laws or "")
                            if not laws_s or not any(ck in str(court or "") for ck in ("最高", "高等", "智慧財產", "憲法")):
                                continue
                            raw_s = [x for x in re.split(r"[、,，;；\s]+", laws_s) if x]
                            hit_cold = [x for x in raw_s if x in cold_set and stat_counts.get(x, 0) < 5]
                            if not hit_cold:
                                continue
                            em = _emit_labels(
                                jid=str(jid or cid),
                                norm_key=normalize_case_key(str(cid), court_hint=str(court or "")),
                                case_id=str(cid),
                                court=str(court or ""),
                                case_date=str(dt or ""),
                                text=f"{hold or ''}\n{iss or ''}".strip(),
                                raw_statutes=hit_cold + raw_s,
                                is_ref=0,
                                source_db="judicial_1m_pass2",
                                enforce_bucket_cap=True,
                            )
                            cold_backfilled += em
                            for hc in hit_cold:
                                stat_counts[hc] += em
                ingested_1m_labels += cold_backfilled
                logger.info("Pass 2 cold-statute backfill completed: +%d labels", cold_backfilled)
        finally:
            mro.close()
        label_cp_rows = [("1m_index_p46", max_1m_rowid_total, scanned_1m_rows, ingested_1m_labels, "done", now_iso)]

    logger.info("Total clean staged labels: %d (1m_scanned=%d, 1m_ingested=%d, blocked fake=%d, invalid_stat=%d)", len(staged_labels), scanned_1m_rows, ingested_1m_labels, blocked_fake, blocked_invalid_stat)

    # Step 4: 於 %TEMP% 乾淨建置並原子寫回目標 DB
    with temp_staged_sqlite_build(target_db, copy_existing=False, vacuum=True) as (_sp, conn):
        init_statute_issue_index_schema(conn)

        # 4a) reference_judgments
        if ref_rows:
            cols = list(ref_rows[0].keys())
            ph = ",".join("?" for _ in cols)
            conn.executemany(
                f"INSERT OR REPLACE INTO reference_judgments ({','.join(cols)}) VALUES ({ph})",
                [tuple(rr.get(c) for c in cols) for rr in ref_rows],
            )
        if mastery_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO issue_mastery VALUES (?,?,?,?,?,?,?,?,?,?)",
                mastery_rows,
            )
        if llm_cp_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO llm_refine_checkpoints VALUES (?,?,?,?,?,?)",
                llm_cp_rows,
            )
        if ref_cp_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO ref_sync_checkpoints VALUES (?,?,?,?,?)",
                ref_cp_rows,
            )
        if label_cp_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO label_sync_checkpoints VALUES (?,?,?,?,?,?)",
                label_cp_rows,
            )

        # 4b) canonical_issues
        conn.executemany(
            "INSERT OR REPLACE INTO canonical_issues (issue_id, subject, title, query_text, summary, statutes_json, keywords_json, precedents_json, origin, weight, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    iss["issue_id"], iss["subject"], iss["title"], iss["query_text"], iss["summary"],
                    json.dumps(iss["statutes"], ensure_ascii=False),
                    json.dumps(iss["keywords"], ensure_ascii=False),
                    json.dumps(iss["precedents"], ensure_ascii=False),
                    iss["origin"], iss["weight"], now_iso,
                )
                for iss in canonical_issues
            ],
        )

        # 4c) user_note_chunks + user_note_chunks_fts & note_issue_links
        conn.executemany(
            "INSERT OR REPLACE INTO user_note_chunks (chunk_id, source_file, subject, chunk_index, chunk_text, statutes_json, updated_at) VALUES (?,?,?,?,?,?,?)",
            [
                (c["chunk_id"], c["source_file"], c["subject"], c["chunk_index"], c["chunk_text"], json.dumps(c["statutes"], ensure_ascii=False), now_iso)
                for c in note_chunks
            ],
        )
        conn.executemany(
            "INSERT INTO user_note_chunks_fts (chunk_id, source_file, subject, statutes_text, chunk_text, search_tokens) VALUES (?,?,?,?,?,?)",
            [
                (
                    c["chunk_id"], c["source_file"], c["subject"],
                    " ".join(c["statutes"]), c["chunk_text"],
                    extract_cjk_search_tokens(f"{c['source_file']} {c['subject']} {' '.join(c['statutes'])} {c['chunk_text'][:600]}", limit=80),
                )
                for c in note_chunks
            ],
        )
        conn.executemany(
            "INSERT OR REPLACE INTO note_issue_links (chunk_id, issue_id, score) VALUES (?,?,?)",
            [(lk["chunk_id"], lk["issue_id"], lk["score"]) for lk in note_links],
        )

        # 4c.2) P46/P47 歷屆考題反向聯通 statute_exam_links + 四大歷史語料實質入庫
        from engines.data_integrator import (
            collect_constitutional_cases_rows,
            collect_evaluation_weak_mastery_rows,
            collect_exam_scoring_standards_rows,
            collect_statute_exam_links,
        )
        exam_links_rows = collect_statute_exam_links(max_links=8000)
        if exam_links_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO statute_exam_links VALUES (?,?,?,?,?,?,?,?,?)",
                exam_links_rows,
            )

        ss_rows = collect_exam_scoring_standards_rows(max_files=2000)
        if ss_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO exam_scoring_standards VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                ss_rows,
            )

        cc_rows = collect_constitutional_cases_rows(max_files=1000)
        if cc_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO constitutional_cases_index VALUES (?,?,?,?,?,?,?,?,?,?)",
                cc_rows,
            )

        eval_weak_rows = collect_evaluation_weak_mastery_rows()
        if eval_weak_rows:
            conn.executemany(
                "INSERT OR IGNORE INTO issue_mastery VALUES (?,?,?,?,?,?,?,?,?,?)",
                eval_weak_rows,
            )

        # 4c.3) 還原既有 Loop A 回饋與人工最高優先權覆寫
        if ufe_rows:
            conn.executemany(
                "INSERT INTO user_feedback_events (source_view, action_type, target_type, target_id, payload_json, created_at) VALUES (?,?,?,?,?,?)",
                ufe_rows,
            )
        if override_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO human_label_overrides (norm_key, issue_id, override_stance, rank_delta, is_excluded, short_title_override, updated_at) VALUES (?,?,?,?,?,?,?)",
                override_rows,
            )
        if rwd_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO retrieval_weight_deltas (token, issue_id, weight_delta, hit_count, updated_at) VALUES (?,?,?,?,?)",
                rwd_rows,
            )

        # 4d) backward-compat issues_catalog mirror + statute_issues_map + issues_fts
        cat_rows = []
        sim_rows = []
        fts_issue_rows = []
        for iss in canonical_issues:
            iid = iss["issue_id"]
            linked = issue_note_agg.get(iid, [])
            has_note = 1 if linked else 0
            note_exc = "\n---\n".join(ch["chunk_text"][:260] for ch in linked[:2]) if linked else ""
            note_src = "、".join(dict.fromkeys(ch["source_file"] for ch in linked[:3])) if linked else ""
            cat_rows.append((
                iid, iss["subject"], iss["title"], iss["query_text"], iss["summary"],
                json.dumps(iss["statutes"], ensure_ascii=False),
                json.dumps(iss["keywords"], ensure_ascii=False),
                note_exc, note_src, has_note, iss["weight"], iss["origin"], now_iso,
            ))
            st_text = " ".join(iss["statutes"])
            fts_issue_rows.append((
                iid, iss["subject"], iss["title"], st_text, note_exc[:300],
                extract_cjk_search_tokens(f"{iss['subject']} {iss['title']} {iss['summary']} {st_text} {' '.join(iss['keywords'])}"),
            ))
            for st in iss["statutes"]:
                vs = reg.resolve_and_validate_canonical(st, for_display=True)
                if vs and "第" in vs and vs.endswith("條"):
                    lw, rest = vs.split("第", 1)
                    ano = rest[:-1]
                    sim_rows.append((lw, ano, vs, iid, float(iss["weight"]), has_note))

        conn.executemany(
            "INSERT OR REPLACE INTO issues_catalog VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            cat_rows,
        )
        conn.executemany(
            "INSERT OR REPLACE INTO statute_issues_map VALUES (?,?,?,?,?,?)",
            sim_rows,
        )
        conn.executemany(
            "INSERT INTO issues_fts (issue_id, subject, title, statutes_text, note_excerpt, search_tokens) VALUES (?,?,?,?,?,?)",
            fts_issue_rows,
        )

        # 4e) judgment_issue_labels
        all_labels = list(staged_labels.values())
        conn.executemany(
            """
            INSERT OR IGNORE INTO judgment_issue_labels (
                jid, norm_key, case_id, court, case_date,
                law_name, article_no, canonical_statute, issue_id,
                authority_score, holding_score, is_substantive_holding, is_reference_worthy, citation_count,
                final_rank_score, stance_cluster, holding_quote, subject, source_db,
                short_title, superseded_ref, human_verified
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            all_labels,
        )

        # 4e.2) 100% 重放人工校準覆寫（`human_verified=1`，永不被規則引擎洗掉！）
        for nk_o, iid_o, ost_o, rd_o, is_ex_o, sti_o, _ts_o in override_rows:
            if ost_o:
                conn.execute(
                    "UPDATE judgment_issue_labels SET stance_cluster=?, human_verified=1, final_rank_score=final_rank_score+? WHERE norm_key=? AND issue_id=?",
                    (ost_o, float(rd_o or 0.0), nk_o, iid_o),
                )
            else:
                conn.execute(
                    "UPDATE judgment_issue_labels SET human_verified=1, final_rank_score=final_rank_score+? WHERE norm_key=? AND issue_id=?",
                    (float(rd_o or 0.0), nk_o, iid_o),
                )
            if sti_o:
                conn.execute(
                    "UPDATE judgment_issue_labels SET short_title=?, human_verified=1 WHERE norm_key=? AND issue_id=?",
                    (sti_o, nk_o, iid_o),
                )

        # 4f) labeled_judgments_fts（僅索引實質/官方參考/權威>=60，保持精實高效）
        fts_jud_rows = []
        for row in all_labels:
            auth_sc, is_sub, is_ref = row[9], row[11], row[12]
            if not (is_sub == 1 or is_ref == 1 or auth_sc >= 60.0):
                continue
            fts_jud_rows.append((
                row[1], row[2], row[3], row[4], row[7], row[8], row[17], row[15], row[16],
                extract_cjk_search_tokens(f"{row[2]} {row[7]} {row[15]} {row[16][:180]}"),
            ))
        conn.executemany(
            "INSERT INTO labeled_judgments_fts VALUES (?,?,?,?,?,?,?,?,?,?)",
            fts_jud_rows,
        )

    audit_path = Path(audit_out_path) if audit_out_path else Path(DATA_DIR) / "label_audit_sample_50.md"
    generate_audit_sample_report(target_db, audit_path)

    reg_stats = reg.get_stats()
    return {
        "status": "ok",
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "db_size_mb": round(target_db.stat().st_size / (1024 * 1024), 2) if target_db.exists() else 0.0,
        "canonical_issues_count": len(canonical_issues),
        "user_note_chunks_count": len(note_chunks),
        "note_issue_links_count": len(note_links),
        "statute_exam_links_count": len(exam_links_rows),
        "scoring_standards_count": len(ss_rows),
        "constitutional_cases_indexed_count": len(cc_rows),
        "eval_weak_mastery_seeded_count": len(eval_weak_rows),
        "human_overrides_replayed": len(override_rows),
        "statute_issues_map_count": len(sim_rows),
        "judgment_labels_count": len(all_labels),
        "fts_judgments_count": len(fts_jud_rows),
        "reference_judgments_preserved": len(ref_rows),
        "scanned_1m_rows": scanned_1m_rows,
        "ingested_1m_labels": ingested_1m_labels,
        "max_1m_rowid_covered": max_1m_rowid_total,
        "blocked_fake_cases": blocked_fake,
        "blocked_invalid_statutes_at_write": blocked_invalid_stat + reg_stats["blocked_invalid_count"],
        "registry_laws": reg_stats["law_count"],
        "registry_articles": reg_stats["article_count"],
        "audit_sample_path": str(audit_path),
    }


def generate_audit_sample_report(db_path: Path, out_md_path: Path, *, sample_size: int = 50, seed: int = 2026) -> Dict[str, Any]:
    """產出 UTF-8 分層隨機 50 篇抽檢表（零重複案號、真實高院／地院、`✅` vs `⚪` 明確區辨）。"""
    rng = random.Random(seed)
    conn = open_sqlite_ro(db_path, timeout=30.0)
    try:
        used_cases: Set[str] = set()

        def _fetch(where_sql: str, cap: int) -> List[Dict[str, Any]]:
            rows = conn.execute(
                f"""
                SELECT l.case_id, l.norm_key, l.court, l.case_date, l.authority_score, l.is_reference_worthy,
                       l.is_substantive_holding, l.stance_cluster, l.canonical_statute,
                       COALESCE(c.title, l.issue_id) AS issue_title, l.holding_quote
                FROM judgment_issue_labels l
                LEFT JOIN canonical_issues c ON c.issue_id = l.issue_id
                WHERE {where_sql}
                ORDER BY l.final_rank_score DESC
                LIMIT ?
                """,
                (int(cap * 10),),
            ).fetchall()
            lst = [dict(r) for r in rows]
            rng.shuffle(lst)
            out_chunk: List[Dict[str, Any]] = []
            for item in lst:
                ck = str(item.get("norm_key") or item.get("case_id") or "")
                cid_k = str(item.get("case_id") or "").strip()
                if not ck or ck in used_cases or cid_k in used_cases:
                    continue
                used_cases.add(ck)
                used_cases.add(cid_k)
                out_chunk.append(item)
                if len(out_chunk) >= cap:
                    break
            return out_chunk

        picked: List[Dict[str, Any]] = []
        picked.extend(_fetch("l.authority_score >= 95 AND l.is_substantive_holding = 1", 12))
        picked.extend(_fetch("l.authority_score >= 90 AND l.authority_score < 95 AND l.is_reference_worthy = 1", 10))
        picked.extend(_fetch("l.authority_score >= 80 AND l.authority_score < 90 AND l.is_substantive_holding = 1", 8))
        picked.extend(_fetch("l.authority_score >= 60 AND l.authority_score < 80 AND l.is_substantive_holding = 1", 6))
        picked.extend(_fetch("l.authority_score >= 60 AND l.authority_score < 80 AND l.is_substantive_holding = 0", 4))
        picked.extend(_fetch("l.authority_score < 60 AND l.is_substantive_holding = 1", 5))
        picked.extend(_fetch("l.authority_score < 60 AND l.is_substantive_holding = 0", 5))
        picked = picked[:sample_size]
    finally:
        conn.close()

    lines = [
        "# 裁判自動分類打分抽檢表 (v5.1 Clean Canonical + 7.5M Stratified Audit Sample 50)",
        "",
        f"- 產生時間：{datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"- 抽檢筆數：{len(picked)}",
        "",
        "| # | 案號 | 權威分 | 官方參考 | 實質核心 | 見解分群 | 歸屬爭點 / 法條 | 要旨摘錄 |",
        "|---|---|---:|---:|---:|---|---|---|",
    ]
    for idx, r in enumerate(picked, 1):
        ref_icon = "🌟" if r["is_reference_worthy"] else "-"
        sub_icon = "✅" if r["is_substantive_holding"] else "⚪"
        quote = re.sub(r"[\r\n|]+", " ", str(r["holding_quote"] or "")).strip()[:82]
        iss_t = re.sub(r"[\r\n|]+", " ", str(r["issue_title"] or "")).strip()[:42]
        lines.append(
            f"| {idx} | {r['case_id']} | {int(r['authority_score'])} | {ref_icon} | {sub_icon} | "
            f"{r['stance_cluster']} | {r['canonical_statute']}｜{iss_t} | {quote} |"
        )
    out_md_path.parent.mkdir(parents=True, exist_ok=True)
    out_md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"written": len(picked), "path": str(out_md_path)}


# ==============================================================================
# 運行期查詢 API（供 query_service / Streamlit / API / MCP 共用）
# ==============================================================================
def pick_three_representatives_for_group(judgments: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not judgments:
        return {"reference_rep": None, "earliest_rep": None, "latest_rep": None, "others": [], "total_count": 0}

    def _row_key(item: Dict[str, Any]) -> str:
        return str(item.get("norm_key") or item.get("case_id") or "")

    ref_sorted = sorted(
        judgments,
        key=lambda x: (
            int(x.get("is_reference_worthy") or 0),
            float(x.get("authority_score") or 0),
            float(x.get("final_rank_score") or 0),
        ),
        reverse=True,
    )
    ref_rep = ref_sorted[0]
    used = {_row_key(ref_rep)}

    dated = [j for j in judgments if re.match(r"^\d{4}-\d{2}-\d{2}$", str(j.get("case_date") or ""))]
    earliest_rep = None
    if dated:
        earliest_cands = sorted(dated, key=lambda x: (str(x["case_date"]), -float(x.get("final_rank_score") or 0)))
        for c in earliest_cands:
            if _row_key(c) not in used:
                earliest_rep = c
                used.add(_row_key(c))
                break
        if earliest_rep is None:
            earliest_rep = earliest_cands[0]

    latest_rep = None
    if dated:
        latest_cands = sorted(dated, key=lambda x: (str(x["case_date"]), float(x.get("final_rank_score") or 0)), reverse=True)
        for c in latest_cands:
            if _row_key(c) not in used:
                latest_rep = c
                used.add(_row_key(c))
                break
        if latest_rep is None:
            latest_rep = latest_cands[0]

    others = [
        j for j in sorted(judgments, key=lambda x: float(x.get("final_rank_score") or 0), reverse=True)
        if _row_key(j) not in used
    ]
    return {
        "reference_rep": ref_rep,
        "earliest_rep": earliest_rep,
        "latest_rep": latest_rep,
        "others": others,
        "total_count": len(judgments),
    }


def get_statute_fused_issues_and_reps(
    law_name: str,
    article_no: str,
    *,
    db_path: Optional[Path] = None,
    only_with_notes: bool = False,
    only_reference_worthy: bool = False,
    search_kw: str = "",
    extra_limit: int = 30,
    max_issues: int = 15,
    per_issue_limit: int = 120,
    notes_limit: int = 120,
) -> Dict[str, Any]:
    from crawler_reference_judgments import get_statute_issue_db_path, normalize_law_name
    p = Path(db_path) if db_path else get_statute_issue_db_path()
    norm_lw = normalize_law_name(law_name)
    norm_art = normalize_article_no(article_no)
    canon = f"{norm_lw}第{norm_art}條"
    disp_lw = normalize_canonical_law(law_name, for_display=True)
    canon_disp = f"{disp_lw}第{norm_art}條"
    if not p.exists():
        return {"canonical_statute": canon_disp, "issues": [], "user_notes": [], "notes_total_count": 0, "exam_links": [], "weak_info": None, "total_judgments": 0}

    conn = open_sqlite_ro(p, timeout=30.0, use_ssd_mirror=True)
    try:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "statute_issues_map" not in tbls or "issues_catalog" not in tbls:
            return {"canonical_statute": canon_disp, "issues": [], "user_notes": [], "notes_total_count": 0, "exam_links": [], "weak_info": None, "total_judgments": 0}

        # 讀取 Loop A 人工排除名單與個人弱點狀態
        excluded_pairs: Set[Tuple[str, str]] = set()
        if "human_label_overrides" in tbls:
            for nk_e, iid_e in conn.execute("SELECT norm_key, issue_id FROM human_label_overrides WHERE is_excluded = 1").fetchall():
                excluded_pairs.add((str(nk_e), str(iid_e)))
        weak_map: Dict[str, Dict[str, Any]] = {}
        if "issue_mastery" in tbls:
            for miid, mhits, mmiss, mef in conn.execute("SELECT issue_id, hits, misses, ease_factor FROM issue_mastery WHERE misses > 0 OR ease_factor < 2.3").fetchall():
                weak_map[str(miid)] = {"hits": int(mhits or 0), "misses": int(mmiss or 0), "ease_factor": float(mef or 2.5)}

        sql = """
            SELECT c.issue_id, c.subject, c.title, c.summary, c.note_excerpt, c.note_source,
                   c.has_user_note, c.weight, c.origin, m.relevance
            FROM statute_issues_map m
            JOIN issues_catalog c ON m.issue_id = c.issue_id
            WHERE (m.law_name IN (?, ?) AND m.article_no = ?) OR m.canonical_statute IN (?, ?)
        """
        params: List[Any] = [norm_lw, disp_lw, norm_art, canon, canon_disp]
        if only_with_notes:
            sql += " AND c.has_user_note = 1"
        sql += " ORDER BY c.has_user_note DESC, c.weight DESC, m.relevance DESC"

        issue_rows = conn.execute(sql, params).fetchall()
        kw_low = str(search_kw or "").strip().lower()
        out_issues: List[Dict[str, Any]] = []
        total_juds = 0
        weak_info_hit: Optional[Dict[str, Any]] = weak_map.get(canon_disp) or weak_map.get(canon)

        j_cols_existing = {r[1] for r in conn.execute("PRAGMA table_info(judgment_issue_labels)").fetchall()}
        extra_llm_sel = (
            ", llm_verified, llm_issue_name, llm_stance, llm_superseded, llm_superseded_reason, llm_summary"
            if "llm_summary" in j_cols_existing
            else ", llm_verified"
        )
        if "short_title" in j_cols_existing:
            extra_llm_sel += ", short_title, superseded_ref, human_verified"

        for ir in issue_rows[:max(1, int(max_issues))]:
            iid = str(ir["issue_id"])
            if kw_low:
                blob = f"{ir['title']} {ir['summary']} {ir['note_excerpt']}".lower()
                if kw_low not in blob:
                    continue
            order_hv = "human_verified DESC, " if "human_verified" in j_cols_existing else ""
            j_sql = f"""
                SELECT norm_key, case_id, court, case_date, authority_score, holding_score,
                       is_substantive_holding, is_reference_worthy, citation_count,
                       final_rank_score, stance_cluster, holding_quote, source_db{extra_llm_sel}
                FROM judgment_issue_labels
                WHERE canonical_statute IN (?, ?) AND issue_id = ?
            """
            j_params: List[Any] = [canon, canon_disp, iid]
            if only_reference_worthy:
                j_sql += " AND is_reference_worthy = 1"
            j_sql += f" ORDER BY {order_hv}llm_verified DESC, final_rank_score DESC LIMIT ?"
            j_params.append(max(20, int(per_issue_limit)))
            j_rows = [
                dict(x) for x in conn.execute(j_sql, j_params).fetchall()
                if (str(x["norm_key"]), iid) not in excluded_pairs
            ]
            if only_reference_worthy and not j_rows:
                continue
            total_juds += len(j_rows)

            by_stance: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for jr in j_rows:
                by_stance[str(jr.get("stance_cluster") or "主流實務見解")].append(jr)

            stance_groups = []
            for stance_name, grp in by_stance.items():
                picked = pick_three_representatives_for_group(grp)
                picked["others"] = picked["others"][:extra_limit]
                stance_groups.append({"stance": stance_name, **picked})

            w_it = weak_map.get(iid)
            if w_it and weak_info_hit is None:
                weak_info_hit = {"issue_id": iid, "title": str(ir["title"] or ""), **w_it}

            out_issues.append({
                "issue_id": iid,
                "subject": str(ir["subject"] or ""),
                "title": str(ir["title"] or ""),
                "summary": str(ir["summary"] or ""),
                "note_excerpt": str(ir["note_excerpt"] or ""),
                "note_source": str(ir["note_source"] or ""),
                "has_user_note": int(ir["has_user_note"] or 0),
                "weight": float(ir["weight"] or 1.0),
                "origin": str(ir["origin"] or ""),
                "judgment_count": len(j_rows),
                "stance_groups": stance_groups,
                "weak_info": w_it,
            })

        # P46 移除 LIMIT 12 硬截斷：完整計數並支援全部個人筆記檢視
        user_notes_out: List[Dict[str, Any]] = []
        notes_total_count = 0
        if "user_note_chunks" in tbls:
            notes_total_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM user_note_chunks WHERE statutes_json LIKE ? OR statutes_json LIKE ?",
                    (f'%"{canon_disp}"%', f'%"{canon}"%'),
                ).fetchone()[0]
            )
            un_rows = conn.execute(
                """
                SELECT chunk_id, source_file, subject, chunk_text, statutes_json
                FROM user_note_chunks
                WHERE statutes_json LIKE ? OR statutes_json LIKE ?
                ORDER BY CASE WHEN chunk_id LIKE 'uquick::%' THEN 0 ELSE 1 END, updated_at DESC
                LIMIT ?
                """,
                (f'%"{canon_disp}"%', f'%"{canon}"%', max(1, int(notes_limit))),
            ).fetchall()
            user_notes_out = [dict(r) for r in un_rows]

        # P46 歷屆考題反向聯通
        exam_links_out: List[Dict[str, Any]] = []
        if "statute_exam_links" in tbls:
            el_rows = conn.execute(
                """
                SELECT link_id, exam_year, subject, question_no, question_preview, source_file
                FROM statute_exam_links
                WHERE canonical_statute IN (?, ?)
                ORDER BY exam_year DESC, question_no ASC
                LIMIT 30
                """,
                (canon_disp, canon),
            ).fetchall()
            exam_links_out = [dict(r) for r in el_rows]

        # P47 歷屆評分標準給分點反向聯通
        scoring_stds_out: List[Dict[str, Any]] = []
        if "exam_scoring_standards" in tbls:
            ss_q = conn.execute(
                """
                SELECT std_id, domain, topic, keyword, precedent_reference, rubric_excerpt, case_url, source_file
                FROM exam_scoring_standards
                WHERE canonical_statute IN (?, ?)
                LIMIT 10
                """,
                (canon_disp, canon),
            ).fetchall()
            scoring_stds_out = [dict(r) for r in ss_q]

        return {
            "canonical_statute": canon_disp,
            "issues": out_issues,
            "user_notes": user_notes_out,
            "notes_total_count": notes_total_count,
            "exam_links": exam_links_out,
            "scoring_standards": scoring_stds_out,
            "weak_info": weak_info_hit,
            "total_judgments": total_juds,
        }
    finally:
        conn.close()


def search_user_note_chunks_fts(
    query: str,
    *,
    db_path: Optional[Path] = None,
    subject_filter: str = "",
    limit: int = 10,
) -> List[Dict[str, Any]]:
    """P46 統一無損個人筆記 FTS5 全文檢索入口（供 QA / 教科書 / 案情 X 光 / MCP 共用）。"""
    from crawler_reference_judgments import get_statute_issue_db_path
    p = Path(db_path) if db_path else get_statute_issue_db_path()
    if not p.exists():
        return []
    fts_expr = build_fts_query_expression(query)
    if not fts_expr:
        return []
    conn = open_sqlite_ro(p, timeout=15.0, use_ssd_mirror=True)
    try:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "user_note_chunks_fts" not in tbls:
            return []
        sql = """
            SELECT chunk_id, source_file, subject, statutes_text, chunk_text
            FROM user_note_chunks_fts
            WHERE user_note_chunks_fts MATCH ?
        """
        params: List[Any] = [fts_expr]
        if subject_filter and subject_filter not in ("全部", "全部考科"):
            sql += " AND subject LIKE ?"
            params.append(f"%{subject_filter}%")
        sql += " LIMIT ?"
        params.append(max(1, int(limit)))
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    except Exception as exc:
        logger.debug("search_user_note_chunks_fts skipped: %s", exc)
        return []
    finally:
        conn.close()


def search_fused_issues_and_judgments(
    query: str,
    *,
    db_path: Optional[Path] = None,
    statute_filter: str = "",
    subject_filter: str = "",
    only_with_notes: bool = False,
    only_reference_worthy: bool = False,
    limit: int = 25,
) -> Dict[str, Any]:
    from crawler_reference_judgments import get_statute_issue_db_path
    p = Path(db_path) if db_path else get_statute_issue_db_path()
    if not p.exists():
        return {"issues": [], "judgments": []}
    conn = open_sqlite_ro(p, timeout=30.0, use_ssd_mirror=True)
    try:
        fts_expr = build_fts_query_expression(query)
        st_norm = extract_grounded_statutes(statute_filter, limit=1, for_display=True)
        st_canon = st_norm[0] if st_norm else str(statute_filter or "").strip()

        if fts_expr:
            i_sql = """
                SELECT c.*
                FROM issues_fts f
                JOIN issues_catalog c ON f.issue_id = c.issue_id
                WHERE issues_fts MATCH ?
            """
            i_params: List[Any] = [fts_expr]
        else:
            i_sql = "SELECT * FROM issues_catalog c WHERE 1=1"
            i_params = []
        if only_with_notes:
            i_sql += " AND c.has_user_note = 1"
        if subject_filter and subject_filter != "全部考科":
            i_sql += " AND c.subject LIKE ?"
            i_params.append(f"%{subject_filter}%")
        if st_canon:
            i_sql += " AND c.statutes_json LIKE ?"
            i_params.append(f"%{st_canon}%")
        i_sql += " ORDER BY c.has_user_note DESC, c.weight DESC LIMIT ?"
        i_params.append(limit)
        issues_out = [dict(r) for r in conn.execute(i_sql, i_params).fetchall()]

        if fts_expr:
            j_sql = """
                SELECT l.*
                FROM (
                    SELECT norm_key, canonical_statute, issue_id
                    FROM labeled_judgments_fts
                    WHERE labeled_judgments_fts MATCH ?
                    LIMIT 160
                ) f
                JOIN judgment_issue_labels l
                  ON l.norm_key = f.norm_key AND l.canonical_statute = f.canonical_statute AND l.issue_id = f.issue_id
                WHERE 1=1
            """
            j_params: List[Any] = [fts_expr]
        else:
            j_sql = "SELECT * FROM judgment_issue_labels l WHERE 1=1"
            j_params = []
        if only_reference_worthy:
            j_sql += " AND l.is_reference_worthy = 1"
        if subject_filter and subject_filter != "全部考科":
            j_sql += " AND l.subject LIKE ?"
            j_params.append(f"%{subject_filter}%")
        if st_canon:
            j_sql += " AND l.canonical_statute = ?"
            j_params.append(st_canon)
        j_sql += " ORDER BY l.is_reference_worthy DESC, l.authority_score DESC, l.final_rank_score DESC LIMIT ?"
        j_params.append(limit)
        jud_out = [dict(r) for r in conn.execute(j_sql, j_params).fetchall()]

        return {"issues": issues_out, "judgments": jud_out}
    finally:
        conn.close()
