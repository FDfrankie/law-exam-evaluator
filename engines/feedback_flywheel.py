# -*- coding: utf-8 -*-
"""
engines/feedback_flywheel.py
============================
LawExamData P46 雙層自驅動閉環 Training 飛輪核心模組：
- **Loop A（即時線上閉環，零 GPU，按下去下一秒變強）**：
  * `user_feedback_events`：全站 11+2 模式互動回饋事件總表
  * `human_label_overrides`：人工校準標籤／立場修正／剔除／一句話標題（最高優先權 `human_verified=1`）
  * `retrieval_weight_deltas`：X 光正負回饋即時線上重排權重（Online Reranker，設安全上下限）
  * `add_quick_user_note()`：六法條文頁即時新增筆記，立即寫入 `user_note_chunks` + `user_note_chunks_fts`
  * `get_weak_statutes_from_mastery()`：連結 `issue_mastery` 供六法顯示 `🔥 個人弱點／曾錯考點`
- **Loop B（離線定期訓練飛輪，一鍵產出 SFT / DPO / GRPO / Regression 燃料）**：
  * `data/dpo_preference_pairs.jsonl`
  * `data/grpo_user_feedback.jsonl`
  * `data/user_regression_bench.jsonl`
  * 去重更新 `data/grpo_train_dataset.jsonl`（嚴守 `train_gold_overlap == 0`）
  * `data/training_data/law_exam_verified_sft.jsonl`
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from config import DATA_DIR
from engines.storage_manager import open_sqlite_ro, open_sqlite_rw

logger = logging.getLogger(__name__)

_WEIGHT_CACHE_LOCK = threading.Lock()
_WEIGHT_CACHE: Dict[str, Any] = {"ts": 0.0, "data": {}}
_OVERRIDE_CACHE: Dict[str, Any] = {"ts": 0.0, "data": {}}
_CACHE_TTL_SEC = 30.0  # 寫入時呼叫 invalidate_flywheel_caches() 立即失效，平日零 SQLite 開關開銷

_RANK_DELTA_CLAMP = (-120.0, 60.0)
_RERANK_CLAMP = (-0.25, 0.35)


def _db_path(explicit: Optional[Path] = None) -> Path:
    if explicit is not None:
        return Path(explicit)
    from crawler_reference_judgments import get_statute_issue_db_path
    return get_statute_issue_db_path()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_flywheel_schema(conn: sqlite3.Connection) -> None:
    """冪等建立 P46 雙層飛輪、考試連結與無損筆記 FTS5 資料表。"""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS user_feedback_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_view TEXT NOT NULL,
            action_type TEXT NOT NULL,
            target_type TEXT NOT NULL,
            target_id TEXT NOT NULL,
            payload_json TEXT DEFAULT '{}',
            created_at TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_ufe_view ON user_feedback_events(source_view, action_type);

        CREATE TABLE IF NOT EXISTS human_label_overrides (
            norm_key TEXT NOT NULL,
            issue_id TEXT NOT NULL,
            override_stance TEXT DEFAULT '',
            rank_delta REAL DEFAULT 0.0,
            is_excluded INTEGER DEFAULT 0,
            short_title_override TEXT DEFAULT '',
            updated_at TEXT DEFAULT '',
            PRIMARY KEY (norm_key, issue_id)
        );

        CREATE TABLE IF NOT EXISTS retrieval_weight_deltas (
            token TEXT NOT NULL,
            issue_id TEXT NOT NULL,
            weight_delta REAL DEFAULT 0.0,
            hit_count INTEGER DEFAULT 1,
            updated_at TEXT DEFAULT '',
            PRIMARY KEY (token, issue_id)
        );

        CREATE TABLE IF NOT EXISTS statute_exam_links (
            link_id TEXT PRIMARY KEY,
            canonical_statute TEXT NOT NULL,
            law_name TEXT NOT NULL,
            article_no TEXT NOT NULL,
            exam_year TEXT DEFAULT '',
            subject TEXT DEFAULT '',
            question_no TEXT DEFAULT '',
            question_preview TEXT DEFAULT '',
            source_file TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_sel_canon ON statute_exam_links(canonical_statute);
        CREATE INDEX IF NOT EXISTS idx_sel_law_art ON statute_exam_links(law_name, article_no);

        CREATE TABLE IF NOT EXISTS issue_mastery (
            issue_id TEXT PRIMARY KEY,
            subject TEXT DEFAULT '',
            title TEXT DEFAULT '',
            reps INTEGER DEFAULT 0,
            interval_days INTEGER DEFAULT 1,
            ease_factor REAL DEFAULT 2.5,
            hits INTEGER DEFAULT 0,
            misses INTEGER DEFAULT 0,
            last_review_ts INTEGER DEFAULT 0,
            next_review_ts INTEGER DEFAULT 0
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS user_note_chunks_fts USING fts5(
            chunk_id UNINDEXED,
            source_file,
            subject,
            statutes_text,
            chunk_text,
            search_tokens
        );

        CREATE TABLE IF NOT EXISTS exam_scoring_standards (
            std_id TEXT PRIMARY KEY,
            canonical_statute TEXT DEFAULT '',
            law_name TEXT DEFAULT '',
            article_no TEXT DEFAULT '',
            domain TEXT DEFAULT '',
            topic TEXT DEFAULT '',
            keyword TEXT DEFAULT '',
            precedent_reference TEXT DEFAULT '',
            rubric_excerpt TEXT DEFAULT '',
            case_url TEXT DEFAULT '',
            source_file TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_ess_canon ON exam_scoring_standards(canonical_statute);
        CREATE INDEX IF NOT EXISTS idx_ess_law_art ON exam_scoring_standards(law_name, article_no);

        CREATE TABLE IF NOT EXISTS constitutional_cases_index (
            case_no TEXT PRIMARY KEY,
            kind TEXT DEFAULT '',
            title TEXT DEFAULT '',
            issue TEXT DEFAULT '',
            holding TEXT DEFAULT '',
            reasoning TEXT DEFAULT '',
            outcome TEXT DEFAULT '',
            statutes_json TEXT DEFAULT '[]',
            ruling_date TEXT DEFAULT '',
            data_url TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_cci_outcome ON constitutional_cases_index(outcome);
        """
    )
    # 確保 judgment_issue_labels 具 P46 新欄位
    tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if "judgment_issue_labels" in tbls:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(judgment_issue_labels)").fetchall()}
        for col_name, col_def in (
            ("short_title", "TEXT DEFAULT ''"),
            ("superseded_ref", "TEXT DEFAULT ''"),
            ("human_verified", "INTEGER DEFAULT 0"),
        ):
            if col_name not in cols:
                conn.execute(f"ALTER TABLE judgment_issue_labels ADD COLUMN {col_name} {col_def};")
    conn.commit()


