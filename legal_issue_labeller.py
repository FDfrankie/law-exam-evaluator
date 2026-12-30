# -*- coding: utf-8 -*-
"""
legal_issue_labeller.py (v5.0 Strangler-Fig Compatibility Facade)
=================================================================
核心已重構並物理分離至 `engines/`：
- `engines.statute_registry`（寫入期 O(1) 全國法規實存白名單與案號隔離）
- `engines.taxonomy_registry`（`canonical_issues` vs `user_note_chunks` 物理分離）
- `engines.judgment_classifier`（潔淨五階段分類打分與 `%TEMP%` 原子重建）

此檔僅保留極薄相容層，確保既有呼叫端、測試與 CLI 零斷裂。
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from crawler_reference_judgments import normalize_case_key, roc_to_iso_date
from engines.fact_kb import LEGAL_ISSUE_KG
from engines.judgment_classifier import (
    build_fts_query_expression,
    compute_authority_score as _compute_authority_score,
    detect_issue_domain as _detect_issue_domain,
    detect_law_domain as _detect_law_domain,
    detect_stance_cluster as _detect_stance_cluster,
    extract_cjk_search_tokens as _extract_cjk_search_tokens,
    generate_audit_sample_report,
    get_statute_fused_issues_and_reps,
    init_statute_issue_index_schema,
    is_domain_compatible as _core_domain_compatible,
    is_substantive_legal_holding as _core_substantive_holding,
    pick_three_representatives_for_group,
    rebuild_clean_v5_statute_index,
    search_fused_issues_and_judgments,
)
from engines.statute_registry import (
    extract_grounded_statutes,
    is_valid_canonical_statute as _is_valid_canon_statute,
    repair_truncated_law_name as _repair_truncated_law_name,
)
from engines.taxonomy_registry import (
    _clean_pdf_noise_lines,
    is_clean_canonical_title,
)

logger = logging.getLogger(__name__)


def _is_noisy_note_title(title: str) -> bool:
    return not is_clean_canonical_title(title)


def _is_domain_compatible(case_domain: str, canon_statute_or_issue_domain: str, issue: Optional[Dict[str, Any]] = None) -> bool:
    if issue is None:
        return _core_domain_compatible(case_domain, canon_statute_or_issue_domain)
    st_dom = _detect_law_domain(canon_statute_or_issue_domain.split("第", 1)[0]) if "第" in str(canon_statute_or_issue_domain) else "other"
    iss_dom = _detect_issue_domain(issue)
    if case_domain in ("criminal", "admin", "constitutional") and st_dom == "civil" and any(k in str(canon_statute_or_issue_domain) for k in ("民法第71條", "民事訴訟法第79條")):
        return False
    if case_domain in ("criminal", "civil", "admin") and st_dom in ("criminal", "civil", "admin") and st_dom != case_domain:
        return False
    return _core_domain_compatible(case_domain, iss_dom)


_KNOWN_ARTICLE_CONCEPT_GUARD = (
    ("僱用人侵權責任", "民法第188條"),
    ("無法律上原因", "民法第179條"),
)


def _has_article_mismatch(canon_statute: str, issue_title: str) -> bool:
    st = str(canon_statute or "").strip()
    t = str(issue_title or "").strip()
    if "第" not in st:
        return False
    st_law, st_rest = st.split("第", 1)
    st_ano = st_rest.replace("條", "").strip()
    # 檢查標題內明載同法典不同條號
    for m in re.finditer(r"([\u4e00-\u9fff]{1,20}?(?:法|條例|憲法))\s*第\s*(\d+(?:-\d+)?)\s*條", t):
        t_law, t_ano = m.group(1), m.group(2)
        if (st_law in t_law or t_law in st_law) and t_ano != st_ano:
            return True
    for kw, expected_st in _KNOWN_ARTICLE_CONCEPT_GUARD:
        if kw in t and st != expected_st and expected_st.split("第", 1)[0] == st_law:
            return True
    return False


def _is_substantive_legal_holding(
    text_or_case_id: str,
    holding_text: Optional[str] = None,
    reasoning_text: str = "",
    *,
    is_ref: int = 0,
    is_official_ref: bool = False,
    auth_score: float = 40.0,
) -> bool:
    if holding_text is None:
        return _core_substantive_holding(text_or_case_id, is_ref=(1 if is_official_ref else is_ref), auth_score=auth_score)
    combined = f"{holding_text}\n{reasoning_text}".strip()
    return _core_substantive_holding(combined, is_ref=(1 if is_official_ref else is_ref), auth_score=auth_score)


def repair_and_purify_index_incremental(
    db_path: Optional[Path] = None,
    *,
    audit_out_path: Optional[Path] = None,
    max_existing_judgments: int = 350000,
) -> Dict[str, Any]:
    """向下相容入口：委派至 v5.0 `rebuild_clean_v5_statute_index`。"""
    return rebuild_clean_v5_statute_index(
        db_path=db_path,
        audit_out_path=audit_out_path,
        max_existing_judgments=max_existing_judgments,
    )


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
    core_text = "\n".join(x for x in (full_text, issue, holding_preview, laws_cited) if x).strip()
    statutes = extract_grounded_statutes(core_text, limit=12, for_display=True)
    core_seg = re.sub(r"\s+", " ", (full_text or holding_preview or core_text)).strip()[:1200]
    quote = core_seg[:280]

    matched_issues = []
    for iid, info in LEGAL_ISSUE_KG.items():
        score = 0
        for st in info.get("statutes", []):
            if st in statutes or st in core_text:
                score += 2
        if str(iid) in core_text:
            score += 2
        if score >= 2:
            matched_issues.append({
                "issue_id": iid,
                "title": str(info.get("title") or iid),
                "score": score,
                "claims": info.get("claims", info.get("claim_order", [])),
            })

    disputed_issues = re.findall(r"(?:\(\d+\)|[一二三四五六七八九十]、)\s*([^\n。]{6,80}[？?]?)", core_text)
    if not disputed_issues:
        disputed_issues = [m["title"] for m in matched_issues]
    precedents = re.findall(
        r"(?:最高法院|最高行政法院|憲法法庭|司法院)[^\n。]{0,24}(?:決議|大法庭裁定|判例|判決|釋字第\d+號|憲判字第\d+號)",
        core_text,
    )
    eff_cid = case_id or jid or "UNKNOWN"
    auth_sc = _compute_authority_score(court or eff_cid, eff_cid)
    return {
        "jid": jid or eff_cid,
        "case_id": eff_cid,
        "norm_key": normalize_case_key(eff_cid, court_hint=court),
        "court": court,
        "date": roc_to_iso_date(date),
        "statutes": statutes,
        "precedents": list(dict.fromkeys(precedents))[:8],
        "disputed_issues": disputed_issues[:8],
        "holding_segment": core_seg,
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


__all__ = [
    "_repair_truncated_law_name",
    "_is_noisy_note_title",
    "_is_valid_canon_statute",
    "_is_substantive_legal_holding",
    "_extract_cjk_search_tokens",
    "_compute_authority_score",
    "_detect_stance_cluster",
    "build_fts_query_expression",
    "init_statute_issue_index_schema",
    "pick_three_representatives_for_group",
    "get_statute_fused_issues_and_reps",
    "search_fused_issues_and_judgments",
    "repair_and_purify_index_incremental",
    "rebuild_clean_v5_statute_index",
    "generate_audit_sample_report",
    "extract_structured_judgment_labels",
    "batch_label_sqlite_judgments",
]


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description="LawExamData v5.0 潔淨索引重建 CLI")
    ap.add_argument("--rebuild-v5", action="store_true", help="於 %TEMP% 乾淨重建 v5.0 statute_issue_index.db")
    ap.add_argument("--max-existing", type=int, default=350000)
    args = ap.parse_args()
    print(json.dumps(rebuild_clean_v5_statute_index(max_existing_judgments=args.max_existing), ensure_ascii=False, indent=2))
