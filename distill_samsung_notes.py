# -*- coding: utf-8 -*-
"""
Samsung Notes 增量法學手寫筆記批次 OCR 蒸餾、版本去重與雙路徑固化管線 (v3.0)
===========================================================================
升級重點：
1. 邏輯章節鍵自動去重（get_logical_note_key）：去除 Samsung Notes 匯出尾端時間戳
   （如 _261123_184852 vs _260705_033238），同一章節僅保留最新版，徹底解決新舊筆記並存問題。
2. SHA-256 + mtime 增量異動偵測：不僅掃描 data/SamsungNotes/，更同步納管「資源」資料夾之最新
   PDF/DOCX 筆記；若檔案內容已更新，立即作廢舊快取並重新萃取／OCR。
3. 雙路徑鏡像固化：將最新文字一次性寫入 SQLite (user_notes + user_notes_fts) 並同步輸出至
   DATA_DIR 與 code/data/ 之 samsung_notes_cache.json 與 drive_notes_manifest.json。
4. 支援一鍵匯出 Gemini Fine-Tuning 標準 Chat JSONL（{"messages": [...]}）。
5. 全方位防護 Google Drive 虛擬硬碟 WinError 183。
"""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception as _exc:
        logging.getLogger(__name__).debug("stdout reconfigure skipped: %s", _exc)
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception as _exc:
        logging.getLogger(__name__).debug("stderr reconfigure skipped: %s", _exc)

try:
    import pypdfium2 as pdfium
except ImportError:
    pdfium = None

try:
    from PIL import Image
except ImportError:
    Image = None

from config import DATA_DIR, SAMSUNG_NOTES_DIR, PROJECT_ROOT
from doc_parser import ocr_handwritten_images
from ingest_user_notes_to_sft import (
    render_pdf_to_images,
    get_google_drive_notes_list,
    sync_all_drive_notes_to_samsung_notes,
)
import logging
logger = logging.getLogger(__name__)

DB_PATH = Path(DATA_DIR) / "judicial_authority.db"
CACHE_DIR = Path(SAMSUNG_NOTES_DIR) / "_cache"
CLOUD_CACHE_PATHS = [
    Path(DATA_DIR) / "samsung_notes_cache.json",
    Path(__file__).resolve().parent / "data" / "samsung_notes_cache.json",
]
GEMINI_SFT_CHAT_OUT = Path(DATA_DIR) / "training_data" / "law_exam_gemini_sft_chat.jsonl"

# 匹配 Samsung Notes 匯出時間戳，例如 _261123_184852 或 _20261123_184852
_TIMESTAMP_SUFFIX_RE = re.compile(r"[_-](20\d{6}|\d{6})[_-](\d{6})(?=\.[^.]+$|$)")


def _safe_mkdir(p: Path) -> None:
    try:
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, OSError):
        pass


def extract_filename_timestamp(filename: str) -> str:
    """萃取 Samsung Notes 檔名尾端時間戳（正規化為 YYYYMMDDHHMMSS 字串供新舊版本排序）。"""
    m = _TIMESTAMP_SUFFIX_RE.search(filename or "")
    if not m:
        return ""
    d_part, t_part = m.group(1), m.group(2)
    if len(d_part) == 6:
        d_part = "20" + d_part
    return d_part + t_part


def get_logical_note_key(subject: str, filename: str) -> str:
    """
    移除 Samsung Notes 匯出時間戳與副檔名雜訊，產出標準邏輯章節鍵。
    範例：
      ("身分法", "身分法_四、夫妻財產制_261123_184852.pdf") -> "身分法::四、夫妻財產制.pdf"
      ("身分法", "身分法_四、夫妻財產制_260705_033238.pdf") -> "身分法::四、夫妻財產制.pdf"
    """
    clean_sub = (subject or "其他").strip()
    base = Path(filename or "").name
    if clean_sub and base.startswith(f"{clean_sub}_"):
        base = base[len(clean_sub) + 1:]
    base_no_ts = _TIMESTAMP_SUFFIX_RE.sub("", base)
    base_no_ts = re.sub(r"\s+", " ", base_no_ts).strip()
    return f"{clean_sub}::{base_no_ts}".lower()


