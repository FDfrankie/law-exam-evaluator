# -*- coding: utf-8 -*-
"""
code/textbook_generator.py
體系導引式法學教科書自學引擎 (Structured Syllabus-Driven Legal Textbook Engine)

核心特色：
1. 法學體系課表導引：讀取 data/curriculum_syllabus.json，循序漸進引導學習者深入法學殿堂。
2. 上下文自動聯動：自動結合 six_codes_engine（法定條文與立法意旨）及 judicial_authority.db（判例要旨與權威見解）。
3. 權威教科書質感撰寫：
   - 【本講學習導引】
   - 【第一節：基礎法理與規範機能】
   - 【第二節：構成要件逐層拆解】
   - 【第三節：實務與學說爭議深研（甲說、乙說、折衷說對決與判例字號）】
   - 【第四節：經典國考實戰演習（IRAC 完整開標擬答）】
"""

import os
import sys
import json
import sqlite3
import re
import logging
import shutil
import tempfile
import threading
from pathlib import Path
from typing import List, Dict, Any, Optional, Callable, Set
from datetime import datetime

logger = logging.getLogger(__name__)

# 終端編碼防護
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception as _exc:
        logger.debug("suppressed: %s", _exc)

# 專案路徑設定
CURRENT_FILE = Path(__file__).resolve()
CODE_DIR = CURRENT_FILE.parent
PROJECT_ROOT = CODE_DIR.parent

try:
    from config import DATA_DIR, DEFAULT_GEMINI_MODEL
except Exception:
    DATA_DIR = PROJECT_ROOT / "data"
    DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"

from llm_client import generate_content, LlmCallError

# 引入六法引擎
try:
    from six_codes_engine import (
        search_articles,
        get_article_legislative_details,
        format_legal_article_text,
        parse_article_query
    )
except Exception:
    def search_articles(*args, **kwargs): return []
    def get_article_legislative_details(*args, **kwargs): return {}
    def format_legal_article_text(t): return t or ""
    def parse_article_query(kw, known_laws=None): return ("", None, False, kw, False)


# ==============================================================================
# 1. 課表讀取與快取 API
# ==============================================================================
_CACHED_SYLLABUS: Optional[Dict[str, Any]] = None

def _load_syllabus_data() -> Dict[str, Any]:
    """延遲加載課表 JSON 資料庫，具備多重後備路徑機制"""
    global _CACHED_SYLLABUS
    if _CACHED_SYLLABUS is not None:
        return _CACHED_SYLLABUS

    candidates = [
        Path(DATA_DIR) / "curriculum_syllabus.json",
        CODE_DIR / "data" / "curriculum_syllabus.json",
        PROJECT_ROOT / "curriculum_syllabus.json",
    ]

    for p in candidates:
        if p.exists():
            try:
                with open(p, "r", encoding="utf-8") as f:
                    _CACHED_SYLLABUS = json.load(f)
                    return _CACHED_SYLLABUS
            except Exception as e:
                print(f"[TextbookEngine] 讀取課表 {p} 失敗: {e}")

    _CACHED_SYLLABUS = {}
    return _CACHED_SYLLABUS


def get_available_subjects() -> List[str]:
    """回傳所有已收錄體系大綱的學習科目（例如：民法、刑法、智慧財產權法）"""
    data = _load_syllabus_data()
    return list(data.keys()) if data else ["民法", "刑法", "智慧財產權法"]


def get_subject_syllabus(subject: str) -> Dict[str, List[dict]]:
    """回傳指定科目的所有體系編章與講次清單"""
    data = _load_syllabus_data()
    if subject in data and isinstance(data[subject], dict):
        return data[subject]
    
    # 模糊比對
    for s_name, ch_map in data.items():
        if subject in s_name or s_name in subject:
            return ch_map
    return {}


def get_all_topics_for_subject(subject: str) -> List[dict]:
    """回傳某科目的所有專題講次扁平清單（方便統計學習進度）"""
    syll = get_subject_syllabus(subject)
    all_topics = []
    for ch_name, topics in syll.items():
        if isinstance(topics, list):
            for t in topics:
                t_copy = dict(t)
                t_copy["chapter"] = ch_name
                all_topics.append(t_copy)
    return all_topics


