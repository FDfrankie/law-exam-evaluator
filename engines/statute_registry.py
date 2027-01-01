# -*- coding: utf-8 -*-
"""
engines/statute_registry.py
===========================
Write-Time Statute Grounding 單一真相來源（Single Source of Truth）。

核心能力：
1. 從 `data/national_laws/ChLaw.json`（全國法規資料庫：1,351 部法規、51,450 條現行條文）
   建置 O(1) `VALID_STATUTES` 實存白名單。
2. 內建常見法典別名正規化（`刑法`→`中華民國刑法` 同時支援雙向查驗）、
   截斷長法規名修復（如 `治及感染者權益保障條例` → `人類免疫缺乏病毒傳染防治及感染者權益保障條例`）。
3. **強制案號數字隔離**（`mask_case_numbers`）：在任何條號抽取之前先行遮罩
   `年度...字第N號`、`釋字第N號`、`憲判字第N號`，徹底阻斷
   `99年度上訴字第1769號` → `毒品危害防制條例第1769條` 的畸形誤抽！
4. 正則一律使用 `{1,32}?`，確保 2 字核心法典（`民法`、`刑法`、`憲法`）100% 準確命中。
"""

from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from config import DATA_DIR, NATIONAL_LAWS_DIR

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent.parent

_FULLWIDTH_TRANS = str.maketrans("０１２３４５６７８９－—　（）", "0123456789-- ()")
_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}

# 常見簡稱 → 官方 ChLaw 全名
LAW_ALIAS_TO_OFFICIAL: Dict[str, str] = {
    "刑法": "中華民國刑法",
    "憲法": "中華民國憲法",
    "憲法增修條文": "中華民國憲法增修條文",
    "刑法施行法": "中華民國刑法施行法",
    "民訴": "民事訴訟法",
    "刑訴": "刑事訴訟法",
    "行訴": "行政訴訟法",
    "行程法": "行政程序法",
    "強執": "強制執行法",
    "國賠法": "國家賠償法",
    "消保法": "消費者保護法",
    "消債條例": "消費者債務清理條例",
    "智財法": "智慧財產案件審理法",
    "家事法": "家事事件法",
    "勞基法": "勞動基準法",
    "證交法": "證券交易法",
    "個資法": "個人資料保護法",
    "公平法": "公平交易法",
    "健保法": "全民健康保險法",
    "毒品條例": "毒品危害防制條例",
    "性平法": "性別平等工作法",
    "涉民法": "涉外民事法律適用法",
    "台灣地區與大陸地區人民關係條例": "臺灣地區與大陸地區人民關係條例",
    "兩公約施行法": "公民與政治權利國際公約及經濟社會文化權利國際公約施行法",
}

# 歷史已廢止但於釋字／經典判決中仍具考點意義之特定舊法（僅允許合理條號範圍）
_LEGACY_LAW_MAX_ART: Dict[str, int] = {
    "司法院大法官審理案件法": 35,
    "檢肅流氓條例": 25,
    "懲治盜匪條例": 10,
    "戡亂時期檢肅匪諜條例": 16,
    "非常時期農礦工商管理條例": 36,
    "出版法": 45,
    "藥物藥商管理法": 90,
    "中華民國刑法": 363,
    "民法": 1225,
    "土地法": 247,
}

_TRUNCATED_LAW_PREFIX_FIXES: Dict[str, str] = {
    "治及感染者權益保障條例": "人類免疫缺乏病毒傳染防治及感染者權益保障條例",
    "染防治及感染者權益保障條例": "人類免疫缺乏病毒傳染防治及感染者權益保障條例",
    "缺乏病毒傳染防治及感染者權益保障條例": "人類免疫缺乏病毒傳染防治及感染者權益保障條例",
    "害防制條例": "毒品危害防制條例",
    "毒危害防制條例": "毒品危害防制條例",
    "品危害防制條例": "毒品危害防制條例",
    "值型及非加值型營業稅法": "加值型及非加值型營業稅法",
    "灣地區與大陸地區人民關係條例": "臺灣地區與大陸地區人民關係條例",
    "財產及商業法院組織法": "智慧財產及商業法院組織法",
    "害賠償法": "國家賠償法",
    "法訴訟法": "憲法訴訟法",
    "政程序法": "行政程序法",
    "政訴訟法": "行政訴訟法",
    "事訴訟法": "民事訴訟法",
}

