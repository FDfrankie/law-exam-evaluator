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

from crawler_reference_judgments import extract_related_statutes, get_statute_issue_db_path, normalize_article_no, normalize_law_name
from fact_issue_engine import get_due_weak_issues, get_fact_issue_engine, record_issue_mastery
from legal_issue_labeller import get_statute_fused_issues_and_reps

logger = logging.getLogger(__name__)
WEB_HTML_PATH = BASE_DIR / "web" / "legal_fact_ide.html"


def _fetch_statute_bundle(
    law_name: str,
    article_no: str,
    *,
    max_issues: int = 12,
    per_issue_limit: int = 100,
) -> Dict[str, Any]:
    lw = normalize_law_name(law_name)
    ano = normalize_article_no(article_no)
    article_text = ""
    try:
        from six_codes_engine import get_article_content
        article_text = get_article_content(lw, ano) or ""
    except Exception as exc:
        logger.debug("six_codes get_article_content skipped: %s", exc)
    fused = get_statute_fused_issues_and_reps(
        lw,
        ano,
        extra_limit=20,
        max_issues=max_issues,
        per_issue_limit=per_issue_limit,
    )
    try:
        from jurisprudence_evolution import get_statute_evolution_report
        fused["evolution_timeline"] = get_statute_evolution_report(lw, ano)
    except Exception as exc:
        logger.debug("IDE evolution timeline skipped: %s", exc)
    fused["law_name"] = lw
    fused["article_no"] = ano
    fused["article_text"] = article_text
    return fused


def handle_api_analyze(payload: Dict[str, Any]) -> Dict[str, Any]:
    facts = str(payload.get("facts_text") or payload.get("facts") or "")
    top_k = int(payload.get("top_k") or 10)
    subject_filter = str(payload.get("subject_filter") or "")
    engine = get_fact_issue_engine()
    res = engine.analyze_case(facts, top_k=top_k, subject_filter=subject_filter)

    # 預先為 Top 4 核心條文附帶小六法全文與「具參考價值／最早／最新」三代表判決摘要
    statute_bundles: Dict[str, Dict[str, Any]] = {}
    cand_stats: list[str] = list(res.get("statutes") or [])
    for iss in res.get("issues", [])[:6]:
        for st in iss.get("statutes", []):
            if st not in cand_stats:
                cand_stats.append(st)
    for st in cand_stats[:4]:
        norm_l = extract_related_statutes(st, limit=1)
        st_str = norm_l[0] if norm_l else st
        if "第" in st_str and st_str.endswith("條"):
            lw, rest = st_str.split("第", 1)
            ano = rest[:-1]
            statute_bundles[st_str] = _fetch_statute_bundle(lw, ano, max_issues=5, per_issue_limit=40)
    res["statute_bundles"] = statute_bundles
    return res


def handle_api_mutate(payload: Dict[str, Any]) -> Dict[str, Any]:
    facts = str(payload.get("facts_text") or payload.get("facts") or "")
    mid = payload.get("mutation_id") or payload.get("mutation_key")
    engine = get_fact_issue_engine()
    muts = engine.mutate_case_facts(facts, mutation_id=mid)
    return {"mutations": muts, "primary": (muts[0] if muts else {})}


def handle_api_mastery_due(limit: int = 12) -> Dict[str, Any]:
    dbp = get_statute_issue_db_path()
    return {"due_issues": get_due_weak_issues(dbp, limit=limit)}


def handle_api_mastery_record(payload: Dict[str, Any]) -> Dict[str, Any]:
    dbp = get_statute_issue_db_path()
    return record_issue_mastery(
        dbp,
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
