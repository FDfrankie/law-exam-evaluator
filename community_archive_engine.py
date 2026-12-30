"""
社群考生共享題庫、講義與筆記實時典藏引擎 (Community Archive Engine)
實作功能：
1. 使用者上傳之所有題目（試卷/真題/手寫題），自動新建獨立檔案收藏至社群題庫，並實時連動至 App。
2. 使用者上傳之所有講義與筆記（手寫/PDF/Word），自動新建獨立檔案收藏至社群筆記庫，並實時注入六法條文註記與筆記大庫。
3. 支援跨考科分類檢索、即時匯入作答、一鍵命題與二試評分聯動。
"""
import logging
import os
import sys
import json
import shutil
import threading
import time
import uuid
import re
from pathlib import Path
from typing import Dict, Any, List, Optional
from datetime import datetime

from config import DATA_DIR, GOOGLE_DRIVE_DATA_DIR

ARCHIVE_BASE_DIR = Path(DATA_DIR) / "community_archives"
QUESTIONS_DIR = ARCHIVE_BASE_DIR / "questions"
NOTES_DIR = ARCHIVE_BASE_DIR / "notes"

QUESTIONS_CATALOG_FILE = ARCHIVE_BASE_DIR / "community_questions_catalog.json"
NOTES_CATALOG_FILE = ARCHIVE_BASE_DIR / "community_notes_catalog.json"
_ARCHIVE_LOCK = threading.RLock()


def _safe_mkdir(path: Path) -> None:
    try:
        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, OSError):
        pass