def get_topic_by_id(subject: str, topic_id: str) -> Optional[dict]:
    """根據 topic_id 搜尋專題講次"""
    for t in get_all_topics_for_subject(subject):
        if t.get("id") == topic_id:
            return t
    return None


# ==============================================================================

# ==============================================================================
# 1.5 講義全域固化快取庫 (Global Materialized Textbook Cache - 0 Token 加載)
# ==============================================================================
def _find_textbook_db_path(for_write: bool = False) -> Path:
    """搜尋或建立獨立的教科書固化快取資料庫路徑（絕不使用或寫入 judicial_authority.db）"""
    candidates = [
        Path(DATA_DIR) / "textbook_cache.db",
        CODE_DIR / "data" / "textbook_cache.db",
        Path(tempfile.gettempdir()) / "textbook_cache.db",
    ]
    if not for_write:
        for p in candidates:
            if p.exists() and p.is_file():
                return p
        return candidates[0]

    for target in candidates:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and not os.access(target, os.W_OK):
                continue
            if not target.exists() and not os.access(target.parent, os.W_OK):
                continue
            return target
        except OSError:
            continue
    return candidates[-1]


def _open_ro_sqlite(db_path: Path, timeout: float = 3.0) -> sqlite3.Connection:
    """以唯讀模式開啟既有 SQLite 資料庫，防止在讀取路徑誤建表或鎖庫"""
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=timeout)


_TEXTBOOK_JSON_LOCK = threading.RLock()


def _safe_mkdir(path: Path) -> None:
    """Safely create directory, guarding against DriveFS FileExistsError/OSError."""
    try:
        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, OSError):
        pass


def _atomic_write_json(path: Path, data: Any) -> None:
    """Thread-safe atomic JSON write: RLock + same-dir .tmp + fsync + os.replace()."""
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    with _TEXTBOOK_JSON_LOCK:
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


def _get_json_cache_path(for_write: bool = False) -> Path:
    """回傳兼顧雲端與唯讀環境的持久化 JSON 快取路徑"""
    candidates = [
        Path(DATA_DIR) / "textbook_cache.json",
        CODE_DIR / "data" / "textbook_cache.json",
        Path(tempfile.gettempdir()) / "textbook_cache.json",
    ]
    if not for_write:
        for p in candidates:
            if p.exists():
                return p
        return candidates[0]
    for target in candidates:
        try:
            _safe_mkdir(target.parent)
            if target.exists() and not os.access(target, os.W_OK):
                continue
            if not target.exists() and not os.access(target.parent, os.W_OK):
                continue
            return target
        except OSError:
            continue
    return candidates[-1]


