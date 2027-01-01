# -*- coding: utf-8 -*-
"""
lawexam_mcp_server.py
=====================
標準 Model Context Protocol (MCP) JSON-RPC 2.0 Stdio Server，供 Claude Desktop、Cursor、
Antigravity、Gemini CLI 與外部 LLM 直接調用台灣司律備考與百萬判解引擎。

暴露 13 項核心工具：
1. `search_judgments` — 綜合檢索裁判、判例、憲判釋字與標註判決（附具參考價值標記）
2. `get_judgment_fulltext` — 依案號或 `case_id` 取得裁判官方要旨與全文摘要
3. `verify_citation` — 確定性查核輸入文字中所有法條條號與裁判字號是否存在（防幻覺攔截）
4. `get_issues_for_statute` — 回傳六法條文下方融合個人筆記爭點＋「具參考價值／最早／最新」三代表判決
5. `search_labeled_issues` — 毫秒級 FTS5 雙向搜尋爭點與全量標註判決
6. `extract_case_issues` — 執行四層混合爭點 X 光分析與請求權基礎樹拆解
7. `mutate_case_facts` — 執行對抗式反事實事實變形並比較爭點前後 Diff
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

with contextlib.redirect_stdout(sys.stderr):
    from config import DATA_DIR, JUDICIAL_1M_DIR
    from crawler_reference_judgments import (
        extract_related_statutes,
        get_statute_issue_db_path,
        normalize_article_no,
        normalize_case_key,
        normalize_law_name,
        open_issue_index_db,
    )
    from engines.query_service import (
        analyze_case_bundle,
        get_distilled_rubrics_for_statute,
        get_refined_judgment_insight,
        get_statute_detail_bundle,
        get_statute_system_tree,
        mutate_case_bundle,
        search_issues_and_judgments_bundle,
    )
    from engines.storage_manager import open_sqlite_ro

logger = logging.getLogger(__name__)

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "lawexamdata-mcp", "version": "2.0.0"}


def tool_search_judgments(
    query: str,
    category: str = "ALL",
    court_filter: str = "全部法院",
    limit: int = 15,
) -> Dict[str, Any]:
    """跨庫檢索法條、判例、憲法裁判、具參考價值裁判與百萬裁判庫。"""
    from unified_legal_corpus import get_unified_corpus_engine

    lim = max(1, min(int(limit or 15), 50))
    engine = get_unified_corpus_engine()
    hits = engine.search_all(query=query, category=category, court_filter=court_filter, limit=lim)
    # 額外疊加官方案件具參考價值標記與 Track 1 精煉洞察
    fts_hits = search_issues_and_judgments_bundle(query, limit=min(10, lim))
    labeled_matches = fts_hits.get("judgments", [])[:10]
    for lm in labeled_matches:
        if isinstance(lm, dict):
            ins = get_refined_judgment_insight(jid=str(lm.get("jid") or ""), case_no=str(lm.get("case_id") or lm.get("case_no") or ""))
            if ins:
                lm["refined_insight"] = ins
    return {
        "query": query,
        "count": len(hits),
        "results": hits,
        "labeled_matches": labeled_matches,
    }


def tool_get_judgment_fulltext(case_id: str, max_chars: int = 4000) -> Dict[str, Any]:
    """依案號取得 `reference_judgments` 官方要旨與本機裁判庫原文節錄。"""
    q = str(case_id or "").strip()
    if not q:
        return {"found": False, "error": "case_id cannot be empty"}
    nk = normalize_case_key(q)
    cap = max(500, min(int(max_chars or 4000), 16000))
    out: Dict[str, Any] = {"found": False, "query": q, "norm_key": nk}

    idx_db = get_statute_issue_db_path()
    if idx_db.exists():
        conn = open_issue_index_db(idx_db, readonly=True)
        try:
            row = conn.execute(
                "SELECT * FROM reference_judgments WHERE norm_key = ? OR case_no LIKE ? LIMIT 1",
                (nk, f"%{q}%"),
            ).fetchone()
            if row:
                out.update(
                    {
                        "found": True,
                        "source": "reference_judgments",
                        "is_reference_worthy": True,
                        "case_no": row["case_no"],
                        "court": row["court"],
                        "case_date": row["case_date"],
                        "title": row["title"],
                        "official_holding": row["official_holding"],
                        "related_statutes": json.loads(row["related_statutes"] or "[]"),
                        "full_text": str(row["full_text_excerpt"] or "")[:cap],
                        "source_url": row["source_url"],
                    }
                )
        finally:
            conn.close()

    auth_db = Path(DATA_DIR) / "judicial_authority.db"
    if auth_db.exists() and not out.get("full_text"):
        ac = open_sqlite_ro(auth_db, timeout=30.0)
        try:
            ac.row_factory = sqlite3.Row
            ar = ac.execute(
                "SELECT id, case_no, court, date, title, holding, reasoning, laws_cited FROM authority_records WHERE id = ? OR case_no LIKE ? LIMIT 1",
                (q, f"%{q}%"),
            ).fetchone()
            if ar:
                out.update(
                    {
                        "found": True,
                        "source": "authority_records",
                        "case_no": ar["case_no"] or ar["id"],
                        "court": ar["court"],
                        "case_date": ar["date"],
                        "title": ar["title"],
                        "official_holding": out.get("official_holding") or ar["holding"],
                        "full_text": f"{ar['holding'] or ''}\n{ar['reasoning'] or ''}".strip()[:cap],
                    }
                )
            else:
                pr = ac.execute(
                    "SELECT precedent_id, case_no, court, date, title, holding, full_text, reasoning FROM precedents WHERE precedent_id = ? OR case_no LIKE ? LIMIT 1",
                    (q, f"%{q}%"),
                ).fetchone()
                if pr:
                    out.update(
                        {
                            "found": True,
                            "source": "precedents",
                            "case_no": pr["case_no"] or pr["precedent_id"],
                            "court": pr["court"] or "最高法院",
                            "case_date": pr["date"],
                            "title": pr["title"],
                            "official_holding": out.get("official_holding") or pr["holding"],
                            "full_text": (pr["full_text"] or pr["reasoning"] or pr["holding"] or "")[:cap],
                        }
                    )
        finally:
            ac.close()

    if not out.get("found"):
        core_db = Path(DATA_DIR) / "judicial_exam_core.db"
        if not core_db.exists():
            core_db = BASE_DIR / "data" / "judicial_exam_core.db"
        if core_db.exists():
            cc = sqlite3.connect(str(core_db), timeout=30.0)
            try:
                cc.row_factory = sqlite3.Row
                jr = cc.execute(
                    "SELECT case_id, court, date, title, laws_cited, holding_preview FROM judgments_meta WHERE case_id LIKE ? LIMIT 1",
                    (f"%{q}%",),
                ).fetchone()
                if jr:
                    out.update(
                        {
                            "found": True,
                            "source": "judicial_exam_core",
                            "case_no": jr["case_id"],
                            "court": jr["court"],
                            "case_date": jr["date"],
                            "title": jr["title"],
                            "full_text": str(jr["holding_preview"] or "")[:cap],
                        }
                    )
            finally:
                cc.close()
    insight = get_refined_judgment_insight(jid=q, case_no=str(out.get("case_no") or q))
    if insight:
        out["refined_insight"] = insight
    return out


def tool_verify_citation(text: str) -> Dict[str, Any]:
    """確定性驗證法條與判決字號是否真實存在於智慧六法與本地資料庫，攔截 AI 幻覺引用。"""
    from engines.statute_registry import get_statute_registry, mask_case_numbers, normalize_article_no as _norm_art_no

    src = str(text or "")
    reg = get_statute_registry()
    statutes = extract_related_statutes(src, limit=30)
    verified_statutes: List[Dict[str, Any]] = []
    missing_statutes: List[str] = []
    seen_statutes: set[str] = set()
    valid_law_art_pairs: List[tuple[str, str]] = []

    try:
        from six_codes_engine import get_article_content
    except Exception:
        get_article_content = None

    for st in statutes:
        if st in seen_statutes:
            continue
        seen_statutes.add(st)
        m = re.match(r"^(.+?)第([0-9]+(?:-[0-9]+)?)條$", st)
        exists = False
        snippet = ""
        if m:
            lw, ano = m.group(1), m.group(2)
            art_txt = get_article_content(lw, ano) if get_article_content else ""
            if not (art_txt and len(str(art_txt).strip()) > 3):
                art_txt = reg.get_article_text(lw, ano)
            if art_txt and len(str(art_txt).strip()) > 3:
                exists = True
                snippet = str(art_txt).strip()[:160]
                valid_law_art_pairs.append((lw, ano))
        if exists:
            verified_statutes.append({"statute": st, "verified": True, "snippet": snippet})
        else:
            missing_statutes.append(st)

    # 額外掃描原始正則命中的疑似法條引用（如「假法典第99999條」、「民法第99999條」），
    # 避免被 extract_related_statutes 靜默過濾後誤判 groundedness_ratio = 1.0。
    raw_stat_re = re.compile(
        r"([\u4e00-\u9fff]{1,20}?(?:法典|法|條例|規則|通則|細則|辦法|標準|憲法|增修條文))"
        r"[》」』]?\s*第\s*([0-9０-９一二三四五六七八九十百千〇零]+(?:\s*[-之]\s*[0-9０-９一二三四五六七八九十]+)?)\s*條"
    )
    masked_src = mask_case_numbers(src)
    lead_strip_re = re.compile(r"^(?:依據|依照|違反|適用|準用|關於|參照|依|按|查|惟|若|如|倘|系爭|上開|前開|前述|及|與|或|並|至|就|對|於|為|係|經|因|由|向|自)+")
    for rm in raw_stat_re.finditer(masked_src):
        raw_law = rm.group(1).strip()
        ano = _norm_art_no(rm.group(2))
        if not raw_law or not ano:
            continue
        resolved = reg.resolve_and_validate_canonical(f"{raw_law}第{ano}條", for_display=True)
        if resolved:
            if resolved not in seen_statutes:
                seen_statutes.add(resolved)
                m2 = re.match(r"^(.+?)第([0-9]+(?:-[0-9]+)?)條$", resolved)
                if m2:
                    lw2, ano2 = m2.group(1), m2.group(2)
                    art_txt = (get_article_content(lw2, ano2) if get_article_content else "") or reg.get_article_text(lw2, ano2)
                    if art_txt and len(str(art_txt).strip()) > 3:
                        verified_statutes.append({"statute": resolved, "verified": True, "snippet": str(art_txt).strip()[:160]})
                        valid_law_art_pairs.append((lw2, ano2))
                    else:
                        missing_statutes.append(resolved)
            continue
        clean_law = lead_strip_re.sub("", raw_law) or raw_law
        if any((raw_law.endswith(vl) or clean_law.endswith(vl)) and va == ano for vl, va in valid_law_art_pairs):
            continue
        cand_key = f"{clean_law}第{ano}條"
        if cand_key not in seen_statutes:
            seen_statutes.add(cand_key)
            missing_statutes.append(cand_key)

    case_pats = re.findall(
        r"(?:最高法院|最高行政法院|憲法法庭|臺灣高等法院[^\s]{0,6}|司法院)?\s*(?:\d{2,3}\s*年度?[^\d\s字第]{1,8}字\s*第\s*\d{1,6}\s*號|\d{2,3}\s*年憲[判裁]字第\s*\d+\s*號|釋字第\s*\d+\s*號)",
        src,
    )
    verified_cases: List[Dict[str, Any]] = []
    unverified_cases: List[str] = []
    seen_c = set()
    for c_raw in case_pats[:25]:
        c_clean = " ".join(c_raw.split())
        if c_clean in seen_c:
            continue
        seen_c.add(c_clean)
        ft = tool_get_judgment_fulltext(c_clean, max_chars=400)
        if ft.get("found"):
            verified_cases.append({"case": c_clean, "verified": True, "source": ft.get("source"), "is_reference_worthy": bool(ft.get("is_reference_worthy"))})
        else:
            unverified_cases.append(c_clean)

    total_checked = len(verified_statutes) + len(missing_statutes) + len(verified_cases) + len(unverified_cases)
    total_ok = len(verified_statutes) + len(verified_cases)
    groundedness = (total_ok / total_checked) if total_checked > 0 else 1.0
    return {
        "groundedness_ratio": round(groundedness, 4),
        "verified_statutes": verified_statutes,
        "missing_statutes": missing_statutes,
        "verified_cases": verified_cases,
        "unverified_cases": unverified_cases,
    }


def tool_get_issues_for_statute(
    law_name: str,
    article_no: str,
    only_with_notes: bool = False,
    only_reference_worthy: bool = False,
    extra_limit: int = 20,
) -> Dict[str, Any]:
    """回傳六法條文全文、正規爭點、獨立個人筆記，以及「具參考價值／最早／最新」三代表實務判決。"""
    return dict(
        get_statute_detail_bundle(
            law_name,
            article_no,
            only_with_notes=bool(only_with_notes),
            only_reference_worthy=bool(only_reference_worthy),
            max_issues=15,
            per_issue_limit=max(40, min(int(extra_limit or 20) * 4, 150)),
            include_evolution=True,
        )
    )


def tool_search_labeled_issues(
    query: str = "",
    statute_filter: str = "",
    subject_filter: str = "",
    only_with_notes: bool = False,
    only_reference_worthy: bool = False,
    limit: int = 25,
) -> Dict[str, Any]:
    """以 SQLite FTS5 雙向搜尋正規爭點與全量標註判決。"""
    return dict(
        search_issues_and_judgments_bundle(
            query=query,
            statute_filter=statute_filter,
            subject_filter=subject_filter,
            only_with_notes=bool(only_with_notes),
            only_reference_worthy=bool(only_reference_worthy),
            limit=max(1, min(int(limit or 25), 100)),
        )
    )


def tool_extract_case_issues(facts_text: str, top_k: int = 10, subject_filter: str = "") -> Dict[str, Any]:
    """對案例事實執行向量化四層混合爭點 X 光拆解與知識圖譜檢索。"""
    return dict(
        analyze_case_bundle(
            facts_text,
            top_k=max(1, min(int(top_k or 10), 25)),
            subject_filter=str(subject_filter or ""),
            attach_statute_bundles=False,
        )
    )


def tool_mutate_case_facts(facts_text: str, mutation_key: Optional[str] = None) -> Dict[str, Any]:
    """執行對抗式反事實案例變形（如「善意↔惡意」、「有權↔無權」）並回傳爭點前後 Diff。"""
    res = mutate_case_bundle(facts_text, mutation_id=mutation_key)
    muts = res.get("mutations", [])
    return {"count": len(muts), "mutations": muts}


def tool_search_user_notes(query: str, subject_filter: str = "", limit: int = 10) -> Dict[str, Any]:
    """P47 檢索個人筆記與講義無損全文切片（`user_note_chunks_fts`）。"""
    from engines.judgment_classifier import search_user_note_chunks_fts
    hits = search_user_note_chunks_fts(query, subject_filter=subject_filter, limit=max(1, min(int(limit or 10), 40)))
    return {"query": query, "count": len(hits), "notes": hits}


def tool_get_statute_scoring_standards(law_name: str, article_no: str, limit: int = 8) -> Dict[str, Any]:
    """P49 查詢指定法條之歷屆評分標準給分關鍵字、學說實務對照與結構化 `distilled_rubrics`。"""
    from engines.feedback_flywheel import get_scoring_standards_for_statute
    lim = max(1, min(int(limit or 8), 30))
    rows = get_scoring_standards_for_statute(law_name, article_no, limit=lim)
    raw_rubrics = get_distilled_rubrics_for_statute(law_name, article_no, limit=lim)
    distilled_rubrics = [
        {
            "rubric_id": rb.get("rubric_id", ""),
            "exam_year_subject": rb.get("exam_year_subject", ""),
            "question_no": rb.get("question_no", ""),
            "issue_spotting_hook": rb.get("issue_spotting_hook", ""),
            "must_hit_keywords": rb.get("must_hit_keywords", []),
            "common_pitfalls": rb.get("common_pitfalls", []),
            "majority_and_minority_views": rb.get("majority_and_minority_views", {}),
            "key_subsumption_facts": rb.get("key_subsumption_facts", []),
            "source_backend": rb.get("source_backend", ""),
            "grounded_ok": bool(rb.get("grounded_ok")),
        }
        for rb in raw_rubrics
    ]
    return {
        "law_name": law_name,
        "article_no": article_no,
        "count": len(rows),
        "standards": rows,
        "distilled_count": len(distilled_rubrics),
        "distilled_rubrics": distilled_rubrics,
    }


def tool_get_statute_system_tree(law_name: str, article_no: str) -> Dict[str, Any]:
    """P49 查詢指定法條之請求權體系樹、跨法典連結與實務演變時間軸（Track 5）。"""
    tree = get_statute_system_tree(law_name, article_no)
    if not tree:
        return {
            "found": False,
            "law_name": law_name,
            "article_no": article_no,
            "requirement_tree": {},
            "evolution_timeline": [],
            "cross_code_links": [],
        }
    req_tree = tree.get("requirement_tree") if isinstance(tree.get("requirement_tree"), dict) else {}
    return {
        "found": True,
        **tree,
        "cross_code_links": list(tree.get("cross_code_links") or req_tree.get("cross_code_links") or []),
    }


def tool_record_learning_feedback(
    source_view: str = "mcp_external",
    action_type: str = "save_gold_sft",
    target_type: str = "qa_pair",
    target_id: str = "",
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """P47 讓外部 AI 對話也能將學習回饋／糾錯寫回 Loop A 雙層飛輪。"""
    from engines.feedback_flywheel import record_feedback_event
    return record_feedback_event(
        source_view=source_view or "mcp_external",
        action_type=action_type or "save_gold_sft",
        target_type=target_type or "qa_pair",
        target_id=target_id or "",
        payload=payload or {},
    )


def tool_get_weak_statutes(limit: int = 20) -> Dict[str, Any]:
    """P47 查詢使用者目前之弱點法條與曾錯考點清單（SM-2 `issue_mastery`）。"""
    from engines.feedback_flywheel import get_weak_statutes_from_mastery
    wmap = get_weak_statutes_from_mastery()
    items = [{"issue_id": k, **v} for k, v in sorted(wmap.items(), key=lambda kv: (-int(kv[1].get("misses") or 0), float(kv[1].get("ease_factor") or 2.5)))]
    return {"count": len(items), "weak_items": items[:max(1, min(int(limit or 20), 100))]}


def tool_export_study_six_codes_pdf(
    law_name: str,
    article_spec: str = "184-188",
    detail_mode: str = "full",
    scope_mode: str = "range",
    out_path: str = "",
) -> Dict[str, Any]:
    """P47 依章節、條號範圍或弱點＋筆記模式匯出紙本雙欄學習式六法 PDF（向量字型子集化）。"""
    import tempfile
    from engines.study_six_codes_pdf import export_study_six_codes_pdf_file
    safe_lw = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", "_", str(law_name or "法典"))
    safe_sp = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9\-]+", "_", str(article_spec or scope_mode))
    tgt = Path(out_path) if out_path else (Path(tempfile.gettempdir()) / f"study_six_{safe_lw}_{safe_sp}.pdf")
    saved = export_study_six_codes_pdf_file(
        law_name,
        article_spec,
        tgt,
        detail_mode=detail_mode if detail_mode in ("full", "compact") else "full",
        scope_mode=scope_mode if scope_mode in ("range", "chapter", "weak_and_notes") else "range",
    )
    return {"status": "ok", "pdf_path": str(saved), "size_bytes": int(saved.stat().st_size)}


TOOL_REGISTRY: Dict[str, Dict[str, Any]] = {
    "search_judgments": {
        "handler": tool_search_judgments,
        "description": "Search Taiwan Supreme/High/Constitutional judgments, precedents, interpretations, statutes, and personal notes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query (keywords, case no., or statute)."},
                "category": {"type": "string", "enum": ["ALL", "STATUTES", "PRECEDENTS", "INTERPRETATIONS", "JUDGMENTS", "MY_NOTES"], "default": "ALL"},
                "court_filter": {"type": "string", "default": "全部法院"},
                "limit": {"type": "integer", "default": 15, "minimum": 1, "maximum": 50},
            },
            "required": ["query"],
        },
    },
    "get_judgment_fulltext": {
        "handler": tool_get_judgment_fulltext,
        "description": "Retrieve official holding, metadata, related statutes, and text excerpt for a Taiwan court judgment or constitutional decision.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "case_id": {"type": "string", "description": "Court case number / case_id (e.g. '108年度台上大字第1636號')."},
                "max_chars": {"type": "integer", "default": 4000},
            },
            "required": ["case_id"],
        },
    },
    "verify_citation": {
        "handler": tool_verify_citation,
        "description": "Deterministically verify statute article citations and Taiwan judgment case numbers against local official DBs to guard against hallucinated citations.",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "Legal text or draft answer containing citations to verify."}},
            "required": ["text"],
        },
    },
    "get_issues_for_statute": {
        "handler": tool_get_issues_for_statute,
        "description": "Get six-codes article text, fused personal-note issues, and 3 pinned representative judgments (Official Reference-Worthy, Earliest Origin, Latest Practice) plus collapsible others.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "law_name": {"type": "string", "description": "Law name, e.g. '民法' or '刑法'."},
                "article_no": {"type": "string", "description": "Article number, e.g. '184' or '158-4'."},
                "only_with_notes": {"type": "boolean", "default": False},
                "only_reference_worthy": {"type": "boolean", "default": False},
                "extra_limit": {"type": "integer", "default": 20},
            },
            "required": ["law_name", "article_no"],
        },
    },
    "search_labeled_issues": {
        "handler": tool_search_labeled_issues,
        "description": "Bidirectional millisecond FTS5 search over personal-note fused issues and scored/labeled Taiwan judgments.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "statute_filter": {"type": "string", "default": ""},
                "subject_filter": {"type": "string", "default": ""},
                "only_with_notes": {"type": "boolean", "default": False},
                "only_reference_worthy": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "default": 25},
            },
        },
    },
    "extract_case_issues": {
        "handler": tool_extract_case_issues,
        "description": "Run the 4-layer hybrid Fact X-Ray issue extraction and claim-basis tree builder on a Taiwanese bar-style case fact pattern.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "facts_text": {"type": "string", "description": "Colloquial or bar-exam legal case scenario in Traditional Chinese."},
                "top_k": {"type": "integer", "default": 10},
                "subject_filter": {"type": "string", "default": ""},
            },
            "required": ["facts_text"],
        },
    },
    "mutate_case_facts": {
        "handler": tool_mutate_case_facts,
        "description": "Apply counterfactual legal fact mutation to a scenario and compute the before/after issue and claim-basis diff.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "facts_text": {"type": "string"},
                "mutation_key": {"type": "string", "description": "Optional specific mutation key; auto-detects best match if omitted."},
            },
            "required": ["facts_text"],
        },
    },
    "search_user_notes": {
        "handler": tool_search_user_notes,
        "description": "Full-text search over lossless personal Samsung Notes and lecture PDF chunks (user_note_chunks_fts).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "subject_filter": {"type": "string", "default": ""},
                "limit": {"type": "integer", "default": 10},
            },
            "required": ["query"],
        },
    },
    "get_statute_scoring_standards": {
        "handler": tool_get_statute_scoring_standards,
        "description": "Retrieve Taiwan Bar Exam scoring standard rubrics, keywords, scholarly/practice notes, and structured distilled_rubrics (issue_spotting_hook, must_hit_keywords, common_pitfalls, majority_and_minority_views) for a statute article.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "law_name": {"type": "string"},
                "article_no": {"type": "string"},
                "limit": {"type": "integer", "default": 8},
            },
            "required": ["law_name", "article_no"],
        },
    },
    "get_statute_system_tree": {
        "handler": tool_get_statute_system_tree,
        "description": "Retrieve the statute requirement tree, cross-code links, and practice evolution timeline (Track 5) for a given Taiwan statute article.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "law_name": {"type": "string", "description": "Law name, e.g. '民法' or '刑法'."},
                "article_no": {"type": "string", "description": "Article number, e.g. '184' or '23'."},
            },
            "required": ["law_name", "article_no"],
        },
    },
    "record_learning_feedback": {
        "handler": tool_record_learning_feedback,
        "description": "Record external AI/user learning feedback into Loop A closed-loop flywheel (user_feedback_events).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_view": {"type": "string", "default": "mcp_external"},
                "action_type": {"type": "string", "default": "save_gold_sft"},
                "target_type": {"type": "string", "default": "qa_pair"},
                "target_id": {"type": "string", "default": ""},
                "payload": {"type": "object", "default": {}},
            },
        },
    },
    "get_weak_statutes": {
        "handler": tool_get_weak_statutes,
        "description": "List the user's weak statutes and missed exam issues from SM-2 issue_mastery.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "default": 20}},
        },
    },
    "export_study_six_codes_pdf": {
        "handler": tool_export_study_six_codes_pdf,
        "description": "Generate a double-column print Study Six Codes PDF (subsetted CJK vector fonts) by range, chapter, or weak+notes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "law_name": {"type": "string"},
                "article_spec": {"type": "string", "default": "184-188"},
                "detail_mode": {"type": "string", "enum": ["full", "compact"], "default": "full"},
                "scope_mode": {"type": "string", "enum": ["range", "chapter", "weak_and_notes"], "default": "range"},
                "out_path": {"type": "string", "default": ""},
            },
            "required": ["law_name"],
        },
    },
}


def dispatch_mcp_request(req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """處理單一 MCP JSON-RPC 2.0 請求，通知訊息回傳 None，一般請求回傳 JSON-RPC response dict。"""
    req_id = req.get("id")
    method = str(req.get("method") or "")
    params = req.get("params") or {}

    if method.startswith("notifications/"):
        return None
    if req_id is None and method == "":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        tools_list = [
            {
                "name": name,
                "description": meta["description"],
                "inputSchema": meta["inputSchema"],
            }
            for name, meta in TOOL_REGISTRY.items()
        ]
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools_list}}
    if method == "tools/call":
        tname = str(params.get("name") or "")
        targs = params.get("arguments") or {}
        if tname not in TOOL_REGISTRY:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {tname}"},
            }
        try:
            # 全程保護 stdout 僅輸出純淨 JSON-RPC 2.0，防止底層套件 print/warning 污染協定流
            with contextlib.redirect_stdout(sys.stderr):
                payload = TOOL_REGISTRY[tname]["handler"](**targs)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                    "structuredContent": payload,
                    "isError": False,
                },
            }
        except Exception as exc:
            logger.exception("MCP tool %s failed", tname)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                    "isError": True,
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio() -> None:
    """以標準 stdin/stdout 行分隔 JSON-RPC 2.0 運行 MCP Server。"""
    if hasattr(sys.stdin, "reconfigure"):
        try:
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception as _exc:
            logger.debug("stdio reconfigure skipped: %s", _exc)
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        resp = dispatch_mcp_request(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    serve_stdio()
