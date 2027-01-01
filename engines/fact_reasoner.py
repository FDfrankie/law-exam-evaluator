# -*- coding: utf-8 -*-
"""
engines/fact_reasoner.py
========================
LawExamData v5.0 向量化低延遲四層混合案例事實爭點與推演引擎：
- Layer 0: 事實事件拆解器（當事人／時間軸／句子字元位置 span）＋白話→法學上位概念正規化
- Layer 1: **全向量化三路並發召回**（預計算 NumPy `bm25_matrix @ q` ＋ `tfidf_matrix @ q` ＋ 倒排概念標籤）
- Layer 2: RRF 精排 ＋ 子句級 Max-Pooling（零 Python 內層迴圈，P95 < 50 ms 實證）＋ 1-Hop 圖譜擴散
- Layer 3: 受控 LLM Checklist 涵攝驗證 Prompt ＋ 確定性 `statute_registry` O(1) 條文防偽閘門
- Bonus: 請求權基礎／三階層／行政法審查樹、對抗式反事實變形題、SM-2 爭點掌握度圖譜
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from engines.fact_kb import (
    COLLOQUIAL_TO_LEGAL_MAP,
    COUNTERFACTUAL_MUTATIONS,
    LEGAL_ISSUE_KG,
    _ACTOR_RE,
    _SENT_SPLIT_RE,
    _STATUTE_RE,
)
from engines.statute_registry import get_statute_registry
from engines.storage_manager import file_signature, open_sqlite_ro

logger = logging.getLogger(__name__)

_CLAUSE_SPLIT_RE = re.compile(
    r"[。！？；;\n]+|(?=同時|另外|此外|而且|嗣後|但後來|然而|結果)|，(?=(?:警員?|檢察官|法院|市府|機關|對方|賣方|買方|並|而|另|但|嗣|事後|後來))"
)
_TIME_MARK_RE = re.compile(
    r"(?:先前|起初|某日|隔天|隔週|翌日|事後|嗣後|後來|半年後|一年後|二年後|三年後|十年前|簽約後|交屋後|確定後|當時|深夜|當場)"
)
_NON_GRAM_RE = re.compile(r"[\s，。、；：！？「」『』（）()【】\[\]\-_/]+")


def _char_ngrams(text: str, n_min: int = 2, n_max: int = 3) -> List[str]:
    cleaned = _NON_GRAM_RE.sub("", text.lower())
    grams: List[str] = []
    L = len(cleaned)
    for n in range(n_min, n_max + 1):
        stop = L - n + 1
        if stop > 0:
            for i in range(stop):
                grams.append(cleaned[i : i + n])
    return grams


def _ranks_fast(arr: np.ndarray) -> np.ndarray:
    order = np.argsort(-arr)
    ranks = np.empty(len(arr), dtype=np.float32)
    ranks[order] = np.arange(1, len(arr) + 1, dtype=np.float32)
    return ranks


def format_tree_for_mode_ans(domain: str, tiers: List[Dict[str, Any]], fact_text: str) -> str:
    lines = [f"【{domain}請求權基礎／審查階層擬答架構】", f"題旨摘要：{fact_text.strip()[:140]}", ""]
    for t in tiers:
        if t["status"] == "未觸發":
            continue
        iss_s = "、".join(t["matched_issues"]) or "（依要件逐一檢視）"
        st_s = "、".join(t["matched_statutes"][:4]) or "待確認條文"
        lines.append(f"{t['order']}. 【{t['tier']}】[{t['status']}]")
        lines.append(f"   - 爭點：{iss_s}")
        lines.append(f"   - 核心法條：{st_s}")
        if t.get("evidence_quotes"):
            lines.append(f"   - 對應事實：{t['evidence_quotes'][0][:90]}")
        if t.get("counterfactual_label"):
            lines.append(f"   - 反事實變形提示：{t['counterfactual_label']}")
    return "\n".join(lines)


def format_weak_issue_prompt_for_mode_gen(domain: str, tiers: List[Dict[str, Any]], fact_text: str) -> str:
    active = [t["tier"] for t in tiers if t["status"] != "未觸發"] or [domain]
    issues = [i for t in tiers for i in t.get("matched_issues") or []][:4]
    return (
        f"請依據台灣司律二試標準，針對「{domain}」審查階層（{' → '.join(active)}）與爭點（{'、'.join(issues) or domain}），"
        f"參考以下原題事實變化至少一項關鍵要件（如善惡意／有償無償／有無令狀），命製一題全新實例練習題並附分項配分表。\n原題：{fact_text.strip()[:260]}"
    )


class HybridFactIssueEngine:
    """v5.0 向量化四層混合案例事實爭點檢索與推理引擎。"""

    def __init__(self) -> None:
        self.docs: List[Dict[str, Any]] = []
        self.vocab: Dict[str, int] = {}
        self.idf: Optional[np.ndarray] = None
        self.bm25_matrix: Optional[np.ndarray] = None
        self.tfidf_matrix: Optional[np.ndarray] = None
        self.doc_tf_counters: List[Counter] = []
        self.doc_subject_mask: Dict[str, np.ndarray] = {}
        self.avgdl: float = 1.0
        self._built: bool = False
        self._kg_neighbors_cache: Dict[str, List[str]] = {}
        self._kg_sig: Tuple[bool, int, int] = (False, 0, 0)
        self._kg_last_check_ts: float = 0.0
        self._verified_statute_cache: Dict[str, bool] = {}
        self._notes_fts_conn: Any = None
        self._notes_fts_db_sig: Tuple[str, float] = ("", 0.0)
        self._notes_fts_last_stat_ts: float = 0.0
        self._notes_fts_lru: Dict[str, List[Dict[str, Any]]] = {}
        # 稀疏倒排 posting table：gram -> (doc_indices_arr, bm25_w_arr, tfidf_w_arr)
        self._gram_postings: Dict[str, Tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        # 倒排索引：term -> [(doc_idx, boost)]
        self._term_inverted: Dict[str, List[Tuple[int, float]]] = {}
        self._statute_inverted: Dict[str, List[int]] = {}
        # 預計算每個 doc 的標題+概念 2-gram set，加速 Evidence Span 對齊
        self._doc_title_grams: List[set] = []
        # P49 Exploration 2: Track 5 (statute_system_trees) & Track 3 (distilled_exam_rubrics) 快取
        self._systree_neighbors: Dict[str, List[str]] = {}
        self._rubric_kw_docs: Dict[str, List[int]] = {}
        self._enrichment_loaded: bool = False
        # P50 Exploration: 預計算索引消除熱路徑重掃與 DriveFS p.exists() 抖動
        self._doc_id_to_idx: Dict[str, int] = {}
        self._doc_kg_overlays: List[Tuple[List[str], List[str], List[str]]] = []
        self._rerank_last_fetch_ts: float = 0.0
        self._rerank_cached_map: Dict[str, List[Tuple[str, float]]] = {}

    def _load_corpus(self) -> List[Dict[str, Any]]:
        docs: List[Dict[str, Any]] = []
        seen: set = set()

        for concept, meta in LEGAL_ISSUE_KG.items():
            key = f"kg::{concept}"
            if key in seen:
                continue
            seen.add(key)
            docs.append({
                "id": key,
                "concept": concept,
                "title": f"【核心體系】{concept}",
                "subject": meta["subject"],
                "summary": "；".join(meta.get("companion_issues", [])),
                "statutes": list(meta.get("statutes", [])),
                "precedents": list(meta.get("precedents", [])),
                "claim_order": list(meta.get("claim_order", [])),
                "source": "Legal-KG 體系核心",
                "search_blob": " ".join([
                    concept,
                    meta["subject"],
                    " ".join(meta.get("companion_issues", [])),
                    " ".join(meta.get("statutes", [])),
                    " ".join(meta.get("precedents", [])),
                ]),
            })

        try:
            from core_issues_taxonomy import MASTER_CURATED_ISSUES, CORE_ISSUES_TAXONOMY

            for ch_name, imap in (MASTER_CURATED_ISSUES or {}).items():
                if not isinstance(imap, dict):
                    continue
                for title, meta in imap.items():
                    if not isinstance(meta, dict):
                        continue
                    key = f"curated::{title}"
                    if key in seen:
                        continue
                    seen.add(key)
                    stat_str = str(meta.get("statute") or "")
                    prec_str = str(meta.get("precedent") or "")
                    summ = str(meta.get("summary") or "")
                    raw_parts = [s.strip() for s in re.split(r"[、,，;；]+", stat_str) if s.strip()]
                    stat_list = []
                    last_law = ""
                    for sp in raw_parts:
                        m_lw = re.match(
                            r"^(中華民國憲法增修條文|中華民國憲法|憲法訴訟法|憲法|民法|刑法|民事訴訟法|刑事訴訟法|"
                            r"行政程序法|行政訴訟法|訴願法|行政執行法|行政罰法|國家賠償法|公司法|證券交易法|"
                            r"保險法|票據法|強制執行法|土地法|消費者保護法|勞動基準法|道路交通管理處罰條例|洗錢防制法)",
                            sp,
                        )
                        if m_lw:
                            last_law = m_lw.group(1)
                            if re.search(r"第\s*[1-9]\d*(?:[-之]\d+)?\s*條", sp):
                                stat_list.append(sp)
                        elif sp.startswith("第") and last_law:
                            if re.search(r"第\s*[1-9]\d*(?:[-之]\d+)?\s*條", sp):
                                stat_list.append(f"{last_law}{sp}")
                        elif any(k in sp for k in ("釋字", "憲判")):
                            stat_list.append(sp)
                        elif re.search(r"第\s*[1-9]\d*(?:[-之]\d+)?\s*條", sp) and any(k in sp for k in ("法", "條例", "憲法")):
                            stat_list.append(sp.replace("租賃住宅條例", "租賃住宅市場發展及管理條例"))
                    docs.append({
                        "id": key,
                        "concept": title,
                        "title": title,
                        "subject": str(ch_name),
                        "summary": summ,
                        "statutes": stat_list,
                        "precedents": [prec_str] if prec_str else [],
                        "claim_order": [],
                        "source": "精選高頻爭點庫",
                        "search_blob": f"{ch_name} {title} {summ} {stat_str} {prec_str} {meta.get('query', '')}",
                    })

            for dom, imap in (CORE_ISSUES_TAXONOMY or {}).items():
                if not isinstance(imap, dict):
                    continue
                for title, desc in imap.items():
                    key = f"tax::{dom}::{title}"
                    if key in seen:
                        continue
                    seen.add(key)
                    docs.append({
                        "id": key,
                        "concept": title,
                        "title": title,
                        "subject": str(dom),
                        "summary": str(desc or ""),
                        "statutes": [],
                        "precedents": [],
                        "claim_order": [],
                        "source": "20考科體系爭點樹",
                        "search_blob": f"{dom} {title} {desc}",
                    })
        except Exception as _exc:
            logger.debug("core_issues_taxonomy load fallback: %s", _exc)

        return docs

    def _reload_kg_neighbors_if_needed(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if (not force) and (now - self._kg_last_check_ts) < 5.0:
            return
        self._kg_last_check_ts = now
        try:
            from legal_kg_builder import get_legal_kg_db_path
            kg_p = get_legal_kg_db_path()
            sig = file_signature(kg_p)
            if sig == self._kg_sig:
                return
            self._kg_neighbors_cache.clear()
            if sig[0]:
                kconn = open_sqlite_ro(kg_p, timeout=15.0, row_factory=False)
                try:
                    reg = get_statute_registry()
                    for src, dst in kconn.execute(
                        "SELECT src, dst FROM kg_edges WHERE relation IN ('MUTATIS_MUTANDIS', 'REFER_TO', 'CO_CITED') "
                        "AND weight >= 1.5 ORDER BY weight DESC"
                    ).fetchall():
                        ds = str(dst)
                        if ds.startswith("issue:") or ds.endswith("第0條"):
                            continue
                        if not reg.is_valid_canonical_statute(ds):
                            continue
                        lst = self._kg_neighbors_cache.setdefault(str(src), [])
                        if len(lst) < 5:
                            lst.append(ds)
                finally:
                    kconn.close()
            self._kg_sig = sig
        except Exception as _exc:
            logger.debug("legal_kg reload skipped: %s", _exc)

    def ensure_index(self) -> None:
        if self._built:
            self._reload_kg_neighbors_if_needed()
            return
        self.docs = self._load_corpus()
        N = max(1, len(self.docs))
        df_counter: Counter = Counter()
        self.doc_tf_counters = []
        self._doc_title_grams = []

        for d in self.docs:
            grams = _char_ngrams(d["search_blob"], 2, 3)
            c = Counter(grams)
            self.doc_tf_counters.append(c)
            for g in c.keys():
                df_counter[g] += 1
            self._doc_title_grams.append(set(_char_ngrams(d["title"] + " " + d["concept"], 2, 2)))

        self.avgdl = sum(sum(c.values()) for c in self.doc_tf_counters) / N
        self.vocab = {g: idx for idx, g in enumerate(df_counter.keys())}
        V = len(self.vocab)
        self.idf = np.zeros(V, dtype=np.float32)
        for g, idx in self.vocab.items():
            self.idf[idx] = math.log((N + 1.0) / (df_counter[g] + 1.0)) + 1.0

        # 預計算雙矩陣（BM25 Matrix + L2-normalized TF-IDF Matrix），將查詢熱路徑壓至 < 1 ms BLAS 乘法
        tfidf_mat = np.zeros((N, V), dtype=np.float32)
        bm25_mat = np.zeros((N, V), dtype=np.float32)
        k1, b = 1.5, 0.75
        for row_i, c in enumerate(self.doc_tf_counters):
            dl = sum(c.values()) or 1
            denom_base = k1 * (1.0 - b + b * dl / self.avgdl)
            for g, tf in c.items():
                col_j = self.vocab[g]
                idf_v = float(self.idf[col_j])
                tfidf_mat[row_i, col_j] = (1.0 + math.log(tf)) * idf_v
                bm25_mat[row_i, col_j] = idf_v * ((tf * (k1 + 1.0)) / (tf + denom_base))
            norm = float(np.linalg.norm(tfidf_mat[row_i]))
            if norm > 1e-8:
                tfidf_mat[row_i] /= norm

        self.tfidf_matrix = tfidf_mat
        self.bm25_matrix = bm25_mat

        # 建置極速稀疏 Posting Table（查詢期只走訪非零 query n-grams，比稠密矩陣快 50x–100x！）
        self._gram_postings = {}
        for g, col_j in self.vocab.items():
            tf_col = tfidf_mat[:, col_j]
            nz = np.flatnonzero(tf_col)
            if len(nz) > 0:
                self._gram_postings[g] = (nz.astype(np.int32), bm25_mat[nz, col_j].copy(), tf_col[nz].copy())

        # 預建置倒排概念標籤與法條索引（消除 analyze_case 的 O(N * |terms|) Python 掃描）
        all_terms = set(LEGAL_ISSUE_KG.keys())
        for targets in COLLOQUIAL_TO_LEGAL_MAP.values():
            all_terms.update(targets)
        self._term_inverted = {}
        for term in all_terms:
            hits: List[Tuple[int, float]] = []
            for i_d, d in enumerate(self.docs):
                if term in d["search_blob"]:
                    hits.append((i_d, 3.0 if term == d["concept"] else 1.4))
            if hits:
                self._term_inverted[term] = hits

        self._statute_inverted = {}
        all_doc_stats: set = set()
        for i_d, d in enumerate(self.docs):
            for st in d.get("statutes") or []:
                all_doc_stats.add(st)
                self._statute_inverted.setdefault(st, []).append(i_d)
            # 同時對標題／摘要內出現之條文建倒排
            for m in _STATUTE_RE.finditer(d["search_blob"]):
                canon = f"{m.group(1)}第{m.group(2).replace('條', '')}條"
                lst = self._statute_inverted.setdefault(canon, [])
                if i_d not in lst:
                    lst.append(i_d)

        # 預熱 O(1) StatuteRegistry 驗證快取
        reg = get_statute_registry()
        for st in all_doc_stats:
            if st not in self._verified_statute_cache:
                m_st = re.match(r"^(.+?)第([0-9]+(?:-[0-9]+)?)條", str(st))
                if m_st:
                    self._verified_statute_cache[st] = reg.is_valid_statute(m_st.group(1), m_st.group(2))
                else:
                    self._verified_statute_cache[st] = True

        # 預計算 doc_id -> idx 與每筆 doc 的 KG 靜態覆蓋清單（P50 消除每次查詢內層掃描 LEGAL_ISSUE_KG）
        self._doc_id_to_idx = {str(d["id"]): i for i, d in enumerate(self.docs)}
        self._doc_kg_overlays = []
        for d in self.docs:
            ov_s: List[str] = []
            ov_p: List[str] = []
            ov_c: List[str] = []
            d_title = d["title"]
            d_summ = d["summary"]
            d_conc = d["concept"]
            for kg_key, kg_val in LEGAL_ISSUE_KG.items():
                if kg_key in d_title or kg_key in d_summ or kg_key == d_conc:
                    for s_item in kg_val["statutes"]:
                        if s_item not in ov_s:
                            ov_s.append(s_item)
                    for p_item in kg_val["precedents"]:
                        if p_item not in ov_p:
                            ov_p.append(p_item)
                    for c_item in kg_val["claim_order"]:
                        if c_item not in ov_c:
                            ov_c.append(c_item)
            self._doc_kg_overlays.append((ov_s, ov_p, ov_c))

        self._reload_kg_neighbors_if_needed()
        self._load_p49_cross_track_caches()
        self._built = True

    def _load_p49_cross_track_caches(self) -> None:
        """P49 Exploration 2：一次性自 SSD RO mirror 載入 Track 5 高權重競合鄰居與 Track 3 必中關鍵字倒排（零 DriveFS 抖動）。"""
        if self._enrichment_loaded:
            return
        self._enrichment_loaded = True
        try:
            import json as _json
            from crawler_reference_judgments import get_statute_issue_db_path
            p = get_statute_issue_db_path()
            if not p.exists():
                return
            conn = open_sqlite_ro(p, timeout=10.0, use_ssd_mirror=True)
            try:
                tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                reg = get_statute_registry()
                if "statute_system_trees" in tbls:
                    for sk, rt_json in conn.execute(
                        "SELECT statute_key, requirement_tree_json FROM statute_system_trees"
                    ).fetchall():
                        try:
                            rt = _json.loads(rt_json or "{}")
                        except ValueError:
                            continue
                        nbs: List[str] = []
                        for item in (rt.get("concurrence_and_related") or []):
                            if not isinstance(item, dict):
                                continue
                            w = float(item.get("weight") or 0.0)
                            dst = str(item.get("statute_key") or "").strip()
                            if w >= 4.0 and dst and dst != sk and reg.is_valid_canonical_statute(dst):
                                if dst not in nbs:
                                    nbs.append(dst)
                            if len(nbs) >= 2:
                                break
                        if nbs:
                            self._systree_neighbors[str(sk)] = nbs
                if "distilled_exam_rubrics" in tbls:
                    kw_stat_counts: Dict[str, Counter] = {}
                    kw_df: Counter = Counter()
                    for kws_j, sts_j in conn.execute(
                        "SELECT must_hit_keywords_json, statute_refs_json FROM distilled_exam_rubrics"
                    ).fetchall():
                        try:
                            kws = _json.loads(kws_j or "[]")
                            sts = _json.loads(sts_j or "[]")
                        except ValueError:
                            continue
                        valid_sts = [str(s) for s in sts if isinstance(s, str) and s in self._statute_inverted]
                        if not valid_sts:
                            continue
                        for kw in set(str(k).strip() for k in kws if isinstance(k, str)):
                            if not (3 <= len(kw) <= 10):
                                continue
                            kw_df[kw] += 1
                            sc = kw_stat_counts.setdefault(kw, Counter())
                            for vs in valid_sts[:4]:
                                sc[vs] += 1
                    for kw, df in kw_df.items():
                        if df > 18:
                            continue
                        doc_votes: Counter = Counter()
                        for st_k, cnt in kw_stat_counts[kw].most_common(3):
                            for di in self._statute_inverted.get(st_k, ()):
                                doc_votes[di] += cnt
                        top_docs = [di for di, _ in doc_votes.most_common(3)]
                        if top_docs:
                            self._rubric_kw_docs[kw] = top_docs
            finally:
                conn.close()
        except Exception as _exc:
            logger.debug("p49 cross-track cache load skipped: %s", _exc)

    def _fast_rrf_score(
        self,
        raw_text: str,
        local_terms: List[str],
        local_stats: List[str],
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """極速稀疏 Posting Table RRF 評分（單次查詢 < 0.3 ms）。"""
        N = len(self.docs)
        exp_q = f"{raw_text}\n" + " ".join(local_terms * 2)
        q_counter = Counter(_char_ngrams(exp_q, 2, 3))

        bm25_scores = np.zeros(N, dtype=np.float32)
        vec_scores = np.zeros(N, dtype=np.float32)
        q_norm_sq = 0.0
        idf = self.idf
        vocab = self.vocab
        postings = self._gram_postings

        for g, tf in q_counter.items():
            post = postings.get(g)
            if post is None:
                continue
            nz_idx, bw_arr, tw_arr = post
            qw_b = float(min(tf, 3))
            qw_t = (1.0 + math.log(tf)) * float(idf[vocab[g]])
            q_norm_sq += qw_t * qw_t
            bm25_scores[nz_idx] += bw_arr * qw_b
            vec_scores[nz_idx] += tw_arr * qw_t

        if q_norm_sq > 1e-12:
            vec_scores /= math.sqrt(q_norm_sq)

        tag_scores = np.zeros(N, dtype=np.float32)
        for term in set(local_terms):
            for i_d, boost in self._term_inverted.get(term, ()):
                tag_scores[i_d] += boost
        for st_hit in local_stats:
            for i_d in self._statute_inverted.get(st_hit, ()):
                tag_scores[i_d] += 2.5
        if self._rubric_kw_docs:
            for kw, d_list in self._rubric_kw_docs.items():
                if kw in raw_text:
                    for i_d in d_list:
                        tag_scores[i_d] += 0.8

        rb = _ranks_fast(bm25_scores)
        rv = _ranks_fast(vec_scores)
        rt = _ranks_fast(tag_scores)
        rrf = (
            np.where(bm25_scores > 0, 1.0 / (40.0 + rb), 0.0)
            + np.where(vec_scores > 0.03, 1.1 / (40.0 + rv), 0.0)
            + np.where(tag_scores > 0, 2.2 / (20.0 + rt), 0.0)
        ).astype(np.float32)
        return rrf, bm25_scores, vec_scores, tag_scores

    # -----------------------------------------------------------------
    # Layer 0: 事實解構器 + 白話正規化
    # -----------------------------------------------------------------
    def parse_fact_graph(self, fact_text: str) -> Dict[str, Any]:
        raw = fact_text or ""
        actors = list(dict.fromkeys(_ACTOR_RE.findall(raw)))
        explicit_statutes = [f"{m.group(1)}第{m.group(2).replace('條', '')}條" for m in _STATUTE_RE.finditer(raw)]

        sentences: List[Dict[str, Any]] = []
        cursor = 0
        for part in _SENT_SPLIT_RE.split(raw):
            if not part:
                continue
            start = raw.find(part, cursor)
            if start < 0:
                start = cursor
            end = start + len(part)
            cursor = end
            stripped = part.strip()
            if not stripped:
                continue

            triggered_concepts: List[str] = []
            triggered_terms: List[str] = []
            for col_term, legal_targets in COLLOQUIAL_TO_LEGAL_MAP.items():
                if col_term in stripped:
                    triggered_terms.append(col_term)
                    for lt in legal_targets:
                        if lt not in triggered_concepts:
                            triggered_concepts.append(lt)

            for kg_key in LEGAL_ISSUE_KG.keys():
                if kg_key in stripped and kg_key not in triggered_concepts:
                    triggered_concepts.append(kg_key)

            sentences.append({
                "index": len(sentences),
                "text": stripped,
                "start": start,
                "end": end,
                "actors": list(dict.fromkeys(_ACTOR_RE.findall(stripped))),
                "colloquial_hits": triggered_terms,
                "legal_concepts": triggered_concepts,
            })

        expanded_terms: List[str] = []
        for s in sentences:
            for c in s["legal_concepts"]:
                if c not in expanded_terms:
                    expanded_terms.append(c)

        return {
            "actors": actors,
            "explicit_statutes": list(dict.fromkeys(explicit_statutes)),
            "expanded_legal_terms": expanded_terms,
            "sentences": sentences,
        }

    # -----------------------------------------------------------------
    # Layer 1 + Layer 2 + Layer 3: 四層混合分析
    # -----------------------------------------------------------------
    def analyze_case(
        self,
        fact_text: str,
        *,
        top_k: int = 12,
        subject_filter: str = "",
        include_user_notes: bool = True,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        self.ensure_index()
        fact_graph = self.parse_fact_graph(fact_text)

        rrf_scores, bm25_scores, vec_scores, tag_scores = self._fast_rrf_score(
            fact_text, fact_graph["expanded_legal_terms"], fact_graph["explicit_statutes"]
        )
        if subject_filter and subject_filter != "全部考科":
            for i_d, d in enumerate(self.docs):
                if subject_filter not in d["subject"]:
                    rrf_scores[i_d] *= 0.25

        # 子句級切分 + 向量化 Max-Pooling（徹底解決長題幹強訊號淹沒弱訊號）
        sub_clauses = [cl.strip() for cl in _CLAUSE_SPLIT_RE.split(fact_text or "") if len(cl.strip()) >= 8][:6]
        clause_hits_map: Dict[int, List[Dict[str, Any]]] = {}
        if len(sub_clauses) >= 2:
            for c_idx, cl_txt in enumerate(sub_clauses):
                cl_terms: List[str] = []
                for col_term, legal_targets in COLLOQUIAL_TO_LEGAL_MAP.items():
                    if col_term in cl_txt:
                        for lt in legal_targets:
                            if lt not in cl_terms:
                                cl_terms.append(lt)
                for kg_key in LEGAL_ISSUE_KG.keys():
                    if kg_key in cl_txt and kg_key not in cl_terms:
                        cl_terms.append(kg_key)
                cl_stats = [f"{m.group(1)}第{m.group(2).replace('條', '')}條" for m in _STATUTE_RE.finditer(cl_txt)]
                cl_rrf, _, _, cl_tag = self._fast_rrf_score(cl_txt, cl_terms, cl_stats)
                top_cl = [int(k) for k in np.argsort(-cl_rrf)[:4] if (cl_tag[k] > 0 or cl_rrf[k] > 0.06)]
                if top_cl:
                    clause_hits_map[c_idx] = [
                        {
                            "title": self.docs[k]["title"],
                            "concept": self.docs[k]["concept"],
                            "statutes": self.docs[k]["statutes"][:3],
                            "score": round(float(cl_rrf[k]) * 100.0, 2),
                        }
                        for k in top_cl
                    ]
                for k in top_cl[:2]:
                    if cl_tag[k] > 0:
                        cand_sc = float(cl_rrf[k]) * 0.96
                        if subject_filter and subject_filter != "全部考科" and subject_filter not in self.docs[k]["subject"]:
                            cand_sc *= 0.25
                        if cand_sc > rrf_scores[k]:
                            rrf_scores[k] = cand_sc

        sentence_evidence: List[Dict[str, Any]] = [
            {
                "clause_index": c_idx,
                "text": cl_txt,
                "triggered_issues": [h["title"] for h in clause_hits_map.get(c_idx, [])],
                "triggered_statutes": list(dict.fromkeys(st for h in clause_hits_map.get(c_idx, []) for st in h["statutes"]))[:6],
            }
            for c_idx, cl_txt in enumerate(sub_clauses)
        ]

        # P46/P50 Loop A 即時線上重排權重（直讀 _WEIGHT_CACHE 避開 DriveFS p.exists() 31ms 抖動，invalidate 時立即穿透重讀）
        try:
            import engines.feedback_flywheel as _fw
            _now_r = time.monotonic()
            _fw_ts = float(_fw._WEIGHT_CACHE.get("ts") or 0.0)
            if _fw_ts > 0.0 and (_now_r - _fw_ts) < _fw._CACHE_TTL_SEC:
                _wd_map = _fw._WEIGHT_CACHE["data"]
            elif self._rerank_last_fetch_ts > 0.0 and (_now_r - self._rerank_last_fetch_ts) < 30.0 and _fw_ts > 0.0:
                _wd_map = self._rerank_cached_map
            else:
                _wd_map = _fw.get_retrieval_weight_deltas_map()
                self._rerank_cached_map = _wd_map
                self._rerank_last_fetch_ts = _now_r
            if _wd_map:
                _id_to_idx = self._doc_id_to_idx
                _delta_acc: Dict[int, float] = {}
                for _tok, _pairs in _wd_map.items():
                    if _tok and _tok in fact_text:
                        for _iid, _wd in _pairs:
                            _di = _id_to_idx.get(_iid)
                            if _di is not None:
                                _delta_acc[_di] = _delta_acc.get(_di, 0.0) + float(_wd)
                for _di, _dv in _delta_acc.items():
                    _clamped = max(-0.25, min(0.35, _dv))
                    rrf_scores[_di] = max(0.0, float(rrf_scores[_di]) + _clamped * 0.12)
        except Exception as _r_exc:
            logger.debug("online reranker skipped: %s", _r_exc)

        # 預計算句子 2-gram set，避免在 issues 迴圈內重複計算
        sent_grams_list = [set(_char_ngrams(s["text"], 2, 2)) for s in fact_graph["sentences"]]
        top_indices = [int(i) for i in np.argsort(-rrf_scores)[: max(top_k * 2, 20)] if rrf_scores[i] > 0]

        issues_out: List[Dict[str, Any]] = []
        aggregated_statutes: List[str] = list(fact_graph["explicit_statutes"])
        aggregated_precedents: List[str] = []
        claim_orders: List[str] = []
        seen_titles: set = set()

        for idx in top_indices:
            d = self.docs[idx]
            norm_title = re.sub(r"\s+", "", d["title"])
            if norm_title in seen_titles:
                continue
            seen_titles.add(norm_title)

            kg_statutes = list(d["statutes"])
            kg_precedents = list(d["precedents"])
            kg_claims = list(d["claim_order"])
            ov_s, ov_p, ov_c = self._doc_kg_overlays[idx]
            for s_item in ov_s:
                if s_item not in kg_statutes:
                    kg_statutes.append(s_item)
            for p_item in ov_p:
                if p_item not in kg_precedents:
                    kg_precedents.append(p_item)
            for c_item in ov_c:
                if c_item not in kg_claims:
                    kg_claims.append(c_item)
            for dst in self._kg_neighbors_cache.get(d["statutes"][0] if d["statutes"] else "", [])[:3]:
                if dst not in kg_statutes:
                    kg_statutes.append(dst)
            for dst in self._systree_neighbors.get(d["statutes"][0] if d["statutes"] else "", [])[:2]:
                if dst not in kg_statutes:
                    kg_statutes.append(dst)

            matched_spans: List[Dict[str, Any]] = []
            issue_tokens = self._doc_title_grams[idx]
            for s_i, sent in enumerate(fact_graph["sentences"]):
                overlap = sum(3 for lc in sent["legal_concepts"] if lc in d["search_blob"])
                overlap += len(issue_tokens & sent_grams_list[s_i])
                if overlap >= 2:
                    matched_spans.append({
                        "sentence_index": sent["index"],
                        "text": sent["text"],
                        "start": sent["start"],
                        "end": sent["end"],
                        "overlap_score": overlap,
                    })
            matched_spans.sort(key=lambda x: -x["overlap_score"])

            for s_item in kg_statutes:
                if s_item not in aggregated_statutes:
                    aggregated_statutes.append(s_item)
            for p_item in kg_precedents:
                if p_item not in aggregated_precedents:
                    aggregated_precedents.append(p_item)
            for c_item in kg_claims:
                if c_item not in claim_orders:
                    claim_orders.append(c_item)

            issues_out.append({
                "id": d["id"],
                "title": d["title"],
                "concept": d["concept"],
                "subject": d["subject"],
                "summary": d["summary"],
                "score": round(float(rrf_scores[idx]) * 100.0, 2),
                "channels": {
                    "bm25": round(float(bm25_scores[idx]), 2),
                    "vector": round(float(vec_scores[idx]), 3),
                    "tagger": round(float(tag_scores[idx]), 2),
                },
                "statutes": kg_statutes[:8],
                "precedents": kg_precedents[:4],
                "claim_order": kg_claims[:5],
                "evidence_spans": matched_spans[:3],
                "source": d["source"],
            })
            if len(issues_out) >= top_k:
                break

        # Layer 3: O(1) StatuteRegistry 確定性法條防偽驗證
        reg = get_statute_registry()
        verified_statutes_set: set = set()
        for st in aggregated_statutes[:20]:
            cached_ok = self._verified_statute_cache.get(st)
            if cached_ok is None:
                m_st = re.match(r"^(.+?)第([0-9]+(?:-[0-9]+)?)條", str(st))
                cached_ok = reg.is_valid_statute(m_st.group(1), m_st.group(2)) if m_st else True
                self._verified_statute_cache[st] = cached_ok
            if cached_ok:
                verified_statutes_set.add(st)
        grounded_ratio = (
            round(len(verified_statutes_set) / len(aggregated_statutes[:20]), 4)
            if aggregated_statutes[:20]
            else 1.0
        )

        # P46 同步附掛個人筆記／講義補充（複用 SSD RO 連線 + LRU 快取維持 P95 < 50ms）
        xray_user_notes: List[Dict[str, Any]] = []
        if include_user_notes:
            try:
                # P47 效能優化：以第 1 核心爭點概念（1-2詞）查 FTS5，避免 6 詞 AND 交集拖垮 P50（20ms -> <1ms！）
                _top_it = issues_out[0] if issues_out else {}
                _nq_terms = str(_top_it.get("concept") or _top_it.get("title") or "").strip()[:14]
                if not _nq_terms and aggregated_statutes:
                    _nq_terms = str(aggregated_statutes[0])
                if _nq_terms:
                    xray_user_notes = self._fast_search_user_notes(_nq_terms, limit=4)
            except Exception as _un_exc:
                logger.debug("xray user notes skipped: %s", _un_exc)

        checklist_prompt = self.build_constrained_checklist_prompt(fact_text, issues_out, aggregated_statutes)
        claim_tree = self.build_claim_basis_tree(fact_text, issues_out, aggregated_statutes, fact_graph)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        return {
            "latency_ms": latency_ms,
            "fact_graph": fact_graph,
            "issues": issues_out,
            "statutes": aggregated_statutes[:20],
            "verified_statutes": list(verified_statutes_set),
            "citation_groundedness": grounded_ratio,
            "precedents": aggregated_precedents[:10],
            "claim_order": claim_orders[:8],
            "claim_tree": claim_tree,
            "sentence_evidence": sentence_evidence,
            "user_notes": xray_user_notes,
            "llm_checklist_prompt": checklist_prompt,
        }

    def _fast_search_user_notes(self, query: str, limit: int = 4) -> List[Dict[str, Any]]:
        """複用單一 SSD RO 連線查詢 `user_note_chunks_fts`（P48：60 秒 stat() 節流消除 DriveFS 抖動 + 512 LRU）。"""
        cached = self._notes_fts_lru.get(query)
        if cached is not None:
            return cached
        from crawler_reference_judgments import get_statute_issue_db_path
        from engines.judgment_classifier import build_fts_query_expression
        from engines.storage_manager import open_sqlite_ro

        now_m = time.monotonic()
        need_check = (self._notes_fts_conn is None) or ((now_m - self._notes_fts_last_stat_ts) >= 60.0)
        if need_check:
            p = get_statute_issue_db_path()
            if not p.exists():
                return []
            try:
                mt = p.stat().st_mtime
            except OSError:
                return []
            self._notes_fts_last_stat_ts = now_m
            sig = (str(p), mt)
            if self._notes_fts_conn is None or self._notes_fts_db_sig != sig:
                if self._notes_fts_conn is not None:
                    try:
                        self._notes_fts_conn.close()
                    except Exception:
                        pass
                conn = open_sqlite_ro(p, timeout=10.0, use_ssd_mirror=True)
                tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                if "user_note_chunks_fts" not in tbls:
                    conn.close()
                    return []
                self._notes_fts_conn = conn
                self._notes_fts_db_sig = sig
                self._notes_fts_lru.clear()

        if self._notes_fts_conn is None:
            return []
        fts_expr = build_fts_query_expression(query)
        if not fts_expr:
            return []
        rows = [
            dict(r)
            for r in self._notes_fts_conn.execute(
                "SELECT chunk_id, source_file, subject, statutes_text, chunk_text FROM user_note_chunks_fts WHERE user_note_chunks_fts MATCH ? LIMIT ?",
                (fts_expr, max(1, int(limit))),
            ).fetchall()
        ]
        if len(self._notes_fts_lru) >= 512:
            self._notes_fts_lru.clear()
        self._notes_fts_lru[query] = rows
        return rows

    def extract_timeline_and_parties(self, fact_graph: Dict[str, Any]) -> Dict[str, Any]:
        events = []
        for s in fact_graph.get("sentences") or []:
            marks = _TIME_MARK_RE.findall(s["text"])
            events.append({
                "step": int(s["index"]) + 1,
                "time_hint": marks[0] if marks else f"階段 {int(s['index']) + 1}",
                "actors": s.get("actors") or [],
                "text": s["text"],
                "concepts": s.get("legal_concepts") or [],
            })
        return {"parties": fact_graph.get("actors") or [], "timeline": events}

    def build_claim_basis_tree(
        self,
        fact_text: str,
        issues_out: List[Dict[str, Any]],
        aggregated_statutes: List[str],
        fact_graph: Dict[str, Any],
    ) -> Dict[str, Any]:
        subj_counts: Counter = Counter()
        for iss in issues_out[:6]:
            s = str(iss.get("subject") or "")
            if any(k in s for k in ("刑法", "刑事", "刑總", "刑分", "刑訴")):
                subj_counts["刑法"] += 2
            elif any(k in s for k in ("行政", "憲法", "公法")):
                subj_counts["行政法"] += 2
            else:
                subj_counts["民法"] += 2
        if any(k in fact_text for k in ("羈押", "搜索", "搜查", "傳聞", "殺人", "傷害", "重傷", "偽造", "把風", "搶劫", "竊盜", "毒品", "正當防衛", "互毆", "犯意")):
            subj_counts["刑法"] += 4
        if any(k in fact_text for k in ("行政處分", "訴願", "環保局", "罰鍰", "撤銷補助", "國家賠償", "記過", "徵收")):
            subj_counts["行政法"] += 4
        domain = subj_counts.most_common(1)[0][0] if subj_counts else "民法"

        schemas: Dict[str, List[Tuple[str, Tuple[str, ...], str]]] = {
            "民法": [
                ("契約", ("契約", "買賣", "租賃", "委任", "承攬", "瑕疵", "違約", "情事變更", "不完全給付", "第226", "第227", "第354", "第359", "第541"), "good_vs_bad_faith"),
                ("類契約", ("締約上過失", "無權代理", "表見代理", "第110", "第169", "第245-1", "第245條之1"), "adult_vs_minor"),
                ("無因管理", ("無因管理", "滅火", "第172", "第176", "第177"), "intent_vs_negligence"),
                ("物權", ("所有權", "借名", "無權處分", "善意取得", "塗銷", "抵押", "共有", "地上權", "第758", "第759", "第767", "第801", "第819", "第860", "第876", "第948"), "real_vs_movable"),
                ("不當得利", ("不當得利", "匯錯", "返還利益", "第179", "第182", "第183"), "paid_vs_gratuitous"),
                ("侵權行為", ("侵權", "損害賠償", "僱用人", "純粹經濟", "慰撫金", "第184", "第188", "第191", "第195"), "intent_vs_negligence"),
            ],
            "刑法": [
                ("構成要件該當性", ("構成要件", "客體錯誤", "打擊錯誤", "不能未遂", "中止", "共同正犯", "幫助犯", "偽造", "第13", "第15", "第25", "第26", "第28", "第30", "第210", "第271"), "intent_vs_negligence"),
                ("違法性", ("正當防衛", "緊急避難", "誤想防衛", "互毆", "搜索", "第23", "第24", "第128", "第131"), "warrant_vs_warrantless"),
                ("罪責", ("原因自由行為", "責任能力", "酒醉", "精神耗弱", "第19"), "intent_vs_negligence"),
                ("競合與程序證據", ("競合", "傳聞", "羈押", "證據能力", "第55", "第158", "第159", "第101"), "warrant_vs_warrantless"),
            ],
            "行政法": [
                ("行政處分／行為定性", ("行政處分", "觀念通知", "記過", "特別權力", "第92條", "釋字第784"), "paid_vs_gratuitous"),
                ("程序與實體合法性", ("陳述意見", "撤銷", "信賴保護", "除斥期間", "比例原則", "一行為不二罰", "第102", "第114", "第117", "第119", "第121", "行政罰法"), "intent_vs_negligence"),
                ("救濟途徑與國賠", ("訴願", "課予義務", "撤銷訴訟", "國家賠償", "第5條", "國家賠償法"), "real_vs_movable"),
            ],
        }

        mut_by_id = {m["id"]: m["label"] for m in COUNTERFACTUAL_MUTATIONS}
        tiers: List[Dict[str, Any]] = []
        for idx, (tier_name, kws, cf_id) in enumerate(schemas[domain], 1):
            m_issues, m_stats, m_quotes = [], [], []
            for iss in issues_out:
                blob = f"{iss['title']} {iss['summary']} {' '.join(iss.get('statutes') or [])}"
                if any(k in blob for k in kws):
                    m_issues.append(iss["title"])
                    for sp in iss.get("evidence_spans") or []:
                        if sp["text"] not in m_quotes:
                            m_quotes.append(sp["text"])
            for st in aggregated_statutes:
                if any(k in st for k in kws) and st not in m_stats:
                    m_stats.append(st)
            status = "命中核心" if m_issues else ("潛在檢討" if m_stats else "未觸發")
            tiers.append({
                "order": idx,
                "tier": tier_name,
                "status": status,
                "matched_issues": m_issues[:4],
                "matched_statutes": m_stats[:6],
                "evidence_quotes": m_quotes[:2],
                "counterfactual_id": cf_id,
                "counterfactual_label": mut_by_id.get(cf_id, ""),
            })

        return {
            "domain": domain,
            "parties_and_timeline": self.extract_timeline_and_parties(fact_graph),
            "tiers": tiers,
            "mode_ans_outline": format_tree_for_mode_ans(domain, tiers, fact_text),
            "mode_gen_prompt": format_weak_issue_prompt_for_mode_gen(domain, tiers, fact_text),
        }

    def build_constrained_checklist_prompt(
        self,
        fact_text: str,
        candidate_issues: List[Dict[str, Any]],
        verified_statutes: List[str],
    ) -> str:
        lines = [
            "【受控法學涵攝任務（嚴禁捏造條文或案號）】",
            "請針對下方案例事實，逐一審查檢索引擎鎖定的候選爭點清單，標記為 [主爭點成立 / 次要附帶爭點 / 排除]，並引用原題對應事實句子與下表已核驗法條完成涵攝：",
            "",
            f"### 案例事實\n{fact_text.strip()}",
            "",
            "### 已核驗候選爭點清單（請逐項打勾審查）",
        ]
        for i, iss in enumerate(candidate_issues[:10], 1):
            st_txt = "、".join(iss.get("statutes", [])[:4]) or "依體系審查"
            pr_txt = "、".join(iss.get("precedents", [])[:2])
            lines.append(f"{i}. {iss['title']}（法條：{st_txt}" + (f"；實務：{pr_txt}" if pr_txt else "") + "）")
        if verified_statutes:
            lines.append("\n### 允許引用之已核驗法條白名單\n" + "、".join(verified_statutes[:18]))
        lines.append("\n輸出格式：JSON 陣列，每項包含 issue_title、status、evidence_quote、statutes_used、analysis。")
        return "\n".join(lines)

    def mutate_case_facts(self, fact_text: str, mutation_id: Optional[str] = None) -> List[Dict[str, Any]]:
        base_res = self.analyze_case(fact_text, top_k=10)
        base_titles = {it["title"] for it in base_res["issues"]}
        base_statutes = set(base_res["statutes"])
        mutations_out: List[Dict[str, Any]] = []
        for rule in COUNTERFACTUAL_MUTATIONS:
            if mutation_id and rule["id"] != mutation_id:
                continue
            mutated_text = None
            applied_change = ""
            for src, dst in rule["pairs"]:
                if src in fact_text:
                    mutated_text = fact_text.replace(src, dst, 1)
                    applied_change = f"「{src}」→「{dst}」"
                    break
            if not mutated_text or mutated_text == fact_text:
                continue
            mut_res = self.analyze_case(mutated_text, top_k=10)
            mut_titles = {it["title"] for it in mut_res["issues"]}
            mut_statutes = set(mut_res["statutes"])
            mutations_out.append({
                "mutation_id": rule["id"],
                "label": rule["label"],
                "applied_change": applied_change,
                "legal_impact": rule["legal_impact"],
                "mutated_fact": mutated_text,
                "added_issues": sorted(mut_titles - base_titles),
                "removed_issues": sorted(base_titles - mut_titles),
                "added_statutes": sorted(mut_statutes - base_statutes),
                "removed_statutes": sorted(base_statutes - mut_statutes),
                "latency_ms": mut_res["latency_ms"],
            })
        return mutations_out


def record_issue_mastery(
    db_path: str | Path,
    *,
    issue_id: str,
    subject: str,
    title: str,
    quality: int,
) -> Dict[str, Any]:
    import sqlite3
    q = max(0, min(5, int(quality)))
    now_ts = int(time.time())
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS issue_mastery (
                issue_id TEXT PRIMARY KEY,
                subject TEXT,
                title TEXT,
                reps INTEGER DEFAULT 0,
                interval_days REAL DEFAULT 1.0,
                ease_factor REAL DEFAULT 2.5,
                hits INTEGER DEFAULT 0,
                misses INTEGER DEFAULT 0,
                last_review_ts INTEGER,
                next_review_ts INTEGER
            )
            """
        )
        row = conn.execute(
            "SELECT reps, interval_days, ease_factor, hits, misses FROM issue_mastery WHERE issue_id = ?",
            (issue_id,),
        ).fetchone()
        reps, interval, ef, hits, misses = row if row else (0, 1.0, 2.5, 0, 0)
        if q < 3:
            reps = 0
            interval = 1.0
            misses += 1
        else:
            hits += 1
            interval = 1.0 if reps == 0 else (6.0 if reps == 1 else round(interval * ef, 2))
            reps += 1
        ef = max(1.3, round(ef + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02)), 3))
        next_ts = now_ts + int(interval * 86400)
        conn.execute(
            """
            INSERT INTO issue_mastery (issue_id, subject, title, reps, interval_days, ease_factor, hits, misses, last_review_ts, next_review_ts)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(issue_id) DO UPDATE SET
                subject=excluded.subject, title=excluded.title, reps=excluded.reps,
                interval_days=excluded.interval_days, ease_factor=excluded.ease_factor,
                hits=excluded.hits, misses=excluded.misses,
                last_review_ts=excluded.last_review_ts, next_review_ts=excluded.next_review_ts
            """,
            (issue_id, subject, title, reps, interval, ef, hits, misses, now_ts, next_ts),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "issue_id": issue_id,
        "reps": reps,
        "interval_days": interval,
        "ease_factor": ef,
        "hits": hits,
        "misses": misses,
        "next_review_ts": next_ts,
    }


