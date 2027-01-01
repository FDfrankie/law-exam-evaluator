# -*- coding: utf-8 -*-
"""
engines/rubric_distiller.py
===========================
LawExamData P49 Track 3：評分標準蒸餾與國考爭點量規引擎（Scoring Standards Distillation）。

核心設計：
1. 三層自適應後端（3-Tier Adaptive Backend）：
   - Tier 1 (`api_llm`)：自動偵測外部 API Key（GEMINI / OPENAI / ANTHROPIC）或本機 LLM（Ollama / vLLM，快速短逾時探測）。
   - Tier 2 (`native_llm`)：支援匯出高優先待精標樣本（`--export-prompts`）與匯入原生 LLM 精標檢查點 JSON（`--import-native`）。
   - Tier 3 (`grounded_distill`)：確定性扎根蒸餾回退引擎，逐筆讀取唯讀 `exam_scoring_standards` 與原始 `scoring_standards/*.json` 裁判全文，產出零幻覺、具個案涵攝事實錨點之結構化評分量規。
2. 100% 嚴格法條扎根驗證（Strict Groundedness）：
   - 所有輸出 `statute_refs` 先行執行案號遮罩與台灣法典簡稱展開（如 `涉民法`→`涉外民事法律適用法`，避免被誤抽為 `民法第8條`/`第6條`）。
   - 透過 `engines.statute_registry` O(1) 白名單（51,450+ 條現行全國法規）驗證，並支援 `six_codes_engine.get_article_content()` 次級備援核實。
   - 無效或幻覺條號一律剔除並記錄於統計報表，絕不放行。
3. 嚴格唯讀保護與 DriveFS 安全：
   - `statute_issue_index.db` 僅透過 `engines.storage_manager.open_sqlite_ro()` 以 `mode=ro` 開啟（自動鏡像至 `%TEMP%` SSD 加速讀取）。
   - 僅寫入 `data/llm_enrichment/track3_rubrics/`，採暫存檔寫完後 `os.replace` 原子替換並支援斷點續跑（`--resume`）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import socket
import sys
import tempfile
import time
import urllib.parse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from config import DATA_DIR, get_gemini_api_key
from engines.common_utils import (
    _tcp_port_open as _probe_tcp_port,
    atomic_write_json as _atomic_write_json,
    atomic_write_jsonl as _atomic_write_jsonl,
    detect_available_backend as _cu_detect_available_backend,
    normalize_subject as _cu_normalize_subject,
    now_iso as _utc_now_iso,
)
from engines.statute_registry import (
    CANON_STATUTE_STRICT_RE,
    cn_or_arabic_to_int,
    get_statute_registry,
    mask_case_numbers,
    normalize_canonical_law,
)
from engines.storage_manager import open_sqlite_ro

logger = logging.getLogger(__name__)

BASE_ROOT = CODE_DIR.parent
DEFAULT_DB_PATH = Path(DATA_DIR) / "statute_issue_index.db"
DEFAULT_RAW_STANDARDS_DIR = BASE_ROOT / "scoring_standards"
DEFAULT_OUTPUT_DIR = Path(DATA_DIR) / "llm_enrichment" / "track3_rubrics"
DEFAULT_OUTPUT_JSONL = DEFAULT_OUTPUT_DIR / "distilled_exam_rubrics.jsonl"
DEFAULT_SUMMARY_JSON = DEFAULT_OUTPUT_DIR / "summary.json"
DEFAULT_NATIVE_CHECKPOINT = DEFAULT_OUTPUT_DIR / "native_llm_rubrics.json"

# 台灣法典簡稱／別名強制展開（長詞優先，阻斷「涉民法第8條」誤截為「民法第8條」）
_LOCAL_LAW_ALIAS_FIXES: Tuple[Tuple[str, str], ...] = (
    ("涉民法", "涉外民事法律適用法"),
    ("公平法", "公平交易法"),
    ("勞基法", "勞動基準法"),
    ("證交法", "證券交易法"),
    ("消保法", "消費者保護法"),
    ("金保法", "金融消費者保護法"),
    ("納保法", "納稅者權利保護法"),
    ("營秘法", "營業秘密法"),
    ("智財審理法", "智慧財產案件審理法"),
    ("消債條例", "消費者債務清理條例"),
    ("國賠法", "國家賠償法"),
    ("行程法", "行政程序法"),
    ("行訴法", "行政訴訟法"),
    ("民訴法", "民事訴訟法"),
    ("刑訴法", "刑事訴訟法"),
    ("民訴", "民事訴訟法"),
    ("刑訴", "刑事訴訟法"),
    ("行訴", "行政訴訟法"),
    ("強執法", "強制執行法"),
    ("強執", "強制執行法"),
    ("家事法", "家事事件法"),
    ("個資法", "個人資料保護法"),
    ("健保法", "全民健康保險法"),
    ("兩公約施行法", "公民與政治權利國際公約及經濟社會文化權利國際公約施行法"),
)

# 已知在 DB canonical_statute 欄位中因舊版截斷正則產生的跨法典誤植防護
_DOMAIN_STATUTE_BLOCKLIST: Dict[str, Set[str]] = {
    "國際私法": {"民法第6條", "民法第8條"},
    "涉外民事法律適用法": {"民法第6條", "民法第8條"},
}

# 泛用停用詞（禁止進入 must_hit_keywords）
_STOP_KEYWORDS: Set[str] = {
    "法院", "判決", "裁定", "規定", "主張", "適用", "問題", "行為", "法律", "本件",
    "原審", "上訴", "被上訴人", "上訴人", "原告", "被告", "聲請人", "相對人", "當事人",
    "案件", "權利", "義務", "人民", "機關", "部分", "原則", "理論", "概念", "爭議",
    "核心", "審查", "判斷", "認定", "解釋", "範圍", "程序", "要件", "效果", "情形",
    "事項", "事實", "證據", "理由", "意見", "表示", "內容", "關係", "依據", "相關",
    "其他", "一般", "主要", "重要", "具體", "明確", "特定", "一定", "以上", "以下",
    "以及", "或依", "係指", "所謂", "最高法院", "最高行政法院", "地方法院", "高等法院",
    "教授", "大法官", "通說", "實務", "學說", "見解", "認為", "指出", "強調",
    "民法", "刑法", "憲法", "民事訴訟法", "刑事訴訟法", "行政程序法", "行政訴訟法",
    "公司法", "證券交易法", "保險法", "票據法", "勞動基準法", "公平交易法",
    "訴訟費用", "第一審", "第二審", "第三審", "法理體系", "選輯", "參考價值",
}

# 裁判主文／程式性套語（禁止進入 key_subsumption_facts）
_BOILERPLATE_FACT_RE = re.compile(
    r"(?:^主\s*文|^訴訟費用|^上訴駁回|^如對本判決|^如不服本裁定|^中\s*華\s*民\s*國|"
    r"委任訴訟代理人|選任辯護人|法定代理人|書記官|審判長法官|法官\s*[\u4e00-\u9fff]{2,4}$|"
    r"上列當事人間|提起上訴，本院判決如下|提起訴願|於中華民國\d+年\d+月\d+日言詞辯論終結|"
    r"正本係照原本作成|得於收受送達後|送達後\d+日內|不得上訴|本判決不得上訴|"
    r"附表\s*[一二三四五\d]|^編號\s*\d+|住[\u4e00-\u9fff]+[市縣區鄉鎮])"
)

_COURT_SHORT_MAP: Tuple[Tuple[str, str], ...] = (
    ("最高行政法院", "最高行政法院"),
    ("最高法院", "最高法院"),
    ("憲法法庭", "憲法法庭"),
    ("司法院大法官", "司法院大法官"),
    ("智慧財產及商業法院", "智商法院"),
    ("智慧財產法院", "智慧財產法院"),
    ("懲戒法院", "懲戒法院"),
    ("臺北高等行政法院", "北高行"),
    ("臺中高等行政法院", "中高行"),
    ("高雄高等行政法院", "高高行"),
    ("臺灣高等法院臺中分院", "臺中高分院"),
    ("臺灣高等法院臺南分院", "臺南高分院"),
    ("臺灣高等法院高雄分院", "高雄高分院"),
    ("臺灣高等法院花蓮分院", "花蓮高分院"),
    ("臺灣高等法院", "臺灣高院"),
    ("台灣高等法院", "臺灣高院"),
    ("福建高等法院金門分院", "金門高分院"),
)

_FULLWIDTH_TRANS = str.maketrans("０１２３４５６７８９（）－　", "0123456789()- ")
_SIX_CODES_CACHE: Dict[Tuple[str, str], bool] = {}
_VALIDATE_REF_CACHE: Dict[Tuple[str, str], Optional[str]] = {}
_SIX_CODES_LOADED_OK: Optional[bool] = None

_SUBJ_NORM_MAP: Dict[str, str] = {
    "民法總則": "民法",
    "民法物權": "民法",
    "民法債編": "民法",
    "民法親屬繼承": "民法",
    "民法": "民法",
    "民事訴訟法": "民事訴訟法",
    "刑法總則": "刑法",
    "刑法分則": "刑法",
    "刑法": "刑法",
    "刑事訴訟法": "刑事訴訟法",
    "國民法官法": "刑事訴訟法",
    "憲法與公法": "憲法",
    "行政法": "行政法",
    "稅法": "行政法",
    "公司法": "商事法",
    "公司法與證交法": "商事法",
    "證券交易法": "商事法",
    "保險法": "商事法",
    "票據法": "商事法",
    "海商法": "商事法",
    "金融消費者保護法": "商事法",
    "銀行法": "商事法",
    "營業秘密法": "智慧財產法",
    "專利法": "智慧財產法",
    "商標法": "智慧財產法",
    "著作權法": "智慧財產法",
    "公平交易法": "智慧財產法",
    "智財法與營業秘密": "智慧財產法",
    "智慧財產權法與營業秘密": "智慧財產法",
    "勞動社會法": "勞動法",
    "勞動法與社會法": "勞動法",
    "消費者保護法": "民事特別法",
    "國際私法": "國際私法",
    "國際公法": "國際公法",
    "大法庭裁定專題": "大法庭與決議",
    "裁判先例與決議": "大法庭與決議",
}


def normalize_subject(domain: str, topic: str = "", statutes: Optional[List[str]] = None) -> str:
    raw = str(domain or "").strip()
    return _cu_normalize_subject(raw, default=raw or "綜合", topic=topic, statutes=statutes)


def compute_rubric_id(source_id: str, source_file: str) -> str:
    raw = f"{source_id.strip()}|{source_file.strip()}".encode("utf-8")
    return f"rb_{hashlib.sha1(raw).hexdigest()[:16]}"


def detect_available_backend() -> Dict[str, Any]:
    """自動偵測可用的 LLM 後端（委派 `engines.common_utils.detect_available_backend`）。"""
    det = _cu_detect_available_backend()
    if det.get("available"):
        return det
    # 補檢查 Streamlit secrets / BYOK 金鑰
    if get_gemini_api_key():
        return {
            **det,
            "backend": "api_llm",
            "source_backend": "api_llm",
            "provider": "gemini",
            "tier": 1,
            "available": True,
        }
    return {
        **det,
        "backend": "grounded_distill",
        "source_backend": "grounded_distill",
        "provider": "offline_deterministic",
        "available": False,
    }


def _expand_local_aliases(text: str) -> str:
    s = str(text or "")
    for short_name, full_name in _LOCAL_LAW_ALIAS_FIXES:
        if short_name == "公平法":
            s = re.sub(r"(?<!不)公平法(?=\s*第)", full_name, s)
        elif short_name in ("民訴", "刑訴", "行訴", "強執"):
            s = re.sub(rf"(?<![\u4e00-\u9fff]){re.escape(short_name)}(?=\s*第)", full_name, s)
        else:
            s = re.sub(rf"(?<!外){re.escape(short_name)}(?=\s*第)", full_name, s)
    return s


def _verify_via_six_codes(law_name: str, article_no: str) -> bool:
    global _SIX_CODES_LOADED_OK
    # 若 StatuteRegistry 已完整載入 1,000+ 部全國法規，不重複觸發 DriveFS six_codes_engine 冷載入
    if _SIX_CODES_LOADED_OK is False:
        return False
    reg_stats = get_statute_registry().get_stats()
    if reg_stats.get("law_count", 0) >= 1000:
        return False
    key = (law_name, article_no)
    if key in _SIX_CODES_CACHE:
        return _SIX_CODES_CACHE[key]
    try:
        from six_codes_engine import get_article_content
        _SIX_CODES_LOADED_OK = True
        txt = get_article_content(law_name, article_no)
        ok = bool(txt and len(str(txt).strip()) > 3)
    except Exception:
        _SIX_CODES_LOADED_OK = False
        ok = False
    _SIX_CODES_CACHE[key] = ok
    return ok


def validate_statute_ref(raw_ref: str, *, domain: str = "", use_six_codes_fallback: bool = True) -> Optional[str]:
    """嚴格驗證單一法條字串並正規化回顯示鍵；無效或跨法典誤植一律回傳 None。"""
    cache_key = (str(raw_ref or ""), str(domain or ""))
    if cache_key in _VALIDATE_REF_CACHE:
        return _VALIDATE_REF_CACHE[cache_key]
    s = cache_key[0].translate(_FULLWIDTH_TRANS).strip()
    if not s:
        _VALIDATE_REF_CACHE[cache_key] = None
        return None
    s = re.sub(r"[《》「」『』\s]", "", s)
    m_zhi = re.match(
        r"^([\u4e00-\u9fff]{1,32}?(?:法|條例|規則|通則|細則|辦法|標準|憲法|增修條文))第([0-9一二三四五六七八九十百千〇零]+)條(?:之([0-9一二三四五六七八九十]+))?$",
        s,
    )
    if m_zhi:
        law_part = _expand_local_aliases(m_zhi.group(1) + "第").rstrip("第")
        base_i = cn_or_arabic_to_int(m_zhi.group(2))
        if not base_i or base_i <= 0:
            return None
        if m_zhi.group(3):
            sub_i = cn_or_arabic_to_int(m_zhi.group(3))
            ano = f"{base_i}-{sub_i}" if sub_i and sub_i > 0 else str(base_i)
        else:
            ano = str(base_i)
        s = f"{law_part}第{ano}條"
    else:
        s = _expand_local_aliases(s)

    reg = get_statute_registry()
    canon = reg.resolve_and_validate_canonical(s, for_display=True)
    if canon is None and use_six_codes_fallback:
        m = CANON_STATUTE_STRICT_RE.match(s)
        if m:
            law_name, ano = m.group(1), m.group(2)
            official = normalize_canonical_law(law_name, for_display=False)
            if _verify_via_six_codes(official, ano) or _verify_via_six_codes(law_name, ano):
                canon = f"{normalize_canonical_law(law_name, for_display=True)}第{ano}條"
    if canon is None:
        _VALIDATE_REF_CACHE[cache_key] = None
        return None
    blocked = _DOMAIN_STATUTE_BLOCKLIST.get(domain, set())
    if canon in blocked:
        _VALIDATE_REF_CACHE[cache_key] = None
        return None
    _VALIDATE_REF_CACHE[cache_key] = canon
    return canon


def extract_and_validate_statutes(
    *texts: str,
    domain: str = "",
    db_statute: str = "",
    seed_statutes: Optional[Iterable[str]] = None,
    limit: int = 12,
    audit_dropped: Optional[List[str]] = None,
) -> List[str]:
    """整合 seed（原生/主題核心條文）、DB canonical_statute 與內文抽取，100% 通過白名單驗證。"""
    reg = get_statute_registry()
    accepted: List[str] = []
    seen: Set[str] = set()

    def _try_add(cand: str) -> None:
        if len(accepted) >= limit:
            return
        raw = str(cand or "").strip()
        if not raw:
            return
        valid = validate_statute_ref(raw, domain=domain)
        if valid:
            if valid not in seen:
                seen.add(valid)
                accepted.append(valid)
        elif audit_dropped is not None and raw not in audit_dropped:
            audit_dropped.append(raw)

    for s in seed_statutes or ():
        _try_add(s)

    if db_statute:
        _try_add(db_statute)

    for txt in texts:
        if not txt or len(accepted) >= limit:
            continue
        expanded = _expand_local_aliases(str(txt))
        masked = mask_case_numbers(expanded)
        for st in reg.extract_grounded_statutes(masked, limit=limit * 2, for_display=True):
            _try_add(st)
            if len(accepted) >= limit:
                break

    return accepted


def verify_all_statutes_grounded(statute_refs: List[str]) -> bool:
    """檢查清單中每一條法條均 100% 通過嚴格實存白名單驗證。"""
    if not statute_refs:
        return True
    reg = get_statute_registry()
    reg._ensure_loaded()
    for st in statute_refs:
        s = str(st or "").strip()
        if reg.is_valid_canonical_statute(s):
            continue
        # 防護：官方全名內含「適用」（如「涉外民事法律適用法」）會被 _BAD_PREFIX_SUBSTRS 誤傷，
        # 此處僅放行精確比對官方 ChLaw 法典名且條號實存者。
        m = CANON_STATUTE_STRICT_RE.match(s)
        if m:
            raw_law, ano = m.group(1), m.group(2)
            official = normalize_canonical_law(raw_law, for_display=False)
            if official in reg._official_laws and reg.is_valid_statute(official, ano):
                continue
            if _verify_via_six_codes(official, ano):
                continue
        return False
    return True


def _clean_whitespace(text: str) -> str:
    s = str(text or "").translate(_FULLWIDTH_TRANS)
    s = re.sub(r"[\u00a0\t\r]+", " ", s)
    s = re.sub(r" {2,}", " ", s)
    return s.strip()


def _parse_case_meta(jid: str, case_url: str, source_file: str, domain: str, topic: str) -> Dict[str, Any]:
    """從 jid / case_url / source_file 解析法院、年份、案號與 exam_year_subject。"""
    raw_head = _clean_whitespace(jid)
    raw_head_nospace = re.sub(r"\s+", "", raw_head)
    sf_nospace = re.sub(r"[\s_]+", "", str(source_file or ""))

    year = 0
    case_no = ""
    court = ""

    cu_dec = urllib.parse.unquote(str(case_url or ""))
    m_cu = re.search(r"id=([A-Z]+),(\d{2,3}),([^,]+),(\d+),", cu_dec)
    if m_cu:
        year = int(m_cu.group(2))
        if not case_no:
            case_no = f"{year}年度{m_cu.group(3)}字第{m_cu.group(4)}號"

    m_cn = re.search(r"(\d{2,3}|[九十百〇零一二三四五六七八]{2,4})年度?([^\d字號]{1,8})字第(\d{1,6})號", raw_head_nospace)
    if not m_cn:
        m_cn = re.search(r"(\d{2,3})年度?([^\d字號_]{1,8})字第(\d{1,6})號", sf_nospace)
    if m_cn:
        yr_parsed = cn_or_arabic_to_int(m_cn.group(1))
        if yr_parsed and 1 <= yr_parsed <= 130:
            year = yr_parsed
        case_no = f"{year or m_cn.group(1)}年度{m_cn.group(2)}字第{m_cn.group(3)}號"

    if not case_no:
        m_const = re.search(r"(\d{2,3})年憲([判裁])字第(\d{1,5})號", raw_head_nospace)
        if m_const:
            year = int(m_const.group(1))
            case_no = f"{year}年憲{m_const.group(2)}字第{m_const.group(3)}號"
            court = "憲法法庭"

    for full_c, short_c in _COURT_SHORT_MAP:
        if full_c in raw_head_nospace or full_c in sf_nospace:
            court = short_c
            break
    if not court:
        m_dc = re.search(r"(臺灣|台灣|福建)([\u4e00-\u9fff]{2})地方法院", raw_head_nospace + sf_nospace)
        if m_dc:
            court = f"{m_dc.group(2)}地院"
        elif "TPSV" in cu_dec or "TPSM" in cu_dec:
            court = "最高法院"
        elif "TPAA" in cu_dec:
            court = "最高行政法院"
        elif "IPCV" in cu_dec or "IPCM" in cu_dec or "IPCA" in cu_dec:
            court = "智商法院"
        elif "TPHV" in cu_dec or "TPHM" in cu_dec:
            court = "臺灣高院"
        elif "TPBA" in cu_dec:
            court = "北高行"
        elif "TCBA" in cu_dec:
            court = "中高行"
        elif "KSBA" in cu_dec:
            court = "高高行"
        elif "裁判" in str(source_file) or "jud_" in str(source_file):
            court = "實務裁判"

    subj = normalize_subject(domain, topic)
    if year and court:
        exam_year_subject = f"{year}{court}｜{subj}"
    elif year:
        exam_year_subject = f"{year}年｜{subj}"
    elif court:
        exam_year_subject = f"{court}｜{subj}"
    else:
        exam_year_subject = f"國考評分標準｜{subj}"

    return {
        "year": year,
        "court": court,
        "case_no": case_no,
        "exam_year_subject": exam_year_subject,
        "subject": subj,
    }


def _parse_rubric_sections(excerpt: str) -> Dict[str, str]:
    """解析 DB `rubric_excerpt` 中的 【爭點】/【實務】/【學說】/【法理體系】 欄位。"""
    s = str(excerpt or "").strip()
    out: Dict[str, str] = {"core_issue": "", "majority_or_practice_view": "", "minority_or_scholarly_view": ""}
    if not s:
        return out
    patterns = (
        ("core_issue", r"【爭點】[：:\s]*([^【]+)"),
        ("majority_or_practice_view", r"【實務】[：:\s]*([^【]+)"),
        ("minority_or_scholarly_view", r"【學說】[：:\s]*([^【]+)"),
        ("doctrine_system", r"【法理體系】[：:\s]*([^【]+)"),
    )
    for k, pat in patterns:
        m = re.search(pat, s)
        if m:
            val = re.sub(r"\s+", " ", m.group(1)).strip()
            if k == "doctrine_system":
                if not out["majority_or_practice_view"]:
                    out["majority_or_practice_view"] = val
            else:
                out[k] = val
    if not out["core_issue"] and not out["majority_or_practice_view"]:
        out["core_issue"] = re.sub(r"\s+", " ", s)[:180].strip()
        out["majority_or_practice_view"] = re.sub(r"\s+", " ", s)[:300].strip()
    elif not out["core_issue"] and out["majority_or_practice_view"]:
        out["core_issue"] = out["majority_or_practice_view"][:120].strip()
    return out


def _clean_fact_glyphs(s: str) -> str:
    """清除裁判清單項次符號與私用區亂碼（如 ⒊ / ㈡ /  / ①）。"""
    t = str(s or "").strip()
    t = re.sub(r"[\uf000-\uf8ff\u2460-\u24ff\u3220-\u325f]+", "", t)
    t = re.sub(r"^(?:[一二三四五六七八九十]+[、\.．]|\d+[\.、．\)）]|\([一二三四五六七八九十\d]+\)|（[一二三四五六七八九十\d]+）)\s*", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _extract_case_subsumption_facts(judgment_text: str, topic: str, *, max_items: int = 3) -> List[str]:
    """從真實 `judgment_text` 抽取具體涵攝事實／法院認定錨點（排除程式性套語）。"""
    if not judgment_text:
        return []
    text = _clean_whitespace(judgment_text)
    if len(text) < 60:
        return []

    focus = text
    for marker in ("事實及理由", "本院之判斷", "得心證之理由", "理 由", "理由"):
        pos = text.find(marker)
        if 0 <= pos < int(len(text) * 0.65):
            focus = text[pos + len(marker):]
            break

    focus = re.sub(r"([。；])", r"\1\n", focus)
    raw_sents = [ln.strip(" ，、；：。") for ln in focus.splitlines()]

    priority_terms = (
        "爭點", "抗辯", "主張", "經查", "審酌", "足認", "難認", "違反", "不符", "構成",
        "成立", "無效", "撤銷", "解除", "駁回", "賠償", "沒收", "酌減", "時效", "代理",
        "歸扣", "分管", "抵押", "租賃", "傳聞", "詰問", "忠實", "內線", "保密", "調動",
        "解僱", "信賴", "重開", "既判", "競合", "保證人", "歸責", "自由", "準據法",
    )
    topic_bigrams = {topic[i:i + 2] for i in range(max(0, len(topic) - 1)) if re.match(r"[\u4e00-\u9fff]{2}", topic[i:i + 2])}

    scored: List[Tuple[int, str]] = []
    seen_prefix: Set[str] = set()
    for sent in raw_sents:
        if len(sent) < 22 or len(sent) > 190:
            continue
        if _BOILERPLATE_FACT_RE.search(sent):
            continue
        if len(re.findall(r"[\u4e00-\u9fff]", sent)) < 14:
            continue
        if sent.count("律師") >= 2 or "訴訟代理人" in sent or "被告選任" in sent:
            continue
        pref = sent[:16]
        if pref in seen_prefix:
            continue
        seen_prefix.add(pref)

        sc = 0
        for pt in priority_terms:
            if pt in sent:
                sc += 2
        for bg in topic_bigrams:
            if bg in sent:
                sc += 3
        if any(mk in sent for mk in ("查本件", "經核", "足見", "堪認", "核與", "系爭", "本院認", "係因", "原告主張", "被告抗辯", "上訴意旨")):
            sc += 4
        if 35 <= len(sent) <= 130:
            sc += 2
        if sc >= 3:
            cleaned = _clean_fact_glyphs(sent)
            if len(cleaned) >= 20:
                if not cleaned.endswith(("。", "？", "！")):
                    cleaned += "。"
                scored.append((sc, cleaned))

    scored.sort(key=lambda x: (-x[0], len(x[1])))
    out: List[str] = []
    for _, s in scored:
        if s not in out:
            out.append(s)
        if len(out) >= max_items:
            break
    return out


def _extract_keywords_clean(
    *texts: str,
    seed_keywords: Optional[Iterable[str]] = None,
    min_k: int = 3,
    max_k: int = 10,
) -> List[str]:
    """抽取 3–10 個高訊號評分關鍵詞，嚴格過濾泛用停用詞。"""
    out: List[str] = []
    seen: Set[str] = set()

    def _add(tok: str) -> None:
        t = re.sub(r"[「」『』《》【】（）()§\s，。；：、]+", "", str(tok or "")).strip()
        if not t or len(t) < 2 or len(t) > 16:
            return
        if t in _STOP_KEYWORDS or t in seen:
            return
        if re.fullmatch(r"[\d\-]+", t):
            return
        if re.fullmatch(r"第\d+(?:-\d+)?條", t):
            return
        seen.add(t)
        out.append(t)

    for kw in seed_keywords or ():
        for part in re.split(r"[\s,，、；/]+", str(kw or "")):
            _add(part)
            if len(out) >= max_k:
                return out

    blob = " ".join(str(t or "") for t in texts)
    blob = re.sub(r"第[0-9一二三四五六七八九十百千]+條(?:之[0-9一二三四五六七八九十]+)?", " ", blob)
    blob = mask_case_numbers(blob)
    for seg in re.findall(r"[\u4e00-\u9fff]{3,8}", blob):
        if any(seg.endswith(sfx) for sfx in ("原則", "理論", "責任", "請求權", "抗辯權", "抗辯", "義務", "處分", "要件", "效力", "法則", "主義", "競合", "除斥期間", "時效", "措施", "自由", "豁免", "標準", "權能")):
            _add(seg)
            if len(out) >= max_k:
                return out
    if len(out) < min_k:
        for seg in re.findall(r"[\u4e00-\u9fff]{3,6}", blob):
            _add(seg)
            if len(out) >= min_k:
                break
    return out[:max_k]


def _derive_common_pitfalls(views: Dict[str, str], topic: str, statute_refs: List[str]) -> List[str]:
    """從來源爭點／實務／學說之限制與但書嚴格推導常見扣分陷阱（零臆測）。"""
    pitfalls: List[str] = []
    blob = f"{views.get('core_issue', '')} {views.get('majority_or_practice_view', '')} {views.get('minority_or_scholarly_view', '')}"
    if "不得" in blob or "不予" in blob or "不適用" in blob:
        for m in re.finditer(r"([^。；，]{4,28}(?:不得|不予|不適用)[^。；，]{2,24})", blob):
            p = f"漏寫除外限制：{m.group(1).strip()}。"
            if p not in pitfalls:
                pitfalls.append(p)
            if len(pitfalls) >= 2:
                break
    if "但" in blob or "惟" in blob:
        for m in re.finditer(r"(?:但|惟)([^。；]{6,42})", blob):
            p = f"忽略但書條件：{m.group(1).strip()}。"
            if p not in pitfalls:
                pitfalls.append(p)
            if len(pitfalls) >= 3:
                break
    if "除斥期間" in blob or "時效" in blob:
        pitfalls.append("未區分消滅時效與除斥期間之起算點及法律效果（抗辯權發生 vs 權利消滅）。")
    if "競合" in blob:
        pitfalls.append("漏未交代請求權／罪名競合關係，或未說明從一重／自由競合之擇一依據。")
    if not pitfalls:
        st_hint = statute_refs[0] if statute_refs else topic[:16]
        pitfalls.append(f"僅列示 {st_hint} 條文結論而未先交代實務與學說爭議背景及涵攝要件。")
        pitfalls.append("忽略個案事實與構成要件／例外事由之逐項對應（跳躍結論扣分）。")
    return pitfalls[:4]


def _make_issue_spotting_hook(topic: str, core_issue: str, precedent: str) -> str:
    ci = re.sub(r"[。；\s]+$", "", str(core_issue or "")).strip()
    tp = re.sub(r"\s+", "", str(topic or "")).strip()
    if ci and len(ci) >= 12:
        prec_tag = f"（參 {precedent.strip()}）" if precedent and len(precedent.strip()) <= 36 and "選輯" not in precedent else ""
        return f"題幹出現「{tp}」相關事實時，應即時開標檢討：{ci}{prec_tag}。"
    return f"遇涉「{tp}」之事實配置，應逐項檢驗核心構成要件、實務見解與學說爭議。"


def load_native_llm_checkpoint(path: Path) -> Dict[str, Any]:
    """讀取原生 LLM 精標檢查點 JSON（含 topic_rubrics 與 flagship_records 兩層）。"""
    empty = {"topic_rubrics": {}, "flagship_records": {}}
    if not path.exists():
        return empty
    try:
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if not isinstance(payload, dict):
            return empty
        return {
            "topic_rubrics": payload.get("topic_rubrics") or {},
            "flagship_records": payload.get("flagship_records") or {},
        }
    except Exception as exc:
        logger.warning("Failed to load native LLM checkpoint %s: %s", path, exc)
        return empty


def _build_api_llm_caller(provider: str) -> Optional[Callable[[str], str]]:
    """建立 Tier 1 外部/本機 LLM 呼叫器（當環境具備金鑰或本機服務時啟用）。"""
    if provider == "gemini":
        key = get_gemini_api_key()
        if not key:
            return None
        try:
            from google import genai
            client = genai.Client(api_key=key)

            def _call(prompt: str) -> str:
                resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
                return str(getattr(resp, "text", "") or "")

            return _call
        except Exception as exc:
            logger.warning("Gemini API init failed: %s", exc)
            return None
    return None


def _read_raw_standard_json(raw_dir: Path, source_file: str, cache: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    if not source_file:
        return {}
    if source_file in cache:
        return cache[source_file]
    fp = raw_dir / source_file
    data: Dict[str, Any] = {}
    if fp.exists():
        try:
            with open(fp, "r", encoding="utf-8", errors="replace") as fh:
                parsed = json.load(fh)
            if isinstance(parsed, dict):
                data = parsed
        except Exception as exc:
            logger.debug("raw json read error %s: %s", source_file, exc)
    if len(cache) < 2500:
        cache[source_file] = data
    return data


def _extract_raw_extra_files(raw_dir: Path, db_source_files: Set[str]) -> List[Path]:
    """掃描 scoring_standards/ 中尚未收錄於 DB 的任何額外原始檔案（唯讀）。"""
    extras: List[Path] = []
    if not raw_dir.exists():
        return extras
    for entry in os.scandir(raw_dir):
        if not entry.is_file():
            continue
        if not entry.name.lower().endswith(".json"):
            continue
        if entry.name not in db_source_files:
            extras.append(Path(entry.path))
    return sorted(extras, key=lambda p: p.name)


def _match_topic_key(topic: str, rubric_excerpt: str, topic_map: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """依精確 topic 或前綴別名對應至 native_llm_rubrics.json 中的主題精標條目。"""
    if topic in topic_map:
        return topic_map[topic]
    for key, val in topic_map.items():
        aliases = val.get("topic_aliases") or []
        if topic in aliases:
            return val
    for key, val in topic_map.items():
        if key and key in rubric_excerpt:
            return val
    return None


def _distill_single_record(
    *,
    source_id: str,
    source_file: str,
    canonical_statute_db: str,
    domain: str,
    topic: str,
    keyword: str,
    precedent_reference: str,
    rubric_excerpt: str,
    case_url: str,
    raw_json: Dict[str, Any],
    topic_refinement: Optional[Dict[str, Any]],
    flagship_override: Optional[Dict[str, Any]],
    api_caller: Optional[Callable[[str], str]] = None,
    question_no: str = "",
) -> Tuple[Dict[str, Any], Dict[str, int]]:
    """蒸餾單一評分標準紀錄，回傳 `(record, stats_delta)`。"""
    stats_delta = {"dropped_invalid_statutes": 0, "accepted_statutes": 0, "api_called": 0}
    jid = str(raw_json.get("jid") or "")
    jt = str(raw_json.get("judgment_text") or "")
    eff_excerpt = rubric_excerpt or str(raw_json.get("scholarly_rubric") or "")
    eff_url = case_url or str(raw_json.get("case_url") or "")
    eff_prec = precedent_reference or str(raw_json.get("precedent_reference") or "")
    eff_domain = domain or str(raw_json.get("domain") or "綜合")
    eff_topic = topic or str(raw_json.get("topic") or "")
    eff_kw = keyword or str(raw_json.get("keyword") or "")

    meta = _parse_case_meta(jid, eff_url, source_file, eff_domain, eff_topic)
    dropped_list: List[str] = []

    seed_stats: List[str] = []
    if flagship_override and flagship_override.get("statute_refs"):
        seed_stats.extend(flagship_override["statute_refs"])
    if topic_refinement and topic_refinement.get("core_statute_refs"):
        seed_stats.extend(topic_refinement["core_statute_refs"])

    statute_refs = extract_and_validate_statutes(
        eff_excerpt,
        eff_topic,
        jt[:3500],
        domain=eff_domain,
        db_statute=canonical_statute_db,
        seed_statutes=seed_stats,
        limit=10,
        audit_dropped=dropped_list,
    )
    stats_delta["accepted_statutes"] += len(statute_refs)
    stats_delta["dropped_invalid_statutes"] += len(dropped_list)

    subject = normalize_subject(eff_domain, eff_topic, statute_refs)
    if meta["year"] and meta["court"]:
        exam_year_subject = f"{meta['year']}{meta['court']}｜{subject}"
    elif meta["court"]:
        exam_year_subject = f"{meta['court']}｜{subject}"
    else:
        exam_year_subject = f"國考評分標準｜{subject}"

    parsed_views = _parse_rubric_sections(eff_excerpt)
    case_facts = _extract_case_subsumption_facts(jt, eff_topic, max_items=3)

    if flagship_override:
        source_backend = "native_llm"
        topic_rubric_source = "native_llm"
        hook = str(flagship_override.get("issue_spotting_hook") or "").strip()
        views = flagship_override.get("majority_and_minority_views") or (
            topic_refinement.get("majority_and_minority_views") if topic_refinement else parsed_views
        )
        raw_facts = [_clean_fact_glyphs(f) for f in (flagship_override.get("key_subsumption_facts") or []) if str(f).strip()]
        for cf in case_facts:
            if len(raw_facts) >= 5:
                break
            cf_c = _clean_fact_glyphs(cf)
            if cf_c and cf_c not in raw_facts:
                raw_facts.append(cf_c)
        facts = [f if f.endswith(("。", "？", "！")) else (f + "。") for f in raw_facts if f][:5]
        seed_kw = flagship_override.get("must_hit_keywords") or (topic_refinement.get("must_hit_keywords") if topic_refinement else None)
        if seed_kw and len(seed_kw) >= 4:
            keywords = _extract_keywords_clean(seed_keywords=seed_kw, min_k=4, max_k=8)
        else:
            keywords = _extract_keywords_clean(
                eff_topic, eff_excerpt,
                seed_keywords=seed_kw,
                min_k=4, max_k=8,
            )
        pitfalls = list(flagship_override.get("common_pitfalls") or (topic_refinement.get("common_pitfalls") if topic_refinement else []))[:5]
        if flagship_override.get("exam_year_subject"):
            exam_year_subject = str(flagship_override["exam_year_subject"]).strip()
    elif topic_refinement:
        source_backend = "grounded_distill"
        topic_rubric_source = "native_llm"
        hook = str(topic_refinement.get("issue_spotting_hook") or "").strip()
        views = dict(topic_refinement.get("majority_and_minority_views") or parsed_views)
        doc_anchors = list(topic_refinement.get("doctrinal_subsumption_anchors") or [])
        facts = []
        for f in case_facts + doc_anchors:
            fs = str(f).strip()
            if fs and fs not in facts:
                facts.append(fs)
            if len(facts) >= 5:
                break
        keywords = _extract_keywords_clean(
            eff_topic, eff_excerpt, eff_kw,
            seed_keywords=topic_refinement.get("must_hit_keywords"),
            min_k=3, max_k=10,
        )
        pitfalls = list(topic_refinement.get("common_pitfalls") or [])[:5]
    else:
        source_backend = "grounded_distill"
        topic_rubric_source = "grounded_distill"
        hook = _make_issue_spotting_hook(eff_topic, parsed_views.get("core_issue", ""), eff_prec)
        views = parsed_views
        facts = case_facts if case_facts else [
            f"核對「{eff_topic}」法定構成要件是否合致。",
            parsed_views.get("core_issue") or eff_excerpt[:120],
        ]
        keywords = _extract_keywords_clean(
            eff_topic, eff_excerpt, eff_kw,
            seed_keywords=[eff_kw] if eff_kw else None,
            min_k=3, max_k=10,
        )
        pitfalls = _derive_common_pitfalls(views, eff_topic, statute_refs)

    if api_caller is not None and source_backend != "native_llm":
        try:
            prompt = (
                "請擔任台灣司律二試閱卷委員，僅依據下方來源 JSON 產出評分量規 JSON，"
                "禁止捏造未出現之法條或案號：\n"
                f"主題：{eff_topic}\n法條候選：{statute_refs}\n來源摘要：{eff_excerpt[:800]}\n"
                '請輸出 JSON 欄位：issue_spotting_hook, must_hit_keywords, common_pitfalls'
            )
            resp_txt = api_caller(prompt)
            m = re.search(r"\{[\s\S]*\}", resp_txt)
            if m:
                obj = json.loads(m.group(0))
                if isinstance(obj, dict) and obj.get("issue_spotting_hook"):
                    hook = str(obj["issue_spotting_hook"]).strip()[:180]
                    if isinstance(obj.get("must_hit_keywords"), list):
                        keywords = _extract_keywords_clean(seed_keywords=obj["must_hit_keywords"], min_k=3, max_k=10)
                    if isinstance(obj.get("common_pitfalls"), list) and obj["common_pitfalls"]:
                        pitfalls = [str(p).strip()[:160] for p in obj["common_pitfalls"] if str(p).strip()][:5]
                    source_backend = "api_llm"
                    stats_delta["api_called"] = 1
        except Exception as exc:
            logger.debug("API LLM fallback for %s: %s", source_id, exc)

    if not hook or len(hook) < 10:
        hook = _make_issue_spotting_hook(eff_topic, parsed_views.get("core_issue", ""), eff_prec)
    if len(keywords) < 3:
        keywords = _extract_keywords_clean(eff_topic, eff_excerpt, eff_domain, seed_keywords=keywords, min_k=3, max_k=10)
    if not pitfalls:
        pitfalls = _derive_common_pitfalls(views, eff_topic, statute_refs)
    if not facts:
        facts = [f"檢驗「{eff_topic}」於個案中之要件與例外事由涵攝。"]

    grounded_ok = verify_all_statutes_grounded(statute_refs)
    record: Dict[str, Any] = {
        "rubric_id": compute_rubric_id(source_id, source_file),
        "source_id": source_id,
        "source_file": source_file,
        "statute_refs": statute_refs,
        "exam_year_subject": exam_year_subject,
        "question_no": question_no,
        "case_no": meta["case_no"],
        "subject": subject,
        "domain": eff_domain,
        "topic": eff_topic,
        "precedent_reference": eff_prec,
        "issue_spotting_hook": hook,
        "majority_and_minority_views": {
            "core_issue": str(views.get("core_issue") or "").strip(),
            "majority_or_practice_view": str(views.get("majority_or_practice_view") or "").strip(),
            "minority_or_scholarly_view": str(views.get("minority_or_scholarly_view") or "").strip(),
        },
        "key_subsumption_facts": facts,
        "must_hit_keywords": keywords[:10],
        "common_pitfalls": pitfalls[:5],
        "source_backend": source_backend,
        "topic_rubric_source": topic_rubric_source,
        "grounded_ok": grounded_ok,
        "dropped_invalid_statutes": dropped_list,
    }
    return record, stats_delta


def _load_existing_jsonl(jsonl_path: Path) -> Dict[str, Dict[str, Any]]:
    existing: Dict[str, Dict[str, Any]] = {}
    if not jsonl_path.exists():
        return existing
    with open(jsonl_path, "r", encoding="utf-8") as fh:
        for line in fh:
            ln = line.strip()
            if not ln:
                continue
            try:
                obj = json.loads(ln)
                rid = str(obj.get("rubric_id") or "")
                if rid:
                    existing[rid] = obj
            except Exception:
                continue
    return existing


# Atomic writers delegated to engines.common_utils (_atomic_write_jsonl / _atomic_write_json)


def export_prompts_json(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    raw_dir: Path = DEFAULT_RAW_STANDARDS_DIR,
    out_path: Path = DEFAULT_OUTPUT_DIR / "native_llm_prompts.json",
    limit: int = 99,
) -> Dict[str, Any]:
    """匯出各核心主題代表筆數供原生 LLM 精標使用（Tier 2）。"""
    conn = open_sqlite_ro(db_path, timeout=30.0)
    try:
        rows = conn.execute(
            """
            SELECT domain, topic, keyword, precedent_reference, rubric_excerpt,
                   GROUP_CONCAT(DISTINCT canonical_statute), COUNT(*), MIN(std_id), MIN(source_file)
            FROM exam_scoring_standards
            GROUP BY domain, topic, rubric_excerpt
            ORDER BY COUNT(*) DESC, domain, topic
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
    finally:
        conn.close()

    raw_cache: Dict[str, Dict[str, Any]] = {}
    items: List[Dict[str, Any]] = []
    for r in rows:
        rj = _read_raw_standard_json(raw_dir, str(r[8] or ""), raw_cache)
        items.append(
            {
                "std_id": r[7],
                "source_file": r[8],
                "domain": r[0],
                "topic": r[1],
                "keyword": r[2],
                "precedent_reference": r[3],
                "rubric_excerpt": r[4],
                "db_statutes_sample": [s for s in str(r[5] or "").split(",") if s][:8],
                "row_count": r[6],
                "judgment_text_head": _clean_whitespace(str(rj.get("judgment_text") or ""))[:600],
            }
        )
    payload = {"exported_at": _utc_now_iso(), "count": len(items), "items": items}
    _atomic_write_json(out_path, payload)
    return {"status": "ok", "exported": len(items), "path": str(out_path)}