def init_textbook_db(conn: sqlite3.Connection):
    """建立 textbook_chapters 固化表（僅供寫入端呼叫）"""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS textbook_chapters (
            chapter_id TEXT PRIMARY KEY,
            subject TEXT,
            unit_title TEXT,
            topic_title TEXT,
            content_md TEXT,
            generated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            token_cost INTEGER DEFAULT 0
        );
    """)
    conn.commit()


def get_cached_chapter(chapter_id: str) -> Optional[Dict[str, Any]]:
    """
    查詢是否存在已固化的教科書內文（唯讀查詢 SQLite，次之查詢 JSON 快取）
    達成「一人生成，全員受惠；秒讀零消耗」
    """
    if not chapter_id:
        return None

    # 1. 優先以 ?mode=ro 查獨立 textbook_cache.db（絕不在讀取路徑執行 DDL）
    db_path = _find_textbook_db_path(for_write=False)
    if db_path and db_path.exists():
        conn = None
        try:
            conn = _open_ro_sqlite(db_path, timeout=3.0)
            cur = conn.cursor()
            cur.execute("""
                SELECT chapter_id, subject, unit_title, topic_title, content_md, generated_at, token_cost
                FROM textbook_chapters
                WHERE chapter_id = ?
            """, (chapter_id,))
            row = cur.fetchone()
            if row and row[4]:
                return {
                    "chapter_id": row[0],
                    "subject": row[1],
                    "unit_title": row[2],
                    "topic_title": row[3],
                    "content_md": row[4],
                    "generated_at": str(row[5] or ""),
                    "token_cost": row[6] or 0
                }
        except sqlite3.OperationalError as e_op:
            if "no such table" not in str(e_op).lower():
                logger.warning("[TextbookCache] SQLite 唯讀查詢失敗: %s", e_op)
        except Exception as e_db:
            logger.warning("[TextbookCache] SQLite 讀取失敗: %s", e_db)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)

    # 2. 次之查詢 JSON 快取（支援跨平台）
    json_path = _get_json_cache_path(for_write=False)
    if json_path.exists():
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and chapter_id in data:
                return data[chapter_id]
        except Exception as e_json:
            logger.warning("[TextbookCache] JSON 讀取失敗: %s", e_json)

    return None


def save_chapter_cache(
    chapter_id: str,
    subject: str,
    unit_title: str,
    topic_title: str,
    content_md: str,
    token_cost: int = 0
):
    """固化存入獨立 SQLite 快取資料庫與持久化 JSON 檔案（一人生成，全員受惠）"""
    if not chapter_id or not content_md:
        return

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 1. 寫入獨立 textbook_cache.db
    db_path = _find_textbook_db_path(for_write=True)
    conn = None
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=5.0)
        init_textbook_db(conn)
        conn.execute("""
            INSERT OR REPLACE INTO textbook_chapters 
            (chapter_id, subject, unit_title, topic_title, content_md, generated_at, token_cost)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (chapter_id, subject, unit_title, topic_title, content_md, now_str, token_cost))
        conn.commit()
    except Exception as e_db:
        logger.warning("[TextbookCache] SQLite 寫入失敗 %s: %s", db_path, e_db)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)

    # 2. 同步寫入 JSON 快取（RLock + 同目錄 .tmp + fsync + os.replace 原子寫入）
    json_paths = [
        _get_json_cache_path(for_write=True),
        CODE_DIR / "data" / "textbook_cache.json",
        Path(DATA_DIR) / "textbook_cache.json",
    ]
    seen = set()
    with _TEXTBOOK_JSON_LOCK:
        for jp in json_paths:
            if str(jp) in seen:
                continue
            seen.add(str(jp))
            try:
                data = {}
                if jp.exists():
                    try:
                        with open(jp, "r", encoding="utf-8") as f:
                            loaded = json.load(f)
                            if isinstance(loaded, dict):
                                data = loaded
                    except Exception:
                        data = {}
                data[chapter_id] = {
                    "chapter_id": chapter_id,
                    "subject": subject,
                    "unit_title": unit_title,
                    "topic_title": topic_title,
                    "content_md": content_md,
                    "generated_at": now_str,
                    "token_cost": token_cost
                }
                _atomic_write_json(jp, data)
            except Exception as e_json:
                logger.warning("[TextbookCache] JSON 寫入失敗 %s: %s", jp, e_json)


def is_chapter_cached(chapter_id: str) -> bool:
    """判斷該講次是否已固化於資料庫中"""
    return get_cached_chapter(chapter_id) is not None


def get_all_cached_chapter_ids() -> Set[str]:
    """極速獲取所有已固化章節 ID 清單，供前端即時標記 🟢 或 ⚪"""
    cached_ids = set()

    # 1. 唯讀查獨立 textbook_cache.db（不執行 DDL）
    db_path = _find_textbook_db_path(for_write=False)
    if db_path and db_path.exists():
        conn = None
        try:
            conn = _open_ro_sqlite(db_path, timeout=2.0)
            cur = conn.cursor()
            cur.execute("SELECT chapter_id FROM textbook_chapters")
            for row in cur.fetchall():
                if row[0]:
                    cached_ids.add(row[0])
        except sqlite3.OperationalError as e_op:
            if "no such table" not in str(e_op).lower():
                logger.warning("[TextbookCache] 列出已快取章節 ID 失敗: %s", e_op)
        except Exception as exc:
            logger.warning("[TextbookCache] 讀取快取清單失敗: %s", exc)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception as _exc:
                    logger.debug("suppressed: %s", _exc)

    # 2. 查 JSON
    json_path = _get_json_cache_path(for_write=False)
    if json_path.exists():
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cached_ids.update(data.keys())
        except Exception as exc:
            logger.warning("[TextbookCache] JSON 清單讀取失敗: %s", exc)

    return cached_ids