def _atomic_write_json(path: Path, data: Any) -> None:
    """Thread-safe atomic JSON write: RLock + same-dir .tmp + fsync + os.replace()."""
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    with _ARCHIVE_LOCK:
        _safe_mkdir(path.parent)
        tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.replace(str(tmp_path), str(path))
            except (PermissionError, OSError):
                shutil.copyfile(str(tmp_path), str(path))
        finally:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    """Thread-safe atomic binary write: RLock + same-dir .tmp + fsync + os.replace()."""
    with _ARCHIVE_LOCK:
        _safe_mkdir(path.parent)
        tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            with open(tmp_path, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.replace(str(tmp_path), str(path))
            except (PermissionError, OSError):
                shutil.copyfile(str(tmp_path), str(path))
        finally:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass


def init_community_archives():
    """初始化社群典藏庫目錄與清單檔案"""
    with _ARCHIVE_LOCK:
        _safe_mkdir(QUESTIONS_DIR)
        _safe_mkdir(NOTES_DIR)

        try:
            if not QUESTIONS_CATALOG_FILE.exists():
                _atomic_write_json(QUESTIONS_CATALOG_FILE, [])

            if not NOTES_CATALOG_FILE.exists():
                _atomic_write_json(NOTES_CATALOG_FILE, [])
        except OSError:
            pass

init_community_archives()

def load_community_questions() -> List[Dict[str, Any]]:
    """讀取所有社群考生上傳收藏之試題"""
    init_community_archives()
    try:
        if QUESTIONS_CATALOG_FILE.exists():
            with open(QUESTIONS_CATALOG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        return []
    return []

def load_community_notes() -> List[Dict[str, Any]]:
    """讀取所有社群考生上傳收藏之講義筆記"""
    init_community_archives()
    try:
        if NOTES_CATALOG_FILE.exists():
            with open(NOTES_CATALOG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        return []
    return []

def archive_uploaded_question(
    title: str,
    content: str,
    subject: str = "跨領域綜合",
    rubric: str = "",
    uploader: str = "考生共享",
    source: str = "使用者上傳"
) -> Dict[str, Any]:
    """
    實時新建檔案收藏使用者上傳的試題，並即時納入社群題庫供後人使用。
    """
    init_community_archives()
    if not content or len(content.strip()) < 5:
        return {}

    now = datetime.now()
    timestamp_str = now.strftime("%Y%m%d_%H%M%S")
    q_id = f"q_{uuid.uuid4().hex[:8]}_{timestamp_str}"

    clean_title = title.strip() if title else ""
    if not clean_title or clean_title == "未命名題目":
        first_line = content.strip().splitlines()[0]
        clean_title = first_line[:30] + ("..." if len(first_line) > 30 else "")

    q_file_path = QUESTIONS_DIR / f"{q_id}.json"
    record = {
        "question_id": q_id,
        "title": clean_title,
        "content": content.strip(),
        "subject": subject or "跨領域綜合",
        "rubric": rubric.strip() if rubric else "",
        "uploader": uploader,
        "source": source,
        "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "uploaded_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "word_count": len(content.strip()),
        "path": str(q_file_path),
        "file_path": str(q_file_path)
    }

    # 在鎖內先檢查是否已有完全相同內容，避免重複上傳留下孤兒 JSON 檔
    with _ARCHIVE_LOCK:
        catalog = load_community_questions()
        existing = next((c for c in catalog if c.get("content") == record["content"]), None)
        if existing is not None:
            return existing
        try:
            _atomic_write_json(q_file_path, record)
        except Exception as e:
            print(f"Failed to write single question file: {e}")
        catalog.insert(0, record)
        try:
            _atomic_write_json(QUESTIONS_CATALOG_FILE, catalog)
        except Exception as e:
            print(f"Failed to update questions catalog: {e}")

    return record

def archive_uploaded_note(
    file_bytes: bytes,
    filename: str,
    subject: str = "民法",
    summary: str = "",
    uploader: str = "社群考生"
) -> Dict[str, Any]:
    """
    實時新建檔案收藏使用者上傳的講義筆記，並即時注入六法標註與全民共享大庫。
    """
    init_community_archives()
    if not file_bytes:
        return {}

    now = datetime.now()
    timestamp_str = now.strftime("%Y%m%d_%H%M%S")
    note_id = f"n_{uuid.uuid4().hex[:8]}_{timestamp_str}"

    _ALLOWED_NOTE_EXTS = {".pdf", ".docx", ".doc", ".txt", ".md", ".png", ".jpg", ".jpeg", ".webp", ".bmp"}
    raw_name = Path(str(filename or "note.pdf")).name
    orig_ext = Path(raw_name).suffix.lower()
    if not orig_ext:
        orig_ext = ".pdf"
    if orig_ext not in _ALLOWED_NOTE_EXTS:
        return {}
    stem_name = Path(raw_name).stem
    safe_subject = re.sub(r'[\\/*?:"<>|.\s]+', '_', str(subject or "法學筆記")).strip('_') or "法學筆記"
    safe_stem = re.sub(r'[\\/*?:"<>|.]+', '_', stem_name).strip('_ ') or "note"
    archive_filename = f"{safe_subject}_{safe_stem}_{timestamp_str}{orig_ext}"

    target_path = NOTES_DIR / archive_filename
    try:
        if not target_path.resolve().is_relative_to(NOTES_DIR.resolve()):
            return {}
    except OSError:
        return {}

    # 1. 保存獨立二進位筆記檔案（原子寫入）
    try:
        _atomic_write_bytes(target_path, file_bytes)
    except Exception as e:
        print(f"Failed to save archived note file: {e}")
        return {}

    size_kb = round(len(file_bytes) / 1024, 1)

    record = {
        "note_id": note_id,
        "filename": archive_filename,
        "original_name": filename,
        "subject": subject,
        "size_kb": size_kb,
        "summary": summary,
        "uploader": uploader,
        "path": str(target_path),
        "file_path": str(target_path),
        "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "uploaded_at": now.strftime("%Y-%m-%d %H:%M:%S")
    }

    # 2. 追加至社群筆記總表（RLock + 原子寫入）
    with _ARCHIVE_LOCK:
        notes_catalog = load_community_notes()
        notes_catalog.insert(0, record)
        try:
            _atomic_write_json(NOTES_CATALOG_FILE, notes_catalog)
        except Exception as e:
            print(f"Failed to update community notes catalog: {e}")

        # 3. 實時注入六法標註 metadata (RLock + 原子寫入)
        meta_path = Path(DATA_DIR) / "national_laws" / "six_codes_annotated_metadata.json"
        if meta_path.exists():
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)

                nc = meta.get("notes_catalog", {})
                if subject not in nc:
                    nc[subject] = []

                nc[subject].insert(0, {
                    "filename": archive_filename,
                    "size_kb": size_kb,
                    "path": str(target_path),
                    "is_community_upload": True
                })
                meta["notes_catalog"] = nc

                _atomic_write_json(meta_path, meta)
            except Exception as e:
                print(f"Failed to inject into six codes metadata: {e}")

    # 4. 清除六法與雲端筆記快取，確保即時反映新歸檔筆記
    try:
        from six_codes_engine import clear_six_codes_cache
        clear_six_codes_cache()
    except Exception as _exc:
        logging.getLogger(__name__).debug("suppressed: %s", _exc)
    try:
        iun_mod = sys.modules.get("ingest_user_notes_to_sft")
        if iun_mod is not None:
            iun_mod._DRIVE_NOTES_CACHE = None
            iun_mod._DRIVE_NOTES_CACHE_TIME = 0
    except Exception as _exc:
        logging.getLogger(__name__).debug("suppressed: %s", _exc)

    return record

def search_community_questions(
    subject_or_kw: str = "全部科目",
    kw_or_subject: str = "",
    subject: Optional[str] = None,
    keyword: Optional[str] = None
) -> List[Dict[str, Any]]:
    """
    篩選檢索社群題目，全方位相容 search_community_questions(cq_kw) 與 (subject, keyword) 調用方式
    """
    common_subjects = {"民法", "民事訴訟法", "刑法", "刑事訴訟法", "行政法", "憲法", "公司法", "證券交易法", "保險法", "智慧財產權法", "勞動與社會法", "勞動法", "公法", "商事法", "全部科目", "跨領域綜合"}
    if subject is None:
        if subject_or_kw in common_subjects:
            subject = subject_or_kw
            keyword = kw_or_subject if keyword is None else keyword
        else:
            if not kw_or_subject and keyword is None:
                keyword = subject_or_kw
                subject = "全部科目"
            else:
                subject = subject_or_kw
                keyword = kw_or_subject if keyword is None else keyword
    if keyword is None:
        keyword = kw_or_subject

    questions = load_community_questions()
    results = []
    for q in questions:
        if subject and subject not in ["全部科目", "跨領域綜合"]:
            if q.get("subject") != subject and subject not in q.get("subject", ""):
                continue
        if keyword:
            kw = keyword.strip().lower()
            if kw and (kw not in str(q.get("title", "")).lower() and kw not in str(q.get("content", "")).lower() and kw not in str(q.get("subject", "")).lower()):
                continue
        results.append(q)
    return results

def search_community_notes(
    subject_or_kw: str = "全部科目",
    kw_or_subject: str = "",
    subject: Optional[str] = None,
    keyword: Optional[str] = None
) -> List[Dict[str, Any]]:
    """篩選檢索社群筆記，全方位相容 (keyword) 與 (subject, keyword) 調用方式"""
    common_subjects = {"民法", "民事訴訟法", "刑法", "刑事訴訟法", "行政法", "憲法", "公司法", "證券交易法", "保險法", "智慧財產權法", "勞動與社會法", "勞動法", "公法", "商事法", "全部科目"}
    if subject is None:
        if subject_or_kw in common_subjects:
            subject = subject_or_kw
            keyword = kw_or_subject if keyword is None else keyword
        else:
            if not kw_or_subject and keyword is None:
                keyword = subject_or_kw
                subject = "全部科目"
            else:
                subject = subject_or_kw
                keyword = kw_or_subject if keyword is None else keyword
    if keyword is None:
        keyword = kw_or_subject

    notes = load_community_notes()
    results = []
    for n in notes:
        if subject and subject != "全部科目":
            if n.get("subject") != subject and subject not in n.get("subject", ""):
                continue
        if keyword:
            kw = keyword.strip().lower()
            if kw and (kw not in str(n.get("filename", "")).lower() and kw not in str(n.get("original_name", "")).lower() and kw not in str(n.get("summary", "")).lower()):
                continue
        results.append(n)
    return results
