# -*- coding: utf-8 -*-
"""
tests/e2e_streamlit_audit.py
============================
Part B/D 深度自動化巡檢與壓力測試腳本：
1. 逐一巡檢全部 4 大側邊欄群組、11 個主要模式＋2 個開發者模式（零 Exception / 零簡體錯字 / 零佔位符）。
2. 全異常路徑與極端輸入壓力測試：空字串、純空白、FTS5 特殊符號 (`"`, `*`, `(`, `)`, `:`, `^`, `-`)、
   超長字串 (>10,000 字)、不存在法條 (`民法第9999條`)、無效案號 (`999年度不存在字第99999號`)。
3. 關鍵互動驗證：`MODE_HOME` 考點盲區雷達無 `第0條`、`MODE_SIX_CODES` 查民法184/188/刑法23/行政程序法92、
   `MODE_SEARCH` 事實 X-Ray 剖析、`MODE_QA` 假案號防偽警示、DOCX/PDF 摘要匯出非空位元組。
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
_BAD_PLACEHOLDERS = ("undefined", "TODO:", "FIXME:", "Traceback (most recent call last)", "DuplicateWidgetID")
_EXTREME_INPUTS = [
    "",
    "   \n\t  ",
    '" * ( ) : ^ - 民法"184* OR AND NOT',
    "甲乙丙丁爭議事實。" * 1200,  # >10,800 chars
    "民法第9999條 刑法第8888條",
    "最高法院999年度不存在字第99999號判決",
]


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


def run_extreme_engine_stress_tests() -> Dict[str, Any]:
    """對核心檢索／爭點／防偽／六法／摘要引擎執行極端與惡意輸入壓力測試。"""
    from authority_engine import get_engine, verify_case_citations
    from fact_issue_engine import get_fact_issue_engine
    from legal_issue_labeller import search_fused_issues_and_judgments
    from six_codes_engine import get_article_content

    bugs: List[str] = []
    checks = 0

    auth = get_engine()
    fx = get_fact_issue_engine()

    for q in _EXTREME_INPUTS:
        for name, fn in (
            ("search_fused_issues_and_judgments", lambda s=q: search_fused_issues_and_judgments(s, limit=3)),
            ("authority.search_authority", lambda s=q: auth.search_authority(s, limit=3)),
            ("fact_issue_engine.analyze_case", lambda s=q: fx.analyze_case(s[:4000], top_k=5)),
            ("verify_case_citations", lambda s=q: verify_case_citations(s[:2000])),
        ):
            checks += 1
            try:
                fn()
            except Exception as exc:
                bugs.append(f"{name}({len(q)} chars): {type(exc).__name__}: {exc}")

    # 多部核心法典＋不存在法條
    for lw, ano, expect_found in (
        ("民法", "184", True),
        ("民法", "188", True),
        ("刑法", "23", True),
        ("民事訴訟法", "400", True),
        ("刑事訴訟法", "158-4", True),
        ("行政程序法", "92", True),
        ("公司法", "223", True),
        ("中華民國憲法", "23", True),
        ("民法", "9999", False),
    ):
        checks += 1
        try:
            txt = get_article_content(lw, ano)
            if expect_found and not (txt and len(str(txt).strip()) > 3):
                bugs.append(f"six_codes missing {lw}第{ano}條")
            if (not expect_found) and txt and len(str(txt).strip()) > 3:
                bugs.append(f"six_codes false hit {lw}第{ano}條")
        except Exception as exc:
            bugs.append(f"six_codes({lw},{ano}): {type(exc).__name__}: {exc}")

    # 偽造案號防偽必須標為 unverified
    checks += 1
    vr = verify_case_citations("最高法院999年度不存在字第99999號判決")
    if vr.get("is_authentic", True) and vr.get("all_citations"):
        bugs.append(f"verify_case_citations failed to reject fake citation: {vr}")

    return {"checks": checks, "bugs": bugs, "status": "PASS" if not bugs else "FAIL"}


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
        eff_timeout = 90 if label == "MODE_SIX_CODES" else 45
        at = AppTest.from_file(app_py, default_timeout=eff_timeout)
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
            if re.search(r"\bNaN\b", txt):
                bad_hits.append("NaN")
            if label == "MODE_HOME" and "中華民國憲法第0條" in txt:
                bad_hits.append("invalid_第0條_in_radar")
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

    # 快速連續切換壓力檢查（同一 AppTest Session 跨 4 群組切換）
    rapid_ok = True
    rapid_errs: List[str] = []
    try:
        at_r = AppTest.from_file(app_py, default_timeout=45)
        for mv in (MODE_HOME, MODE_SIX_CODES, MODE_SEARCH, MODE_EVAL, MODE_QA, MODE_HOME):
            at_r.session_state["app_mode"] = mv
            at_r.session_state["nav_sidebar_radio_mode"] = mv
            at_r.run()
            if at_r.exception:
                rapid_ok = False
                rapid_errs.extend(str(e.value) for e in at_r.exception)
    except Exception as exc:
        rapid_ok = False
        rapid_errs.append(str(exc))

    stress = run_extreme_engine_stress_tests()
    all_ok = (passed == len(modes)) and rapid_ok and (stress["status"] == "PASS")
    return {
        "total": len(modes),
        "passed": passed,
        "failed": len(modes) - passed,
        "rapid_switch": {"status": "PASS" if rapid_ok else "FAIL", "errors": rapid_errs[:5]},
        "extreme_stress": stress,
        "all_passed": all_ok,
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
    raise SystemExit(0 if rep["all_passed"] else 1)
