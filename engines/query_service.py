# -*- coding: utf-8 -*-
"""
engines/query_service.py
========================
LawExamData v5.0 全棧單一權威查詢契約（Typed Repository Facade）。
統一供應：
- Streamlit 13 模式 (`views/mode_*.py`)
- REST API (`api_server.py`)
- 獨立三欄式 IDE (`web/legal_fact_ide.html`)
- 標準 MCP Server (`lawexam_mcp_server.py`)

以強型別 `TypedDict` 鎖定跨端回傳欄位，杜絕欄位飄移。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, TypedDict

from engines.evolution_engine import get_statute_evolution_report
from engines.fact_reasoner import (
    get_due_weak_issues,
    get_fact_issue_engine,
    record_issue_mastery,
)
from engines.judgment_classifier import (
    get_statute_fused_issues_and_reps,
    search_fused_issues_and_judgments,
)
from engines.statute_registry import extract_grounded_statutes, get_statute_registry, normalize_article_no, normalize_canonical_law

logger = logging.getLogger(__name__)


class StatuteDetailBundle(TypedDict, total=False):
    law_name: str
    article_no: str
    canonical_statute: str
    article_text: str
    issues: List[Dict[str, Any]]
    user_notes: List[Dict[str, Any]]
    notes_total_count: int
    exam_links: List[Dict[str, Any]]
    scoring_standards: List[Dict[str, Any]]
    weak_info: Optional[Dict[str, Any]]
    total_judgments: int
    evolution_timeline: Dict[str, Any]
    is_valid_statute: bool


class SearchBundle(TypedDict):
    query: str
    issues: List[Dict[str, Any]]
    judgments: List[Dict[str, Any]]


class CaseAnalysisBundle(TypedDict, total=False):
    latency_ms: float
    fact_graph: Dict[str, Any]
    issues: List[Dict[str, Any]]
    statutes: List[str]
    verified_statutes: List[str]
    citation_groundedness: float
    precedents: List[str]
    claim_order: List[str]
    claim_tree: Dict[str, Any]
    sentence_evidence: List[Dict[str, Any]]
    llm_checklist_prompt: str
    statute_bundles: Dict[str, StatuteDetailBundle]


def get_statute_detail_bundle(
    law_name: str,
    article_no: str,
    *,
    max_issues: int = 12,
    per_issue_limit: int = 100,
    include_evolution: bool = True,
    only_with_notes: bool = False,
    only_reference_worthy: bool = False,
    search_kw: str = "",
) -> StatuteDetailBundle:
    """全棧單一法條詳情查詢契約（含條文全文、正規爭點、獨立個人筆記、三代表與演變譜系）。"""
    disp_lw = normalize_canonical_law(law_name, for_display=True)
    ano = normalize_article_no(article_no)
    canon = f"{disp_lw}第{ano}條"
    reg = get_statute_registry()
    is_valid = reg.is_valid_statute(disp_lw, ano)

    article_text = ""
    if is_valid:
        article_text = reg.get_article_text(disp_lw, ano)
        if not article_text:
            try:
                from six_codes_engine import get_article_content
                article_text = get_article_content(disp_lw, ano) or ""
            except Exception as exc:
                logger.debug("six_codes get_article_content skipped: %s", exc)

    fused = get_statute_fused_issues_and_reps(
        disp_lw,
        ano,
        only_with_notes=only_with_notes,
        only_reference_worthy=only_reference_worthy,
        search_kw=search_kw,
        extra_limit=20,
        max_issues=max_issues,
        per_issue_limit=per_issue_limit,
    )
    bundle: StatuteDetailBundle = {
        "law_name": disp_lw,
        "article_no": ano,
        "canonical_statute": canon,
        "article_text": article_text,
        "issues": fused.get("issues", []),
        "user_notes": fused.get("user_notes", []),
        "notes_total_count": int(fused.get("notes_total_count") or len(fused.get("user_notes") or [])),
        "exam_links": fused.get("exam_links", []),
        "scoring_standards": fused.get("scoring_standards", []),
        "weak_info": fused.get("weak_info"),
        "total_judgments": int(fused.get("total_judgments") or 0),
        "is_valid_statute": is_valid,
    }
    if include_evolution:
        try:
            bundle["evolution_timeline"] = get_statute_evolution_report(disp_lw, ano)
        except Exception as exc:
            logger.debug("evolution timeline skipped: %s", exc)
    return bundle


def analyze_case_bundle(
    facts_text: str,
    *,
    top_k: int = 10,
    subject_filter: str = "",
    attach_statute_bundles: bool = False,
    max_bundles: int = 4,
) -> CaseAnalysisBundle:
    """全棧單一案例事實剖析查詢契約。"""
    engine = get_fact_issue_engine()
    res: CaseAnalysisBundle = engine.analyze_case(facts_text, top_k=top_k, subject_filter=subject_filter)  # type: ignore[assignment]
    if attach_statute_bundles:
        statute_bundles: Dict[str, StatuteDetailBundle] = {}
        cand_stats: List[str] = list(res.get("statutes") or [])
        for iss in (res.get("issues") or [])[:6]:
            for st in iss.get("statutes") or []:
                if st not in cand_stats:
                    cand_stats.append(st)
        for st in cand_stats[:max_bundles]:
            grounded = extract_grounded_statutes(st, limit=1, for_display=True)
            st_str = grounded[0] if grounded else st
            if "第" in st_str and st_str.endswith("條"):
                lw, rest = st_str.split("第", 1)
                ano = rest[:-1]
                statute_bundles[st_str] = get_statute_detail_bundle(lw, ano, max_issues=5, per_issue_limit=40)
        res["statute_bundles"] = statute_bundles
    return res


def search_issues_and_judgments_bundle(
    query: str,
    *,
    statute_filter: str = "",
    subject_filter: str = "",
    only_with_notes: bool = False,
    only_reference_worthy: bool = False,
    limit: int = 25,
) -> SearchBundle:
    res = search_fused_issues_and_judgments(
        query,
        statute_filter=statute_filter,
        subject_filter=subject_filter,
        only_with_notes=only_with_notes,
        only_reference_worthy=only_reference_worthy,
        limit=limit,
    )
    return {
        "query": query,
        "issues": res.get("issues", []),
        "judgments": res.get("judgments", []),
    }


def mutate_case_bundle(facts_text: str, *, mutation_id: Optional[str] = None) -> Dict[str, Any]:
    muts = get_fact_issue_engine().mutate_case_facts(facts_text, mutation_id=mutation_id)
    return {"mutations": muts, "primary": (muts[0] if muts else {})}


def get_mastery_due_bundle(*, limit: int = 12) -> Dict[str, Any]:
    return {"due_issues": get_due_weak_issues(limit=limit)}


def record_mastery_bundle(
    *,
    issue_id: str,
    subject: str = "綜合",
    title: str = "",
    quality: int = 3,
) -> Dict[str, Any]:
    from crawler_reference_judgments import get_statute_issue_db_path
    return record_issue_mastery(
        get_statute_issue_db_path(),
        issue_id=issue_id,
        subject=subject,
        title=title,
        quality=quality,
    )
