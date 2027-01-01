# -*- coding: utf-8 -*-
"""
api_server.py
=============
LawExamData 三欄式 Legal Fact X-Ray IDE 獨立 REST API 與 Web UI 伺服器。
相容 FastAPI / Starlette（若未安裝則自動降級使用 Python 標準庫 ThreadingHTTPServer），
完整提供：
- POST `/api/analyze`: 四層混合爭點 X 光分析 + 條文/筆記/三代表實務附掛
- POST `/api/mutate`: 對抗式反事實案例變形 Diff
- GET `/api/statute_detail`: 查詢指定法條之條文全文、個人筆記與「具參考價值／最早／最新」三代表判決
- GET `/api/mastery_due` / POST `/api/mastery`: SM-2 遺忘曲線薄弱爭點讀寫
- GET `/api/benchmark`: 100 題 `TW-BarIssueBench` 指標查詢
"""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from crawler_reference_judgments import get_statute_issue_db_path
from engines.query_service import (
    analyze_case_bundle,
    get_distilled_rubrics_for_statute,
    get_mastery_due_bundle,
    get_refined_insights_for_statute,
    get_refined_judgment_insight,
    get_statute_detail_bundle,
    get_statute_system_tree,
    mutate_case_bundle,
    record_mastery_bundle,
)

logger = logging.getLogger(__name__)
WEB_HTML_PATH = BASE_DIR / "web" / "legal_fact_ide.html"


def _fetch_statute_bundle(
    law_name: str,
    article_no: str,
    *,
    max_issues: int = 12,
    per_issue_limit: int = 100,
) -> Dict[str, Any]:
    return dict(
        get_statute_detail_bundle(
            law_name,
            article_no,
            max_issues=max_issues,
            per_issue_limit=per_issue_limit,
            include_evolution=True,
        )
    )


def handle_api_analyze(payload: Dict[str, Any]) -> Dict[str, Any]:
    facts = str(payload.get("facts_text") or payload.get("facts") or "")
    top_k = int(payload.get("top_k") or 10)
    subject_filter = str(payload.get("subject_filter") or "")
    return dict(
        analyze_case_bundle(
            facts,
            top_k=top_k,
            subject_filter=subject_filter,
            attach_statute_bundles=True,
            max_bundles=4,
        )
    )


def handle_api_mutate(payload: Dict[str, Any]) -> Dict[str, Any]:
    facts = str(payload.get("facts_text") or payload.get("facts") or "")
    mid = payload.get("mutation_id") or payload.get("mutation_key")
    return mutate_case_bundle(facts, mutation_id=mid)


def handle_api_mastery_due(limit: int = 12) -> Dict[str, Any]:
    return get_mastery_due_bundle(limit=limit)


def handle_api_scoring_standards(law_name: str, article_no: str, limit: int = 8) -> Dict[str, Any]:
    from engines.feedback_flywheel import get_scoring_standards_for_statute
    lim = max(1, min(int(limit or 8), 30))
    items = get_scoring_standards_for_statute(law_name, article_no, limit=lim)
    distilled = get_distilled_rubrics_for_statute(law_name, article_no, limit=lim)
    return {
        "law_name": law_name,
        "article_no": article_no,
        "items": items,
        "distilled_count": len(distilled),
        "distilled_rubrics": distilled,
    }


def handle_api_statute_system_tree(law_name: str, article_no: str) -> Optional[Dict[str, Any]]:
    return get_statute_system_tree(law_name, article_no)


def handle_api_refined_insight(
    *,
    jid: str = "",
    case_no: str = "",
    law_name: str = "",
    article_no: str = "",
    limit: int = 8,
) -> Dict[str, Any]:
    if jid or case_no:
        ins = get_refined_judgment_insight(jid=jid, case_no=case_no)
        return {"found": ins is not None, "insight": ins}
    items = get_refined_insights_for_statute(law_name, article_no, limit=max(1, min(int(limit or 8), 50)))
    return {"law_name": law_name, "article_no": article_no, "count": len(items), "items": items}