def invalidate_flywheel_caches() -> None:
    with _WEIGHT_CACHE_LOCK:
        _WEIGHT_CACHE["ts"] = 0.0
        _OVERRIDE_CACHE["ts"] = 0.0


def _clear_ro_mirror_for_db(db_p: Path) -> None:
    """Loop A 寫入主檔後，移除舊 %TEMP% RO 鏡像確保下一秒重新渲染即看到最新資料。"""
    import tempfile
    mdir = Path(tempfile.gettempdir()) / "lawexam_ro_cache"
    if mdir.exists():
        for f in mdir.glob(f"{db_p.stem}_*.db"):
            try:
                f.unlink()
            except OSError:
                pass


def record_feedback_event(
    *,
    source_view: str,
    action_type: str,
    target_type: str,
    target_id: str,
    payload: Optional[Dict[str, Any]] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    p = _db_path(db_path)
    now = _now_iso()
    conn = open_sqlite_rw(p, timeout=30.0)
    try:
        ensure_flywheel_schema(conn)
        cur = conn.execute(
            "INSERT INTO user_feedback_events (source_view, action_type, target_type, target_id, payload_json, created_at) VALUES (?,?,?,?,?,?)",
            (
                str(source_view)[:48],
                str(action_type)[:48],
                str(target_type)[:48],
                str(target_id)[:240],
                json.dumps(payload or {}, ensure_ascii=False)[:8000],
                now,
            ),
        )
        conn.commit()
        event_id = int(cur.lastrowid or 0)
    finally:
        conn.close()
    _clear_ro_mirror_for_db(p)
    invalidate_flywheel_caches()
    return {"status": "ok", "event_id": event_id, "created_at": now}


def set_label_override(
    *,
    norm_key: str,
    issue_id: str,
    override_stance: str = "",
    rank_delta: float = 0.0,
    is_excluded: Optional[bool] = None,
    short_title_override: str = "",
    source_view: str = "mode_six_codes",
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """寫入人工最高優先權覆寫（`human_verified=1`），立即生效並於日後重建時 100% 重放。"""
    p = _db_path(db_path)
    nk = str(norm_key or "").strip()
    iid = str(issue_id or "").strip()
    if not nk or not iid:
        return {"status": "error", "error": "norm_key and issue_id required"}
    now = _now_iso()
    clamped_delta = max(_RANK_DELTA_CLAMP[0], min(_RANK_DELTA_CLAMP[1], float(rank_delta or 0.0)))

    conn = open_sqlite_rw(p, timeout=30.0)
    try:
        ensure_flywheel_schema(conn)
        prev = conn.execute(
            "SELECT override_stance, rank_delta, is_excluded, short_title_override FROM human_label_overrides WHERE norm_key=? AND issue_id=?",
            (nk, iid),
        ).fetchone()
        p_st = str(prev[0] or "") if prev else ""
        p_rd = float(prev[1] or 0.0) if prev else 0.0
        p_ex = int(prev[2] or 0) if prev else 0
        p_ti = str(prev[3] or "") if prev else ""

        new_st = override_stance.strip() if override_stance.strip() else p_st
        new_rd = max(_RANK_DELTA_CLAMP[0], min(_RANK_DELTA_CLAMP[1], p_rd + clamped_delta)) if rank_delta else p_rd
        new_ex = (1 if is_excluded else 0) if is_excluded is not None else p_ex
        new_ti = short_title_override.strip()[:80] if short_title_override.strip() else p_ti

        conn.execute(
            """
            INSERT OR REPLACE INTO human_label_overrides
            (norm_key, issue_id, override_stance, rank_delta, is_excluded, short_title_override, updated_at)
            VALUES (?,?,?,?,?,?,?)
            """,
            (nk, iid, new_st, new_rd, new_ex, new_ti, now),
        )
        # 同步立即覆寫線上 judgment_issue_labels（下一秒 rerun 即刻生效）
        if new_st:
            conn.execute(
                "UPDATE judgment_issue_labels SET stance_cluster=?, human_verified=1, final_rank_score=final_rank_score+? WHERE norm_key=? AND issue_id=?",
                (new_st, clamped_delta, nk, iid),
            )
        else:
            conn.execute(
                "UPDATE judgment_issue_labels SET human_verified=1, final_rank_score=final_rank_score+? WHERE norm_key=? AND issue_id=?",
                (clamped_delta, nk, iid),
            )
        if new_ti:
            conn.execute(
                "UPDATE judgment_issue_labels SET short_title=?, human_verified=1 WHERE norm_key=? AND issue_id=?",
                (new_ti, nk, iid),
            )
        action = "exclude_label" if new_ex else ("override_stance" if override_stance else "boost_representative")
        conn.execute(
            "INSERT INTO user_feedback_events (source_view, action_type, target_type, target_id, payload_json, created_at) VALUES (?,?,?,?,?,?)",
            (
                source_view, action, "judgment_label", f"{nk}::{iid}",
                json.dumps({"override_stance": new_st, "rank_delta": new_rd, "is_excluded": new_ex, "short_title": new_ti}, ensure_ascii=False),
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    _clear_ro_mirror_for_db(p)
    invalidate_flywheel_caches()
    return {
        "status": "ok",
        "norm_key": nk,
        "issue_id": iid,
        "override_stance": new_st,
        "rank_delta": new_rd,
        "is_excluded": new_ex,
    }


def get_label_overrides_map(db_path: Optional[Path] = None) -> Dict[Tuple[str, str], Dict[str, Any]]:
    p = _db_path(db_path)
    if not p.exists():
        return {}
    with _WEIGHT_CACHE_LOCK:
        now = time.monotonic()
        if (now - _OVERRIDE_CACHE["ts"]) < _CACHE_TTL_SEC and db_path is None:
            return _OVERRIDE_CACHE["data"]
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}
    conn = open_sqlite_ro(p, timeout=15.0, use_ssd_mirror=False)
    try:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "human_label_overrides" not in tbls:
            return {}
        for r in conn.execute(
            "SELECT norm_key, issue_id, override_stance, rank_delta, is_excluded, short_title_override FROM human_label_overrides"
        ).fetchall():
            out[(str(r[0]), str(r[1]))] = {
                "override_stance": str(r[2] or ""),
                "rank_delta": float(r[3] or 0.0),
                "is_excluded": int(r[4] or 0),
                "short_title_override": str(r[5] or ""),
            }
    finally:
        conn.close()
    if db_path is None:
        with _WEIGHT_CACHE_LOCK:
            _OVERRIDE_CACHE["ts"] = time.monotonic()
            _OVERRIDE_CACHE["data"] = out
    return out


def _extract_fact_feedback_tokens(fact_text: str, limit: int = 12) -> List[str]:
    clean = re.sub(r"[^\u4e00-\u9fff]+", " ", str(fact_text or ""))
    toks: List[str] = []
    seen: Set[str] = set()
    _stop = {"甲", "乙", "丙", "丁", "請問", "主張", "請求", "認為", "法院", "法律", "規定", "因此", "後來", "事後", "當時", "同時"}
    for seg in clean.split():
        if len(seg) >= 2:
            for sz in (3, 2):
                for i in range(0, len(seg) - sz + 1):
                    w = seg[i : i + sz]
                    if w in _stop or w in seen:
                        continue
                    seen.add(w)
                    toks.append(w)
                    if len(toks) >= limit:
                        return toks
    return toks


def record_xray_feedback(
    *,
    fact_text: str,
    issue_id: str,
    is_positive: bool,
    missed_positive: bool = False,
    source_view: str = "fact_xray",
    expected_issues: Optional[List[str]] = None,
    rejected_issue: str = "",
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """記錄 X 光正／負／補漏回饋，即時更新 `retrieval_weight_deltas` 並沉澱回歸測試案例。"""
    p = _db_path(db_path)
    toks = _extract_fact_feedback_tokens(fact_text, limit=10)
    delta_step = 0.08 if is_positive else -0.09
    if missed_positive:
        delta_step = 0.14
    now = _now_iso()
    conn = open_sqlite_rw(p, timeout=30.0)
    try:
        ensure_flywheel_schema(conn)
        for tok in toks:
            prev = conn.execute(
                "SELECT weight_delta, hit_count FROM retrieval_weight_deltas WHERE token=? AND issue_id=?",
                (tok, issue_id),
            ).fetchone()
            nw = max(_RERANK_CLAMP[0], min(_RERANK_CLAMP[1], (float(prev[0]) if prev else 0.0) + delta_step))
            nh = (int(prev[1]) if prev else 0) + 1
            conn.execute(
                "INSERT OR REPLACE INTO retrieval_weight_deltas (token, issue_id, weight_delta, hit_count, updated_at) VALUES (?,?,?,?,?)",
                (tok, issue_id, round(nw, 4), nh, now),
            )
        action = "missed_positive" if missed_positive else ("xray_positive" if is_positive else "xray_negative")
        conn.execute(
            "INSERT INTO user_feedback_events (source_view, action_type, target_type, target_id, payload_json, created_at) VALUES (?,?,?,?,?,?)",
            (
                source_view, action, "fact_issue", issue_id,
                json.dumps({"fact_text": str(fact_text)[:1200], "tokens": toks, "rejected_issue": rejected_issue, "expected_issues": expected_issues or ([issue_id] if is_positive or missed_positive else [])}, ensure_ascii=False),
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    _clear_ro_mirror_for_db(p)
    invalidate_flywheel_caches()

    # 若為糾錯（負回饋或補漏），同步沉澱至 data/user_regression_bench.jsonl（僅正式 DB）
    if db_path is None and (not is_positive or missed_positive):
        _append_user_regression_case(
            fact_text=fact_text,
            expected_issue=issue_id if (is_positive or missed_positive) else "",
            rejected_issue=rejected_issue or (issue_id if not is_positive else ""),
        )
    return {"status": "ok", "tokens_updated": len(toks), "delta_step": delta_step, "action": action}


def get_retrieval_weight_deltas_map(db_path: Optional[Path] = None) -> Dict[str, List[Tuple[str, float]]]:
    p = _db_path(db_path)
    if not p.exists():
        return {}
    with _WEIGHT_CACHE_LOCK:
        now = time.monotonic()
        if db_path is None and (now - _WEIGHT_CACHE["ts"]) < _CACHE_TTL_SEC:
            return _WEIGHT_CACHE["data"]
    out: Dict[str, List[Tuple[str, float]]] = {}
    conn = open_sqlite_ro(p, timeout=15.0, use_ssd_mirror=True)
    try:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "retrieval_weight_deltas" not in tbls:
            return {}
        for tok, iid, wd in conn.execute("SELECT token, issue_id, weight_delta FROM retrieval_weight_deltas").fetchall():
            out.setdefault(str(tok), []).append((str(iid), float(wd or 0.0)))
    finally:
        conn.close()
    if db_path is None:
        with _WEIGHT_CACHE_LOCK:
            _WEIGHT_CACHE["ts"] = time.monotonic()
            _WEIGHT_CACHE["data"] = out
    return out


def add_quick_user_note(
    *,
    law_name: str,
    article_no: str,
    note_text: str,
    subject: str = "",
    source_file: str = "六法頁即時補充筆記",
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """六法條文頁即時新增個人筆記，立即落盤 `user_note_chunks` + `user_note_chunks_fts`。"""
    from engines.judgment_classifier import extract_cjk_search_tokens
    from engines.statute_registry import extract_grounded_statutes, get_statute_registry, normalize_article_no, normalize_canonical_law

    txt = str(note_text or "").strip()
    if len(txt) < 2:
        return {"status": "error", "error": "筆記內容過短"}
    disp_lw = normalize_canonical_law(law_name, for_display=True)
    ano = normalize_article_no(article_no)
    canon = f"{disp_lw}第{ano}條" if disp_lw and ano else ""
    reg = get_statute_registry()
    stats = extract_grounded_statutes(txt, limit=12, for_display=True)
    if canon and reg.is_valid_statute(disp_lw, ano) and canon not in stats:
        stats.insert(0, canon)

    now = _now_iso()
    cid = "uquick::" + hashlib.sha1(f"{canon}|{txt}|{now}".encode("utf-8")).hexdigest()[:14]
    p = _db_path(db_path)
    conn = open_sqlite_rw(p, timeout=30.0)
    try:
        ensure_flywheel_schema(conn)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS user_note_chunks (chunk_id TEXT PRIMARY KEY, source_file TEXT DEFAULT '', subject TEXT DEFAULT '', chunk_index INTEGER DEFAULT 0, chunk_text TEXT NOT NULL, statutes_json TEXT DEFAULT '[]', updated_at TEXT DEFAULT '')"
        )
        conn.execute(
            "INSERT OR REPLACE INTO user_note_chunks (chunk_id, source_file, subject, chunk_index, chunk_text, statutes_json, updated_at) VALUES (?,?,?,?,?,?,?)",
            (cid, source_file[:160], subject or disp_lw or "個人筆記", 0, txt, json.dumps(stats, ensure_ascii=False), now),
        )
        st_txt = " ".join(stats)
        conn.execute(
            "INSERT INTO user_note_chunks_fts (chunk_id, source_file, subject, statutes_text, chunk_text, search_tokens) VALUES (?,?,?,?,?,?)",
            (cid, source_file[:160], subject or disp_lw or "個人筆記", st_txt, txt, extract_cjk_search_tokens(f"{source_file} {st_txt} {txt}", limit=80)),
        )
        conn.execute(
            "INSERT INTO user_feedback_events (source_view, action_type, target_type, target_id, payload_json, created_at) VALUES (?,?,?,?,?,?)",
            ("mode_six_codes", "add_quick_note", "statute", canon or source_file, json.dumps({"chunk_id": cid, "len": len(txt)}, ensure_ascii=False), now),
        )
        conn.commit()
    finally:
        conn.close()
    _clear_ro_mirror_for_db(p)
    return {"status": "ok", "chunk_id": cid, "canonical_statute": canon, "statutes": stats}


def get_weak_statutes_from_mastery(db_path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """讀取 `issue_mastery` 轉為 `{statute_or_issue_id: {misses, hits, ease_factor}}` 供六法顯示弱點徽章。"""
    p = _db_path(db_path)
    if not p.exists():
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    conn = open_sqlite_ro(p, timeout=15.0, use_ssd_mirror=True)
    try:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "issue_mastery" not in tbls:
            return {}
        for iid, subj, title, hits, misses, ef, nxt in conn.execute(
            "SELECT issue_id, subject, title, hits, misses, ease_factor, next_review_ts FROM issue_mastery WHERE misses > 0 OR ease_factor < 2.3"
        ).fetchall():
            out[str(iid)] = {
                "subject": str(subj or ""),
                "title": str(title or ""),
                "hits": int(hits or 0),
                "misses": int(misses or 0),
                "ease_factor": float(ef or 2.5),
                "next_review_ts": int(nxt or 0),
            }
    finally:
        conn.close()
    return out


def _append_user_regression_case(*, fact_text: str, expected_issue: str = "", rejected_issue: str = "") -> None:
    reg_p = Path(DATA_DIR) / "user_regression_bench.jsonl"
    reg_p.parent.mkdir(parents=True, exist_ok=True)
    fact_clean = str(fact_text or "").strip()[:1200]
    if not fact_clean:
        return
    key = hashlib.sha1(f"{fact_clean}|{expected_issue}|{rejected_issue}".encode("utf-8")).hexdigest()[:12]
    existing_keys: Set[str] = set()
    if reg_p.exists():
        for ln in reg_p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                try:
                    existing_keys.add(str(json.loads(ln).get("id") or ""))
                except Exception:
                    pass
    if f"UREG-{key}" in existing_keys:
        return
    rec = {
        "id": f"UREG-{key}",
        "fact": fact_clean,
        "expected_issues": [expected_issue] if expected_issue else [],
        "rejected_issues": [rejected_issue] if rejected_issue else [],
        "created_at": _now_iso(),
    }
    with open(reg_p, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def get_flywheel_metrics(db_path: Optional[Path] = None) -> Dict[str, Any]:
    """供 `MODE_DEV_MANAGER` 閉環儀表板顯示即時飛輪數據。"""
    p = _db_path(db_path)
    data_root = Path(DATA_DIR)
    metrics: Dict[str, Any] = {
        "feedback_events": 0,
        "human_overrides": 0,
        "rerank_weights": 0,
        "weak_mastery_issues": 0,
        "statute_exam_links": 0,
        "user_note_chunks": 0,
        "dpo_pairs": 0,
        "grpo_feedback_rows": 0,
        "sft_verified_rows": 0,
        "user_regression_cases": 0,
        "unocr_media_count": 0,
    }
    if p.exists():
        conn = open_sqlite_ro(p, timeout=15.0, use_ssd_mirror=True)
        try:
            tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            for tbl, key in (
                ("user_feedback_events", "feedback_events"),
                ("human_label_overrides", "human_overrides"),
                ("retrieval_weight_deltas", "rerank_weights"),
                ("issue_mastery", "weak_mastery_issues"),
                ("statute_exam_links", "statute_exam_links"),
                ("user_note_chunks", "user_note_chunks"),
            ):
                if tbl in tbls:
                    metrics[key] = int(conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0])
        finally:
            conn.close()

    def _count_jsonl(fp: Path) -> int:
        if not fp.exists():
            return 0
        with open(fp, "r", encoding="utf-8") as f:
            return sum(1 for ln in f if ln.strip())

    metrics["dpo_pairs"] = _count_jsonl(data_root / "dpo_preference_pairs.jsonl")
    metrics["grpo_feedback_rows"] = _count_jsonl(data_root / "grpo_user_feedback.jsonl")
    sft_primary = data_root / "law_exam_verified_sft.jsonl"
    sft_fallback = data_root / "training_data" / "law_exam_verified_sft.jsonl"
    metrics["sft_verified_rows"] = _count_jsonl(sft_primary if sft_primary.exists() else sft_fallback)
    metrics["user_regression_cases"] = _count_jsonl(data_root / "user_regression_bench.jsonl")
    unocr_p = data_root / "unocr_media_manifest.json"
    if unocr_p.exists():
        try:
            obj = json.loads(unocr_p.read_text(encoding="utf-8"))
            metrics["unocr_media_count"] = len(obj.get("items") or obj if isinstance(obj, dict) else obj)
        except Exception:
            pass
    return metrics


def export_flywheel_datasets(db_path: Optional[Path] = None) -> Dict[str, Any]:
    """
    Loop B 離線訓練飛輪：一鍵將所有使用者互動回饋轉化為：
    - `data/dpo_preference_pairs.jsonl`
    - `data/grpo_user_feedback.jsonl`
    - 去重更新 `data/training_data/law_exam_verified_sft.jsonl`
    - 嚴格檢查與 `data/grpo_eval_gold.jsonl` 之 `train_gold_overlap == 0`
    """
    p = _db_path(db_path)
    data_root = Path(DATA_DIR)
    data_root.mkdir(parents=True, exist_ok=True)
    dpo_rows: List[Dict[str, Any]] = []
    grpo_fb_rows: List[Dict[str, Any]] = []
    sft_rows: List[Dict[str, Any]] = []

    gold_facts: Set[str] = set()
    gold_p = data_root / "grpo_eval_gold.jsonl"
    if gold_p.exists():
        for ln in gold_p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                try:
                    gold_facts.add(str(json.loads(ln).get("fact") or "").strip())
                except Exception:
                    pass

    if p.exists():
        conn = open_sqlite_ro(p, timeout=30.0, use_ssd_mirror=False)
        try:
            tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "user_feedback_events" in tbls:
                for src_v, act, t_type, t_id, pjson, ts in conn.execute(
                    "SELECT source_view, action_type, target_type, target_id, payload_json, created_at FROM user_feedback_events ORDER BY event_id ASC"
                ).fetchall():
                    try:
                        pl = json.loads(pjson or "{}")
                    except Exception:
                        pl = {}
                    fact_s = str(pl.get("fact_text") or "").strip()
                    if fact_s and fact_s in gold_facts:
                        continue
                    if act in ("qa_needs_improvement", "eval_correction") and pl.get("chosen"):
                        dpo_rows.append({
                            "prompt": str(pl.get("prompt") or t_id),
                            "chosen": str(pl.get("chosen")),
                            "rejected": str(pl.get("rejected") or ""),
                            "source": src_v,
                            "created_at": ts,
                        })
                    elif act == "save_gold_sft" and pl.get("answer"):
                        sft_rows.append({
                            "instruction": str(pl.get("question") or t_id),
                            "output": str(pl.get("answer")),
                            "source": src_v,
                            "created_at": ts,
                        })
                    elif act in ("xray_negative", "missed_positive") and fact_s:
                        grpo_fb_rows.append({
                            "fact": fact_s,
                            "expected_issues": list(pl.get("expected_issues") or ([t_id] if act == "missed_positive" else [])),
                            "rejected_issues": [t_id] if act == "xray_negative" else [],
                            "source": src_v,
                            "created_at": ts,
                        })
            if "human_label_overrides" in tbls:
                for nk, iid, ost, rd, is_ex, sti, ts in conn.execute(
                    "SELECT norm_key, issue_id, override_stance, rank_delta, is_excluded, short_title_override, updated_at FROM human_label_overrides"
                ).fetchall():
                    if ost or is_ex:
                        dpo_rows.append({
                            "prompt": f"請判定裁判 {nk} 針對爭點 {iid} 之實務立場與相關性。",
                            "chosen": "排除錯標（不相關）" if is_ex else f"立場：{ost}" + (f"｜{sti}" if sti else ""),
                            "rejected": "誤納入代表判決" if is_ex else "原規則立場誤判",
                            "source": "human_label_overrides",
                            "created_at": ts,
                        })
        finally:
            conn.close()

    def _append_unique_jsonl(fp: Path, items: List[Dict[str, Any]], key_fields: Tuple[str, ...]) -> int:
        """保留既有 P49 Track 4 / corpus_seed 資料列，僅增量去重附加新回饋列，避免一鍵匯出誤蓋 3,000+ 筆資料。"""
        fp.parent.mkdir(parents=True, exist_ok=True)
        existing_keys: Set[Tuple[str, ...]] = set()
        if fp.exists():
            with open(fp, "r", encoding="utf-8") as rf:
                for ln in rf:
                    if not ln.strip():
                        continue
                    try:
                        obj = json.loads(ln)
                        existing_keys.add(tuple(str(obj.get(k) or "") for k in key_fields))
                    except Exception:
                        pass
        added = 0
        with open(fp, "a", encoding="utf-8") as wf:
            for it in items:
                k = tuple(str(it.get(kf) or "") for kf in key_fields)
                if k in existing_keys:
                    continue
                wf.write(json.dumps(it, ensure_ascii=False) + "\n")
                existing_keys.add(k)
                added += 1
        return added

    dpo_added = _append_unique_jsonl(data_root / "dpo_preference_pairs.jsonl", dpo_rows, ("prompt", "chosen"))
    grpo_added = _append_unique_jsonl(data_root / "grpo_user_feedback.jsonl", grpo_fb_rows, ("fact",))
    sft_added = 0
    if sft_rows:
        sft_primary = data_root / "law_exam_verified_sft.jsonl"
        sft_p = sft_primary if sft_primary.exists() else (data_root / "training_data" / "law_exam_verified_sft.jsonl")
        sft_added = _append_unique_jsonl(sft_p, sft_rows, ("instruction",))

    # 檢核 train_gold_overlap == 0
    overlap = sum(1 for r in grpo_fb_rows if str(r.get("fact") or "").strip() in gold_facts)
    return {
        "status": "ok",
        "dpo_pairs_written": dpo_added,
        "grpo_feedback_written": grpo_added,
        "sft_new_written": sft_added,
        "train_gold_overlap": overlap,
    }


def get_scoring_standards_for_statute(
    law_name: str,
    article_no: str,
    *,
    db_path: Optional[Path] = None,
    limit: int = 8,
) -> List[Dict[str, Any]]:
    """查詢指定法條之歷屆評分標準給分關鍵字與學說／實務對照。"""
    from engines.statute_registry import normalize_article_no, normalize_canonical_law
    p = _db_path(db_path)
    if not p.exists():
        return []
    disp_lw = normalize_canonical_law(law_name, for_display=True)
    off_lw = normalize_canonical_law(law_name, for_display=False)
    ano = normalize_article_no(article_no)
    canon_d = f"{disp_lw}第{ano}條"
    canon_o = f"{off_lw}第{ano}條"
    conn = open_sqlite_ro(p, timeout=15.0, use_ssd_mirror=True)
    try:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "exam_scoring_standards" not in tbls:
            return []
        rows = conn.execute(
            """
            SELECT std_id, canonical_statute, domain, topic, keyword, precedent_reference, rubric_excerpt, case_url, source_file
            FROM exam_scoring_standards
            WHERE canonical_statute IN (?, ?) OR (law_name IN (?, ?) AND article_no = ?)
            LIMIT ?
            """,
            (canon_d, canon_o, disp_lw, off_lw, ano, max(1, int(limit))),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def seed_flywheel_from_existing_corpora(
    *,
    db_path: Optional[Path] = None,
    max_dpo_seeds: int = 120,
    max_grpo_seeds: int = 80,
) -> Dict[str, Any]:
    """
    P47 Loop B 訓練資料冷啟動種子灌入：
    從 `scoring_standards/`、`evaluation_reports/`、`constitutional_cases_index` 與 `judgment_issue_labels`
    產生可追溯來源（`source="corpus_seed"`，嚴格區分 `source="user_live"`）之初始：
    - `data/dpo_preference_pairs.jsonl`
    - `data/grpo_user_feedback.jsonl`
    嚴守 `train_gold_overlap == 0`（排除 `grpo_eval_gold.jsonl` 內所有題幹）。
    """
    p = _db_path(db_path)
    data_root = Path(DATA_DIR)
    data_root.mkdir(parents=True, exist_ok=True)
    now = _now_iso()

    gold_facts: Set[str] = set()
    gold_p = data_root / "grpo_eval_gold.jsonl"
    if gold_p.exists():
        for ln in gold_p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                try:
                    gold_facts.add(str(json.loads(ln).get("fact") or "").strip())
                except Exception:
                    pass

    # 先保留任何已存在的 user_live 資料
    def _load_live(fp: Path) -> List[Dict[str, Any]]:
        if not fp.exists():
            return []
        kept: List[Dict[str, Any]] = []
        for ln in fp.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            try:
                it = json.loads(ln)
                if it.get("source") != "corpus_seed":
                    kept.append(it)
            except Exception:
                pass
        return kept

    dpo_path = data_root / "dpo_preference_pairs.jsonl"
    grpo_path = data_root / "grpo_user_feedback.jsonl"
    dpo_rows = _load_live(dpo_path)
    grpo_rows = _load_live(grpo_path)
    seen_dpo_prompts = {str(r.get("prompt") or "") for r in dpo_rows}
    seen_grpo_facts = {str(r.get("fact") or "") for r in grpo_rows}

    dpo_seeded = 0
    grpo_seeded = 0

    if p.exists():
        conn = open_sqlite_ro(p, timeout=20.0, use_ssd_mirror=True)
        try:
            tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            # 1) 從 exam_scoring_standards 建立 DPO 偏好對（高分實務+學說評分標準 vs 缺漏法條/無理由籠統作答）
            if "exam_scoring_standards" in tbls:
                for st, topic, prec_ref, rubric in conn.execute(
                    "SELECT canonical_statute, topic, precedent_reference, rubric_excerpt FROM exam_scoring_standards WHERE rubric_excerpt != '' LIMIT ?",
                    (max_dpo_seeds * 2,),
                ).fetchall():
                    if dpo_seeded >= max_dpo_seeds:
                        break
                    topic_s = str(topic or "").strip()
                    rub_s = str(rubric or "").strip()
                    if len(rub_s) < 40 or not topic_s:
                        continue
                    prompt = f"請依台灣現行法與實務見解剖析爭點「{topic_s}」（關聯：{st or '綜合'}）。"
                    if prompt in seen_dpo_prompts or prompt in gold_facts:
                        continue
                    seen_dpo_prompts.add(prompt)
                    dpo_rows.append({
                        "prompt": prompt,
                        "chosen": rub_s[:900] + (f"\n指標實務：{prec_ref}" if prec_ref else ""),
                        "rejected": f"本題涉及「{topic_s}」，依相關法律規定處理即可，視個案情況認定。",
                        "source": "corpus_seed",
                        "seed_origin": "exam_scoring_standards",
                        "created_at": now,
                    })
                    dpo_seeded += 1

            # 2) 從 judgment_issue_labels 建立 GRPO 正負對比樣本（實質核心 vs 非實質程序裁定）
            if "judgment_issue_labels" in tbls:
                sub_rows = conn.execute(
                    """
                    SELECT case_id, canonical_statute, issue_id, holding_quote
                    FROM judgment_issue_labels
                    WHERE is_substantive_holding = 1 AND authority_score >= 80 AND length(holding_quote) >= 45
                    ORDER BY final_rank_score DESC
                    LIMIT ?
                    """,
                    (max_grpo_seeds,),
                ).fetchall()
                for cid, st, iid, qtxt in sub_rows:
                    fact_s = re.sub(r"\s+", " ", str(qtxt or "")).strip()[:400]
                    if not fact_s or fact_s in gold_facts or fact_s in seen_grpo_facts:
                        continue
                    seen_grpo_facts.add(fact_s)
                    grpo_rows.append({
                        "fact": fact_s,
                        "expected_issues": [str(iid)],
                        "expected_statutes": [str(st)] if st else [],
                        "rejected_issues": ["程序不受理／駁回聲請"],
                        "source": "corpus_seed",
                        "seed_origin": f"judgment_issue_labels:{cid}",
                        "created_at": now,
                    })
                    grpo_seeded += 1
                    if grpo_seeded >= max_grpo_seeds:
                        break
        finally:
            conn.close()

    with open(dpo_path, "w", encoding="utf-8") as f:
        for it in dpo_rows:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    with open(grpo_path, "w", encoding="utf-8") as f:
        for it in grpo_rows:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")

    overlap = sum(1 for r in grpo_rows if str(r.get("fact") or "").strip() in gold_facts)
    return {
        "status": "ok",
        "dpo_total": len(dpo_rows),
        "dpo_seeded": dpo_seeded,
        "grpo_total": len(grpo_rows),
        "grpo_seeded": grpo_seeded,
        "train_gold_overlap": overlap,
    }

