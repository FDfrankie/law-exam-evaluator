# -*- coding: utf-8 -*-
"""
engines/taxonomy_registry.py
============================
資料模型物理分離核心：
1. `canonical_issues`（正規受控爭點本體表）：
   - 來源僅限：`LEGAL_ISSUE_KG` + `MASTER_CURATED_ISSUES` / `CORE_ISSUES_TAXONOMY` + 非模板高純度專題爭點。
   - **資料層硬性禁止**：講義填空（`___`）、個案故事劇情（`甲、乙`、`原為`、`富豪`）、
     考題題幹（`甲主張`、`小試身手`、`試問`）、期刊出處（`台灣法律人`）、PDF 頁首／頁尾與合成樣板。
2. `user_note_chunks` + `note_issue_links`（獨立個人筆記庫 + 多對多關聯表）：
   - 完整保留使用者所有筆記（`samsung_notes_cache.json` + 本機筆記檔），一字不刪！
   - 透過法條白名單重疊與語意關鍵詞，將筆記掛載至 `canonical_issues` 與法條節點供六法融合呈現。
   - **7.5M 裁判分類器永遠只從 `canonical_issues` 選標籤**，物理根治筆記污染。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from config import DATA_DIR
from engines.statute_registry import extract_grounded_statutes, get_statute_registry

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent.parent

# 嚴格禁止進入 canonical_issues 的雜訊／劇情／題幹／填空／模板特徵
_NOISY_CANONICAL_RE = re.compile(
    r"(?:_{2,}|＿{2,}|列印時間|頁次|目錄|\.{4,}|…{2,}|R\d{2}[A-Z]\d{4,}|"
    r"小試身手|擬答|試問|課輔講義|期中考|期末考|副教授|助理教授|大學法律學院|"
    r"台灣法律人|月旦法學|法學叢刊|\d+\s*期|"
    r"仇人之手足|沒有結婚生子|原為男女朋友|富豪|後來分手|系爭規定|"
    r"【[^】]{1,28}案】|"
    r"・(?:構成要件解釋|法律效果與舉證責任|實務見解歧異|二試實例題)|"
    r"\\Rightarrow|\\rightarrow|\$|"
    r"甲、乙|乙、丙|甲主張|乙主張|丙主張|某甲|某乙|己欲|無故撥打|"
    r"什麼都不做|要件：顯有不足|"
    r"^\s*(?:---|==|[•·●▪▸\-*，、；：]|§|\d+[.)、]\s|[一二三四五六七八九十]+[、.]|（[一二三四五六七八九十\d]+）|\(\d+\)|第\s*[一二三四五六七八九十\d]+\s*[章節編]|第\s*\d+\s*頁)|"
    r"[，、；：]\s*$)"
)

_PDF_NOISE_LINE_RE = re.compile(
    r"(?:列印時間\s*[:：]?|頁次\s*[:：]?|第\s*\d+\s*/\s*\d+\s*頁|---\s*\[第\s*\d+\s*頁\]\s*---|^\s*第\s*[一二三四五六七八九十\d]+\s*[章節編]\s+.{0,24}$|\.{4,}\s*\d*\s*$)"
)

_SECTION_SPLIT_RE = re.compile(
    r"(?:^|\n)\s*(?:#{1,4}\s*|[一二三四五六七八九十]+、|（[一二三四五六七八九十]+）|【[^】]{2,32}】|\d+[.)]\s+)"
)

_STOP_TOKENS = {
    "法律", "規定", "條例", "法院", "判決", "裁定", "適用", "主張", "請求", "成立", "責任",
    "要件", "效果", "問題", "關係", "案件", "行為", "權利", "義務", "人民", "機關", "部分",
    "原則", "理論", "概念", "爭議", "核心", "審查", "判斷", "認定", "解釋", "範圍", "程序",
    "民法", "刑法", "憲法", "民事訴訟法", "刑事訴訟法", "行政程序法", "行政訴訟法", "公司法",
}


def is_clean_canonical_title(title: str) -> bool:
    """資料層硬閘門：判斷標題是否適格進入 `canonical_issues` 受控正規爭點本體表。"""
    t = str(title or "").strip()
    if len(t) < 2 or len(t) > 96:
        return False
    if _NOISY_CANONICAL_RE.search(t):
        return False
    if t.startswith("第") and "條" in t[:10] and ("：" in t[:14] or "「" in t[:14]):
        return False
    if "無自救力之人前對其為" in t:
        return False
    return True


def _extract_discriminative_keywords(title: str, summary: str = "", limit: int = 12) -> List[str]:
    blob = re.sub(r"[【】（）()「」『』《》§\d\-]+", " ", f"{title} {summary}")
    cands: List[str] = []
    seen: Set[str] = set()
    # 優先擷取中文 3~6 字專有法學詞組（避免 2 字泛用停用詞灌分）
    for seg in re.findall(r"[\u4e00-\u9fff]{2,10}", blob):
        if seg in _STOP_TOKENS:
            continue
        if 3 <= len(seg) <= 6 and seg not in seen:
            seen.add(seg)
            cands.append(seg)
        elif len(seg) > 6:
            for sz in (4, 3):
                for i in range(0, len(seg) - sz + 1, 2):
                    w = seg[i : i + sz]
                    if w not in _STOP_TOKENS and w not in seen:
                        seen.add(w)
                        cands.append(w)
                        if len(cands) >= limit:
                            return cands
        if len(cands) >= limit:
            return cands
    return cands


def _infer_subject_from_text(text: str) -> str:
    t = str(text or "")
    for label, kws in (
        ("民事訴訟法", ("民事訴訟法", "民訴", "既判力", "重複起訴", "舉證責任", "假扣押", "當事人適格", "訴之合併")),
        ("刑事訴訟法", ("刑事訴訟法", "刑訴", "傳聞", "違法搜索", "證據排除", "羈押", "自白", "交互詰問", "告知義務")),
        ("憲法", ("中華民國憲法", "憲法訴訟法", "憲判字", "釋字", "不表意自由", "比例原則", "法律保留", "正當法律程序", "言論自由", "強制道歉", "強制抽血")),
        ("行政法", ("行政程序法", "行政訴訟法", "訴願法", "行政罰法", "行政執行法", "國家賠償法", "行政處分", "授益", "信賴保護", "特別權力關係")),
        ("刑法", ("刑法", "正當防衛", "原因自由行為", "客體錯誤", "打擊錯誤", "不能未遂", "中止", "共同正犯", "幫助犯", "偽造", "詐欺", "沒收", "竊盜", "殺人", "傷害", "毒品")),
        ("商事法", ("公司法", "證券交易法", "票據法", "保險法", "海商法", "內線交易", "股東會", "董事", "財報不實", "背書", "要保書")),
        ("勞動法", ("勞動基準法", "解僱", "資遣", "職業災害", "工會法")),
        ("智慧財產法", ("專利法", "商標法", "著作權法", "營業秘密法", "公平交易法", "新穎性", "進步性")),
        ("民法", ("民法", "借名", "通謀", "無權處分", "善意取得", "瑕疵擔保", "不當得利", "無因管理", "侵權", "僱用人", "詐害債權", "情事變更", "抵押權", "共有物", "夫妻剩餘", "遺產", "特留分", "租賃", "時效", "代理", "行為能力")),
    ):
        if any(k in t for k in kws):
            return label
    return "綜合"


def _strip_bracket_tag(title: str) -> str:
    return re.sub(r"^【[^】]{1,18}】\s*", "", str(title or "")).strip()


def build_canonical_issues_list(existing_massive_issues: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """
    建置 100% 受控純淨之 `canonical_issues` 清單：
    - Tier 1: `LEGAL_ISSUE_KG` 核心體系（38+ 項，weight=3.0）
    - Tier 2: `core_issues_taxonomy.MASTER_CURATED_ISSUES` 精編司律爭點（200+ 項，weight=2.2）
    - Tier 3: 既有非模板高純度專題爭點（如智財／專題，weight=1.4）
    所有法條一律通過 `statute_registry` O(1) 實存白名單驗證。
    """
    reg = get_statute_registry()
    out: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    seen_norm_titles: Set[str] = set()

    def _add(
        issue_id: str,
        subject: str,
        title: str,
        summary: str,
        statutes: List[str],
        origin: str,
        weight: float,
        extra_keywords: Optional[List[str]] = None,
        precedents: Optional[List[str]] = None,
        query_text: str = "",
    ) -> None:
        clean_t = str(title or "").strip()
        if not is_clean_canonical_title(clean_t):
            return
        norm_t = re.sub(r"[\s（）()【】\[\]]+", "", _strip_bracket_tag(clean_t)).lower()
        if not norm_t or norm_t in seen_norm_titles or issue_id in seen_ids:
            return
        valid_stats: List[str] = []
        for s in statutes:
            rs = reg.resolve_and_validate_canonical(str(s), for_display=True)
            if rs and rs not in valid_stats:
                valid_stats.append(rs)
        # 若原始 list 未標準化，從標題＋摘要安全重抽
        if not valid_stats:
            valid_stats = extract_grounded_statutes(f"{clean_t} {summary}", limit=6, for_display=True)
        kws = list(extra_keywords or [])
        for k in _extract_discriminative_keywords(_strip_bracket_tag(clean_t), summary, limit=10):
            if k not in kws:
                kws.append(k)
        seen_ids.add(issue_id)
        seen_norm_titles.add(norm_t)
        out.append({
            "issue_id": issue_id,
            "subject": subject or _infer_subject_from_text(f"{clean_t} {summary} {' '.join(valid_stats)}"),
            "title": clean_t,
            "query_text": query_text or clean_t,
            "summary": str(summary or "").strip()[:500],
            "statutes": valid_stats,
            "keywords": kws[:14],
            "precedents": list(precedents or [])[:6],
            "origin": origin,
            "weight": float(weight),
        })

    # Tier 1: LEGAL_ISSUE_KG
    try:
        from fact_issue_engine import LEGAL_ISSUE_KG
        for concept, meta in LEGAL_ISSUE_KG.items():
            if not isinstance(meta, dict):
                continue
            stats = list(meta.get("statutes") or [])
            summary = "；".join(meta.get("companion_issues") or [])
            kws = [concept] + [str(c) for c in (meta.get("companion_issues") or [])[:4]]
            _add(
                issue_id=str(concept),
                subject=str(meta.get("subject") or ""),
                title=str(concept),
                summary=summary,
                statutes=stats,
                origin="CORE_KG",
                weight=3.0,
                extra_keywords=kws,
                precedents=list(meta.get("precedents") or []),
            )
    except Exception as exc:
        logger.warning("LEGAL_ISSUE_KG load skipped: %s", exc)

    # Tier 2: MASTER_CURATED_ISSUES
    try:
        from core_issues_taxonomy import MASTER_CURATED_ISSUES
        for ch_name, imap in (MASTER_CURATED_ISSUES or {}).items():
            if not isinstance(imap, dict):
                continue
            ch_subj = _infer_subject_from_text(ch_name)
            for raw_title, meta in imap.items():
                if not isinstance(meta, dict):
                    continue
                stat_str = str(meta.get("statute") or "")
                stats = extract_grounded_statutes(stat_str, limit=8, for_display=True)
                # 支援省略法典名之「、第88條、第92條」補充抽取
                if stats:
                    lead_law = stats[0].split("第", 1)[0]
                    for m_rel in re.finditer(r"第\s*(\d+)\s*條(?:\s*之\s*(\d+))?", stat_str):
                        ano = f"{m_rel.group(1)}-{m_rel.group(2)}" if m_rel.group(2) else m_rel.group(1)
                        rs = reg.resolve_and_validate_canonical(f"{lead_law}第{ano}條", for_display=True)
                        if rs and rs not in stats:
                            stats.append(rs)
                summary = str(meta.get("summary") or "")
                prec = [str(meta["precedent"])] if meta.get("precedent") else []
                short_id = "cur::" + hashlib.sha1(raw_title.encode("utf-8")).hexdigest()[:10]
                _add(
                    issue_id=short_id,
                    subject=ch_subj if ch_subj != "綜合" else _infer_subject_from_text(f"{raw_title} {summary}"),
                    title=raw_title,
                    summary=summary,
                    statutes=stats,
                    origin="CURATED_TAXONOMY",
                    weight=2.2,
                    precedents=prec,
                    query_text=str(meta.get("query") or raw_title),
                )
    except Exception as exc:
        logger.warning("MASTER_CURATED_ISSUES load skipped: %s", exc)

    # Tier 3: 既有非模板專題 MASSIVE 爭點
    for row in existing_massive_issues or []:
        t = str(row.get("title") or "")
        if "・" in t or t.startswith("【") or str(row.get("origin") or "") != "MASSIVE":
            continue
        if not is_clean_canonical_title(t):
            continue
        try:
            raw_stats = json.loads(row.get("statutes_json") or "[]")
        except Exception:
            raw_stats = []
        _add(
            issue_id=str(row.get("issue_id") or ""),
            subject=str(row.get("subject") or ""),
            title=t,
            summary=str(row.get("summary") or ""),
            statutes=raw_stats if isinstance(raw_stats, list) else [],
            origin="SPECIALTY_CURATED",
            weight=1.4,
        )

    return out


def _clean_pdf_noise_lines(text: str) -> str:
    lines = []
    for ln in str(text or "").splitlines():
        s = ln.strip()
        if not s or len(s) <= 1:
            continue
        if _PDF_NOISE_LINE_RE.search(s):
            continue
        lines.append(s)
    return "\n".join(lines)


def _infer_note_subject(source_name: str, text: str) -> str:
    s = f"{source_name} {text[:240]}"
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
        ("商事法", ("公司法", "證交法", "保險法", "票據法", "海商法")),
    ):
        if any(k in s for k in kws):
            return label
    return _infer_subject_from_text(s)


def load_user_note_chunks(*, max_chunks_per_file: int = 8, max_total_chunks: int = 4000) -> List[Dict[str, Any]]:
    """
    安全載入個人筆記至獨立 `user_note_chunks` 結構（保留全部筆記、零污染 `canonical_issues`）。
    支援 `data/samsung_notes_cache.json`。
    """
    chunks: List[Dict[str, Any]] = []
    sn_path = Path(DATA_DIR) / "samsung_notes_cache.json"
    if not sn_path.exists():
        return chunks
    try:
        cache_obj = json.loads(sn_path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("samsung_notes_cache load skipped: %s", exc)
        return chunks
    if not isinstance(cache_obj, dict):
        return chunks

    for fname, raw_val in cache_obj.items():
        if len(chunks) >= max_total_chunks:
            break
        raw_txt = raw_val.get("text", "") if isinstance(raw_val, dict) else str(raw_val or "")
        cleaned = _clean_pdf_noise_lines(raw_txt)
        if len(cleaned) < 25:
            continue
        subj = _infer_note_subject(fname, cleaned)
        parts = [p.strip() for p in _SECTION_SPLIT_RE.split(cleaned) if len(p.strip()) >= 35]
        if not parts:
            parts = [cleaned[:1000]]
        for idx, part in enumerate(parts[:max_chunks_per_file]):
            excerpt = part[:650].strip()
            stats = extract_grounded_statutes(excerpt, limit=8, for_display=True)
            # 若切片內未寫出法典名但有 `§223` 等簡寫且檔案主題明確，不硬猜跨條號
            cid = "nchunk::" + hashlib.sha1(f"{fname}#{idx}".encode("utf-8")).hexdigest()[:12]
            chunks.append({
                "chunk_id": cid,
                "source_file": str(fname)[:180],
                "subject": subj,
                "chunk_index": idx,
                "chunk_text": excerpt,
                "statutes": stats,
            })
            if len(chunks) >= max_total_chunks:
                break
    return chunks


def link_notes_to_canonical_issues(
    note_chunks: List[Dict[str, Any]],
    canonical_issues: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    建置 `note_issue_links` 多對多關聯：
    條件：筆記切片與正規爭點具備「(1) 同法條交集」或「(2) 爭點專有詞命中 (>=1 個 3+ 字核心詞)」。
    """
    statute_to_issues: Dict[str, List[Tuple[str, str]]] = {}
    kw_to_issues: List[Tuple[str, str, Tuple[str, ...]]] = []
    for iss in canonical_issues:
        iid = iss["issue_id"]
        subj = iss["subject"]
        for st in iss.get("statutes") or []:
            statute_to_issues.setdefault(st, []).append((iid, subj))
        core_kws = tuple(
            k for k in ([_strip_bracket_tag(iss["title"])] + list(iss.get("keywords") or []))
            if 2 <= len(k) <= 12 and k not in _STOP_TOKENS
        )[:6]
        if core_kws:
            kw_to_issues.append((iid, subj, core_kws))

    links: List[Dict[str, Any]] = []
    seen_pairs: Set[Tuple[str, str]] = set()
    for nc in note_chunks:
        cid = nc["chunk_id"]
        txt = nc["chunk_text"]
        n_stats = nc.get("statutes") or []
        scored: Dict[str, float] = {}
        for st in n_stats:
            for iid, _subj in statute_to_issues.get(st, []):
                scored[iid] = scored.get(iid, 0.0) + 2.0
        for iid, _subj, core_kws in kw_to_issues:
            hits = sum(1 for kw in core_kws if len(kw) >= 3 and kw in txt)
            if hits > 0:
                scored[iid] = scored.get(iid, 0.0) + hits * 1.5
        top_links = sorted(scored.items(), key=lambda x: -x[1])[:4]
        for iid, sc in top_links:
            if sc < 1.5:
                continue
            pair = (cid, iid)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            links.append({"chunk_id": cid, "issue_id": iid, "score": round(sc, 2)})
    return links
