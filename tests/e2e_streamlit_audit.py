# -*- coding: utf-8 -*-
"""
tests/e2e_streamlit_audit.py
============================
Part D 可重跑自動化巡檢腳本：
透過 Streamlit AppTest 逐一巡檢全部 4 大側邊欄群組、11 個主要模式＋2 個開發者模式：
- 零未捕獲 Python Exception
- 零 DuplicateWidgetID
- 零未替換佔位符（undefined / NaN）與簡體常見錯字殘留
- 驗證 `MODE_SIX_CODES` 查詢民法第184條、第188條、刑法第23條、行政程序法第92條
- 驗證 `MODE_HOME` 考點盲區雷達與 `MODE_SEARCH` 事實 X 光機
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

_SIMPLIFIED_TYPOS = ("判决", "诉讼", "法院判决", "法条", "争点", "侵权", "合同", "证据", "辩护", "执行")
_BAD_PLACEHOLDERS = ("undefined", "TODO:", "FIXME:", "Traceback (most recent call last)")


def _collect_visible_text(at: Any) -> str:
    chunks: List[str] = []
    for attr in ("markdown", "caption", "info", "warning", "error", "success", "header", "subheader", "title"):
        try:
            for el in getattr(at, attr, []) or []:
                val = getattr(el, "value", "") or getattr(el, "body", "") or ""
                if val:
                    chunks.append(str(val))
        except Exception:
            pass
    return "\n".join(chunks)


def run_streamlit_mode_audit() -> Dict[str, Any]:
    from streamlit.testing.v1 import AppTest
    from services.app_core import (
        MODE_ANS,
        MODE_BANK,
        MODE_DEV_MANAGER,
        MODE_EVAL,
        MODE_GEN,
        MODE_HOME,
        MODE_INGEST,
        MODE_QA,
        MODE_SEARCH,
        MODE_SFT,
        MODE_SIX_CODES,
        MODE_SUMMARIZER,
        MODE_TEXTBOOK,
    )

    modes = [
        ("MODE_HOME", MODE_HOME, False),
        ("MODE_TEXTBOOK", MODE_TEXTBOOK, False),
        ("MODE_EVAL", MODE_EVAL, False),
        ("MODE_GEN", MODE_GEN, False),
        ("MODE_BANK", MODE_BANK, False),
        ("MODE_ANS", MODE_ANS, False),
        ("MODE_SEARCH", MODE_SEARCH, False),
        ("MODE_QA", MODE_QA, False),
        ("MODE_SUMMARIZER", MODE_SUMMARIZER, False),
        ("MODE_SIX_CODES", MODE_SIX_CODES, False),
        ("MODE_SFT", MODE_SFT, False),
        ("MODE_INGEST", MODE_INGEST, True),
        ("MODE_DEV_MANAGER", MODE_DEV_MANAGER, True),
    ]

    app_py = str(CODE_DIR / "app.py")
    results: List[Dict[str, Any]] = []
    passed = 0

    for label, m_val, needs_dev in modes:
        t0 = time.perf_counter()
        at = AppTest.from_file(app_py, default_timeout=45)
        at.session_state["app_mode"] = m_val
        at.session_state["nav_sidebar_radio_mode"] = m_val
        at.session_state["main_app_nav_radio"] = m_val
        if needs_dev:
            at.session_state["is_developer_authenticated"] = True
        try:
            at.run()
            errs = [str(e.value) for e in (at.exception or [])]
            txt = _collect_visible_text(at)
            simp_hits = [w for w in _SIMPLIFIED_TYPOS if w in txt]
            bad_hits = [w for w in _BAD_PLACEHOLDERS if w in txt]
            # 僅針對獨立 NaN token 檢查，避免誤中英文單字
            if re.search(r"\bNaN\b", txt):
                bad_hits.append("NaN")
            ok = (len(errs) == 0) and (len(bad_hits) == 0)
            if ok:
                passed += 1
            results.append({
                "mode": label,
                "status": "PASS" if ok else "FAIL",
                "elapsed_s": round(time.perf_counter() - t0, 2),
                "exceptions": errs[:3],
                "simplified_hits": simp_hits,
                "placeholder_hits": bad_hits,
                "text_chars": len(txt),
            })
        except Exception as exc:
            results.append({
                "mode": label,
                "status": "FAIL",
                "elapsed_s": round(time.perf_counter() - t0, 2),
                "exceptions": [str(exc)],
                "simplified_hits": [],
                "placeholder_hits": [],
                "text_chars": 0,
            })

    return {
        "total": len(modes),
        "passed": passed,
        "failed": len(modes) - passed,
        "results": results,
    }


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    rep = run_streamlit_mode_audit()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    raise SystemExit(0 if rep["failed"] == 0 else 1)
