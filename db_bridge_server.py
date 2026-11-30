# -*- coding: utf-8 -*-
"""
db_bridge_server.py
===================
輕量級 FastAPI 本機百萬裁判資料庫遠端橋接伺服器。
用途：
  當本機擁有完整 797 萬+ 筆 `judicial_1m_index.db` 與 `judicial_authority.db`，
  而 Streamlit Cloud（或其他裝置）需即時查詢完整大庫時，可於本機啟動本伺服器並搭配 Cloudflare Tunnel / ngrok，
  於 Streamlit Secrets 設定 `LOCAL_DB_API_URL=https://your-tunnel-url` 即可無縫穿透查詢。

啟動指令：
  uvicorn db_bridge_server:app --host 127.0.0.1 --port 8765
  或 python db_bridge_server.py
"""

from typing import Any, Dict, Optional
import hmac
import logging
import os
import re

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from build_million_judgments_db import get_million_db_engine
from judicial_appeal_chain import get_appeal_chain_engine
from authority_engine import get_engine as get_authority_engine

logger = logging.getLogger(__name__)

_PATH_KEYS_TO_REDACT = frozenset({
    "path",
    "index_db_path",
    "db_path",
    "shards_dir",
    "base_dir",
    "inbox_dir",
})
import threading
from fastapi import Request

_LOCAL_PATH_RE = re.compile(r"(?:[A-Za-z]:[/\\][^\s]+|\\\\[^\s]+|file://[^\s]+|~/[^\s]+)")
_DB_QUERY_SEMAPHORE = threading.BoundedSemaphore(value=max(1, int(os.getenv("DB_BRIDGE_MAX_CONCURRENCY", "4"))))
_DEBUG_DOCS = os.getenv("DB_BRIDGE_DEBUG", "").strip() == "1"

# Prevent bridge server from recursively calling itself via LOCAL_DB_API_URL
os.environ["DB_BRIDGE_DISABLE_REMOTE_FALLBACK"] = "1"

app = FastAPI(
    title="LawExamData Judicial DB Bridge API",
    version="1.0.0",
    description="高速唯讀穿透查詢本機 797 萬筆裁判索引與權威判例庫",
    docs_url="/docs" if _DEBUG_DOCS else None,
    redoc_url="/redoc" if _DEBUG_DOCS else None,
    openapi_url="/openapi.json" if _DEBUG_DOCS else None,
)