# 2. 上下文自動聯動：條文全文、立法意旨與權威判例高速檢索
# ==============================================================================
def _find_authority_db_path() -> Optional[Path]:
    """搜尋 judicial_authority.db 實體路徑"""
    candidates = [
        Path(DATA_DIR) / "judicial_authority.db",
        PROJECT_ROOT / "judicial_authority.db",
        CODE_DIR / "judicial_authority.db",
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def fetch_topic_context(topic: dict, max_articles: int = 6, max_precedents: int = 5) -> Dict[str, Any]:
    """
    依據專題之 articles 清單，全自動高速撈取：
    1. 條文法定全文與規範內容（six_codes_engine / national_laws）
    2. 立法沿革與立法意旨（get_article_legislative_details）
    3. 命中該條號之最高法院經典判例要旨與重大裁判（judicial_authority.db）
    """
    raw_articles = topic.get("articles", [])
    articles_data = []
    precedents_data = []

    # 1. 檢索法條與立法意旨
    for art_str in raw_articles[:max_articles]:
        clean_art = art_str.strip()
        # 拆解法名與條號，如 "民法第184條" -> law="民法", no="184"
        parsed_art = parse_article_query(clean_art)
        detected_law = parsed_art[0] if len(parsed_art) >= 1 else ""
        target_no = parsed_art[1] if len(parsed_art) >= 2 else None
        if not detected_law:
            if "民法" in clean_art: detected_law = "民法"
            elif "刑法" in clean_art: detected_law = "刑法"
            elif "專利" in clean_art: detected_law = "專利法"
            elif "商標" in clean_art: detected_law = "商標法"
            elif "著作" in clean_art: detected_law = "著作權法"
            elif "土地法" in clean_art: detected_law = "土地法"
            elif "藥事法" in clean_art: detected_law = "藥事法"
        
        m_num = re.search(r'第?\s*(\d+(?:之\d+|-\d+)?)條?', clean_art)
        raw_num = m_num.group(1) if m_num else target_no or ""
        pure_num = re.sub(r'[^\d\-之]', '', str(raw_num)).replace("之", "-")

        matched_title = f"{detected_law} 第 {pure_num} 條" if (detected_law and pure_num) else clean_art
        matched_content = ""

        if pure_num:
            search_res = search_articles(f"第{pure_num}條", selected_law=detected_law)
            if search_res:
                matched_content = search_res[0].get("content", "")
                law_n = search_res[0].get('law_name') or detected_law
                art_n = str(search_res[0].get('article_no') or pure_num).strip()
                if not art_n.startswith("第"):
                    art_n = f"第 {art_n} 條"
                elif not art_n.endswith("條"):
                    art_n = f"{art_n} 條"
                matched_title = f"{law_n} {art_n}"
        
        # 撈取立法意旨
        leg_details = {}
        if detected_law and pure_num:
            try:
                leg_details = get_article_legislative_details(detected_law, pure_num)
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)

        leg_text = ""
        if leg_details:
            leg_text = (
                leg_details.get("legislative_intent")
                or leg_details.get("summary_reasons")
                or leg_details.get("reason", "")
                or leg_details.get("history_text", "")
            )

        articles_data.append({
            "query": clean_art,
            "title": matched_title,
            "law_name": detected_law,
            "article_no": pure_num,
            "content": matched_content,
            "legislative_reason": leg_text[:500] if leg_text else ""
        })

    # 2. 高速檢索 authority_engine（消除 %民法%18% 跨條號污染，並自動支援雲端 judicial_exam_core.db）
    try:
        from authority_engine import get_engine as _get_auth_engine
        _auth_eng = _get_auth_engine()
        for art_item in articles_data:
            law_n = art_item.get("law_name", "")
            ano = art_item.get("article_no", "")
            if not ano:
                continue
            hits = _auth_eng.get_precedents_by_law(law_n, ano, limit=3) or []
            for h in hits:
                holding = h.get("holding") or h.get("summary") or ""
                if holding:
                    precedents_data.append({
                        "source": f"最高法院裁判 ({h.get('sys_type') or '實務見解'})",
                        "case_no": h.get("precedent_id") or h.get("case_number") or "",
                        "title": h.get("precedent_id") or h.get("case_number") or "",
                        "holding": holding[:350].strip(),
                    })
    except Exception as _exc:
        logger.debug("suppressed: %s", _exc)

    return {
        "topic": topic,
        "articles": articles_data,
        "precedents": precedents_data[:max_precedents]
    }


