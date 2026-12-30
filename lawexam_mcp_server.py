# -*- coding: utf-8 -*-
"""
lawexam_mcp_server.py
=====================
標準 Model Context Protocol (MCP) JSON-RPC 2.0 Stdio Server，供 Claude Desktop、Cursor、
Antigravity、Gemini CLI 與外部 LLM 直接調用台灣司律備考與百萬判解引擎。

暴露 7 項核心工具：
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
    from legal_issue_labeller import (
        get_statute_fused_issues_and_reps,
        search_fused_issues_and_judgments,
    )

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
    # 額外疊加官方案件具參考價值標記
    fts_hits = search_fused_issues_and_judgments(query, limit=min(10, lim))
    return {
        "query": query,
        "count": len(hits),
        "results": hits,
        "labeled_matches": fts_hits.get("judgments", [])[:10],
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
        ac = sqlite3.connect(str(auth_db), timeout=30.0)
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
    return out


def tool_verify_citation(text: str) -> Dict[str, Any]:
    """確定性驗證法條與判決字號是否真實存在於智慧六法與本地資料庫，攔截 AI 幻覺引用。"""
    src = str(text or "")
    statutes = extract_related_statutes(src, limit=30)
    verified_statutes: List[Dict[str, Any]] = []
    missing_statutes: List[str] = []

    try:
        from six_codes_engine import get_article_content
    except Exception:
        get_article_content = None

    for st in statutes:
        m = re.match(r"^(.+?)第([0-9]+(?:-[0-9]+)?)條$", st)
        exists = False
        snippet = ""
        if m and get_article_content:
            art_txt = get_article_content(m.group(1), m.group(2))
            if art_txt and len(str(art_txt).strip()) > 3:
                exists = True
                snippet = str(art_txt).strip()[:160]
        if exists:
            verified_statutes.append({"statute": st, "verified": True, "snippet": snippet})
        else:
            missing_statutes.append(st)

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
    """回傳六法條文全文、個人筆記融合爭點，以及「具參考價值／最早／最新」三代表實務判決。"""
    lw = normalize_law_name(law_name)
    ano = normalize_article_no(article_no)
    article_text = ""
    try:
        from six_codes_engine import get_article_content
        article_text = get_article_content(lw, ano) or ""
    except Exception as exc:
        logger.debug("article lookup skipped: %s", exc)

    res = get_statute_fused_issues_and_reps(
        lw,
        ano,
        only_with_notes=bool(only_with_notes),
        only_reference_worthy=bool(only_reference_worthy),
        extra_limit=max(1, min(int(extra_limit or 20), 50)),
    )
    try:
        from jurisprudence_evolution import get_statute_evolution_report
        res["evolution_timeline"] = get_statute_evolution_report(lw, ano)
    except Exception as exc:
        logger.debug("evolution timeline skipped: %s", exc)
    res["law_name"] = lw
    res["article_no"] = ano
    res["article_text"] = article_text
    return res


def tool_search_labeled_issues(
    query: str = "",
    statute_filter: str = "",
    subject_filter: str = "",
    only_with_notes: bool = False,
    only_reference_worthy: bool = False,
    limit: int = 25,
) -> Dict[str, Any]:
    """以 SQLite FTS5 雙向搜尋筆記融合爭點與全量標註判決。"""
    return search_fused_issues_and_judgments(
        query=query,
        statute_filter=statute_filter,
        subject_filter=subject_filter,
        only_with_notes=bool(only_with_notes),
        only_reference_worthy=bool(only_reference_worthy),
        limit=max(1, min(int(limit or 25), 100)),
    )


def tool_extract_case_issues(facts_text: str, top_k: int = 10, subject_filter: str = "") -> Dict[str, Any]:
    """對案例事實執行四層混合爭點 X 光拆解與知識圖譜檢索。"""
    from fact_issue_engine import get_fact_issue_engine

    engine = get_fact_issue_engine()
    return engine.analyze_case(facts_text, top_k=max(1, min(int(top_k or 10), 25)), subject_filter=str(subject_filter or ""))


def tool_mutate_case_facts(facts_text: str, mutation_key: Optional[str] = None) -> Dict[str, Any]:
    """執行對抗式反事實案例變形（如「善意↔惡意」、「有權↔無權」）並回傳爭點前後 Diff。"""
    from fact_issue_engine import get_fact_issue_engine

    engine = get_fact_issue_engine()
    muts = engine.mutate_case_facts(facts_text, mutation_id=mutation_key)
    return {"count": len(muts), "mutations": muts}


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