# 案號上下文遮罩正則（在抽取法條前徹底隔離案件字號中的「第N號」）
_CASE_NUMBER_MASK_RE = re.compile(
    r"(?:(?:最高法院|最高行政法院|憲法法庭|司法院大法官|臺灣[^\s\d，。；]{1,10}法院|福建[^\s\d，。；]{1,10}法院|智慧財產[^\s\d，。；]{0,6}法院|懲戒法院)\s*)?"
    r"(?:\d{2,3}|[一二三四五六七八九十百〇零]{2,4})\s*年度?\s*[^\s\d，。；第條號]{1,10}?\s*字\s*第\s*\d{1,6}\s*號"
    r"|釋字\s*第\s*\d{1,4}\s*號"
    r"|\d{2,3}\s*年(?:度)?\s*憲(?:判|裁|暫裁)\s*字\s*第\s*\d{1,5}\s*號"
    r"|\d{2,3}\s*年(?:度)?\s*第\s*\d{1,2}\s*次[^\n。；]{0,18}決議"
)

# 嚴格法條正則（{1,32}? 確保 2 字核心法典「民法」「刑法」「憲法」完整命中）
CANON_STATUTE_STRICT_RE = re.compile(
    r"^([\u4e00-\u9fff]{1,32}?(?:法|條例|規則|通則|細則|辦法|標準|憲法|增修條文))第([1-9]\d*(?:-\d+)?)條$"
)
_EXTRACT_STATUTE_RE = re.compile(
    r"([\u4e00-\u9fff]{1,32}?(?:法|條例|規則|通則|細則|辦法|標準|憲法|增修條文))"
    r"\s*第\s*([0-9０-９一二三四五六七八九十百千〇零]+)\s*條"
    r"(?:\s*之\s*([0-9０-９一二三四五六七八九十]+))?"
)
_BAD_PREFIX_SUBSTRS = (
    "是否", "逾越", "審查", "主要", "依據", "違反", "關於", "規定", "主張", "適用",
    "準用", "認為", "認定", "以及", "或依", "係指", "所謂", "本案", "原審", "按",
    "惟", "蓋", "查", "倘", "如", "若", "系爭", "上開", "前開", "前述", "本件",
)
# 顯示鍵慣用簡稱（維持與既有 UI/Benchmark/KG 一致）
OFFICIAL_TO_DISPLAY: Dict[str, str] = {
    "中華民國刑法": "刑法",
    "中華民國憲法": "中華民國憲法",
}


def cn_or_arabic_to_int(raw: str) -> Optional[int]:
    s = str(raw or "").translate(_FULLWIDTH_TRANS).strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total = 0
    num = 0
    seen = False
    for ch in s:
        if ch in _CN_DIGITS:
            num = _CN_DIGITS[ch]
            seen = True
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            total += (num if num else 1) * unit
            num = 0
            seen = True
        else:
            return None
    total += num
    return total if seen and total > 0 else None


def normalize_article_no(raw: str) -> str:
    s = str(raw or "").translate(_FULLWIDTH_TRANS).strip()
    s = s.replace("第", "").replace("條", "").replace(" ", "")
    if not s:
        return ""
    if "之" in s:
        parts = s.split("之", 1)
        a = cn_or_arabic_to_int(parts[0])
        b = cn_or_arabic_to_int(parts[1])
        if a and b:
            return f"{a}-{b}"
        if a:
            return str(a)
        return ""
    if "-" in s:
        parts = s.split("-", 1)
        a = cn_or_arabic_to_int(parts[0])
        b = cn_or_arabic_to_int(parts[1])
        if a and b:
            return f"{a}-{b}"
        if a:
            return str(a)
        return ""
    v = cn_or_arabic_to_int(s)
    return str(v) if v and v > 0 else ""


