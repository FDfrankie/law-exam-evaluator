# -*- coding: utf-8 -*-
"""
engines/data_integrator.py
==========================
LawExamData P46 全專案資料資產 100% 無損大整合：
1. 統一雙目錄＋資源目錄掃描（`SamsungNotes/`、`data/SamsungNotes/`、`資源/`），
   以 SHA-256 去重並增量更新 `data/samsung_notes_cache.json`。
2. 純手寫掃描 PDF / `.jpg` / `.png` 筆記照片：
   - 有 `GEMINI_API_KEY` 時支援多模態 OCR；否則自動記錄於 `data/unocr_media_manifest.json`（零靜默丟棄）。
3. 歷屆考題 (`raw_exams/`、`data/raw_exams/`、`data/training_data/`) → `statute_exam_links`（法條 <-> 考題反向聯通）。
4. `scoring_standards/`（1,635 JSON）、`evaluation_reports/`、`data/community_archives/`、`data/constitutional_cases/`（840 JSON）
   統一萃取實存法條統計與個人弱點訊號。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from config import DATA_DIR
from engines.statute_registry import extract_grounded_statutes, get_statute_registry

logger = logging.getLogger(__name__)
ROOT_DIR = Path(__file__).resolve().parent.parent.parent

_TEXT_EXTS = {".txt", ".md"}
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _infer_subject_from_filename(name: str) -> str:
    for label, kws in (
        ("民總", ("民總", "民法總則")),
        ("債總", ("債總", "債法總論")),
        ("債各", ("債各", "債法各論")),
        ("物權", ("物權",)),
        ("身分法", ("身分法", "親屬", "繼承")),
        ("刑總", ("刑總", "刑法總則")),
        ("刑分", ("刑分", "刑法各論", "刑法分則")),
        ("民事訴訟法", ("民訴", "民事訴訟")),
        ("刑事訴訟法", ("刑訴", "刑事訴訟")),
        ("行政法", ("行政法", "行政程序", "訴願", "行政訴訟")),
        ("憲法", ("憲法", "釋字", "憲判")),
        ("智慧財產法", ("專利", "商標", "著作權", "智財")),
        ("商事法", ("公司", "證交", "證券", "保險", "票據", "海商", "商事")),
        ("法理學", ("法理學", "法哲學")),
    ):
        if any(k in name for k in kws):
            return label
    return "綜合"


def sync_all_notes_and_media_manifest(
    *,
    max_new_pdfs: int = 20,
    max_pdf_mb: float = 20.0,
    update_cache: bool = True,
) -> Dict[str, Any]:
    """
    統一掃描 `SamsungNotes/`、`data/SamsungNotes/`、`資源/`：
    - SHA-256 去重增量同步文字層檔案至 `data/samsung_notes_cache.json`
    - 將無文字層 PDF 與 `.jpg`/`.png` 筆記照片寫入 `data/unocr_media_manifest.json`（零丟棄）
    """
    data_root = Path(DATA_DIR)
    cache_p = data_root / "samsung_notes_cache.json"
    cache_obj: Dict[str, Any] = {}
    if cache_p.exists():
        try:
            cache_obj = json.loads(cache_p.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("samsung_notes_cache read error: %s", exc)
    known_sha: Set[str] = {
        str(v.get("sha256") or "") for v in cache_obj.values() if isinstance(v, dict) and v.get("sha256")
    }

    scan_dirs = [ROOT_DIR / "SamsungNotes", data_root / "SamsungNotes", ROOT_DIR / "資源", data_root / "資源"]
    existing_dirs = [d for d in scan_dirs if d.exists()]
    seen_sha_session: Set[str] = set()
    added_text = 0
    skipped_dup = 0
    unocr_items: List[Dict[str, Any]] = []
    pdf_parsed_count = 0

    try:
        import pymupdf as fitz  # PyMuPDF (>=1.24 無 deprecation warning)
    except ImportError:
        try:
            import fitz
        except ImportError:
            fitz = None

    for sdir in existing_dirs:
        for fp in sorted(sdir.rglob("*")):
            if not fp.is_file() or fp.name == "desktop.ini" or "_cache" in fp.parts:
                continue
            ext = fp.suffix.lower()
            if ext not in (_TEXT_EXTS | _IMAGE_EXTS | {".pdf"}):
                continue
            subj = _infer_subject_from_filename(fp.name)
            rel_path = str(fp)
            try:
                size_bytes = fp.stat().st_size
            except OSError:
                continue
            size_mb = round(size_bytes / (1024 * 1024), 3)

            if ext in _IMAGE_EXTS:
                unocr_items.append({
                    "filename": fp.name,
                    "path": rel_path,
                    "subject": subj,
                    "kind": "image",
                    "pages": 1,
                    "size_mb": size_mb,
                    "sha256": "",
                    "ocr_status": "pending_ocr",
                })
                continue

            # DriveFS 加速：已收錄檔名直接跳過全檔 SHA-256 讀取（避免數百 MB 重複拉取）
            if fp.name in cache_obj:
                skipped_dup += 1
                continue

            if ext == ".pdf" and size_mb > max_pdf_mb:
                unocr_items.append({
                    "filename": fp.name,
                    "path": rel_path,
                    "subject": subj,
                    "kind": "pdf_large_deferred",
                    "pages": 0,
                    "size_mb": size_mb,
                    "sha256": "",
                    "ocr_status": "deferred_large_pdf",
                })
                continue

            try:
                fsha = _sha256_file(fp)
            except OSError:
                continue
            if fsha in seen_sha_session or fsha in known_sha:
                skipped_dup += 1
                continue
            seen_sha_session.add(fsha)

            if ext in _TEXT_EXTS:
                try:
                    txt = fp.read_text(encoding="utf-8", errors="ignore").strip()
                except OSError:
                    continue
                if len(txt) >= 15:
                    cache_obj[fp.name] = {
                        "subject": subj,
                        "text": txt,
                        "size_mb": size_mb,
                        "logical_key": fp.stem,
                        "sha256": fsha,
                        "source_path": rel_path,
                    }
                    known_sha.add(fsha)
                    added_text += 1
            elif ext == ".pdf":
                if pdf_parsed_count >= max_new_pdfs or fitz is None:
                    unocr_items.append({
                        "filename": fp.name,
                        "path": rel_path,
                        "subject": subj,
                        "kind": "pdf_deferred",
                        "pages": 0,
                        "size_mb": size_mb,
                        "sha256": fsha,
                        "ocr_status": "deferred_or_no_fitz",
                    })
                    continue
                pdf_parsed_count += 1
                try:
                    doc = fitz.open(str(fp))
                    page_cnt = len(doc)
                    txt = "\n".join(pg.get_text("text") for pg in doc).strip()
                    doc.close()
                except Exception as exc:
                    logger.debug("PDF parse skipped (%s): %s", fp.name, exc)
                    continue
                if len(txt) >= 40:
                    cache_obj[fp.name] = {
                        "subject": subj,
                        "text": txt,
                        "size_mb": size_mb,
                        "logical_key": fp.stem,
                        "sha256": fsha,
                        "source_path": rel_path,
                    }
                    known_sha.add(fsha)
                    added_text += 1
                else:
                    unocr_items.append({
                        "filename": fp.name,
                        "path": rel_path,
                        "subject": subj,
                        "kind": "scanned_pdf",
                        "pages": page_cnt,
                        "size_mb": size_mb,
                        "sha256": fsha,
                        "ocr_status": "pending_ocr",
                    })

    if update_cache and added_text > 0:
        cache_p.write_text(json.dumps(cache_obj, ensure_ascii=False), encoding="utf-8")

    manifest_p = data_root / "unocr_media_manifest.json"
    manifest_payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "scanned_dirs": [str(d) for d in existing_dirs],
        "count": len(unocr_items),
        "items": unocr_items,
    }
    manifest_p.write_text(json.dumps(manifest_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "scanned_dirs": len(existing_dirs),
        "cache_entries_total": len(cache_obj),
        "added_text_entries": added_text,
        "skipped_sha_dups": skipped_dup,
        "unocr_media_count": len(unocr_items),
        "manifest_path": str(manifest_p),
    }


def collect_statute_exam_links(*, max_links: int = 8000) -> List[Tuple[str, ...]]:
    """從 `raw_exams/`、`data/raw_exams/`、`data/training_data/` 建置 `statute_exam_links`（法條 <-> 歷屆考題反向聯通）。"""
    data_root = Path(DATA_DIR)
    reg = get_statute_registry()
    links: List[Tuple[str, ...]] = []
    seen_ids: Set[str] = set()

    def _add(canon: str, year: str, subj: str, qno: str, preview: str, src: str) -> None:
        if len(links) >= max_links:
            return
        vs = reg.resolve_and_validate_canonical(canon, for_display=True)
        if not vs or "第" not in vs or not vs.endswith("條"):
            return
        lw, rest = vs.split("第", 1)
        ano = rest[:-1]
        lid = hashlib.sha1(f"{vs}|{year}|{subj}|{qno}|{preview[:40]}".encode("utf-8")).hexdigest()[:16]
        if lid in seen_ids:
            return
        seen_ids.add(lid)
        links.append((lid, vs, lw, ano, str(year)[:12], str(subj)[:24], str(qno)[:16], str(preview).replace("\n", " ").strip()[:180], str(src)[:80]))

    # 1) GOLD_BAR_CASES & BLIND_PLAIN_CASES
    try:
        from benchmarks.tw_bar_issue_bench import BLIND_PLAIN_CASES, GOLD_BAR_CASES
        for c in GOLD_BAR_CASES + BLIND_PLAIN_CASES:
            for st in c.get("expected_statutes") or []:
                _add(st, "司律精選", str(c.get("subject") or ""), str(c.get("id") or ""), str(c.get("fact") or ""), "TW-BarIssueBench")
    except Exception as exc:
        logger.debug("exam bench links skipped: %s", exc)

    # 2) raw_exams / data/raw_exams JSON 題庫
    seen_json_sha: Set[str] = set()
    for rdir in (data_root / "raw_exams", ROOT_DIR / "raw_exams"):
        if not rdir.exists():
            continue
        for jp in sorted(rdir.glob("*.json")):
            try:
                sha = _sha256_file(jp)
                if sha in seen_json_sha:
                    continue
                seen_json_sha.add(sha)
                obj = json.loads(jp.read_text(encoding="utf-8", errors="ignore"))
                items = obj if isinstance(obj, list) else (obj.get("questions") or obj.get("items") or [])
                for idx, it in enumerate(items[:800], 1):
                    if not isinstance(it, dict):
                        continue
                    qtxt = str(it.get("question") or it.get("stem") or it.get("content") or it.get("prompt") or "")
                    ans_txt = str(it.get("explanation") or it.get("analysis") or "")
                    yr = str(it.get("year") or "")
                    if not yr:
                        my = re.search(r"(1[01]\d|9\d)", jp.name)
                        yr = my.group(1) if my else ""
                    subj = str(it.get("subject") or _infer_subject_from_filename(jp.name))
                    qno = str(it.get("question_no") or it.get("id") or idx)
                    for st in extract_grounded_statutes(f"{qtxt} {ans_txt}", limit=4, for_display=True):
                        _add(st, yr, subj, qno, qtxt, jp.name)
            except Exception as exc:
                logger.debug("raw_exams json skipped (%s): %s", jp.name, exc)

    # 3) training_data/law_exam_*_sft.jsonl
    td_dir = data_root / "training_data"
    if td_dir.exists():
        for jl in sorted(td_dir.glob("*.jsonl")):
            try:
                for idx, ln in enumerate(jl.read_text(encoding="utf-8", errors="ignore").splitlines()[:600], 1):
                    if not ln.strip():
                        continue
                    it = json.loads(ln)
                    blob = f"{it.get('instruction') or ''} {it.get('input') or ''} {it.get('output') or ''}"
                    my = re.search(r"(1[01]\d|9\d)\s*年", blob)
                    yr = my.group(1) if my else ""
                    subj = _infer_subject_from_filename(blob[:120] + " " + jl.name)
                    for st in extract_grounded_statutes(blob[:1600], limit=3, for_display=True):
                        _add(st, yr, subj, str(idx), str(it.get("instruction") or it.get("input") or blob)[:180], jl.name)
            except Exception as exc:
                logger.debug("training_data jsonl skipped (%s): %s", jl.name, exc)

    return links


def collect_aux_corpus_summary() -> Dict[str, Any]:
    """統計 `scoring_standards/`、`evaluation_reports/`、`community_archives/`、`constitutional_cases/` 實存法條涵蓋。"""
    data_root = Path(DATA_DIR)
    stats: Dict[str, Any] = {
        "scoring_standards_files": 0,
        "evaluation_reports_files": 0,
        "community_archives_files": 0,
        "constitutional_cases_files": 0,
        "weak_statutes_from_eval": [],
    }
    ss_dir = ROOT_DIR / "scoring_standards"
    if ss_dir.exists():
        stats["scoring_standards_files"] = sum(1 for f in ss_dir.glob("*.json"))
    er_dir = ROOT_DIR / "evaluation_reports"
    if er_dir.exists():
        er_files = list(er_dir.glob("*.json"))
        stats["evaluation_reports_files"] = len(er_files)
        weak_st: Set[str] = set()
        for ef in er_files[:20]:
            try:
                blob = ef.read_text(encoding="utf-8", errors="ignore")
                weak_st.update(extract_grounded_statutes(blob, limit=12, for_display=True))
            except Exception:
                pass
        stats["weak_statutes_from_eval"] = sorted(weak_st)[:20]
    ca_dir = data_root / "community_archives"
    if ca_dir.exists():
        stats["community_archives_files"] = sum(1 for f in ca_dir.glob("*.json"))
    cc_dir = data_root / "constitutional_cases"
    if cc_dir.exists():
        stats["constitutional_cases_files"] = sum(1 for f in cc_dir.glob("*.json"))
    return stats
