"""考前爭點本收藏與匯出模組 (SQLite user_bookmarks + Session Fallback)。"""
import io
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

import streamlit as st
from config import DATA_DIR
import logging
logger = logging.getLogger(__name__)


def _db_path() -> Path:
    """書籤獨立存於可寫之 user_bookmarks.db，避免污染唯讀權威母庫或核心子庫。"""
    try:
        base = Path(DATA_DIR)
        base.mkdir(parents=True, exist_ok=True)
        return base / "user_bookmarks.db"
    except Exception:
        base = Path(tempfile.gettempdir())
        return base / "user_bookmarks.db"



def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_bookmarks (
            id TEXT PRIMARY KEY,
            category TEXT,
            title TEXT,
            content TEXT,
            created_at INTEGER
        )
        """
    )


def add_bookmark(item_id: str, category: str, title: str, content: str, is_dev: bool = False) -> None:
    """新增收藏至考前爭點本（開發者落盤 SQLite，訪客存於 session_state）。"""
    bms = st.session_state.setdefault("user_bookmarks", {})
    bms[item_id] = {
        "id": item_id,
        "category": category,
        "title": title,
        "content": content[:2000],
        "created_at": int(time.time()),
    }
    if is_dev:
        dbp = _db_path()
        try:
            dbp.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(dbp), timeout=15.0)
            try:
                _ensure_table(conn)
                conn.execute(
                    "INSERT OR REPLACE INTO user_bookmarks (id, category, title, content, created_at) VALUES (?, ?, ?, ?, ?)",
                    (item_id, category, title, content[:2000], int(time.time())),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)


def get_bookmarks(is_dev: bool = False) -> List[Dict[str, Any]]:
    """讀取已收藏之考前爭點本清單。"""
    merged: Dict[str, Dict[str, Any]] = dict(st.session_state.get("user_bookmarks", {}))
    if is_dev:
        dbp = _db_path()
        if dbp.exists():
            try:
                uri = f"{dbp.resolve().as_uri()}?mode=ro"
                conn = sqlite3.connect(uri, uri=True, timeout=15.0)
                conn.row_factory = sqlite3.Row
                try:
                    has_tbl = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_bookmarks'"
                    ).fetchone()
                    if has_tbl:
                        for r in conn.execute(
                            "SELECT id, category, title, content, created_at FROM user_bookmarks ORDER BY created_at DESC"
                        ).fetchall():
                            merged.setdefault(r["id"], dict(r))
                finally:
                    conn.close()
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)
    return sorted(merged.values(), key=lambda x: x.get("created_at", 0), reverse=True)


def remove_bookmark(item_id: str, is_dev: bool = False) -> None:
    """刪除單筆考前爭點本收藏。"""
    bms = st.session_state.get("user_bookmarks", {})
    if isinstance(bms, dict):
        bms.pop(item_id, None)
    if is_dev:
        dbp = _db_path()
        if dbp.exists():
            try:
                conn = sqlite3.connect(str(dbp), timeout=15.0)
                try:
                    _ensure_table(conn)
                    conn.execute("DELETE FROM user_bookmarks WHERE id = ?", (item_id,))
                    conn.commit()
                finally:
                    conn.close()
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)


def clear_bookmarks(is_dev: bool = False) -> None:
    """清空所有考前爭點本收藏。"""
    st.session_state["user_bookmarks"] = {}
    if is_dev:
        dbp = _db_path()
        if dbp.exists():
            try:
                conn = sqlite3.connect(str(dbp), timeout=15.0)
                try:
                    _ensure_table(conn)
                    conn.execute("DELETE FROM user_bookmarks")
                    conn.commit()
                finally:
                    conn.close()
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)


def export_bookmarks_markdown(items: List[Dict[str, Any]]) -> str:
    """匯出 Markdown 考前總複習講義。"""
    lines = ["# 我的考前爭點本\n"]
    for i, it in enumerate(items, 1):
        cat = it.get("category") or it.get("source_type") or "爭點"
        lines.append(f"## {i}. [{cat}] {it.get('title', '')}\n")
        lines.append(f"{it.get('content', '')}\n\n---\n")
    return "\n".join(lines)


def export_bookmarks_docx(items: List[Dict[str, Any]]) -> bytes:
    """匯出 Word (.docx) 考前總複習講義。"""
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    try:
        from document_exporter import _add_markdown_runs
    except Exception:
        _add_markdown_runs = None

    doc = Document()
    normal_style = doc.styles["Normal"]
    normal_style.font.name = "微軟正黑體"
    rpr = normal_style._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), "微軟正黑體")

    doc.add_heading("我的考前爭點本", level=1)
    for i, it in enumerate(items, 1):
        cat = it.get("category") or it.get("source_type") or "爭點"
        doc.add_heading(f"{i}. [{cat}] {it.get('title', '')}", level=2)
        p = doc.add_paragraph()
        content = str(it.get("content", ""))
        if _add_markdown_runs is not None:
            _add_markdown_runs(p, content)
        else:
            p.add_run(content.replace("**", ""))
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def export_bookmarks_anki(items: List[Dict[str, Any]], deck_name: str = "司律考前爭點本") -> bytes:
    """將考前爭點本一鍵匯出為標準 Anki (.apkg) 閃卡牌組。"""
    from views.anki_exporter import build_anki_apkg

    cards = []
    for it in (items or []):
        cat = str(it.get("category") or it.get("source_type") or "爭點").strip()
        title = str(it.get("title") or "").strip()
        content = str(it.get("content") or "").strip()
        cards.append({
            "front": f"[{cat}] {title}",
            "back": content,
            "tags": [cat, "考前爭點本"],
        })
    return build_anki_apkg(cards, deck_name=deck_name)
