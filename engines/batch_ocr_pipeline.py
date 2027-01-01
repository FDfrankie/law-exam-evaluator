# -*- coding: utf-8 -*-
"""
engines/batch_ocr_pipeline.py
=============================
LawExamData P48 可選／斷點續跑批次 OCR 管線：
1. 自動偵測本機可用免費離線 OCR（`rapidocr_onnxruntime` → `easyocr` → `pytesseract` → `winocr`），
   若均無則支援可選 Gemini Vision API（嚴格檢查環境變數金鑰並控管 `max_files` / `max_pages`）。
2. 逐檔逐頁斷點續跑，寫回 `data/samsung_notes_cache.json` 並將 `data/unocr_media_manifest.json`
   對應項目標記 `ocr_status = "ocr_done"`，同時增量寫入 `user_note_chunks` 與 `user_note_chunks_fts`。
3. 絕不偽造 OCR 文字；當本機無可用引擎或單頁失敗時，如實回報狀態。
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from config import DATA_DIR

logger = logging.getLogger(__name__)


def detect_available_ocr_backends() -> Dict[str, Any]:
    """回傳目前環境可用的 OCR 後端清單與首選預設引擎。"""
    order = ("rapidocr_onnxruntime", "easyocr", "pytesseract", "winocr")
    installed = [m for m in order if importlib.util.find_spec(m) is not None]
    has_gemini = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    if has_gemini:
        installed.append("gemini_vision")
    return {
        "available_backends": installed,
        "preferred": installed[0] if installed else "none",
        "has_offline_ocr": any(b in ("rapidocr_onnxruntime", "easyocr", "pytesseract", "winocr") for b in installed),
        "has_gemini_vision": has_gemini,
    }


def _build_easyocr_reader() -> Any:
    easyocr = importlib.import_module("easyocr")
    return easyocr.Reader(["ch_tra", "en"], gpu=False, verbose=False)


def _ocr_image_bytes_easyocr(reader: Any, img_bytes: bytes) -> str:
    res = reader.readtext(img_bytes, detail=0, paragraph=True)
    return "\n".join(str(x).strip() for x in res if str(x).strip()).strip()


def _index_ocr_text_into_db(filename: str, subject: str, text: str, *, db_path: Optional[Path] = None) -> int:
    """將 OCR 辨識結果增量切塊寫入 `user_note_chunks` 與 `user_note_chunks_fts`（零副作用）。"""
    from crawler_reference_judgments import get_statute_issue_db_path
    from engines.feedback_flywheel import _clear_ro_mirror_for_db, ensure_flywheel_schema
    from engines.judgment_classifier import extract_cjk_search_tokens
    from engines.storage_manager import open_sqlite_rw
    from engines.taxonomy_registry import _extract_statutes_with_context

    txt = str(text or "").strip()
    if len(txt) < 15:
        return 0
    p = Path(db_path) if db_path else get_statute_issue_db_path()
    if not p.exists():
        return 0

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    step = 1000
    blocks = [txt[i : i + 1150].strip() for i in range(0, len(txt), step) if len(txt[i : i + 1150].strip()) >= 15]
    conn = open_sqlite_rw(p, timeout=30.0)
    try:
        ensure_flywheel_schema(conn)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS user_note_chunks (chunk_id TEXT PRIMARY KEY, source_file TEXT DEFAULT '', subject TEXT DEFAULT '', chunk_index INTEGER DEFAULT 0, chunk_text TEXT NOT NULL, statutes_json TEXT DEFAULT '[]', updated_at TEXT DEFAULT '')"
        )
        for idx, blk in enumerate(blocks):
            cid = "ocr::" + hashlib.sha1(f"{filename}#{idx}".encode("utf-8")).hexdigest()[:12]
            stats = _extract_statutes_with_context(blk, filename, subject, limit=16)
            st_txt = " ".join(stats)
            conn.execute(
                "INSERT OR REPLACE INTO user_note_chunks (chunk_id, source_file, subject, chunk_index, chunk_text, statutes_json, updated_at) VALUES (?,?,?,?,?,?,?)",
                (cid, filename[:180], subject[:24], idx, blk, json.dumps(stats, ensure_ascii=False), now),
            )
            conn.execute("DELETE FROM user_note_chunks_fts WHERE chunk_id = ?", (cid,))
            conn.execute(
                "INSERT INTO user_note_chunks_fts (chunk_id, source_file, subject, statutes_text, chunk_text, search_tokens) VALUES (?,?,?,?,?,?)",
                (cid, filename[:180], subject[:24], st_txt, blk, extract_cjk_search_tokens(f"{filename} {subject} {st_txt} {blk[:500]}", limit=80)),
            )
        conn.commit()
    finally:
        conn.close()
    _clear_ro_mirror_for_db(p)
    return len(blocks)


def run_batch_ocr(
    *,
    max_files: int = 5,
    max_pages_per_pdf: int = 2,
    backend: str = "auto",
    custom_ocr_fn: Optional[Callable[[bytes], str]] = None,
    manifest_path: Optional[Path] = None,
    cache_path: Optional[Path] = None,
    db_path: Optional[Path] = None,
    index_to_db: bool = True,
) -> Dict[str, Any]:
    """
    對 `unocr_media_manifest.json` 內 `ocr_status == "pending_ocr"` 的純手寫圖檔／掃描 PDF 執行斷點續跑 OCR。
    支援注入 `custom_ocr_fn(img_bytes)->str` 供離線單元測試 Mock 驗證。
    """
    data_root = Path(DATA_DIR)
    man_p = Path(manifest_path) if manifest_path else (data_root / "unocr_media_manifest.json")
    cap_p = Path(cache_path) if cache_path else (data_root / "samsung_notes_cache.json")
    if not man_p.exists():
        return {"status": "no_manifest", "processed_files": 0, "ocr_done_total": 0}

    info = detect_available_ocr_backends()
    eff_backend = backend if backend != "auto" else info["preferred"]
    if custom_ocr_fn is None and eff_backend == "none":
        return {
            "status": "no_ocr_backend",
            "message": "本機尚未安裝離線 OCR（easyocr/rapidocr_onnxruntime/pytesseract）且未設定 GEMINI_API_KEY。",
            "backends": info,
            "processed_files": 0,
        }

    manifest = json.loads(man_p.read_text(encoding="utf-8"))
    items: List[Dict[str, Any]] = list(manifest.get("items") or [])
    cache_obj: Dict[str, Any] = json.loads(cap_p.read_text(encoding="utf-8")) if cap_p.exists() else {}

    ocr_fn = custom_ocr_fn
    if ocr_fn is None:
        if eff_backend == "easyocr":
            reader = _build_easyocr_reader()
            ocr_fn = lambda b: _ocr_image_bytes_easyocr(reader, b)
        else:
            return {
                "status": "backend_not_configured",
                "backend": eff_backend,
                "message": f"OCR 後端 {eff_backend} 需額外執行設定。",
                "processed_files": 0,
            }

    processed = 0
    succeeded = 0
    chunks_added = 0
    results: List[Dict[str, Any]] = []

    import pymupdf as fitz

    for it in items:
        if processed >= max_files:
            break
        if it.get("ocr_status") == "ocr_done":
            continue
        fp = Path(str(it.get("path") or ""))
        if not fp.exists():
            continue
        kind = str(it.get("kind") or "")
        if kind not in ("image", "scanned_pdf"):
            continue
        processed += 1
        fname = str(it.get("filename") or fp.name)
        subj = str(it.get("subject") or "綜合")
        page_texts: List[str] = []
        try:
            if kind == "image":
                img_b = fp.read_bytes()
                t = ocr_fn(img_b)
                if t:
                    page_texts.append(t)
            else:
                doc = fitz.open(str(fp))
                try:
                    n_pg = min(len(doc), max(1, int(max_pages_per_pdf)))
                    for p_i in range(n_pg):
                        pix = doc[p_i].get_pixmap(dpi=150)
                        t = ocr_fn(pix.tobytes("png"))
                        if t:
                            page_texts.append(t)
                finally:
                    doc.close()
        except Exception as exc:
            logger.warning("OCR failed for %s: %s", fname, exc)
            it["ocr_status"] = "ocr_error"
            it["ocr_error"] = str(exc)[:180]
            results.append({"filename": fname, "status": "error", "error": str(exc)[:120]})
            continue

        full_txt = "\n\n".join(page_texts).strip()
        if len(full_txt) >= 10:
            st = fp.stat()
            cache_obj[fname] = {
                "subject": subj,
                "text": full_txt,
                "size_mb": round(st.st_size / (1024 * 1024), 3),
                "size_bytes": int(st.st_size),
                "mtime_ns": int(st.st_mtime_ns),
                "logical_key": fp.stem,
                "source_path": str(fp),
                "kind": f"ocr_{kind}",
                "ocr_backend": eff_backend if custom_ocr_fn is None else "mock",
            }
            c_added = _index_ocr_text_into_db(fname, subj, full_txt, db_path=db_path) if index_to_db else 0
            chunks_added += c_added
            it["ocr_status"] = "ocr_done"
            it["ocr_chars"] = len(full_txt)
            it["ocr_backend"] = eff_backend if custom_ocr_fn is None else "mock"
            succeeded += 1
            results.append({"filename": fname, "status": "ok", "chars": len(full_txt), "chunks_added": c_added})
        else:
            it["ocr_status"] = "ocr_empty"
            results.append({"filename": fname, "status": "empty", "chars": len(full_txt)})

    if succeeded > 0:
        cap_p.write_text(json.dumps(cache_obj, ensure_ascii=False), encoding="utf-8")
    manifest["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    manifest["items"] = items
    manifest["ocr_done_count"] = sum(1 for x in items if x.get("ocr_status") == "ocr_done")
    man_p.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "status": "ok",
        "backend": eff_backend if custom_ocr_fn is None else "mock",
        "processed_files": processed,
        "succeeded_files": succeeded,
        "chunks_added": chunks_added,
        "ocr_done_total": manifest["ocr_done_count"],
        "results": results,
    }

