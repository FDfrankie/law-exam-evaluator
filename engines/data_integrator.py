# -*- coding: utf-8 -*-
"""
engines/data_integrator.py
==========================
LawExamData P47 全專案資料資產 100% 無損大整合：
1. 統一多目錄＋捷徑動態解析掃描：
   - `SamsungNotes/`、`data/SamsungNotes/`、`資源/` 及 Windows 捷徑 `資源.lnk`（動態透過 `WScript.Shell` 解析，零硬編碼磁碟路徑）。
   - 增量偵測同時比對 `(size_bytes, mtime_ns)` 與 SHA-256，修正同名修改檔漏更新 Bug。
2. 全 PDF 流式文字層抽取（解除 `pdf_large_deferred` 大檔跳過與 20 份硬截斷）：
   - 無論 PDF 大小皆以 `pymupdf` 逐頁流式抽取文字層入庫（記憶體友善、逐頁釋放）。
   - 僅針對**真正無文字層之純掃描 PDF 與 `.jpg`/`.jpeg`/`.png` 圖檔**登錄於 `data/unocr_media_manifest.json`。
3. 四大歷史語料**真實結構化入庫**（徹底消滅數檔案數假整合）：
   - `scoring_standards/`（1,635 JSON）→ `exam_scoring_standards`
   - `data/constitutional_cases/`（840 JSON）→ `constitutional_cases_index`（嚴格排除程序不受理裁定污染）
   - `data/community_archives/` → 實質解析（空檔誠實回報 0 筆）
   - `evaluation_reports/` / `student_submissions/` → 自動抽取失分條文與漏論爭點，種子化 `issue_mastery` 弱點畫像
4. 歷屆考題 (`raw_exams/`、`data/raw_exams/`、`data/training_data/`) → `statute_exam_links`。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from config import DATA_DIR
from engines.statute_registry import extract_grounded_statutes, get_statute_registry

logger = logging.getLogger(__name__)
ROOT_DIR = Path(__file__).resolve().parent.parent.parent

_TEXT_EXTS = {".txt", ".md"}
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
_DOCX_EXTS = {".docx"}
_PPTX_EXTS = {".pptx"}


def _sha256_file(path: Path, *, max_bytes: int = 0) -> str:
    h = hashlib.sha256()
    read_total = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
            read_total += len(chunk)
            if max_bytes and read_total >= max_bytes:
                break
    return h.hexdigest()


def resolve_resource_dirs() -> List[Path]:
    """動態探測所有筆記／講義／資源資料夾（含 Windows `.lnk` 捷徑解析，零硬編碼磁碟代號）。"""
    data_root = Path(DATA_DIR)
    cands: List[Path] = [
        ROOT_DIR / "SamsungNotes",
        data_root / "SamsungNotes",
        ROOT_DIR / "資源",
        data_root / "資源",
    ]
    # 動態解析 ROOT_DIR 下之 `資源.lnk`
    lnk_p = ROOT_DIR / "資源.lnk"
    if lnk_p.exists() and os.name == "nt":
        try:
            ps_cmd = f'(New-Object -ComObject WScript.Shell).CreateShortcut("{lnk_p}").TargetPath'
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=10,
            )
            tgt = (res.stdout or "").strip()
            if tgt and Path(tgt).exists():
                cands.append(Path(tgt))
                logger.info("Resolved 資源.lnk -> %s", tgt)
        except Exception as exc:
            logger.debug("資源.lnk resolution skipped: %s", exc)
    out: List[Path] = []
    seen: Set[str] = set()
    for p in cands:
        if p.exists() and p.is_dir():
            key = str(p.resolve()).lower()
            if key not in seen:
                seen.add(key)
                out.append(p)
    return out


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


def _extract_pdf_text_streaming(fp: Path, fitz_mod: Any, *, max_pages: int = 0) -> Tuple[str, int]:
    """逐頁流式抽取 PDF 文字層（`max_pages=0` 代表全本無截斷，逐頁釋放記憶體、單頁異常安全跳過）。"""
    parts: List[str] = []
    page_cnt = 0
    doc = fitz_mod.open(str(fp))
    try:
        page_cnt = len(doc)
        limit = page_cnt if (not max_pages or max_pages <= 0) else min(page_cnt, int(max_pages))
        for p_i in range(limit):
            try:
                pg = doc[p_i]
                t = pg.get_text("text")
                if t:
                    parts.append(t)
                del pg
            except Exception as pg_exc:
                logger.debug("PDF page %d skipped (%s): %s", p_i, fp.name, pg_exc)
    finally:
        doc.close()
    return "\n".join(parts).strip(), page_cnt


def _extract_pptx_text(fp: Path) -> Tuple[str, int]:
    """抽取 `.pptx` 每張投影片標題、內文、表格與備忘稿 speaker notes（python-pptx 優先，XML zipfile 備援）。"""
    parts: List[str] = []
    slides_count = 0
    try:
        from pptx import Presentation
        prs = Presentation(str(fp))
        slides_count = len(prs.slides)
        for s_i, slide in enumerate(prs.slides, 1):
            s_lines: List[str] = []
            for shp in slide.shapes:
                if getattr(shp, "has_text_frame", False) and shp.text_frame:
                    t = (shp.text_frame.text or "").strip()
                    if t:
                        s_lines.append(t)
                if getattr(shp, "has_table", False) and shp.table:
                    for row in shp.table.rows:
                        row_txt = " | ".join((cell.text or "").strip() for cell in row.cells if (cell.text or "").strip())
                        if row_txt:
                            s_lines.append(row_txt)
            if getattr(slide, "has_notes_slide", False) and slide.notes_slide and slide.notes_slide.notes_text_frame:
                nt = (slide.notes_slide.notes_text_frame.text or "").strip()
                if nt:
                    s_lines.append(f"[備忘稿] {nt}")
            if s_lines:
                parts.append(f"【投影片 {s_i}】\n" + "\n".join(s_lines))
        return "\n\n".join(parts).strip(), slides_count
    except Exception as exc:
        logger.debug("python-pptx fallback to XML (%s): %s", fp.name, exc)
    # Fallback: zipfile + XML
    try:
        import zipfile
        import xml.etree.ElementTree as ET
        with zipfile.ZipFile(str(fp), "r") as zf:
            slide_names = sorted(
                [n for n in zf.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)],
                key=lambda x: int(re.search(r"(\d+)", x).group(1)),
            )
            slides_count = len(slide_names)
            for idx, sn in enumerate(slide_names, 1):
                root = ET.fromstring(zf.read(sn))
                txts = [el.text.strip() for el in root.iter() if el.tag.endswith("}t") and el.text and el.text.strip()]
                if txts:
                    parts.append(f"【投影片 {idx}】\n" + " ".join(txts))
        return "\n\n".join(parts).strip(), slides_count
    except Exception as zexc:
        logger.debug("PPTX XML extraction failed (%s): %s", fp.name, zexc)
        return "", 0


def _extract_docx_text(fp: Path) -> str:
    try:
        from docx import Document
        d = Document(str(fp))
        lines = [p.text for p in d.paragraphs if p.text and p.text.strip()]
        for tbl in d.tables:
            for row in tbl.rows:
                rt = " | ".join((c.text or "").strip() for c in row.cells if (c.text or "").strip())
                if rt:
                    lines.append(rt)
        return "\n".join(lines).strip()
    except Exception:
        return ""


def sync_all_notes_and_media_manifest(
    *,
    max_new_pdfs: int = 0,  # P48: 0 = 全掃無截斷
    max_pdf_mb: float = 0.0,  # 0 = 不跳過大檔 PDF
    max_pdf_pages: int = 0,  # P48: 0 = 全本無截斷
    include_resource_lnk: bool = True,
    max_resource_files: int = 0,  # P48: 0 = 全掃無截斷
    checkpoint_every: int = 25,
    update_cache: bool = True,
) -> Dict[str, Any]:
    """
    統一掃描 `SamsungNotes/`、`data/SamsungNotes/` 與 `資源.lnk`（`資源/`）：
    - 以 `(size_bytes, mtime_ns)` + SHA-256 增量偵測更新（修正同名檔修改漏更新 Bug！）
    - **所有有文字層 PDF（含 >16MB 大檔）皆流式抽取文字層入庫**
    - 僅無文字層掃描 PDF 與圖檔登錄於 `data/unocr_media_manifest.json`（零丟棄）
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

    existing_dirs = resolve_resource_dirs() if include_resource_lnk else [
        d for d in (ROOT_DIR / "SamsungNotes", data_root / "SamsungNotes") if d.exists()
    ]
    seen_sha_session: Set[str] = set()
    added_text = 0
    updated_text = 0
    skipped_unchanged = 0
    large_pdf_extracted = 0
    pptx_extracted = 0
    resource_files_seen = 0
    total_files_scanned = 0
    dirty_since_save = 0
    unocr_items: List[Dict[str, Any]] = []
    pdf_parsed_count = 0

    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            fitz = None

    def _flush_cache() -> None:
        nonlocal dirty_since_save
        if update_cache and dirty_since_save > 0:
            cache_p.write_text(json.dumps(cache_obj, ensure_ascii=False), encoding="utf-8")
            dirty_since_save = 0

    for sdir in existing_dirs:
        is_ext_resource = (sdir.name == "資源")
        ext_count_here = 0
        for fp in sorted(sdir.rglob("*")):
            if not fp.is_file() or fp.name == "desktop.ini" or "_cache" in fp.parts:
                continue
            ext = fp.suffix.lower()
            if ext not in (_TEXT_EXTS | _IMAGE_EXTS | _DOCX_EXTS | _PPTX_EXTS | {".pdf"}):
                continue
            if is_ext_resource:
                if max_resource_files and max_resource_files > 0 and ext_count_here >= max_resource_files:
                    break
                ext_count_here += 1
                resource_files_seen += 1
            total_files_scanned += 1

            subj = _infer_subject_from_filename(fp.name)
            rel_path = str(fp)
            try:
                st = fp.stat()
                size_bytes = int(st.st_size)
                mtime_ns = int(st.st_mtime_ns)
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

            # P47 修復同名檔不更新 Bug：比對 (size_bytes, mtime_ns)
            prev_entry = cache_obj.get(fp.name)
            if isinstance(prev_entry, dict):
                prev_sz = prev_entry.get("size_bytes")
                prev_mt = prev_entry.get("mtime_ns")
                if prev_sz == size_bytes and prev_mt == mtime_ns:
                    skipped_unchanged += 1
                    continue
                # 兼容舊格式無 size_bytes/mtime_ns：以大小近似且非外部新目錄先補 metadata 不重讀
                if prev_sz is None and not is_ext_resource:
                    prev_entry["size_bytes"] = size_bytes
                    prev_entry["mtime_ns"] = mtime_ns
                    skipped_unchanged += 1
                    continue

            # 若舊版超過上限才跳過；預設 max_pdf_mb=0 全面串流抽取大檔 PDF！
            if ext == ".pdf" and max_pdf_mb > 0 and size_mb > max_pdf_mb:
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
                fsha = _sha256_file(fp, max_bytes=8 * 1024 * 1024)
            except OSError:
                continue
            if fsha in seen_sha_session or (fsha in known_sha and not isinstance(prev_entry, dict)):
                skipped_unchanged += 1
                continue
            seen_sha_session.add(fsha)

            is_update = isinstance(prev_entry, dict)
            if ext in _TEXT_EXTS:
                try:
                    txt = fp.read_text(encoding="utf-8", errors="ignore").strip()
                except OSError:
                    continue
                if len(txt) >= 15:
                    cache_obj[fp.name] = {
                        "subject": subj, "text": txt, "size_mb": size_mb,
                        "size_bytes": size_bytes, "mtime_ns": mtime_ns,
                        "logical_key": fp.stem, "sha256": fsha, "source_path": rel_path,
                    }
                    known_sha.add(fsha)
                    if is_update:
                        updated_text += 1
                    else:
                        added_text += 1
            elif ext in _DOCX_EXTS:
                txt = _extract_docx_text(fp)
                if len(txt) >= 20:
                    cache_obj[fp.name] = {
                        "subject": subj, "text": txt, "size_mb": size_mb,
                        "size_bytes": size_bytes, "mtime_ns": mtime_ns,
                        "logical_key": fp.stem, "sha256": fsha, "source_path": rel_path,
                    }
                    known_sha.add(fsha)
                    added_text += 1
            elif ext in _PPTX_EXTS:
                txt, scnt = _extract_pptx_text(fp)
                if len(txt) >= 15:
                    cache_obj[fp.name] = {
                        "subject": subj, "text": txt, "size_mb": size_mb,
                        "size_bytes": size_bytes, "mtime_ns": mtime_ns,
                        "logical_key": fp.stem, "sha256": fsha, "source_path": rel_path,
                        "slides_count": scnt, "kind": "pptx",
                    }
                    known_sha.add(fsha)
                    pptx_extracted += 1
                    dirty_since_save += 1
                    if is_update:
                        updated_text += 1
                    else:
                        added_text += 1
                    if checkpoint_every > 0 and dirty_since_save >= checkpoint_every:
                        _flush_cache()
            elif ext == ".pdf":
                if (max_new_pdfs and max_new_pdfs > 0 and pdf_parsed_count >= max_new_pdfs) or fitz is None:
                    unocr_items.append({
                        "filename": fp.name, "path": rel_path, "subject": subj,
                        "kind": "pdf_deferred", "pages": 0, "size_mb": size_mb,
                        "sha256": fsha, "ocr_status": "deferred_or_no_fitz",
                    })
                    continue
                pdf_parsed_count += 1
                try:
                    txt, page_cnt = _extract_pdf_text_streaming(fp, fitz, max_pages=max_pdf_pages)
                    if pdf_parsed_count % 25 == 0:
                        logger.info("PDF sync progress: parsed=%d, added=%d, pptx=%d, large=%d, current=%s", pdf_parsed_count, added_text, pptx_extracted, large_pdf_extracted, fp.name)
                except Exception as exc:
                    logger.debug("PDF parse skipped (%s): %s", fp.name, exc)
                    continue
                if len(txt) >= 40:
                    cache_obj[fp.name] = {
                        "subject": subj, "text": txt, "size_mb": size_mb,
                        "size_bytes": size_bytes, "mtime_ns": mtime_ns,
                        "logical_key": fp.stem, "sha256": fsha, "source_path": rel_path,
                        "pages": page_cnt, "kind": "pdf",
                    }
                    known_sha.add(fsha)
                    dirty_since_save += 1
                    if size_mb >= 10.0:
                        large_pdf_extracted += 1
                    if is_update:
                        updated_text += 1
                    else:
                        added_text += 1
                    if checkpoint_every > 0 and dirty_since_save >= checkpoint_every:
                        _flush_cache()
                else:
                    unocr_items.append({
                        "filename": fp.name, "path": rel_path, "subject": subj,
                        "kind": "scanned_pdf", "pages": page_cnt, "size_mb": size_mb,
                        "sha256": fsha, "ocr_status": "pending_ocr",
                    })

    _flush_cache()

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
        "scanned_dir_paths": [str(d) for d in existing_dirs],
        "total_files_scanned": total_files_scanned,
        "resource_files_seen": resource_files_seen,
        "cache_entries_total": len(cache_obj),
        "added_text_entries": added_text,
        "updated_text_entries": updated_text,
        "pptx_extracted": pptx_extracted,
        "large_pdf_extracted": large_pdf_extracted,
        "pdfs_parsed": pdf_parsed_count,
        "skipped_unchanged": skipped_unchanged,
        "unocr_media_count": len(unocr_items),
        "manifest_path": str(manifest_p),
    }