def compute_file_sha256(file_path: Path, chunk_size: int = 1024 * 1024) -> str:
    """串流計算實體檔案 SHA-256（超低記憶體占用）。"""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def deduplicate_latest_notes(notes_list: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    依據 logical_key 進行版本汰換：同一章節若同時存在多份時間戳版本，僅保留最新版。
    回傳：(latest_notes, superseded_old_notes)
    """
    best_map: Dict[str, Tuple[Tuple[str, float, float], Dict[str, Any]]] = {}
    superseded: List[Dict[str, Any]] = []

    for item in notes_list:
        fname = item.get("filename") or item.get("orig_filename") or ""
        subj = item.get("subject") or (fname.split("_")[0] if "_" in fname else "其他")
        lkey = get_logical_note_key(subj, fname)
        p = item.get("path")
        p_obj = Path(p) if p else None

        ts_str = extract_filename_timestamp(fname) or extract_filename_timestamp(item.get("orig_filename", ""))
        mtime = 0.0
        size_b = 0.0
        if p_obj and p_obj.exists() and p_obj.is_file():
            try:
                st = p_obj.stat()
                mtime = float(st.st_mtime)
                size_b = float(st.st_size)
            except OSError:
                pass
        rank = (ts_str, mtime, size_b)
        enriched = dict(item)
        enriched["logical_key"] = lkey
        enriched["version_ts"] = ts_str

        if lkey not in best_map:
            best_map[lkey] = (rank, enriched)
        else:
            prev_rank, prev_item = best_map[lkey]
            if rank > prev_rank:
                superseded.append(prev_item)
                best_map[lkey] = (rank, enriched)
            else:
                superseded.append(enriched)

    return [v[1] for v in best_map.values()], superseded


def init_user_notes_db(db_path: Path = DB_PATH):
    """初始化 user_notes 與 FTS5 全文檢索表，並自動遷移新增增量追蹤欄位。"""
    _safe_mkdir(CACHE_DIR)
    _safe_mkdir(db_path.parent)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        cur = conn.cursor()
        path_str = str(db_path).replace("\\", "/")
        is_cloud_sync = any(k in path_str for k in ["我的雲端硬碟", "Google Drive", "GoogleDrive", "DriveFS", "OneDrive"])
        if is_cloud_sync:
            cur.execute("PRAGMA journal_mode = TRUNCATE;")
        else:
            cur.execute("PRAGMA journal_mode = WAL;")
        cur.execute("PRAGMA synchronous = NORMAL;")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS user_notes (
                note_id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                subject TEXT,
                author TEXT,
                page_count INTEGER DEFAULT 1,
                size_mb REAL DEFAULT 0.0,
                extracted_text TEXT,
                summary TEXT,
                has_ocr INTEGER DEFAULT 0,
                logical_key TEXT,
                source_path TEXT,
                source_mtime REAL DEFAULT 0.0,
                source_sha256 TEXT,
                updated_at TEXT
            );
        """)
        existing_cols = {r[1] for r in cur.execute("PRAGMA table_info(user_notes)").fetchall()}
        for col_def in [
            ("logical_key", "TEXT"),
            ("source_path", "TEXT"),
            ("source_mtime", "REAL DEFAULT 0.0"),
            ("source_sha256", "TEXT"),
        ]:
            if col_def[0] not in existing_cols:
                try:
                    cur.execute(f"ALTER TABLE user_notes ADD COLUMN {col_def[0]} {col_def[1]};")
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)

        cur.execute("CREATE INDEX IF NOT EXISTS idx_unotes_sub ON user_notes(subject);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_unotes_fn ON user_notes(filename);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_unotes_lkey ON user_notes(logical_key);")

        cur.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS user_notes_fts USING fts5(
                note_id UNINDEXED,
                filename,
                subject,
                extracted_text,
                summary,
                tokenize='unicode61'
            );
        """)
        conn.commit()
    finally:
        conn.close()


def save_note_to_db(rec: Dict[str, Any], db_path: Path = DB_PATH):
    """寫入單筆筆記至 SQLite 與 FTS5（含 logical_key、source_sha256 與自動汰換同章節舊版）。"""
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        cur = conn.cursor()
        lkey = rec.get("logical_key") or get_logical_note_key(rec.get("subject", "其他"), rec["filename"])
        # 若同邏輯章節存在其他舊檔名，自動淘汰舊紀錄避免檢索重複
        old_ids = [
            r[0]
            for r in cur.execute(
                "SELECT note_id FROM user_notes WHERE logical_key = ? AND note_id != ?",
                (lkey, rec["note_id"]),
            ).fetchall()
        ]
        for oid in old_ids:
            cur.execute("DELETE FROM user_notes WHERE note_id = ?", (oid,))
            try:
                cur.execute("DELETE FROM user_notes_fts WHERE note_id = ?", (oid,))
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)

        cur.execute("""
            INSERT OR REPLACE INTO user_notes (
                note_id, filename, subject, author, page_count, size_mb,
                extracted_text, summary, has_ocr, logical_key, source_path,
                source_mtime, source_sha256, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            rec["note_id"],
            rec["filename"],
            rec.get("subject", "其他"),
            rec.get("author", ""),
            rec.get("page_count", 1),
            rec.get("size_mb", 0.0),
            rec["extracted_text"],
            rec.get("summary", ""),
            rec.get("has_ocr", 0),
            lkey,
            rec.get("source_path", ""),
            float(rec.get("source_mtime", 0.0)),
            rec.get("source_sha256", ""),
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        ))

        try:
            cur.execute("DELETE FROM user_notes_fts WHERE note_id = ?", (rec["note_id"],))
            cur.execute("""
                INSERT INTO user_notes_fts (note_id, filename, subject, extracted_text, summary)
                VALUES (?, ?, ?, ?, ?)
            """, (rec["note_id"], rec["filename"], rec.get("subject", "其他"), rec["extracted_text"], rec.get("summary", "")))
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)
        conn.commit()
    finally:
        conn.close()


