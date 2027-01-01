# -*- coding: utf-8 -*-
"""
engines/dataset_synthesizer.py
==============================
LawExamData P49 Track 4: Large-Scale Zero-Hallucination SFT / DPO / GRPO Dataset Synthesizer.

Inputs (strictly READ-ONLY):
- Track 1: data/llm_enrichment/track1_judgments/refined_judgment_insights.jsonl
- Track 3: data/llm_enrichment/track3_rubrics/distilled_exam_rubrics.jsonl
- Track 5: data/llm_enrichment/track5_systree/statute_system_trees.jsonl
- DB (mode=ro, SSD-mirrored): data/statute_issue_index.db (user_note_chunks, statute_exam_links, constitutional_cases_index, canonical_issues)
- Statute truth: data/national_laws/ChLaw.json (exact official-law + article text whitelist)
- Eval exclusion sets: benchmarks/tw_bar_issue_bench.py (GOLD 100 + BLIND 32 + COMPOSITE 40) + data/grpo_eval_gold.jsonl

Outputs (atomic writes ONLY to data/llm_enrichment/track4_datasets/):
- law_exam_verified_sft.jsonl
- dpo_preference_pairs.jsonl
- grpo_user_feedback.jsonl
- summary.json

Hard Guarantees:
- Strict Groundedness: 100.0% of cited statutes exist verbatim in ChLaw.json with non-empty text
  (handles 涉外民事法律適用法 official-law check BEFORE bad-prefix substring filter).
- Zero Eval Leakage: train_gold_overlap == 0 against ALL 172 TW-BarIssueBench cases + grpo_eval_gold.jsonl
  (exact normalized + non-statute 8-gram + char-2gram Jaccard checks).
- Zero Fabricated Case Numbers / Zero Placeholder Text.
- Zero mutation of mother DBs, statute_issue_index.db, legal_kg.db, or other tracks' files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import random
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from config import DATA_DIR, NATIONAL_LAWS_DIR
from engines.common_utils import (
    atomic_write_json,
    atomic_write_jsonl,
    load_jsonl,
    normalize_subject as _cu_normalize_subject,
)
from engines.statute_registry import (
    CANON_STATUTE_STRICT_RE,
    LAW_ALIAS_TO_OFFICIAL,
    OFFICIAL_TO_DISPLAY,
    _BAD_PREFIX_SUBSTRS,
    cn_or_arabic_to_int,
    mask_case_numbers,
    normalize_article_no,
    repair_truncated_law_name,
)
from engines.storage_manager import is_cloud_sync_path, open_sqlite_ro

logger = logging.getLogger("dataset_synthesizer")

DEFAULT_OUT_DIR = Path(DATA_DIR) / "llm_enrichment" / "track4_datasets"
DEFAULT_TRACK1 = Path(DATA_DIR) / "llm_enrichment" / "track1_judgments" / "refined_judgment_insights.jsonl"
DEFAULT_TRACK3 = Path(DATA_DIR) / "llm_enrichment" / "track3_rubrics" / "distilled_exam_rubrics.jsonl"
DEFAULT_TRACK5 = Path(DATA_DIR) / "llm_enrichment" / "track5_systree" / "statute_system_trees.jsonl"
DEFAULT_DB = Path(DATA_DIR) / "statute_issue_index.db"
DEFAULT_GOLD_JSONL = Path(DATA_DIR) / "grpo_eval_gold.jsonl"

_PLACEHOLDER_PATTERNS = (
    "placeholder", "lorem ipsum", "TODO", "TBD", "FIXME", "XXX",
    "待補充", "待填", "略以", "詳如附件", "（待補）", "[待補]",
)

_NOISE_NOTE_PATTERNS = (
    "推薦教科書", "建議上課前", "ISBN", "目錄", "目次", "勘誤", "版權所有",
    "作者簡介", "購書", "考前複習建議", "講座時間", "報名表", "掃描QR",
    "講義編排", "上課用書", "預習一遍", "課後複習一遍",
)

_STATUTE_RANGE_RE = re.compile(
    r"([\u4e00-\u9fff]{1,32}?(?:法|條例|規則|通則|細則|辦法|標準|憲法|增修條文))"
    r"\s*第\s*([0-9０-９一二三四五六七八九十百千〇零]+(?:[-之][0-9０-９一二三四五六七八九十]+)?)\s*條"
    r"(?:\s*[~～至及與、]\s*(?:之\s*[0-9０-９一二三四五六七八九十]+|[0-9０-９]+條?(?:[-之][0-9０-９]+)?))?"
)

_STRIP_LEAK_PATTERNS = [
    # Full case / interpretation citations
    re.compile(r"(?:司法院)?釋字\s*第\s*[0-9０-９一二三四五六七八九十百千〇零]+\s*號(?:解釋)?"),
    re.compile(r"(?:憲法法庭\s*)?[0-9０-９一二三四五六七八九十百]+\s*年度?\s*憲(?:判|裁|暫裁)\s*字\s*第\s*[0-9０-９]+\s*號(?:判決|裁定)?"),
    re.compile(r"(?:最高法院|最高行政法院|臺灣[^\s，。；]{1,8}法院|福建[^\s，。；]{1,8}法院|智慧財產[^\s，。；]{0,6}法院|懲戒法院|地方法院)?\s*[0-9０-９一二三四五六七八九十百]{2,4}\s*年度?\s*[^\s，。；第條號]{1,10}\s*字\s*第\s*[0-9０-９]+\s*號(?:民事|刑事|行政)?(?:大法庭)?(?:判決|裁定|決議)?"),
    re.compile(r"[0-9０-９]{2,3}\s*年(?:度)?\s*第\s*[0-9０-９]{1,2}\s*次[^\n。；，]{0,18}決議"),
    # Statute citations with law name + article + optional paragraph/item/proviso
    re.compile(
        r"(?:依|按|援引|違反|適用|準用|規定於|參照|見|如)?\s*"
        r"[\u4e00-\u9fff]{1,24}?(?:法|條例|規則|通則|細則|辦法|標準|憲法|增修條文)"
        r"\s*第\s*[0-9０-９一二三四五六七八九十百千〇零]+\s*條(?:\s*之\s*[0-9０-９一二三四五六七八九十]+|-[0-9０-９]+)?"
        r"(?:\s*[~～至]\s*(?:之\s*[0-9０-９一二三四五六七八九十]+|第\s*[0-9０-９一二三四五六七八九十]+\s*條))?"
        r"(?:\s*第\s*[0-9０-９一二三四五六七八九十]+\s*[項款目])?(?:前段|後段|本文|但書)?"
    ),
    # Bare article citations
    re.compile(r"(?:同法|本法|該法)?\s*第\s*[0-9０-９一二三四五六七八九十百千〇零]+\s*條(?:\s*之\s*[0-9０-９一二三四五六七八九十]+|-[0-9０-９]+)?(?:\s*第\s*[0-9０-９一二三四五六七八九十]+\s*[項款目])?(?:前段|後段|本文|但書)?"),
    re.compile(r"§\s*[0-9０-９]+(?:[-之][0-9０-９]+)?(?:\s*[IⅠⅡⅢⅣⅤ]+)?"),
    re.compile(r"《[^》]{1,20}》"),
]

_LEAK_DETECT_RE = re.compile(
    r"第\s*[0-9０-９一二三四五六七八九十百千〇零]+\s*條"
    r"|§\s*[0-9０-９]+"
    r"|釋字\s*第?\s*[0-9]+"
    r"|憲判\s*字?\s*第?\s*[0-9]+"
    r"|[0-9]{2,3}\s*年度?\s*[^\s，。；]{1,8}字\s*第\s*[0-9]+\s*號"
)

_NORM_CLEAN_RE = re.compile(r"[\s，。、；：！？「」『』（）()【】\[\]《》〈〉\-_/.,;:!?\"'`·•●○◆■▲△※]+")

SUBJECT_NORM_MAP: Dict[str, str] = {
    "民法": "民法",
    "民總": "民法",
    "民法總則": "民法",
    "債總": "民法",
    "債各": "民法",
    "物權": "民法",
    "身分法": "民法",
    "民事特別法": "民法",
    "民訴": "民事訴訟法",
    "民事訴訟法": "民事訴訟法",
    "刑法": "刑法",
    "刑總": "刑法",
    "刑分": "刑法",
    "刑訴": "刑事訴訟法",
    "刑事訴訟法": "刑事訴訟法",
    "憲法": "憲法",
    "行政法": "行政法",
    "商事法": "商事法",
    "公司法": "商事法",
    "證交法": "商事法",
    "保險法": "商事法",
    "票據法": "商事法",
    "海商法": "商事法",
    "智慧財產法": "智慧財產法",
    "智慧財產與經濟法": "智慧財產法",
    "商標法": "智慧財產法",
    "專利法": "智慧財產法",
    "著作權法": "智慧財產法",
    "公平交易法": "智慧財產法",
    "家事與強制執行": "家事與強制執行",
    "家事事件法": "家事與強制執行",
    "強制執行法": "家事與強制執行",
    "勞動法": "勞動法",
    "勞動與社會法": "勞動法",
    "國際私法": "國際私法",
    "國際公法": "國際公法",
    "國際法": "國際公法",
    "大法庭與決議": "商事法",
}

LAW_TO_SUBJECT: Dict[str, str] = {
    "民法": "民法",
    "民事訴訟法": "民事訴訟法",
    "中華民國刑法": "刑法",
    "刑法": "刑法",
    "刑事訴訟法": "刑事訴訟法",
    "中華民國憲法": "憲法",
    "憲法": "憲法",
    "中華民國憲法增修條文": "憲法",
    "憲法訴訟法": "憲法",
    "行政程序法": "行政法",
    "行政訴訟法": "行政法",
    "訴願法": "行政法",
    "行政罰法": "行政法",
    "國家賠償法": "行政法",
    "行政執行法": "行政法",
    "公司法": "商事法",
    "證券交易法": "商事法",
    "保險法": "商事法",
    "票據法": "商事法",
    "海商法": "商事法",
    "商標法": "智慧財產法",
    "專利法": "智慧財產法",
    "著作權法": "智慧財產法",
    "營業秘密法": "智慧財產法",
    "公平交易法": "智慧財產法",
    "家事事件法": "家事與強制執行",
    "強制執行法": "家事與強制執行",
    "勞動基準法": "勞動法",
    "勞資爭議處理法": "勞動法",
    "性別平等工作法": "勞動法",
    "職業安全衛生法": "勞動法",
    "涉外民事法律適用法": "國際私法",
}


_FW_ALNUM_TRANS = str.maketrans(
    "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ－",
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-",
)


def nfkc_clean(text: str) -> str:
    """Normalize ONLY Kangxi radicals / fullwidth alnum, preserving Chinese punctuation (，。：；（）)."""
    if not text:
        return ""
    s = str(text)
    # Normalize Kangxi radicals / CJK radical supplements (e.g. ⼈->人, ⼀->一, ⽜->牛)
    chars: List[str] = []
    for ch in s:
        cp = ord(ch)
        if 0x2E80 <= cp <= 0x2FDF or 0xF900 <= cp <= 0xFAFF:
            chars.append(unicodedata.normalize("NFKC", ch))
        else:
            chars.append(ch)
    s = "".join(chars).translate(_FW_ALNUM_TRANS)
    s = s.replace("\u3000", " ").replace("\xa0", " ").replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def ensure_period(text: str) -> str:
    s = nfkc_clean(text).rstrip("。.;； ")
    return f"{s}。" if s else ""


_LOW_REL_STATUTE_TRIGGERS: Dict[str, Tuple[str, ...]] = {
    "民法第1條": ("習慣", "法理", "無規定"),
    "民法第2條": ("公共秩序", "公序良俗", "善良風俗"),
    "民法第10條": ("失蹤", "死亡宣告"),
    "民法第11條": ("同時死亡", "同時遇難", "不能證明其死亡之先後"),
    "民法第13條": ("未滿七歲", "未滿7歲", "無行為能力", "滿七歲", "滿7歲"),
    "民法第39條": ("清算", "清冊"),
    "刑法第1條": ("罪刑法定", "無行為之處罰", "明確性原則"),
    "刑法第2條": ("從舊從輕", "行為後法律有變更", "裁判時之法律"),
}

_VAGUE_ISSUE_STANCE_WORDS = (
    "實務統一見解", "肯定說", "否定說", "違憲", "合憲", "折衷說", "區分說", "限期失效", "程序不受理",
)

_DUP_TITLE_RE = re.compile(r"【([^】]{2,40})】[：:]\s*(.+)")


def clean_core_issue_text(raw: str) -> str:
    """Unwrap duplicated 【X】：X headers, leading case-no fragments, and meta prefixes."""
    s = nfkc_clean(raw)
    if not s:
        return ""
    # Unwrap repeated 【X】：X or 【X】：...X...
    m = _DUP_TITLE_RE.match(s)
    if m:
        left = m.group(1).strip()
        right = m.group(2).strip()
        left_clean = re.sub(r"^(?:解釋爭點|爭點|主旨|核心爭點)[：:]\s*", "", left).strip()
        if left == right or (left_clean and left_clean in right):
            s = right
        else:
            s = f"{left_clean}：{right}" if left_clean else right
    # Strip any remaining colon-duplicated halves: X：X
    if "：" in s:
        parts = s.split("：", 1)
        if parts[0].strip() and parts[0].strip() == parts[1].strip():
            s = parts[0].strip()
    # Strip leading case number debris like "1958 號裁定請求..."
    s = re.sub(r"^\d{2,5}\s*號(?:民事|刑事|行政)?(?:大法庭)?(?:裁定|判決|解釋)?\s*", "", s)
    s = re.sub(r"^(?:解釋爭點|爭點|核心爭點|主旨|本件爭點)[：:]\s*", "", s)
    s = re.sub(r"之實務適用與法理認定爭議。?$", "", s)
    s = re.sub(r"。", "，", s[:-1]) + s[-1:] if len(s) > 1 and "。" in s[:-1] else s
    s = s.strip(" ，、；：。")
    return s


def has_dup_title(text: str) -> bool:
    s = nfkc_clean(text)
    if not s:
        return False
    for m in re.finditer(r"【([^】]{2,40})】[：:]\s*([^。\n]{2,60})", s):
        l = m.group(1).strip()
        r = m.group(2).strip()
        if l == r or (len(l) >= 4 and r.startswith(l[: min(len(l), 10)])):
            return True
    if "：" in s:
        p0, p1 = s.split("：", 1)
        a, b = p0.strip(), p1.strip()
        if len(a) >= 4 and (a == b or b.startswith(a)):
            return True
    return False


_GENERIC_NODE_LABELS = {
    "核心構成要件與法律效果", "核心要件", "原則規範", "一般規定", "適用範圍",
    "立法目的", "立法意旨", "法律效果", "構成要件", "基本原則", "要件與效果",
    "第1項規範", "第2項規範", "第3項規範", "第4項規範", "第5項規範",
    "第1項本文（原則規範）", "第1項本文", "第2項本文", "本文規範", "但書規定",
}


def is_vague_issue_label(label: str) -> bool:
    s = nfkc_clean(label)
    if not s or len(s) < 4:
        return True
    if s in _GENERIC_NODE_LABELS:
        return True
    if re.match(r"^第\s*[0-9一二三四五六七八九十]+\s*項(?:本文|但書|前段|後段)?(?:（[^）]{1,10}）)?(?:規範|規定)?$", s):
        return True
    if "適用爭議" in s:
        return True
    if "核心爭點：" in s or "核心爭點:" in s:
        if any(w in s for w in _VAGUE_ISSUE_STANCE_WORDS):
            return True
    if re.match(r"^[\u4e00-\u9fff]{2,10}[：:](?:實務統一見解|肯定說|否定說|違憲|合憲|折衷說|區分說|限期失效|程序不受理)$", s):
        return True
    return False


def filter_contextual_statutes(statutes: List[str], context_text: str, *, limit: int = 5) -> List[str]:
    """Drop low-relevance general-clause statutes (e.g. 民法第11/13/39條) unless context genuinely triggers them."""
    ctx = nfkc_clean(context_text)
    kept: List[str] = []
    for st in statutes:
        triggers = _LOW_REL_STATUTE_TRIGGERS.get(st)
        if triggers is not None and not any(t in ctx for t in triggers):
            continue
        kept.append(st)
        if len(kept) >= limit:
            break
    return kept


def norm_for_dedup(text: str) -> str:
    s = nfkc_clean(text).lower()
    return _NORM_CLEAN_RE.sub("", s)


def strip_statutes_for_overlap(text: str) -> str:
    """Strip statutory citations & standard headers before 8-gram eval-overlap checking."""
    s = nfkc_clean(text)
    for rx in _STRIP_LEAK_PATTERNS[:5]:
        s = rx.sub("", s)
    return _NORM_CLEAN_RE.sub("", s.lower())


def short_hash(prefix: str, key: str) -> str:
    return f"{prefix}_{hashlib.sha1(key.encode('utf-8')).hexdigest()[:14]}"


def normalize_subject(raw_subject: str, statutes: Optional[List[str]] = None) -> str:
    return _cu_normalize_subject(raw_subject, default="綜合", statutes=statutes)


def fix_case_no(case_no: str) -> str:
    """Sanitize upstream court-prefix artifacts (e.g. 地方法院 115 年度憲判字第 7 號 -> 憲法法庭 ...)."""
    s = nfkc_clean(case_no)
    if not s:
        return ""
    if ("憲判" in s or "憲裁" in s or "憲暫裁" in s) and s.startswith("地方法院"):
        s = "憲法法庭" + s[len("地方法院"):]
    return s


def has_placeholder(text: str) -> bool:
    low = str(text or "").lower()
    for p in _PLACEHOLDER_PATTERNS:
        if p.lower() in low:
            return True
    return False


# ---------------------------------------------------------------------------
# Strict ChLaw.json Whitelist & Adjacent-Article Oracle
# ---------------------------------------------------------------------------

class StrictChLawOracle:
    """
    O(1) exact whitelist validator backed directly by national_laws/ChLaw.json (SSD-cached).
    - Guarantees exact official-law check runs BEFORE _BAD_PREFIX_SUBSTRS (so 涉外民事法律適用法 passes!).
    - Guarantees every validated statute has non-empty statutory ArticleContent (aligned with six_codes_engine).
    - Provides real adjacent-article lookup within the EXACT same law for DPO wrong_adjacent_article.
    """

    def __init__(self) -> None:
        self.official_laws: Set[str] = set()
        self.articles_by_law: Dict[str, List[str]] = {}
        self.article_text: Dict[Tuple[str, str], str] = {}
        self.article_pos: Dict[Tuple[str, str], int] = {}
        self._load()

    def _resolve_chlaw_path(self) -> Path:
        cands = [
            Path(NATIONAL_LAWS_DIR) / "ChLaw.json",
            Path(DATA_DIR) / "national_laws" / "ChLaw.json",
            CODE_DIR / "data" / "national_laws" / "ChLaw.json",
        ]
        src = next((c for c in cands if c.exists()), None)
        if src is None:
            raise FileNotFoundError(f"ChLaw.json not found in {cands}")
        if is_cloud_sync_path(src):
            st = src.stat()
            cache_dir = Path(tempfile.gettempdir()) / "lawexam_ro_cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            dst = cache_dir / f"ChLaw_{st.st_size}_{int(st.st_mtime)}.json"
            if dst.exists() and dst.stat().st_size == st.st_size:
                return dst
            tmp = cache_dir / f".ChLaw.{os.getpid()}.tmp"
            shutil.copy2(str(src), str(tmp))
            os.replace(str(tmp), str(dst))
            return dst
        return src

    def _load(self) -> None:
        p = self._resolve_chlaw_path()
        with open(p, "r", encoding="utf-8-sig") as f:
            payload = json.load(f)
        laws = payload.get("Laws", payload) if isinstance(payload, dict) else payload
        for lw in laws:
            lname = str(lw.get("LawName") or "").strip()
            if not lname:
                continue
            self.official_laws.add(lname)
            ordered: List[str] = []
            seen_a: Set[str] = set()
            for art in lw.get("LawArticles") or []:
                ano = normalize_article_no(str(art.get("ArticleNo") or ""))
                txt = nfkc_clean(str(art.get("ArticleContent") or ""))
                if not ano or len(txt) < 4:
                    continue
                if ano not in seen_a:
                    seen_a.add(ano)
                    self.article_pos[(lname, ano)] = len(ordered)
                    ordered.append(ano)
                    self.article_text[(lname, ano)] = txt
            if ordered:
                self.articles_by_law[lname] = ordered
        logger.info("Loaded ChLaw.json: %d laws, %d articles with text", len(self.official_laws), len(self.article_text))

    def split_and_canonicalize(self, raw: str, *, for_display: bool = True) -> Optional[Tuple[str, str, str]]:
        """
        Validate a single statute string strictly against ChLaw.json.
        Returns (official_law, article_no, display_key) or None.
        Exact official-law / alias check runs BEFORE _BAD_PREFIX_SUBSTRS so
        涉外民事法律適用法 is NEVER falsely rejected!
        """
        s = repair_truncated_law_name(nfkc_clean(raw))
        if not s:
            return None
        # Handle trailing paragraph/item suffixes cleanly (e.g. 民法第195條第1項)
        s = re.sub(r"第[0-9一二三四五六七八九十]+[項款目](?:前段|後段|本文|但書)?$", "", s)
        s = re.sub(r"(?:前段|後段|本文|但書)$", "", s)
        s = s.replace("之", "-") if "條之" in s else s
        m = re.match(r"^([\u4e00-\u9fff]{1,32}?(?:法|條例|規則|通則|細則|辦法|標準|憲法|增修條文))第([1-9]\d*(?:-\d+)?)條$", s)
        if not m:
            return None
        raw_law, ano = m.group(1), normalize_article_no(m.group(2))
        if not ano:
            return None
        # 1) Exact official-law or alias check FIRST (fixes 涉外民事法律適用法!)
        if raw_law in self.official_laws:
            official = raw_law
        elif raw_law in LAW_ALIAS_TO_OFFICIAL and LAW_ALIAS_TO_OFFICIAL[raw_law] in self.official_laws:
            official = LAW_ALIAS_TO_OFFICIAL[raw_law]
        else:
            # Only apply _BAD_PREFIX_SUBSTRS when not an exact official law name
            if any(bp in raw_law for bp in _BAD_PREFIX_SUBSTRS):
                return None
            return None
        # 2) Exact article existence with non-empty statutory text
        if (official, ano) not in self.article_text:
            return None
        disp_law = OFFICIAL_TO_DISPLAY.get(official, official) if for_display else official
        return (official, ano, f"{disp_law}第{ano}條")

    def is_grounded(self, raw: str) -> bool:
        return self.split_and_canonicalize(raw) is not None

    def filter_grounded(self, statutes: Iterable[str], *, limit: int = 12) -> List[str]:
        out: List[str] = []
        seen: Set[str] = set()
        for st in statutes or ():
            res = self.split_and_canonicalize(str(st))
            if res and res[2] not in seen:
                seen.add(res[2])
                out.append(res[2])
                if len(out) >= limit:
                    break
        return out

    def get_text(self, raw: str, *, max_len: int = 220) -> str:
        res = self.split_and_canonicalize(raw)
        if not res:
            return ""
        txt = self.article_text.get((res[0], res[1]), "")
        txt = re.sub(r"\s+", " ", txt).strip()
        if len(txt) > max_len:
            cut = txt[:max_len]
            last_p = max(cut.rfind("。"), cut.rfind("；"))
            if last_p >= max_len // 2:
                return cut[: last_p + 1]
            return cut.rstrip("，、；") + "。"
        return txt

    def pick_adjacent_wrong(self, primary_raw: str, exclude_set: Set[str], rng: random.Random) -> Optional[Tuple[str, str]]:
        """
        Deterministically select a REAL adjacent article from the EXACT same code
        that is NOT in exclude_set. Returns (wrong_display_key, wrong_article_excerpt).
        """
        res = self.split_and_canonicalize(primary_raw)
        if not res:
            return None
        official, ano, _ = res
        ordered = self.articles_by_law.get(official) or []
        pos = self.article_pos.get((official, ano))
        if pos is None or len(ordered) < 3:
            return None
        excl_norm: Set[Tuple[str, str]] = set()
        for e in exclude_set:
            er = self.split_and_canonicalize(e)
            if er:
                excl_norm.add((er[0], er[1]))
        excl_norm.add((official, ano))
        candidates: List[str] = []
        for delta in (1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6, -6):
            idx = pos + delta
            if 0 <= idx < len(ordered):
                ca = ordered[idx]
                if (official, ca) not in excl_norm:
                    candidates.append(ca)
        if not candidates:
            return None
        chosen_a = candidates[0] if len(candidates) == 1 else rng.choice(candidates[:4])
        disp_law = OFFICIAL_TO_DISPLAY.get(official, official)
        wkey = f"{disp_law}第{chosen_a}條"
        wtxt = self.get_text(wkey, max_len=140)
        return (wkey, wtxt)


# ---------------------------------------------------------------------------
# Strict Eval-Set De-duplication Gate (Gold 100 + Blind 32 + Composite 40 + grpo_eval_gold)
# ---------------------------------------------------------------------------

class EvalOverlapGuard:
    """
    Loads ALL TW-BarIssueBench questions (100 Gold + 32 Single Blind + 40 Composite Blind)
    plus data/grpo_eval_gold.jsonl and rejects any candidate with:
      1. Exact normalized match
      2. Char 8-gram overlap ratio >= 0.12 OR >= 2 distinct shared non-statute 8-grams (on fact body)
      3. Char 2-gram Jaccard >= 0.35 (on fact body)
    """

    def __init__(self, gold_jsonl_path: Optional[Path] = DEFAULT_GOLD_JSONL) -> None:
        self.eval_entries: List[Dict[str, Any]] = []
        self.exact_norms: Set[str] = set()
        self.gram8_to_ids: Dict[str, Set[int]] = defaultdict(set)
        self.gram2_sets: List[Set[str]] = []
        self.eval_counts: Dict[str, int] = {}
        self._load(gold_jsonl_path)

    def _add_fact(self, tag: str, fact: str) -> None:
        raw = nfkc_clean(fact)
        if not raw:
            return
        fnorm = norm_for_dedup(raw)
        if fnorm in self.exact_norms:
            return
        idx = len(self.eval_entries)
        stripped = strip_statutes_for_overlap(raw)
        g8 = {stripped[i : i + 8] for i in range(max(0, len(stripped) - 7))}
        g2 = {stripped[i : i + 2] for i in range(max(0, len(stripped) - 1))}
        self.exact_norms.add(fnorm)
        for g in g8:
            self.gram8_to_ids[g].add(idx)
        self.gram2_sets.append(g2)
        self.eval_entries.append({"tag": tag, "norm": fnorm, "g8_len": len(g8)})

    def _load(self, gold_jsonl_path: Optional[Path]) -> None:
        from benchmarks.tw_bar_issue_bench import BLIND_PLAIN_CASES, COMPOSITE_BLIND_CASES, GOLD_BAR_CASES

        self.eval_counts["gold_100"] = len(GOLD_BAR_CASES)
        self.eval_counts["blind_32"] = len(BLIND_PLAIN_CASES)
        self.eval_counts["composite_40"] = len(COMPOSITE_BLIND_CASES)
        for c in GOLD_BAR_CASES:
            self._add_fact(f"GOLD:{c['id']}", c["fact"])
        for c in BLIND_PLAIN_CASES:
            self._add_fact(f"BLIND:{c['id']}", c["fact"])
        for c in COMPOSITE_BLIND_CASES:
            self._add_fact(f"COMP:{c['id']}", c["fact"])
        extra = 0
        if gold_jsonl_path and gold_jsonl_path.exists():
            with open(gold_jsonl_path, "r", encoding="utf-8") as f:
                for ln in f:
                    if not ln.strip():
                        continue
                    try:
                        obj = json.loads(ln)
                        fact = str(obj.get("fact") or "")
                        if fact:
                            self._add_fact(f"GRPO_GOLD:{obj.get('id', '')}", fact)
                            extra += 1
                    except Exception:
                        pass
        self.eval_counts["grpo_eval_gold"] = extra
        self.eval_counts["unique_eval_facts"] = len(self.eval_entries)
        logger.info("EvalOverlapGuard loaded %s", self.eval_counts)

    def check_overlap(self, text: str) -> Optional[str]:
        """Returns matching eval tag if text overlaps any eval question, else None."""
        raw = nfkc_clean(text)
        if not raw:
            return None
        fnorm = norm_for_dedup(raw)
        if fnorm in self.exact_norms:
            return "exact"
        # Substring containment of shorter eval facts
        for e in self.eval_entries:
            en = e["norm"]
            if len(en) >= 18 and (en in fnorm or (len(fnorm) >= 18 and fnorm in en)):
                return f"substr:{e['tag']}"
        stripped = strip_statutes_for_overlap(raw)
        if len(stripped) < 8:
            return None
        g8_hits: Counter[int] = Counter()
        for i in range(len(stripped) - 7):
            g = stripped[i : i + 8]
            ids = self.gram8_to_ids.get(g)
            if ids:
                for idx in ids:
                    g8_hits[idx] += 1
        if not g8_hits:
            return None
        cand_g2: Optional[Set[str]] = None
        for idx, shared_cnt in g8_hits.most_common(5):
            e = self.eval_entries[idx]
            ratio = shared_cnt / max(1, min(e["g8_len"], max(1, len(stripped) - 7)))
            if shared_cnt >= 3 or ratio >= 0.12:
                return f"8gram:{e['tag']}"
            if cand_g2 is None:
                cand_g2 = {stripped[i : i + 2] for i in range(max(0, len(stripped) - 1))}
            eg2 = self.gram2_sets[idx]
            if cand_g2 and eg2:
                jacc = len(cand_g2 & eg2) / max(1, len(cand_g2 | eg2))
                if jacc >= 0.35:
                    return f"jaccard:{e['tag']}"
        return None


# ---------------------------------------------------------------------------
# Plain-language Leak Scrubber for GRPO Prompts
# ---------------------------------------------------------------------------

def scrub_plain_language(text: str, forbidden_terms: Iterable[str] = ()) -> str:
    """Remove statute citations, case numbers, and explicit issue-title leaks."""
    s = nfkc_clean(text)
    if not s:
        return ""
    for rx in _STRIP_LEAK_PATTERNS:
        s = rx.sub("", s)
    # Remove literal forbidden terms (longest first)
    terms = sorted({nfkc_clean(t) for t in forbidden_terms if t and len(nfkc_clean(t)) >= 2}, key=len, reverse=True)
    for t in terms:
        if t in s:
            s = s.replace(t, "相關爭點")
    # Clean leftover punctuation artifacts from removals
    s = re.sub(r"[（）()「」『』\[\]]\s*[）)」」』\]]", "", s)
    s = re.sub(r"\(\s*\)|（\s*）|「\s*」|『\s*』", "", s)
    s = re.sub(r"[、，]{2,}", "，", s)
    s = re.sub(r"[。；]{2,}", "。", s)
    s = re.sub(r"^\s*[、，。；：,\s]+", "", s)
    s = re.sub(r"\s*[、，；：\s]+$", "", s)
    s = re.sub(r"\s{2,}", " ", s)
    # Remove dangling references like "依規定" -> clean phrasing
    s = s.replace("違反規定", "發生違法爭議").replace("依之規定", "依法")
    return s.strip()


def is_prompt_leak_free(prompt: str, expected_issues: List[str]) -> bool:
    if not prompt or len(prompt) < 16:
        return False
    if _LEAK_DETECT_RE.search(prompt):
        return False
    for iss in expected_issues:
        ic = nfkc_clean(iss)
        if len(ic) >= 2 and ic in prompt:
            return False
    return True


def extract_trigger_clause(hook: str) -> str:
    """Extract the factual scenario inside Track 3's '題幹出現……時，應……' hook."""
    s = nfkc_clean(hook)
    m = re.search(r"題幹(?:出現|涉及|描述|提到)?(.{16,220}?)(?:時[，,]|，應|；應|應即|應立即|應開標|應啟動)", s)
    if m:
        return m.group(1).strip("「」『』，、。 ")
    return ""