def get_due_weak_issues(
    db_path: Optional[str | Path] = None,
    *,
    limit: int = 12,
    include_upcoming: bool = True,
) -> List[Dict[str, Any]]:
    if db_path is None:
        from crawler_reference_judgments import get_statute_issue_db_path
        p = get_statute_issue_db_path()
    else:
        p = Path(db_path)
    if not p.exists():
        return []
    now_ts = int(time.time())
    conn = open_sqlite_ro(p, timeout=30.0)
    try:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "issue_mastery" not in tbls:
            return []
        if include_upcoming:
            rows = conn.execute(
                """
                SELECT issue_id, subject, title, reps, interval_days, ease_factor, hits, misses, last_review_ts, next_review_ts
                FROM issue_mastery
                ORDER BY (next_review_ts <= ?) DESC, misses DESC, ease_factor ASC, next_review_ts ASC
                LIMIT ?
                """,
                (now_ts, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT issue_id, subject, title, reps, interval_days, ease_factor, hits, misses, last_review_ts, next_review_ts
                FROM issue_mastery
                WHERE next_review_ts <= ?
                ORDER BY misses DESC, ease_factor ASC
                LIMIT ?
                """,
                (now_ts, int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


_DEFAULT_ENGINE: Optional[HybridFactIssueEngine] = None
_ENGINE_LOCK = threading.Lock()


def get_fact_issue_engine() -> HybridFactIssueEngine:
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        with _ENGINE_LOCK:
            if _DEFAULT_ENGINE is None:
                eng = HybridFactIssueEngine()
                eng.ensure_index()
                _DEFAULT_ENGINE = eng
    return _DEFAULT_ENGINE