def get_existing_db_note_meta(db_path: Path = DB_PATH) -> Dict[str, Dict[str, Any]]:
    """獲取資料庫既有筆記之內文長度、source_sha256、source_mtime 與 logical_key 供增量比對。"""
    if not db_path.exists():
        return {}
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT filename, extracted_text, source_sha256, source_mtime, logical_key, size_mb, subject "
            "FROM user_notes WHERE length(extracted_text) > 50"
        ).fetchall()
        return {
            r["filename"]: {
                "text": r["extracted_text"],
                "sha256": r["source_sha256"] or "",
                "mtime": float(r["source_mtime"] or 0.0),
                "logical_key": r["logical_key"] or "",
                "size_mb": float(r["size_mb"] or 0.0),
                "subject": r["subject"] or "其他",
            }
            for r in rows
        }
    except Exception:
        return {}
    finally:
        conn.close()


def extract_single_note(
    file_path: Path,
    normalized_filename: Optional[str] = None,
    subject_override: Optional[str] = None,
    author: str = "",
    max_pages: int = 0,
    force_ocr: bool = False,
    enable_ocr: bool = True,
) -> Dict[str, Any]:
    """
    對單一筆記抽取文字：
    1. 數位 PDF 文字層優先抽取（max_pages <= 0 表示全頁數）
    2. Word (.docx) 段落與表格抽取
    3. 圖片 / 純手寫掃描 PDF 調用 Gemini 多模態執行手寫法學 OCR
    """
    ext = file_path.suffix.lower()
    out_fname = normalized_filename or file_path.name
    stem = Path(out_fname).stem
    subject = subject_override or (stem.split("_")[0] if "_" in stem else "其他")
    st = file_path.stat()
    size_mb = round(st.st_size / (1024 * 1024), 2)
    source_mtime = float(st.st_mtime)
    source_sha256 = compute_file_sha256(file_path)
    page_count = 1
    has_ocr = 0
    extracted_text = ""

    if ext == ".pdf":
        if pdfium:
            try:
                doc = pdfium.PdfDocument(file_path)
                page_count = len(doc)
                pages_to_read = page_count if (not max_pages or max_pages <= 0) else min(page_count, max_pages)
                extracted_pages = []
                for i in range(pages_to_read):
                    t = doc[i].get_textpage().get_text_range().strip()
                    if t:
                        extracted_pages.append(f"--- [第 {i + 1} 頁] ---\n" + t)
                digital_text = "\n\n".join(extracted_pages).strip()

                if len(digital_text) > 100 and not force_ocr:
                    extracted_text = digital_text
                elif enable_ocr:
                    imgs = render_pdf_to_images(file_path, max_pages=pages_to_read)
                    if imgs:
                        print(f"  [啟動多模態手寫 OCR] 筆記《{out_fname}》共 {len(imgs)} 頁...")
                        ocr_res = ocr_handwritten_images(imgs, prompt_hint=f"考科：{subject}，筆記主旨：{stem}")
                        if ocr_res and not ocr_res.startswith("[") and "[第 " not in ocr_res[:20]:
                            extracted_text = ocr_res
                            has_ocr = 1
                        elif digital_text:
                            extracted_text = digital_text
                elif digital_text:
                    extracted_text = digital_text
            except Exception as e:
                print(f"  [!] PDF 解析異常 {out_fname}: {e}")

    elif ext == ".docx":
        try:
            import docx
            d = docx.Document(str(file_path))
            parts = [p.text.strip() for p in d.paragraphs if p.text and p.text.strip()]
            for tbl in d.tables:
                for row in tbl.rows:
                    row_txt = " | ".join(c.text.strip() for c in row.cells if c.text and c.text.strip())
                    if row_txt:
                        parts.append(row_txt)
            extracted_text = "\n".join(parts)
        except Exception as e:
            print(f"  [!] Word (.docx) 解析異常 {out_fname}: {e}")

    elif ext in [".png", ".jpg", ".jpeg", ".webp"]:
        if Image and enable_ocr:
            try:
                img = Image.open(file_path)
                ocr_res = ocr_handwritten_images([img], prompt_hint=f"考科：{subject}，手寫圖檔：{stem}")
                if ocr_res and not ocr_res.startswith("[") and "[第 " not in ocr_res[:20]:
                    extracted_text = ocr_res
                    has_ocr = 1
            except Exception as e:
                print(f"  [!] 圖片 OCR 異常 {out_fname}: {e}")

    elif ext in [".txt", ".md"]:
        try:
            extracted_text = file_path.read_text(encoding="utf-8", errors="replace")
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)

    return {
        "note_id": out_fname,
        "filename": out_fname,
        "subject": subject,
        "author": author,
        "page_count": page_count,
        "size_mb": size_mb,
        "extracted_text": extracted_text,
        "summary": extracted_text[:300] if extracted_text else "",
        "has_ocr": has_ocr,
        "logical_key": get_logical_note_key(subject, out_fname),
        "source_path": str(file_path),
        "source_mtime": source_mtime,
        "source_sha256": source_sha256,
    }


