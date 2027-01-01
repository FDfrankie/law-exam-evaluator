# -*- coding: utf-8 -*-
"""
engines/statute_system_tree.py
==============================
LawExamData P49 — Track 5：司律高頻 500 條文跨法典體系樹與實務見解演變時間軸引擎。

設計原則：
1. 100% 唯讀存取：`legal_kg.db` 與 `statute_issue_index.db` 一律透過
   `engines.storage_manager.open_sqlite_ro(..., use_ssd_mirror=True)` 開啟唯讀快照，
   絕不觸碰或修改三大母庫（`judicial_1m_index.db` / `judicial_exam_core.db` /
   `judicial_authority.db`）或任何既有 SQLite 檔案。
2. 100% Strict Groundedness（零幻覺）：所有根條文 `statute_key`、`statute_refs`、
   `concurrence_and_related` 與 `cross_code_links` 目標條文均強制通過全國法規資料庫
   `ChLaw.json`（與 `engines.statute_registry` 同源白名單）實存驗證，且具備非空現行條文全文。
3. 真實訊號選題：整合 `statute_exam_links`、`exam_scoring_standards`、
   `statute_issues_map`、`constitutional_cases_index`、具實質要旨之 `reference_judgments`
   （排除純 `憲裁字`／`本件不受理` 灌分）、`judgment_issue_labels`、
   `user_note_chunks` 與 `legal_kg.db` 節點度數，以 `log1p` 抑噪排序選出 Top 500 高頻考條。
4. 民國年日期勘誤：修正部分來源將民國 113–115 年度裁判誤存為 `1937-xx-xx` 之異常，
   改以案號年度精準還原西元年（若月日無法確認則誠實輸出 `YYYY`，絕不杜撰）。
5. 支援 Track 1 增量匯入：自動偵測或透過 `--track1-path` 載入
   `data/llm_enrichment/track1_judgments/refined_judgment_insights.jsonl`，
   無縫充實實務見解演變時間軸。
6. 支援 Native LLM 精修覆寫：載入 `native_llm_overrides.json`（若存在）提升核心條文之
   構成要件樹與抗辯節點深度，並維持 100% 白名單驗證。
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import tempfile
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from config import DATA_DIR, NATIONAL_LAWS_DIR
from engines.common_utils import is_procedural_dismissal
from engines.statute_registry import (
    CANON_STATUTE_STRICT_RE,
    LAW_ALIAS_TO_OFFICIAL,
    OFFICIAL_TO_DISPLAY,
    cn_or_arabic_to_int,
    normalize_article_no,
    normalize_canonical_law,
    repair_truncated_law_name,
)
from engines.storage_manager import is_cloud_sync_path, open_sqlite_ro

logger = logging.getLogger(__name__)

DEFAULT_OUTPUT_DIR = Path(DATA_DIR) / "llm_enrichment" / "track5_systree"
DEFAULT_TRACK1_PATH = (
    Path(DATA_DIR) / "llm_enrichment" / "track1_judgments" / "refined_judgment_insights.jsonl"
)
DEFAULT_TRACK3_PATH = (
    Path(DATA_DIR) / "llm_enrichment" / "track3_rubrics" / "distilled_exam_rubrics.jsonl"
)
DEFAULT_OVERRIDES_PATH = DEFAULT_OUTPUT_DIR / "native_llm_overrides.json"

# 司律核心考科法典清單（適度加權，確保核心法典代表性）
CORE_BAR_EXAM_LAWS: Set[str] = {
    "民法",
    "民事訴訟法",
    "刑法",
    "中華民國刑法",
    "刑事訴訟法",
    "中華民國憲法",
    "中華民國憲法增修條文",
    "憲法訴訟法",
    "行政程序法",
    "訴願法",
    "行政訴訟法",
    "行政罰法",
    "行政執行法",
    "國家賠償法",
    "中央法規標準法",
    "地方制度法",
    "公司法",
    "證券交易法",
    "保險法",
    "票據法",
    "海商法",
    "家事事件法",
    "強制執行法",
    "消費者保護法",
    "消費者債務清理條例",
    "勞動基準法",
    "勞動事件法",
    "性別平等工作法",
    "公平交易法",
    "營業秘密法",
    "著作權法",
    "商標法",
    "專利法",
    "國民法官法",
    "個人資料保護法",
    "土地法",
    "涉外民事法律適用法",
}

LAW_TO_SUBJECT: Dict[str, str] = {
    "民法": "民法",
    "民法總則施行法": "民法",
    "民法債編施行法": "民法",
    "民法物權編施行法": "民法",
    "民法親屬編施行法": "民法",
    "民法繼承編施行法": "民法",
    "消費者保護法": "民法",
    "土地法": "民法",
    "涉外民事法律適用法": "民法",
    "民事訴訟法": "民事訴訟法",
    "民事訴訟法施行法": "民事訴訟法",
    "消費者債務清理條例": "民事訴訟法",
    "非訟事件法": "民事訴訟法",
    "強制執行法": "家事與強制執行",
    "家事事件法": "家事與強制執行",
    "刑法": "刑法",
    "中華民國刑法": "刑法",
    "中華民國刑法施行法": "刑法",
    "毒品危害防制條例": "刑法",
    "洗錢防制法": "刑法",
    "貪污治罪條例": "刑法",
    "槍砲彈藥刀械管制條例": "刑法",
    "刑事訴訟法": "刑事訴訟法",
    "刑事訴訟法施行法": "刑事訴訟法",
    "國民法官法": "刑事訴訟法",
    "通訊保障及監察法": "刑事訴訟法",
    "法院組織法": "刑事訴訟法",
    "中華民國憲法": "憲法",
    "中華民國憲法增修條文": "憲法",
    "憲法訴訟法": "憲法",
    "行政程序法": "行政法",
    "訴願法": "行政法",
    "行政訴訟法": "行政法",
    "行政罰法": "行政法",
    "行政執行法": "行政法",
    "國家賠償法": "行政法",
    "中央法規標準法": "行政法",
    "地方制度法": "行政法",
    "政府採購法": "行政法",
    "稅捐稽徵法": "行政法",
    "所得稅法": "行政法",
    "土地稅法": "行政法",
    "公務人員保障法": "行政法",
    "公務員懲戒法": "行政法",
    "道路交通管理處罰條例": "行政法",
    "個人資料保護法": "行政法",
    "都市計畫法": "行政法",
    "建築法": "行政法",
    "社會秩序維護法": "行政法",
    "公司法": "商事法",
    "證券交易法": "商事法",
    "保險法": "商事法",
    "票據法": "商事法",
    "海商法": "商事法",
    "銀行法": "商事法",
    "企業併購法": "商事法",
    "期貨交易法": "商事法",
    "信託法": "商事法",
    "勞動基準法": "勞動與社會法",
    "勞動事件法": "勞動與社會法",
    "性別平等工作法": "勞動與社會法",
    "工會法": "勞動與社會法",
    "勞資爭議處理法": "勞動與社會法",
    "勞工職業災害保險及保護法": "勞動與社會法",
    "公平交易法": "智慧財產與經濟法",
    "營業秘密法": "智慧財產與經濟法",
    "著作權法": "智慧財產與經濟法",
    "商標法": "智慧財產與經濟法",
    "專利法": "智慧財產與經濟法",
    "智慧財產案件審理法": "智慧財產與經濟法",
}

KG_RELATION_LABELS: Dict[str, str] = {
    "MUTATIS_MUTANDIS": "準用條文",
    "REV_MUTATIS_MUTANDIS": "被準用條文",
    "REFER_TO": "明文引用",
    "REV_REFER_TO": "被引用條文",
    "CO_CITED": "實務高度共引",
    "CURATED_LINK": "核心跨法典連動",
}

KG_RELATION_PRIORITY: Dict[str, int] = {
    "CURATED_LINK": 0,
    "MUTATIS_MUTANDIS": 1,
    "REV_MUTATIS_MUTANDIS": 2,
    "REFER_TO": 3,
    "REV_REFER_TO": 4,
    "CO_CITED": 5,
}

# 已知重大實務／憲法見解變更對照（來源同 engines/evolution_engine.py，維持一致）
_LANDMARK_SHIFTS: List[Dict[str, Any]] = [
    {
        "old_pattern": "釋字第656號",
        "new_case": "111年憲判字第2號",
        "new_date": "2022-02-25",
        "reason": "憲法法庭變更釋字第656號見解，認強制公開道歉違反不表意自由。",
        "keywords": ("道歉", "回復名譽", "195"),
    },
    {
        "old_pattern": "無權處分說",
        "new_case": "最高法院106年度第3次民事庭會議決議",
        "new_date": "2017-02-14",
        "reason": "借名登記出名人處分不動產改採有權處分說。",
        "keywords": ("借名登記",),
    },
    {
        "old_pattern": "釋字第535號",
        "new_case": "釋字第808號",
        "new_date": "2021-09-17",
        "reason": "公法程序與臨檢／一行為不二罰體系有後續補充解釋。",
        "keywords": ("臨檢", "盤查"),
    },
]

_PROCEDURAL_DISMISSAL_RE = re.compile(r"(?:憲裁字|本件不受理。?$)")
_SUPERSEDED_TEXT_RE = re.compile(
    r"(?:不再援用|變更(?:本院|先前)?(?:見解|解釋|判例)|停止適用|補充解釋|宣告違憲|部分違憲|失其效力)"
)
_UNIFICATION_CASE_RE = re.compile(
    r"(?:大法庭|台上大|台抗大|台非大|台聲大|大字第|聯席會議|庭會議決議|決議)"
)
_CONST_CASE_RE = re.compile(r"(?:憲判字|釋字第)")
_ROC_YEAR_RE = re.compile(r"(?<!\d)(\d{2,3})\s*年度?")
_JIE_SHI_NO_RE = re.compile(r"釋字\s*第\s*(\d{1,4})\s*號")
_CONST_JUD_NO_RE = re.compile(r"(\d{2,3})\s*年\s*憲判字\s*第\s*(\d{1,3})\s*號")
_EXCEPTION_CLAUSE_RE = re.compile(
    r"(?:但[^。；]{2,}|不在此限|除(?:法律|本法|契約|另有)[^。；]{1,}|免責|阻卻|不得(?:請求|對抗|主張|撤銷|超過)|"
    r"消滅時效|因.{0,12}而消滅|有下列各款情形之一者，不)"
)
_PARAGRAPH_SPLIT_RE = re.compile(r"(?:\r?\n)+")
_ITEM_LINE_RE = re.compile(r"^(?:[一二三四五六七八九十百]+、|（[一二三四五六七八九十\d]+）|\([一二三四五六七八九十\d]+\)|\d+[.、])")
_SUBSTATUTE_INLINE_RE = re.compile(
    r"(?:同法|本法)?第\s*([0-9一二三四五六七八九十百千]+)\s*條(?:\s*之\s*([0-9一二三四五六七八九十]+))?"
)
_STANCE_AFFIRM_RE = re.compile(r"(?:肯定說|應予肯定|採肯定|得請求|具證據能力|成立|有理由|合憲)")
_STANCE_NEGATE_RE = re.compile(r"(?:否定說|應予否定|採否定|不得請求|無證據能力|違憲|不成立|無理由)")

_STATUTE_KEY_RE = re.compile(r"^(.+?)第([1-9]\d*(?:-\d+)?)條$")


def infer_subject(law_name: str) -> str:
    ln = normalize_canonical_law(law_name, for_display=True)
    if ln in LAW_TO_SUBJECT:
        return LAW_TO_SUBJECT[ln]
    off = normalize_canonical_law(law_name, for_display=False)
    if off in LAW_TO_SUBJECT:
        return LAW_TO_SUBJECT[off]
    if any(k in ln for k in ("民法", "信託", "債", "物權", "租賃")):
        return "民法"
    if any(k in ln for k in ("民事訴訟", "破產", "仲裁", "公證")):
        return "民事訴訟法"
    if any(k in ln for k in ("刑事訴訟", "監獄", "羈押", "冤獄", "犯罪被害")):
        return "刑事訴訟法"
    if any(k in ln for k in ("刑法", "毒品", "貪污", "槍砲", "人口販運", "組織犯罪", "性侵害", "兒少性剝削")):
        return "刑法"
    if any(k in ln for k in ("憲法", "大法官", "公投", "公民投票")):
        return "憲法"
    if any(k in ln for k in ("行政", "訴願", "國賠", "稅", "公務", "警察", "道路交通", "都市", "建築", "環境", "廢棄物", "水利", "醫療", "傳染病", "食安", "食品安全", "入出國")):
        return "行政法"
    if any(k in ln for k in ("公司", "證券", "保險", "票據", "海商", "銀行", "金融", "期貨", "併購", "會計")):
        return "商事法"
    if any(k in ln for k in ("勞", "工會", "就業", "職業安全", "性別平等工作", "退休")):
        return "勞動與社會法"
    if any(k in ln for k in ("專利", "商標", "著作權", "營業秘密", "公平交易", "智慧財產")):
        return "智慧財產與經濟法"
    if any(k in ln for k in ("家事", "強制執行", "兒童及少年福利")):
        return "家事與強制執行"
    return "其他特別法"


def _resolve_chlaw_ssd_path() -> Path:
    """優先使用 `%TEMP%\\lawexam_ro_cache\\ChLaw.json` 本地 SSD 鏡像，避免 DriveFS 高延遲。"""
    cache_dir = Path(tempfile.gettempdir()) / "lawexam_ro_cache"
    cached_plain = cache_dir / "ChLaw.json"
    if cached_plain.exists() and cached_plain.stat().st_size > 1_000_000:
        return cached_plain

    src_cands = [
        Path(NATIONAL_LAWS_DIR) / "ChLaw.json",
        Path(DATA_DIR) / "national_laws" / "ChLaw.json",
    ]
    for src in src_cands:
        if src.exists():
            if not is_cloud_sync_path(src):
                return src
            try:
                cache_dir.mkdir(parents=True, exist_ok=True)
                st = src.stat()
                tagged = cache_dir / f"ChLaw_{st.st_size}.json"
                if tagged.exists() and tagged.stat().st_size == st.st_size:
                    return tagged
                tmp = cache_dir / f".ChLaw.{os.getpid()}.tmp"
                shutil.copy2(str(src), str(tmp))
                os.replace(str(tmp), str(tagged))
                return tagged
            except OSError as exc:
                logger.warning("SSD mirror of ChLaw.json failed (%s); reading direct path", exc)
                return src
    return cached_plain


class FastGroundedCatalog:
    """O(1) 全國法規實存條文白名單與條文全文快取（與 engines.statute_registry 規則完全同源）。"""

    def __init__(self, chlaw_path: Optional[Path] = None) -> None:
        self.chlaw_path = Path(chlaw_path) if chlaw_path else _resolve_chlaw_ssd_path()
        self.official_laws: Set[str] = set()
        self.valid_articles: Dict[str, Set[str]] = {}
        self.article_texts: Dict[Tuple[str, str], str] = {}
        self._resolve_cache: Dict[str, Optional[str]] = {}
        self._load()

    def _load(self) -> None:
        if not self.chlaw_path.exists():
            raise FileNotFoundError(f"ChLaw.json not found at {self.chlaw_path}")
        with open(self.chlaw_path, "r", encoding="utf-8-sig") as f:
            payload = json.load(f)
        laws = payload.get("Laws", payload) if isinstance(payload, dict) else payload
        for lw in laws:
            lname = str(lw.get("LawName") or "").strip()
            if not lname:
                continue
            self.official_laws.add(lname)
            aset = self.valid_articles.setdefault(lname, set())
            for art in lw.get("LawArticles") or []:
                ano = normalize_article_no(str(art.get("ArticleNo") or ""))
                if not ano:
                    continue
                content = str(art.get("ArticleContent") or "").strip()
                if content:
                    aset.add(ano)
                    self.article_texts[(lname, ano)] = content

    def resolve(self, raw: str, *, require_text: bool = True) -> Optional[str]:
        """嚴格驗證並正規化為顯示鍵（例如 `刑法第23條`、`中華民國憲法第16條`）。"""
        key = str(raw or "").strip()
        if not key:
            return None
        if key in self._resolve_cache:
            val = self._resolve_cache[key]
            if val is None or not require_text:
                return val
            ln, ano = split_statute_key(val)
            return val if self.get_text(ln, ano) else None
        cleaned = repair_truncated_law_name(key)
        m = CANON_STATUTE_STRICT_RE.match(cleaned)
        if not m:
            self._resolve_cache[key] = None
            return None
        raw_law, ano_raw = m.group(1), m.group(2)
        ano = normalize_article_no(ano_raw)
        if not ano:
            self._resolve_cache[key] = None
            return None
        official = LAW_ALIAS_TO_OFFICIAL.get(raw_law, raw_law)
        if official not in self.official_laws:
            self._resolve_cache[key] = None
            return None
        if ano not in self.valid_articles.get(official, set()):
            self._resolve_cache[key] = None
            return None
        if require_text and not self.article_texts.get((official, ano)):
            self._resolve_cache[key] = None
            return None
        disp = OFFICIAL_TO_DISPLAY.get(official, official)
        out = f"{disp}第{ano}條"
        if len(self._resolve_cache) < 250000:
            self._resolve_cache[key] = out
        return out

    def get_text(self, law_name: str, article_no: str) -> str:
        official = normalize_canonical_law(law_name, for_display=False)
        ano = normalize_article_no(article_no)
        if not official or not ano:
            return ""
        return self.article_texts.get((official, ano), "")

    def get_stats(self) -> Dict[str, int]:
        return {
            "official_laws": len(self.official_laws),
            "articles_with_text": len(self.article_texts),
            "source_path": str(self.chlaw_path),
        }


def split_statute_key(statute_key: str) -> Tuple[str, str]:
    m = _STATUTE_KEY_RE.match(str(statute_key or "").strip())
    if not m:
        return ("", "")
    return (m.group(1), m.group(2))


def make_article_excerpt(text: str, max_chars: int = 300) -> str:
    """從真實現行條文全文產製精簡且不截斷於奇怪字元之摘要。"""
    s = re.sub(r"[ \t\u3000]+", " ", str(text or "")).strip()
    s = re.sub(r"\r?\n+", " / ", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    if len(s) <= max_chars:
        return s
    cut = s[: max_chars - 1]
    for sep in ("。", "；", " / ", "，"):
        idx = cut.rfind(sep)
        if idx >= int(max_chars * 0.55):
            return cut[: idx + (1 if sep in ("。", "；") else 0)].strip() + "…"
    return cut.strip() + "…"


def resolve_real_date(raw_date: str, case_no: str = "") -> str:
    """
    解析並校正真實裁判日期：
    - 修正上游爬蟲已知 `-89` 年偏移異常（將西元 `20XX` 誤解析為民國 `XX` 年並加上 `1911`，
      產生 `1911–1937` 之假日期，例如：釋字第499號 `1911-03-24` → `2000-03-24`、
      釋字第656號 `1920-04-03` → `2009-04-03`、民國 113–115 年度裁判 `1937-08-21` → `2026-08-21`）。
    - 若案號可解析出民國年且與資料庫西元年仍相差 > 4 年，則誠實輸出 `YYYY`（絕不杜撰月日）。
    - 支援 `YYYY-MM-DD`、`YYYY/M/D`、`YYYYMMDD`；釋字無日期時回傳空字串。
    """
    d = str(raw_date or "").strip()
    cno = str(case_no or "").strip()

    expected_year: Optional[int] = None
    js_no: Optional[int] = None
    if "釋字" in cno and "憲判" not in cno and "年度" not in cno:
        m_js = _JIE_SHI_NO_RE.search(cno)
        if m_js:
            js_no = int(m_js.group(1))
    else:
        m_roc = _ROC_YEAR_RE.search(cno)
        if m_roc:
            ry = int(m_roc.group(1))
            if 1 <= ry <= 125:
                expected_year = 1911 + ry

    def _fix_shifted_year(y: int) -> int:
        # 釋字第499號(2000-03-24) ~ 第813號(2021-12) 若落於 1911-1935，係上游 20XX -> 1911+XX 之 -89 年偏移
        if js_no is not None and js_no >= 499 and 1911 <= y <= 1935:
            return y + 89
        # 現代案件 (民國 89 年以後) 若資料庫年份落於 1911-1940 且 +89 後合理 (>= 案件年度且 <= 2027)
        if expected_year is not None and expected_year >= 2000 and 1911 <= y <= 1940:
            repaired = y + 89
            if expected_year <= repaired <= 2027:
                return repaired
        return y

    m_iso = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})", d)
    if m_iso:
        y, mo, da = _fix_shifted_year(int(m_iso.group(1))), int(m_iso.group(2)), int(m_iso.group(3))
        if expected_year is not None and abs(y - expected_year) > 4:
            return f"{expected_year:04d}"
        if 1912 <= y <= 2030 and 1 <= mo <= 12 and 1 <= da <= 31:
            return f"{y:04d}-{mo:02d}-{da:02d}"
    m_iso8 = re.match(r"^(\d{4})(\d{2})(\d{2})$", d)
    if m_iso8:
        y, mo, da = _fix_shifted_year(int(m_iso8.group(1))), int(m_iso8.group(2)), int(m_iso8.group(3))
        if expected_year is not None and abs(y - expected_year) > 4:
            return f"{expected_year:04d}"
        if 1912 <= y <= 2030 and 1 <= mo <= 12 and 1 <= da <= 31:
            return f"{y:04d}-{mo:02d}-{da:02d}"
    m_y = re.match(r"^(\d{4})$", d)
    if m_y:
        y = _fix_shifted_year(int(m_y.group(1)))
        if expected_year is not None and abs(y - expected_year) > 4:
            return f"{expected_year:04d}"
        if 1912 <= y <= 2030:
            return f"{y:04d}"
    if expected_year is not None:
        return f"{expected_year:04d}"
    return ""


def _norm_case_key(case_no: str) -> str:
    s = re.sub(r"[\s　]+", "", str(case_no or ""))
    s = s.replace("年度", "年").replace("判決", "").replace("民事裁定", "").replace("刑事裁定", "").replace("裁定", "")
    return s


def _chron_sort_key(item: Dict[str, Any]) -> Tuple[str, int, int, str]:
    dt = str(item.get("date") or "")
    cno = str(item.get("case_no") or "")
    m_js = _JIE_SHI_NO_RE.search(cno)
    if not dt and m_js:
        # 無明確日期之釋字依號數排於 1950–2021 區間（維持真實先後順序，date 欄位仍保持誠實空字串）
        js_no = int(m_js.group(1))
        approx_year = 1949 + min(72, int(js_no * 72 / 813))
        return (f"{approx_year:04d}-00-00", js_no, -int(item.get("authority_tier") or 0), cno)
    return (dt or "9999-99-99", 0, -int(item.get("authority_tier") or 0), cno)


def _clean_holding_summary(text: str, max_chars: int = 200) -> str:
    s = re.sub(r"[\r\n]+", " ", str(text or ""))
    s = re.sub(r"\s{2,}", " ", s).strip()
    if len(s) <= max_chars:
        return s
    cut = s[: max_chars - 1]
    for sep in ("。", "；", "，"):
        idx = cut.rfind(sep)
        if idx >= int(max_chars * 0.5):
            return cut[: idx + (1 if sep in ("。", "；") else 0)].strip() + "…"
    return cut.strip() + "…"


def _extract_inline_same_law_refs(
    text: str,
    law_name: str,
    self_key: str,
    catalog: FastGroundedCatalog,
) -> List[str]:
    refs: List[str] = []
    seen: Set[str] = set()
    for m in _SUBSTATUTE_INLINE_RE.finditer(str(text or "")):
        b = cn_or_arabic_to_int(m.group(1))
        if not b or b <= 0:
            continue
        sub = cn_or_arabic_to_int(m.group(2)) if m.group(2) else None
        ano = f"{b}-{sub}" if sub and sub > 0 else str(b)
        cand = catalog.resolve(f"{law_name}第{ano}條", require_text=True)
        if cand and cand != self_key and cand not in seen:
            seen.add(cand)
            refs.append(cand)
    return refs[:6]


def _group_statutory_paragraphs(article_text: str) -> List[str]:
    """
    將 ChLaw.json 原始換行切分之條文正確重組為「項」單位：
    款（一、二、…）與目（（一）、(1)、1.）均併入所屬母項／但書，
    嚴禁將款誤編為第 2 項、第 3 項（如民法第1030-1條「一、因繼承…」、「二、慰撫金。」）。
    """
    raw_lines = [
        re.sub(r"[ \t\u3000]+", " ", ln).strip()
        for ln in _PARAGRAPH_SPLIT_RE.split(article_text or "")
        if ln.strip()
    ]
    if not raw_lines:
        return []
    grouped: List[str] = []
    for ln in raw_lines:
        if grouped and _ITEM_LINE_RE.match(ln):
            grouped[-1] = f"{grouped[-1]}\n{ln}"
        else:
            grouped.append(ln)
    return grouped


def _split_paragraph_body_and_proviso(para: str) -> Tuple[str, str]:
    """
    依母項首行拆解本文與但書，並將跟隨在後之款／目（一、二、…）完整歸附於所屬分句
    （例如「但下列財產不在此限：」後方之「一、…」「二、…」須完整留於但書節點）。
    """
    lines = para.split("\n")
    head = lines[0].strip()
    tail_items = "\n".join(l.strip() for l in lines[1:] if l.strip())

    # 僅於母項首行內辨識但書（避免誤切款內字句）
    if "但" in head and not head.startswith("但"):
        main_h, prov_h = head.split("但", 1)
        main_h = main_h.strip(" ，。；")
        prov_h = "但" + prov_h.strip()
        if tail_items:
            # 若但書含「下列」「如下」或冒號，將款目歸入但書；否則歸入本文
            if any(k in prov_h for k in ("下列", "如下", "左列", "：", ":")):
                prov_full = f"{prov_h} {tail_items.replace(chr(10), ' ')}"
                return (main_h, prov_full)
            main_full = f"{main_h} {tail_items.replace(chr(10), ' ')}"
            return (main_full, prov_h)
        return (main_h, prov_h)

    full = head if not tail_items else f"{head} {tail_items.replace(chr(10), ' ')}"
    return (full, "")


def _load_track3_pitfalls(
    track3_path: Optional[Path],
    catalog: FastGroundedCatalog,
) -> Tuple[Dict[str, List[Dict[str, str]]], int]:
    """
    選擇性載入 Track 3 評分標準之 common_pitfalls，依 grounded statute_refs 分桶；
    強制過濾跨科錯配（僅於 pitfall 明文提及該法典/條號，或 rubric 單一核心法條且同科別時掛載）。
    """
    p = Path(track3_path) if track3_path else DEFAULT_TRACK3_PATH
    if not p.exists():
        return {}, 0
    by_sk: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    seen_txt: Dict[str, Set[str]] = defaultdict(set)
    loaded = 0
    with open(p, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if not isinstance(rec, dict):
                continue
            pitfalls = [str(x).strip() for x in (rec.get("common_pitfalls") or []) if str(x).strip()]
            if not pitfalls:
                continue
            loaded += 1
            ey_subj = str(rec.get("exam_year_subject") or "").strip()
            rubric_subj = ey_subj.split("｜", 1)[1].strip() if "｜" in ey_subj else ""
            topic = str(rec.get("issue_spotting_hook") or ey_subj).strip()
            raw_refs = [str(r) for r in (rec.get("statute_refs") or [])]
            for raw_ref in raw_refs:
                sk = catalog.resolve(raw_ref, require_text=True)
                if not sk or len(by_sk[sk]) >= 2:
                    continue
                ln, ano = split_statute_key(sk)
                st_subj = infer_subject(ln)
                # 挑選最精準提及本法條/法典的 pitfall，避免跨科錯配
                chosen_pf = ""
                for pf in pitfalls:
                    explicit_art = (f"第{ano}條" in pf) and (
                        ln in pf or st_subj in pf or (rubric_subj and rubric_subj in st_subj)
                    )
                    if explicit_art:
                        chosen_pf = pf
                        break
                if not chosen_pf and rubric_subj and (rubric_subj in st_subj or st_subj in rubric_subj):
                    for pf in pitfalls:
                        if ln in pf or f"第{ano}條" in pf:
                            chosen_pf = pf
                            break
                if not chosen_pf or chosen_pf in seen_txt[sk]:
                    continue
                seen_txt[sk].add(chosen_pf)
                by_sk[sk].append({
                    "pitfall": _clean_holding_summary(chosen_pf, 160),
                    "basis": f"評分標準扣分盲點（{ey_subj[:18] or '司律'}）",
                    "hook": _clean_holding_summary(topic, 80),
                })
    logger.info("Loaded %d Track 3 rubrics covering %d statutes (strict relevance) from %s", loaded, len(by_sk), p)
    return by_sk, loaded


def _build_doctrinal_defense_fallback(
    statute_key: str,
    law_name: str,
    article_no: str,
    article_text: str,
    subject: str,
    catalog: FastGroundedCatalog,
) -> List[Dict[str, Any]]:
    """
    針對條文無顯性「但書」且無 Track 1/3 異說／盲點紀錄之條文，
    依考科體系與真實存在之法條產生具實質檢核價值之抗辯／例外節點（絕不輸出空陣列或空泛罐頭）。
    """
    txt = str(article_text or "")
    out: List[Dict[str, Any]] = []

    def _valid_refs(*cands: str) -> List[str]:
        res = [statute_key]
        for c in cands:
            cs = catalog.resolve(c, require_text=True)
            if cs and cs not in res:
                res.append(cs)
        return res[:5]

    if subject == "刑法":
        base_no = int(article_no.split("-", 1)[0]) if article_no.split("-", 1)[0].isdigit() else 0
        if base_no >= 100 or law_name in ("洗錢防制法", "毒品危害防制條例", "貪污治罪條例"):
            out.append({
                "node": "阻卻違法與阻卻罪責審查",
                "basis": "刑法總則三階審查",
                "detail": "縱該當本罪客觀與主觀構成要件，仍須排除正當防衛（第23條）、緊急避難（第24條）、依法令行為（第21條）及無責任能力／欠缺期待可能性（第19條）。",
                "statute_refs": _valid_refs("刑法第21條", "刑法第23條", "刑法第24條", "刑法第19條"),
            })
        else:
            out.append({
                "node": "適用前提與從新從輕／罪疑惟輕檢核",
                "basis": "刑法罪刑法定與責任主義",
                "detail": "須嚴格審查本條規範前提是否該當，禁止不利行為人之類推適用；若行為後法律變更須併檢第2條從舊從輕原則，事實存疑依罪疑惟輕認定。",
                "statute_refs": _valid_refs("刑法第1條", "刑法第2條", "刑事訴訟法第154條"),
            })
    elif subject == "刑事訴訟法":
        out.append({
            "node": "違法取證權衡與被告程序權利限制",
            "basis": "刑事訴訟法第158-4條／憲法第16條",
            "detail": "若違反本條法定程序取得證據，須依第158-4條權衡人權保障與公共利益決定證據能力，並檢視對被告辯護權與對質詰問權之侵害。",
            "statute_refs": _valid_refs("刑事訴訟法第158-4條", "中華民國憲法第16條"),
        })
    elif subject == "民事訴訟法":
        out.append({
            "node": "程序補正、失權效與程序利益衡平抗辯",
            "basis": "民事訴訟法程序保障",
            "detail": "適用本條時須併審可補正事項是否已定期命補正（防止突襲性裁判），並檢核他造得否主張遲延提出失權效或程序利益不當侵害。",
            "statute_refs": _valid_refs("民事訴訟法第249條", "民事訴訟法第277條"),
        })
    elif subject == "憲法":
        out.append({
            "node": "憲法第23條公益目的與比例原則審查",
            "basis": "中華民國憲法第23條",
            "detail": "對本條所涉憲法秩序或基本權之限制，須通過法律保留（授權明確性）與比例原則三階層檢驗，並依受限權屬性採寬鬆、中度或嚴格審查基準。",
            "statute_refs": _valid_refs("中華民國憲法第23條", "中華民國憲法第7條"),
        })
    elif subject == "行政法":
        out.append({
            "node": "合法性要件、信賴保護與救濟期間抗辯",
            "basis": "行政程序法一般法律原則",
            "detail": "行政機關援用本條須符合法律保留、比例原則（第7條）、明確性與信賴保護；相對人主張救濟時須併審訴願前置與不變期間限制。",
            "statute_refs": _valid_refs("行政程序法第7條", "行政訴訟法第107條"),
        })
    elif subject == "商事法":
        out.append({
            "node": "特別法優先、免責抗辯與除斥／時效檢核",
            "basis": "商事特別法適用順序",
            "detail": "本條屬商事特別規範，應優先於民法適用；並須併查當事人是否具法定免責抗辯（如相當注意、商業判斷或惡意例外）及法定除斥期間／時效經過。",
            "statute_refs": _valid_refs("民法第144條", "公司法第23條"),
        })
    elif subject == "智慧財產與經濟法":
        out.append({
            "node": "合理使用、權利無效與權利耗盡抗辯",
            "basis": "智慧財產法定抗辯體系",
            "detail": "被控侵權時得併審法定合理使用、不具保護要件（無效抗辯／抗辯事由）、權利耗盡或善意先使用等免責例外。",
            "statute_refs": _valid_refs("民事訴訟法第277條"),
        })
    elif subject == "勞動與社會法":
        out.append({
            "node": "最後手段性與勞工權益最低基準強行規定",
            "basis": "勞動法保護原則",
            "detail": "本條為勞動關係強行基準，不利於勞工之約定無效；雇主行使終止權或懲戒權時須符合最後手段性與比例原則。",
            "statute_refs": _valid_refs("民法第71條"),
        })
    elif subject == "家事與強制執行":
        out.append({
            "node": "身分公益性／執行程序終結前限制",
            "basis": "程序與實體界線",
            "detail": "涉及身分關係公益者須併審職權探知限制；涉及強制執行異議或拍賣程序者須確認是否於「執行程序終結前」提起並具法定要件。",
            "statute_refs": _valid_refs("民事訴訟法第400條"),
        })
    else:
        # 民法及其他
        if any(k in txt for k in ("請求", "賠償", "返還", "給付")):
            out.append({
                "node": "權利障礙、權利消滅與抗辯權審查",
                "basis": "民法請求權基礎檢驗順序",
                "detail": "應依序檢驗：①權利是否未發生（無效、撤銷、未屆條件）；②是否已消滅（清償、抵銷、免除、解除）；③是否具拒絕給付抗辯權（民法第144條時效抗辯、第148條權利濫用）。",
                "statute_refs": _valid_refs("民法第144條", "民法第148條", "民法第125條"),
            })
        elif any(k in txt for k in ("取得", "登記", "所有權", "移轉", "處分")):
            out.append({
                "node": "善意受讓保護、登記效力與權利濫用抗辯",
                "basis": "物權變動例外檢核",
                "detail": "須併審相對人是否符合物權善意取得（動產第801條／第948條、不動產土地法第43條）及權利行使是否違反誠信原則（第148條）。",
                "statute_refs": _valid_refs("民法第148條", "民法第801條", "土地法第43條"),
            })
        else:
            out.append({
                "node": "強行規定、公序良俗與誠信原則界線",
                "basis": "民法總則效力審查",
                "detail": "適用本條時須併審行為是否違反強制或禁止規定（第71條）、背於公共秩序善良風俗（第72條）或構成權利濫用（第148條）。",
                "statute_refs": _valid_refs("民法第71條", "民法第72條", "民法第148條"),
            })
    return out


def _extract_statutory_nodes(
    statute_key: str,
    law_name: str,
    article_no: str,
    subject: str,
    article_text: str,
    issues: List[Dict[str, Any]],
    catalog: FastGroundedCatalog,
    track1_items: Optional[List[Dict[str, Any]]] = None,
    track3_pitfalls: Optional[List[Dict[str, str]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """自真實現行條文（正確重組「項」與「款」）、爭點、Track 1 異說與 Track 3 盲點，剖析構成要件與抗辯／例外節點。"""
    paras = _group_statutory_paragraphs(article_text or "")
    primary_nodes: List[Dict[str, Any]] = []
    defense_nodes: List[Dict[str, Any]] = []

    if not paras and (article_text or "").strip():
        paras = [article_text.strip()]

    for idx, para in enumerate(paras, 1):
        inline_refs = _extract_inline_same_law_refs(para, law_name, statute_key, catalog)
        all_refs = [statute_key] + [r for r in inline_refs if r != statute_key]
        body_part, proviso_part = _split_paragraph_body_and_proviso(para)
        is_multi = len(paras) > 1
        term_lbl = f"第{idx}項" if is_multi else ""

        if proviso_part:
            if body_part:
                primary_nodes.append({
                    "node": f"{term_lbl}本文（原則規範）" if is_multi else "本文原則規範",
                    "basis": f"{statute_key}{term_lbl}",
                    "detail": _clean_holding_summary(body_part, 200),
                    "statute_refs": all_refs[:5],
                })
            defense_nodes.append({
                "node": f"{term_lbl}但書（例外／限制）" if is_multi else "但書例外／抗辯",
                "basis": f"{statute_key}{term_lbl}但書",
                "detail": _clean_holding_summary(proviso_part, 240),
                "statute_refs": all_refs[:5],
            })
        elif _EXCEPTION_CLAUSE_RE.search(body_part) and (idx > 1 or body_part.startswith(("但", "除"))):
            defense_nodes.append({
                "node": f"{term_lbl}例外／抗辯要件" if is_multi else "法定例外／抗辯要件",
                "basis": f"{statute_key}{term_lbl}",
                "detail": _clean_holding_summary(body_part, 220),
                "statute_refs": all_refs[:5],
            })
        else:
            primary_nodes.append({
                "node": f"{term_lbl}規範" if is_multi else "核心構成要件與法律效果",
                "basis": f"{statute_key}{term_lbl}",
                "detail": _clean_holding_summary(body_part, 240),
                "statute_refs": all_refs[:5],
            })
        if len(primary_nodes) >= 5 and len(defense_nodes) >= 4:
            break

    # 補充條文內隱含之除外／準用／消滅時效線索
    if not defense_nodes:
        m_exc = _EXCEPTION_CLAUSE_RE.search(article_text or "")
        if m_exc:
            defense_nodes.append({
                "node": "法定例外／消極要件",
                "basis": statute_key,
                "detail": _clean_holding_summary(m_exc.group(0), 180),
                "statute_refs": [statute_key],
            })
        elif "準用" in (article_text or ""):
            defense_nodes.append({
                "node": "準用條文之性質不相容排除",
                "basis": statute_key,
                "detail": "準用時須審查待決事項之法理性質是否與被準用規範相容，不得機械套用。",
                "statute_refs": [statute_key],
            })

    # 補充 Track 1 真實 opposing_or_superseded_view 異說／變更警示
    for t1 in track1_items or []:
        opp = str(t1.get("opposing_or_superseded_view") or "").strip()
        if opp and len(defense_nodes) < 5:
            cno = str(t1.get("case_no") or "").strip()
            defense_nodes.append({
                "node": f"實務異說／舊見解檢核（{cno[:20]}）" if cno else "實務異說／已變更見解檢核",
                "basis": cno or "track1_llm",
                "detail": _clean_holding_summary(opp, 180),
                "statute_refs": [statute_key],
            })

    # 補充 Track 3 真實評分標準扣分盲點 common_pitfalls
    for pf in track3_pitfalls or []:
        if len(defense_nodes) >= 6:
            break
        defense_nodes.append({
            "node": "考試抗辯／扣分盲點提示",
            "basis": pf["basis"],
            "detail": pf["pitfall"],
            "statute_refs": [statute_key],
        })

    # 保證 defense_nodes 永遠非空且具實質法學檢核價值
    if not defense_nodes:
        defense_nodes.extend(
            _build_doctrinal_defense_fallback(statute_key, law_name, article_no, article_text, subject, catalog)
        )

    # 補充 DB 真實 canonical_issues 爭點錨點
    for iss in issues[:4]:
        title = str(iss.get("title") or "").strip()
        summary = str(iss.get("summary") or "").strip()
        valid_iss_refs = []
        for s in iss.get("statutes") or []:
            cs = catalog.resolve(s, require_text=True)
            if cs and cs not in valid_iss_refs:
                valid_iss_refs.append(cs)
        if not valid_iss_refs:
            valid_iss_refs = [statute_key]
        if title:
            primary_nodes.append({
                "node": f"核心考點：{title}",
                "basis": "canonical_issues",
                "detail": _clean_holding_summary(summary or title, 180),
                "statute_refs": valid_iss_refs[:5],
            })

    if not primary_nodes:
        primary_nodes.append({
            "node": "核心構成要件與法律效果",
            "basis": statute_key,
            "detail": make_article_excerpt(article_text, max_chars=240),
            "statute_refs": [statute_key],
        })

    return primary_nodes[:8], defense_nodes[:6]


def _load_json_list_safe(raw: Any) -> List[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    try:
        parsed = json.loads(str(raw))
        if isinstance(parsed, list):
            return [str(x).strip() for x in parsed if str(x).strip()]
    except Exception:
        return []
    return []


def _load_track1_insights(track1_path: Optional[Path], catalog: FastGroundedCatalog) -> Tuple[Dict[str, List[Dict[str, Any]]], int]:
    """
    選擇性載入 Track 1 (`refined_judgment_insights.jsonl`)，
    依 `statute_refs` 分桶回傳 `{statute_key: [insight_dicts...]}`。
    若檔案不存在則安全回傳空字典。
    """
    p = Path(track1_path) if track1_path else DEFAULT_TRACK1_PATH
    if not p.exists():
        return {}, 0
    by_statute: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    loaded = 0
    with open(p, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if not isinstance(rec, dict):
                continue
            cno = str(rec.get("case_no") or "").strip()
            if not cno:
                continue
            loaded += 1
            for raw_ref in rec.get("statute_refs") or []:
                sk = catalog.resolve(raw_ref, require_text=True)
                if sk:
                    by_statute[sk].append(rec)
    logger.info("Loaded %d Track 1 insights covering %d statutes from %s", loaded, len(by_statute), p)
    return by_statute, loaded


def _load_native_overrides(overrides_path: Optional[Path]) -> Dict[str, Dict[str, Any]]:
    p = Path(overrides_path) if overrides_path else DEFAULT_OVERRIDES_PATH
    if not p.exists():
        return {}
    try:
        with open(p, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return {str(k).strip(): v for k, v in data.items() if isinstance(v, dict)}
    except Exception as exc:
        logger.warning("Failed to load native overrides %s: %s", p, exc)
    return {}


def _is_procedural_dismissal(case_no: str, holding: str) -> bool:
    return is_procedural_dismissal(case_no=case_no, text="", holding=holding)


def _collect_all_data_and_signals(
    idx_db: Path,
    kg_db: Path,
    catalog: FastGroundedCatalog,
) -> Dict[str, Any]:
    """一次唯讀掃描 `statute_issue_index.db` 與 `legal_kg.db`，建立所有訊號與關聯索引。"""
    signals: Dict[str, Counter] = defaultdict(Counter)
    issues_by_statute: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    timelines_raw: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    kg_out_edges: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    conn = open_sqlite_ro(idx_db, timeout=30.0, use_ssd_mirror=True, row_factory=False)
    try:
        # 1) canonical_issues + statute_issues_map
        issue_map: Dict[str, Dict[str, Any]] = {}
        for iid, subj, title, summary, st_json in conn.execute(
            "SELECT issue_id, subject, title, summary, statutes_json FROM canonical_issues"
        ):
            issue_map[iid] = {
                "issue_id": iid,
                "subject": subj,
                "title": title,
                "summary": summary,
                "statutes": _load_json_list_safe(st_json),
            }
        for canon_s, iid in conn.execute("SELECT canonical_statute, issue_id FROM statute_issues_map"):
            sk = catalog.resolve(canon_s, require_text=True)
            if not sk:
                continue
            signals[sk]["canonical_issues"] += 1
            if iid in issue_map:
                issues_by_statute[sk].append(issue_map[iid])

        # 2) statute_exam_links
        for canon_s, cnt in conn.execute(
            "SELECT canonical_statute, COUNT(*) FROM statute_exam_links WHERE canonical_statute != '' GROUP BY canonical_statute"
        ):
            sk = catalog.resolve(canon_s, require_text=True)
            if sk:
                signals[sk]["exam_links"] += int(cnt)

        # 3) exam_scoring_standards
        for canon_s, cnt in conn.execute(
            "SELECT canonical_statute, COUNT(*) FROM exam_scoring_standards WHERE canonical_statute != '' GROUP BY canonical_statute"
        ):
            sk = catalog.resolve(canon_s, require_text=True)
            if sk:
                signals[sk]["scoring_standards"] += int(cnt)

        # 4) user_note_chunks
        for (st_json,) in conn.execute("SELECT statutes_json FROM user_note_chunks WHERE statutes_json != ''"):
            for raw_s in _load_json_list_safe(st_json):
                sk = catalog.resolve(raw_s, require_text=True)
                if sk:
                    signals[sk]["note_chunks"] += 1

        # 5) constitutional_cases_index
        for case_no, kind, title, issue_txt, holding, outcome, st_json, ruling_date in conn.execute(
            "SELECT case_no, kind, title, issue, holding, outcome, statutes_json, ruling_date FROM constitutional_cases_index"
        ):
            cno = str(case_no or "").strip()
            h_txt = str(holding or "").strip()
            t_txt = str(title or "").strip()
            if not cno or _is_procedural_dismissal(cno, h_txt):
                continue
            summary = f"{t_txt}：{h_txt}" if t_txt and t_txt not in h_txt else (h_txt or issue_txt or t_txt)
            r_date = resolve_real_date(ruling_date, cno)
            rec = {
                "date": r_date,
                "case_no": cno,
                "authority_tier": 100,
                "outcome": str(outcome or ""),
                "summary": _clean_holding_summary(summary, 200),
                "is_unification": True,
                "is_constitutional": True,
                "source": "constitutional_cases_index",
            }
            seen_sk: Set[str] = set()
            for raw_s in _load_json_list_safe(st_json):
                sk = catalog.resolve(raw_s, require_text=True)
                if sk and sk not in seen_sk:
                    seen_sk.add(sk)
                    signals[sk]["const_cases"] += 1
                    timelines_raw[sk].append(rec)

        # 6) reference_judgments（排除純憲裁字/不受理裁定灌分）
        for case_no, case_date, title, holding, rel_json, src_name, auth_tier in conn.execute(
            "SELECT case_no, case_date, title, official_holding, related_statutes, source_name, authority_tier FROM reference_judgments"
        ):
            cno = str(case_no or "").strip()
            h_txt = str(holding or "").strip()
            if not cno or _is_procedural_dismissal(cno, h_txt):
                continue
            r_date = resolve_real_date(case_date, cno)
            tier = int(auth_tier or 90)
            is_const = bool(_CONST_CASE_RE.search(cno))
            is_proposal = ("提案" in f"{cno} {h_txt[:80]}") and ("大字" not in cno)
            is_unif = is_const or (bool(_UNIFICATION_CASE_RE.search(f"{cno} {src_name}")) and not is_proposal)
            if is_const:
                tier = max(tier, 100)
            elif is_unif:
                tier = max(tier, 95)
            summary = h_txt or str(title or "").strip()
            if not summary:
                continue
            rec = {
                "date": r_date,
                "case_no": cno,
                "authority_tier": tier,
                "outcome": "",
                "summary": _clean_holding_summary(summary, 200),
                "is_unification": is_unif,
                "is_constitutional": is_const,
                "source": "reference_judgments",
            }
            seen_sk = set()
            for raw_s in _load_json_list_safe(rel_json):
                sk = catalog.resolve(raw_s, require_text=True)
                if sk and sk not in seen_sk:
                    seen_sk.add(sk)
                    signals[sk]["ref_judgments"] += 1
                    timelines_raw[sk].append(rec)

        # 7) judgment_issue_labels counts + top substantive rulings
        for canon_s, cnt in conn.execute(
            "SELECT canonical_statute, COUNT(*) FROM judgment_issue_labels WHERE canonical_statute != '' GROUP BY canonical_statute"
        ):
            sk = catalog.resolve(canon_s, require_text=True)
            if sk:
                signals[sk]["labels"] += int(cnt)

        # 抓取高權威且具實質要旨之裁判（每個條文最多保留精選候選）
        per_statute_jil: Counter = Counter()
        for canon_s, case_id, court, case_date, auth_score, is_ref, holding_q, stance in conn.execute(
            """
            SELECT canonical_statute, case_id, court, case_date, authority_score,
                   is_reference_worthy, holding_quote, stance_cluster
            FROM judgment_issue_labels
            WHERE canonical_statute != ''
              AND is_substantive_holding = 1
              AND holding_quote != ''
              AND authority_score >= 70
            ORDER BY is_reference_worthy DESC, authority_score DESC, final_rank_score DESC
            """
        ):
            sk = catalog.resolve(canon_s, require_text=True)
            if not sk or per_statute_jil[sk] >= 12:
                continue
            cno = str(case_id or "").strip()
            hq = str(holding_q or "").strip()
            if not cno or _is_procedural_dismissal(cno, hq):
                continue
            r_date = resolve_real_date(case_date, cno)
            tier = int(round(float(auth_score or 70)))
            is_const = bool(_CONST_CASE_RE.search(cno))
            is_unif = is_const or bool(_UNIFICATION_CASE_RE.search(cno))
            if is_const:
                tier = max(tier, 100)
            elif is_unif:
                tier = max(tier, 95)
            per_statute_jil[sk] += 1
            timelines_raw[sk].append({
                "date": r_date,
                "case_no": cno,
                "authority_tier": tier,
                "outcome": str(stance or ""),
                "summary": _clean_holding_summary(hq, 200),
                "is_unification": is_unif,
                "is_constitutional": is_const,
                "source": "judgment_issue_labels",
            })
    finally:
        conn.close()

    # 8) legal_kg.db edges
    kg_conn = open_sqlite_ro(kg_db, timeout=30.0, use_ssd_mirror=True, row_factory=False)
    kg_valid_edges = 0
    kg_cross_law_edges = 0
    try:
        for src, dst, rel, weight, ev_cnt, sample_src in kg_conn.execute(
            "SELECT src, dst, relation, weight, evidence_count, sample_source FROM kg_edges"
        ):
            if rel not in KG_RELATION_LABELS:
                continue
            sk_src = catalog.resolve(src, require_text=True)
            sk_dst = catalog.resolve(dst, require_text=True)
            if not sk_src or not sk_dst or sk_src == sk_dst:
                continue
            kg_valid_edges += 1
            signals[sk_src]["kg_degree"] += 1
            ln_src, _ = split_statute_key(sk_src)
            ln_dst, _ = split_statute_key(sk_dst)
            if ln_src != ln_dst:
                kg_cross_law_edges += 1
            kg_out_edges[sk_src].append({
                "dst": sk_dst,
                "dst_law": ln_dst,
                "relation": rel,
                "weight": float(weight or 1.0),
                "evidence_count": int(ev_cnt or 1),
                "sample_source": str(sample_src or "").strip(),
            })
    finally:
        kg_conn.close()

    return {
        "signals": signals,
        "issues_by_statute": issues_by_statute,
        "timelines_raw": timelines_raw,
        "kg_out_edges": kg_out_edges,
        "kg_valid_edges": kg_valid_edges,
        "kg_cross_law_edges": kg_cross_law_edges,
    }


def _compute_frequency_score(statute_key: str, c: Counter) -> float:
    """
    平衡多訊號與 `log1p` 抑噪之司律考條頻率分數：
    - 強烈重視真實考題（exam_links）、評分標準（scoring_standards）、正規爭點（canonical_issues）、
      筆記覆蓋（note_chunks）與實質權威裁判（const_cases / ref_judgments / labels），
      避免單一高頻引用（例如憲法總綱條文）壟斷 Top 500。
    """
    ln, _ = split_statute_key(statute_key)
    exam_s = 14.0 * math.log1p(c["exam_links"]) + 0.55 * min(c["exam_links"], 60)
    rubric_s = 13.0 * math.log1p(c["scoring_standards"]) + 0.45 * min(c["scoring_standards"], 60)
    issue_s = 16.0 * math.log1p(c["canonical_issues"]) + 3.0 * min(c["canonical_issues"], 6)
    const_s = 12.0 * math.log1p(c["const_cases"])
    ref_s = 9.0 * math.log1p(c["ref_judgments"])
    label_s = 5.5 * math.log1p(c["labels"])
    note_s = 6.0 * math.log1p(c["note_chunks"])
    kg_s = 4.5 * math.log1p(c["kg_degree"])

    # 多維度覆蓋紅利（同時出現在考題/評分標準/實務/筆記的真核心條文加分）
    active_dims = sum(
        1
        for k in (
            "exam_links",
            "scoring_standards",
            "canonical_issues",
            "const_cases",
            "ref_judgments",
            "labels",
            "note_chunks",
            "kg_degree",
        )
        if c[k] > 0
    )
    breadth_bonus = active_dims * 3.5
    raw = exam_s + rubric_s + issue_s + const_s + ref_s + label_s + note_s + kg_s + breadth_bonus
    core_mult = 1.35 if (ln in CORE_BAR_EXAM_LAWS or normalize_canonical_law(ln, for_display=False) in CORE_BAR_EXAM_LAWS) else 1.0
    return round(raw * core_mult, 2)


def _select_top_statutes(signals: Dict[str, Counter], top_k: int = 500) -> List[Tuple[str, float]]:
    scored: List[Tuple[str, float]] = []
    for sk, cnt in signals.items():
        # 至少須有實質法學訊號（排除僅有單一 KG 邊而無任何考試/實務/筆記訊號的冷門條文）
        if (
            cnt["exam_links"]
            + cnt["scoring_standards"]
            + cnt["canonical_issues"]
            + cnt["const_cases"]
            + cnt["ref_judgments"]
            + cnt["labels"]
            + cnt["note_chunks"]
        ) <= 0:
            continue
        scored.append((sk, _compute_frequency_score(sk, cnt)))
    scored.sort(key=lambda x: (-x[1], x[0]))
    return scored[:top_k]


def _classify_timeline_stage(
    item: Dict[str, Any],
    newest_unif_date: str,
    has_divergence: bool,
) -> str:
    if item.get("is_constitutional"):
        return "憲法審查"
    if item.get("is_unification"):
        return "定調統一"
    dt = str(item.get("date") or "")
    tier = int(item.get("authority_tier") or 0)
    if newest_unif_date and dt and dt < newest_unif_date:
        if has_divergence and item.get("_stance_polarity") in ("affirm", "negate"):
            return "爭議分歧"
        return "早期見解"
    if tier >= 85 and item.get("source") in ("reference_judgments", "track1_llm"):
        return "參考價值"
    if dt and dt < "2010-01-01":
        return "早期見解"
    return "參考價值" if tier >= 85 else "爭議分歧"


def _build_evolution_timeline(
    statute_key: str,
    raw_items: List[Dict[str, Any]],
    track1_items: List[Dict[str, Any]],
    max_items: int = 12,
) -> List[Dict[str, Any]]:
    # 以正規化案號去重，保留權威度最高／資訊最完整者
    uniq: Dict[str, Dict[str, Any]] = {}
    for rec in raw_items:
        cno = str(rec.get("case_no") or "").strip()
        if not cno:
            continue
        nk = _norm_case_key(cno)
        prev = uniq.get(nk)
        rank = (
            int(rec.get("authority_tier") or 0),
            1 if rec.get("date") else 0,
            len(str(rec.get("summary") or "")),
        )
        if prev is None or rank > prev["_rank"]:
            cp = dict(rec)
            cp["_rank"] = rank
            uniq[nk] = cp

    # 合併 Track 1 LLM 精煉結果（若有）
    for t1 in track1_items:
        cno = str(t1.get("case_no") or "").strip()
        if not cno:
            continue
        nk = _norm_case_key(cno)
        t1_summary = str(t1.get("core_issue_one_liner") or "").strip()
        t1_stance = str(t1.get("stance_cluster_refined") or "").strip()
        if t1_stance == "程序不受理":
            continue
        t1_date = resolve_real_date(str(t1.get("case_date") or ""), cno)
        t1_tier = int(t1.get("authority_score") or 90)
        t1_sup = str(t1.get("opposing_or_superseded_view") or "").strip()
        is_const = bool(_CONST_CASE_RE.search(cno)) or t1_stance in ("合憲", "違憲", "限期失效")
        is_proposal = ("提案" in f"{cno} {t1_summary[:80]}") and ("大字" not in cno)
        is_unif = is_const or (bool(_UNIFICATION_CASE_RE.search(cno)) and not is_proposal)

        if nk in uniq:
            if t1_summary:
                uniq[nk]["summary"] = _clean_holding_summary(t1_summary, 200)
            if t1_date and (not uniq[nk].get("date") or (len(t1_date) == 10 and len(str(uniq[nk].get("date") or "")) < 10)):
                uniq[nk]["date"] = t1_date
            if t1_stance:
                uniq[nk]["outcome"] = t1_stance
            if t1_sup:
                uniq[nk]["opposing_or_superseded_view"] = _clean_holding_summary(t1_sup, 160)
            if t1.get("exam_application_template"):
                uniq[nk]["exam_application_template"] = _clean_holding_summary(
                    str(t1["exam_application_template"]), 200
                )
            if t1.get("source_backend") == "native_llm":
                uniq[nk]["_native_t1"] = True
            uniq[nk]["source"] = "track1_llm"
            uniq[nk]["is_unification"] = uniq[nk].get("is_unification") or is_unif
            uniq[nk]["is_constitutional"] = uniq[nk].get("is_constitutional") or is_const
        else:
            if not t1_summary:
                continue
            uniq[nk] = {
                "date": t1_date,
                "case_no": cno,
                "authority_tier": max(t1_tier, 100 if is_const else (95 if is_unif else 85)),
                "outcome": t1_stance,
                "summary": _clean_holding_summary(t1_summary, 200),
                "is_unification": is_unif,
                "is_constitutional": is_const,
                "source": "track1_llm",
                "_native_t1": (t1.get("source_backend") == "native_llm"),
                "opposing_or_superseded_view": _clean_holding_summary(t1_sup, 160) if t1_sup else "",
                "exam_application_template": _clean_holding_summary(
                    str(t1.get("exam_application_template") or ""), 200
                ),
            }

    if not uniq:
        return []

    items = list(uniq.values())
    # 判斷見解傾向以標示爭議分歧
    polarities: Set[str] = set()
    for it in items:
        blob = f"{it.get('outcome') or ''} {it.get('summary') or ''}"
        has_a = bool(_STANCE_AFFIRM_RE.search(blob))
        has_n = bool(_STANCE_NEGATE_RE.search(blob))
        if has_a and not has_n:
            it["_stance_polarity"] = "affirm"
            polarities.add("affirm")
        elif has_n and not has_a:
            it["_stance_polarity"] = "negate"
            polarities.add("negate")
        else:
            it["_stance_polarity"] = "neutral"
    has_divergence = ("affirm" in polarities and "negate" in polarities)

    # 先挑出代表性高權威＋跨時期節點（最多 max_items 筆）
    items.sort(key=_chron_sort_key)
    if len(items) > max_items:
        # 優先保留所有憲法審查、大法庭/決議與 Track 1，再補齊最早與最新具參考價值裁判
        must = [x for x in items if x.get("_native_t1") or x.get("is_constitutional") or x.get("is_unification") or x.get("source") == "track1_llm"]
        must.sort(key=lambda x: (0 if x.get("_native_t1") else 1, -int(x.get("authority_tier") or 0), x.get("date") or "9999"), reverse=False)
        selected_keys: Set[str] = set()
        picked: List[Dict[str, Any]] = []
        for x in must[: max_items - 2]:
            nk = _norm_case_key(x["case_no"])
            if nk not in selected_keys:
                selected_keys.add(nk)
                picked.append(x)
        # 補最早與最新
        dated = [x for x in items if x.get("date")]
        for edge_x in (dated[:1] + dated[-2:] if dated else []):
            nk = _norm_case_key(edge_x["case_no"])
            if nk not in selected_keys and len(picked) < max_items:
                selected_keys.add(nk)
                picked.append(edge_x)
        # 再補剩餘權威高者
        rest = sorted(items, key=lambda x: (-int(x.get("authority_tier") or 0), x.get("date") or ""))
        for x in rest:
            if len(picked) >= max_items:
                break
            nk = _norm_case_key(x["case_no"])
            if nk not in selected_keys:
                selected_keys.add(nk)
                picked.append(x)
        items = sorted(picked, key=_chron_sort_key)

    unifs = [
        x
        for x in items
        if (x.get("is_unification") or x.get("is_constitutional")) and x.get("date")
    ]
    unifs.sort(key=lambda x: (x["date"], int(x.get("authority_tier") or 0)), reverse=True)
    newest_unif = unifs[0] if unifs else None
    newest_unif_date = newest_unif["date"] if newest_unif else ""

    out: List[Dict[str, Any]] = []
    for it in items:
        cno = str(it.get("case_no") or "").strip()
        dt = str(it.get("date") or "").strip()
        summary = str(it.get("summary") or "").strip()
        stage = _classify_timeline_stage(it, newest_unif_date, has_divergence)

        is_sup = False
        sup_by = ""
        if newest_unif and _norm_case_key(cno) != _norm_case_key(newest_unif["case_no"]):
            if dt and newest_unif_date and dt < newest_unif_date and not it.get("is_constitutional"):
                # 僅於早於較新統一見解節點且屬較早一般裁判／舊決議時標警
                if int(it.get("authority_tier") or 0) <= int(newest_unif.get("authority_tier") or 0):
                    is_sup = True
                    sup_by = f"{newest_unif['case_no']} ({newest_unif_date})"
        if _SUPERSEDED_TEXT_RE.search(summary) and not is_sup:
            # 「宣告違憲／不再援用／變更見解」本身具變更警示意義
            if any(k in summary for k in ("不再援用", "變更", "停止適用")):
                is_sup = True
                sup_by = sup_by or "見裁判要旨變更／不再援用說明"
        for shift in _LANDMARK_SHIFTS:
            if shift["old_pattern"] in f"{cno} {summary}" and any(
                kw in f"{statute_key} {cno} {summary}" for kw in shift["keywords"]
            ):
                if _norm_case_key(cno) != _norm_case_key(shift["new_case"]):
                    is_sup = True
                    sup_by = f"{shift['new_case']} ({shift['new_date']})"

        entry: Dict[str, Any] = {
            "date": dt,
            "case_no": cno,
            "authority_tier": int(it.get("authority_tier") or 0),
            "stage": stage,
            "summary": summary,
            "is_superseded_alert": bool(is_sup),
        }
        if sup_by:
            entry["superseded_by"] = sup_by
        entry["source"] = str(it.get("source") or "")
        if it.get("opposing_or_superseded_view"):
            entry["opposing_or_superseded_view"] = it["opposing_or_superseded_view"]
        if it.get("exam_application_template"):
            entry["exam_application_template"] = it["exam_application_template"]
        out.append(entry)
    return out


def _build_kg_links(
    statute_key: str,
    law_name: str,
    subject: str,
    edges: List[Dict[str, Any]],
    catalog: FastGroundedCatalog,
    curated_cross_links: Optional[List[Dict[str, Any]]] = None,
    max_same: int = 8,
    max_cross: int = 10,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    same_best: Dict[str, Dict[str, Any]] = {}
    cross_best: Dict[str, Dict[str, Any]] = {}

    # 1) 優先放入人工／native_llm 核定且通過白名單驗證之跨法典連動
    for cl in curated_cross_links or []:
        tgt = catalog.resolve(str(cl.get("target_statute_key") or ""), require_text=True)
        if not tgt or tgt == statute_key:
            continue
        t_law, _ = split_statute_key(tgt)
        if t_law == law_name:
            continue
        t_subj = infer_subject(t_law)
        cross_best[tgt] = {
            "target_statute_key": tgt,
            "target_law_name": t_law,
            "target_subject": t_subj,
            "link_pair": f"{subject}↔{t_subj}" if subject != t_subj else f"{law_name}↔{t_law}",
            "relation": str(cl.get("relation") or "CURATED_LINK"),
            "relation_label": KG_RELATION_LABELS.get(str(cl.get("relation") or "CURATED_LINK"), "核心跨法典連動"),
            "weight": float(cl.get("weight") or 5.0),
            "evidence_count": int(cl.get("evidence_count") or 1),
            "sample_source": str(cl.get("sample_source") or "native_llm_curated"),
            "note": str(cl.get("note") or ""),
        }

    # 2) 彙整真實 legal_kg.db 邊
    for e in edges:
        tgt = e["dst"]
        t_law = e["dst_law"]
        rel = e["relation"]
        prio = KG_RELATION_PRIORITY.get(rel, 9)
        w = float(e["weight"])
        ev = int(e["evidence_count"])
        sort_tuple = (prio, -w, -ev)

        if t_law == law_name:
            prev = same_best.get(tgt)
            if prev is None or sort_tuple < prev["_sort"]:
                same_best[tgt] = {
                    "statute_key": tgt,
                    "relation": rel,
                    "relation_label": KG_RELATION_LABELS.get(rel, rel),
                    "weight": round(w, 2),
                    "evidence_count": ev,
                    "note": str(e.get("sample_source") or "")[:80],
                    "_sort": sort_tuple,
                }
        else:
            t_subj = infer_subject(t_law)
            # 核心法典目標加權排序，讓跨法典連結更貼近司律考點
            core_pen = 0 if (t_law in CORE_BAR_EXAM_LAWS or normalize_canonical_law(t_law, for_display=False) in CORE_BAR_EXAM_LAWS) else 1
            cross_sort = (core_pen, prio, -w, -ev)
            prev = cross_best.get(tgt)
            if prev is None:
                cross_best[tgt] = {
                    "target_statute_key": tgt,
                    "target_law_name": t_law,
                    "target_subject": t_subj,
                    "link_pair": f"{subject}↔{t_subj}" if subject != t_subj else f"{law_name}↔{t_law}",
                    "relation": rel,
                    "relation_label": KG_RELATION_LABELS.get(rel, rel),
                    "weight": round(w, 2),
                    "evidence_count": ev,
                    "sample_source": str(e.get("sample_source") or "")[:120],
                    "note": f"{law_name}與{t_law}具{KG_RELATION_LABELS.get(rel, rel)}關聯",
                    "_sort": cross_sort,
                }
            elif "_sort" in prev and cross_sort < prev["_sort"]:
                cross_best[tgt].update({
                    "relation": rel,
                    "relation_label": KG_RELATION_LABELS.get(rel, rel),
                    "weight": round(w, 2),
                    "evidence_count": ev,
                    "sample_source": str(e.get("sample_source") or "")[:120],
                    "note": f"{law_name}與{t_law}具{KG_RELATION_LABELS.get(rel, rel)}關聯",
                    "_sort": cross_sort,
                })

    same_list = sorted(same_best.values(), key=lambda x: x.get("_sort", (99, 0, 0)))[:max_same]
    for it in same_list:
        it.pop("_sort", None)

    cross_list = sorted(cross_best.values(), key=lambda x: x.get("_sort", (-1, 0, 0, 0)))[:max_cross]
    for it in cross_list:
        it.pop("_sort", None)

    return same_list, cross_list


def verify_tree_groundedness(record: Dict[str, Any], catalog: FastGroundedCatalog) -> Tuple[bool, List[str]]:
    """嚴格查驗單筆體系樹中所有條文鍵是否 100% 實存于 ChLaw.json 且有現行條文全文。"""
    bad: List[str] = []
    root_k = str(record.get("statute_key") or "")
    if not catalog.resolve(root_k, require_text=True):
        bad.append(f"root:{root_k}")
    rt = record.get("requirement_tree") or {}
    for section in ("primary_claim_or_rule", "defenses_and_exceptions"):
        for node in rt.get(section) or []:
            for ref in node.get("statute_refs") or []:
                if not catalog.resolve(str(ref), require_text=True):
                    bad.append(f"{section}:{ref}")
    for rel in rt.get("concurrence_and_related") or []:
        rk = str(rel.get("statute_key") or "")
        if not catalog.resolve(rk, require_text=True):
            bad.append(f"concurrence:{rk}")
    for cl in rt.get("cross_code_links") or []:
        ck = str(cl.get("target_statute_key") or "")
        if not catalog.resolve(ck, require_text=True):
            bad.append(f"cross_code:{ck}")
    return (len(bad) == 0, bad)


def _sanitize_override_nodes(
    raw_nodes: Sequence[Dict[str, Any]],
    self_key: str,
    catalog: FastGroundedCatalog,
) -> List[Dict[str, Any]]:
    cleaned: List[Dict[str, Any]] = []
    for n in raw_nodes or []:
        if not isinstance(n, dict):
            continue
        title = str(n.get("node") or "").strip()
        detail = str(n.get("detail") or "").strip()
        if not title or not detail:
            continue
        valid_refs = []
        for r in n.get("statute_refs") or [self_key]:
            cs = catalog.resolve(str(r), require_text=True)
            if cs and cs not in valid_refs:
                valid_refs.append(cs)
        if not valid_refs:
            valid_refs = [self_key]
        cleaned.append({
            "node": title,
            "basis": str(n.get("basis") or self_key).strip(),
            "detail": detail,
            "statute_refs": valid_refs[:6],
        })
    return cleaned


def build_statute_system_trees(
    *,
    top_k: int = 500,
    idx_db_path: Optional[Path] = None,
    kg_db_path: Optional[Path] = None,
    chlaw_path: Optional[Path] = None,
    track1_path: Optional[Path] = None,
    track3_path: Optional[Path] = None,
    overrides_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    write_outputs: bool = True,
) -> Dict[str, Any]:
    t0 = time.time()
    idx_db = Path(idx_db_path) if idx_db_path else Path(DATA_DIR) / "statute_issue_index.db"
    kg_db = Path(kg_db_path) if kg_db_path else Path(DATA_DIR) / "legal_kg.db"
    out_dir = Path(output_dir) if output_dir else DEFAULT_OUTPUT_DIR

    catalog = FastGroundedCatalog(chlaw_path=chlaw_path)
    collected = _collect_all_data_and_signals(idx_db, kg_db, catalog)
    track1_by_statute, track1_loaded = _load_track1_insights(track1_path, catalog)
    track3_by_statute, track3_loaded = _load_track3_pitfalls(track3_path, catalog)
    overrides = _load_native_overrides(overrides_path)

    signals = collected["signals"]
    issues_by_statute = collected["issues_by_statute"]
    timelines_raw = collected["timelines_raw"]
    kg_out_edges = collected["kg_out_edges"]

    top_statutes = _select_top_statutes(signals, top_k=top_k)

    records: List[Dict[str, Any]] = []
    subj_counter: Counter = Counter()
    law_counter: Counter = Counter()
    backend_counter: Counter = Counter()
    link_pair_counter: Counter = Counter()
    total_cross_edges = 0
    total_same_edges = 0
    total_timeline_entries = 0
    statutes_with_timeline = 0
    statutes_with_cross_links = 0
    statutes_with_superseded = 0
    grounded_pass = 0
    grounded_failures: List[Dict[str, Any]] = []
    track1_enriched_statutes = 0

    for rank_idx, (sk, freq_score) in enumerate(top_statutes, 1):
        law_name, article_no = split_statute_key(sk)
        official_law_name = normalize_canonical_law(law_name, for_display=False)
        subject = infer_subject(law_name)
        art_text = catalog.get_text(law_name, article_no)
        cnt = signals[sk]
        issues = issues_by_statute.get(sk, [])
        t1_items = track1_by_statute.get(sk, [])
        t3_items = track3_by_statute.get(sk, [])
        if t1_items:
            track1_enriched_statutes += 1

        ov = overrides.get(sk)
        source_backend = "kg_graph_synth"
        curated_cross: Optional[List[Dict[str, Any]]] = None

        if ov:
            source_backend = "native_llm"
            prim_nodes = _sanitize_override_nodes(ov.get("primary_claim_or_rule") or [], sk, catalog)
            def_nodes = _sanitize_override_nodes(ov.get("defenses_and_exceptions") or [], sk, catalog)
            auto_prim, auto_def = _extract_statutory_nodes(
                sk, law_name, article_no, subject, art_text, issues, catalog,
                track1_items=t1_items, track3_pitfalls=t3_items,
            )
            if not prim_nodes:
                prim_nodes = auto_prim
            if not def_nodes:
                def_nodes = auto_def
            curated_cross = ov.get("cross_code_links") or []
            curated_conc = ov.get("concurrence_and_related") or []
        else:
            prim_nodes, def_nodes = _extract_statutory_nodes(
                sk, law_name, article_no, subject, art_text, issues, catalog,
                track1_items=t1_items, track3_pitfalls=t3_items,
            )
            curated_conc = []

        same_links, cross_links = _build_kg_links(
            sk,
            law_name,
            subject,
            kg_out_edges.get(sk, []),
            catalog,
            curated_cross_links=curated_cross,
        )

        # 若 native_llm 提供同法典競合／準用註記，優先合併（仍經嚴格白名單驗證）
        if curated_conc:
            existing_same = {x["statute_key"]: x for x in same_links}
            merged_same: List[Dict[str, Any]] = []
            seen_s: Set[str] = set()
            for cc in curated_conc:
                ck = catalog.resolve(str(cc.get("statute_key") or ""), require_text=True)
                if not ck or ck == sk or ck in seen_s:
                    continue
                seen_s.add(ck)
                base_ev = existing_same.get(ck, {})
                merged_same.append({
                    "statute_key": ck,
                    "relation": str(cc.get("relation") or base_ev.get("relation") or "CURATED_CONCURRENCE"),
                    "relation_label": str(cc.get("relation_label") or base_ev.get("relation_label") or "競合／相關條文"),
                    "weight": float(base_ev.get("weight") or cc.get("weight") or 5.0),
                    "evidence_count": int(base_ev.get("evidence_count") or 1),
                    "note": str(cc.get("note") or base_ev.get("note") or ""),
                })
            for x in same_links:
                if x["statute_key"] not in seen_s and len(merged_same) < 8:
                    seen_s.add(x["statute_key"])
                    merged_same.append(x)
            same_links = merged_same[:8]

        timeline = _build_evolution_timeline(
            sk,
            timelines_raw.get(sk, []),
            t1_items,
            max_items=12,
        )

        record: Dict[str, Any] = {
            "rank": rank_idx,
            "statute_key": sk,
            "law_name": law_name,
            "official_law_name": official_law_name,
            "article_no": article_no,
            "subject": subject,
            "frequency_score": freq_score,
            "signal_breakdown": {
                "exam_links": int(cnt["exam_links"]),
                "scoring_standards": int(cnt["scoring_standards"]),
                "ref_judgments": int(cnt["ref_judgments"]),
                "labels": int(cnt["labels"]),
                "kg_degree": int(cnt["kg_degree"]),
                "note_chunks": int(cnt["note_chunks"]),
                "const_cases": int(cnt["const_cases"]),
                "canonical_issues": int(cnt["canonical_issues"]),
            },
            "article_excerpt": make_article_excerpt(art_text, max_chars=300),
            "requirement_tree": {
                "primary_claim_or_rule": prim_nodes,
                "defenses_and_exceptions": def_nodes,
                "concurrence_and_related": same_links,
                "cross_code_links": cross_links,
            },
            "evolution_timeline": timeline,
            "grounded_ok": False,
            "source_backend": source_backend,
        }
        g_ok, g_bad = verify_tree_groundedness(record, catalog)
        record["grounded_ok"] = g_ok
        if g_ok:
            grounded_pass += 1
        else:
            grounded_failures.append({"statute_key": sk, "errors": g_bad})

        subj_counter[subject] += 1
        law_counter[law_name] += 1
        backend_counter[source_backend] += 1
        total_same_edges += len(same_links)
        total_cross_edges += len(cross_links)
        if cross_links:
            statutes_with_cross_links += 1
            for cl in cross_links:
                link_pair_counter[cl["link_pair"]] += 1
        if timeline:
            statutes_with_timeline += 1
            total_timeline_entries += len(timeline)
            if any(ev.get("is_superseded_alert") for ev in timeline):
                statutes_with_superseded += 1

        records.append(record)

    # 挑選 3 筆具代表性且跨不同法域之豐富範本
    sample_trees: List[Dict[str, Any]] = []
    seen_sample_subj: Set[str] = set()
    preferred_samples = ("民法第184條", "刑法第23條", "中華民國憲法第16條", "民事訴訟法第255條", "行政程序法第92條")
    by_key = {r["statute_key"]: r for r in records}
    for pk in preferred_samples:
        if pk in by_key and by_key[pk]["subject"] not in seen_sample_subj:
            sample_trees.append(by_key[pk])
            seen_sample_subj.add(by_key[pk]["subject"])
        if len(sample_trees) >= 3:
            break
    if len(sample_trees) < 3:
        for r in records:
            if r["statute_key"] not in {s["statute_key"] for s in sample_trees} and r["evolution_timeline"] and r["requirement_tree"]["cross_code_links"]:
                sample_trees.append(r)
            if len(sample_trees) >= 3:
                break

    total_n = len(records)
    summary: Dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": round(time.time() - t0, 2),
        "total_trees": total_n,
        "target_top_k": top_k,
        "catalog_stats": catalog.get_stats(),
        "candidate_statutes_with_signals": len(signals),
        "kg_valid_statute_edges": collected["kg_valid_edges"],
        "kg_cross_law_edges_scanned": collected["kg_cross_law_edges"],
        "track1_enrichment": {
            "path": str(Path(track1_path) if track1_path else DEFAULT_TRACK1_PATH),
            "insights_loaded": track1_loaded,
            "statutes_enriched": track1_enriched_statutes,
        },
        "track3_enrichment": {
            "path": str(Path(track3_path) if track3_path else DEFAULT_TRACK3_PATH),
            "rubrics_loaded": track3_loaded,
            "statutes_with_pitfalls": len(track3_by_statute),
        },
        "tree_completeness": {
            "empty_primary_count": sum(1 for r in records if not r["requirement_tree"]["primary_claim_or_rule"]),
            "empty_defense_count": sum(1 for r in records if not r["requirement_tree"]["defenses_and_exceptions"]),
        },
        "source_backend_distribution": dict(backend_counter),
        "subject_distribution": dict(subj_counter.most_common()),
        "top_laws_distribution": dict(law_counter.most_common(30)),
        "cross_code_stats": {
            "statutes_with_cross_code_links": statutes_with_cross_links,
            "coverage_pct": round(100.0 * statutes_with_cross_links / max(1, total_n), 2),
            "total_cross_code_links": total_cross_edges,
            "total_same_code_links": total_same_edges,
            "avg_cross_code_links_per_statute": round(total_cross_edges / max(1, total_n), 2),
            "top_link_pairs": dict(link_pair_counter.most_common(20)),
        },
        "timeline_coverage": {
            "statutes_with_timeline": statutes_with_timeline,
            "coverage_pct": round(100.0 * statutes_with_timeline / max(1, total_n), 2),
            "total_timeline_entries": total_timeline_entries,
            "avg_entries_per_statute": round(total_timeline_entries / max(1, total_n), 2),
            "statutes_with_superseded_alert": statutes_with_superseded,
        },
        "groundedness": {
            "grounded_ok_count": grounded_pass,
            "grounded_fail_count": len(grounded_failures),
            "grounded_pct": round(100.0 * grounded_pass / max(1, total_n), 2),
            "failures_sample": grounded_failures[:5],
        },
        "sample_trees": sample_trees,
    }

    if write_outputs:
        out_dir.mkdir(parents=True, exist_ok=True)
        jsonl_p = out_dir / "statute_system_trees.jsonl"
        summary_p = out_dir / "summary.json"
        with open(jsonl_p, "w", encoding="utf-8", newline="\n") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        with open(summary_p, "w", encoding="utf-8", newline="\n") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
        logger.info("Wrote %d trees to %s and summary to %s", total_n, jsonl_p, summary_p)

    return {"records": records, "summary": summary}


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Build Top 500 Grounded Statute System Trees (Track 5)")
    parser.add_argument("--top-k", type=int, default=500, help="Number of top statutes to build (default: 500)")
    parser.add_argument("--track1-path", type=str, default=None, help="Optional Track 1 refined_judgment_insights.jsonl")
    parser.add_argument("--track3-path", type=str, default=None, help="Optional Track 3 distilled_exam_rubrics.jsonl")
    parser.add_argument("--overrides-path", type=str, default=None, help="Optional native_llm_overrides.json")
    parser.add_argument("--output-dir", type=str, default=None, help="Output directory (default: data/llm_enrichment/track5_systree)")
    args = parser.parse_args(argv)

    res = build_statute_system_trees(
        top_k=args.top_k,
        track1_path=Path(args.track1_path) if args.track1_path else None,
        track3_path=Path(args.track3_path) if args.track3_path else None,
        overrides_path=Path(args.overrides_path) if args.overrides_path else None,
        output_dir=Path(args.output_dir) if args.output_dir else None,
        write_outputs=True,
    )
    sm = res["summary"]
    print(json.dumps({
        "total_trees": sm["total_trees"],
        "elapsed_seconds": sm["elapsed_seconds"],
        "groundedness": sm["groundedness"],
        "subject_distribution": sm["subject_distribution"],
        "source_backend_distribution": sm["source_backend_distribution"],
        "cross_code_stats": sm["cross_code_stats"],
        "timeline_coverage": sm["timeline_coverage"],
        "track1_enrichment": sm["track1_enrichment"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