def distill_all_rubrics(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    raw_dir: Path = DEFAULT_RAW_STANDARDS_DIR,
    output_jsonl: Path = DEFAULT_OUTPUT_JSONL,
    summary_json: Path = DEFAULT_SUMMARY_JSON,
    native_checkpoint_path: Path = DEFAULT_NATIVE_CHECKPOINT,
    backend: str = "auto",
    resume: bool = False,
    limit: Optional[int] = None,
    reuse_facts_from: Optional[Path] = None,
) -> Dict[str, Any]:
    """執行 Track 3 全量評分標準蒸餾，寫入 JSONL 與 summary.json。"""
    t0 = time.perf_counter()
    detected = detect_available_backend()
    api_caller: Optional[Callable[[str], str]] = None
    if backend == "api_llm" or (backend == "auto" and detected["available"]):
        api_caller = _build_api_llm_caller(detected["provider"])

    native_cp = load_native_llm_checkpoint(native_checkpoint_path)
    topic_map: Dict[str, Dict[str, Any]] = native_cp["topic_rubrics"]
    flagship_map: Dict[str, Dict[str, Any]] = native_cp["flagship_records"]

    existing_map = _load_existing_jsonl(output_jsonl) if resume else {}
    reuse_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    if reuse_facts_from and Path(reuse_facts_from).exists():
        for obj in _load_existing_jsonl(Path(reuse_facts_from)).values():
            reuse_map[(str(obj.get("source_id") or ""), str(obj.get("source_file") or ""))] = obj
        logger.info("Loaded %d cached records for fast fact/statute reuse from %s", len(reuse_map), reuse_facts_from)

    conn = open_sqlite_ro(db_path, timeout=30.0)
    try:
        db_rows = conn.execute(
            """
            SELECT std_id, canonical_statute, law_name, article_no, domain, topic,
                   keyword, precedent_reference, rubric_excerpt, case_url, source_file
            FROM exam_scoring_standards
            ORDER BY domain, topic, std_id
            """
        ).fetchall()
    finally:
        conn.close()

    total_db_rows = len(db_rows)
    db_source_files: Set[str] = {str(r[10] or "") for r in db_rows if r[10]}
    extra_files = _extract_raw_extra_files(raw_dir, db_source_files)
    raw_files_scanned = len([f for f in os.scandir(raw_dir) if f.is_file() and f.name.lower().endswith(".json")]) if raw_dir.exists() else 0

    raw_cache: Dict[str, Dict[str, Any]] = {}
    records: List[Dict[str, Any]] = []
    total_accepted_st = 0
    total_dropped_st = 0
    total_api_calls = 0
    resumed_count = 0

    work_rows = db_rows[:limit] if limit is not None else db_rows
    total_work = len(work_rows)
    logger.info("Starting distillation: %d DB rows, %d extra raw files, %d topic rubrics, %d flagships",
                total_work, len(extra_files), len(topic_map), len(flagship_map))
    # 僅在未提供完整 reuse_map 時才預讀原始 scoring_standards JSON（對 DriveFS 大幅減少 I/O 等待）
    needed_files = sorted({
        str(r[10] or "") for r in work_rows
        if r[10] and (str(r[0] or ""), str(r[10] or "")) not in reuse_map
    } | ({p.name for p in extra_files} if limit is None else set()))
    if raw_dir.exists() and needed_files:
        for fname in needed_files:
            fp = raw_dir / fname
            try:
                with open(fp, "r", encoding="utf-8", errors="replace") as fh:
                    parsed = json.load(fh)
                raw_cache[fname] = parsed if isinstance(parsed, dict) else {}
            except Exception:
                raw_cache[fname] = {}
        logger.info("Preloaded %d raw scoring_standards JSON files in %.1fs", len(raw_cache), time.perf_counter() - t0)

    for idx_row, row in enumerate(work_rows, 1):
        if idx_row % 500 == 0 or idx_row == total_work:
            logger.info("Progress: %d/%d DB rows distilled (%.1fs elapsed)", idx_row, total_work, time.perf_counter() - t0)
        std_id = str(row[0] or "")
        canon_st = str(row[1] or "")
        domain = str(row[4] or "")
        topic = str(row[5] or "")
        keyword = str(row[6] or "")
        prec = str(row[7] or "")
        excerpt = str(row[8] or "")
        case_url = str(row[9] or "")
        source_file = str(row[10] or "")

        rid = compute_rubric_id(std_id, source_file)
        if resume and rid in existing_map and existing_map[rid].get("grounded_ok"):
            records.append(existing_map[rid])
            total_accepted_st += len(existing_map[rid].get("statute_refs") or [])
            total_dropped_st += len(existing_map[rid].get("dropped_invalid_statutes") or [])
            resumed_count += 1
            continue

        reused = reuse_map.get((std_id, source_file))
        if reused is not None and source_file not in raw_cache:
            # 沿用先前從真實 judgment_text 擷取且已扎根驗證之案號、法條與事實錨點
            rj = {}
            t_ref = _match_topic_key(topic, excerpt, topic_map)
            f_ovr = flagship_map.get(std_id)
            rec, delta = _distill_single_record(
                source_id=std_id,
                source_file=source_file,
                canonical_statute_db=canon_st,
                domain=domain,
                topic=topic,
                keyword=keyword,
                precedent_reference=prec,
                rubric_excerpt=excerpt,
                case_url=case_url,
                raw_json=rj,
                topic_refinement=t_ref,
                flagship_override=f_ovr,
                api_caller=api_caller,
            )
            # 補回已由原始裁判驗證之 case_no / exam_year_subject / statute_refs / case facts
            if reused.get("case_no") and not rec.get("case_no"):
                rec["case_no"] = reused["case_no"]
            if reused.get("exam_year_subject") and not (f_ovr and f_ovr.get("exam_year_subject")):
                rec["exam_year_subject"] = reused["exam_year_subject"]
            # 合併已驗證法條（重跑嚴格驗證）
            merged_st = list(rec["statute_refs"])
            for st in reused.get("statute_refs") or []:
                if st not in merged_st and len(merged_st) < 10:
                    if validate_statute_ref(st, domain=domain):
                        merged_st.append(st)
            rec["statute_refs"] = merged_st
            rec["grounded_ok"] = verify_all_statutes_grounded(merged_st)
            # 若無 flagship 專屬事實，沿用先前的真實裁判個案事實
            if not f_ovr:
                clean_prev = [_clean_fact_glyphs(x) for x in (reused.get("key_subsumption_facts") or []) if _clean_fact_glyphs(x)]
                if clean_prev:
                    rec["key_subsumption_facts"] = [x if x.endswith(("。", "？", "！")) else (x + "。") for x in clean_prev][:5]
            else:
                merged_f = [_clean_fact_glyphs(x) for x in (f_ovr.get("key_subsumption_facts") or []) if _clean_fact_glyphs(x)]
                for x in reused.get("key_subsumption_facts") or []:
                    xc = _clean_fact_glyphs(x)
                    if xc and xc not in merged_f and len(merged_f) < 5:
                        merged_f.append(xc)
                rec["key_subsumption_facts"] = [x if x.endswith(("。", "？", "！")) else (x + "。") for x in merged_f][:5]
            # 確保 stats 反映合併後真實接受之法條數
            delta["accepted_statutes"] = len(merged_st)
        else:
            rj = _read_raw_standard_json(raw_dir, source_file, raw_cache)
            t_ref = _match_topic_key(topic, excerpt, topic_map)
            f_ovr = flagship_map.get(std_id)

            rec, delta = _distill_single_record(
                source_id=std_id,
                source_file=source_file,
                canonical_statute_db=canon_st,
                domain=domain,
                topic=topic,
                keyword=keyword,
                precedent_reference=prec,
                rubric_excerpt=excerpt,
                case_url=case_url,
                raw_json=rj,
                topic_refinement=t_ref,
                flagship_override=f_ovr,
                api_caller=api_caller,
            )
        records.append(rec)
        total_accepted_st += delta["accepted_statutes"]
        total_dropped_st += delta["dropped_invalid_statutes"]
        total_api_calls += delta["api_called"]

    if limit is None:
        for ep in extra_files:
            rj = _read_raw_standard_json(raw_dir, ep.name, raw_cache)
            sid = f"raw_{hashlib.sha1(ep.name.encode('utf-8')).hexdigest()[:12]}"
            t_ref = _match_topic_key(str(rj.get("topic") or ""), str(rj.get("scholarly_rubric") or ""), topic_map)
            rec, delta = _distill_single_record(
                source_id=sid,
                source_file=ep.name,
                canonical_statute_db="",
                domain=str(rj.get("domain") or "綜合"),
                topic=str(rj.get("topic") or ep.stem),
                keyword=str(rj.get("keyword") or ""),
                precedent_reference=str(rj.get("precedent_reference") or ""),
                rubric_excerpt=str(rj.get("scholarly_rubric") or ""),
                case_url=str(rj.get("case_url") or ""),
                raw_json=rj,
                topic_refinement=t_ref,
                flagship_override=None,
                api_caller=api_caller,
            )
            records.append(rec)
            total_accepted_st += delta["accepted_statutes"]
            total_dropped_st += delta["dropped_invalid_statutes"]
            total_api_calls += delta["api_called"]

    _atomic_write_jsonl(output_jsonl, records)

    subj_dist = Counter(r["subject"] for r in records)
    domain_dist = Counter(r["domain"] for r in records)
    backend_dist = Counter(r["source_backend"] for r in records)
    topic_src_dist = Counter(r.get("topic_rubric_source", "") for r in records)
    grounded_ok_cnt = sum(1 for r in records if r["grounded_ok"])
    non_empty_hook_cnt = sum(1 for r in records if r["issue_spotting_hook"] and len(r["issue_spotting_hook"]) >= 10)
    kw_len_ok_cnt = sum(1 for r in records if 3 <= len(r["must_hit_keywords"]) <= 10)
    statute_coverage = Counter()
    year_dist = Counter()
    for r in records:
        for st in r["statute_refs"]:
            statute_coverage[st] += 1
        m_y = re.match(r"^(\d{2,3})", str(r["exam_year_subject"] or ""))
        if m_y:
            year_dist[m_y.group(1)] += 1

    sample_records: List[Dict[str, Any]] = []
    seen_sample_subj: Set[str] = set()
    for r in records:
        if r["source_backend"] == "native_llm" and r["subject"] not in seen_sample_subj:
            seen_sample_subj.add(r["subject"])
            sample_records.append(r)
        if len(sample_records) >= 6:
            break
    if not sample_records:
        sample_records = records[:5]

    elapsed = round(time.perf_counter() - t0, 2)
    summary: Dict[str, Any] = {
        "track": "track3_rubrics",
        "generated_at": _utc_now_iso(),
        "elapsed_sec": elapsed,
        "active_backend_detected": detected,
        "requested_backend": backend,
        "api_calls_made": total_api_calls,
        "resumed_records": resumed_count,
        "total_input_db_rows": total_db_rows,
        "raw_files_dir": str(raw_dir),
        "raw_files_scanned": raw_files_scanned,
        "extra_unindexed_raw_files": len(extra_files),
        "output_rows": len(records),
        "output_jsonl": str(output_jsonl),
        "native_llm_count": int(backend_dist.get("native_llm", 0)),
        "native_llm_core_topics": len(topic_map),
        "source_backend_distribution": dict(backend_dist.most_common()),
        "topic_rubric_source_distribution": dict(topic_src_dist.most_common()),
        "grounded_ok_count": grounded_ok_cnt,
        "groundedness_pct": round((grounded_ok_cnt / len(records) * 100.0) if records else 100.0, 2),
        "quality_checks": {
            "non_empty_issue_spotting_hook_cnt": non_empty_hook_cnt,
            "keywords_3_to_10_cnt": kw_len_ok_cnt,
            "non_empty_pitfalls_cnt": sum(1 for r in records if r["common_pitfalls"]),
            "non_empty_subsumption_facts_cnt": sum(1 for r in records if r["key_subsumption_facts"]),
            "with_at_least_1_grounded_statute_cnt": sum(1 for r in records if r["statute_refs"]),
        },
        "statute_validation_stats": {
            "total_accepted_statute_refs": total_accepted_st,
            "total_dropped_invalid_refs": total_dropped_st,
            "unique_grounded_statutes": len(statute_coverage),
            "registry_blocked_counter": get_statute_registry().get_stats().get("blocked_invalid_count", 0),
        },
        "subject_distribution": dict(subj_dist.most_common()),
        "domain_distribution": dict(domain_dist.most_common()),
        "year_distribution_top20": dict(sorted(year_dist.items(), key=lambda kv: -int(kv[0]))[:20]),
        "statute_to_rubric_coverage_top50": dict(statute_coverage.most_common(50)),
        "sample_records": sample_records,
    }
    _atomic_write_json(summary_json, summary)
    return summary


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="LawExamData P49 Track 3 Rubric Distiller")
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_STANDARDS_DIR)
    parser.add_argument("--output-jsonl", type=Path, default=DEFAULT_OUTPUT_JSONL)
    parser.add_argument("--summary-json", type=Path, default=DEFAULT_SUMMARY_JSON)
    parser.add_argument("--import-native", type=Path, default=DEFAULT_NATIVE_CHECKPOINT)
    parser.add_argument("--export-prompts", type=Path, default=None)
    parser.add_argument("--backend", choices=("auto", "api_llm", "grounded_distill"), default="auto")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--reuse-facts-from", type=Path, default=None)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    if args.export_prompts is not None:
        res = export_prompts_json(db_path=args.db_path, raw_dir=args.raw_dir, out_path=args.export_prompts)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    summary = distill_all_rubrics(
        db_path=args.db_path,
        raw_dir=args.raw_dir,
        output_jsonl=args.output_jsonl,
        summary_json=args.summary_json,
        native_checkpoint_path=args.import_native,
        backend=args.backend,
        resume=args.resume,
        limit=args.limit,
        reuse_facts_from=args.reuse_facts_from,
    )
    print(json.dumps({
        k: summary[k] for k in (
            "output_rows", "total_input_db_rows", "raw_files_scanned",
            "extra_unindexed_raw_files", "native_llm_count", "native_llm_core_topics",
            "groundedness_pct", "source_backend_distribution", "elapsed_sec",
        )
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