def export_cloud_cache_mirrors(cloud_cache_dict: Dict[str, Any], target_paths: Optional[List[Path]] = None) -> List[Path]:
    """將去重後之最新筆記快取同步鏡像匯出至 DATA_DIR 與 code/data/（確保 Streamlit Cloud 同步最新）。"""
    from datetime import datetime
    written: List[Path] = []
    seen = set()
    payload_str = json.dumps(cloud_cache_dict, ensure_ascii=False, indent=2)
    for out_p in (target_paths or CLOUD_CACHE_PATHS):
        rp = str(out_p.resolve())
        if rp in seen:
            continue
        seen.add(rp)
        tmp_p = out_p.with_suffix(".json.tmp")
        try:
            _safe_mkdir(out_p.parent)
            tmp_p.write_text(payload_str, encoding="utf-8")
            try:
                os.replace(tmp_p, out_p)
            except (PermissionError, OSError):
                out_p.write_text(payload_str, encoding="utf-8")
                try:
                    tmp_p.unlink(missing_ok=True)
                except OSError:
                    pass
            st_info = out_p.stat()
            mtime_str = datetime.fromtimestamp(st_info.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            print(f"  [Mirror] {out_p} | {st_info.st_size / (1024 * 1024):.2f} MB | mtime={mtime_str}")
            written.append(out_p)
        except Exception as exc:
            print(f"[!] 匯出雲端快取失敗 {out_p}: {exc}")
    return written


def export_gemini_sft_chat_jsonl(
    db_path: Path = DB_PATH,
    output_path: Path = GEMINI_SFT_CHAT_OUT,
    min_chars: int = 120,
) -> Dict[str, Any]:
    """
    將已蒸餾之個人法學筆記轉為 Google AI Studio / Gemini Fine-Tuning 標準 Chat JSONL 格式：
    {"messages": [{"role": "system", ...}, {"role": "user", ...}, {"role": "model", ...}]}
    """
    if not db_path.exists():
        return {"success": False, "count": 0, "error": f"找不到資料庫: {db_path}"}

    conn = sqlite3.connect(str(db_path), timeout=30.0)
    rows = []
    try:
        rows = conn.execute(
            "SELECT filename, subject, extracted_text FROM user_notes WHERE length(extracted_text) >= ? ORDER BY subject, filename",
            (min_chars,),
        ).fetchall()
    finally:
        conn.close()

    _safe_mkdir(output_path.parent)
    count = 0
    with open(output_path, "w", encoding="utf-8") as out_f:
        for fn, subj, txt in rows:
            clean_txt = (txt or "").strip()
            if len(clean_txt) < min_chars:
                continue
            topic_title = Path(fn).stem
            topic_title = _TIMESTAMP_SUFFIX_RE.sub("", topic_title)
            sys_msg = f"你是台灣司律國考與法學體系導師，專精《{subj or '法學'}》，嚴格依據使用者個人法學筆記之爭點、法條與學說實務脈絡作答。"
            # 依 6000 字分段避免單筆樣本過長
            chunks = [clean_txt[i:i + 6000] for i in range(0, min(len(clean_txt), 24000), 6000)]
            for idx, ch in enumerate(chunks, 1):
                part_hint = f"（第 {idx}/{len(chunks)} 部分）" if len(chunks) > 1 else ""
                record = {
                    "messages": [
                        {"role": "system", "content": sys_msg},
                        {
                            "role": "user",
                            "content": f"請依據個人《{subj}》筆記《{topic_title}》{part_hint}，完整整理本單元的法條依據、核心爭點與學說實務見解。",
                        },
                        {"role": "model", "content": ch},
                    ]
                }
                out_f.write(json.dumps(record, ensure_ascii=False) + "\n")
                count += 1

    return {"success": True, "count": count, "output_path": str(output_path)}


def run_batch_distillation(
    max_ocr_items: Optional[int] = None,
    force_refresh: bool = False,
    max_pages: int = 0,
    incremental: bool = True,
) -> Dict[str, Any]:
    """
    執行 Samsung Notes + 「資源」資料夾之增量去重抽取、OCR 蒸餾與雙路徑固化。
    - 同一邏輯章節自動僅保留最新時間戳版本（自動納管 11 月等新版筆記並淘汰舊版）。
    - 比對檔案 SHA-256，若同名檔案內容已更新，自動作廢舊快取重新抽取。
    """
    print("=" * 70)
    print("🚀 啟動 Samsung Notes 增量去重 OCR 蒸餾與雙路徑固化管線 (v3.0)")
    print(f"📂 SamsungNotes 目錄: {SAMSUNG_NOTES_DIR}")
    print(f"💾 固化資料庫: {DB_PATH}")
    print("=" * 70)

    init_user_notes_db()
    existing_meta = get_existing_db_note_meta()
    print(f"[*] 資料庫既有有效筆記：{len(existing_meta)} 份。")

    raw_drive_notes = get_google_drive_notes_list(force_refresh=True)
    # 僅保留實體存在之本機檔案進行蒸餾
    local_notes = [n for n in raw_drive_notes if n.get("path") and Path(n["path"]).exists() and Path(n["path"]).is_file()]
    latest_notes, superseded_notes = deduplicate_latest_notes(local_notes)
    print(f"[*] 掃描到本機有效筆記 {len(local_notes)} 份 ➔ 版本去重後保留最新版 {len(latest_notes)} 份（汰換過時舊版 {len(superseded_notes)} 份）。")

    cloud_cache_dict: Dict[str, Any] = {}
    early_stopped = False
    ocr_count = 0
    digital_count = 0
    skipped_count = 0
    updated_count = 0
    consecutive_ocr_failures = 0
    ocr_circuit_open = False

    for idx, n in enumerate(latest_notes, 1):
        f = Path(n["path"])
        out_fname = n["filename"]
        subj = n.get("subject", "其他")
        author = n.get("author", "")
        lkey = n["logical_key"]

        try:
            cur_sha = compute_file_sha256(f)
            cur_mtime = float(f.stat().st_mtime)
        except OSError as e_stat:
            print(f"  [!] 無法讀取檔案 {f}: {e_stat}")
            continue

        prev = existing_meta.get(out_fname)
        cache_file = CACHE_DIR / f"{out_fname}.txt"
        is_unchanged = (
            not force_refresh
            and prev is not None
            and prev.get("sha256") == cur_sha
            and len(prev.get("text", "").strip()) > 50
        )

        # 向下相容：舊資料庫未存 sha256 時，若 incremental=True 且本地快取檔比原檔更新，則補齊 sha256 而不重跑 OCR
        if not is_unchanged and not force_refresh and incremental and prev is not None and not prev.get("sha256"):
            if cache_file.exists() and cache_file.stat().st_mtime >= cur_mtime and len(prev.get("text", "").strip()) > 50:
                is_unchanged = True
                save_note_to_db({
                    "note_id": out_fname,
                    "filename": out_fname,
                    "subject": subj,
                    "author": author,
                    "size_mb": round(f.stat().st_size / (1024 * 1024), 2),
                    "extracted_text": prev["text"],
                    "summary": prev["text"][:300],
                    "logical_key": lkey,
                    "source_path": str(f),
                    "source_mtime": cur_mtime,
                    "source_sha256": cur_sha,
                })

        if is_unchanged:
            skipped_count += 1
            cached_text = prev["text"]
            cloud_cache_dict[out_fname] = {
                "subject": subj,
                "text": cached_text,
                "size_mb": round(f.stat().st_size / (1024 * 1024), 2),
                "logical_key": lkey,
                "sha256": cur_sha,
            }
            if idx % 30 == 0:
                print(f"  [{idx}/{len(latest_notes)}] [未異動秒略過] 《{out_fname[:32]}》({len(cached_text):,} 字)")
            continue

        reason_tag = "內容已更新" if prev is not None else "新版/新增筆記"
        print(f"\n[{idx}/{len(latest_notes)}] [{reason_tag}] 正在萃取：《{out_fname}》({f.stat().st_size / (1024 * 1024):.2f} MB)...")
        res = extract_single_note(
            f,
            normalized_filename=out_fname,
            subject_override=subj,
            author=author,
            max_pages=max_pages,
            force_ocr=force_refresh,
            enable_ocr=not ocr_circuit_open,
        )
        text = res["extracted_text"]

        if text and len(text.strip()) > 50:
            if res["has_ocr"]:
                ocr_count += 1
                consecutive_ocr_failures = 0
                print(f"  [✓] 手寫多模態 OCR 成功！取得 {len(text):,} 字。")
            else:
                digital_count += 1
                print(f"  [✓] 數位文字層抽取成功！取得 {len(text):,} 字。")
            if prev is not None:
                updated_count += 1

            try:
                _safe_mkdir(CACHE_DIR)
                cache_file.write_text(text, encoding="utf-8")
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)

            save_note_to_db(res)
            cloud_cache_dict[out_fname] = {
                "subject": subj,
                "text": text,
                "size_mb": res["size_mb"],
                "logical_key": lkey,
                "sha256": res["source_sha256"],
            }
        else:
            if not ocr_circuit_open and f.suffix.lower() in (".pdf", ".png", ".jpg", ".jpeg", ".webp"):
                consecutive_ocr_failures += 1
                if consecutive_ocr_failures >= 2:
                    ocr_circuit_open = True
                    print("  [!] Gemini OCR 連續失敗 2 次（API 模型不可用或無網路），本批次後續自動僅抽取數位文字層與刷新雙路徑快取。")
            print(f"  [!] 未能取得實質文字內容: 《{out_fname}》")

        if max_ocr_items and ocr_count >= max_ocr_items:
            print(f"[*] 已達到指定 OCR 上限 ({max_ocr_items} 份)，暫停後續多模態辨識。")
            early_stopped = True
            break

    cache_to_export = cloud_cache_dict
    if early_stopped:
        merged_cache: Dict[str, Any] = {}
        for cp in CLOUD_CACHE_PATHS:
            if cp.exists():
                try:
                    loaded = json.loads(cp.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict) and loaded:
                        merged_cache = loaded
                        break
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)
        merged_cache.update(cloud_cache_dict)
        cache_to_export = merged_cache
        print(f"[*] 提前中止模式：已保留既有快取並合併本次異動，共 {len(cache_to_export):,} 筆。")

    written_mirrors = export_cloud_cache_mirrors(cache_to_export)
    for mp in written_mirrors:
        print(f"✅ 雲端快取已鏡像同步：{mp} ({mp.stat().st_size / (1024 * 1024):.2f} MB)")

    try:
        sync_all_drive_notes_to_samsung_notes()
        print("✅ 雙路徑 drive_notes_manifest.json 已同步更新。")
    except Exception as exc:
        print(f"[!] 更新 Manifest 警示: {exc}")

    summary = {
        "total_latest": len(latest_notes),
        "superseded_old": len(superseded_notes),
        "skipped_unchanged": skipped_count,
        "digital_extracted": digital_count,
        "ocr_extracted": ocr_count,
        "updated_existing": updated_count,
        "cached_total": len(cache_to_export),
        "early_stopped": early_stopped,
    }
    print("=" * 70)
    print("🎉 Samsung Notes 增量去重蒸餾作業完成！", json.dumps(summary, ensure_ascii=False))
    print("=" * 70)
    return summary