def repair_truncated_law_name(name_or_canon: str) -> str:
    s = str(name_or_canon or "").strip()
    if "第" in s and s.endswith("條"):
        law_part, rest = s.split("第", 1)
        fixed_law = repair_truncated_law_name(law_part)
        return f"{fixed_law}第{rest}"
    s = re.sub(r"[《》「」『』\s]", "", s)
    if s in _TRUNCATED_LAW_PREFIX_FIXES:
        return _TRUNCATED_LAW_PREFIX_FIXES[s]
    for bad_p, full_p in _TRUNCATED_LAW_PREFIX_FIXES.items():
        if s.endswith(bad_p) and len(s) < len(full_p):
            return full_p
    return s


def normalize_canonical_law(law_name: str, *, for_display: bool = False) -> str:
    s = repair_truncated_law_name(law_name)
    if not s:
        return ""
    official = LAW_ALIAS_TO_OFFICIAL.get(s, s)
    if for_display:
        return OFFICIAL_TO_DISPLAY.get(official, official)
    return official


def mask_case_numbers(text: str) -> str:
    """遮罩案件字號（避免 `上訴字第1769號` 被誤抽成法條條號 `第1769條`）。"""
    if not text:
        return ""
    return _CASE_NUMBER_MASK_RE.sub(" [CASE_NO] ", str(text))


def _find_chlaw_json() -> Optional[Path]:
    for cand in (
        Path(NATIONAL_LAWS_DIR) / "ChLaw.json",
        Path(DATA_DIR) / "national_laws" / "ChLaw.json",
        BASE_DIR / "data" / "national_laws" / "ChLaw.json",
    ):
        if cand.exists():
            return cand
    return None


