# -*- coding: utf-8 -*-
"""
engines/llm_judgment_refiner.py
===============================
LawExamData P49 Track 1：高權威裁判 3-Tier 自適應 LLM 精煉引擎。

優先佇列（可斷點續跑）：
- Tier 1（最高權威）:
  1. 全部 `constitutional_cases_index`（839 筆：釋字 + 憲判字）
  2. 全部大法庭裁定與決議（台上大／台抗大／台非大／大字／聯席會議決議）
  3. 全部官方 `reference_judgments`（3,071 筆具參考價值與權威庫裁判）
  （以 `norm_key` 去重合併，並保留最高權威層級與最完整主文/理由文字）
- Tier 2（高權威實務）:
  `judgment_issue_labels` 中尚未涵蓋於 Tier 1 且 `authority_score >= 80` 之最高法院／最高行政法院裁判。

嚴格安全規範：
- 來源 DB 一律以唯讀 `file:...?mode=ro` 開啟（位於 DriveFS 且 <=160MB 者自動鏡像至 `%TEMP%` SSD）。
- 絕不修改三大母庫，亦不直接寫入 `statute_issue_index.db` / `legal_kg.db`。
- 所有輸出僅寫入 `data/llm_enrichment/track1_judgments/`。
- `statute_refs` 強制 100% 通過 `engines.statute_registry`（+ `six_codes_engine` 驗證）；
  `憲裁字` / `本件不受理` 嚴格歸類為 `程序不受理`，絕不誤標 `違憲` / `限期失效`。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from config import DATA_DIR
from engines.llm_backend import (
    BackendInfo,
    atomic_write_json,
    atomic_write_jsonl,
    clean_legal_text,
    detect_available_backend,
    export_batch_for_native_llm,
    extract_json_payload,
    load_checkpoint,
    load_jsonl,
    load_native_llm_results,
    normalize_roc_or_iso_date,
    run_concurrent_batch,
    save_checkpoint,
    verify_and_ground_statutes,
    verify_statute_list_all_grounded,
)
from engines.storage_manager import open_sqlite_ro

logger = logging.getLogger(__name__)

# ==============================================================================
# 常數與輸出 Schema 驗證
# ==============================================================================
DEFAULT_OUTPUT_DIR = Path(DATA_DIR) / "llm_enrichment" / "track1_judgments"
DEFAULT_DB_PATH = Path(DATA_DIR) / "statute_issue_index.db"

ALLOWED_STANCE_CLUSTERS: Tuple[str, ...] = (
    "肯定說",
    "否定說",
    "折衷說",
    "區分說",
    "合憲",
    "違憲",
    "限期失效",
    "實務統一見解",
    "程序不受理",
)
_ALLOWED_STANCE_SET = set(ALLOWED_STANCE_CLUSTERS)

_FORBIDDEN_PLACEHOLDERS = (
    "待補充",
    "尚未精煉",
    "TODO",
    "TBD",
    "N/A",
    "placeholder",
    "mock_",
    "dummy_",
    "【案件爭執主題】",
    "【爭點主題】",
    "本案核心在於事實涵攝、法律效果判定及實務見解適用。",
)

_PROC_DISMISS_CASE_RE = re.compile(r"(?:憲裁|憲暫裁|審裁)")
_PROC_DISMISS_HEAD_RE = re.compile(
    r"(?:本件(?:聲請|關於.{0,40})?不受理|聲請不受理|均不受理|程序不合|應不受理|暫時處分之聲請駁回|顯無理由|逾期聲請|不合法.*駁回)"
)
_GRAND_CHAMBER_RE = re.compile(
    r"(?:大法庭|台上大|台抗大|台非大|年度大字第|年大字第|聯席會議|庭會議決議|決議)"
)
_SUPERSEDED_OR_OPPOSING_RE = re.compile(
    r"([^。\n]{0,30}(?:變更|不再援用|不再適用|推翻|取代|不同見解|另有見解|惟學說|少數見解|相反見解|否定說|肯定說|折衷說|先前見解|本院先前|原審見解|原判決見解)[^。\n]{2,110})"
)
_LEADING_HEADER_RE = re.compile(
    r"^(?:最高法院|最高行政法院|憲法法庭|司法院大法官|臺灣[^\s]{1,12}法院|智慧財產及商業法院)\s*"
    r"(?:民事|刑事|行政|家事)?\s*(?:大法庭)?\s*(?:判決|裁定|解釋)?\s*"
    r"(?:\d{2,3}\s*年度?[^\s]{1,14}字\s*第\s*\d+\s*號\s*)?"
)
_DISPOSITION_NOISE_RE = re.compile(
    r"(?:原判決(?:及第一審判決)?(?:關於.{0,120})?(?:廢棄|駁回|發回)|"
    r"訴願決定(?:及原處分)?(?:關於.{0,80})?撤銷|"
    r"第二審訴訟費用.{0,60}負擔|第三審訴訟費用.{0,60}負擔|訴訟費用.{0,50}負擔|"
    r"上訴(?:及附帶上訴)?(?:均)?駁回|抗告(?:均)?駁回|聲請(?:均)?駁回)"
)
_LEGAL_TEST_MARKER_RE = re.compile(
    r"(?:係指|所謂|要件|須|應先|應審酌|應考量|判斷標準|審查標準|舉凡|不包括|包括|"
    r"以.{1,15}為限|除.{1,25}外|比例原則|信賴保護|明確性原則|正當法律程序|"
    r"類推適用|目的性限縮|舉證責任|因果關係|構成要件|違法性|有責性|相當性|"
    r"惟查|次按|按|又|復按|然|惟若|倘若|如其)"
)
_NUMBERED_CLAUSE_RE = re.compile(r"(?:^|\n|\s)(?:[一二三四五六七八九十]+、|（[一二三四五六七八九十\d]+）|\([一二三四五六七八九十\d]+\)|[1-9]\.)\s*")
_OLD_BOILERPLATE_PREFIX_RE = re.compile(
    r"(?:【(?:案件)?爭執主題】：[^\n。]*。?\s*(?:涉及主管機關法定構成要件、權利義務歸屬與法條涵攝折衝。?)?\s*"
    r"|【爭點主題】：[^\n。]*。?\s*(?:本案核心在於事實涵攝、法律效果判定及實務見解適用。?)?\s*)+"
)
_NEGATED_UNCONST_RE = re.compile(r"(?:未|尚無|並無|非屬|難謂|不生|非謂|尚難謂|尚非|並不|無違)(?:牴觸憲法|違憲|不符憲法|侵害)")


def _canon_const_key(case_no: str) -> str:
    s = str(case_no or "").strip()
    m = re.search(r"釋字\s*第?\s*(\d+)\s*號", s)
    if m:
        return f"釋字:{m.group(1)}"
    m = re.search(r"(\d{2,3})\s*年(?:度)?\s*(憲判|憲裁|憲暫裁|審裁)\s*字?\s*第?\s*(\d+)\s*號", s)
    if m:
        return f"{m.group(1)}:{m.group(2)}:{m.group(3)}"
    return ""


def _infer_court_from_case_no(case_no: str, court: str = "") -> str:
    c = str(court or "").strip()
    if c:
        return c
    cn = str(case_no or "").strip()
    if "釋字" in cn:
        return "司法院大法官"
    if any(k in cn for k in ("憲判", "憲裁", "憲暫裁")):
        return "憲法法庭"
    if any(k in cn for k in ("判字", "裁字", "大字")) and "最高行政" in cn:
        return "最高行政法院"
    if any(k in cn for k in ("台上", "台抗", "台非", "渝上", "上字")):
        return "最高法院"
    if "高行" in cn:
        return "高等行政法院"
    if "高院" in cn or "上易" in cn or "上訴" in cn:
        return "高等法院"
    return "實務法院"


def _is_procedural_dismissal(case_no: str, holding: str, text: str = "") -> bool:
    cn = str(case_no or "")
    h_compact = re.sub(r"\s+", "", str(holding or ""))[:200]
    t_compact = re.sub(r"\s+", "", str(text or ""))[:260]
    if _PROC_DISMISS_CASE_RE.search(cn):
        if _PROC_DISMISS_HEAD_RE.search(h_compact) or _PROC_DISMISS_HEAD_RE.search(t_compact):
            return True
        # 憲裁字絕大多數為程序不受理裁定；僅在明確出現實質暫時處分法理時另議
        if not any(k in f"{holding} {text[:800]}" for k in ("暫時處分准予", "應暫時停止適用", "急迫必要性之法理")):
            return True
    if "憲判" not in cn and "釋字" not in cn and _PROC_DISMISS_HEAD_RE.search(h_compact):
        return True
    if h_compact in ("本件不受理。", "本件不受理", "聲請不受理。", "聲請不受理"):
        return True
    return False


def _is_constitutional_merits_case(case_no: str, court: str, is_proc_dismiss: bool) -> bool:
    if is_proc_dismiss:
        return False
    blob = f"{court} {case_no}"
    if _PROC_DISMISS_CASE_RE.search(blob):
        return False
    return any(k in blob for k in ("釋字", "憲判", "大法官解釋"))


def _is_grand_chamber_or_resolution(case_no: str, court: str, source_name: str = "") -> bool:
    blob = f"{source_name} {court} {case_no}"
    return bool(_GRAND_CHAMBER_RE.search(blob))


# ==============================================================================
# Step 1: 唯讀讀取並組裝優先佇列（Tier 1 + Tier 2）
# ==============================================================================
def load_target_queue(
    db_path: Optional[Path] = None,
    *,
    include_tier2: bool = True,
    max_tier1: Optional[int] = None,
    max_tier2: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    從唯讀快照載入並合併去重全部待精煉目標裁判：
    - Tier 1: `constitutional_cases_index` (839) + 全部大法庭裁定/決議 + 全部 `reference_judgments` (3,071)
    - Tier 2: `judgment_issue_labels` 中尚未涵蓋且 `authority_score >= 80` 之最高法院/最高行政法院裁判
    """
    target_db = Path(db_path) if db_path else DEFAULT_DB_PATH
    if not target_db.exists():
        raise FileNotFoundError(f"Database not found: {target_db}")

    conn = open_sqlite_ro(target_db, timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        # 1) 載入 constitutional_cases_index（839 筆）以補齊 title / issue / outcome / reasoning
        cc_by_ckey: Dict[str, Dict[str, Any]] = {}
        cc_rows = conn.execute(
            """
            SELECT case_no, kind, title, issue, holding, reasoning, outcome, statutes_json, ruling_date, data_url
            FROM constitutional_cases_index
            """
        ).fetchall()
        for r in cc_rows:
            d = dict(r)
            ckey = _canon_const_key(d.get("case_no") or "")
            if ckey:
                cc_by_ckey[ckey] = d

        # 2) 載入 reference_judgments（3,071 筆）為主體，並補齊 constitutional_cases_index 欄位
        by_norm_key: Dict[str, Dict[str, Any]] = {}
        matched_cc_keys: Set[str] = set()

        ref_rows = conn.execute(
            """
            SELECT ref_id, norm_key, court, case_no, case_date, title, official_holding,
                   related_statutes, full_text_excerpt, source_name, source_url,
                   authority_tier, is_reference_worthy, matched_jid
            FROM reference_judgments
            ORDER BY authority_tier DESC, case_date DESC, ref_id ASC
            """
        ).fetchall()

        for r in ref_rows:
            d = dict(r)
            nk = str(d.get("norm_key") or d.get("ref_id") or "").strip()
            case_no = str(d.get("case_no") or "").strip()
            if not nk or not case_no:
                continue
            court = _infer_court_from_case_no(case_no, d.get("court") or "")
            holding = clean_legal_text(d.get("official_holding") or "")
            excerpt = clean_legal_text(d.get("full_text_excerpt") or "")
            title = clean_legal_text(d.get("title") or "")
            source_name = str(d.get("source_name") or "reference_judgments").strip()
            raw_stats = _safe_json_list(d.get("related_statutes"))
            outcome = ""
            cc_issue = ""
            cc_reasoning = ""
            raw_date = str(d.get("case_date") or "").strip()

            ckey = _canon_const_key(case_no)
            if ckey and ckey in cc_by_ckey:
                matched_cc_keys.add(ckey)
                cc = cc_by_ckey[ckey]
                if not title and cc.get("title"):
                    title = clean_legal_text(cc["title"])
                if cc.get("holding") and len(str(cc["holding"])) > len(holding):
                    holding = clean_legal_text(cc["holding"])
                if cc.get("reasoning"):
                    cc_reasoning = clean_legal_text(cc["reasoning"])
                if cc.get("issue"):
                    cc_issue = clean_legal_text(cc["issue"])
                if cc.get("outcome"):
                    outcome = str(cc["outcome"]).strip()
                raw_stats.extend(_safe_json_list(cc.get("statutes_json")))
                if cc.get("ruling_date") and (not raw_date or raw_date.startswith("1937-")):
                    raw_date = str(cc["ruling_date"]).strip()

            is_proc = _is_procedural_dismissal(case_no, holding, excerpt)
            auth = float(d.get("authority_tier") or 90.0)
            if is_proc:
                auth = 30.0
            elif _is_constitutional_merits_case(case_no, court, is_proc):
                auth = 100.0
            elif _is_grand_chamber_or_resolution(case_no, court, source_name):
                auth = max(auth, 95.0)

            jid = str(d.get("matched_jid") or "").strip() or nk
            case_date = normalize_roc_or_iso_date(raw_date, case_no)
            by_norm_key[nk] = {
                "jid": jid,
                "norm_key": nk,
                "case_no": case_no,
                "court": court,
                "case_date": case_date,
                "raw_date": raw_date,
                "tier": 1,
                "authority_score": auth,
                "title": title,
                "cc_issue": cc_issue,
                "holding": holding,
                "excerpt": excerpt,
                "reasoning": cc_reasoning,
                "outcome": outcome,
                "raw_statutes": raw_stats,
                "source_name": source_name,
                "source_url": str(d.get("source_url") or ""),
                "issue_ids": [],
                "is_procedural_dismissal": is_proc,
            }

        # 3) 補入任何未重疊於 reference_judgments 的 constitutional_cases_index 列（保險機制）
        for ckey, cc in cc_by_ckey.items():
            if ckey in matched_cc_keys:
                continue
            case_no = str(cc.get("case_no") or "").strip()
            nk = f"CONST:{ckey}"
            holding = clean_legal_text(cc.get("holding") or "")
            reasoning = clean_legal_text(cc.get("reasoning") or "")
            is_proc = _is_procedural_dismissal(case_no, holding, reasoning)
            by_norm_key[nk] = {
                "jid": nk,
                "norm_key": nk,
                "case_no": case_no,
                "court": _infer_court_from_case_no(case_no),
                "case_date": normalize_roc_or_iso_date(cc.get("ruling_date") or "", case_no),
                "raw_date": str(cc.get("ruling_date") or ""),
                "tier": 1,
                "authority_score": 30.0 if is_proc else 100.0,
                "title": clean_legal_text(cc.get("title") or ""),
                "cc_issue": clean_legal_text(cc.get("issue") or ""),
                "holding": holding,
                "excerpt": reasoning[:2000],
                "reasoning": reasoning,
                "outcome": str(cc.get("outcome") or "").strip(),
                "raw_statutes": _safe_json_list(cc.get("statutes_json")),
                "source_name": "constitutional_cases_index",
                "source_url": str(cc.get("data_url") or ""),
                "issue_ids": [],
                "is_procedural_dismissal": is_proc,
            }

        # 4) 從 judgment_issue_labels 補齊 issue_ids，並蒐集 Tier 2（auth >= 80 且非 Tier 1）
        jil_rows = conn.execute(
            """
            SELECT jid, norm_key, case_id, court, case_date, canonical_statute, issue_id,
                   authority_score, is_reference_worthy, stance_cluster, holding_quote,
                   short_title, superseded_ref, subject, source_db
            FROM judgment_issue_labels
            WHERE authority_score >= 80 OR norm_key IN (SELECT norm_key FROM reference_judgments)
            ORDER BY authority_score DESC, is_reference_worthy DESC, final_rank_score DESC
            """
        ).fetchall()

        tier2_by_nk: Dict[str, Dict[str, Any]] = {}
        for r in jil_rows:
            d = dict(r)
            nk = str(d.get("norm_key") or "").strip()
            if not nk:
                continue
            st = str(d.get("canonical_statute") or "").strip()
            iid = str(d.get("issue_id") or "").strip()
            if nk in by_norm_key:
                rec = by_norm_key[nk]
                if st and st not in rec["raw_statutes"]:
                    rec["raw_statutes"].append(st)
                if iid and iid not in rec["issue_ids"]:
                    rec["issue_ids"].append(iid)
                if d.get("superseded_ref") and not rec.get("superseded_ref"):
                    rec["superseded_ref"] = str(d["superseded_ref"]).strip()
                if not rec.get("holding") and d.get("holding_quote"):
                    rec["holding"] = clean_legal_text(d["holding_quote"])
                continue

            if not include_tier2:
                continue
            auth = float(d.get("authority_score") or 80.0)
            if auth < 80.0:
                continue
            case_no = str(d.get("case_id") or nk).strip()
            court = _infer_court_from_case_no(case_no, d.get("court") or "")
            hq = clean_legal_text(d.get("holding_quote") or "")
            is_proc = _is_procedural_dismissal(case_no, hq, "")
            is_gc = _is_grand_chamber_or_resolution(case_no, court, "")
            if nk not in tier2_by_nk:
                tier2_by_nk[nk] = {
                    "jid": str(d.get("jid") or "").strip() or nk,
                    "norm_key": nk,
                    "case_no": case_no,
                    "court": court,
                    "case_date": normalize_roc_or_iso_date(d.get("case_date") or "", case_no),
                    "raw_date": str(d.get("case_date") or ""),
                    "tier": 1 if (is_gc or auth >= 95.0) else 2,
                    "authority_score": 30.0 if is_proc else (max(auth, 95.0) if is_gc else auth),
                    "title": clean_legal_text(str(d.get("short_title") or "").strip("（）()")),
                    "cc_issue": "",
                    "holding": hq,
                    "excerpt": hq,
                    "reasoning": "",
                    "outcome": "",
                    "raw_statutes": [st] if st else [],
                    "source_name": str(d.get("source_db") or "judgment_issue_labels"),
                    "source_url": "",
                    "issue_ids": [iid] if iid else [],
                    "superseded_ref": str(d.get("superseded_ref") or "").strip(),
                    "is_procedural_dismissal": is_proc,
                    "label_stance_hint": str(d.get("stance_cluster") or ""),
                    "subject": str(d.get("subject") or ""),
                }
            else:
                existing = tier2_by_nk[nk]
                if st and st not in existing["raw_statutes"]:
                    existing["raw_statutes"].append(st)
                if iid and iid not in existing["issue_ids"]:
                    existing["issue_ids"].append(iid)
                if len(hq) > len(existing["holding"]):
                    existing["holding"] = hq
                    existing["excerpt"] = hq
                if d.get("superseded_ref") and not existing.get("superseded_ref"):
                    existing["superseded_ref"] = str(d["superseded_ref"]).strip()

        # 組裝最終排序佇列：憲判(100) -> 釋字(100) -> 大法庭/決議(95) -> 具參考價值(90) -> 最高(80) -> 憲裁程序(30)
        tier1_list = list(by_norm_key.values())
        for item in list(tier2_by_nk.values()):
            if item["tier"] == 1:
                tier1_list.append(item)
                del tier2_by_nk[item["norm_key"]]
        tier2_list = list(tier2_by_nk.values())

        def _sort_key(x: Dict[str, Any]) -> Tuple[int, float, int, str]:
            is_const_merit = 1 if _is_constitutional_merits_case(x["case_no"], x["court"], x["is_procedural_dismissal"]) else 0
            return (
                int(x["tier"]),
                -float(x["authority_score"]),
                -is_const_merit,
                str(x.get("case_date") or ""),
            )

        tier1_list.sort(key=_sort_key)
        tier2_list.sort(key=lambda x: (-float(x["authority_score"]), str(x.get("case_date") or ""), x["norm_key"]))
        # Tier 1 內部把最新憲判/大法庭排在前面便於優先批次
        tier1_list.sort(
            key=lambda x: (
                0 if "憲判" in x["case_no"] and not x["is_procedural_dismissal"] else (
                    1 if _is_grand_chamber_or_resolution(x["case_no"], x["court"], x["source_name"]) and not x["is_procedural_dismissal"] else (
                        2 if "釋字" in x["case_no"] else (
                            3 if not x["is_procedural_dismissal"] else 4
                        )
                    )
                ),
                -float(x["authority_score"]),
                -int(_extract_roc_year(x["case_no"])),
                x["norm_key"],
            )
        )

        if max_tier1 is not None:
            tier1_list = tier1_list[:max_tier1]
        if max_tier2 is not None:
            tier2_list = tier2_list[:max_tier2]
        return tier1_list + tier2_list
    finally:
        conn.close()


def _extract_roc_year(case_no: str) -> int:
    m = re.search(r"釋字\s*第?\s*(\d+)\s*號", str(case_no or ""))
    if m:
        return int(m.group(1))
    m = re.search(r"(?<!\d)(\d{2,3})\s*年", str(case_no or ""))
    return int(m.group(1)) if m else 0


def _safe_json_list(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    s = str(raw or "").strip()
    if not s or s == "[]":
        return []
    try:
        val = json.loads(s)
        if isinstance(val, list):
            return [str(x).strip() for x in val if str(x).strip()]
    except Exception:
        pass
    return []


# ==============================================================================
# Step 2: 確定性 Grounded NLP 精煉器（Tier 3，零幻覺）
# ==============================================================================
def _clean_source_body(text: str) -> str:
    s = clean_legal_text(text)
    s = _OLD_BOILERPLATE_PREFIX_RE.sub("", s).strip()
    s = _LEADING_HEADER_RE.sub("", s).strip()
    s = s.replace("\r", " ")
    return s


def _classify_stance_grounded(item: Dict[str, Any], primary_text: str) -> str:
    case_no = item["case_no"]
    court = item["court"]
    outcome = str(item.get("outcome") or "").strip()
    is_proc = bool(item.get("is_procedural_dismissal")) or _is_procedural_dismissal(case_no, item.get("holding") or "", primary_text)
    if is_proc:
        return "程序不受理"

    is_const_merits = _is_constitutional_merits_case(case_no, court, is_proc)
    compact = re.sub(r"\s+", "", primary_text)
    head = compact[:1200]

    if is_const_merits:
        # 優先尊重真實 outcome（僅限憲判/釋字）
        if "限期失效" in outcome or "定期失效" in outcome:
            return "限期失效"
        if "合憲" in outcome and "違憲" not in outcome:
            return "合憲"
        if "違憲" in outcome:
            if any(k in head for k in ("至遲於", "屆滿", "一年內", "二年內", "1年內", "2年內", "屆滿時失其效力", "定期失效", "限期檢討修正", "限期修正")):
                return "限期失效"
            return "違憲"

        # 由真實主文判斷
        if any(k in head for k in ("至遲於本判決", "至遲於本解釋", "屆滿時失其效力", "屆滿之日起失其效力", "於本解釋公布之日起滿", "自本判決公告之日起至遲", "失其效力，惟", "屆滿2年", "屆滿1年", "屆滿二年", "屆滿一年", "定期失效", "應於二年內", "應於一年內", "2年內修法", "1年內修法")):
            return "限期失效"
        has_real_unconst = False
        for kw in ("牴觸憲法", "與憲法.*不符", "違憲", "應即失效", "立即失效", "應予廢棄", "不符憲法", "有違憲法", "侵害.*權"):
            for m in re.finditer(kw, head):
                ctx = head[max(0, m.start() - 10) : m.start()]
                if not _NEGATED_UNCONST_RE.search(ctx + m.group(0)):
                    if kw == "侵害.*權" and "不構成" in ctx:
                        continue
                    has_real_unconst = True
                    break
            if has_real_unconst:
                break
        if has_real_unconst and "均屬合憲" not in head:
            return "違憲"
        if any(k in head for k in ("與憲法尚無牴觸", "尚未牴觸憲法", "尚無違憲", "並未牴觸憲法", "均屬合憲", "核屬合憲", "尚難謂牴觸", "不生牴觸", "未違憲", "與憲法.*無違")):
            return "合憲"
        if re.search(r"與憲法[^。；]{0,20}(?:無違|尚無牴觸|並無牴觸|未違|尚無不符)", head):
            return "合憲"
        if "區分" in head or ("限於" in head and "不在此限" in head):
            return "區分說"
        return "實務統一見解"

    # 非憲法實質判決：剝離程序駁回結論後再判斷
    stripped = _DISPOSITION_NOISE_RE.sub(" ", compact)
    core = stripped[:900]
    if _is_grand_chamber_or_resolution(case_no, court, item.get("source_name") or ""):
        # 大法庭裁定本身具統一見解效力；僅在文義明顯呈現肯定/否定/折衷/區分時細分
        if any(k in core for k in ("採否定說", "否定見解")):
            return "否定說"
        if any(k in core for k in ("採肯定說", "肯定見解")):
            return "肯定說"
        if any(k in core for k in ("折衷說", "視個案", "利益衡量")):
            return "折衷說"
        if any(k in core for k in ("應區分", "區分情形", "視其性質區分")):
            return "區分說"
        return "實務統一見解"

    if any(k in core for k in ("應區分", "區分情形", "視其是否", "視情形分別", "分別情形", "區別以觀")):
        return "區分說"
    if any(k in core for k in ("折衷", "視個案", "利益衡量", "權衡", "原則上.*例外", "惟於例外", "例外情形")):
        return "折衷說"
    if re.search(r"(?:原則上[^。；]{0,25}惟|例外得|例外應|例外不)", core):
        return "折衷說"
    neg_hits = len(re.findall(r"(?:否定說|不得請求|不得提起|不成立|不具證據能力|應予排除|不負賠償|不構成|應屬無效|無效之|非屬|不適用|不得主張|不得援用|無權請求)", core))
    pos_hits = len(re.findall(r"(?:肯定說|得請求|得提起|應負.*責任|具證據能力|應予准許|構成.*罪|仍屬有效|自得依|有適用|得主張|應認成立|應予認定|具有.*效力)", core))
    if neg_hits > pos_hits and neg_hits >= 1:
        return "否定說"
    if pos_hits > neg_hits and pos_hits >= 1:
        return "肯定說"
    return "實務統一見解"


def _extract_core_issue_one_liner(item: Dict[str, Any], primary_text: str, statute_refs: List[str]) -> str:
    title = clean_legal_text(item.get("title") or "").strip("「」『』（）() ")
    cc_issue = clean_legal_text(item.get("cc_issue") or "")
    case_no = item["case_no"]
    if item.get("is_procedural_dismissal"):
        # 針對憲裁字，精準抽出聲請標的或程序不受理理由
        target = _extract_clean_sentence(primary_text, max_len=95)
        if target and "本件不受理" not in target:
            return f"程序不受理裁定：{target}"
        m_law = re.search(r"所適用之([^，。；]{4,40})", primary_text)
        if m_law:
            return f"聲請審查{m_law.group(1).strip()}等規定，惟因程序不合或未具體敘明違憲理由而裁定不受理。"
        return f"{case_no}屬程序不受理裁定，聲請核與憲法訴訟法受理要件不符。"

    if title and 4 <= len(title) <= 60 and not _FORBIDDEN_PLACEHOLDERS_IN(title):
        # 剝離殘留之未閉合括號與重複案號抬頭
        title = re.sub(r"^(?:最高法院|最高行政法院|憲法法庭|司法院大法官)\s*\d{2,3}\s*年度?[^\s（(]{1,20}(?:判決|裁定|解釋)?\s*", "", title).strip("（()） ")
        title = title.replace("（", "(").replace("）", ")")
        if title.count("(") > title.count(")"):
            title = title.replace("(", "")
        elif title.count(")") > title.count("("):
            title = title.replace(")", "")
        title = title.strip()
        if title and cc_issue and len(cc_issue) >= 12:
            short_iss = re.split(r"[。\n]", cc_issue)[0].strip()
            if 10 <= len(short_iss) <= 90:
                return f"{title}：{short_iss}" if title not in short_iss else short_iss
        # 用真實主文第一句補強標題
        if title:
            first_s = _extract_clean_sentence(primary_text, max_len=90)
            if first_s and title not in first_s and len(title) < 28:
                return f"{title}——{first_s}"
            return f"{title}之實務適用與法理認定爭議。"

    if cc_issue and len(cc_issue) >= 12:
        first_iss = re.split(r"[。\n]", cc_issue)[0].strip()
        return first_iss[:110]

    sent = _extract_clean_sentence(primary_text, max_len=105)
    if sent:
        return sent
    if statute_refs:
        return f"{'、'.join(statute_refs[:2])}之解釋適用與構成要件認定爭議。"
    return f"{case_no}所涉法律要件與效力認定爭議。"


def _FORBIDDEN_PLACEHOLDERS_IN(text: str) -> bool:
    s = str(text or "")
    return any(tok in s for tok in _FORBIDDEN_PLACEHOLDERS)


def _extract_clean_sentence(text: str, *, max_len: int = 105) -> str:
    cleaned = _DISPOSITION_NOISE_RE.sub(" ", text)
    cleaned = re.sub(r"^[一二三四五六七八九十\d]+[、.)．]\s*", "", cleaned).strip()
    cleaned = re.sub(r"^(?:主文|要旨|理由|按|次按|惟查|蓋|查|經查|復按)[：:，,\s]*", "", cleaned).strip()
    # 移除【1】等段落標記與多餘空格
    cleaned = re.sub(r"【\d+】", "", cleaned)
    cleaned = re.sub(r"\s+", "", cleaned)
    parts = [p.strip("，,；; ") for p in re.split(r"[。；\n]", cleaned) if len(p.strip()) >= 12]
    for p in parts:
        if p in ("本件不受理", "聲請不受理", "上訴駁回", "抗告駁回"):
            continue
        if len(p) > max_len:
            # 盡量在逗號處截斷以維持語意完整
            cut = p.rfind("，", 30, max_len)
            return (p[:cut] + "。") if cut >= 30 else (p[: max_len - 1] + "…")
        return p + "。"
    return ""


def _extract_legal_test_elements(item: Dict[str, Any], primary_text: str, stance: str) -> List[str]:
    if stance == "程序不受理":
        bullets: List[str] = []
        raw = re.sub(r"【\d+】", "", clean_legal_text(primary_text))
        raw = raw.replace("本件不受理。", "").strip()
        for seg in re.split(r"[。；\n]+", raw):
            s = re.sub(r"\s+", "", seg).strip("一二三四五六七八九十、（）() ")
            if len(s) >= 12 and any(k in s for k in ("不受理", "要件", "憲法訴訟法", "未具體", "逾期", "不合法", "顯無理由", "確定終局")):
                bullets.append(s[:110] + ("…" if len(s) > 110 else ""))
            if len(bullets) >= 3:
                break
        if not bullets:
            bullets.append("須符合憲法訴訟法所定聲請要件及法定期限，否則應裁定不受理。")
        return bullets

    raw = re.sub(r"【\d+】", "", _DISPOSITION_NOISE_RE.sub("", primary_text))
    # 優先按條列編號切分
    chunks = [c.strip() for c in _NUMBERED_CLAUSE_RE.split(raw) if len(c.strip()) >= 16]
    if len(chunks) < 2:
        chunks = [c.strip() for c in re.split(r"[。；\n]+", raw) if len(c.strip()) >= 16]

    bullets = []
    seen: Set[str] = set()
    # 先挑含要件／審查標準關鍵詞的句子
    scored: List[Tuple[int, str]] = []
    for c in chunks[:24]:
        s = re.sub(r"\s+", "", c).strip("，,、：: ")
        s = re.sub(r"^(?:按|次按|惟查|蓋|查|復按|又)[：:，,]*", "", s).strip()
        if len(s) < 14 or _FORBIDDEN_PLACEHOLDERS_IN(s):
            continue
        if s in ("本件不受理", "上訴駁回", "抗告駁回", "聲請駁回"):
            continue
        # 跳過純當事人陳述段
        if s.startswith("聲請人主張") or s.startswith("上訴人主張") or s.startswith("原審以"):
            sc = 0
        else:
            sc = 2 if _LEGAL_TEST_MARKER_RE.search(s) else 1
            if "第" in s and "條" in s:
                sc += 1
        if len(s) > 120:
            cut = s.rfind("，", 36, 118)
            s = (s[:cut] + "…") if cut >= 36 else (s[:117] + "…")
        if s not in seen:
            seen.add(s)
            scored.append((sc, s))

    scored.sort(key=lambda x: -x[0])
    for _sc, s in scored[:4]:
        bullets.append(s)

    if not bullets:
        fallback = _extract_clean_sentence(primary_text, max_len=110)
        if fallback:
            bullets.append(fallback)
    if not bullets:
        title_clean = clean_legal_text(item.get("title") or "").strip("「」『』（）() ")
        if len(title_clean) >= 4 and not _FORBIDDEN_PLACEHOLDERS_IN(title_clean):
            bullets.append(f"核心爭議標的：{title_clean[:80]}，須依個案事實涵攝相關法定要件。")
        elif item.get("raw_statutes"):
            bullets.append(f"本裁判涉及{'、'.join(str(x) for x in item['raw_statutes'][:2] if x)}之實務適用與構成要件檢驗。")
        else:
            bullets.append(f"{item['case_no']}為{item['court']}權威收錄裁判（來源：{item.get('source_name') or '實務庫'}），其適用範圍須參酌原文全文核對。")
    return bullets[:4]


def _extract_opposing_or_superseded_view(item: Dict[str, Any], primary_text: str) -> str:
    sup = clean_legal_text(item.get("superseded_ref") or "")
    if sup:
        return f"明示變更／不再援用：{sup}"
    m = _SUPERSEDED_OR_OPPOSING_RE.search(re.sub(r"\s+", "", primary_text))
    if m:
        txt = m.group(1).strip("，,；; ")
        if len(txt) >= 10:
            return txt[:130] + ("…" if len(txt) > 130 else "")
    return ""


def _build_exam_application_template(
    item: Dict[str, Any],
    statute_refs: List[str],
    stance: str,
    core_issue: str,
) -> str:
    case_no = item["case_no"]
    st_label = "、".join(statute_refs[:2]) if statute_refs else "相關實定法規定"
    if stance == "程序不受理":
        return (
            f"本件應先審查程序合法性：依{st_label}規定，聲請案件須具備法定受理要件並具體敘明理由；"
            f"參照{case_no}意旨，若不符程序要件，應予裁定不受理，毋庸進入實體審查。"
        )
    if stance == "限期失效":
        return (
            f"就{st_label}是否合憲之爭點，依{case_no}（限期失效）見解，系爭規定已構成違憲侵害，"
            f"惟考量法秩序安定性採定期失效，應於答案中點出檢討修正期限及過渡期間之適用效果，再行涵攝本案。"
        )
    if stance == "違憲":
        return (
            f"就{st_label}之合憲性審查，應依{case_no}所建立之標準（{stance}）逐項檢驗目的正當性與手段必要性；"
            f"系爭規定既與憲法意旨不符，本案應據此認定違憲並論述權利救濟效果。"
        )
    if stance == "合憲":
        return (
            f"就{st_label}之合憲性爭議，可援引{case_no}（合憲）採合憲解釋立場，"
            f"於涵攝時說明系爭規定在合理目的及限縮適用範圍內尚無違憲，並檢驗本案事實是否落入容許界限。"
        )
    short_issue = re.sub(r"[。…]+$", "", core_issue)[:42]
    return (
        f"本案爭點在於{st_label}之適用（{short_issue}）。"
        f"實務上可援引{case_no}採「{stance}」：若本案事實符合上述判斷要件，即應得出相應法律效果；"
        f"答題時宜併列檢討反面說理後予以涵攝定論。"
    )


def refine_single_grounded_nlp(item: Dict[str, Any]) -> Dict[str, Any]:
    """Tier 3 確定性零幻覺精煉器：嚴格依據真實 DB 文字與全國法規白名單產出結構化紀錄。"""
    holding = _clean_source_body(item.get("holding") or "")
    excerpt = _clean_source_body(item.get("excerpt") or "")
    reasoning = _clean_source_body(item.get("reasoning") or "")
    # 若 holding 過短、僅為「一、」或「詳見裁定或判決全文」，優先改用 excerpt / reasoning
    h_meaningful = holding if (len(holding) >= 40 and "詳見裁定或判決全文" not in holding) else ""
    primary_text = h_meaningful or excerpt or reasoning or holding
    combined_for_stats = f"{holding}\n{excerpt[:1800]}\n{reasoning[:1200]}"

    statute_refs, rejected_stats = verify_and_ground_statutes(
        item.get("raw_statutes") or [],
        source_text=combined_for_stats,
        limit=10,
        for_display=True,
    )
    stance = _classify_stance_grounded(item, f"{holding}\n{excerpt[:1200]}")
    core_issue = _extract_core_issue_one_liner(item, primary_text, statute_refs)
    legal_test = _extract_legal_test_elements(item, f"{primary_text}\n{excerpt[:1200]}\n{reasoning[:600]}", stance)
    opposing = _extract_opposing_or_superseded_view(item, f"{holding}\n{excerpt[:2000]}")
    exam_tpl = _build_exam_application_template(item, statute_refs, stance, core_issue)

    record = {
        "jid": str(item["jid"]),
        "norm_key": str(item["norm_key"]),
        "case_no": str(item["case_no"]),
        "court": str(item["court"]),
        "case_date": str(item["case_date"]),
        "tier": int(item["tier"]),
        "authority_score": float(30.0 if stance == "程序不受理" else item["authority_score"]),
        "statute_refs": statute_refs,
        "core_issue_one_liner": core_issue[:160],
        "stance_cluster_refined": stance,
        "legal_test_elements": legal_test,
        "opposing_or_superseded_view": opposing[:180],
        "exam_application_template": exam_tpl[:280],
        "source_backend": "grounded_nlp",
        "source_name": str(item.get("source_name") or ""),
        "issue_ids": list(item.get("issue_ids") or [])[:8],
        "grounded_ok": False,
        "_rejected_statutes_count": len(rejected_stats),
    }
    record["grounded_ok"] = validate_refined_record(record)
    return record


# ==============================================================================
# Step 3: 嚴格 Schema 與 Strict Groundedness 驗證器
# ==============================================================================
def validate_refined_record(rec: Dict[str, Any]) -> bool:
    """驗證單筆 refined_judgment_insights 符合全部硬性要求。"""
    if not rec.get("jid") or not rec.get("case_no") or not rec.get("court"):
        return False
    if rec.get("tier") not in (1, 2):
        return False
    stance = str(rec.get("stance_cluster_refined") or "")
    if stance not in _ALLOWED_STANCE_SET:
        return False
    # 憲裁字 / 憲暫裁 強制不得標記違憲或限期失效
    if _PROC_DISMISS_CASE_RE.search(str(rec.get("case_no") or "")) and stance in ("違憲", "限期失效"):
        return False
    core = str(rec.get("core_issue_one_liner") or "").strip()
    tpl = str(rec.get("exam_application_template") or "").strip()
    if len(core) < 6 or len(tpl) < 12:
        return False
    if _FORBIDDEN_PLACEHOLDERS_IN(core) or _FORBIDDEN_PLACEHOLDERS_IN(tpl):
        return False
    elems = rec.get("legal_test_elements")
    if not isinstance(elems, list) or len(elems) == 0:
        return False
    stats = rec.get("statute_refs")
    if not isinstance(stats, list):
        return False
    if not verify_statute_list_all_grounded(stats):
        return False
    return True


def merge_and_validate_native_or_api_record(
    raw_override: Dict[str, Any],
    base_item: Dict[str, Any],
    *,
    source_backend: str,
) -> Tuple[Optional[Dict[str, Any]], int]:
    """
    將 Tier 1 (`api_llm`) 或 Tier 2 (`native_llm`) 之結構化輸出套用嚴格驗證並正規化；
    所有 `statute_refs` 強制再過一次 `statute_registry` 實存白名單。
    """
    cand_stats = raw_override.get("statute_refs")
    if not isinstance(cand_stats, list):
        cand_stats = list(base_item.get("raw_statutes") or [])
    verified_stats, rejected_stats = verify_and_ground_statutes(
        cand_stats,
        source_text="",
        limit=12,
        for_display=True,
    )
    stance = str(raw_override.get("stance_cluster_refined") or "").strip()
    if stance not in _ALLOWED_STANCE_SET:
        stance = "實務統一見解"
    # 硬防線：憲裁字強制歸入程序不受理
    if _PROC_DISMISS_CASE_RE.search(str(base_item.get("case_no") or "")) and stance in ("違憲", "限期失效"):
        stance = "程序不受理"

    is_proc = stance == "程序不受理"
    elems = [str(e).strip() for e in (raw_override.get("legal_test_elements") or []) if str(e).strip()][:6]
    rec = {
        "jid": str(base_item["jid"]),
        "norm_key": str(base_item["norm_key"]),
        "case_no": str(base_item["case_no"]),
        "court": str(base_item["court"]),
        "case_date": str(raw_override.get("case_date") or base_item["case_date"]),
        "tier": int(base_item["tier"]),
        "authority_score": float(30.0 if is_proc else base_item["authority_score"]),
        "statute_refs": verified_stats,
        "core_issue_one_liner": str(raw_override.get("core_issue_one_liner") or "").strip()[:180],
        "stance_cluster_refined": stance,
        "legal_test_elements": elems,
        "opposing_or_superseded_view": str(raw_override.get("opposing_or_superseded_view") or "").strip()[:220],
        "exam_application_template": str(raw_override.get("exam_application_template") or "").strip()[:320],
        "source_backend": source_backend,
        "source_name": str(base_item.get("source_name") or ""),
        "issue_ids": list(base_item.get("issue_ids") or [])[:8],
        "grounded_ok": False,
    }
    rec["grounded_ok"] = validate_refined_record(rec)
    if not rec["grounded_ok"]:
        return None, len(rejected_stats)
    return rec, len(rejected_stats)


def _build_api_prompt(item: Dict[str, Any]) -> str:
    return (
        "請擔任台灣司律國考裁判精煉專家，嚴格依據以下真實裁判內容輸出單一 JSON 物件（禁止杜撰未出現之法條）：\n"
        "- statute_refs: 引用之標準法條字串陣列（例如 [\"民法第184條\"]）\n"
        "- core_issue_one_liner: 一句話核心爭點\n"
        "- stance_cluster_refined: 僅限 肯定說/否定說/折衷說/區分說/合憲/違憲/限期失效/實務統一見解/程序不受理（憲裁字/不受理必為 程序不受理）\n"
        "- legal_test_elements: 2~4 點審查標準或構成要件條列陣列\n"
        "- opposing_or_superseded_view: 反面見解或遭變更先例（無則回傳空字串 \"\"）\n"
        "- exam_application_template: 司律國考函攝答題句型模板\n\n"
        f"案號：{item['case_no']}\n法院：{item['court']} ｜ 日期：{item['case_date']}\n"
        f"標題：{item.get('title') or ''}\n已知法條：{item.get('raw_statutes')[:8]}\n"
        f"要旨：{(item.get('holding') or '')[:1000]}\n節錄：{(item.get('excerpt') or '')[:1200]}\n"
    )


# ==============================================================================
# Step 4: 管線主流程（支援續跑、匯出 native_llm 批次、匯入 native_llm 精煉檔）
# ==============================================================================
def run_refiner_pipeline(
    *,
    db_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    native_curated_path: Optional[Path] = None,
    include_tier2: bool = True,
    max_tier1: Optional[int] = None,
    max_tier2: Optional[int] = None,
    api_max_items: int = 0,
    api_workers: int = 4,
    probe_local_llm: bool = False,
    resume: bool = True,
    export_native_batches: int = 0,
    export_batch_size: int = 50,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    out_dir = Path(output_dir) if output_dir else DEFAULT_OUTPUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    out_jsonl = out_dir / "refined_judgment_insights.jsonl"
    cp_path = out_dir / "checkpoint.json"
    summary_path = out_dir / "summary.json"
    curated_path = Path(native_curated_path) if native_curated_path else (out_dir / "native_llm_curated.jsonl")

    backend: BackendInfo = detect_available_backend(
        probe_local=probe_local_llm,
        native_results_path=curated_path,
    )
    logger.info("Active LLM backend tier=%d provider=%s source=%s", backend.tier, backend.provider, backend.source_backend)

    queue = load_target_queue(
        db_path=db_path,
        include_tier2=include_tier2,
        max_tier1=max_tier1,
        max_tier2=max_tier2,
    )
    logger.info("Loaded target queue: %d unique judgments", len(queue))

    if export_native_batches > 0:
        export_items = [
            {
                "jid": x["jid"],
                "norm_key": x["norm_key"],
                "case_no": x["case_no"],
                "court": x["court"],
                "case_date": x["case_date"],
                "tier": x["tier"],
                "authority_score": x["authority_score"],
                "title": x.get("title") or "",
                "outcome": x.get("outcome") or "",
                "raw_statutes": x.get("raw_statutes")[:10],
                "holding": (x.get("holding") or "")[:1200],
                "excerpt": (x.get("excerpt") or "")[:1000],
                "source_name": x.get("source_name") or "",
            }
            for x in queue
        ]
        paths = export_batch_for_native_llm(
            export_items,
            out_dir / "native_batches",
            task_name="track1_judgments",
            batch_size=export_batch_size,
            max_batches=export_native_batches,
        )
        logger.info("Exported %d native LLM batches to %s", len(paths), out_dir / "native_batches")

    # 載入原生 LLM 精煉覆蓋表（依 jid 與 norm_key 雙鍵索引）
    native_by_jid = load_native_llm_results(curated_path, id_key="jid")
    native_by_nk = load_native_llm_results(curated_path, id_key="norm_key")

    # 斷點續跑：先載入既有結果
    existing_by_nk: Dict[str, Dict[str, Any]] = {}
    if resume and out_jsonl.exists():
        for rec in load_jsonl(out_jsonl):
            nk = str(rec.get("norm_key") or rec.get("jid") or "").strip()
            if nk:
                existing_by_nk[nk] = rec

    # 若偵測到 Tier 1 API/Local LLM 且明確指定 api_max_items > 0，優先併發處理尚未 native/api 的最高權威項目
    api_overrides: Dict[str, Dict[str, Any]] = {}
    if backend.tier == 1 and api_max_items > 0:
        api_cands = [
            x for x in queue
            if x["norm_key"] not in native_by_nk and x["jid"] not in native_by_jid
            and existing_by_nk.get(x["norm_key"], {}).get("source_backend") not in ("native_llm", "api_llm")
        ][:api_max_items]
        if api_cands:
            logger.info("Running Tier 1 API LLM batch on %d items (%s/%s)", len(api_cands), backend.provider, backend.model)
            batch_res = run_concurrent_batch(
                api_cands,
                _build_api_prompt,
                backend,
                max_workers=api_workers,
                max_retries=4,
            )
            for item, raw_txt, err in batch_res:
                if err or not raw_txt:
                    continue
                payload = extract_json_payload(raw_txt)
                if isinstance(payload, dict):
                    api_overrides[item["norm_key"]] = payload

    final_records: List[Dict[str, Any]] = []
    rejected_statutes_total = 0
    invalid_native_fallback = 0

    for item in queue:
        nk = item["norm_key"]
        jid = item["jid"]

        # 1) 優先套用 native_llm 精煉結果
        native_raw = native_by_nk.get(nk) or native_by_jid.get(jid)
        if native_raw is not None:
            merged, rej_cnt = merge_and_validate_native_or_api_record(native_raw, item, source_backend="native_llm")
            rejected_statutes_total += rej_cnt
            if merged is not None:
                final_records.append(merged)
                continue
            invalid_native_fallback += 1

        # 2) 次優套用 Tier 1 API LLM 精煉結果
        api_raw = api_overrides.get(nk)
        if api_raw is not None:
            merged, rej_cnt = merge_and_validate_native_or_api_record(api_raw, item, source_backend="api_llm")
            rejected_statutes_total += rej_cnt
            if merged is not None:
                final_records.append(merged)
                continue

        # 3) 若 resume 且既有紀錄已經是合法 api_llm / grounded_nlp，直接沿用
        prev = existing_by_nk.get(nk)
        if resume and prev and prev.get("source_backend") == "api_llm" and validate_refined_record(prev):
            final_records.append(prev)
            continue

        # 4) Tier 3 確定性 Grounded NLP 備援
        nlp_rec = refine_single_grounded_nlp(item)
        rejected_statutes_total += int(nlp_rec.pop("_rejected_statutes_count", 0))
        final_records.append(nlp_rec)

    # 原子寫出 JSONL（零 DriveFS 損壞風險）
    written_count = atomic_write_jsonl(out_jsonl, final_records)

    # 統計與嚴格稽核
    tier_counts = Counter(int(r["tier"]) for r in final_records)
    backend_counts = Counter(str(r["source_backend"]) for r in final_records)
    stance_counts = Counter(str(r["stance_cluster_refined"]) for r in final_records)
    source_counts = Counter(str(r.get("source_name") or "") for r in final_records)
    grounded_ok_count = sum(1 for r in final_records if r.get("grounded_ok"))
    with_statutes_count = sum(1 for r in final_records if r.get("statute_refs"))
    total_statutes_emitted = sum(len(r.get("statute_refs") or []) for r in final_records)
    placeholder_hits = sum(
        1 for r in final_records
        if _FORBIDDEN_PLACEHOLDERS_IN(r.get("core_issue_one_liner") or "")
        or _FORBIDDEN_PLACEHOLDERS_IN(r.get("exam_application_template") or "")
    )
    proc_dismiss_misclassified = sum(
        1 for r in final_records
        if _PROC_DISMISS_CASE_RE.search(str(r.get("case_no") or ""))
        and r.get("stance_cluster_refined") in ("違憲", "限期失效")
    )
    date_1937_fixed = sum(
        1 for r in final_records
        if re.match(r"^20\d{2}$", str(r.get("case_date") or ""))
    )

    groundedness_pct = round((grounded_ok_count / written_count) * 100.0, 2) if written_count else 100.0

    # 挑出代表性樣本（優先 native_llm，含憲判字、大法庭、具參考價值各 1）
    samples: List[Dict[str, Any]] = []
    for pred in (
        lambda r: r["source_backend"] == "native_llm" and "憲判" in r["case_no"],
        lambda r: r["source_backend"] == "native_llm" and ("台上大" in r["case_no"] or "大字" in r["case_no"]),
        lambda r: r["source_backend"] == "native_llm" and "釋字" in r["case_no"],
        lambda r: r["stance_cluster_refined"] == "程序不受理",
    ):
        for r in final_records:
            if pred(r) and r["norm_key"] not in {s["norm_key"] for s in samples}:
                samples.append(r)
                break

    summary: Dict[str, Any] = {
        "track": "track1_judgments",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "backend_detected": backend.to_dict(),
        "total_records": written_count,
        "tier_breakdown": {f"tier_{k}": v for k, v in sorted(tier_counts.items())},
        "source_backend_breakdown": dict(backend_counts),
        "stance_cluster_breakdown": dict(stance_counts.most_common()),
        "source_name_breakdown": dict(source_counts.most_common()),
        "grounded_ok_count": grounded_ok_count,
        "groundedness_pct": groundedness_pct,
        "with_statute_refs_count": with_statutes_count,
        "total_statute_refs_emitted": total_statutes_emitted,
        "rejected_statutes_total": rejected_statutes_total,
        "invalid_native_fallback": invalid_native_fallback,
        "placeholder_hits": placeholder_hits,
        "proc_dismiss_misclassified": proc_dismiss_misclassified,
        "corrupted_date_sanitized_count": date_1937_fixed,
        "output_jsonl": str(out_jsonl),
        "sample_records": samples[:4],
    }

    checkpoint = {
        "status": "completed",
        "total_records": written_count,
        "tier_breakdown": summary["tier_breakdown"],
        "source_backend_breakdown": summary["source_backend_breakdown"],
        "groundedness_pct": groundedness_pct,
        "completed_norm_keys_count": len(final_records),
        "native_curated_path": str(curated_path),
    }

    atomic_write_json(summary_path, summary)
    save_checkpoint(cp_path, checkpoint)
    return summary


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description="LawExamData P49 Track 1 LLM Judgment Refiner")
    ap.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="Read-only statute_issue_index.db path")
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="Output directory")
    ap.add_argument("--native-curated", type=Path, default=None, help="Path to native_llm_curated.jsonl")
    ap.add_argument("--no-tier2", action="store_true", help="Only process Tier 1 targets")
    ap.add_argument("--max-tier1", type=int, default=None)
    ap.add_argument("--max-tier2", type=int, default=None)
    ap.add_argument("--api-max-items", type=int, default=0)
    ap.add_argument("--api-workers", type=int, default=4)
    ap.add_argument("--probe-local-llm", action="store_true")
    ap.add_argument("--no-resume", action="store_true")
    ap.add_argument("--export-native-batches", type=int, default=0)
    ap.add_argument("--export-batch-size", type=int, default=50)
    args = ap.parse_args(argv)

    summary = run_refiner_pipeline(
        db_path=args.db,
        output_dir=args.out_dir,
        native_curated_path=args.native_curated,
        include_tier2=not args.no_tier2,
        max_tier1=args.max_tier1,
        max_tier2=args.max_tier2,
        api_max_items=args.api_max_items,
        api_workers=args.api_workers,
        probe_local_llm=args.probe_local_llm,
        resume=not args.no_resume,
        export_native_batches=args.export_native_batches,
        export_batch_size=args.export_batch_size,
    )
    print(json.dumps({k: v for k, v in summary.items() if k != "sample_records"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
