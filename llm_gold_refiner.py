# -*- coding: utf-8 -*-
"""
llm_gold_refiner.py
===================
Part B: Top 3,000～5,000 黃金裁判「LLM 語意精標與結構化摘要管線」。

特性：
1. 按權威優先級選取黃金池：大法庭裁定 → 憲法法庭判決／釋字 → 最高／最高行具參考價值裁判。
2. 產出結構化 JSON：
   `core_issue_name`, `stance`, `is_superseded`, `superseded_reason`,
   `plain_summary`, `keywords`, `verified_statutes`。
3. 嚴格防幻覺核驗閘門：每條 `verified_statutes` 必須實質命中
   `six_codes_engine.get_article_content()`（100% Strict Groundedness）；未命中者自動剔除。
4. 支援指數退避重試、速率限制、斷點續跑 (`llm_refine_checkpoints`)、`%TEMP%` 安全寫入，
   以及無 API Key 時的優雅降級與可注入 `llm_callable` 完整 Mock 測試。
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

from crawler_reference_judgments import get_statute_issue_db_path

logger = logging.getLogger(__name__)

_VALID_STANCES = {"肯定說", "否定說", "折衷說", "其他實務見解"}

_LLM_EXTRA_COLS = (
    ("llm_issue_name", "TEXT DEFAULT ''"),
    ("llm_stance", "TEXT DEFAULT ''"),
    ("llm_superseded", "INTEGER DEFAULT 0"),
    ("llm_superseded_reason", "TEXT DEFAULT ''"),
    ("llm_summary", "TEXT DEFAULT ''"),
    ("llm_keywords_json", "TEXT DEFAULT '[]'"),
    ("llm_statutes_json", "TEXT DEFAULT '[]'"),
)


def ensure_llm_refiner_schema(conn: sqlite3.Connection) -> None:
    """冪等補齊 `judgment_issue_labels` 之 LLM 精標欄位與斷點續跑檢查表。"""
    existing = {r[1] for r in conn.execute("PRAGMA table_info(judgment_issue_labels)").fetchall()}
    for col_name, col_def in _LLM_EXTRA_COLS:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE judgment_issue_labels ADD COLUMN {col_name} {col_def};")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS llm_refine_checkpoints (
            norm_key TEXT PRIMARY KEY,
            case_id TEXT,
            status TEXT,
            grounded_ratio REAL DEFAULT 1.0,
            rejected_statutes_json TEXT DEFAULT '[]',
            updated_at TEXT
        )
        """
    )
    conn.commit()


def _strict_verify_statute(canon: str) -> bool:
    s = str(canon or "").strip()
    m = re.match(r"^([\u4e00-\u9fff]{1,32}?(?:法|條例|規則|通則|細則|辦法|標準|憲法))第([1-9]\d*(?:-\d+)?)條", s)
    if not m:
        return False
    law_n, art_n = m.group(1), m.group(2)
    try:
        from six_codes_engine import get_article_content
        txt = get_article_content(law_n, art_n)
        if not txt and law_n == "憲法":
            txt = get_article_content("中華民國憲法", art_n)
        elif not txt and law_n == "刑法":
            txt = get_article_content("中華民國刑法", art_n)
        return bool(txt and len(str(txt).strip()) > 3)
    except Exception:
        return False