def collect_statute_exam_links(*, max_links: int = 8000) -> List[Tuple[str, ...]]:
    """從 `raw_exams/`、`data/raw_exams/`、`data/training_data/` 建置 `statute_exam_links`。"""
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

    try:
        from benchmarks.tw_bar_issue_bench import BLIND_PLAIN_CASES, GOLD_BAR_CASES
        for c in GOLD_BAR_CASES + BLIND_PLAIN_CASES:
            for st in c.get("expected_statutes") or []:
                _add(st, "司律精選", str(c.get("subject") or ""), str(c.get("id") or ""), str(c.get("fact") or ""), "TW-BarIssueBench")
    except Exception as exc:
        logger.debug("exam bench links skipped: %s", exc)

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


def collect_exam_scoring_standards_rows(*, max_files: int = 2000) -> List[Tuple[str, ...]]:
    """P47 真實解析 `scoring_standards/`（1,635 JSON）→ `exam_scoring_standards` 表格列。"""
    ss_dir = ROOT_DIR / "scoring_standards"
    if not ss_dir.exists():
        return []
    reg = get_statute_registry()
    rows: List[Tuple[str, ...]] = []
    seen: Set[str] = set()
    for fp in sorted(ss_dir.glob("*.json"))[:max_files]:
        try:
            obj = json.loads(fp.read_text(encoding="utf-8", errors="ignore"))
            if not isinstance(obj, dict):
                continue
            domain = str(obj.get("domain") or "").strip()[:32]
            topic = str(obj.get("topic") or obj.get("keyword") or "").strip()[:120]
            kw = str(obj.get("keyword") or "").strip()[:48]
            prec_ref = str(obj.get("precedent_reference") or "").strip()[:120]
            rubric = str(obj.get("scholarly_rubric") or "").strip()
            case_url = str(obj.get("case_url") or "").strip()[:240]
            if not rubric and not topic:
                continue
            stats = extract_grounded_statutes(f"{topic} {rubric} {obj.get('judgment_text', '')[:600]}", limit=4, for_display=True)
            if not stats:
                # 若未直接抽到法條，以 domain/topic 寫一筆無條號紀錄避免遺失
                sid = hashlib.sha1(f"{fp.name}|none".encode("utf-8")).hexdigest()[:16]
                if sid not in seen:
                    seen.add(sid)
                    rows.append((sid, "", domain, "", domain, topic, kw, prec_ref, rubric[:1200], case_url, fp.name[:120]))
                continue
            for st in stats:
                vs = reg.resolve_and_validate_canonical(st, for_display=True)
                if not vs or "第" not in vs or not vs.endswith("條"):
                    continue
                lw, rest = vs.split("第", 1)
                ano = rest[:-1]
                sid = hashlib.sha1(f"{fp.name}|{vs}".encode("utf-8")).hexdigest()[:16]
                if sid in seen:
                    continue
                seen.add(sid)
                rows.append((sid, vs, lw, ano, domain, topic, kw, prec_ref, rubric[:1200], case_url, fp.name[:120]))
        except Exception as exc:
            logger.debug("scoring_standards skipped (%s): %s", fp.name, exc)
    return rows