def search_user_notes(
    query: str,
    subject: str = "",
    limit: int = 5,
    db_path: Path = DB_PATH,
) -> List[Dict[str, Any]]:
    """自 user_notes_fts 全文檢索個人筆記（無 FTS 命中時降級 LIKE）。"""
    q_clean = re.sub(r"\s+", " ", str(query or "").strip())
    if not q_clean or not db_path.exists():
        return []
    safe_limit = max(1, int(limit or 5))
    uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "user_notes" not in tbls:
            return []
        rows = []
        if "user_notes_fts" in tbls:
            fts_terms = [f'"{tok}"' for tok in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,}", q_clean)[:6]]
            if fts_terms:
                fts_q = " OR ".join(fts_terms)
                try:
                    sql = (
                        "SELECT note_id, filename, subject, extracted_text, summary, source_path "
                        "FROM user_notes WHERE note_id IN (SELECT note_id FROM user_notes_fts WHERE user_notes_fts MATCH ?)"
                    )
                    params: List[Any] = [fts_q]
                    if subject:
                        sql += " AND subject LIKE ?"
                        params.append(f"%{subject}%")
                    sql += " LIMIT ?"
                    params.append(safe_limit)
                    rows = conn.execute(sql, params).fetchall()
                except Exception:
                    rows = []
        if not rows:
            like_p = f"%{q_clean[:30]}%"
            sql = "SELECT note_id, filename, subject, extracted_text, summary, source_path FROM user_notes WHERE (filename LIKE ? OR extracted_text LIKE ?)"
            params = [like_p, like_p]
            if subject:
                sql += " AND subject LIKE ?"
                params.append(f"%{subject}%")
            sql += " LIMIT ?"
            params.append(safe_limit)
            rows = conn.execute(sql, params).fetchall()
        return [
            {
                "note_id": r["note_id"],
                "filename": r["filename"] or "",
                "subject": r["subject"] or "",
                "excerpt": (r["extracted_text"] or "")[:500],
                "summary": r["summary"] or "",
                "source_path": r["source_path"] or "",
            }
            for r in rows
        ]
    except Exception:
        return []
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="Samsung Notes 增量去重 OCR 萃取與資料庫固化管線 v3.0")
    parser.add_argument("--max-ocr", type=int, default=None, help="最多執行的多模態 OCR 筆記數量（預設不限）")
    parser.add_argument("--max-pages", type=int, default=0, help="每個 PDF 最多解析頁數（預設 0 表示全頁數）")
    parser.add_argument("--incremental", action="store_true", default=True, help="增量模式：僅處理新增、新版或 SHA-256 變動之筆記（預設開啟）")
    parser.add_argument("--force-refresh", action="store_true", help="強制重新抽取/OCR 全部筆記")
    parser.add_argument("--export-sft-chat", action="store_true", help="同步匯出 Gemini Fine-Tuning Chat JSONL")
    args = parser.parse_args()

    run_batch_distillation(
        max_ocr_items=args.max_ocr,
        force_refresh=args.force_refresh,
        max_pages=args.max_pages,
        incremental=args.incremental,
    )
    if args.export_sft_chat:
        res = export_gemini_sft_chat_jsonl()
        print("🚀 Gemini SFT Chat JSONL 匯出結果:", res)


if __name__ == "__main__":
    main()