def handle_api_mastery_record(payload: Dict[str, Any]) -> Dict[str, Any]:
    return record_mastery_bundle(
        issue_id=str(payload.get("issue_id") or ""),
        subject=str(payload.get("subject") or "綜合"),
        title=str(payload.get("title") or ""),
        quality=int(payload.get("quality", 3)),
    )


MAX_POST_BYTES = 2 * 1024 * 1024  # 2 MB payload guard
_BENCHMARK_CACHE_LOCK = threading.Lock()
_BENCHMARK_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_BENCHMARK_TTL_SEC = 300.0


def handle_api_benchmark(force_refresh: bool = False) -> Dict[str, Any]:
    with _BENCHMARK_CACHE_LOCK:
        now = time.monotonic()
        if (not force_refresh) and _BENCHMARK_CACHE["data"] is not None and (now - _BENCHMARK_CACHE["ts"]) < _BENCHMARK_TTL_SEC:
            return _BENCHMARK_CACHE["data"]
        from benchmarks.tw_bar_issue_bench import run_benchmark
        res = run_benchmark()
        _BENCHMARK_CACHE["data"] = res
        _BENCHMARK_CACHE["ts"] = now
        return res


class _LegalIdeHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        logger.debug("IDE HTTP: " + format, *args)

    def _send_json(self, code: int, obj: Any) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html_txt: str) -> None:
        body = html_txt.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path in ("/", "/index.html"):
                html = WEB_HTML_PATH.read_text(encoding="utf-8") if WEB_HTML_PATH.exists() else "<h1>Legal IDE HTML not found</h1>"
                self._send_html(html)
                return
            if parsed.path == "/health":
                self._send_json(200, {"status": "ok", "service": "LawExamData-Legal-IDE", "version": "2.1"})
                return
            if parsed.path == "/api/statute_detail":
                qs = parse_qs(parsed.query)
                lw = (qs.get("law") or [""])[0]
                ano = (qs.get("article") or [""])[0]
                self._send_json(200, _fetch_statute_bundle(lw, ano))
                return
            if parsed.path == "/api/mastery_due":
                qs = parse_qs(parsed.query)
                lim = max(1, min(int((qs.get("limit") or ["12"])[0]), 100))
                self._send_json(200, handle_api_mastery_due(limit=lim))
                return
            if parsed.path == "/api/benchmark":
                qs = parse_qs(parsed.query)
                refresh = (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
                self._send_json(200, handle_api_benchmark(force_refresh=refresh))
                return
            if parsed.path == "/api/scoring_standards":
                qs = parse_qs(parsed.query)
                lw = (qs.get("law_name") or qs.get("law") or [""])[0]
                ano = (qs.get("article_no") or qs.get("article") or [""])[0]
                lim = max(1, min(int((qs.get("limit") or ["8"])[0]), 30))
                self._send_json(200, handle_api_scoring_standards(lw, ano, limit=lim))
                return
            if parsed.path == "/api/statute_system_tree":
                qs = parse_qs(parsed.query)
                lw = (qs.get("law_name") or qs.get("law") or [""])[0].strip()
                ano = (qs.get("article_no") or qs.get("article") or [""])[0].strip()
                if not lw or not ano:
                    self._send_json(400, {"error": "law_name and article_no are required"})
                    return
                tree = handle_api_statute_system_tree(lw, ano)
                if tree is None:
                    self._send_json(
                        404,
                        {
                            "found": False,
                            "law_name": lw,
                            "article_no": ano,
                            "requirement_tree": {},
                            "evolution_timeline": [],
                            "cross_code_links": [],
                        },
                    )
                    return
                self._send_json(200, {"found": True, **tree})
                return
            if parsed.path == "/api/refined_insight":
                qs = parse_qs(parsed.query)
                jid = (qs.get("jid") or [""])[0].strip()
                case_no = (qs.get("case_no") or [""])[0].strip()
                lw = (qs.get("law_name") or qs.get("law") or [""])[0].strip()
                ano = (qs.get("article_no") or qs.get("article") or [""])[0].strip()
                lim = max(1, min(int((qs.get("limit") or ["8"])[0]), 50))
                if not (jid or case_no or (lw and ano)):
                    self._send_json(400, {"error": "Provide jid/case_no or law_name+article_no"})
                    return
                res = handle_api_refined_insight(jid=jid, case_no=case_no, law_name=lw, article_no=ano, limit=lim)
                if (jid or case_no) and not res.get("found"):
                    self._send_json(404, res)
                    return
                self._send_json(200, res)
                return
            if parsed.path == "/api/notes/search":
                from engines.judgment_classifier import search_user_note_chunks_fts
                qs = parse_qs(parsed.query)
                self._send_json(200, {"items": search_user_note_chunks_fts((qs.get("q") or [""])[0], limit=int((qs.get("limit") or ["10"])[0]))})
                return
            if parsed.path == "/api/media_manifest":
                from config import DATA_DIR
                mp = Path(DATA_DIR) / "unocr_media_manifest.json"
                self._send_json(200, json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else {"count": 0, "items": []})
                return
            self._send_json(404, {"error": f"Unknown path: {parsed.path}"})
        except Exception as exc:
            logger.exception("IDE GET %s error", parsed.path)
            self._send_json(500, {"error": str(exc)})

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._send_json(400, {"error": "Invalid Content-Length header"})
            return
        if length < 0 or length > MAX_POST_BYTES:
            body = json.dumps({"error": f"Payload exceeds {MAX_POST_BYTES} bytes limit"}, ensure_ascii=False).encode("utf-8")
            self.send_response(413)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True
            return
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            self._send_json(400, {"error": f"Invalid JSON: {exc}"})
            return
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/analyze":
                self._send_json(200, handle_api_analyze(payload))
            elif parsed.path == "/api/mutate":
                self._send_json(200, handle_api_mutate(payload))
            elif parsed.path == "/api/mastery":
                self._send_json(200, handle_api_mastery_record(payload))
            elif parsed.path == "/api/feedback/xray":
                from engines.feedback_flywheel import record_xray_feedback
                self._send_json(
                    200,
                    record_xray_feedback(
                        fact_text=str(payload.get("fact_text") or payload.get("facts_text") or ""),
                        issue_id=str(payload.get("issue_id") or ""),
                        is_positive=bool(payload.get("is_positive", True)),
                        missed_positive=bool(payload.get("missed_positive", False)),
                        source_view=str(payload.get("source_view") or "legal_fact_ide"),
                        expected_issues=payload.get("expected_issues"),
                        rejected_issue=str(payload.get("rejected_issue") or ""),
                    ),
                )
            elif parsed.path == "/api/feedback/label":
                from engines.feedback_flywheel import set_label_override
                self._send_json(
                    200,
                    set_label_override(
                        norm_key=str(payload.get("norm_key") or ""),
                        issue_id=str(payload.get("issue_id") or ""),
                        override_stance=str(payload.get("override_stance") or ""),
                        rank_delta=float(payload.get("rank_delta") or 0.0),
                        is_excluded=payload.get("is_excluded"),
                        short_title_override=str(payload.get("short_title_override") or ""),
                        source_view=str(payload.get("source_view") or "legal_fact_ide"),
                    ),
                )
            elif parsed.path == "/api/notes/quick":
                from engines.feedback_flywheel import add_quick_user_note
                self._send_json(
                    200,
                    add_quick_user_note(
                        law_name=str(payload.get("law_name") or ""),
                        article_no=str(payload.get("article_no") or ""),
                        note_text=str(payload.get("note_text") or ""),
                        subject=str(payload.get("subject") or ""),
                    ),
                )
            else:
                self._send_json(404, {"error": f"Unknown path: {parsed.path}"})
        except Exception as exc:
            logger.exception("IDE POST %s error", parsed.path)
            self._send_json(500, {"error": str(exc)})


def run_server(host: str = "127.0.0.1", port: int = 8765) -> None:
    srv = ThreadingHTTPServer((host, port), _LegalIdeHandler)
    logger.info("Legal Fact X-Ray IDE running at http://%s:%d", host, port)
    try:
        srv.serve_forever()
    finally:
        srv.server_close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    run_server()
