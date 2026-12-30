# -*- coding: utf-8 -*-
"""
legal_issue_labeller.py
=======================
P36 / Stage 1.2 & 1.3 核心引擎：
1. 個人筆記全數融合進爭點主檔 (`issues_catalog`、`statute_issues_map`、`issues_fts`)。
2. 全量裁判「保留全庫、全分類、多維度打分」(`judgment_issue_labels`、`labeled_judgments_fts`)：
   - 支援 `judicial_authority.db` (`authority_records`, `precedents`)、
     `judicial_exam_core.db` (`judgments_meta`)、
     `judicial_1m_index.db` (`judgments_meta` 流式分塊 + WAL/TRUNCATE + `--resume`)。
   - 多維計分：`authority_score` (100 憲判釋字 > 95 大法庭/決議 > 90 官方具參考價值 > 80 最高院/最高行 > 60 高院/智商 > 40 地院)、
     `holding_score` (`is_substantive_holding`)、`citation_count`、`final_rank_score`、`stance_cluster`。
   - 支援 `--llm-verify`（當 `.env` 具備 Gemini API Key 時進行高權威與具參考價值裁判複審）。
   - 產出隨機 50 篇人工抽檢表 `data/label_audit_sample_50.md`。
3. 智慧六法三代表挑選與雙向搜尋 API：
   - 🌟 具參考價值／最高權威代表、🕰️ 最開始（源頭確立判決）、🆕 最新實務見解 + 可展開其餘判決。
   - 毫秒級 SQLite FTS5 (`issues_fts`, `labeled_judgments_fts`) 雙向搜尋。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import random
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from config import DATA_DIR, JUDICIAL_1M_DIR, get_gemini_api_key
from crawler_reference_judgments import (
    _is_cloud_sync_path,
    canonical_court_family,
    cn_or_arabic_to_int,
    extract_related_statutes,
    get_reference_lookup_map,
    get_statute_issue_db_path,
    normalize_article_no,
    normalize_case_key,
    normalize_law_name,
    open_issue_index_db,
    parse_case_components,
    roc_to_iso_date,
)

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent

_SECTION_SPLIT_RE = re.compile(r"(?:^|\n)\s*(?:#{1,4}\s*|[一二三四五六七八九十]+、|（[一二三四五六七八九十]+）|【[^】]{2,32}】|\d+[.)]\s+)")
_SYMBOL_ART_RE = re.compile(r"§\s*(\d{1,4})(?:\s*[-之]\s*(\d{1,2}))?")
_GENERIC_ART_RE = re.compile(r"(?<![條法字第\d])第\s*([0-9一二三四五六七八九十百千〇零]+)\s*條(?:\s*之\s*([0-9一二三四五六七八九十]+))?")
_FAST_LAW_SPLIT_RE = re.compile(r"([\u4e00-\u9fffA-Za-z]{2,20}?)第([0-9]+(?:-[0-9]+)?)條")
_ISSUE_BOILERPLATE_RE = re.compile(
    r"【(?:案件)?爭執主題】：|涉及主管機關法定構成要件、權利義務歸屬與法條涵攝折衝。?|本案核心在於事實涵攝、法律效果判定及實務見解適用。?"
)
_NOISY_ISSUE_TITLE_RE = re.compile(r"^(?:---|==|\d{1,3}\s+[A-Za-z]|什麼都不做|第\s*\d+\s*頁)")

_SUBJECT_DEFAULT_LAW = {
    "民總": "民法",
    "債總": "民法",
    "債各": "民法",
    "物權": "民法",
    "身分法": "民法",
    "民法": "民法",
    "刑總": "刑法",
    "刑法分則": "刑法",
    "刑法各論": "刑法",
    "刑法": "刑法",
    "民事訴訟法": "民事訴訟法",
    "民訴": "民事訴訟法",
    "家事事件法": "家事事件法",
    "刑事訴訟法": "刑事訴訟法",
    "刑訴": "刑事訴訟法",
    "行政法": "行政程序法",
    "憲法": "中華民國憲法",
    "公司法": "公司法",
    "證券交易法": "證券交易法",
    "證交法": "證券交易法",
    "票據法": "票據法",
    "保險法": "保險法",
    "強制執行法": "強制執行法",
}

_STOP_KEYWORDS = {
    "裁判", "判決", "裁定", "規定", "法律", "適用", "依法", "請求", "主張", "駁回", "上訴",
    "抗告", "聲請", "原告", "被告", "上訴人", "被上訴人", "本院", "原審", "法院", "因此",
    "依此", "顯然", "自應", "足以", "情形", "部分", "理由", "事項", "事實", "證據", "審查",
}

_STANCE_AFFIRM_MARKERS = ("肯認", "應負", "應予准許", "尚無不合", "採肯定", "有理由", "自得請求", "成立", "構成")
_STANCE_DENY_MARKERS = ("難認", "不得請求", "應予駁回", "無從", "非可採", "採否定", "不成立", "無理由", "不生效力")
_STANCE_BAL_MARKERS = ("折衷", "利益衡量", "具體個案", "綜合斟酌", "比例原則")
_STANCE_UNCONST_MARKERS = ("違憲", "失其效力", "不予適用", "違反憲法", "侵害基本權")
_STANCE_CONST_MARKERS = ("合憲", "尚無違憲", "警告性解釋", "合憲性解釋", "不牴觸憲法")


def _extract_cjk_search_tokens(text: str, max_tokens: int = 220) -> str:
    """為 SQLite FTS5 `unicode61` 建立中文雙字詞元 + 法條與關鍵字檢索索引字串。"""
    if not text:
        return ""
    s = re.sub(r"\s+", " ", str(text))
    tokens: List[str] = []
    seen: Set[str] = set()
    # 先抽英數詞彙（含條號如 184, 158-4）
    for m in re.finditer(r"[A-Za-z0-9][A-Za-z0-9_-]{1,20}", s):
        w = m.group(0).lower()
        if w not in seen:
            seen.add(w)
            tokens.append(w)
    # 抽連續中文字產生 2-gram / 3-gram 與完整短詞
    for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", s):
        n = len(chunk)
        if n <= 6 and chunk not in seen:
            seen.add(chunk)
            tokens.append(chunk)
        for i in range(n - 1):
            bg = chunk[i: i + 2]
            if bg not in seen:
                seen.add(bg)
                tokens.append(bg)
                if len(tokens) >= max_tokens:
                    return " ".join(tokens)
    return " ".join(tokens[:max_tokens])


def build_fts_query_expression(user_query: str) -> str:
    """將使用者自然語言 / 法條查詢轉為安全的 SQLite FTS5 2-gram MATCH 查詢式。"""
    q = str(user_query or "").strip()
    if not q:
        return ""
    parts: List[str] = []
    seen: Set[str] = set()
    for m in re.finditer(r"[A-Za-z0-9][A-Za-z0-9_-]{0,20}", q):
        w = m.group(0).lower()
        if w not in seen:
            seen.add(w)
            parts.append(f'"{w}"')
    for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", q):
        # 統一拆解為重疊 2-gram（確保 3~4 字查詢也能命中長複合詞）
        for i in range(min(6, len(chunk) - 1)):
            bg = chunk[i: i + 2]
            if bg not in seen:
                seen.add(bg)
                parts.append(f'"{bg}"')
    return " AND ".join(parts[:10]) if parts else ""


def init_statute_issue_index_schema(conn: sqlite3.Connection) -> None:
    """初始化 `issues_catalog`、`statute_issues_map`、`judgment_issue_labels`、`issue_mastery` 與雙向 FTS5。"""
    conn.executescript(
        """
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
        CREATE INDEX IF NOT EXISTS idx_sim_law_art ON statute_issues_map(law_name, article_no);
        CREATE INDEX IF NOT EXISTS idx_sim_canon ON statute_issues_map(canonical_statute);
        CREATE INDEX IF NOT EXISTS idx_sim_issue ON statute_issues_map(issue_id);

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
            UNIQUE(norm_key, canonical_statute, issue_id)
        );
        CREATE INDEX IF NOT EXISTS idx_jil_stat_rank ON judgment_issue_labels(canonical_statute, issue_id, final_rank_score DESC);
        CREATE INDEX IF NOT EXISTS idx_jil_issue_stance_date ON judgment_issue_labels(issue_id, stance_cluster, case_date);
        CREATE INDEX IF NOT EXISTS idx_jil_norm_key ON judgment_issue_labels(norm_key);
        CREATE INDEX IF NOT EXISTS idx_jil_ref_auth ON judgment_issue_labels(is_reference_worthy DESC, authority_score DESC, final_rank_score DESC);

        CREATE TABLE IF NOT EXISTS label_sync_checkpoints (
            source_key TEXT PRIMARY KEY,
            last_rowid INTEGER DEFAULT 0,
            processed_judgments INTEGER DEFAULT 0,
            written_labels INTEGER DEFAULT 0,
            status TEXT DEFAULT 'pending',
            updated_at TEXT DEFAULT ''
        );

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


def _normalize_note_statutes(text: str, subject_hint: str = "") -> List[str]:
    """從筆記段落抽取所有法條（含中文條號、`第158條之4`、`§223` 等簡寫）。"""
    if not text or ("條" not in text and "§" not in text):
        return []
    out = list(extract_related_statutes(text, limit=32)) if "條" in text else []
    seen = set(out)
    default_law = ""
    for k, lw in _SUBJECT_DEFAULT_LAW.items():
        if k in subject_hint:
            default_law = lw
            break
    law_ctx = out[0].split("第")[0] if out else default_law
    if law_ctx:
        if "§" in text:
            for m in _SYMBOL_ART_RE.finditer(text):
                art = normalize_article_no(m.group(1), m.group(2))
                if art:
                    canon = f"{law_ctx}第{art}條"
                    if canon not in seen:
                        seen.add(canon)
                        out.append(canon)
        if "條" in text:
            for m in _GENERIC_ART_RE.finditer(text):
                art = normalize_article_no(m.group(1), m.group(2))
                if art:
                    canon = f"{law_ctx}第{art}條"
                    if canon not in seen:
                        seen.add(canon)
                        out.append(canon)
    return out[:32]