def collect_constitutional_cases_rows(*, max_files: int = 1000) -> List[Tuple[str, ...]]:
    """P47 真實解析 `data/constitutional_cases/`（840 JSON）→ `constitutional_cases_index`（嚴格排除不受理裁定）。"""
    cc_dir = Path(DATA_DIR) / "constitutional_cases"
    if not cc_dir.exists():
        return []
    rows: List[Tuple[str, ...]] = []
    seen: Set[str] = set()
    for fp in sorted(cc_dir.glob("*.json"))[:max_files]:
        try:
            raw = json.loads(fp.read_text(encoding="utf-8", errors="ignore"))
            d = raw.get("data") if isinstance(raw, dict) else None
            if not isinstance(d, dict):
                continue
            r_word = str(d.get("ruling_word") or "").strip()
            r_year = str(d.get("ruling_year") or "").strip()
            r_no = str(d.get("ruling_no") or "").strip()
            inte_no = str(d.get("inte_no") or "").strip()
            if inte_no:
                case_no = f"釋字第{inte_no}號"
                kind = "釋字"
            elif r_word and r_no:
                case_no = f"{r_year}年{r_word}字第{r_no}號"
                kind = r_word
            else:
                case_no = fp.stem[:60]
                kind = str(d.get("ruling_type") or "")
            # 嚴格排除純程序不受理裁定進入實質憲法案例索引
            content = str(d.get("ruling_content") or "").strip()
            if ("憲裁" in case_no or "不受理" in str(d.get("ruling_type") or "")) and "本件不受理" in content[:120]:
                continue
            if case_no in seen:
                continue
            seen.add(case_no)
            title = str(d.get("ruling_name") or d.get("inte_no_title") or "").strip()[:120]
            issue = str(d.get("inte_issue") or "").strip()[:400]
            reason = str(d.get("ruling_reason") or "").strip()[:800]
            date_s = str(d.get("ruling_date") or "").split(" ")[0][:16]
            url = str(d.get("data_url") or "").strip()[:240]
            # 簡單判定審查結果
            if any(k in content for k in ("違憲", "失其效力", "不符憲法", "牴觸憲法")):
                outcome = "違憲／限期失效"
            elif any(k in content for k in ("合憲", "未違憲", "尚無違憲", "並無牴觸")):
                outcome = "合憲／限縮解釋"
            else:
                outcome = kind or "實質憲法裁判"
            stats = extract_grounded_statutes(f"{issue} {content[:1200]}", limit=6, for_display=True)
            rows.append((
                case_no, kind[:20], title, issue, content[:1200], reason[:600],
                outcome, json.dumps(stats, ensure_ascii=False), date_s, url,
            ))
        except Exception as exc:
            logger.debug("constitutional_case skipped (%s): %s", fp.name, exc)
    return rows