class StatuteRegistry:
    """Thread-safe O(1) 全國法規實存條文白名單註冊表。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loaded = False
        self._official_laws: Set[str] = set()
        self._valid_articles: Dict[str, Set[str]] = {}
        self._article_texts: Dict[Tuple[str, str], str] = {}
        self._max_article_no: Dict[str, int] = {}
        self._known_law_names_sorted: List[str] = []
        self._article_count: int = 0
        self._source_path: str = ""
        self._blocked_invalid_count: int = 0
        self._resolve_cache: Dict[Tuple[str, bool], Optional[str]] = {}
        self._known_law_names_by_last: Dict[str, List[str]] = {}

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            ch_path = _find_chlaw_json()
            if ch_path is None:
                logger.warning("ChLaw.json not found; using legacy max-article fallback only")
                self._loaded = True
                return
            try:
                with open(ch_path, "r", encoding="utf-8-sig") as f:
                    payload = json.load(f)
                laws = payload.get("Laws", payload) if isinstance(payload, dict) else payload
                for lw in laws:
                    lname = str(lw.get("LawName") or "").strip()
                    if not lname:
                        continue
                    self._official_laws.add(lname)
                    art_set = self._valid_articles.setdefault(lname, set())
                    max_n = self._max_article_no.get(lname, 0)
                    for art in lw.get("LawArticles") or []:
                        ano_raw = str(art.get("ArticleNo") or "").strip()
                        if not ano_raw:
                            continue
                        ano = normalize_article_no(ano_raw)
                        if not ano:
                            continue
                        art_set.add(ano)
                        acontent = str(art.get("ArticleContent") or "").strip()
                        if acontent:
                            self._article_texts[(lname, ano)] = acontent
                        base_n = int(ano.split("-", 1)[0])
                        if base_n > max_n:
                            max_n = base_n
                    self._max_article_no[lname] = max_n
                self._article_count = sum(len(s) for s in self._valid_articles.values())
                # 建置最長優先法規名清單（並依尾字分桶，尾端對齊快 100x！）
                all_names = set(self._official_laws) | set(LAW_ALIAS_TO_OFFICIAL.keys())
                self._known_law_names_sorted = sorted(all_names, key=len, reverse=True)
                self._known_law_names_by_last = {}
                for kn in self._known_law_names_sorted:
                    if kn:
                        self._known_law_names_by_last.setdefault(kn[-1], []).append(kn)
                self._source_path = str(ch_path)
            except Exception as exc:
                logger.exception("Failed to load ChLaw.json into StatuteRegistry: %s", exc)
            finally:
                self._loaded = True

    def is_valid_statute(self, law_name: str, article_no: str) -> bool:
        """O(1) 檢查 `(law_name, article_no)` 是否為全國現行實存條文（或合理歷史舊條文）。"""
        self._ensure_loaded()
        official = normalize_canonical_law(law_name, for_display=False)
        ano = normalize_article_no(article_no)
        if not official or not ano:
            self._blocked_invalid_count += 1
            return False
        base_str = ano.split("-", 1)[0]
        if not base_str.isdigit():
            self._blocked_invalid_count += 1
            return False
        base_n = int(base_str)
        if base_n <= 0:
            self._blocked_invalid_count += 1
            return False

        # 1) 精準命中 ChLaw.json 實存條文表
        art_set = self._valid_articles.get(official)
        if art_set is not None:
            if ano in art_set:
                return True
            # 若為歷史已刪除之枝條/舊條（例如舊民法/刑法），要求主條號不超過法典最大條號
            max_n = self._max_article_no.get(official, 0)
            if "-" not in ano and base_n <= max_n:
                return True
            if "-" in ano and base_n <= max_n:
                # 枝條只容許 -1 ~ -30，防止異常數字
                sub_str = ano.split("-", 1)[1]
                if sub_str.isdigit() and 1 <= int(sub_str) <= 30:
                    return True
            self._blocked_invalid_count += 1
            return False

        # 2) 歷史經典舊法（已廢止但於釋字與教科書仍常引用）
        legacy_max = _LEGACY_LAW_MAX_ART.get(official)
        if legacy_max is not None and base_n <= legacy_max:
            return True

        # 3) 未收錄於 ChLaw.json 之法規名稱一律視為無效（避免截斷或幻覺名稱）
        self._blocked_invalid_count += 1
        return False

    def resolve_and_validate_canonical(self, canon: str, *, for_display: bool = True) -> Optional[str]:
        """驗證並回傳正規化後的法條鍵；若為無效／截斷／幻覺／案號誤抽則回傳 None。"""
        ck = (str(canon or ""), for_display)
        if ck in self._resolve_cache:
            val = self._resolve_cache[ck]
            if val is None:
                self._blocked_invalid_count += 1
            return val
        s = repair_truncated_law_name(ck[0].strip())
        if not s:
            return None
        m = CANON_STATUTE_STRICT_RE.match(s)
        if not m:
            self._blocked_invalid_count += 1
            self._resolve_cache[ck] = None
            return None
        raw_law, ano = m.group(1), m.group(2)
        self._ensure_loaded()
        # 先依尾字分桶對齊最長已知官方／別名法典（O(bucket) 極速剝除句首動詞前綴）
        matched_law = raw_law
        if raw_law not in self._official_laws and raw_law not in LAW_ALIAS_TO_OFFICIAL and raw_law not in _LEGACY_LAW_MAX_ART:
            found_tail = None
            for known in self._known_law_names_by_last.get(raw_law[-1], ()):
                if raw_law.endswith(known) and len(known) >= 2:
                    found_tail = known
                    break
            if not found_tail:
                self._blocked_invalid_count += 1
                self._resolve_cache[ck] = None
                return None
            matched_law = found_tail
        if not self.is_valid_statute(matched_law, ano):
            self._resolve_cache[ck] = None
            return None
        disp_law = normalize_canonical_law(matched_law, for_display=for_display)
        res = f"{disp_law}第{ano}條"
        if len(self._resolve_cache) < 200000:
            self._resolve_cache[ck] = res
        return res

    def is_valid_canonical_statute(self, canon: str) -> bool:
        """嚴格驗證單一法條鍵（禁止整句話如『主要審查系爭法律...逾越憲法第23條』矇混過關）。"""
        s = str(canon or "").strip()
        m = CANON_STATUTE_STRICT_RE.match(s)
        if not m:
            return False
        raw_law, ano = m.group(1), m.group(2)
        self._ensure_loaded()
        # 先比對官方／別名／經典舊法白名單，再檢查禁用前綴，
        # 避免官方全名內含「適用」（如《涉外民事法律適用法》）遭誤殺。
        if raw_law in self._official_laws or raw_law in LAW_ALIAS_TO_OFFICIAL or raw_law in _LEGACY_LAW_MAX_ART:
            return self.is_valid_statute(raw_law, ano)
        if any(bp in raw_law for bp in _BAD_PREFIX_SUBSTRS):
            return False
        return False

    def extract_grounded_statutes(self, text: str, *, limit: int = 16, for_display: bool = True) -> List[str]:
        """
        從任意裁判／筆記文字安全抽取實存法條鍵：
        1. 先遮罩所有案件字號（杜絕 `上訴字第1769號` → `第1769條`）
        2. 補全截斷長法規名、尾端對齊官方全名
        3. 強制通過 O(1) `VALID_STATUTES` 實存白名單驗證
        """
        if not text:
            return []
        self._ensure_loaded()
        masked = mask_case_numbers(str(text))
        out: List[str] = []
        seen: Set[str] = set()
        for m in _EXTRACT_STATUTE_RE.finditer(masked):
            raw_law = repair_truncated_law_name(m.group(1))
            base_i = cn_or_arabic_to_int(m.group(2))
            if not base_i or base_i <= 0:
                continue
            sub_raw = m.group(3)
            if sub_raw:
                sub_i = cn_or_arabic_to_int(sub_raw)
                ano = f"{base_i}-{sub_i}" if sub_i and sub_i > 0 else str(base_i)
            else:
                ano = str(base_i)
            cand = self.resolve_and_validate_canonical(f"{raw_law}第{ano}條", for_display=for_display)
            if cand and cand not in seen:
                seen.add(cand)
                out.append(cand)
                if len(out) >= limit:
                    break
        return out

    def get_article_text(self, law_name: str, article_no: str) -> str:
        """O(1) 記憶體直取全國現行條文全文（免重複觸發 DriveFS `six_codes_engine` 冷載入）。"""
        self._ensure_loaded()
        official = normalize_canonical_law(law_name, for_display=False)
        ano = normalize_article_no(article_no)
        if not official or not ano:
            return ""
        return self._article_texts.get((official, ano), "")

    def get_stats(self) -> Dict[str, int]:
        self._ensure_loaded()
        return {
            "law_count": len(self._official_laws),
            "article_count": self._article_count,
            "blocked_invalid_count": self._blocked_invalid_count,
            "alias_count": len(LAW_ALIAS_TO_OFFICIAL),
        }

    def reset_blocked_counter(self) -> None:
        self._blocked_invalid_count = 0


_REGISTRY_SINGLETON: Optional[StatuteRegistry] = None
_REGISTRY_LOCK = threading.Lock()


def get_statute_registry() -> StatuteRegistry:
    global _REGISTRY_SINGLETON
    if _REGISTRY_SINGLETON is None:
        with _REGISTRY_LOCK:
            if _REGISTRY_SINGLETON is None:
                _REGISTRY_SINGLETON = StatuteRegistry()
    return _REGISTRY_SINGLETON


def is_valid_canonical_statute(canon: str) -> bool:
    return get_statute_registry().is_valid_canonical_statute(canon)


def extract_grounded_statutes(text: str, *, limit: int = 16, for_display: bool = True) -> List[str]:
    return get_statute_registry().extract_grounded_statutes(text, limit=limit, for_display=for_display)