# ==============================================================================
# 3. 專題教科書撰寫 Prompt 與長文架構
# ==============================================================================
def build_textbook_prompt(subject: str, chapter: str, topic: dict, context_data: dict) -> str:
    """
    建構權威法學教科書深度的 Prompt，貫徹四節標準學術架構
    """
    title = topic.get("title", "")
    core_concepts = topic.get("core_concepts", [])
    articles = context_data.get("articles", [])
    precedents = context_data.get("precedents", [])

    # 格式化條文與立法意旨提示
    law_contexts = []
    for a in articles:
        c_txt = a.get("content", "").strip()
        leg_txt = a.get("legislative_reason", "").strip()
        law_str = f"📜 【{a.get('title')}】\n條文內容：{c_txt if c_txt else '（本條規範意旨詳見下述）'}"
        if leg_txt:
            law_str += f"\n立法意旨/理由：{leg_txt}"
        law_contexts.append(law_str)
    laws_block = "\n\n".join(law_contexts) if law_contexts else "（由模型調用內建六法典藏完整展開）"

    # 格式化判例要旨
    prec_contexts = []
    for p in precedents:
        prec_str = f"🏛️ 【{p.get('source')}】{p.get('case_no')}《{p.get('title')}》\n核心要旨：{p.get('holding')[:250]}..."
        prec_contexts.append(prec_str)
    precs_block = "\n\n".join(prec_contexts) if prec_contexts else "（由模型調用最高法院最新大法庭裁定與經典判例完整融入）"

    concepts_str = "、".join(core_concepts)

    prompt = f"""你是一位享譽法學界的頂尖法學講座教授與權威法學教科書作者（文筆風格兼具王澤鑑老師的嚴謹體系請求權基礎思維、林山田老師的犯罪論精密階層、以及最高法院大法庭的最新實務洞察）。
請針對下列法學體系特定講次，為司律二試與司法官高普考考生撰寫一章具備**權威專題教科書深度、結構嚴謹且兼具實戰性**的深度專題教材。

============================================================
【研讀科目】：{subject}
【所屬體系單元】：{chapter}
【本講主題】：{title}
【涵蓋核心概念】：{concepts_str}
============================================================

【系統即時聯動檢索之法條與立法意旨】：
{laws_block}

【系統即時命中之權威判例與重大見解庫】：
{precs_block}

============================================================
【寫作規範與章節體例要求】：
請拋棄走馬看花式的簡要概述，字數需具備足夠份量（約 2,500 ~ 4,000 字之紮實專論），並嚴格按照以下標準教科書體例進行排版與論述：

# 《{title}》

## 🧭【本講學習導引】
- 點明本講專題在《{subject}》整體體系地圖中的關鍵樞紐地位。
- 說明前置基礎概念（承前）與後續延伸爭點（啟後），建立清晰的體系座標。
- 列出本講必備三大核心思維工具。

## 📜【第一節：基礎法理與規範機能】
- 立法目的與規範價值：深入探討本專題相關條文背後的法政策、保護法益或利益衡量核心。
- 若有立法沿革或外國法繼受背景（德、日或英美法理），請精準點出其制度演進脈絡。
- 規範意旨：法律為何在此創設此一制度？解決了社會生活中的何種交易風險或秩序衝突？

## ⚖️【第二節：構成要件逐層拆解與審查階層】
- 以嚴密的體系圖或條列式拆解所有客觀要件與主觀要件。
- 舉證責任分配：依客觀舉證責任法則（如規範說/修正規範說），精確標示各要件應由何造當事人負擔舉證責任。
- 法律效果：要件該當後產生之物權效力、債權請求權或刑事處罰邊界。

## 🏛️【第三節：實務與學說爭議深研（核心交鋒陣地）】
針對本講最關鍵的核心爭議點（至少列出 2~3 個司律必考經典爭點），務必嚴格對決：
1. **問題緣起與爭鳴核心**：以實例問題引出法條文字之模糊或漏洞。
2. **實務見解（甲說）**：僅可引用上方【精選實務見解】或真實查證之最高法院判例、決議、大法庭裁定字號，嚴禁臆造任何未經查證之案號，詳述其判斷理由與心證。
3. **學說通說/有力說（乙說）**：引述國內權威學者（如王澤鑑、林山田、黃榮堅、謝在全、王敏銓等）之學理批判，點出實務見解之盲點。
4. **評析與自說（管見）**：提供司律二試閱卷委員最欣賞的折衷說或體系一貫性論證，教導考生如何在試卷上漂亮收尾。

## 🎯【第四節：經典國考實戰演習（IRAC 完整開標擬答）】
- 設計一道高度逼真、融合本講所有核心爭點之【司律二試全真綜合實例題】（含人名、金錢/行為事實背景）。
- 示範標準 IRAC（Issue 爭點 ➔ Rule 法條規範 ➔ Application 案例涵攝 ➔ Conclusion 結論）四段論法。
- 依正式國考答題規格完整開標（如：一、(一)、1.），展示高分上榜卷的邏輯穿透力與精確涵攝技巧。

============================================================
請以流暢、權威、清晰、高質感的 Markdown 格式輸出，重點字詞適當使用粗體標記，法條與判例字號請精確呈現！
"""
    return prompt