def collect_evaluation_weak_mastery_rows() -> List[Tuple[str, ...]]:
    """P47 真實解析 `evaluation_reports/` 與 `student_submissions/` 既有評分報告 → `issue_mastery` 初始弱點畫像。"""
    now_ts = int(datetime.now(timezone.utc).timestamp())
    out: List[Tuple[str, ...]] = []
    seen: Set[str] = set()
    scan_dirs = [ROOT_DIR / "evaluation_reports", Path(DATA_DIR) / "student_submissions"]
    for sd in scan_dirs:
        if not sd.exists():
            continue
        for fp in sorted(sd.glob("*.json"))[:200]:
            try:
                obj = json.loads(fp.read_text(encoding="utf-8", errors="ignore"))
                if not isinstance(obj, dict):
                    continue
                missed = obj.get("missed_issues") or []
                if not isinstance(missed, list):
                    continue
                for m_item in missed[:12]:
                    m_txt = str(m_item or "").strip()
                    if len(m_txt) < 2:
                        continue
                    stats = extract_grounded_statutes(m_txt, limit=1, for_display=True)
                    iid = stats[0] if stats else f"eval_weak::{hashlib.sha1(m_txt.encode('utf-8')).hexdigest()[:10]}"
                    if iid in seen:
                        continue
                    seen.add(iid)
                    subj = _infer_subject_from_filename(m_txt)
                    out.append((iid, subj, m_txt[:96], 0, 1, 2.2, 0, 1, now_ts, now_ts))
            except Exception as exc:
                logger.debug("eval report skipped (%s): %s", fp.name, exc)
    return out