def _extract_cjk_keywords(text: str, limit: int = 12) -> List[str]:
    """抽取出具備法學鑑別度的 2~5 字關鍵詞組。"""
    if not text:
        return []
    freq: Dict[str, int] = defaultdict(int)
    for chunk in re.findall(r"[\u4e00-\u9fff]{2,6}", text[:500]):
        if chunk in _STOP_KEYWORDS:
            continue
        if len(chunk) <= 4:
            freq[chunk] += 2
        else:
            for sz in (2, 3, 4):
                for i in range(len(chunk) - sz + 1):
                    sub = chunk[i: i + sz]
                    if sub not in _STOP_KEYWORDS:
                        freq[sub] += 1
    ranked = sorted(freq.items(), key=lambda kv: (kv[1], len(kv[0])), reverse=True)
    return [k for k, _ in ranked[:limit]]


def _split_statute_pair(canon_statute: str) -> Optional[Tuple[str, str, str]]:
    m = re.match(r"^(.+?)第([0-9]+(?:-[0-9]+)?)條$", str(canon_statute or "").strip())
    if not m:
        return None
    return normalize_law_name(m.group(1)), m.group(2), f"{normalize_law_name(m.group(1))}第{m.group(2)}條"


def _load_all_personal_notes() -> List[Dict[str, str]]:
    """安全掃描 `judicial_authority.db:user_notes` 與 `samsung_notes_cache.json` 與 `SamsungNotes/`。"""
    notes: List[Dict[str, str]] = []
    seen_sig: Set[str] = set()

    auth_db = Path(DATA_DIR) / "judicial_authority.db"
    if auth_db.exists():
        ac = sqlite3.connect(str(auth_db), timeout=30.0)
        try:
            tbls = {r[0] for r in ac.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "user_notes" in tbls:
                for fn, subj, ext, summ in ac.execute(
                    "SELECT filename, subject, extracted_text, summary FROM user_notes"
                ).fetchall():
                    body = str(ext or summ or "").strip()
                    if len(body) < 40:
                        continue
                    sig = f"{fn}:{len(body)}"
                    if sig not in seen_sig:
                        seen_sig.add(sig)
                        notes.append({"source": str(fn or "user_notes"), "subject": str(subj or ""), "text": body})
        finally:
            ac.close()

    cache_p = Path(DATA_DIR) / "samsung_notes_cache.json"
    if not cache_p.exists():
        cache_p = BASE_DIR / "data" / "samsung_notes_cache.json"
    if cache_p.exists():
        try:
            raw = json.loads(cache_p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for fn, info in raw.items():
                    body = str((info or {}).get("text") or (info or {}).get("extracted_text") or "").strip()
                    subj = str((info or {}).get("subject") or "")
                    if len(body) < 40:
                        continue
                    if not any(n["source"] == fn for n in notes):
                        notes.append({"source": str(fn), "subject": subj, "text": body})
        except Exception as exc:
            logger.warning("Failed loading samsung_notes_cache.json: %s", exc)

    snotes_dir = Path(DATA_DIR) / "SamsungNotes"
    if snotes_dir.exists() and snotes_dir.is_dir():
        for fp in list(snotes_dir.rglob("*.txt")) + list(snotes_dir.rglob("*.md")):
            try:
                body = fp.read_text(encoding="utf-8", errors="ignore").strip()
                if len(body) >= 40 and not any(n["source"] == fp.name for n in notes):
                    notes.append({"source": fp.name, "subject": fp.parent.name, "text": body})
            except OSError as exc:
                logger.debug("Skip note %s: %s", fp, exc)

    return notes


def build_and_fuse_issues_catalog(conn: sqlite3.Connection) -> Dict[str, Any]:
    """將既有 KG / 精選爭點庫 / massive JSON 與個人筆記全數融合入 `issues_catalog` 與 `statute_issues_map`。"""
    from fact_issue_engine import LEGAL_ISSUE_KG
    import core_issues_taxonomy as cit

    init_statute_issue_index_schema(conn)
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    catalog: Dict[str, Dict[str, Any]] = {}

    def _add_issue(
        issue_id: str,
        *,
        subject: str,
        title: str,
        query_text: str = "",
        summary: str = "",
        statutes: Optional[List[str]] = None,
        keywords: Optional[List[str]] = None,
        weight: float = 1.5,
        origin: str = "CORE",
    ) -> None:
        clean_title = re.sub(r"\s+", " ", str(title or "")).strip()
        if not clean_title:
            return
        norm_stats = []
        seen_st = set()
        for st in (statutes or []) + extract_related_statutes(clean_title + " " + summary):
            st_norm = extract_related_statutes(st, limit=1)
            for item in st_norm:
                if item not in seen_st:
                    seen_st.add(item)
                    norm_stats.append(item)
        kws = list(dict.fromkeys([k for k in (keywords or []) if len(str(k)) >= 2] + _extract_cjk_keywords(clean_title, limit=8)))
        if issue_id in catalog:
            ex = catalog[issue_id]
            ex["statutes"] = list(dict.fromkeys(ex["statutes"] + norm_stats))
            ex["keywords"] = list(dict.fromkeys(ex["keywords"] + kws))
            ex["weight"] = max(ex["weight"], weight)
            if len(summary) > len(ex["summary"]):
                ex["summary"] = summary
        else:
            catalog[issue_id] = {
                "issue_id": issue_id,
                "subject": subject or "綜合實務",
                "title": clean_title,
                "query_text": query_text or clean_title,
                "summary": summary or clean_title,
                "statutes": norm_stats,
                "keywords": kws,
                "note_excerpt": "",
                "note_source": "",
                "has_user_note": 0,
                "weight": float(weight),
                "origin": origin,
            }

    # 1. LEGAL_ISSUE_KG（高權重實戰核心圖譜）
    for iid, info in LEGAL_ISSUE_KG.items():
        _add_issue(
            str(iid),
            subject=str(info.get("subject") or ""),
            title=str(info.get("title") or iid),
            summary="；".join(info.get("triggers") or []),
            statutes=list(info.get("statutes") or []),
            keywords=list(info.get("triggers") or []) + list(info.get("claims") or []),
            weight=3.0,
            origin="CORE_KG",
        )

    # 2. MASTER_CURATED_ISSUES
    for book_name, chapters in (cit.MASTER_CURATED_ISSUES or {}).items():
        subj = book_name.split("・")[0].replace("🏛️", "").replace("⚖️", "").replace("⚔️", "").replace("📕", "").replace("🏢", "").replace("🛡️", "").strip()
        if isinstance(chapters, dict):
            for chap_name, sec_dict in chapters.items():
                items = []
                if isinstance(sec_dict, dict):
                    for arr in sec_dict.values():
                        if isinstance(arr, list):
                            items.extend(arr)
                elif isinstance(sec_dict, list):
                    items.extend(sec_dict)
                for title in items:
                    hid = "curated::" + hashlib.sha1(f"{subj}:{title}".encode("utf-8")).hexdigest()[:10]
                    _add_issue(
                        hid,
                        subject=subj,
                        title=str(title),
                        summary=f"{chap_name}｜{title}",
                        weight=2.2,
                        origin="CURATED",
                    )

    # 3. CORE_ISSUES_TAXONOMY
    for subj, raw_items in (cit.CORE_ISSUES_TAXONOMY or {}).items():
        if isinstance(raw_items, list):
            for it in raw_items:
                if isinstance(it, dict):
                    t = str(it.get("title") or it.get("query") or "")
                    q = str(it.get("query") or t)
                else:
                    t = str(it)
                    q = t
                hid = "tax::" + hashlib.sha1(f"{subj}:{t}".encode("utf-8")).hexdigest()[:10]
                _add_issue(hid, subject=str(subj), title=t, query_text=q, weight=2.0, origin="TAXONOMY")

    # 4. statute_issues_massive.json（涵蓋上千條細項爭點）
    massive_p = Path(DATA_DIR) / "statute_issues_massive.json"
    if not massive_p.exists():
        massive_p = BASE_DIR / "data" / "statute_issues_massive.json"
    if massive_p.exists():
        try:
            ms_data = json.loads(massive_p.read_text(encoding="utf-8"))

            def _walk_massive(node: Any, subj: str, law_hint: str) -> None:
                if isinstance(node, dict):
                    for k, v in node.items():
                        next_law = k if ("法" in str(k) or "條例" in str(k)) and len(str(k)) <= 18 else law_hint
                        _walk_massive(v, subj, next_law)
                elif isinstance(node, list):
                    for item in node:
                        t = str(item or "").strip()
                        if len(t) >= 6:
                            stats = _normalize_note_statutes(t, subject_hint=law_hint or subj)
                            hid = "massive::" + hashlib.sha1(f"{subj}:{t}".encode("utf-8")).hexdigest()[:10]
                            _add_issue(hid, subject=subj, title=t, statutes=stats, weight=1.5, origin="MASSIVE")

            if isinstance(ms_data, dict):
                for top_k, top_v in ms_data.items():
                    _walk_massive(top_v, str(top_k), str(top_k))
        except Exception as exc:
            logger.warning("Failed loading statute_issues_massive.json: %s", exc)

    # 5. 建立比對倒排表並融入個人筆記（過濾高頻汎詞避免倒排桶爆炸）
    stat_to_iids: Dict[str, List[str]] = defaultdict(list)
    raw_kw_to_iids: Dict[str, List[str]] = defaultdict(list)
    for iid, row in catalog.items():
        for st in row["statutes"]:
            stat_to_iids[st].append(iid)
        for kw in row["keywords"]:
            if len(kw) >= 2:
                raw_kw_to_iids[kw].append(iid)
    kw_to_iids: Dict[str, List[str]] = defaultdict(list, {k: v for k, v in raw_kw_to_iids.items() if len(v) <= 80})

    notes = _load_all_personal_notes()
    fused_note_files: Set[str] = set()
    matched_note_sections = 0
    new_note_issues = 0

    for note in notes:
        src_name = note["source"]
        subj = note["subject"]
        txt = note["text"]
        # 切成段落級爭點單元（最多取高資訊量前 45 段）
        raw_secs = [s.strip() for s in _SECTION_SPLIT_RE.split(txt) if len(s.strip()) >= 45]
        if not raw_secs:
            raw_secs = [txt[i: i + 600].strip() for i in range(0, min(len(txt), 6000), 600) if len(txt[i: i + 600].strip()) >= 45]
        fused_this_file = False

        for sec in raw_secs[:40]:
            sec_clean = re.sub(r"\s+", " ", sec[:850]).strip()
            sec_stats = _normalize_note_statutes(sec_clean, subject_hint=f"{subj} {src_name}")
            sec_kws = _extract_cjk_keywords(sec_clean, limit=10)
            if not sec_stats and not sec_kws:
                continue

            # 尋找最匹配的既有爭點
            cand_scores: Dict[str, float] = defaultdict(float)
            for st in sec_stats:
                for iid in stat_to_iids.get(st, []):
                    cand_scores[iid] += 2.5
            for kw in sec_kws:
                for iid in kw_to_iids.get(kw, []):
                    cand_scores[iid] += 1.0

            best_iid = None
            best_score = 0.0
            if cand_scores:
                best_iid, best_score = max(cand_scores.items(), key=lambda x: x[1])

            excerpt = sec_clean[:420]
            if best_iid and best_score >= 2.5:
                row = catalog[best_iid]
                existing_ex = row["note_excerpt"]
                if src_name not in row["note_source"]:
                    row["note_source"] = f"{row['note_source']}; {src_name}".strip("; ")[:240]
                if len(existing_ex) < 900 and excerpt[:60] not in existing_ex:
                    row["note_excerpt"] = (f"{existing_ex}\n• [{src_name}] {excerpt}" if existing_ex else f"[{src_name}] {excerpt}").strip()[:950]
                if row["has_user_note"] == 0:
                    row["weight"] += 1.0
                row["has_user_note"] = 1
                row["statutes"] = list(dict.fromkeys(row["statutes"] + sec_stats))[:20]
                for st in sec_stats:
                    if best_iid not in stat_to_iids[st]:
                        stat_to_iids[st].append(best_iid)
                matched_note_sections += 1
                fused_this_file = True
            elif sec_stats or len(sec_kws) >= 3:
                # 筆記獨有爭點 -> 建立 note:: 節點並掛進對應六法條文
                first_line = re.split(r"[。\n]", sec_clean)[0][:72].strip()
                nid = "note::" + hashlib.sha1(f"{src_name}:{first_line}".encode("utf-8")).hexdigest()[:10]
                if nid not in catalog:
                    catalog[nid] = {
                        "issue_id": nid,
                        "subject": subj or "個人筆記爭點",
                        "title": first_line or f"[{src_name}] 筆記爭點",
                        "query_text": first_line,
                        "summary": excerpt,
                        "statutes": sec_stats[:16],
                        "keywords": sec_kws,
                        "note_excerpt": f"[{src_name}] {excerpt}"[:950],
                        "note_source": src_name,
                        "has_user_note": 1,
                        "weight": 2.0,
                        "origin": "USER_NOTE",
                    }
                    for st in sec_stats[:16]:
                        stat_to_iids[st].append(nid)
                    for kw in sec_kws:
                        if len(kw_to_iids[kw]) < 80:
                            kw_to_iids[kw].append(nid)
                    new_note_issues += 1
                    fused_this_file = True

        if fused_this_file:
            fused_note_files.add(src_name)

    # 6. 寫回 issues_catalog、statute_issues_map、issues_fts
    conn.execute("DELETE FROM issues_catalog")
    conn.execute("DELETE FROM statute_issues_map")
    conn.execute("DELETE FROM issues_fts")

    cat_rows = []
    sim_rows = []
    fts_rows = []
    covered_statutes: Set[str] = set()
    with_note_count = 0

    for row in catalog.values():
        if row["has_user_note"]:
            with_note_count += 1
        st_list = row["statutes"]
        kw_list = row["keywords"]
        cat_rows.append(
            (
                row["issue_id"],
                row["subject"],
                row["title"],
                row["query_text"],
                row["summary"],
                json.dumps(st_list, ensure_ascii=False),
                json.dumps(kw_list, ensure_ascii=False),
                row["note_excerpt"],
                row["note_source"],
                row["has_user_note"],
                row["weight"],
                row["origin"],
                now_iso,
            )
        )
        for st in st_list:
            sp = _split_statute_pair(st)
            if sp:
                lw, art, canon = sp
                covered_statutes.add(canon)
                sim_rows.append((lw, art, canon, row["issue_id"], row["weight"], row["has_user_note"]))
        search_src = f"{row['subject']} {row['title']} {' '.join(st_list)} {' '.join(kw_list)} {row['note_excerpt'][:300]}"
        fts_rows.append(
            (
                row["issue_id"],
                row["subject"],
                row["title"],
                " ".join(st_list),
                row["note_excerpt"][:500],
                _extract_cjk_search_tokens(search_src, max_tokens=200),
            )
        )

    conn.executemany(
        """
        INSERT INTO issues_catalog (
            issue_id, subject, title, query_text, summary,
            statutes_json, keywords_json, note_excerpt, note_source,
            has_user_note, weight, origin, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        cat_rows,
    )
    conn.executemany(
        """
        INSERT OR IGNORE INTO statute_issues_map (
            law_name, article_no, canonical_statute, issue_id, relevance, has_user_note
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        sim_rows,
    )
    conn.executemany(
        "INSERT INTO issues_fts (issue_id, subject, title, statutes_text, note_excerpt, search_tokens) VALUES (?, ?, ?, ?, ?, ?)",
        fts_rows,
    )
    conn.commit()
    return {
        "total_issues": len(catalog),
        "issues_with_user_notes": with_note_count,
        "new_note_issues": new_note_issues,
        "matched_note_sections": matched_note_sections,
        "fused_note_files": len(fused_note_files),
        "total_notes_scanned": len(notes),
        "covered_statutes": len(covered_statutes),
        "statute_issue_links": len(sim_rows),
    }


def _extract_core_holding_segment(text: str) -> str:
    """抽取裁判「本院之判斷 / 兩造爭執事項 / 得心證之理由 / 主文」核心段，降低起訴狀抄錄干擾。"""
    if not text:
        return ""
    s = str(text)
    for marker in ("本院之判斷", "本院判斷", "得心證之理由", "兩造爭執事項", "爭執事項", "裁判要旨", "理 由", "理由"):
        idx = s.find(marker)
        if 0 <= idx < len(s) - 60:
            return s[idx: idx + 3200].strip()
    return s[:3000].strip()


def _detect_stance_cluster(holding_seg: str, court: str = "", auth_score: float = 40.0) -> str:
    """從裁判理由核心段判定見解立場分群 (`stance_cluster`)。"""
    t = holding_seg[:1800]
    if auth_score >= 100 or "憲法" in court or "大法官" in court:
        if any(m in t for m in _STANCE_UNCONST_MARKERS):
            return "違憲審查／宣告違憲或限期失效"
        if any(m in t for m in _STANCE_CONST_MARKERS):
            return "違憲審查／合憲或警告性解釋"
        return "憲法實務指標見解"
    if any(m in t for m in _STANCE_BAL_MARKERS):
        return "折衷說／個案利益衡量"
    aff_hits = sum(1 for m in _STANCE_AFFIRM_MARKERS if m in t)
    den_hits = sum(1 for m in _STANCE_DENY_MARKERS if m in t)
    if aff_hits > den_hits and aff_hits >= 1:
        return "肯定說／認成立或具請求權"
    if den_hits > aff_hits and den_hits >= 1:
        return "否定說／認不成立或阻卻效力"
    return "主流實務見解"


def _extract_doctrinal_quote(core_seg: str, official_holding: str = "") -> str:
    """產生 60~140 字精華裁判要旨／金句（優先採用官方裁判要旨並去重程序套語）。"""
    def _dedup_sentences(txt: str) -> str:
        parts = [p.strip() for p in re.split(r"(?<=[。！？])", txt) if p.strip()]
        seen_p: Set[str] = set()
        out_p: List[str] = []
        for p in parts:
            if p not in seen_p:
                seen_p.add(p)
                out_p.append(p)
        return " ".join(out_p).strip()

    oh = re.sub(r"\s+", " ", str(official_holding or "")).strip()
    oh = _dedup_sentences(oh)
    is_oh_trivial = (not oh) or len(oh) < 25 or (
        ("不受理" in oh or "駁回" in oh) and len(oh) <= 45 and "按" not in oh and "惟" not in oh
    )
    if oh and not is_oh_trivial:
        return oh[:140]
    cleaned = _dedup_sentences(re.sub(r"\s+", " ", str(core_seg or "")).strip())
    if not cleaned:
        return oh[:120]
    # 優先擷取「按……」「惟……」法理段
    m = re.search(r"((?:次?按|惟|查|蓋|要之)[^。]{25,135}。)", cleaned)
    if m:
        return m.group(1).strip()
    sents = [x.strip() for x in cleaned.split("。") if len(x.strip()) >= 20]
    if sents:
        return (sents[0] + "。")[:140]
    return (oh or cleaned)[:120]


def _compute_authority_score(court: str, level: str = "", category: str = "", is_ref_worthy: int = 0) -> float:
    """計算審級／官方地位權威分數（100 > 95 > 90 > 80 > 60 > 40）。"""
    c = f"{court} {level} {category}"
    if "憲法" in c or "釋字" in c or "大法官" in c or "CONSTITUTIONAL" in c:
        return 100.0
    if "大法庭" in c or "聯席會議" in c or "決議" in c or "GRAND_BENCH" in c:
        return 95.0
    if is_ref_worthy:
        return 90.0
    if "最高法院" in c or "最高行政法院" in c or "懲戒法院" in c or "判例" in c:
        return 80.0
    if "高等" in c or "智慧財產" in c or "智商" in c:
        return 60.0
    return 40.0


def _infer_subject(court_or_subj: str, statutes: List[str], issue_subj: str = "") -> str:
    if issue_subj and issue_subj not in ("綜合實務", ""):
        return issue_subj
    for st in statutes:
        if st.startswith("民法"):
            return "民事法"
        if st.startswith("刑法"):
            return "刑事法"
        if st.startswith(("民事訴訟法", "家事事件法", "強制執行法")):
            return "民事訴訟法"
        if st.startswith("刑事訴訟法"):
            return "刑事訴訟法"
        if st.startswith(("行政", "訴願法", "國家賠償法", "稅捐")):
            return "行政法"
        if st.startswith(("中華民國憲法", "憲法")):
            return "憲法"
        if st.startswith(("公司法", "證券交易法", "保險法", "票據法")):
            return "商事法"
    return court_or_subj or "實務裁判"


def _load_inverted_issue_index(conn: sqlite3.Connection) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, List[str]], Dict[str, List[str]]]:
    """從 `issues_catalog` 與 `statute_issues_map` 載入記憶體倒排表以支援百萬級毫秒分類。"""
    issues: Dict[str, Dict[str, Any]] = {}
    stat_to_iids: Dict[str, List[str]] = defaultdict(list)
    kw_to_iids: Dict[str, List[str]] = defaultdict(list)
    for r in conn.execute("SELECT issue_id, subject, title, statutes_json, keywords_json, weight, has_user_note, origin FROM issues_catalog").fetchall():
        iid = str(r["issue_id"])
        title = str(r["title"] or "").strip()
        if _NOISY_ISSUE_TITLE_RE.match(title):
            continue
        stats = json.loads(r["statutes_json"] or "[]")
        kws = json.loads(r["keywords_json"] or "[]")
        origin = str(r["origin"] or "CORE")
        issues[iid] = {
            "issue_id": iid,
            "subject": str(r["subject"] or ""),
            "title": title,
            "statutes": stats,
            "keywords": kws,
            "weight": float(r["weight"] or 1.0),
            "has_user_note": int(r["has_user_note"] or 0),
            "origin": origin,
        }
        for kw in kws:
            if len(kw) >= 2:
                kw_to_iids[kw].append(iid)
    for r in conn.execute("SELECT canonical_statute, issue_id FROM statute_issues_map ORDER BY has_user_note DESC, relevance DESC").fetchall():
        iid = str(r[1])
        if iid in issues:
            stat_to_iids[str(r[0])].append(iid)
    kw_to_iids = {k: v for k, v in kw_to_iids.items() if len(v) <= 80}
    return issues, stat_to_iids, kw_to_iids


def classify_and_score_corpus(
    *,
    db_path: Optional[Path] = None,
    include_1m_db: bool = True,
    max_1m_rows: Optional[int] = None,
    chunk_size: int = 50000,
    resume: bool = True,
    llm_verify: bool = False,
    max_llm_items: int = 25,
    audit_sample_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    非破壞式串流全庫裁判，完成「全保留、全分類、多維打分」寫入 `judgment_issue_labels` 與 `labeled_judgments_fts`。
    """
    t_start = time.time()
    target_db = Path(db_path) if db_path else get_statute_issue_db_path()
    # 先確保目標 DB 已初始化
    base_conn = open_issue_index_db(target_db)
    init_statute_issue_index_schema(base_conn)
    base_conn.close()

    # 若目標 DB 位於 Google Drive / OneDrive 等雲端同步目錄，先複製到本機高速暫存寫入再原子替換，提速 20 倍以上
    use_staging = _is_cloud_sync_path(target_db) and target_db.exists()
    stage_db = Path(tempfile.gettempdir()) / f"lawexam_label_stage_{os.getpid()}.db" if use_staging else target_db
    if use_staging:
        shutil.copy2(str(target_db), str(stage_db))
        conn = sqlite3.connect(str(stage_db), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 60000;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = OFF;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        conn.execute("PRAGMA cache_size = -131072;")
    else:
        conn = open_issue_index_db(stage_db)
        init_statute_issue_index_schema(conn)

    if not resume:
        conn.execute("DELETE FROM judgment_issue_labels")
        conn.execute("DELETE FROM labeled_judgments_fts")
        conn.execute("DELETE FROM label_sync_checkpoints")
        conn.commit()

    issues, stat_to_iids, kw_to_iids = _load_inverted_issue_index(conn)
    if not issues:
        build_and_fuse_issues_catalog(conn)
        issues, stat_to_iids, kw_to_iids = _load_inverted_issue_index(conn)

    ref_map = get_reference_lookup_map(stage_db)

    # 先從既有被引用次數 (`history_cases`) 與 `reference_judgments` 建立中心性預計算表
    cit_boost: Dict[str, int] = defaultdict(int)
    for nk, rinfo in ref_map.items():
        cit_boost[nk] += 8 if rinfo.get("authority_tier", 90) >= 95 else 5

    label_batch: List[Tuple[Any, ...]] = []
    seen_unique_keys: Set[Tuple[str, str, str]] = set()
    if resume:
        # 既有已標註鍵，避免重覆寫入
        for r in conn.execute("SELECT norm_key, canonical_statute, issue_id FROM judgment_issue_labels").fetchall():
            seen_unique_keys.add((str(r[0]), str(r[1]), str(r[2])))

    total_judgments_scanned = 0
    total_labels_written = 0
    _date_cache: Dict[str, str] = {}
    _law_cache: Dict[str, str] = {}
    _court_family_cache: Dict[str, str] = {}
    _chunk_seen_nks: Set[str] = set()

    def _fast_iso_date(raw_dt: str) -> str:
        cached = _date_cache.get(raw_dt)
        if cached is not None:
            return cached
        val = roc_to_iso_date(raw_dt)
        if len(_date_cache) < 20000:
            _date_cache[raw_dt] = val
        return val

    def _fast_norm_law(lw: str) -> str:
        cached = _law_cache.get(lw)
        if cached is not None:
            return cached
        val = normalize_law_name(lw)
        if len(_law_cache) < 5000:
            _law_cache[lw] = val
        return val

    def _fast_laws(laws_raw: str, clean_hint: str, core_seg: str, ref_stats: List[str]) -> List[str]:
        out: List[str] = list(ref_stats)
        seen_s: Set[str] = set(ref_stats)
        if laws_raw and "第" in laws_raw:
            for lw_raw, art_no in _FAST_LAW_SPLIT_RE.findall(laws_raw):
                lw_clean = lw_raw.lstrip("、，,;； \t\r\n")
                if not lw_clean:
                    continue
                canon = f"{_fast_norm_law(lw_clean)}第{art_no}條"
                if canon not in seen_s:
                    seen_s.add(canon)
                    out.append(canon)
                    if len(out) >= 12:
                        return out
        if not out and ("第" in clean_hint or "第" in core_seg[:500]):
            for canon in extract_related_statutes(f"{laws_raw} {clean_hint} {core_seg[:500]}", limit=12):
                if canon not in seen_s:
                    seen_s.add(canon)
                    out.append(canon)
        return out[:12]

    def _flush_batches(to_tmp_1m: bool = False) -> int:
        nonlocal label_batch, total_labels_written
        if not label_batch:
            return 0
        if to_tmp_1m:
            conn.executemany(
                """
                INSERT INTO _tmp_1m_labels (
                    jid, norm_key, case_id, court, case_date, law_name, article_no,
                    canonical_statute, issue_id, authority_score, holding_score,
                    is_substantive_holding, is_reference_worthy, citation_count,
                    final_rank_score, stance_cluster, holding_quote, subject, source_db
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                label_batch,
            )
        else:
            conn.executemany(
                """
                INSERT INTO judgment_issue_labels (
                    jid, norm_key, case_id, court, case_date, law_name, article_no,
                    canonical_statute, issue_id, authority_score, holding_score,
                    is_substantive_holding, is_reference_worthy, citation_count,
                    final_rank_score, stance_cluster, holding_quote, subject, source_db
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(norm_key, canonical_statute, issue_id) DO UPDATE SET
                    authority_score = MAX(judgment_issue_labels.authority_score, excluded.authority_score),
                    holding_score = MAX(judgment_issue_labels.holding_score, excluded.holding_score),
                    is_substantive_holding = MAX(judgment_issue_labels.is_substantive_holding, excluded.is_substantive_holding),
                    is_reference_worthy = MAX(judgment_issue_labels.is_reference_worthy, excluded.is_reference_worthy),
                    citation_count = MAX(judgment_issue_labels.citation_count, excluded.citation_count),
                    final_rank_score = MAX(judgment_issue_labels.final_rank_score, excluded.final_rank_score),
                    holding_quote = CASE WHEN length(excluded.holding_quote) > length(judgment_issue_labels.holding_quote) THEN excluded.holding_quote ELSE judgment_issue_labels.holding_quote END
                """,
                label_batch,
            )
        conn.commit()
        n = len(label_batch)
        total_labels_written += n
        label_batch.clear()
        return n

    def _score_and_enqueue(
        *,
        jid: str,
        case_id: str,
        court: str,
        case_date_raw: str,
        level: str,
        category: str,
        laws_raw: str,
        issue_hint: str,
        holding_raw: str,
        source_db: str,
        history_raw: str = "",
        norm_key_override: str = "",
        skip_fts_row: bool = False,
    ) -> None:
        nonlocal total_judgments_scanned
        total_judgments_scanned += 1
        nk = norm_key_override or normalize_case_key(case_id or jid, court_hint=court)
        if skip_fts_row and nk in _chunk_seen_nks and nk not in ref_map:
            return
        ref_info = ref_map.get(nk)
        is_ref = 1 if ref_info else 0
        official_hold = str(ref_info.get("official_holding") or "") if ref_info else ""
        ref_stats = list(ref_info.get("related_statutes") or []) if ref_info else []

        clean_hint = _ISSUE_BOILERPLATE_RE.sub("", issue_hint).strip() if issue_hint else ""
        if not official_hold and not laws_raw and len(holding_raw) < 40 and len(clean_hint) < 6 and not ref_stats:
            return

        iso_date = _fast_iso_date(case_date_raw)
        raw_combo = f"{official_hold}\n{holding_raw}" if official_hold else holding_raw
        core_seg = _extract_core_holding_segment(raw_combo)
        if len(core_seg) < 15 and not ref_stats and not laws_raw and not clean_hint:
            return

        auth_score = _compute_authority_score(court, level=level, category=category, is_ref_worthy=is_ref)
        if ref_info:
            auth_score = max(auth_score, float(ref_info.get("authority_tier", 90)))

        # 結合結構化法條快速正規化（微秒級）與備援正則
        statutes = _fast_laws(laws_raw, clean_hint, core_seg, ref_stats)

        # 選取 Top 候選爭點：同時結合「法條命中」與「關鍵詞語意重疊」及來源可信度，避免單純按法條位置錯配跨科筆記
        cand_scores: Dict[str, Tuple[float, str]] = {}
        match_window = f"{clean_hint} {core_seg[:700]}"
        for st in statutes:
            iids = stat_to_iids.get(st)
            if not iids:
                continue
            in_core = (st in core_seg) or (st in official_hold)
            base_st = 32.0 if in_core else 18.0
            st_law = st.split("第")[0]
            for iid in iids[:10]:
                iss_obj = issues.get(iid)
                if not iss_obj:
                    continue
                kw_hits_cand = sum(1 for kw in iss_obj["keywords"][:5] if kw in match_window)
                # 個人筆記專屬節點需具備關鍵詞交集，避免高頻憲法/訴訟法條誤掛冷門筆記；CORE 爭點給予精準加權
                origin_adj = (
                    (14.0 if iss_obj["origin"] in ("CORE", "TAXONOMY", "CURATED") else 0.0)
                    + (16.0 * kw_hits_cand)
                    - (26.0 if (iss_obj["origin"] == "USER_NOTE" and kw_hits_cand == 0) else 0.0)
                )
                if st_law == "中華民國憲法" and any(k in iss_obj["title"] for k in ("刑法 第", "民法 第", "強制抽血")):
                    origin_adj -= 30.0
                prev_s, _ = cand_scores.get(iid, (0.0, st))
                cand_scores[iid] = (prev_s + base_st + origin_adj, st)

        # 僅在候選不足且（高審級或尚未命中任何法條爭點）時補掃 2/3 字視窗，大幅提升百萬級吞吐量
        need_kw_fallback = (len(cand_scores) < 2 and auth_score >= 60.0) or (len(cand_scores) == 0 and len(statutes) <= 2)
        if need_kw_fallback and (len(clean_hint) >= 4 or len(core_seg) >= 45):
            search_txt = f"{clean_hint} {core_seg[:280]}"
            seen_toks: Set[str] = set()
            for chunk in re.findall(r"[\u4e00-\u9fff]{2,16}", search_txt):
                c_len = len(chunk)
                for sz in (2, 3):
                    if c_len < sz:
                        continue
                    for pos in range(c_len - sz + 1):
                        tok = chunk[pos: pos + sz]
                        if tok in seen_toks:
                            continue
                        seen_toks.add(tok)
                        iids = kw_to_iids.get(tok)
                        if iids:
                            sc_add = 16.0 if sz >= 3 else 11.0
                            for iid in iids[:3]:
                                prev_s, prev_st = cand_scores.get(iid, (0.0, ""))
                                cand_scores[iid] = (prev_s + sc_add, prev_st)

        if not cand_scores:
            return

        if skip_fts_row:
            _chunk_seen_nks.add(nk)
            if len(_chunk_seen_nks) > 150000:
                _chunk_seen_nks.clear()

        top_cap = (1 if auth_score < 60.0 else 2) if source_db == "1m_index" else 4
        top_cands = sorted(cand_scores.items(), key=lambda x: x[1][0], reverse=True)[:top_cap]
        stance = _detect_stance_cluster(core_seg, court=court, auth_score=auth_score)
        quote = _extract_doctrinal_quote(core_seg, official_holding=official_hold)
        is_proc_dismiss = (
            ("憲裁字" in case_id or "不受理" in quote or len(quote) <= 24)
            and ("本件不受理" in quote or "聲請不受理" in quote or "上訴駁回" in quote)
            and "按" not in quote
        )
        cit_cnt = cit_boost.get(nk, 0) + (2 if history_raw and len(history_raw) > 5 else 0)

        for iid, (raw_match, matched_stat) in top_cands:
            iss = issues.get(iid)
            if not iss:
                continue
            kw_hits = sum(1 for kw in iss["keywords"][:8] if kw in core_seg)
            holding_sc = min(100.0, max(10.0, raw_match) + kw_hits * 15.0 + (20.0 if (official_hold and not is_proc_dismiss) else 0.0))
            if is_proc_dismiss:
                holding_sc = min(holding_sc, 32.0)
            is_substantive = 0 if is_proc_dismiss else (1 if (holding_sc >= 45.0 or (official_hold and not is_proc_dismiss) or kw_hits >= 2) else 0)
            canon_st = matched_stat or (iss["statutes"][0] if iss["statutes"] else (statutes[0] if statutes else "綜合爭點"))
            sp = _split_statute_pair(canon_st)
            lw, art = (sp[0], sp[1]) if sp else ("", "")
            final_sc = round(
                0.42 * auth_score
                + 0.35 * holding_sc
                + 12.0 * math.log1p(cit_cnt)
                + (10.0 if is_ref else 0.0)
                + (5.0 if is_substantive else 0.0)
                + 3.0 * min(iss["weight"], 4.0),
                3,
            )
            if not skip_fts_row:
                uniq = (nk, canon_st, iid)
                if uniq in seen_unique_keys:
                    continue
                seen_unique_keys.add(uniq)
            subj = _infer_subject(court, [canon_st], iss["subject"])
            label_batch.append(
                (
                    jid or case_id,
                    nk,
                    case_id,
                    court,
                    iso_date,
                    lw,
                    art,
                    canon_st,
                    iid,
                    auth_score,
                    round(holding_sc, 2),
                    is_substantive,
                    is_ref,
                    cit_cnt,
                    final_sc,
                    stance,
                    quote,
                    subj,
                    source_db,
                )
            )

        if len(label_batch) >= 50000:
            _flush_batches(to_tmp_1m=skip_fts_row)

    # 來源 0：官方 reference_judgments 直接確保 100% 入標（含本機尚缺的最新版）
    for nk, rinfo in ref_map.items():
        if not rinfo.get("official_holding"):
            continue
        _score_and_enqueue(
            jid=rinfo["case_no"],
            case_id=rinfo["case_no"],
            court=parse_case_components(rinfo["case_no"])["court"],
            case_date_raw="",
            level="具參考價值",
            category=rinfo.get("source_name", ""),
            laws_raw=" ".join(rinfo.get("related_statutes") or []),
            issue_hint="",
            holding_raw=rinfo["official_holding"],
            source_db="reference_judgments",
        )

    # 來源 1：judicial_authority.db (`authority_records` + `precedents`)
    auth_db = Path(DATA_DIR) / "judicial_authority.db"
    if auth_db.exists():
        ac = sqlite3.connect(str(auth_db), timeout=30.0)
        try:
            for cid, cat, sub_t, cno, dt, court, title, hold, reas, laws in ac.execute(
                "SELECT id, category, sub_type, case_no, date, court, title, holding, reasoning, laws_cited FROM authority_records"
            ).fetchall():
                _score_and_enqueue(
                    jid=str(cid),
                    case_id=str(cno or cid),
                    court=str(court or "憲法法庭"),
                    case_date_raw=str(dt or ""),
                    level=str(sub_t or ""),
                    category=str(cat or ""),
                    laws_raw=str(laws or ""),
                    issue_hint=str(title or ""),
                    holding_raw=f"{hold or ''}\n{str(reas or '')[:2200]}",
                    source_db="authority_records",
                )
            for pid, sys_t, dt, hold, laws, cno, court, title, reas in ac.execute(
                "SELECT precedent_id, sys_type, date, holding, laws_cited, case_no, court, title, reasoning FROM precedents"
            ).fetchall():
                _score_and_enqueue(
                    jid=str(pid),
                    case_id=str(cno or pid),
                    court=str(court or f"最高法院({sys_t or ''})"),
                    case_date_raw=str(dt or ""),
                    level="最高法院判例",
                    category=str(sys_t or ""),
                    laws_raw=str(laws or ""),
                    issue_hint=str(title or ""),
                    holding_raw=f"{hold or ''}\n{str(reas or '')[:1800]}",
                    source_db="precedents",
                )
        finally:
            ac.close()
    _flush_batches()
    logger.info("[authority+precedents] done | scanned=%d labels=%d", total_judgments_scanned, total_labels_written)

    # 來源 2：judicial_exam_core.db (`judgments_meta`)
    core_db = Path(DATA_DIR) / "judicial_exam_core.db"
    if not core_db.exists():
        core_db = BASE_DIR / "data" / "judicial_exam_core.db"
    if core_db.exists():
        cc = sqlite3.connect(str(core_db), timeout=30.0)
        try:
            for cid, jid, court, lvl, ctype, dt, title, laws, iss_h, hold, h_cases in cc.execute(
                "SELECT case_id, jid, court, level, case_type, date, title, laws_cited, issue, holding_preview, history_cases FROM judgments_meta"
            ).fetchall():
                _score_and_enqueue(
                    jid=str(jid or cid),
                    case_id=str(cid),
                    court=str(court or ""),
                    case_date_raw=str(dt or ""),
                    level=str(lvl or ""),
                    category=str(ctype or ""),
                    laws_raw=str(laws or ""),
                    issue_hint=f"{title or ''} {iss_h or ''}",
                    holding_raw=str(hold or ""),
                    source_db="exam_core",
                    history_raw=str(h_cases or ""),
                )
        finally:
            cc.close()
    _flush_batches()
    logger.info("[exam_core] done | scanned=%d labels=%d", total_judgments_scanned, total_labels_written)

    # 來源 3：judicial_1m_index.db (`judgments_meta` 流式 rowid 分塊，無索引寫入暫存表 + 批次合併 + 延後建置索引與 FTS5)
    db_1m = Path(JUDICIAL_1M_DIR) / "judicial_1m_index.db"
    if include_1m_db and db_1m.exists():
        # 清空大 Python 集合釋放記憶體；改用無索引暫存表 _tmp_1m_labels 消除寫入時 B-tree 碰撞
        seen_unique_keys.clear()
        conn.executescript(
            """
            DROP INDEX IF EXISTS idx_jil_stat_rank;
            DROP INDEX IF EXISTS idx_jil_issue_stance_date;
            DROP INDEX IF EXISTS idx_jil_norm_key;
            DROP INDEX IF EXISTS idx_jil_ref_auth;
            CREATE TEMP TABLE IF NOT EXISTS _tmp_1m_labels (
                jid TEXT, norm_key TEXT, case_id TEXT, court TEXT, case_date TEXT,
                law_name TEXT, article_no TEXT, canonical_statute TEXT, issue_id TEXT,
                authority_score REAL, holding_score REAL, is_substantive_holding INTEGER,
                is_reference_worthy INTEGER, citation_count INTEGER, final_rank_score REAL,
                stance_cluster TEXT, holding_quote TEXT, subject TEXT, source_db TEXT
            );
            DELETE FROM _tmp_1m_labels;
            """
        )
        ck_row = conn.execute(
            "SELECT last_rowid, status FROM label_sync_checkpoints WHERE source_key='1m_index'"
        ).fetchone()
        start_rowid = int(ck_row[0]) if (resume and ck_row and ck_row[1] != "done") else 0
        mc = sqlite3.connect(str(db_1m), timeout=30.0)
        mc.execute("PRAGMA cache_size = -131072;")
        try:
            max_rowid = mc.execute("SELECT COALESCE(MAX(rowid), 0) FROM judgments_meta").fetchone()[0]
            processed_1m = 0
            cur_rid = start_rowid
            step_size = max(chunk_size, 200000)
            while cur_rid < max_rowid:
                if max_1m_rows is not None and processed_1m >= max_1m_rows:
                    break
                end_rid = cur_rid + step_size
                rows_chunk = mc.execute(
                    """
                    SELECT rowid, case_id, jid, court, level, case_type, jud_year, jud_word, jud_no, date, title, laws_cited, issue, substr(holding_preview, 1, 900)
                    FROM judgments_meta
                    WHERE rowid > ? AND rowid <= ?
                    """,
                    (cur_rid, end_rid),
                ).fetchall()
                for _rid, cid, jid, court, lvl, ctype, jyr, jwd, jno, dt, title, laws, iss_h, hold in rows_chunk:
                    processed_1m += 1
                    c_str = str(court or "")
                    fast_nk = ""
                    if jwd == "釋字" and jno:
                        fast_nk = f"釋字::{jno}"
                    elif jyr and jwd and jno:
                        cf = _court_family_cache.get(c_str)
                        if cf is None:
                            cf = canonical_court_family(c_str)
                            if len(_court_family_cache) < 200:
                                _court_family_cache[c_str] = cf
                        fast_nk = f"{cf}:{jyr}:{jwd}:{jno}"
                    _score_and_enqueue(
                        jid=str(jid or cid),
                        case_id=str(cid),
                        court=c_str,
                        case_date_raw=str(dt or ""),
                        level=str(lvl or ""),
                        category=str(ctype or ""),
                        laws_raw=str(laws or ""),
                        issue_hint=f"{title or ''} {iss_h or ''}" if (title or iss_h) else "",
                        holding_raw=str(hold or ""),
                        source_db="1m_index",
                        history_raw="",
                        norm_key_override=fast_nk,
                        skip_fts_row=True,
                    )
                    if max_1m_rows is not None and processed_1m >= max_1m_rows:
                        break
                _flush_batches(to_tmp_1m=True)
                cur_rid = end_rid
                status_now = "done" if cur_rid >= max_rowid else "in_progress"
                logger.info(
                    "[1m_index] rowid %d/%d | scanned=%d labels=%d status=%s",
                    cur_rid,
                    max_rowid,
                    total_judgments_scanned,
                    total_labels_written,
                    status_now,
                )
                conn.execute(
                    """
                    INSERT INTO label_sync_checkpoints (source_key, last_rowid, processed_judgments, written_labels, status, updated_at)
                    VALUES ('1m_index', ?, ?, ?, ?, ?)
                    ON CONFLICT(source_key) DO UPDATE SET
                        last_rowid=excluded.last_rowid,
                        processed_judgments=label_sync_checkpoints.processed_judgments + excluded.processed_judgments,
                        written_labels=label_sync_checkpoints.written_labels + excluded.written_labels,
                        status=excluded.status,
                        updated_at=excluded.updated_at
                    """,
                    (cur_rid, len(rows_chunk), total_labels_written, status_now, datetime.now(timezone.utc).isoformat(timespec="seconds")),
                )
                conn.commit()
        finally:
            mc.close()

        # 批次由無索引暫存表去重合併回主表，並重建全部 4 組 B-tree 索引
        logger.info("[1m_index] merging _tmp_1m_labels & rebuilding secondary indexes...")
        conn.execute(
            """
            INSERT OR IGNORE INTO judgment_issue_labels (
                jid, norm_key, case_id, court, case_date, law_name, article_no,
                canonical_statute, issue_id, authority_score, holding_score,
                is_substantive_holding, is_reference_worthy, citation_count,
                final_rank_score, stance_cluster, holding_quote, subject, source_db
            )
            SELECT
                jid, norm_key, case_id, court, case_date, law_name, article_no,
                canonical_statute, issue_id, authority_score, holding_score,
                is_substantive_holding, is_reference_worthy, citation_count,
                final_rank_score, stance_cluster, holding_quote, subject, source_db
            FROM _tmp_1m_labels
            """
        )
        conn.execute("DROP TABLE IF EXISTS _tmp_1m_labels;")
        conn.commit()
        conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_jil_stat_rank ON judgment_issue_labels(canonical_statute, issue_id, final_rank_score DESC);
            CREATE INDEX IF NOT EXISTS idx_jil_issue_stance_date ON judgment_issue_labels(issue_id, stance_cluster, case_date);
            CREATE INDEX IF NOT EXISTS idx_jil_norm_key ON judgment_issue_labels(norm_key);
            CREATE INDEX IF NOT EXISTS idx_jil_ref_auth ON judgment_issue_labels(is_reference_worthy DESC, authority_score DESC, final_rank_score DESC);
            """
        )

    _flush_batches()

    # 統一批次建置雙向裁判 FTS5 索引（全納權威庫／核心精華庫 + Top 250,000 1M 高訊號唯一裁判）
    logger.info("[FTS5] building labeled_judgments_fts index...")
    conn.execute("DELETE FROM labeled_judgments_fts;")
    fts_rows_src = conn.execute(
        """
        SELECT norm_key, case_id, court, case_date, canonical_statute, issue_id, subject, stance_cluster, holding_quote
        FROM judgment_issue_labels
        WHERE source_db != '1m_index'
        """
    ).fetchall()
    fts_rows_1m = conn.execute(
        """
        SELECT norm_key, case_id, court, case_date, canonical_statute, issue_id, subject, stance_cluster, holding_quote
        FROM judgment_issue_labels
        WHERE source_db = '1m_index'
        GROUP BY norm_key
        ORDER BY is_reference_worthy DESC, authority_score DESC, final_rank_score DESC
        LIMIT 250000
        """
    ).fetchall()
    seen_fts_keys: Set[Tuple[str, str, str]] = set()
    fts_fill: List[Tuple[Any, ...]] = []
    for r in list(fts_rows_src) + list(fts_rows_1m):
        fk = (str(r[0]), str(r[4]), str(r[5]))
        if fk in seen_fts_keys:
            continue
        seen_fts_keys.add(fk)
        fts_fill.append(
            (
                r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8],
                _extract_cjk_search_tokens(f"{r[1]} {r[4]} {r[7]} {r[8][:45]}", max_tokens=40),
            )
        )
    for fi in range(0, len(fts_fill), 25000):
        conn.executemany(
            "INSERT INTO labeled_judgments_fts (norm_key, case_id, court, case_date, canonical_statute, issue_id, subject, stance_cluster, holding_quote, search_tokens) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            fts_fill[fi: fi + 25000],
        )
        conn.commit()
    logger.info("[FTS5] indexed %d unique high-signal judgments.", len(fts_fill))

    llm_checked = 0
    if llm_verify:
        llm_checked = verify_top_labels_with_llm(conn, max_items=max_llm_items)

    # 產生隨機 50 篇抽檢表
    audit_path = audit_sample_path or (Path(DATA_DIR) / "label_audit_sample_50.md")
    generate_audit_sample_report(conn, audit_path, sample_size=50)

    total_db_labels = conn.execute("SELECT COUNT(*) FROM judgment_issue_labels").fetchone()[0]
    unique_judgments = conn.execute("SELECT COUNT(DISTINCT norm_key) FROM judgment_issue_labels").fetchone()[0]
    if use_staging:
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        except sqlite3.Error as _exc:
            logger.debug("wal checkpoint skipped: %s", _exc)
    conn.close()

    if use_staging:
        tmp_dst = target_db.with_name(f"{target_db.name}.tmp")
        shutil.copy2(str(stage_db), str(tmp_dst))
        os.replace(str(tmp_dst), str(target_db))
        for ext in ("", "-wal", "-shm"):
            p_clean = Path(str(stage_db) + ext)
            try:
                p_clean.unlink(missing_ok=True)
            except OSError as _exc:
                logger.debug("temp cleanup skipped: %s", _exc)

    return {
        "judgments_scanned": total_judgments_scanned,
        "labels_written_this_run": total_labels_written,
        "total_labels_in_db": int(total_db_labels),
        "unique_judgments_labeled": int(unique_judgments),
        "llm_verified": llm_checked,
        "audit_report": str(audit_path),
        "elapsed_sec": round(time.time() - t_start, 2),
    }


def verify_top_labels_with_llm(conn: sqlite3.Connection, max_items: int = 25) -> int:
    """使用 Gemini API（若 `.env` 具備可用 Key）複審具參考價值與高權威裁判之實質涵攝與爭點金句。"""
    api_key = get_gemini_api_key()
    if not api_key:
        logger.info("--llm-verify skipped cleanly: GEMINI_API_KEY not configured.")
        return 0
    try:
        from google import genai
    except ImportError as exc:
        logger.warning("--llm-verify unavailable (google-genai missing): %s", exc)
        return 0

    rows = conn.execute(
        """
        SELECT l.label_id, l.case_id, l.canonical_statute, l.holding_quote, c.title
        FROM judgment_issue_labels l
        LEFT JOIN issues_catalog c ON l.issue_id = c.issue_id
        WHERE l.llm_verified = 0 AND (l.is_reference_worthy = 1 OR l.authority_score >= 90)
        ORDER BY l.authority_score DESC, l.final_rank_score DESC
        LIMIT ?
        """,
        (max_items,),
    ).fetchall()
    if not rows:
        return 0

    client = genai.Client(api_key=api_key)
    verified = 0
    for r in rows:
        prompt = (
            f"請審查台灣裁判摘要與候選爭點是否實質論及該爭點，並以嚴格 JSON 回覆 "
            f'{{"is_substantive": true/false, "stance": "見解立場(10字內)", "quote": "60-100字裁判法理金句"}}：\n'
            f"案號：{r['case_id']}\n法條：{r['canonical_statute']}\n爭點：{r['title']}\n摘要：{r['holding_quote']}"
        )
        try:
            resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
            raw_txt = str(getattr(resp, "text", "") or "")
            m = re.search(r"\{[\s\S]*\}", raw_txt)
            if m:
                data = json.loads(m.group(0))
                is_sub = 1 if data.get("is_substantive", True) else 0
                stance = str(data.get("stance") or "").strip()[:30]
                quote = str(data.get("quote") or "").strip()[:140]
                conn.execute(
                    """
                    UPDATE judgment_issue_labels
                    SET is_substantive_holding = ?,
                        stance_cluster = CASE WHEN length(?) > 0 THEN ? ELSE stance_cluster END,
                        holding_quote = CASE WHEN length(?) >= 30 THEN ? ELSE holding_quote END,
                        llm_verified = 1
                    WHERE label_id = ?
                    """,
                    (is_sub, stance, stance, quote, quote, r["label_id"]),
                )
                verified += 1
        except Exception as exc:
            logger.warning("LLM verify failed for %s: %s", r["case_id"], exc)
    conn.commit()
    return verified


def generate_audit_sample_report(conn: sqlite3.Connection, out_path: Path, sample_size: int = 50) -> Path:
    """產出隨機 50 篇分層抽檢報告（涵蓋憲法／具參考價值／最高院／高院／地院）。"""
    tier_queries = [
        ("l.is_substantive_holding = 1 AND l.authority_score >= 95", 15),
        ("l.is_substantive_holding = 1 AND l.is_reference_worthy = 1 AND l.authority_score < 95", 15),
        ("l.is_substantive_holding = 1 AND l.authority_score >= 80 AND l.authority_score < 90", 10),
        ("l.is_substantive_holding = 1 AND l.authority_score >= 60 AND l.authority_score < 80", 5),
        ("l.authority_score < 60", 5),
    ]
    picked: List[Any] = []
    seen_audit_keys: Set[Tuple[str, str]] = set()
    for where_sql, quota in tier_queries:
        pool = conn.execute(
            f"""
            SELECT l.case_id, l.court, l.case_date, l.canonical_statute, c.title AS issue_title,
                   l.authority_score, l.holding_score, l.final_rank_score, l.is_reference_worthy,
                   l.is_substantive_holding, l.stance_cluster, l.holding_quote, l.source_db
            FROM judgment_issue_labels l
            LEFT JOIN issues_catalog c ON l.issue_id = c.issue_id
            WHERE {where_sql}
            ORDER BY l.final_rank_score DESC
            LIMIT 800
            """
        ).fetchall()
        chosen = random.sample(pool, min(quota, len(pool))) if len(pool) > quota else list(pool)
        for row in chosen:
            k = (str(row["case_id"]), str(row["canonical_statute"]))
            if k not in seen_audit_keys:
                seen_audit_keys.add(k)
                picked.append(row)
    if len(picked) < sample_size:
        fallback_pool = conn.execute(
            """
            SELECT l.case_id, l.court, l.case_date, l.canonical_statute, c.title AS issue_title,
                   l.authority_score, l.holding_score, l.final_rank_score, l.is_reference_worthy,
                   l.is_substantive_holding, l.stance_cluster, l.holding_quote, l.source_db
            FROM judgment_issue_labels l
            LEFT JOIN issues_catalog c ON l.issue_id = c.issue_id
            ORDER BY l.is_substantive_holding DESC, l.final_rank_score DESC
            LIMIT 1000
            """
        ).fetchall()
        for row in random.sample(fallback_pool, min(len(fallback_pool), sample_size * 2)):
            k = (str(row["case_id"]), str(row["canonical_statute"]))
            if k not in seen_audit_keys:
                seen_audit_keys.add(k)
                picked.append(row)
                if len(picked) >= sample_size:
                    break
    picked = picked[:sample_size]
    lines = [
        "# 裁判自動分類打分抽檢表 (Random 50 Audit Sample)",
        "",
        f"- 產生時間：{datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"- 抽檢筆數：{len(picked)}",
        "",
        "| # | 案號 | 權威分 | 官方參考 | 實質核心 | 見解分群 | 歸屬爭點 / 法條 | 要旨摘錄 |",
        "|---|---|---:|---:|---:|---|---|---|",
    ]
    for idx, r in enumerate(picked, 1):
        cid = str(r["case_id"] or "").replace("|", " ")
        ref_flag = "🌟" if r["is_reference_worthy"] else "-"
        sub_flag = "✅" if r["is_substantive_holding"] else "⚪"
        iss_col = f"{r['canonical_statute']}｜{str(r['issue_title'] or '')[:32]}".replace("|", " ")
        q_col = str(r["holding_quote"] or "")[:70].replace("|", " ").replace("\n", " ")
        lines.append(
            f"| {idx} | {cid} | {int(r['authority_score'])} | {ref_flag} | {sub_flag} | "
            f"{r['stance_cluster']} | {iss_col} | {q_col} |"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def pick_three_representatives_for_group(judgments: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    針對同一 `(issue_id, stance_cluster)` 判決群組，精選「具參考價值 × 最開始 × 最新」三個代表，
    其餘全數保留於 `others` 供收合展開（絕不刪減原庫）。
    """
    if not judgments:
        return {"reference_rep": None, "earliest_rep": None, "latest_rep": None, "others": [], "total_count": 0}

    def _row_key(item: Dict[str, Any]) -> str:
        return str(item.get("norm_key") or item.get("case_id") or "")

    # 1. 🌟 具參考價值／最高權威代表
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

    # 2. 🕰️ 最開始（源頭確立判決：具合法日期且最早）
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

    # 3. 🆕 最新實務見解（最新合法日期）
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
) -> Dict[str, Any]:
    """取得特定六法條文下的所有融合筆記爭點與各立場之「具參考價值／最早／最新」代表判決。"""
    p = Path(db_path) if db_path else get_statute_issue_db_path()
    norm_lw = normalize_law_name(law_name)
    norm_art = normalize_article_no(article_no)
    canon = f"{norm_lw}第{norm_art}條"
    if not p.exists():
        return {"canonical_statute": canon, "issues": [], "total_judgments": 0}

    conn = open_issue_index_db(p, readonly=True)
    try:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "statute_issues_map" not in tbls or "issues_catalog" not in tbls:
            return {"canonical_statute": canon, "issues": [], "total_judgments": 0}

        sql = """
            SELECT c.issue_id, c.subject, c.title, c.summary, c.note_excerpt, c.note_source,
                   c.has_user_note, c.weight, c.origin, m.relevance
            FROM statute_issues_map m
            JOIN issues_catalog c ON m.issue_id = c.issue_id
            WHERE (m.law_name = ? AND m.article_no = ?) OR m.canonical_statute = ?
        """
        params: List[Any] = [norm_lw, norm_art, canon]
        if only_with_notes:
            sql += " AND c.has_user_note = 1"
        sql += " ORDER BY c.has_user_note DESC, c.weight DESC, m.relevance DESC"

        issue_rows = conn.execute(sql, params).fetchall()
        kw_low = str(search_kw or "").strip().lower()
        out_issues: List[Dict[str, Any]] = []
        total_juds = 0

        for ir in issue_rows[:max(1, int(max_issues))]:
            iid = str(ir["issue_id"])
            if kw_low:
                blob = f"{ir['title']} {ir['summary']} {ir['note_excerpt']}".lower()
                if kw_low not in blob:
                    continue
            # 強制帶入 canonical_statute 以命中複合覆蓋索引 idx_jil_stat_rank(canonical_statute, issue_id, final_rank_score DESC)
            j_sql = """
                SELECT norm_key, case_id, court, case_date, authority_score, holding_score,
                       is_substantive_holding, is_reference_worthy, citation_count,
                       final_rank_score, stance_cluster, holding_quote, source_db
                FROM judgment_issue_labels
                WHERE canonical_statute = ? AND issue_id = ?
            """
            j_params: List[Any] = [canon, iid]
            if only_reference_worthy:
                j_sql += " AND is_reference_worthy = 1"
            j_sql += " ORDER BY final_rank_score DESC LIMIT ?"
            j_params.append(max(20, int(per_issue_limit)))
            j_rows = [dict(x) for x in conn.execute(j_sql, j_params).fetchall()]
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

            out_issues.append(
                {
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
                }
            )
        return {"canonical_statute": canon, "issues": out_issues, "total_judgments": total_juds}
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
    """雙向 SQLite FTS5 搜尋：同時檢索融合筆記爭點與全量標註判決，回傳毫秒級結果。"""
    p = Path(db_path) if db_path else get_statute_issue_db_path()
    if not p.exists():
        return {"issues": [], "judgments": []}
    conn = open_issue_index_db(p, readonly=True)
    try:
        fts_expr = build_fts_query_expression(query)
        st_norm = extract_related_statutes(statute_filter, limit=1)
        st_canon = st_norm[0] if st_norm else str(statute_filter or "").strip()

        issues_out: List[Dict[str, Any]] = []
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

        jud_out: List[Dict[str, Any]] = []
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
        if not fts_expr:
            j_sql += " ORDER BY l.is_reference_worthy DESC, l.authority_score DESC, l.final_rank_score DESC LIMIT ?"
        else:
            j_sql += " ORDER BY l.is_reference_worthy DESC, l.final_rank_score DESC LIMIT ?"
        j_params.append(limit)
        jud_out = [dict(r) for r in conn.execute(j_sql, j_params).fetchall()]

        return {"issues": issues_out, "judgments": jud_out}
    finally:
        conn.close()


# ==============================================================================
# 向下相容 P36 Silver JSONL 抽取 API
# ==============================================================================
def extract_structured_judgment_labels(
    full_text: str = "",
    *,
    jid: str = "",
    case_id: str = "",
    court: str = "",
    date: str = "",
    laws_cited: str = "",
    issue: str = "",
    holding_preview: str = "",
    **kwargs: Any,
) -> Dict[str, Any]:
    """從單筆裁判或全文抽取結構化爭點與請求權標籤（完整相容 P36/P37 Silver JSONL 與測試契約）。"""
    core_text = "\n".join(x for x in (full_text, issue, holding_preview, laws_cited) if x).strip()
    statutes = extract_related_statutes(core_text, limit=12)
    core_seg = _extract_core_holding_segment(full_text or holding_preview)
    quote = _extract_doctrinal_quote(core_seg)
    from fact_issue_engine import LEGAL_ISSUE_KG

    matched_issues = []
    for iid, info in LEGAL_ISSUE_KG.items():
        score = 0
        for st in info.get("statutes", []):
            if st in statutes or st in core_text:
                score += 2
        for trig in info.get("triggers", []):
            if trig in core_text:
                score += 1
        if str(iid) in core_text:
            score += 2
        if score >= 2:
            matched_issues.append({"issue_id": iid, "title": str(info.get("title") or iid), "score": score, "claims": info.get("claims", info.get("claim_order", []))})

    disputed_issues = re.findall(r"(?:\(\d+\)|[一二三四五六七八九十]、)\s*([^\n。]{6,80}[？?]?)", core_text)
    if not disputed_issues:
        disputed_issues = [m["title"] for m in matched_issues]
    precedents = re.findall(
        r"(?:最高法院|最高行政法院|憲法法庭|司法院)[^\n。]{0,24}(?:決議|大法庭裁定|判例|判決|釋字第\d+號|憲判字第\d+號)",
        core_text,
    )
    eff_cid = case_id or jid or "UNKNOWN"
    auth_sc = _compute_authority_score(court or eff_cid)
    return {
        "jid": jid or eff_cid,
        "case_id": eff_cid,
        "norm_key": normalize_case_key(eff_cid, court_hint=court),
        "court": court,
        "date": roc_to_iso_date(date),
        "statutes": statutes,
        "precedents": list(dict.fromkeys(precedents))[:8],
        "disputed_issues": disputed_issues[:8],
        "holding_segment": core_seg[:1200],
        "matched_issues": sorted(matched_issues, key=lambda x: x["score"], reverse=True)[:6],
        "is_silver_ready": bool(statutes or disputed_issues or matched_issues or len(core_seg) >= 30),
        "authority_score": auth_sc,
        "stance_cluster": _detect_stance_cluster(core_seg, court=court, auth_score=auth_sc),
        "holding_quote": quote,
    }


def batch_label_sqlite_judgments(
    db_path: str | Path,
    out_jsonl_path: str | Path,
    *,
    limit: int = 5000,
) -> Dict[str, Any]:
    """從指定 SQLite 匯出 Silver 結構化爭點標籤 JSONL（向下相容介面）。"""
    dbp = Path(db_path)
    outp = Path(out_jsonl_path)
    if not dbp.exists():
        return {"scanned": 0, "written": 0, "error": f"DB not found: {dbp}"}
    conn = sqlite3.connect(str(dbp), timeout=30.0)
    try:
        rows = conn.execute(
            "SELECT case_id, court, date, laws_cited, issue, holding_preview FROM judgments_meta LIMIT ?",
            (int(limit),),
        ).fetchall()
    finally:
        conn.close()
    outp.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with open(outp, "w", encoding="utf-8") as f:
        for cid, court, dt, laws, iss, hold in rows:
            lbl = extract_structured_judgment_labels(
                case_id=str(cid or ""),
                court=str(court or ""),
                date=str(dt or ""),
                laws_cited=str(laws or ""),
                issue=str(iss or ""),
                holding_preview=str(hold or ""),
            )
            if lbl:
                f.write(json.dumps(lbl, ensure_ascii=False) + "\n")
                written += 1
    return {"scanned": len(rows), "written": written, "output": str(outp)}


def _main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", force=True)
    parser = argparse.ArgumentParser(description="個人筆記融合與全量裁判多維分類打分管線")
    parser.add_argument("--fuse-only", action="store_true", help="僅融合個人筆記至 issues_catalog 與 statute_issues_map")
    parser.add_argument("--skip-fuse", action="store_true", help="跳過重複筆記融合，直接執行全庫分類打分")
    parser.add_argument("--no-1m", action="store_true", help="略過 1M 大庫，僅處理權威庫與核心精華庫")
    parser.add_argument("--max-1m", type=int, default=None, help="最多掃描幾筆 1M 裁判（預設全量）")
    parser.add_argument("--resume", action="store_true", default=True, help="斷點續跑（預設啟用）")
    parser.add_argument("--no-resume", action="store_false", dest="resume", help="重新覆蓋跑")
    parser.add_argument("--llm-verify", action="store_true", help="啟用 Gemini 高權威裁判複審（需設 GEMINI_API_KEY）")
    args = parser.parse_args()

    if not args.skip_fuse:
        conn = open_issue_index_db()
        try:
            fuse_res = build_and_fuse_issues_catalog(conn)
            print("FUSE_RESULT:", json.dumps(fuse_res, ensure_ascii=False, indent=2))
        finally:
            conn.close()

    if args.fuse_only:
        return

    cls_res = classify_and_score_corpus(
        include_1m_db=not args.no_1m,
        max_1m_rows=args.max_1m,
        resume=args.resume,
        llm_verify=args.llm_verify,
    )
    print("CLASSIFY_RESULT:", json.dumps(cls_res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception as _exc:
            logger.debug("stdout reconfigure skipped: %s", _exc)
    _main()
