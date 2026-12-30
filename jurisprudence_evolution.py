# -*- coding: utf-8 -*-
"""
jurisprudence_evolution.py
==========================
實務見解演變譜系與「已推翻／變更舊見解」自動預警引擎（Jurisprudence Evolution Engine）。

核心能力：
1. 針對同一法條與同一爭點自動構建時間軸譜系：
   開創見解（origin）→ 分歧分群（肯定說／否定說／折衷說／其他）→ 統一見解節點（大法庭／決議／憲判）→ 最新動態（latest）。
2. 自動偵測已過時／遭較新統一見解取代或變更之舊判決，掛載警示徽章：
   `⚠️ 已有較新統一見解／請核對最新大法庭`（含 `superseded_by` 案號與日期）。
3. 供 `MODE_SIX_CODES`、MCP Server (`get_issues_for_statute`)、`api_server.py` 與 `web/legal_fact_ide.html` 共用。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

WARNING_BADGE_TEXT = "⚠️ 已有較新統一見解／請核對最新大法庭"

_STANCE_AFFIRM_RE = re.compile(r"(?:肯定說|應予肯定|採肯定|認應|應負|有權處分說|(?<!不)得請求|具證據能力|(?<!無)有理由|(?<!不)成立)")
_STANCE_NEGATE_RE = re.compile(r"(?:否定說|應予否定|採否定|不得請求|無權處分說|不負|無證據能力|違憲|不成立|無理由|駁回)")
_STANCE_COMPROMISE_RE = re.compile(r"(?:折衷|限縮|例外|視個案|衡平|權衡|區分|原則上[^。]{0,16}惟)")
_SUPERSEDED_TEXT_RE = re.compile(r"(?:不再援用|變更(?:本院|先前)?(?:見解|解釋|判例)|停止適用|補充解釋|宣告違憲|部分違憲)")

# 內建指標性見解變遷規則（與資料庫紀錄互補，確保經典考點零漏報）
_KNOWN_LANDMARK_SHIFTS: List[Dict[str, Any]] = [
    {
        "old_pattern": "釋字第656號",
        "new_case": "111年憲判字第2號",
        "new_date": "2022-02-25",
        "reason": "憲法法庭變更釋字第656號見解，認法院命加害人強制公開道歉違反言論自由（不表意自由）。",
        "keywords": ("道歉", "回復名譽", "195"),
    },
    {
        "old_pattern": "無權處分說",
        "new_case": "最高法院106年度第3次民事庭會議決議",
        "new_date": "2017-02-14",
        "reason": "借名登記出名人處分不動產改採有權處分說，第三人不論善惡意均取得所有權。",
        "keywords": ("借名登記",),
    },
    {
        "old_pattern": "釋字第535號",
        "new_case": "釋字第808號",
        "new_date": "2021-09-17",
        "reason": "公法程序與臨檢／一行為不二罰體系有後續補充解釋，請併同核對最新實務。",
        "keywords": ("臨檢", "盤查"),
    },
]


def _is_unification_node(rec: Dict[str, Any]) -> bool:
    case_no = str(rec.get("case_no") or rec.get("case_id") or "")
    tier = int(rec.get("authority_score") or rec.get("authority_tier") or 0)
    court = str(rec.get("court") or "")
    if tier >= 95:
        return True
    return any(k in f"{case_no} {court}" for k in ("憲判字", "釋字第", "大法庭", "台上大", "台抗大", "聯席會議", "庭會議決議", "決議"))


def _classify_stance(rec: Dict[str, Any]) -> str:
    cluster = str(rec.get("stance_cluster") or "")
    if any(k in cluster for k in ("肯定", "有權", "得請求")):
        return "肯定說"
    if any(k in cluster for k in ("否定", "無權", "不得", "違憲")):
        return "否定說"
    if any(k in cluster for k in ("折衷", "限縮", "權衡")):
        return "折衷說"
    txt = f"{rec.get('official_holding') or ''} {rec.get('holding_quote') or ''} {rec.get('holding') or ''}"
    has_comp = bool(_STANCE_COMPROMISE_RE.search(txt))
    has_aff = bool(_STANCE_AFFIRM_RE.search(txt))
    has_neg = bool(_STANCE_NEGATE_RE.search(txt))
    if has_comp and (has_aff or has_neg):
        return "折衷說"
    if has_aff and not has_neg:
        return "肯定說"
    if has_neg and not has_aff:
        return "否定說"
    if has_comp:
        return "折衷說"
    return "其他實務見解"


def _slim_node(rec: Dict[str, Any], *, role: str = "") -> Dict[str, Any]:
    case_no = str(rec.get("case_no") or rec.get("case_id") or "").strip()
    date_s = str(rec.get("case_date") or rec.get("date") or "").strip()
    holding = str(rec.get("official_holding") or rec.get("holding_quote") or rec.get("holding") or "").strip()
    return {
        "case_no": case_no,
        "court": str(rec.get("court") or ""),
        "case_date": date_s,
        "authority_score": int(rec.get("authority_score") or rec.get("authority_tier") or 0),
        "is_reference_worthy": bool(rec.get("is_reference_worthy")),
        "stance": _classify_stance(rec),
        "holding_preview": holding[:220],
        "role": role,
        "warning_badge": "",
        "superseded_by": "",
    }


def _norm_date_key(date_s: str, case_no: str = "") -> str:
    d = str(date_s or "").strip()
    m_iso = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", d)
    if m_iso:
        return f"{int(m_iso.group(1)):04d}-{int(m_iso.group(2)):02d}-{int(m_iso.group(3)):02d}"
    m_iso8 = re.match(r"(\d{4})(\d{2})(\d{2})", d)
    if m_iso8:
        return f"{m_iso8.group(1)}-{m_iso8.group(2)}-{m_iso8.group(3)}"
    m_roc = re.search(r"(\d{2,3})\s*年度?", f"{d} {case_no}")
    if m_roc:
        return f"{int(m_roc.group(1)) + 1911:04d}-01-01"
    return ""


def build_evolution_timeline(
    records: List[Dict[str, Any]],
    *,
    issue_title: str = "",
    law_name: str = "",
    article_no: str = "",
) -> Dict[str, Any]:
    """
    將同一法條或爭點的多筆裁判整理為時間軸譜系，並標記已遭統一見解推翻／取代的早期見解。
    """
    uniq: Dict[str, Dict[str, Any]] = {}
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        cno = str(rec.get("case_no") or rec.get("case_id") or "").strip()
        if not cno:
            continue
        prev = uniq.get(cno)
        score = int(rec.get("authority_score") or rec.get("authority_tier") or 0) + (20 if rec.get("is_reference_worthy") else 0)
        if prev is None or score > prev["_score"]:
            cp = dict(rec)
            cp["_score"] = score
            cp["_date_key"] = _norm_date_key(str(rec.get("case_date") or rec.get("date") or ""), cno)
            uniq[cno] = cp

    items = sorted(
        uniq.values(),
        key=lambda r: (r["_date_key"] or "9999-99-99", -r["_score"]),
    )
    if not items:
        return {
            "law_name": law_name,
            "article_no": article_no,
            "issue_title": issue_title,
            "total_cases": 0,
            "origin": None,
            "divergence_clusters": {"肯定說": [], "否定說": [], "折衷說": [], "其他實務見解": []},
            "unification_nodes": [],
            "latest": None,
            "warnings": [],
            "has_outdated_risk": False,
            "timeline_steps": [],
        }

    dated_items = [r for r in items if r["_date_key"]]
    origin_raw = dated_items[0] if dated_items else items[0]
    latest_raw = dated_items[-1] if dated_items else items[-1]

    unification_raws = [r for r in items if _is_unification_node(r)]
    unification_raws.sort(key=lambda r: (r["_date_key"] or "0000-00-00", r["_score"]), reverse=True)
    newest_unif = unification_raws[0] if unification_raws else None

    clusters: Dict[str, List[Dict[str, Any]]] = {
        "肯定說": [],
        "否定說": [],
        "折衷說": [],
        "其他實務見解": [],
    }
    warnings: List[Dict[str, Any]] = []

    for r in items:
        node = _slim_node(r, role="unification" if _is_unification_node(r) else "practice")
        # 偵測 1：若存在日期更晚之統一見解節點（大法庭／決議／憲判）
        if newest_unif and node["case_no"] != str(newest_unif.get("case_no") or newest_unif.get("case_id")):
            r_dk = r["_date_key"]
            u_dk = newest_unif["_date_key"]
            if r_dk and u_dk and r_dk < u_dk:
                u_no = str(newest_unif.get("case_no") or newest_unif.get("case_id"))
                node["warning_badge"] = WARNING_BADGE_TEXT
                node["superseded_by"] = f"{u_no} ({u_dk})"
                warnings.append({
                    "old_case": node["case_no"],
                    "old_date": r_dk,
                    "new_case": u_no,
                    "new_date": u_dk,
                    "badge": WARNING_BADGE_TEXT,
                    "reason": "該爭點已有日期較新之統一見解節點（大法庭／聯席決議／憲法法庭）。",
                })
        # 偵測 2：內文明確記載不再援用／停止適用／變更見解
        full_blob = f"{r.get('status') or ''} {r.get('official_holding') or ''} {r.get('holding_quote') or ''} {r.get('holding') or ''}"
        if _SUPERSEDED_TEXT_RE.search(full_blob) and not node["warning_badge"]:
            node["warning_badge"] = WARNING_BADGE_TEXT
            warnings.append({
                "old_case": node["case_no"],
                "old_date": r["_date_key"],
                "new_case": "見內文變更／停止適用說明",
                "new_date": "",
                "badge": WARNING_BADGE_TEXT,
                "reason": "裁判要旨或狀態含「不再援用／變更見解／違憲／停止適用」標記。",
            })
        # 偵測 3：內建指標性學說／實務見解變遷表
        ctx_blob = f"{issue_title} {law_name}{article_no} {node['case_no']} {full_blob}"
        for shift in _KNOWN_LANDMARK_SHIFTS:
            if shift["old_pattern"] in ctx_blob and any(kw in ctx_blob for kw in shift["keywords"]):
                if node["case_no"] != shift["new_case"] and not node["warning_badge"]:
                    node["warning_badge"] = WARNING_BADGE_TEXT
                    node["superseded_by"] = f"{shift['new_case']} ({shift['new_date']})"
                    warnings.append({
                        "old_case": node["case_no"],
                        "old_date": r["_date_key"],
                        "new_case": shift["new_case"],
                        "new_date": shift["new_date"],
                        "badge": WARNING_BADGE_TEXT,
                        "reason": shift["reason"],
                    })

        if len(clusters[node["stance"]]) < 8:
            clusters[node["stance"]].append(node)

    origin_node = _slim_node(origin_raw, role="origin")
    if newest_unif and origin_raw["_date_key"] and newest_unif["_date_key"] and origin_raw["_date_key"] < newest_unif["_date_key"]:
        origin_node["warning_badge"] = WARNING_BADGE_TEXT
        origin_node["superseded_by"] = f"{newest_unif.get('case_no') or newest_unif.get('case_id')} ({newest_unif['_date_key']})"

    latest_node = _slim_node(latest_raw, role="latest")
    unif_nodes = [_slim_node(u, role="unification") for u in unification_raws[:6]]

    timeline_steps = [
        {"stage": "開創見解", "items": [origin_node]},
        {"stage": "分歧分群", "counts": {k: len(v) for k, v in clusters.items()}, "clusters": clusters},
        {"stage": "統一見解節點", "items": unif_nodes},
        {"stage": "最新實務動態", "items": [latest_node]},
    ]

    return {
        "law_name": law_name,
        "article_no": article_no,
        "issue_title": issue_title,
        "total_cases": len(items),
        "origin": origin_node,
        "divergence_clusters": clusters,
        "unification_nodes": unif_nodes,
        "latest": latest_node,
        "warnings": warnings[:12],
        "has_outdated_risk": len(warnings) > 0,
        "warning_badge": WARNING_BADGE_TEXT if warnings else "",
        "timeline_steps": timeline_steps,
    }


def get_statute_evolution_report(
    law_name: str,
    article_no: str,
    *,
    db_path: Optional[Path] = None,
    max_records: int = 80,
) -> Dict[str, Any]:
    """從 `statute_issue_index.db` 讀取法條對應裁判並回傳完整實務演變譜系。"""
    from crawler_reference_judgments import (
        get_statute_issue_db_path,
        normalize_article_no,
        normalize_law_name,
        open_issue_index_db,
    )

    lw = normalize_law_name(law_name)
    ano = normalize_article_no(article_no)
    canon = f"{lw}第{ano}條"
    p = Path(db_path) if db_path else get_statute_issue_db_path()
    if not p.exists():
        return build_evolution_timeline([], law_name=lw, article_no=ano)

    recs: List[Dict[str, Any]] = []
    conn = open_issue_index_db(p, readonly=True)
    try:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "judgment_issue_labels" in tbls:
            rows = conn.execute(
                """
                SELECT case_id AS case_no, court, case_date, authority_score, is_reference_worthy,
                       stance_cluster, holding_quote
                FROM judgment_issue_labels
                WHERE canonical_statute = ?
                ORDER BY is_reference_worthy DESC, authority_score DESC, final_rank_score DESC
                LIMIT ?
                """,
                (canon, int(max_records)),
            ).fetchall()
            recs.extend(dict(r) for r in rows)
        if "reference_judgments" in tbls and len(recs) < max_records:
            for r in conn.execute(
                "SELECT case_no, court, case_date, authority_tier AS authority_score, 1 AS is_reference_worthy, "
                "official_holding FROM reference_judgments WHERE related_statutes LIKE ? LIMIT 25",
                (f'%"{canon}"%',),
            ).fetchall():
                recs.append(dict(r))
    except Exception as exc:
        logger.debug("evolution query skipped for %s: %s", canon, exc)
    finally:
        conn.close()

    return build_evolution_timeline(recs, issue_title=f"{canon} 實務見解演變譜系", law_name=lw, article_no=ano)