# ==============================================================================
# 4. 教科書生成核心執行器 (TextbookGenerator Class)
# ==============================================================================
class TextbookGenerator:
    """法學教科書自學引擎生成器"""

    def __init__(self, model_name: str = DEFAULT_GEMINI_MODEL):
        self.model_name = model_name

    def get_or_generate_chapter(
        self,
        subject: str,
        chapter: str,
        topic: dict,
        force_regenerate: bool = False,
        progress_callback: Optional[Callable[[str], None]] = None,
        include_user_notes: bool = True,
    ) -> Dict[str, Any]:
        """
        全域固化快取與零 Token 讀取中樞：
        1. 若非強制重新生成，優先檢查資料庫快取
        2. 若命中快取，0秒直接回傳固化內文（0 Token消耗）
        3. 查無快取或強制覆寫時，調用 Gemini API 生成，並自動固化寫入資料庫
        """
        topic_id = topic.get("id", "")
        if not force_regenerate and not include_user_notes and topic_id:
            cached = get_cached_chapter(topic_id)
            if cached and cached.get("content_md"):
                if progress_callback:
                    progress_callback("⚡ 已命中全域固化快取！正在極速載入（0 Token 消耗）...")
                return {
                    "success": True,
                    "subject": subject,
                    "chapter": chapter,
                    "topic": topic,
                    "markdown": cached["content_md"],
                    "cached": True,
                    "generated_at": cached.get("generated_at", ""),
                    "token_cost": cached.get("token_cost", 0)
                }

        # 查無快取或強制重新生成：調用 AI 生成
        res = self.generate_chapter(subject, chapter, topic, progress_callback=progress_callback, include_user_notes=include_user_notes)
        if res.get("success") and res.get("markdown") and topic_id and not include_user_notes:
            save_chapter_cache(
                chapter_id=topic_id,
                subject=subject,
                unit_title=chapter,
                topic_title=topic.get("title", ""),
                content_md=res["markdown"],
                token_cost=0
            )
            res["cached"] = False
        return res

    def generate_chapter(
        self,
        subject: str,
        chapter: str,
        topic: dict,
        progress_callback: Optional[Callable[[str], None]] = None,
        include_user_notes: bool = True,
    ) -> Dict[str, Any]:
        """
        執行專題教材生成全流程：
        1. 自動搜集條文全文與權威判例上下文
        2. 組裝權威專題 Prompt
        3. 調用 Gemini 模型長篇生成（動態讀取最新 API Key）
        """
        if progress_callback:
            progress_callback("正在聯動六法全書與司法權威大庫，撈取條文意旨與判例要旨...")

        context_data = fetch_topic_context(topic)
        if include_user_notes:
            try:
                _un_rows: List[Dict[str, Any]] = []
                try:
                    from engines.judgment_classifier import search_user_note_chunks_fts
                    for r in search_user_note_chunks_fts(f"{subject} {topic.get('title', '')}", subject_filter=subject, limit=4):
                        _un_rows.append({
                            "title": r.get("source_file", "個人筆記"),
                            "content": str(r.get("chunk_text") or ""),
                        })
                except Exception:
                    _un_rows = []
                if not _un_rows:
                    from distill_samsung_notes import search_user_notes
                    _un_rows = search_user_notes(f"{subject} {topic.get('title', '')}", subject=subject, limit=3) or []
                context_data["user_notes"] = _un_rows
            except Exception:
                context_data["user_notes"] = []
        try:
            from unified_legal_corpus import get_unified_corpus_engine
            _rag_hits = get_unified_corpus_engine().search_corpus(
                f"{subject} {topic.get('title', '')}".strip(),
                category="ALL",
                limit=3,
            ) or []
            context_data["dynamic_grounding"] = "\n".join(
                f"- [{h.get('category', '實務')}] {h.get('title', '')}: {str(h.get('holding', ''))[:240]}"
                for h in _rag_hits
                if isinstance(h, dict) and h.get("title")
            )
        except Exception:
            context_data["dynamic_grounding"] = ""

        if progress_callback:
            progress_callback("正在以頂尖法學講座風格構建深度專題教科書框架...")

        prompt = build_textbook_prompt(subject, chapter, topic, context_data)
        if context_data.get("dynamic_grounding"):
            prompt += f"\n\n【動態法學實務檢索補強】\n{str(context_data['dynamic_grounding'])[:1800]}\n"
        if include_user_notes and context_data.get("user_notes"):
            notes_txt = "\n".join(
                f"- {n.get('title', '')}: {str(n.get('content', '') or n.get('summary', ''))[:400]}"
                for n in context_data["user_notes"]
            )
            prompt += f"\n\n【使用者個人筆記（請融入重點解析）】\n{notes_txt}\n"

        if progress_callback:
            progress_callback(f"法學大模型 ({self.model_name}) 正在撰寫權威專題教科書長篇章節（約 3,000 字）...")

        content_markdown = self._call_ai(prompt)

        # 實體裁判案號防偽核驗與官方判旨超連結注入 (CaseCitationVerifier)
        if progress_callback:
            progress_callback("正在比對司法院實體裁判庫與權威判例先例，核驗教材引用字號...")

        try:
            from case_citation_verifier import get_case_verifier
            c_verifier = get_case_verifier()
            v_res = c_verifier.verify_and_decorate_response(
                content_markdown,
                context_topic=f"{subject} {chapter} {topic.get('title', '')}",
                auto_badge=True
            )
            if v_res.get("annotated_text"):
                content_markdown = v_res["annotated_text"]
            if v_res.get("audit_markdown"):
                content_markdown += "\n\n" + v_res["audit_markdown"]
        except Exception as exc:
            logger.warning("TextbookGenerator CaseCitationVerifier failed: %s", exc)

        return {
            "success": True,
            "subject": subject,
            "chapter": chapter,
            "topic": topic,
            "context": context_data,
            "markdown": content_markdown
        }

    def _call_ai(self, prompt: str) -> str:
        """透過統一 llm_client 呼叫 Gemini 生成長篇教科書內容"""
        try:
            return generate_content(
                prompt,
                primary_model=self.model_name,
                temperature=0.3,
                max_output_tokens=8192,
            )
        except Exception as exc:
            logger.warning("TextbookGenerator LLM call failed: %s", exc)
            raise RuntimeError(f"AI 生成失敗: {exc}") from exc