_cors_origins_raw = os.getenv("DB_BRIDGE_CORS_ORIGINS", "").strip()
_cors_origins = [o.strip() for o in _cors_origins_raw.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


def _get_bridge_token() -> str:
    return os.getenv("DB_BRIDGE_TOKEN", "").strip()


def verify_bearer_token(authorization: Optional[str] = Header(default=None)) -> None:
    """Validate optional Bearer token configured via DB_BRIDGE_TOKEN."""
    expected = _get_bridge_token()
    if not expected:
        if os.getenv("DB_BRIDGE_ALLOW_UNAUTH", "").strip() == "1":
            return
        raise HTTPException(
            status_code=503,
            detail="DB_BRIDGE_TOKEN is not configured; anonymous access denied.",
        )
    if not authorization:
        raise HTTPException(
            status_code=401,
            detail="Missing Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail="Invalid authorization scheme; expected Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    provided = parts[1].strip()
    if not provided or not hmac.compare_digest(
        provided.encode("utf-8"), expected.encode("utf-8")
    ):
        raise HTTPException(
            status_code=401,
            detail="Invalid Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _redact_value(val: Any) -> Any:
    if isinstance(val, dict):
        return _redact_local_paths(val)
    if isinstance(val, list):
        out = []
        for item in val:
            if isinstance(item, str) and _LOCAL_PATH_RE.match(item.strip()):
                continue
            out.append(_redact_value(item))
        return out
    return val


def _redact_local_paths(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Remove local filesystem path fields and path-like string values recursively."""
    cleaned: Dict[str, Any] = {}
    for key, val in payload.items():
        if key in _PATH_KEYS_TO_REDACT:
            continue
        if isinstance(val, str) and _LOCAL_PATH_RE.match(val.strip()):
            continue
        cleaned[key] = _redact_value(val)
    return cleaned


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return clean JSON error without leaking raw tracebacks or local paths."""
    logger.exception("Unhandled error in db_bridge_server on %s", request.url.path)
    return JSONResponse(
        status_code=500,
        content={"ok": False, "error": "Internal server error"},
    )


@app.get("/health")
def health():
    eng = get_million_db_engine()
    avail = bool(eng.is_available())
    if not avail:
        raise HTTPException(status_code=503, detail="Database engine unavailable")
    return {
        "ok": True,
        "available": True,
    }


@app.get("/stats", dependencies=[Depends(verify_bearer_token)])
def stats():
    eng = get_million_db_engine()
    raw_info = eng.get_db_info()
    info = _redact_local_paths(raw_info) if isinstance(raw_info, dict) else {}
    try:
        auth_eng = get_authority_engine()
        try:
            raw_auth = auth_eng.get_authority_stats(read_only=True)
        except TypeError:
            raw_auth = auth_eng.get_authority_stats()
        auth_stats = _redact_local_paths(raw_auth) if isinstance(raw_auth, dict) else {}
    except Exception:
        auth_stats = {}
    return {**info, "authority": auth_stats}


@app.get("/search", dependencies=[Depends(verify_bearer_token)])
def search(
    query: str = Query(default="", max_length=500),
    jud_year: str = Query(default="", max_length=32),
    jud_word: str = Query(default="", max_length=64),
    jud_no: str = Query(default="", max_length=32),
    case_cause: str = Query(default="", max_length=128),
    main_holding: str = Query(default="", max_length=500),
    argument_issue: str = Query(default="", max_length=500),
    cited_laws: str = Query(default="", max_length=256),
    case_type: str = Query(default="全部", max_length=64),
    court_system: str = Query(default="全部法院 (全體司法體系)", max_length=128),
    filter_no_legal_issue: bool = True,
    top_k: int = Query(default=20, ge=1, le=100),
):
    with _DB_QUERY_SEMAPHORE:
        eng = get_million_db_engine()
        res = eng.search_fts_and_meta(
            query=query,
            jud_year=jud_year,
            jud_word=jud_word,
            jud_no=jud_no,
            case_cause=case_cause,
            main_holding=main_holding,
            argument_issue=argument_issue,
            cited_laws=cited_laws,
            case_type=case_type,
            court_system=court_system,
            filter_no_legal_issue=filter_no_legal_issue,
            top_k=top_k,
        )
        return _redact_local_paths(res) if isinstance(res, dict) else [_redact_local_paths(r) if isinstance(r, dict) else r for r in (res or [])]


@app.get("/lookup", dependencies=[Depends(verify_bearer_token)])
def lookup(citation: str = Query(..., max_length=500)):
    with _DB_QUERY_SEMAPHORE:
        eng = get_million_db_engine()
        res = eng.find_by_citation(citation)
        return _redact_local_paths(res) if isinstance(res, dict) else {"found": False, "citation": citation}


@app.get("/redirect", dependencies=[Depends(verify_bearer_token)])
def redirect_target(case_id: str = Query(..., max_length=200)):
    with _DB_QUERY_SEMAPHORE:
        eng = get_million_db_engine()
        res = eng.get_redirect_target(case_id)
        return _redact_local_paths(res) if isinstance(res, dict) else {"is_redirect": False, "case_id": case_id}


@app.get("/appeal_chain", dependencies=[Depends(verify_bearer_token)])
def appeal_chain(
    case_id: str = Query(default="", max_length=200),
    court: str = Query(default="", max_length=128),
    year: str = Query(default="", max_length=32),
    word: str = Query(default="", max_length=64),
    no: str = Query(default="", max_length=32),
):
    with _DB_QUERY_SEMAPHORE:
        res = get_appeal_chain_engine().get_appeal_chain(
            case_id=case_id, court=court, year=year, word=word, no=no
        )
        return _redact_local_paths(res) if isinstance(res, dict) else res


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8765)