def clean_note_fact_text(raw: str) -> str:
    """Clean OCR/header noise from user_note_chunks for SFT / GRPO."""
    s = nfkc_clean(raw)
    s = re.sub(r"^(?:第[一二三四五六七八九十0-9]+[章節編回單元課]\s*[^\n]{0,30}\n)+", "", s)
    s = re.sub(r"\n+", " ", s)
    s = re.sub(r"。{2,}", "。", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def is_good_note_chunk(text: str) -> bool:
    if len(text) < 180:
        return False
    for pat in _NOISE_NOTE_PATTERNS:
        if pat in text:
            return False
    if has_placeholder(text):
        return False
    # Filter garbled OCR density
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    if cjk / max(1, len(text)) < 0.48:
        return False
    return True


# ---------------------------------------------------------------------------
# Atomic JSON/JSONL I/O (delegated to engines.common_utils)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Synthesizer Core
# ---------------------------------------------------------------------------

class Track4DatasetSynthesizer:
    def __init__(
        self,
        *,
        out_dir: Path = DEFAULT_OUT_DIR,
        track1_path: Path = DEFAULT_TRACK1,
        track3_path: Path = DEFAULT_TRACK3,
        track5_path: Path = DEFAULT_TRACK5,
        db_path: Path = DEFAULT_DB,
        gold_jsonl: Path = DEFAULT_GOLD_JSONL,
        seed: int = 20270101,
    ) -> None:
        self.out_dir = Path(out_dir)
        self.track1_path = Path(track1_path)
        self.track3_path = Path(track3_path)
        self.track5_path = Path(track5_path)
        self.db_path = Path(db_path)
        self.gold_jsonl = Path(gold_jsonl)
        self.rng = random.Random(seed)
        self.oracle = StrictChLawOracle()
        self.guard = EvalOverlapGuard(gold_jsonl)

        self.t1_rows: List[Dict[str, Any]] = []
        self.t3_rows: List[Dict[str, Any]] = []
        self.t5_rows: List[Dict[str, Any]] = []
        self.note_chunks: List[Dict[str, Any]] = []
        self.exam_links: List[Dict[str, Any]] = []
        self.const_cases: List[Dict[str, Any]] = []
        self.canonical_issues: List[Dict[str, Any]] = []

        # Lookup pools
        self.issues_by_subject: Dict[str, List[str]] = defaultdict(list)
        self.issue_id_to_title: Dict[str, str] = {}
        self.statute_to_issue_title: Dict[str, str] = {}
        self.statute_to_t5_node: Dict[str, str] = {}
        self.topics_by_subject: Dict[str, List[str]] = defaultdict(list)
        self.overlap_dropped: Counter[str] = Counter()
        self.invalid_statute_dropped: Counter[str] = Counter()
        self.dpo_gate_dropped: Counter[str] = Counter()
        self.grpo_gate_dropped: Counter[str] = Counter()

    def load_inputs(self) -> None:
        t0 = time.time()
        self.t1_rows = load_jsonl(self.track1_path)
        self.t3_rows = load_jsonl(self.track3_path)
        self.t5_rows = load_jsonl(self.track5_path)

        if self.db_path.exists():
            conn = open_sqlite_ro(self.db_path, timeout=30.0, use_ssd_mirror=True)
            try:
                for cid, src_f, subj, cidx, ctxt, st_j in conn.execute(
                    "SELECT chunk_id, source_file, subject, chunk_index, chunk_text, statutes_json FROM user_note_chunks"
                ).fetchall():
                    try:
                        st_list = json.loads(st_j or "[]")
                    except Exception:
                        st_list = []
                    if st_list:
                        self.note_chunks.append({
                            "chunk_id": cid,
                            "source_file": src_f,
                            "subject": subj,
                            "chunk_text": ctxt or "",
                            "statutes": st_list,
                        })
                for cs, ey, subj, qno, qprev, src_f in conn.execute(
                    "SELECT canonical_statute, exam_year, subject, question_no, question_preview, source_file FROM statute_exam_links"
                ).fetchall():
                    if qprev and len(str(qprev).strip()) >= 35:
                        self.exam_links.append({
                            "canonical_statute": cs,
                            "exam_year": ey,
                            "subject": subj,
                            "question_no": qno,
                            "question_preview": qprev,
                            "source_file": src_f,
                        })
                for cno, kind, title, issue, holding, outcome, st_j, rdate in conn.execute(
                    "SELECT case_no, kind, title, issue, holding, outcome, statutes_json, ruling_date FROM constitutional_cases_index"
                ).fetchall():
                    try:
                        st_list = json.loads(st_j or "[]")
                    except Exception:
                        st_list = []
                    self.const_cases.append({
                        "case_no": cno,
                        "kind": kind,
                        "title": title,
                        "issue": issue,
                        "holding": holding,
                        "outcome": outcome,
                        "statutes": st_list,
                        "ruling_date": rdate,
                    })
                for iid, subj, title, qtxt, summ, st_j, prec_j in conn.execute(
                    "SELECT issue_id, subject, title, query_text, summary, statutes_json, precedents_json FROM canonical_issues"
                ).fetchall():
                    try:
                        st_list = json.loads(st_j or "[]")
                    except Exception:
                        st_list = []
                    try:
                        pr_list = json.loads(prec_j or "[]")
                    except Exception:
                        pr_list = []
                    self.canonical_issues.append({
                        "issue_id": iid,
                        "subject": subj,
                        "title": title,
                        "query_text": qtxt or "",
                        "summary": summ or "",
                        "statutes": st_list,
                        "precedents": pr_list,
                    })
                    snorm = normalize_subject(subj, st_list)
                    t_clean = clean_core_issue_text(title)
                    if iid and t_clean:
                        self.issue_id_to_title[str(iid)] = t_clean
                    if t_clean and t_clean not in self.issues_by_subject[snorm]:
                        self.issues_by_subject[snorm].append(t_clean)
                    if t_clean:
                        for raw_s in st_list:
                            sr = self.oracle.split_and_canonicalize(str(raw_s))
                            if sr and sr[2] not in self.statute_to_issue_title:
                                self.statute_to_issue_title[sr[2]] = t_clean
            finally:
                conn.close()

        for r in self.t5_rows:
            sres = self.oracle.split_and_canonicalize(r.get("statute_key", ""))
            prim = (r.get("requirement_tree") or {}).get("primary_claim_or_rule") or []
            if sres and prim:
                pnode = clean_core_issue_text(prim[0].get("node", ""))
                if pnode and len(pnode) >= 3 and not is_vague_issue_label(pnode):
                    self.statute_to_t5_node[sres[2]] = pnode

        for r in self.t3_rows:
            snorm = normalize_subject(r.get("subject", ""), r.get("statute_refs"))
            tp = nfkc_clean(r.get("topic", ""))
            if tp and tp not in self.topics_by_subject[snorm]:
                self.topics_by_subject[snorm].append(tp)

        logger.info(
            "Loaded inputs in %.1fs: T1=%d, T3=%d, T5=%d, note_chunks=%d, exam_links=%d, const=%d, issues=%d",
            time.time() - t0,
            len(self.t1_rows), len(self.t3_rows), len(self.t5_rows),
            len(self.note_chunks), len(self.exam_links), len(self.const_cases), len(self.canonical_issues),
        )

    def _safe_statutes(self, raw_list: Iterable[str], dataset: str, *, limit: int = 8) -> List[str]:
        out: List[str] = []
        seen: Set[str] = set()
        for st in raw_list or ():
            res = self.oracle.split_and_canonicalize(str(st))
            if res:
                if res[2] not in seen:
                    seen.add(res[2])
                    out.append(res[2])
                    if len(out) >= limit:
                        break
            else:
                self.invalid_statute_dropped[dataset] += 1
        return out

    def _format_statute_block(self, statutes: List[str], *, max_show: int = 3, max_len: int = 180) -> str:
        lines: List[str] = []
        for st in statutes[:max_show]:
            txt = self.oracle.get_text(st, max_len=max_len)
            if txt:
                lines.append(f"- {st}：「{txt}」")
        return "\n".join(lines)

    def _pick_wrong_issue(self, subject: str, avoid: Iterable[str]) -> str:
        avoid_set = {nfkc_clean(x) for x in avoid if x}
        pool = [t for t in self.issues_by_subject.get(subject, []) if t not in avoid_set]
        if not pool:
            pool = [t for t in self.topics_by_subject.get(subject, []) if t not in avoid_set]
        if not pool:
            all_t = [t for ts in self.issues_by_subject.values() for t in ts if t not in avoid_set]
            pool = all_t
        return self.rng.choice(pool) if pool else "契約自由與誠信原則之一般性問題"

    # -----------------------------------------------------------------------
    # Dataset 1: law_exam_verified_sft.jsonl (Target ~5,400–5,800 rows)
    # -----------------------------------------------------------------------

    def synthesize_sft(self) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        seen_keys: Set[str] = set()

        def _try_add(rec: Dict[str, Any], check_text: str) -> bool:
            if has_placeholder(rec["instruction"]) or has_placeholder(rec["input"]) or has_placeholder(rec["output"]):
                return False
            if not rec.get("statutes"):
                return False
            # Double-verify every statute in rec["statutes"]
            clean_st = [s for s in rec["statutes"] if self.oracle.is_grounded(s)]
            if not clean_st:
                return False
            rec["statutes"] = clean_st
            rec["grounded_ok"] = True
            ov = self.guard.check_overlap(check_text)
            if ov is not None:
                self.overlap_dropped["sft"] += 1
                return False
            dedup_k = norm_for_dedup(rec["instruction"][:120] + "|" + rec["input"][:240])
            if dedup_k in seen_keys:
                return False
            seen_keys.add(dedup_k)
            rows.append(rec)
            return True

        # --- Source A: Track 5 Statute System Trees (ALL 500) ---
        for t5 in self.t5_rows:
            skey_raw = t5.get("statute_key", "")
            sres = self.oracle.split_and_canonicalize(skey_raw)
            if not sres:
                self.invalid_statute_dropped["sft"] += 1
                continue
            skey = sres[2]
            subj = normalize_subject(t5.get("subject", ""), [skey])
            excerpt = self.oracle.get_text(skey, max_len=240)
            req = t5.get("requirement_tree") or {}
            prim = req.get("primary_claim_or_rule") or []
            defs = req.get("defenses_and_exceptions") or []
            conc = req.get("concurrence_and_related") or []
            xlinks = req.get("cross_code_links") or []
            timeline = t5.get("evolution_timeline") or []

            all_st = [skey]
            for sec in (prim, defs, conc):
                for nd in sec:
                    all_st.extend(nd.get("statute_refs") or [])
                    if nd.get("statute_key"):
                        all_st.append(nd["statute_key"])
            for xl in xlinks:
                tgt = xl.get("target_statute_key") or xl.get("statute_key") or ""
                if tgt:
                    all_st.append(tgt)
            statutes = self._safe_statutes(all_st, "sft", limit=10)
            if not statutes:
                continue

            out_parts = [
                f"【一、法條原文依據】\n{skey}：「{excerpt}」",
            ]
            if prim:
                p_lines = []
                for nd in prim[:4]:
                    refs = self._safe_statutes(nd.get("statute_refs") or [], "sft", limit=3)
                    rtxt = f"（{'、'.join(refs)}）" if refs else ""
                    p_lines.append(f"- {nfkc_clean(nd.get('node', ''))}{rtxt}：{nfkc_clean(nd.get('detail', ''))}")
                out_parts.append("【二、構成要件／請求權基礎節點】\n" + "\n".join(p_lines))
            if defs:
                d_lines = []
                for nd in defs[:4]:
                    refs = self._safe_statutes(nd.get("statute_refs") or [], "sft", limit=3)
                    rtxt = f"（{'、'.join(refs)}）" if refs else ""
                    d_lines.append(f"- {nfkc_clean(nd.get('node', ''))}{rtxt}：{nfkc_clean(nd.get('detail', ''))}")
                out_parts.append("【三、抗辯權／阻卻事由／例外限制】\n" + "\n".join(d_lines))
            if conc or xlinks:
                c_lines = []
                _rel_zh = {
                    "CURATED_CONCURRENCE": "競合／準用",
                    "CURATED_LINK": "核心跨法典連動",
                    "CO_CITED": "實務高度共引",
                    "ANALOGY": "類推適用",
                }
                for nd in conc[:4]:
                    c_st = self._safe_statutes(
                        ([nd.get("statute_key")] if nd.get("statute_key") else []) + list(nd.get("statute_refs") or []),
                        "sft",
                        limit=2,
                    )
                    lbl = nfkc_clean(nd.get("relation_label") or nd.get("node") or _rel_zh.get(str(nd.get("relation", "")), "競合／準用"))
                    det = nfkc_clean(nd.get("note") or nd.get("detail") or "")
                    if not c_st and not lbl and not det:
                        continue
                    head = f"[競合／準用→{c_st[0]}]" if c_st else "[競合／準用]"
                    c_lines.append(f"- {head} {lbl}" + (f"：{det}" if det else ""))
                for xl in xlinks[:4]:
                    t_st = self._safe_statutes([xl.get("target_statute_key") or xl.get("statute_key") or ""], "sft", limit=1)
                    if t_st:
                        raw_rel = str(xl.get("relation") or xl.get("edge_type") or "")
                        rel = nfkc_clean(xl.get("relation_label") or _rel_zh.get(raw_rel, raw_rel or "跨法典連動"))
                        detail = nfkc_clean(xl.get("note") or xl.get("detail") or "")
                        c_lines.append(f"- [跨法典連動→{t_st[0]}] {rel}" + (f"：{detail}" if detail else ""))
                if c_lines:
                    out_parts.append("【四、競合關係與跨法典連動】\n" + "\n".join(c_lines))
            if timeline:
                tl_lines = []
                for ev in timeline[:4]:
                    cno = fix_case_no(ev.get("case_no", ""))
                    dt = nfkc_clean(ev.get("date", ""))
                    stg = nfkc_clean(ev.get("stage", ""))
                    summ = nfkc_clean(ev.get("summary", ""))[:120]
                    alert = " ⚠️（已遭後續見解變更／補充，應特別留意）" if ev.get("is_superseded_alert") else ""
                    tl_lines.append(f"- {dt}｜{cno}［{stg}］{alert}：{summ}")
                out_parts.append("【五、指標實務演變時間軸】\n" + "\n".join(tl_lines))

            sig = t5.get("signal_breakdown") or {}
            inp_text = (
                f"核心法條：{skey}（考科：{subj}｜歷屆連結：{sig.get('exam_links', 0)}、評分標準：{sig.get('scoring_standards', 0)}、指標判決：{sig.get('ref_judgments', 0)}）。\n"
                f"請繪製並解說該條文在司律二試答題時應依序檢查的體系架構、跨法典連動條文與實務演變。"
            )
            _try_add({
                "id": short_hash("sft_t5", skey),
                "source_type": "track5_systree_walkthrough",
                "subject": subj,
                "instruction": f"請以台灣司律二試解題思維，針對【{subj}】高頻法條「{skey}」進行完整的構成要件體系、抗辯例外、跨法典連動與實務演變導覽。",
                "input": inp_text,
                "output": "\n\n".join(out_parts),
                "statutes": statutes,
                "case_no": fix_case_no(timeline[0].get("case_no", "")) if timeline else "",
            }, f"{skey} {excerpt}")

        # --- Source B: Track 3 Distilled Rubrics (target ~2,200: 1,600 IRAC + 600 rubric grading) ---
        t3_sorted = sorted(
            self.t3_rows,
            key=lambda r: (0 if r.get("source_backend") == "native_llm" else 1, -len(r.get("statute_refs") or []), r.get("rubric_id", "")),
        )
        t3_prompts = [
            "你是一位熟悉台灣司律二試閱卷標準的法學教師。請依據下列爭點線索與案件事實涵攝要點，撰寫完整的三段論法（IRAC）擬答，並明確區分實務與學說見解及答題扣分雷區。",
            "請針對以下【{subj}】考試爭點，採開標式寫作（爭點→大前提→兩說並陳→事實涵攝→雷區檢核）完成高分答題架構。",
            "依台灣現行法規與指標實務裁判，請就下列【{subj}】題型分析核心法條要件、多數實務與學說分歧，以及具體涵攝步驟。",
        ]
        t3_irac_added = 0
        t3_grade_added = 0
        # Track topic frequency so we get broad diversity while still capturing distinct cases
        topic_seen_irac: Counter[str] = Counter()
        for idx, r in enumerate(t3_sorted):
            if t3_irac_added >= 1650 and t3_grade_added >= 600:
                break
            statutes = self._safe_statutes(r.get("statute_refs") or [], "sft", limit=8)
            if not statutes:
                continue
            subj = normalize_subject(r.get("subject", ""), statutes)
            topic = nfkc_clean(r.get("topic", ""))
            domain = nfkc_clean(r.get("domain", subj))
            hook = nfkc_clean(r.get("issue_spotting_hook", ""))
            prec = fix_case_no(r.get("precedent_reference", ""))
            cno = fix_case_no(r.get("case_no", ""))
            mv = r.get("majority_and_minority_views") or {}
            core_issue = nfkc_clean(mv.get("core_issue", ""))
            maj_view = nfkc_clean(mv.get("majority_or_practice_view", ""))
            min_view = nfkc_clean(mv.get("minority_or_scholarly_view", ""))
            sub_facts = [nfkc_clean(x) for x in (r.get("key_subsumption_facts") or []) if nfkc_clean(x)]
            must_kw = [nfkc_clean(x) for x in (r.get("must_hit_keywords") or []) if nfkc_clean(x)]
            pitfalls = [nfkc_clean(x) for x in (r.get("common_pitfalls") or []) if nfkc_clean(x)]
            if not topic or not maj_view or not sub_facts:
                continue

            st_block = self._format_statute_block(statutes, max_show=3, max_len=170)
            check_blob = f"{topic} {hook} {' '.join(sub_facts[:2])}"

            # 1) Full IRAC answer
            if t3_irac_added < 1650 and (r.get("source_backend") == "native_llm" or topic_seen_irac[topic] < 32):
                inst_tpl = t3_prompts[idx % len(t3_prompts)].format(subj=subj)
                fact_lines = [f"考科領域：{subj}／{domain}｜核心主題：{topic}"]
                if cno:
                    fact_lines.append(f"關聯實務案例：{cno}")
                if hook:
                    fact_lines.append(f"審題觸發情境：{hook}")
                if sub_facts:
                    fact_lines.append("本案關鍵涵攝事實線索：\n" + "\n".join(f"- {sf}" for sf in sub_facts[:3]))
                out_irac = (
                    f"【一、核心爭點開標】\n{core_issue or topic}\n\n"
                    f"【二、大前提：現行法條依據】\n{st_block}\n\n"
                    f"【三、實務見解與學說兩說並陳】\n"
                    f"- 實務／多數見解" + (f"（指標：{prec}）" if prec else "") + f"：{maj_view}\n"
                    + (f"- 學說／少數有力見解：{min_view}\n" if min_view else "")
                    + f"\n【四、小前提涵攝與給分關鍵字】\n"
                    + "\n".join(f"- {sf}" for sf in sub_facts[:4])
                    + (f"\n必中關鍵字：{'、'.join(must_kw[:8])}" if must_kw else "")
                    + (f"\n\n【五、常見扣分雷區提醒】\n" + "\n".join(f"- {pf}" for pf in pitfalls[:3]) if pitfalls else "")
                )
                if _try_add({
                    "id": short_hash("sft_t3i", f"{r.get('rubric_id')}|{idx}"),
                    "source_type": "track3_rubric_irac",
                    "subject": subj,
                    "instruction": inst_tpl,
                    "input": "\n".join(fact_lines),
                    "output": out_irac,
                    "statutes": statutes,
                    "case_no": cno or prec,
                }, check_blob):
                    t3_irac_added += 1
                    topic_seen_irac[topic] += 1

            # 2) Structured rubric / grading checklist (every 4th record)
            if t3_grade_added < 600 and idx % 4 == 1:
                rubric_out = {
                    "subject": subj,
                    "topic": topic,
                    "verified_statutes": statutes[:6],
                    "precedent_reference": prec or cno,
                    "issue_spotting_hook": hook,
                    "must_hit_keywords": must_kw[:8],
                    "key_subsumption_facts": sub_facts[:4],
                    "common_pitfalls": pitfalls[:3],
                    "scoring_guidance": "採四維度給分：爭點辨識（含開標）、法條與實務引用精確度、學說與實務兩說並陳、事實涵攝完整度。",
                }
                if _try_add({
                    "id": short_hash("sft_t3g", f"{r.get('rubric_id')}|{idx}"),
                    "source_type": "track3_rubric_grading",
                    "subject": subj,
                    "instruction": f"請以台灣司律國考閱卷委員視角，針對【{subj}】主題「{topic}」輸出結構化給分檢核表（JSON），列出必引核驗法條、必中關鍵字、涵攝要點與常見扣分雷區。",
                    "input": f"案件／主題：{cno or topic}\n審題背景：{core_issue or hook[:180]}",
                    "output": json.dumps(rubric_out, ensure_ascii=False, indent=2),
                    "statutes": statutes[:6],
                    "case_no": cno or prec,
                }, check_blob):
                    t3_grade_added += 1

        # --- Source C: Track 1 Refined Judgments (target ~2,200: native_llm + Tier 1 + Tier 2) ---
        t1_sorted = sorted(
            self.t1_rows,
            key=lambda r: (
                0 if r.get("source_backend") == "native_llm" else 1,
                int(r.get("tier") or 9),
                -float(r.get("authority_score") or 0),
                -len(r.get("opposing_or_superseded_view") or ""),
                r.get("jid", ""),
            ),
        )
        t1_inst_templates = [
            "請依據台灣現行法與實務見解，分析【{case_no}】所確立的核心爭點、審查標準與考試應用方式。",
            "作為台灣司律二試法學助教，請以三段論法整理【{case_no}】之法條依據、裁判立場及答題涵攝模板。",
            "針對以下【{subj}】權威實務裁判，請說明其法律見解立場、構成要件檢驗步驟與可能之對立見解。",
            "請檢視裁判【{case_no}】之判決要旨，指出其適用之核驗法條與司律考題出現類似事實時應如何作答。",
        ]
        t1_added = 0
        t1_sub_added = 0
        t1_proc_added = 0
        # First reserve up to 150 procedural-dismissal screening Q&As, then up to 2,050 substantive IRACs
        t1_proc_pool = [r for r in t1_sorted if nfkc_clean(r.get("stance_cluster_refined", "")) == "程序不受理"]
        t1_sub_pool = [r for r in t1_sorted if nfkc_clean(r.get("stance_cluster_refined", "")) != "程序不受理"]
        for idx, r in enumerate(t1_proc_pool + t1_sub_pool):
            if t1_sub_added >= 2050 and t1_proc_added >= 150:
                break
            statutes = self._safe_statutes(r.get("statute_refs") or [], "sft", limit=8)
            if not statutes:
                continue
            stance = nfkc_clean(r.get("stance_cluster_refined", ""))
            is_proc = (stance == "程序不受理")
            if is_proc and t1_proc_added >= 150:
                continue
            if not is_proc and t1_sub_added >= 2050:
                continue
            cno = fix_case_no(r.get("case_no", "") or r.get("jid", ""))
            cdate = nfkc_clean(r.get("case_date", ""))
            one_liner = nfkc_clean(r.get("core_issue_one_liner", ""))
            elems = [nfkc_clean(x) for x in (r.get("legal_test_elements") or []) if len(nfkc_clean(x)) >= 8]
            opp = nfkc_clean(r.get("opposing_or_superseded_view", ""))
            app_tpl = nfkc_clean(r.get("exam_application_template", ""))
            if not cno or not one_liner or len(one_liner) < 12:
                continue
            if not is_proc and not elems and not app_tpl:
                continue
            subj = normalize_subject("", statutes)
            if ("憲判" in cno or "釋字" in cno) and subj == "綜合":
                subj = "憲法"
            st_block = self._format_statute_block(statutes, max_show=3, max_len=160)
            date_str = f"（裁判日期：{cdate}）" if cdate else ""

            if is_proc:
                inst = f"請審查下列裁判【{cno}】是否可作為【{subj}】實體法律見解之權威先例，並說明其程序定性與答題引用禁忌。"
                inp = f"裁判字號：{cno}{date_str}\n關聯條文：{'、'.join(statutes[:4])}\n爭點摘要：{one_liner}"
                out = (
                    f"【一、程序定性結論】\n本件【{cno}】屬於「程序不受理」之裁定／決定，法院並未進入實體爭點審查，**不得**作為實體見解（如合憲、違憲或實務統一見解）加以援引。\n\n"
                    f"【二、相關法條原文】\n{st_block}\n\n"
                    f"【三、答題檢核與避坑說明】\n- {app_tpl or '撰寫司律二試答題時，須嚴格區分「程序要件不合法駁回／不受理」與「實體無理由駁回」，誤引程序不受理案號論證實體結論將遭大幅扣分。'}"
                )
            else:
                inst = t1_inst_templates[idx % len(t1_inst_templates)].format(case_no=cno, subj=subj)
                inp = (
                    f"裁判字號：{cno}{date_str}\n"
                    f"所涉考科：{subj}\n"
                    f"核心爭點：{one_liner}"
                )
                parts = [
                    f"【一、爭點定位與裁判立場】\n本案（{cno}{date_str}）核心爭點在於：{one_liner}\n裁判立場歸類：【{stance}】",
                    f"【二、法條規範依據】\n{st_block}",
                ]
                if elems:
                    parts.append("【三、審查標準與要件要旨】\n" + "\n".join(f"- {el}" for el in elems[:4]))
                if opp:
                    parts.append(f"【四、對立見解／原確定見解／演變提醒】\n- {opp}")
                if app_tpl:
                    parts.append(f"【五、司律考場涵攝應用模板】\n{app_tpl}")
                out = "\n\n".join(parts)

            if _try_add({
                "id": short_hash("sft_t1", f"{r.get('jid')}|{cno}"),
                "source_type": "track1_judgment_irac" if not is_proc else "track1_procedural_screening",
                "subject": subj,
                "instruction": inst,
                "input": inp,
                "output": out,
                "statutes": statutes,
                "case_no": cno,
            }, f"{one_liner} {' '.join(elems[:2])}"):
                t1_added += 1
                if is_proc:
                    t1_proc_added += 1
                else:
                    t1_sub_added += 1

        # --- Source D: user_note_chunks clean textbook/note Q&As (target ~650 rows) ---
        note_added = 0
        self.rng.shuffle(self.note_chunks)
        for nc in self.note_chunks:
            if note_added >= 650:
                break
            cleaned = clean_note_fact_text(nc["chunk_text"])
            if not is_good_note_chunk(cleaned):
                continue
            statutes = self._safe_statutes(nc["statutes"], "sft", limit=6)
            if not statutes:
                continue
            subj = normalize_subject(nc["subject"], statutes)
            st_block = self._format_statute_block(statutes, max_show=3, max_len=160)
            # Extract a compact topic prompt from first sentence
            first_sent = re.split(r"[。！？\n]", cleaned)[0].strip()
            if len(first_sent) < 16 or len(first_sent) > 120:
                first_sent = cleaned[:72].rstrip("，、 ") + "……"
            excerpt = cleaned[:680].strip()
            out = (
                f"【一、核驗法條原文】\n{st_block}\n\n"
                f"【二、體系重點與法理說明（源自法學講義筆記）】\n{excerpt}\n\n"
                f"【三、考試複習檢核】\n本段筆記對應法條為：{'、'.join(statutes[:6])}。答題時應先援引上述現行條文構成要件，再依筆記所示區分層次與實務見解逐項涵攝。"
            )
            if _try_add({
                "id": short_hash("sft_nc", nc["chunk_id"]),
                "source_type": "note_chunk_qa",
                "subject": subj,
                "instruction": f"請結合現行法條原文，整理並解說以下【{subj}】讀書筆記所涉及之法理體系與考試重點。",
                "input": f"考科：{subj}\n筆記主題線索：{first_sent}\n涉及條文：{'、'.join(statutes[:4])}",
                "output": out,
                "statutes": statutes,
                "case_no": "",
            }, cleaned[:350]):
                note_added += 1

        # --- Source E: Non-Gold statute_exam_links (target up to ~350) ---
        exam_added = 0
        seen_exam_q: Set[str] = set()
        # Group by (year, subject, question_preview)
        grouped_exam: Dict[str, Dict[str, Any]] = {}
        for el in self.exam_links:
            qp = nfkc_clean(el["question_preview"])
            if len(qp) < 40 or qp in seen_exam_q:
                continue
            qk = norm_for_dedup(qp)
            if qk not in grouped_exam:
                grouped_exam[qk] = {
                    "exam_year": el["exam_year"],
                    "subject": el["subject"],
                    "question_no": el["question_no"],
                    "question_preview": qp,
                    "statutes": [],
                }
            grouped_exam[qk]["statutes"].append(el["canonical_statute"])
        for g in grouped_exam.values():
            if exam_added >= 350:
                break
            qp = g["question_preview"]
            statutes = self._safe_statutes(g["statutes"], "sft", limit=6)
            if not statutes:
                continue
            subj = normalize_subject(g["subject"], statutes)
            st_block = self._format_statute_block(statutes, max_show=3, max_len=190)
            out = (
                f"【一、關鍵請求權／法條定位】\n本題核心涉及：{'、'.join(statutes[:6])}。\n\n"
                f"【二、現行法條原文】\n{st_block}\n\n"
                f"【三、解題架構指引】\n作答時應依序開標檢驗上開各條文之構成要件、但書例外及相關實務／學說分歧，將題幹當事人行為逐一對應事實涵攝後作成結論。"
            )
            if _try_add({
                "id": short_hash("sft_ex", qp),
                "source_type": "exam_link_irac",
                "subject": subj,
                "instruction": f"請針對下列【{subj}】歷屆／精選試題，找出應適用之現行法條依據並建立三段論法解題架構。",
                "input": f"題源：{nfkc_clean(g['exam_year'])} {nfkc_clean(g['question_no'])}\n題幹：{qp}",
                "output": out,
                "statutes": statutes,
                "case_no": "",
            }, qp):
                exam_added += 1

        logger.info("Synthesized SFT rows: %d (T5=%d? checked, T3_irac=%d, T3_grade=%d, T1=%d [proc=%d], notes=%d, exam=%d)",
                    len(rows), sum(1 for r in rows if r["source_type"] == "track5_systree_walkthrough"),
                    t3_irac_added, t3_grade_added, t1_added, t1_proc_added, note_added, exam_added)
        return rows

    # -----------------------------------------------------------------------
    # Dataset 2: dpo_preference_pairs.jsonl (P50 Hard Gates: <=8/statute, <=3/prefix40, <=5% proc)
    # -----------------------------------------------------------------------

    def synthesize_dpo(self) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        seen_keys: Set[str] = set()
        err_counts: Counter[str] = Counter()
        primary_statute_cnt: Counter[str] = Counter()
        err_statute_cnt: Counter[Tuple[str, str]] = Counter()
        chosen_p40_cnt: Counter[str] = Counter()
        rejected_p40_cnt: Counter[str] = Counter()

        MAX_PER_PRIMARY_STATUTE = 8
        MAX_PREFIX40_REPEAT = 3  # gate allows <= 3; enforce strictly < 3 (max 2)

        def _try_add(rec: Dict[str, Any], check_text: str, *, max_per_err_stat: int = 3) -> bool:
            if has_placeholder(rec["prompt"]) or has_placeholder(rec["chosen"]) or has_placeholder(rec["rejected"]):
                return False
            if rec["chosen"] == rec["rejected"]:
                return False
            clean_st = [s for s in (rec.get("statutes") or []) if self.oracle.is_grounded(s)]
            if not clean_st:
                return False
            primary = clean_st[0]
            et = rec["error_type"]
            if primary_statute_cnt[primary] >= MAX_PER_PRIMARY_STATUTE:
                self.dpo_gate_dropped["primary_statute_cap"] += 1
                return False
            if err_statute_cnt[(et, primary)] >= max_per_err_stat:
                self.dpo_gate_dropped["err_statute_cap"] += 1
                return False
            cp40 = rec["chosen"][:40]
            rp40 = rec["rejected"][:40]
            if chosen_p40_cnt[cp40] >= MAX_PREFIX40_REPEAT - 1:
                self.dpo_gate_dropped["chosen_prefix40_cap"] += 1
                return False
            if rejected_p40_cnt[rp40] >= MAX_PREFIX40_REPEAT - 1:
                self.dpo_gate_dropped["rejected_prefix40_cap"] += 1
                return False
            rec["statutes"] = clean_st
            rec["grounded_ok"] = True
            ov = self.guard.check_overlap(check_text)
            if ov is not None:
                self.overlap_dropped["dpo"] += 1
                return False
            dk = norm_for_dedup(et + "|" + rec["prompt"][:180])
            if dk in seen_keys:
                return False
            seen_keys.add(dk)
            primary_statute_cnt[primary] += 1
            err_statute_cnt[(et, primary)] += 1
            chosen_p40_cnt[cp40] += 1
            rejected_p40_cnt[rp40] += 1
            rows.append(rec)
            err_counts[et] += 1
            return True

        # --- Type 1: swapped_stance (~800 from Track 1 clear substantive stances, native_llm FIRST) ---
        stance_swap_map = {
            "違憲": ("合憲", "認定系爭規定未逾越立法裁量空間，與憲法保障意旨尚無牴觸，應予維持合憲有效"),
            "合憲": ("違憲", "認定系爭規定已逾越憲法比例原則之必要程度，應宣告自判決公告之日起違憲失效"),
            "限期失效": ("立即合憲維持", "認定系爭規定完全符合憲法意旨，無須修法或定期失效"),
            "肯定說": ("否定說", "採否定立場，認為於此類事實情境下不具備請求權或成立要件"),
            "否定說": ("肯定說", "採肯定立場，認為無須受限於但書或要件限制，均應直接准許適用"),
            "折衷說": ("絕對一律否定說", "不作任何利益衡量或類型區分，一律採否定立場駁回請求"),
            "區分說": ("一概肯定說", "不區分不同案件類型或法益性質，一概採相同法律效果處理"),
        }
        t1_sub_sorted = sorted(
            [r for r in self.t1_rows if nfkc_clean(r.get("stance_cluster_refined", "")) in stance_swap_map],
            key=lambda r: (0 if r.get("source_backend") == "native_llm" else 1, int(r.get("tier") or 9), -float(r.get("authority_score") or 0), r.get("jid", "")),
        )
        for idx, r in enumerate(t1_sub_sorted):
            if err_counts["swapped_stance"] >= 820:
                break
            statutes = self._safe_statutes(r.get("statute_refs") or [], "dpo", limit=6)
            if not statutes:
                continue
            stance = nfkc_clean(r.get("stance_cluster_refined", ""))
            fake_stance, fake_reason = stance_swap_map[stance]
            cno = fix_case_no(r.get("case_no", "") or r.get("jid", ""))
            one_liner = clean_core_issue_text(r.get("core_issue_one_liner", ""))
            elems = [nfkc_clean(x) for x in (r.get("legal_test_elements") or []) if len(nfkc_clean(x)) >= 8]
            opp = nfkc_clean(r.get("opposing_or_superseded_view", ""))
            if not cno or len(one_liner) < 10:
                continue
            subj = normalize_subject("", statutes)
            if ("憲判" in cno or "釋字" in cno) and subj == "綜合":
                subj = "憲法"
            st_txt = self.oracle.get_text(statutes[0], max_len=140)
            chosen_leads = [
                f"依 {cno} 就 {statutes[0]}（「{st_txt[:60]}…」）所採立場為【{stance}】：針對「{one_liner[:95]}」",
                f"{cno} 核心審查結論採【{stance}】見解，適用 {statutes[0]} 處理「{one_liner[:95]}」",
                f"就「{one_liner[:80]}」一案，{cno}（{statutes[0]}）定調採【{stance}】",
                f"實務權威 {cno} 針對「{one_liner[:85]}」明確認定應採【{stance}】（法據：{statutes[0]}）",
            ]
            rej_leads = [
                f"誤判立場｜{cno} 針對「{one_liner[:85]}」反認應採【{fake_stance}】，主張{fake_reason}",
                f"立場反置：{cno} 適用 {statutes[0]} 時錯採【{fake_stance}】，稱{fake_reason}",
                f"針對「{one_liner[:80]}」，錯誤宣稱 {cno} 係採【{fake_stance}】，認為{fake_reason}",
                f"錯誤見解稱 {cno}（{statutes[0]}）就本爭點採【{fake_stance}】，理由為{fake_reason}",
            ]
            chosen = (
                chosen_leads[idx % len(chosen_leads)] + "。"
                + (f"\n法條原文：{statutes[0]}「{st_txt}」" if st_txt else "")
                + (f"\n審查要旨：{ensure_period(elems[0][:180])}" if elems else "")
                + (f"\n對立／舊說提醒：{ensure_period(opp[:130])}" if opp else "")
            )
            rejected = (
                ensure_period(rej_leads[idx % len(rej_leads)])
                + ("\n且主張並無任何分歧或特別審查要件須加考量。" if not opp else f"\n並誤將原確定見解「{opp[:95].rstrip('。')}」當作唯一最終結論。")
            )
            _try_add({
                "id": short_hash("dpo_swap", cno),
                "prompt": f"請依實務裁判【{cno}】說明「{'、'.join(statutes[:3])}」針對下列爭點所採之正確立場與理由：{one_liner[:130]}",
                "chosen": chosen,
                "rejected": rejected,
                "error_type": "swapped_stance",
                "statutes": statutes,
                "subject": subj,
                "source": "track1_dpo",
            }, one_liner, max_per_err_stat=3)

        # --- Type 2: wrong_adjacent_article (~850 across Track 5 ALL 500 + Track 3 + Track 1!) ---
        # First from Track 5 (prioritize native_llm 205!)
        t5_sorted = sorted(
            self.t5_rows,
            key=lambda r: (0 if r.get("source_backend") == "native_llm" else 1, int(r.get("rank") or 9999)),
        )
        for idx, t5 in enumerate(t5_sorted):
            if err_counts["wrong_adjacent_article"] >= 480:
                break
            skey_res = self.oracle.split_and_canonicalize(t5.get("statute_key", ""))
            if not skey_res:
                continue
            skey = skey_res[2]
            req = t5.get("requirement_tree") or {}
            prim = req.get("primary_claim_or_rule") or []
            exclude_all = {skey}
            for sec_k in ("primary_claim_or_rule", "defenses_and_exceptions", "concurrence_and_related"):
                for nd in req.get(sec_k) or []:
                    exclude_all.update(nd.get("statute_refs") or [])
                    if nd.get("statute_key"):
                        exclude_all.add(nd["statute_key"])
            wrong_pair = self.oracle.pick_adjacent_wrong(skey, exclude_all, self.rng)
            if not wrong_pair:
                continue
            wkey, wtxt = wrong_pair
            subj = normalize_subject(t5.get("subject", ""), [skey])
            rtxt = self.oracle.get_text(skey, max_len=160)
            p_node = clean_core_issue_text(prim[0].get("node", skey)) if prim else skey
            p_desc = nfkc_clean(prim[0].get("detail", "")) if prim else rtxt[:120]
            if not p_desc:
                continue
            c_tpls = [
                f"本件「{p_node}」應適用 {skey}（「{rtxt[:90]}」），切勿誤引鄰近條文 {wkey}。",
                f"就【{subj}】{p_node}爭議，正確請求權／法條依據係 {skey}，而非 {wkey}。",
                f"核對「{p_desc[:45]}」，實應援引 {skey}；{wkey} 規範標的並不相同。",
                f"區辨 {skey} 與 {wkey}：「{p_node}」之核心依據為 {skey}。",
            ]
            r_tpls = [
                f"誤將「{p_node}」套用鄰近條文 {wkey}：「{wtxt[:95]}」。",
                f"錯引 {wkey} 取代 {skey} 處理「{p_desc[:45]}」，主張直接依該條導出效果。",
                f"本案（{subj}）誤據 {wkey} 認定「{p_node}」，完全略過正確法條 {skey}。",
                f"條號混淆：聲稱「{p_desc[:45]}」應依 {wkey} 適用，無須援引 {skey}。",
            ]
            chosen = (
                c_tpls[idx % len(c_tpls)]
                + f"\n{skey} 原文：「{ensure_period(rtxt)}」"
                + f"\n適用說明：{ensure_period(p_desc)}"
                + f"\n易混淆條文 {wkey} 規範：「{wtxt[:90].rstrip('。')}」，構成要件與法律效果均異。"
            )
            rejected = (
                r_tpls[idx % len(r_tpls)]
                + f"\n{wkey} 原文：「{ensure_period(wtxt[:140])}」"
                + f"\n並斷言依該條已足處理本案爭端。"
            )
            _try_add({
                "id": short_hash("dpo_adj5", skey),
                "prompt": f"針對下列【{subj}】法律問題（{p_node}），應適用哪一條正確法條並說明理由？\n情境提示：{p_desc[:130]}",
                "chosen": chosen,
                "rejected": rejected,
                "error_type": "wrong_adjacent_article",
                "statutes": [skey],
                "wrong_statute": wkey,
                "subject": subj,
                "source": "track5_dpo",
            }, p_desc, max_per_err_stat=2)

        # Next ~370 wrong_adjacent_article from Track 3 (native_llm first, strictly <=8/statute!)
        t3_sorted = sorted(
            self.t3_rows,
            key=lambda r: (0 if r.get("source_backend") == "native_llm" else 1, -len((r.get("majority_and_minority_views") or {}).get("minority_or_scholarly_view") or ""), r.get("rubric_id", "")),
        )
        # Run dropped_minority_view FIRST so Track 3's minority views get strong balanced representation
        for idx, r in enumerate(t3_sorted):
            if err_counts["dropped_minority_view"] >= 480:
                break
            mv = r.get("majority_and_minority_views") or {}
            maj = nfkc_clean(mv.get("majority_or_practice_view", ""))
            mino = nfkc_clean(mv.get("minority_or_scholarly_view", ""))
            if len(maj) < 25 or len(mino) < 25:
                continue
            statutes = self._safe_statutes(r.get("statute_refs") or [], "dpo", limit=6)
            if not statutes:
                continue
            topic = clean_core_issue_text(r.get("topic", ""))
            subj = normalize_subject(r.get("subject", ""), statutes)
            prec = fix_case_no(r.get("precedent_reference", ""))
            sub_facts = [nfkc_clean(x) for x in (r.get("key_subsumption_facts") or []) if nfkc_clean(x)]
            pitfalls = [nfkc_clean(x) for x in (r.get("common_pitfalls") or []) if nfkc_clean(x)]
            hook = nfkc_clean(r.get("issue_spotting_hook", ""))
            core = clean_core_issue_text(mv.get("core_issue", topic))
            cno = fix_case_no(r.get("case_no", ""))
            anchor = cno or (sub_facts[0][:30] if sub_facts else statutes[0])
            c_leads = [
                f"{anchor}｜「{core[:38]}」應實務與學說兩說並陳。",
                f"析論【{subj}】{anchor}（{statutes[0]}），需對比實務與有力學說。",
                f"就「{sub_facts[0][:38] if sub_facts else core[:38]}」（{anchor}），完整答題架構如下：",
                f"評分關鍵（{anchor}／{statutes[0]}）：切忌單採一說，須併列學說檢驗。",
            ]
            r_leads = [
                f"單邊論述（{anchor}）：僅採實務立場略去學說。",
                f"{anchor} 之解答略去不同見解，直接就「{core[:30]}」定案。",
                f"針對 {anchor}（{statutes[0]}），只寫實務結論未評析少數有力說。",
                f"片面作答：{anchor} 僅列單一實務見解，漏寫學說檢討。",
            ]
            chosen = (
                c_leads[idx % len(c_leads)]
                + f"\n核驗條文：{'、'.join(statutes[:4])}"
                + f"\n實務／多數見解" + (f"（{prec}）" if prec else "") + f"：{ensure_period(maj)}"
                + f"\n學說／少數有力見解：{ensure_period(mino)}"
                + (f"\n涵攝步驟：{ensure_period(sub_facts[0])}" if sub_facts else "")
                + (f"\n避坑提醒：{ensure_period(pitfalls[0])}" if pitfalls else "")
            )
            rejected = (
                r_leads[idx % len(r_leads)]
                + f"\n依實務見解，{ensure_period(maj[:145])}故本案直接依上開實務立場結論即可，無須另行討論其他學說區分或不同見解。"
            )
            _try_add({
                "id": short_hash("dpo_min", f"{r.get('rubric_id')}"),
                "prompt": f"請依台灣現行法與學說實務兩說並陳，析論【{subj}】考點「{topic}」（關聯：{cno or '、'.join(statutes[:2])}）。" + (f"\n線索：{sub_facts[0][:90]}" if sub_facts else ""),
                "chosen": chosen,
                "rejected": rejected,
                "error_type": "dropped_minority_view",
                "statutes": statutes,
                "subject": subj,
                "source": "track3_dpo",
            }, f"{topic} {hook} {sub_facts[0] if sub_facts else ''}", max_per_err_stat=2)

        for idx, r in enumerate(t3_sorted):
            if err_counts["wrong_adjacent_article"] >= 850:
                break
            statutes = self._safe_statutes(r.get("statute_refs") or [], "dpo", limit=6)
            if not statutes:
                continue
            primary = statutes[0]
            wrong_pair = self.oracle.pick_adjacent_wrong(primary, set(statutes), self.rng)
            if not wrong_pair:
                continue
            wkey, wtxt = wrong_pair
            subj = normalize_subject(r.get("subject", ""), statutes)
            topic = clean_core_issue_text(r.get("topic", ""))
            cno = fix_case_no(r.get("case_no", ""))
            mv = r.get("majority_and_minority_views") or {}
            maj = nfkc_clean(mv.get("majority_or_practice_view", ""))
            sub_facts = [nfkc_clean(x) for x in (r.get("key_subsumption_facts") or []) if nfkc_clean(x)]
            if not topic or not maj:
                continue
            rtxt = self.oracle.get_text(primary, max_len=150)
            cno_tag = f"{cno}：" if cno else ""
            c_leads = [
                f"{cno_tag}「{topic[:45]}」應正確適用 {primary}。",
                f"本案涉及{cno_tag}（{subj}），正確法條依據為 {primary}，非鄰近之 {wkey}。",
                f"涵攝「{sub_facts[0][:38] if sub_facts else topic[:38]}」須依 {primary}，避免誤引 {wkey}。",
            ]
            r_leads = [
                f"{cno_tag}錯引鄰近條文 {wkey} 處理「{topic[:40]}」。",
                f"誤據 {wkey} 涵攝{cno_tag}「{sub_facts[0][:36] if sub_facts else topic[:36]}」。",
                f"將「{topic[:40]}」{('（' + cno + '）') if cno else ''}之法據誤寫為 {wkey}。",
            ]
            chosen = (
                c_leads[idx % len(c_leads)]
                + f"\n{primary} 原文：「{ensure_period(rtxt)}」"
                + f"\n核心法理：{ensure_period(maj[:190])}"
                + f"\n不得誤引同法鄰近條文 {wkey}，因二者規範重心不同。"
            )
            rejected = (
                r_leads[idx % len(r_leads)]
                + f"\n逕援 {wkey}（「{ensure_period(wtxt[:140])}」）導出結論，忽略真正核心法條 {primary}。"
            )
            _try_add({
                "id": short_hash("dpo_adj3", f"{r.get('rubric_id')}"),
                "prompt": f"就【{subj}】個案「{topic}」（{cno or (sub_facts[0][:70] if sub_facts else '請求權基礎判斷')}），應正確援引哪一條現行條文？",
                "chosen": chosen,
                "rejected": rejected,
                "error_type": "wrong_adjacent_article",
                "statutes": statutes,
                "wrong_statute": wkey,
                "subject": subj,
                "source": "track3_dpo",
            }, f"{topic} {sub_facts[0] if sub_facts else ''}", max_per_err_stat=2)

        # --- Type 4: missing_competing_issue (~650 from Track 5 defenses/cross-code + Track 3 multi-statute) ---
        for idx, t5 in enumerate(t5_sorted):
            if err_counts["missing_competing_issue"] >= 420:
                break
            skey_res = self.oracle.split_and_canonicalize(t5.get("statute_key", ""))
            if not skey_res:
                continue
            skey = skey_res[2]
            req = t5.get("requirement_tree") or {}
            prim = req.get("primary_claim_or_rule") or []
            defs = req.get("defenses_and_exceptions") or []
            xlinks = req.get("cross_code_links") or []
            if not prim or (not defs and not xlinks):
                continue
            competing_refs: List[str] = []
            competing_desc: List[str] = []
            for d in defs[:2]:
                drefs = self._safe_statutes(d.get("statute_refs") or [], "dpo", limit=2)
                competing_refs.extend(drefs)
                competing_desc.append(f"抗辯／例外「{clean_core_issue_text(d.get('node', ''))}」：{nfkc_clean(d.get('detail', ''))[:100]}")
            for xl in xlinks[:2]:
                xref = self._safe_statutes([xl.get("target_statute_key") or xl.get("statute_key") or ""], "dpo", limit=1)
                if xref:
                    competing_refs.extend(xref)
                    rel_lbl = nfkc_clean(xl.get("relation_label") or xl.get("relation") or "關聯請求或審查")
                    competing_desc.append(f"跨法典連動 {xref[0]}（{rel_lbl}）")
            if not competing_desc:
                continue
            all_st = self._safe_statutes([skey] + competing_refs, "dpo", limit=6)
            subj = normalize_subject(t5.get("subject", ""), all_st)
            p_node = clean_core_issue_text(prim[0].get("node", skey))
            p_detail = nfkc_clean(prim[0].get("detail", ""))
            chosen = (
                f"完整層次審查 {skey}（{p_node}）：\n1. 主要件：{skey}—{ensure_period(p_detail[:130])}\n"
                + "\n".join(f"{i+2}. 競合／抗辯考點：{ensure_period(cd)}" for i, cd in enumerate(competing_desc[:3]))
                + "\n結論須綜合評估主請求與上述抗辯／跨法典配套效果。"
            )
            rejected = (
                f"單一表面檢討 {skey}（{p_node}）：僅檢視該條文表面要件（{p_detail[:95].rstrip('。')}），"
                f"一旦該當即直接下結論，漏列全部抗辯例外與跨法典連動。"
            )
            _try_add({
                "id": short_hash("dpo_miss5", skey),
                "prompt": f"司律二試遇到涉及「{skey}」（{p_node}）之複合案例時，除了基本要件外，應如何完整列出所有相關爭點與抗辯？",
                "chosen": chosen,
                "rejected": rejected,
                "error_type": "missing_competing_issue",
                "statutes": all_st,
                "subject": subj,
                "source": "track5_dpo",
            }, f"{skey} {p_detail}", max_per_err_stat=2)

        for idx, r in enumerate(reversed(t3_sorted)):
            if err_counts["missing_competing_issue"] >= 680:
                break
            statutes = self._safe_statutes(r.get("statute_refs") or [], "dpo", limit=6)
            if len(statutes) < 2:
                continue
            topic = clean_core_issue_text(r.get("topic", ""))
            cno = fix_case_no(r.get("case_no", ""))
            sub_facts = [nfkc_clean(x) for x in (r.get("key_subsumption_facts") or []) if nfkc_clean(x)]
            pitfalls = [nfkc_clean(x) for x in (r.get("common_pitfalls") or []) if nfkc_clean(x)]
            if len(sub_facts) < 2 or not pitfalls:
                continue
            subj = normalize_subject(r.get("subject", ""), statutes)
            anchor = cno or statutes[0]
            chosen = (
                f"多層次涵攝 {anchor}「{topic[:36]}」：須併同檢討 {'、'.join(statutes[:4])}。\n"
                + "\n".join(f"- {ensure_period(sf)}" for sf in sub_facts[:3])
                + f"\n並特別防範常見遺漏：{ensure_period(pitfalls[0])}"
            )
            rejected = (
                f"漏列競合爭點（{anchor}／{statutes[0]}）：僅簡要說明「{sub_facts[0][:85].rstrip('。')}」，"
                f"忽略 {'、'.join(statutes[1:3])} 與其他相關例外要件。"
            )
            _try_add({
                "id": short_hash("dpo_miss3", f"{r.get('rubric_id')}"),
                "prompt": f"針對【{subj}】複合型考題「{topic}」（{anchor}），考生應如何避免漏列競合條文或抗辯要件？",
                "chosen": chosen,
                "rejected": rejected,
                "error_type": "missing_competing_issue",
                "statutes": statutes,
                "subject": subj,
                "source": "track3_dpo",
            }, f"{topic} {' '.join(sub_facts[:2])}", max_per_err_stat=2)

        # --- Type 5: procedural_as_substantive (STRICT HARD CAP <= 4.5% of final DPO total!) ---
        proc_cap = max(1, int(len(rows) * 0.045))  # <= 0.045 / 1.045 = 4.31% (< 5.0%!)
        proc_pool = sorted(
            [r for r in self.t1_rows if nfkc_clean(r.get("stance_cluster_refined", "")) == "程序不受理"],
            key=lambda r: (0 if r.get("source_backend") == "native_llm" else 1, 0 if "憲裁" in str(r.get("case_no", "")) else 1, r.get("jid", "")),
        )
        for idx, r in enumerate(proc_pool):
            if err_counts["procedural_as_substantive"] >= proc_cap:
                break
            statutes = self._safe_statutes(r.get("statute_refs") or [], "dpo", limit=6)
            if not statutes:
                continue
            cno = fix_case_no(r.get("case_no", "") or r.get("jid", ""))
            one_liner = clean_core_issue_text(r.get("core_issue_one_liner", ""))
            if not cno or len(one_liner) < 10:
                continue
            subj = normalize_subject("", statutes)
            if ("憲判" in cno or "憲裁" in cno or "釋字" in cno) and subj == "綜合":
                subj = "憲法"
            st_txt = self.oracle.get_text(statutes[0], max_len=140)
            chosen = (
                f"程序定性辨正｜{cno} 係「程序不受理」裁定，未經實體審查，不得作為 {statutes[0]} 實體解釋之權威先例。"
                + (f"\n涉及條文 {statutes[0]}：「{ensure_period(st_txt)}」" if st_txt else "")
                + "\n作答時應先區辨程序要件不合與實體無理由。"
            )
            rejected = (
                f"誤定性為實體見解｜將 {cno} 當作就 {statutes[0]} 作成之實質審查裁定，"
                f"聲稱「{one_liner[:80]}」已經最高實務機關實體定調統一，可直接引為實體涵攝依據。"
            )
            _try_add({
                "id": short_hash("dpo_proc", cno),
                "prompt": f"針對裁判【{cno}】（關聯：{'、'.join(statutes[:3])}）涉及「{one_liner[:110]}」，考生於司律二試應如何定性並援引該裁判？",
                "chosen": chosen,
                "rejected": rejected,
                "error_type": "procedural_as_substantive",
                "statutes": statutes,
                "subject": subj,
                "source": "track1_dpo",
            }, one_liner, max_per_err_stat=2)

        logger.info("Synthesized DPO rows: %d | breakdown=%s | gate_drops=%s", len(rows), dict(err_counts), dict(self.dpo_gate_dropped))
        return rows

    # -----------------------------------------------------------------------
    # Dataset 3: grpo_user_feedback.jsonl (P50 Semantic Purity + 100% Leak-Free)
    # -----------------------------------------------------------------------

    def synthesize_grpo(self) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        seen_keys: Set[str] = set()
        src_counts: Counter[str] = Counter()

        def _try_add(rec: Dict[str, Any], raw_fact_for_overlap: str) -> bool:
            fact = clean_core_issue_text(rec["fact"])
            if len(fact) < 20 or has_placeholder(fact) or has_dup_title(fact):
                self.grpo_gate_dropped["bad_or_dup_fact"] += 1
                return False
            # Clean and strictly validate expected_issues
            clean_iss: List[str] = []
            for it in rec.get("expected_issues") or []:
                ci = clean_core_issue_text(it)
                if not ci or is_vague_issue_label(ci) or has_dup_title(ci):
                    self.grpo_gate_dropped["vague_or_dup_issue"] += 1
                    continue
                if ci not in clean_iss:
                    clean_iss.append(ci)
            if not clean_iss:
                return False
            rec["expected_issues"] = clean_iss
            rec["fact"] = fact
            # Contextual & grounded statute filtering
            clean_st = [s for s in (rec.get("expected_statutes") or []) if self.oracle.is_grounded(s)]
            clean_st = filter_contextual_statutes(clean_st, raw_fact_for_overlap + " " + " ".join(clean_iss), limit=5)
            if not clean_st:
                self.grpo_gate_dropped["no_contextual_statute"] += 1
                return False
            rec["expected_statutes"] = clean_st
            rec["grounded_ok"] = True
            ov = self.guard.check_overlap(raw_fact_for_overlap)
            if ov is not None or self.guard.check_overlap(fact) is not None:
                self.overlap_dropped["grpo"] += 1
                return False
            dk = norm_for_dedup(fact[:180])
            if dk in seen_keys:
                return False
            if has_dup_title(rec["prompt"]):
                self.grpo_gate_dropped["dup_prompt"] += 1
                return False
            leak_free = is_prompt_leak_free(rec["prompt"], rec["expected_issues"])
            rec["plain_language_leak_free"] = leak_free
            if not leak_free:
                self.grpo_gate_dropped["leak_detected"] += 1
                return False
            seen_keys.add(dk)
            rows.append(rec)
            src_counts[rec["source"]] += 1
            return True

        # --- Source 1: Track 3 rubric factual trigger clauses (native_llm first, ~1,400) ---
        t3_sorted = sorted(
            self.t3_rows,
            key=lambda r: (0 if r.get("source_backend") == "native_llm" else 1, r.get("rubric_id", "")),
        )
        t3_topic_cnt: Counter[str] = Counter()
        for r in t3_sorted:
            if src_counts["track3_grpo"] >= 1400:
                break
            statutes = self._safe_statutes(r.get("statute_refs") or [], "grpo", limit=6)
            if not statutes:
                continue
            topic = clean_core_issue_text(r.get("topic", ""))
            if not topic or is_vague_issue_label(topic) or t3_topic_cnt[topic] >= 30:
                continue
            subj = normalize_subject(r.get("subject", ""), statutes)
            sub_facts = [nfkc_clean(x) for x in (r.get("key_subsumption_facts") or []) if len(nfkc_clean(x)) >= 18]
            hook = nfkc_clean(r.get("issue_spotting_hook", ""))
            trigger = extract_trigger_clause(hook)
            parts: List[str] = []
            if trigger:
                parts.append(trigger)
            if sub_facts and sub_facts[0] not in (trigger or ""):
                parts.append(sub_facts[0])
            if not parts:
                continue
            raw_fact = "。".join(parts)
            clean_fact = scrub_plain_language(raw_fact, forbidden_terms=[topic])
            clean_fact = clean_core_issue_text(clean_fact)
            if len(clean_fact) < 22:
                continue
            wrong_iss = self._pick_wrong_issue(subj, [topic])
            wrong_pair = self.oracle.pick_adjacent_wrong(statutes[0], set(statutes), self.rng)
            prompt = f"以下白話案例情境涉及哪些核心法律爭點與現行適用法條？請精準指出（嚴禁捏造不存在之條文）：\n{clean_fact}"
            if _try_add({
                "id": short_hash("grpo_t3", f"{r.get('rubric_id')}"),
                "prompt": prompt,
                "fact": clean_fact,
                "subject": subj,
                "expected_issues": [topic],
                "expected_statutes": statutes,
                "rejected_issues": [wrong_iss],
                "rejected_statutes": [wrong_pair[0]] if wrong_pair else [],
                "reward_spec": {
                    "issue_hit_bonus": 1.0,
                    "statute_exact_bonus": 1.0,
                    "ungrounded_penalty": -1.5,
                    "wrong_issue_penalty": -0.5,
                },
                "source": "track3_grpo",
            }, raw_fact):
                t3_topic_cnt[topic] += 1

        # --- Source 2: Track 1 scrubbed factual scenarios with CONCRETE issue labels (~950) ---
        t1_sub_sorted = sorted(
            [r for r in self.t1_rows if nfkc_clean(r.get("stance_cluster_refined", "")) != "程序不受理"],
            key=lambda r: (0 if r.get("source_backend") == "native_llm" else 1, int(r.get("tier") or 9), -float(r.get("authority_score") or 0), r.get("jid", "")),
        )
        for r in t1_sub_sorted:
            if src_counts["track1_grpo"] >= 950:
                break
            statutes = self._safe_statutes(r.get("statute_refs") or [], "grpo", limit=6)
            if not statutes:
                continue
            raw_ol = nfkc_clean(r.get("core_issue_one_liner", ""))
            one_liner = clean_core_issue_text(raw_ol)
            if len(one_liner) < 20:
                continue
            # Resolve concrete expected_issues — NEVER fall back to "XX核心爭點：實務統一見解"!
            exp_iss: List[str] = []
            for raw_id in (r.get("issue_ids") or []):
                resolved = self.issue_id_to_title.get(str(raw_id)) or (
                    clean_core_issue_text(str(raw_id)) if not str(raw_id).startswith(("cur::", "lt::")) else ""
                )
                if resolved and not is_vague_issue_label(resolved) and not has_dup_title(resolved) and resolved not in exp_iss:
                    exp_iss.append(resolved)
            if not exp_iss:
                for st in statutes[:2]:
                    cand = self.statute_to_t5_node.get(st) or self.statute_to_issue_title.get(st) or ""
                    if cand and not is_vague_issue_label(cand) and not has_dup_title(cand) and cand not in exp_iss:
                        exp_iss.append(cand)
                        break
            if not exp_iss:
                # Skip if no concrete verified doctrinal issue title exists (zero vague labels!)
                self.grpo_gate_dropped["t1_no_concrete_issue"] += 1
                continue
            subj = normalize_subject("", statutes)
            if ("憲判" in str(r.get("case_no", "")) or "釋字" in str(r.get("case_no", ""))) and subj == "綜合":
                subj = "憲法"
            clean_fact = scrub_plain_language(one_liner, forbidden_terms=exp_iss)
            clean_fact = clean_core_issue_text(re.sub(r"(?:依|與|及|或|之|於)$", "", clean_fact).strip())
            if len(clean_fact) < 20 or has_dup_title(clean_fact):
                continue
            wrong_iss = self._pick_wrong_issue(subj, exp_iss)
            wrong_pair = self.oracle.pick_adjacent_wrong(statutes[0], set(statutes), self.rng)
            prompt = f"請辨識下列案件爭議所涉之核心法律爭點與正確法條依據（避免引用無關條文或程序裁定）：\n{clean_fact}"
            _try_add({
                "id": short_hash("grpo_t1", f"{r.get('jid')}"),
                "prompt": prompt,
                "fact": clean_fact,
                "subject": subj,
                "expected_issues": exp_iss[:3],
                "expected_statutes": statutes,
                "rejected_issues": [wrong_iss],
                "rejected_statutes": [wrong_pair[0]] if wrong_pair else [],
                "reward_spec": {
                    "issue_hit_bonus": 1.0,
                    "statute_exact_bonus": 1.0,
                    "ungrounded_penalty": -1.5,
                    "wrong_issue_penalty": -0.5,
                },
                "source": "track1_grpo",
            }, one_liner)

        # --- Source 3: Track 5 plain-language composite scenarios (~450, 0% empty defense!) ---
        t5_sorted = sorted(
            self.t5_rows,
            key=lambda r: (0 if r.get("source_backend") == "native_llm" else 1, int(r.get("rank") or 9999)),
        )
        for t5 in t5_sorted:
            if src_counts["track5_grpo"] >= 450:
                break
            skey_res = self.oracle.split_and_canonicalize(t5.get("statute_key", ""))
            if not skey_res:
                continue
            skey = skey_res[2]
            req = t5.get("requirement_tree") or {}
            prim = req.get("primary_claim_or_rule") or []
            defs = req.get("defenses_and_exceptions") or []
            xlinks = req.get("cross_code_links") or []
            if not prim:
                continue
            p_node = clean_core_issue_text(prim[0].get("node", ""))
            p_det = nfkc_clean(prim[0].get("detail", ""))
            exp_issues = [p_node] if p_node and not is_vague_issue_label(p_node) else []
            exp_st = [skey]
            scenario_parts = [p_det]
            if defs:
                d_node = clean_core_issue_text(defs[0].get("node", ""))
                d_det = nfkc_clean(defs[0].get("detail", ""))
                if d_node and not is_vague_issue_label(d_node) and d_node not in exp_issues:
                    exp_issues.append(d_node)
                exp_st.extend(defs[0].get("statute_refs") or [])
                if d_det:
                    scenario_parts.append(f"另一方面，對方亦抗辯：{d_det[:120]}")
            elif xlinks:
                t_st = self._safe_statutes([xlinks[0].get("target_statute_key") or xlinks[0].get("statute_key") or ""], "grpo", limit=1)
                if t_st:
                    exp_st.append(t_st[0])
                    rel = nfkc_clean(xlinks[0].get("relation_label") or "併生程序或跨法典爭議")
                    scenario_parts.append(f"同時案件並衍生{rel}之問題")
            exp_st = self._safe_statutes(exp_st, "grpo", limit=6)
            if not exp_st or not exp_issues:
                continue
            subj = normalize_subject(t5.get("subject", ""), exp_st)
            raw_fact = "。".join(p for p in scenario_parts if p)
            clean_fact = clean_core_issue_text(scrub_plain_language(raw_fact, forbidden_terms=exp_issues))
            if len(clean_fact) < 22:
                continue
            wrong_iss = self._pick_wrong_issue(subj, exp_issues)
            wrong_pair = self.oracle.pick_adjacent_wrong(exp_st[0], set(exp_st), self.rng)
            prompt = f"以下複合情境同時涉及主請求與抗辯／跨法典問題，請列出全部應檢討之法律爭點與核驗條文：\n{clean_fact}"
            _try_add({
                "id": short_hash("grpo_t5", skey),
                "prompt": prompt,
                "fact": clean_fact,
                "subject": subj,
                "expected_issues": exp_issues[:3],
                "expected_statutes": exp_st,
                "rejected_issues": [wrong_iss],
                "rejected_statutes": [wrong_pair[0]] if wrong_pair else [],
                "reward_spec": {
                    "issue_hit_bonus": 1.0,
                    "statute_exact_bonus": 1.0,
                    "composite_all_hit_bonus": 0.5,
                    "ungrounded_penalty": -1.5,
                    "wrong_issue_penalty": -0.5,
                },
                "source": "track5_grpo",
            }, raw_fact)

        # --- Source 4: user_note_chunks hypotheticals ONLY when mapped to concrete issue (~450) ---
        narrative_markers = ("甲", "乙", "丙", "某日", "不慎", "擅自", "購買", "簽約", "發生", "受傷", "偷", "拒絕", "主張", "請求")
        for nc in self.note_chunks:
            if src_counts["note_chunk_grpo"] >= 450:
                break
            cleaned = clean_note_fact_text(nc["chunk_text"])
            if not is_good_note_chunk(cleaned):
                continue
            if sum(1 for mk in narrative_markers if mk in cleaned) < 3:
                continue
            statutes = self._safe_statutes(nc["statutes"], "grpo", limit=6)
            if not statutes:
                continue
            subj = normalize_subject(nc["subject"], statutes)
            hyp = re.split(r"[（(][一二三123][)）]|【擬答】|【解析】|答[:：]", cleaned)[0].strip()
            hyp = hyp[:320] if len(hyp) >= 40 else cleaned[:260]
            # Must map to a real concrete issue title — NEVER "XX：XX適用爭議"!
            resolved_iss = ""
            for st in statutes[:2]:
                cand = self.statute_to_issue_title.get(st) or self.statute_to_t5_node.get(st) or ""
                if cand and not is_vague_issue_label(cand) and not has_dup_title(cand):
                    resolved_iss = cand
                    break
            if not resolved_iss:
                self.grpo_gate_dropped["note_no_concrete_issue"] += 1
                continue
            clean_fact = clean_core_issue_text(scrub_plain_language(hyp, forbidden_terms=[resolved_iss]))
            if len(clean_fact) < 28 or has_dup_title(clean_fact):
                continue
            wrong_iss = self._pick_wrong_issue(subj, [resolved_iss])
            wrong_pair = self.oracle.pick_adjacent_wrong(statutes[0], set(statutes), self.rng)
            prompt = f"請分析下列生活案例事實所涉及之法律問題，並對應台灣現行法條：\n{clean_fact}"
            _try_add({
                "id": short_hash("grpo_nc", nc["chunk_id"]),
                "prompt": prompt,
                "fact": clean_fact,
                "subject": subj,
                "expected_issues": [resolved_iss],
                "expected_statutes": statutes,
                "rejected_issues": [wrong_iss],
                "rejected_statutes": [wrong_pair[0]] if wrong_pair else [],
                "reward_spec": {
                    "issue_hit_bonus": 1.0,
                    "statute_exact_bonus": 1.0,
                    "ungrounded_penalty": -1.5,
                    "wrong_issue_penalty": -0.5,
                },
                "source": "note_chunk_grpo",
            }, hyp)

        logger.info("Synthesized GRPO rows: %d | sources=%s | gate_drops=%s", len(rows), dict(src_counts), dict(self.grpo_gate_dropped))
        return rows

    # -----------------------------------------------------------------------
    # Final Verification & Summary Report
    # -----------------------------------------------------------------------

    def verify_dataset(self, name: str, rows: List[Dict[str, Any]], stat_key: str, text_keys: List[str]) -> Dict[str, Any]:
        total = len(rows)
        statute_total = 0
        statute_ok = 0
        rows_all_grounded = 0
        placeholder_hits = 0
        eval_overlaps = 0
        eval_overlap_examples: List[str] = []
        subj_dist: Counter[str] = Counter()
        bad_statutes: List[str] = []

        for r in rows:
            subj_dist[r.get("subject", "綜合")] += 1
            sts = r.get(stat_key) or []
            row_ok = bool(sts)
            for s in sts:
                statute_total += 1
                if self.oracle.is_grounded(s):
                    statute_ok += 1
                else:
                    row_ok = False
                    if len(bad_statutes) < 10:
                        bad_statutes.append(s)
            if "wrong_statute" in r and r["wrong_statute"]:
                if not self.oracle.is_grounded(r["wrong_statute"]):
                    row_ok = False
                    if len(bad_statutes) < 10:
                        bad_statutes.append(f"wrong:{r['wrong_statute']}")
            if row_ok:
                rows_all_grounded += 1
            blob = " ".join(str(r.get(k) or "") for k in text_keys)
            if has_placeholder(blob):
                placeholder_hits += 1
            # Re-verify eval overlap strictly against raw prompt/fact/input
            ov_text = str(r.get("fact") or r.get("input") or r.get("prompt") or "")
            ov = self.guard.check_overlap(ov_text)
            if ov is not None:
                eval_overlaps += 1
                if len(eval_overlap_examples) < 5:
                    eval_overlap_examples.append(f"{r.get('id')}->{ov}")

        return {
            "dataset": name,
            "rows": total,
            "rows_all_grounded": rows_all_grounded,
            "grounded_pct": round(100.0 * rows_all_grounded / max(1, total), 2),
            "statute_refs_total": statute_total,
            "statute_refs_grounded": statute_ok,
            "bad_statutes_sample": bad_statutes,
            "placeholder_hits": placeholder_hits,
            "train_gold_overlap": eval_overlaps,
            "eval_overlap_examples": eval_overlap_examples,
            "subject_distribution": dict(subj_dist.most_common()),
        }

    def run(self) -> Dict[str, Any]:
        t0 = time.time()
        self.load_inputs()

        sft_rows = self.synthesize_sft()
        dpo_rows = self.synthesize_dpo()
        grpo_rows = self.synthesize_grpo()

        # Verify strictly BEFORE persisting
        sft_v = self.verify_dataset("law_exam_verified_sft", sft_rows, "statutes", ["instruction", "input", "output"])
        dpo_v = self.verify_dataset("dpo_preference_pairs", dpo_rows, "statutes", ["prompt", "chosen", "rejected"])
        grpo_v = self.verify_dataset("grpo_user_feedback", grpo_rows, "expected_statutes", ["prompt", "fact"])

        # Add extra breakdown & P50 diversity/purity metrics
        sft_v["source_distribution"] = dict(Counter(r["source_type"] for r in sft_rows).most_common())
        sft_v["unique_statutes"] = len({s for r in sft_rows for s in (r.get("statutes") or [])})

        dpo_err_dist = Counter(r["error_type"] for r in dpo_rows)
        dpo_cp = Counter(r["chosen"][:40] for r in dpo_rows)
        dpo_rp = Counter(r["rejected"][:40] for r in dpo_rows)
        dpo_ps = Counter(r["statutes"][0] for r in dpo_rows if r.get("statutes"))
        dpo_proc_cnt = dpo_err_dist.get("procedural_as_substantive", 0)
        dpo_v["error_type_distribution"] = dict(dpo_err_dist.most_common())
        dpo_v["source_distribution"] = dict(Counter(r["source"] for r in dpo_rows).most_common())
        dpo_v["unique_statutes"] = len({s for r in dpo_rows for s in (r.get("statutes") or [])})
        dpo_v["max_primary_statute_count"] = max(dpo_ps.values(), default=0)
        dpo_v["top_primary_statute"] = dpo_ps.most_common(3)
        dpo_v["max_chosen_prefix40_repeat"] = max(dpo_cp.values(), default=0)
        dpo_v["max_rejected_prefix40_repeat"] = max(dpo_rp.values(), default=0)
        dpo_v["procedural_count"] = dpo_proc_cnt
        dpo_v["procedural_pct"] = round(100.0 * dpo_proc_cnt / max(1, len(dpo_rows)), 2)

        grpo_v["source_distribution"] = dict(Counter(r["source"] for r in grpo_rows).most_common())
        grpo_v["plain_language_leak_free_count"] = sum(1 for r in grpo_rows if r.get("plain_language_leak_free"))
        grpo_v["plain_language_leak_free_pct"] = round(
            100.0 * grpo_v["plain_language_leak_free_count"] / max(1, len(grpo_rows)), 2
        )
        grpo_v["unique_statutes"] = len({s for r in grpo_rows for s in (r.get("expected_statutes") or [])})
        grpo_v["unique_issues"] = len({i for r in grpo_rows for i in (r.get("expected_issues") or [])})
        grpo_v["grpo_vague_label_count"] = sum(
            1 for r in grpo_rows for i in (r.get("expected_issues") or []) if is_vague_issue_label(i)
        )
        grpo_v["grpo_dup_title_count"] = sum(
            1 for r in grpo_rows
            if has_dup_title(r.get("fact", "")) or has_dup_title(r.get("prompt", ""))
            or any(has_dup_title(i) for i in (r.get("expected_issues") or []))
        )

        # Atomic writes ONLY inside out_dir
        self.out_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_jsonl(self.out_dir / "law_exam_verified_sft.jsonl", sft_rows)
        atomic_write_jsonl(self.out_dir / "dpo_preference_pairs.jsonl", dpo_rows)
        atomic_write_jsonl(self.out_dir / "grpo_user_feedback.jsonl", grpo_rows)

        # Explicit check for 涉外民事法律適用法 handling
        intl_test_ok = self.oracle.is_grounded("涉外民事法律適用法第1條")

        # Diverse 2 samples per dataset
        sft_samples = [
            next(r for r in sft_rows if r["source_type"] == "track3_rubric_irac"),
            next(r for r in sft_rows if r["source_type"] == "track5_systree_walkthrough"),
        ] if sft_rows else []
        dpo_samples = [
            next(r for r in dpo_rows if r["error_type"] == "wrong_adjacent_article"),
            next(r for r in dpo_rows if r["error_type"] == "dropped_minority_view"),
        ] if dpo_rows else []
        grpo_samples = [
            next(r for r in grpo_rows if r["source"] == "track3_grpo"),
            next(r for r in grpo_rows if r["source"] == "track5_grpo"),
        ] if grpo_rows else []

        all_unique_statutes = (
            {s for r in sft_rows for s in (r.get("statutes") or [])}
            | {s for r in dpo_rows for s in (r.get("statutes") or [])}
            | {s for r in grpo_rows for s in (r.get("expected_statutes") or [])}
        )
        p50_gates = {
            "dpo_max_primary_statute_le_8": dpo_v["max_primary_statute_count"] <= 8,
            "dpo_max_chosen_prefix40_le_3": dpo_v["max_chosen_prefix40_repeat"] <= 3,
            "dpo_max_rejected_prefix40_le_3": dpo_v["max_rejected_prefix40_repeat"] <= 3,
            "dpo_procedural_pct_le_5": dpo_v["procedural_pct"] <= 5.0,
            "grpo_vague_label_eq_0": grpo_v["grpo_vague_label_count"] == 0,
            "grpo_dup_title_eq_0": grpo_v["grpo_dup_title_count"] == 0,
            "all_grounded_100": (sft_v["grounded_pct"] == 100.0 and dpo_v["grounded_pct"] == 100.0 and grpo_v["grounded_pct"] == 100.0),
            "all_overlap_0": (sft_v["train_gold_overlap"] == 0 and dpo_v["train_gold_overlap"] == 0 and grpo_v["train_gold_overlap"] == 0),
        }

        summary: Dict[str, Any] = {
            "track": "P50 Track 4 — Zero-Hallucination SFT / DPO / GRPO Synthesizer",
            "elapsed_sec": round(time.time() - t0, 2),
            "output_dir": str(self.out_dir),
            "total_examples": len(sft_rows) + len(dpo_rows) + len(grpo_rows),
            "unique_statutes_total": len(all_unique_statutes),
            "p50_gates_passed": p50_gates,
            "all_p50_gates_pass": all(p50_gates.values()),
            "eval_exclusion_sets": self.guard.eval_counts,
            "overlap_dropped_during_synthesis": dict(self.overlap_dropped),
            "invalid_statute_dropped_during_synthesis": dict(self.invalid_statute_dropped),
            "dpo_gate_dropped_during_synthesis": dict(self.dpo_gate_dropped),
            "grpo_gate_dropped_during_synthesis": dict(self.grpo_gate_dropped),
            "chlaw_oracle_stats": {
                "official_laws": len(self.oracle.official_laws),
                "articles_with_text": len(self.oracle.article_text),
                "intl_private_law_check_passed": intl_test_ok,
            },
            "datasets": {
                "law_exam_verified_sft": sft_v,
                "dpo_preference_pairs": dpo_v,
                "grpo_user_feedback": grpo_v,
            },
            "samples": {
                "sft": sft_samples,
                "dpo": dpo_samples,
                "grpo": grpo_samples,
            },
        }
        atomic_write_json(self.out_dir / "summary.json", summary)
        logger.info("Done in %.1fs | total=%d (SFT=%d, DPO=%d, GRPO=%d)",
                    summary["elapsed_sec"], summary["total_examples"], len(sft_rows), len(dpo_rows), len(grpo_rows))
        return summary


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description="Synthesize Track 4 verified SFT/DPO/GRPO datasets.")
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    ap.add_argument("--track1", type=Path, default=DEFAULT_TRACK1)
    ap.add_argument("--track3", type=Path, default=DEFAULT_TRACK3)
    ap.add_argument("--track5", type=Path, default=DEFAULT_TRACK5)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--gold-jsonl", type=Path, default=DEFAULT_GOLD_JSONL)
    ap.add_argument("--seed", type=int, default=20270101)
    args = ap.parse_args()

    synth = Track4DatasetSynthesizer(
        out_dir=args.out_dir,
        track1_path=args.track1,
        track3_path=args.track3,
        track5_path=args.track5,
        db_path=args.db,
        gold_jsonl=args.gold_jsonl,
        seed=args.seed,
    )
    summary = synth.run()
    print(json.dumps({
        "total_examples": summary["total_examples"],
        "unique_statutes_total": summary["unique_statutes_total"],
        "all_p50_gates_pass": summary["all_p50_gates_pass"],
        "p50_gates_passed": summary["p50_gates_passed"],
        "sft": {k: summary["datasets"]["law_exam_verified_sft"][k] for k in ("rows", "unique_statutes", "grounded_pct", "train_gold_overlap", "placeholder_hits", "statute_refs_total")},
        "dpo": {k: summary["datasets"]["dpo_preference_pairs"][k] for k in ("rows", "unique_statutes", "grounded_pct", "train_gold_overlap", "placeholder_hits", "max_primary_statute_count", "max_chosen_prefix40_repeat", "max_rejected_prefix40_repeat", "procedural_count", "procedural_pct", "error_type_distribution")},
        "grpo": {k: summary["datasets"]["grpo_user_feedback"][k] for k in ("rows", "unique_statutes", "unique_issues", "grounded_pct", "train_gold_overlap", "placeholder_hits", "plain_language_leak_free_pct", "grpo_vague_label_count", "grpo_dup_title_count")},
        "overlap_dropped": summary["overlap_dropped_during_synthesis"],
        "invalid_statute_dropped": summary["invalid_statute_dropped_during_synthesis"],
        "dpo_gate_dropped": summary["dpo_gate_dropped_during_synthesis"],
        "grpo_gate_dropped": summary["grpo_gate_dropped_during_synthesis"],
        "intl_private_law_ok": summary["chlaw_oracle_stats"]["intl_private_law_check_passed"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