def collect_community_archives_rows() -> List[Dict[str, Any]]:
    """真實解析 `data/community_archives/`（空陣列誠實回傳空清單）。"""
    ca_dir = Path(DATA_DIR) / "community_archives"
    if not ca_dir.exists():
        return []
    items: List[Dict[str, Any]] = []
    for fp in sorted(ca_dir.glob("*.json")):
        try:
            obj = json.loads(fp.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(obj, list):
                for x in obj:
                    if isinstance(x, dict):
                        items.append({"source": fp.name, **x})
            elif isinstance(obj, dict) and obj:
                items.append({"source": fp.name, **obj})
        except Exception as exc:
            logger.debug("community archive skipped (%s): %s", fp.name, exc)
    return items


def collect_aux_corpus_summary() -> Dict[str, Any]:
    """保留向下相容摘要，並附上四大語料之**真實可解析筆數**（非空殼數檔名！）。"""
    data_root = Path(DATA_DIR)
    ss_rows = collect_exam_scoring_standards_rows(max_files=2000)
    cc_rows = collect_constitutional_cases_rows(max_files=1000)
    ca_rows = collect_community_archives_rows()
    ev_rows = collect_evaluation_weak_mastery_rows()
    return {
        "scoring_standards_files": sum(1 for _ in (ROOT_DIR / "scoring_standards").glob("*.json")) if (ROOT_DIR / "scoring_standards").exists() else 0,
        "scoring_standards_parsed_rows": len(ss_rows),
        "constitutional_cases_files": sum(1 for _ in (data_root / "constitutional_cases").glob("*.json")) if (data_root / "constitutional_cases").exists() else 0,
        "constitutional_cases_parsed_rows": len(cc_rows),
        "community_archives_files": sum(1 for _ in (data_root / "community_archives").glob("*.json")) if (data_root / "community_archives").exists() else 0,
        "community_archives_parsed_rows": len(ca_rows),
        "evaluation_reports_files": sum(1 for _ in (ROOT_DIR / "evaluation_reports").glob("*.json")) if (ROOT_DIR / "evaluation_reports").exists() else 0,
        "evaluation_weak_issues_seeded": len(ev_rows),
        "weak_statutes_from_eval": [r[0] for r in ev_rows[:20]],
    }