def validate_and_ground_llm_payload(
    raw_obj: Dict[str, Any],
    *,
    statute_verifier: Optional[Callable[[str], bool]] = None,
) -> Dict[str, Any]:
    """驗證 LLM 結構化 JSON 並以確定性六法核驗剔除任何幻覺條文。"""
    verifier = statute_verifier or _strict_verify_statute
    core_issue = str(raw_obj.get("core_issue_name") or "").strip()[:80]
    stance = str(raw_obj.get("stance") or "其他實務見解").strip()
    if stance not in _VALID_STANCES:
        stance = "其他實務見解"
    is_sup = 1 if bool(raw_obj.get("is_superseded")) else 0
    sup_reason = str(raw_obj.get("superseded_reason") or "").strip()[:240]
    summary = str(raw_obj.get("plain_summary") or "").strip()[:320]
    keywords = [str(k).strip()[:24] for k in (raw_obj.get("keywords") or []) if str(k).strip()][:10]

    raw_stats = [str(s).strip() for s in (raw_obj.get("verified_statutes") or []) if str(s).strip()]
    accepted_stats: List[str] = []
    rejected_stats: List[str] = []
    for st in raw_stats:
        if verifier(st):
            if st not in accepted_stats:
                accepted_stats.append(st)
        else:
            rejected_stats.append(st)

    total_st = len(accepted_stats) + len(rejected_stats)
    grounded_ratio = (len(accepted_stats) / total_st) if total_st > 0 else 1.0
    is_valid = bool(core_issue and len(summary) >= 12)
    return {
        "valid": is_valid,
        "core_issue_name": core_issue,
        "stance": stance,
        "is_superseded": is_sup,
        "superseded_reason": sup_reason,
        "plain_summary": summary,
        "keywords": keywords,
        "verified_statutes": accepted_stats,
        "rejected_statutes": rejected_stats,
        "grounded_ratio": round(grounded_ratio, 4),
    }


def _extract_json_dict(text: str) -> Dict[str, Any]:
    s = str(text or "").strip()
    m = re.search(r"\{[\s\S]*\}", s)
    if not m:
        return {}
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _build_gemini_callable(model_name: str = "gemini-2.5-flash") -> Optional[Callable[[str], str]]:
    try:
        from config import get_gemini_api_key
        key = get_gemini_api_key()
        if not key:
            return None
        from google import genai
        client = genai.Client(api_key=key)

        def _call(prompt: str) -> str:
            resp = client.models.generate_content(model=model_name, contents=prompt)
            return str(getattr(resp, "text", "") or "")

        return _call
    except Exception as exc:
        logger.warning("Gemini client unavailable: %s", exc)
        return None


def _build_refine_prompt(row: Dict[str, Any]) -> str:
    return (
        "請擔任台灣司律國考裁判精標專家，嚴格依據下方真實裁判摘要輸出 JSON 物件（禁止捏造未出現之法條）：\n"
        "欄位要求：\n"
        '- "core_issue_name": 精準核心爭點名稱（8~28字）\n'
        '- "stance": 僅限 "肯定說" / "否定說" / "折衷說" / "其他實務見解"\n'
        '- "is_superseded": true/false（是否明示已遭較新大法庭/憲判/修法推翻或不再援用）\n'
        '- "superseded_reason": 若 is_superseded 為 true 請簡述理由，否則 ""\n'
        '- "plain_summary": 1~2 句白話司律考點摘要（20~120字）\n'
        '- "keywords": 3~6 個專有爭點關鍵詞陣列\n'
        '- "verified_statutes": 引用之標準法條陣列（例：["民法第184條"]）\n\n'
        f"案號：{row.get('case_id')}\n"
        f"法院：{row.get('court')} ｜ 日期：{row.get('case_date')}\n"
        f"目前法條：{row.get('canonical_statute')}\n"
        f"要旨：{str(row.get('holding_quote') or '')[:900]}\n"
    )


def get_llm_refine_status(db_path: Optional[Path] = None) -> Dict[str, Any]:
    p = Path(db_path) if db_path else get_statute_issue_db_path()
    if not p.exists():
        return {"db_exists": False, "llm_verified_rows": 0, "checkpoint_rows": 0}
    conn = sqlite3.connect(f"{p.resolve().as_uri()}?mode=ro", uri=True, timeout=30.0)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(judgment_issue_labels)").fetchall()}
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        # 優先讀取輕量檢查點表，避免在 DriveFS 掃描 1.88M 列未索引 llm_verified
        if "llm_refine_checkpoints" in tbls:
            cp_cnt = conn.execute("SELECT COUNT(*) FROM llm_refine_checkpoints").fetchone()[0]
            v_cnt = conn.execute("SELECT COUNT(*) FROM llm_refine_checkpoints WHERE status = 'ok'").fetchone()[0]
        else:
            cp_cnt = 0
            v_cnt = 0
        return {
            "db_exists": True,
            "has_extended_schema": ("llm_summary" in cols),
            "llm_verified_rows": int(v_cnt),
            "checkpoint_rows": int(cp_cnt),
        }
    finally:
        conn.close()


def refine_gold_judgments(
    *,
    db_path: Optional[Path] = None,
    limit: int = 3000,
    rate_limit_sec: float = 0.25,
    max_retries: int = 3,
    llm_callable: Optional[Callable[[str], str]] = None,
    statute_verifier: Optional[Callable[[str], bool]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    對黃金池（大法庭 → 憲判／釋字 → 最高／最高行具參考價值裁判）執行可斷點續跑之 LLM 精標，
    於本地 `%TEMP%` 暫存副本安全寫回並原子替換（零 DriveFS WAL 殘留）。
    """
    t0 = time.perf_counter()
    target_db = Path(db_path) if db_path else get_statute_issue_db_path()
    if not target_db.exists():
        return {"status": "missing_db", "refined": 0}

    caller = llm_callable if llm_callable is not None else (None if dry_run else _build_gemini_callable())
    if caller is None and not dry_run:
        return {
            "status": "skipped_no_api_key",
            "message": "未偵測到 GEMINI_API_KEY；請設定於環境變數或 Streamlit Secrets 後重試。",
            "refined": 0,
            "skipped": 0,
            "rejected_statutes_total": 0,
        }

    # 小型測試 DB 直接操作；大型 DriveFS DB 複製至 %TEMP% 暫存安全寫入
    use_stage = target_db.stat().st_size > 20 * 1024 * 1024 and not dry_run
    work_db = (Path(tempfile.gettempdir()) / f"lawexam_llm_refine_{target_db.stem}.db") if use_stage else target_db
    if use_stage:
        if work_db.exists():
            work_db.unlink()
        shutil.copy2(str(target_db), str(work_db))

    conn = sqlite3.connect(str(work_db), timeout=30.0)
    conn.row_factory = sqlite3.Row
    stats: Dict[str, Any] = {
        "status": "dry_run" if dry_run else "ok",
        "candidates": 0,
        "refined": 0,
        "skipped_invalid": 0,
        "failed": 0,
        "rejected_statutes_total": 0,
        "accepted_statutes_total": 0,
        "resumed_from_checkpoint": 0,
    }
    try:
        if not dry_run:
            conn.execute("PRAGMA journal_mode = DELETE;")
            ensure_llm_refiner_schema(conn)
            done_nks: Set[str] = {
                str(r[0])
                for r in conn.execute("SELECT norm_key FROM llm_refine_checkpoints WHERE status = 'ok'").fetchall()
            }
        else:
            done_nks = set()
        stats["resumed_from_checkpoint"] = len(done_nks)

        pool = conn.execute(
            """
            SELECT label_id, norm_key, case_id, court, case_date, canonical_statute, holding_quote,
                   authority_score, is_reference_worthy, llm_verified
            FROM judgment_issue_labels
            WHERE is_substantive_holding = 1
              AND (authority_score >= 95 OR is_reference_worthy = 1)
            ORDER BY authority_score DESC, is_reference_worthy DESC, final_rank_score DESC
            LIMIT ?
            """,
            (int(limit * 2),),
        ).fetchall()

        selected: List[Dict[str, Any]] = []
        seen_nk: Set[str] = set()
        for r in pool:
            nk = str(r["norm_key"])
            if nk in seen_nk or nk in done_nks:
                continue
            seen_nk.add(nk)
            selected.append(dict(r))
            if len(selected) >= int(limit):
                break
        stats["candidates"] = len(selected)
        if dry_run:
            stats["sample_case_ids"] = [x["case_id"] for x in selected[:5]]
            return stats

        for idx, row in enumerate(selected, 1):
            prompt = _build_refine_prompt(row)
            raw_text = ""
            ok_call = False
            for attempt in range(max(1, int(max_retries))):
                try:
                    raw_text = caller(prompt)
                    ok_call = True
                    break
                except Exception as exc:
                    wait_s = min(8.0, (2 ** attempt) * 0.5)
                    logger.warning("LLM refine retry %d for %s: %s (sleep %.1fs)", attempt + 1, row["case_id"], exc, wait_s)
                    if attempt < max_retries - 1:
                        time.sleep(wait_s)
            if not ok_call:
                stats["failed"] += 1
                continue

            parsed = validate_and_ground_llm_payload(_extract_json_dict(raw_text), statute_verifier=statute_verifier)
            stats["rejected_statutes_total"] += len(parsed["rejected_statutes"])
            stats["accepted_statutes_total"] += len(parsed["verified_statutes"])
            now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")

            if not parsed["valid"]:
                stats["skipped_invalid"] += 1
                conn.execute(
                    "INSERT OR REPLACE INTO llm_refine_checkpoints (norm_key, case_id, status, grounded_ratio, rejected_statutes_json, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (row["norm_key"], row["case_id"], "invalid", parsed["grounded_ratio"], json.dumps(parsed["rejected_statutes"], ensure_ascii=False), now_iso),
                )
                continue

            conn.execute(
                """
                UPDATE judgment_issue_labels
                SET llm_verified = 1,
                    stance_cluster = CASE WHEN length(?) > 0 THEN ? ELSE stance_cluster END,
                    llm_issue_name = ?,
                    llm_stance = ?,
                    llm_superseded = ?,
                    llm_superseded_reason = ?,
                    llm_summary = ?,
                    llm_keywords_json = ?,
                    llm_statutes_json = ?
                WHERE norm_key = ?
                """,
                (
                    parsed["stance"], parsed["stance"],
                    parsed["core_issue_name"],
                    parsed["stance"],
                    parsed["is_superseded"],
                    parsed["superseded_reason"],
                    parsed["plain_summary"],
                    json.dumps(parsed["keywords"], ensure_ascii=False),
                    json.dumps(parsed["verified_statutes"], ensure_ascii=False),
                    row["norm_key"],
                ),
            )
            conn.execute(
                "INSERT OR REPLACE INTO llm_refine_checkpoints (norm_key, case_id, status, grounded_ratio, rejected_statutes_json, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (row["norm_key"], row["case_id"], "ok", parsed["grounded_ratio"], json.dumps(parsed["rejected_statutes"], ensure_ascii=False), now_iso),
            )
            stats["refined"] += 1
            if idx % 20 == 0:
                conn.commit()
            if rate_limit_sec > 0 and llm_callable is None:
                time.sleep(rate_limit_sec)

        conn.commit()
    finally:
        conn.close()

    if use_stage:
        for ext in ("-wal", "-shm", "-journal"):
            sc = Path(str(target_db) + ext)
            if sc.exists():
                try:
                    sc.unlink()
                except OSError:
                    pass
        shutil.copy2(str(work_db), str(target_db))
        try:
            work_db.unlink()
        except OSError:
            pass

    tot_st = stats["accepted_statutes_total"] + stats["rejected_statutes_total"]
    stats["strict_input_groundedness"] = round((stats["accepted_statutes_total"] / tot_st), 4) if tot_st > 0 else 1.0
    stats["elapsed_sec"] = round(time.perf_counter() - t0, 2)
    return stats


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description="Top 3,000-5,000 黃金裁判 LLM 語意精標管線")
    ap.add_argument("--limit", type=int, default=3000)
    ap.add_argument("--rate-limit", type=float, default=0.25)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()
    if args.status:
        print(json.dumps(get_llm_refine_status(), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(refine_gold_judgments(limit=args.limit, rate_limit_sec=args.rate_limit, dry_run=args.dry_run), ensure_ascii=False, indent=2))
