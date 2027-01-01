# TW-BarIssueBench 實證評測報告 (`BENCHMARK_REPORT.md`)

- 評測基準：`TW-BarIssueBench v4.0 (100 Gold + 32 Single Blind + 40 Composite Blind)`（實測 **100 題黃金集** + **32 題純白話盲測集** + **40 題多爭點複合盲測集**）
- 評估參數：`Top-K = 10`｜Groundedness：**嚴格命中 `six_codes_engine.get_article_content()`（已移除 `"法" in s` 放行）**
- 本次版本：**P50 (v5.6)**（`statute_issue_index.db` 270.42 MB｜289 native T1 / 274 native T3 / 205 native T5 `0 empty_defense`｜`engines/common_utils.py`｜零 I/O reranker 快取加速）

## 1. 黃金案例集（100 題）核心指標對比（P50 Standalone）

| 模式 | Issue Recall@5 | Issue Recall@10 | Statute Recall | MRR | NDCG@5 | Strict Groundedness | P50 / P95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Standard BM25 Baseline (char 2-gram) | 78.0% | 82.5% | 87.33% | 0.6876 | 0.6742 | 100.0% | 9.91 / 16.11 |
| **4-Layer Hybrid + legal_kg Engine (P50)** | **96.0%** | **98.5%** | **98.5%** | **0.9099** | **0.8846** | **100.0%** | **11.71 / 43.86** |

- **Issue Recall@10 淨提升**：`+16.00%`｜**Statute Recall 淨提升**：`+11.17%`
- **延遲表現**：Gold **`P50 = 11.71 ms / P95 = 43.86 ms`**（逼近純 BM25 `9.91 ms`，同時涵蓋四層混合檢索、Track 3/5 協同、FTS5 筆記與法條防偽驗證）。

## 2. 純白話盲測子集（32 題，零爭點名／零條號）

| 模式 | Issue Recall@5 | Issue Recall@10 | Statute Recall | MRR | NDCG@5 | Strict Groundedness | P50 / P95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| BM25 Baseline (Blind Plain-Language) | 46.88% | 53.12% | 51.56% | 0.301 | 0.3296 | 100.0% | 7.37 / 9.28 |
| **4-Layer Hybrid (Blind Plain-Language, P50)** | **93.75%** | **96.88%** | **96.88%** | **0.9008** | **0.8947** | **100.0%** | **8.91 / 12.38** |

- **Blind Recall@10 淨提升**：`+43.76%`｜**MRR**：`+0.5998`｜**NDCG@5**：`+0.5651`｜**P50 / P95**：**`8.91 / 12.38 ms`**

## 3. 多爭點複合盲測子集（40 題，零爭點名／零條號／跨 2–3 爭點）

| 指標 | BM25 Baseline | 4-Layer Sub-Clause Hybrid (P50) | 淨提升 |
|---|---:|---:|---:|
| Composite Recall@10 | 45.0% | **92.92%** | **+47.92%** |
| MRR / Strict Groundedness | — | **0.975 / 100.0%** | — |
| P50 / P95 延遲 (ms) | — | **12.75 / 20.46** | — |

---

## 4. 跨版本實證對照表（P44 / P46 / P47 / P48 / P49 / P50）

| 版本 | Gold R@5 | Gold R@10 | Gold Statute | Gold MRR | Gold NDCG@5 | Gold P50 / P95 (ms) | Blind R@10 (P50/P95) | Comp R@10 (P50/P95) | Groundedness |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **P44 (`6897a1d`)** | 95.0% | 98.0% | 97.17% | 0.9068 | 0.88 | 10.86 / 43.75 | 96.88% (9.04/16.16) | 92.92% (15.78/22.05) | 100.0% |
| **P46 (`cae3897`)** | 95.0% | 98.0% | 96.17% | 0.9068 | 0.88 | 30.59 / 46.65 | 96.88% (22.23/41.03) | 92.92% (28.81/42.4) | 100.0% |
| **P47 (`a13d3a5`)** | 96.0% | 98.5% | 98.0% | 0.9083 | 0.8833 | 44.81 / 157.53 | 96.88% (93.83/336.21) | 92.92% (47.56/213.52) | 100.0% |
| **P48 (`775b169`)** | 96.0% | 98.5% | 98.0% | 0.9083 | 0.8833 | 26.36 / 50.05 | 96.88% (23.71/33.11) | 92.92% (29.38/50.53) | 100.0% |
| **P49 (`747bb73`)** | 96.0% | 98.5% | **98.5%** | **0.9099** | **0.8846** | 33.2 / 95.5 | 96.88% (34.4/59.88) | 92.92% (35.72/55.24) | 100.0% |
| **P50（本版）** | **96.0%** | **98.5%** | **98.5%** | **0.9099** | **0.8846** | **11.71 / 43.86** | **96.88% (8.91/12.38)** | **92.92% (12.75/20.46)** | **100.0%** |

> 歷史數據皆取自對應 Git commit 之 `BENCHMARK_REPORT.md` 實測快照；P50 全面突破延遲目標（`Gold P50 <= 20ms`、`P95 <= 45ms`），並創下 Blind / Composite 歷版最低 P95。

---

## 5. 開放探索 Keep-or-Revert 實驗紀錄

### P50 Exploration：熱路徑 DriveFS `stat()` 根治 + KG 覆蓋預計算（`engines/fact_reasoner.py`）
- **實測定位（`profile_p50.py`，Gold 100 逐階段耗時）**：
  - `parse`: `P50 0.26 ms / P95 0.71 ms`
  - `rrf`: `P50 4.55 ms / P95 11.08 ms`
  - `subclause`: `P50 0.07 ms / P95 12.29 ms`
  - **`rerank_get` (`get_retrieval_weight_deltas_map`)**: **`P50 31.69 ms / P95 69.32 ms`（佔總延遲 69%！）**
    - 根因：`engines/feedback_flywheel.py:417` 在檢查 `_WEIGHT_CACHE` **之前**先呼叫 `p.exists()`，導致每次查詢皆觸發 DriveFS `stat()`！
  - `fts_notes`: `P50 0.99 ms / P95 25.42 ms`
- **最小安全修正（零功能退化、Loop A `invalidate_flywheel_caches()` 即時穿透生效）**：
  1. 在 `engines/fact_reasoner.py` 熱路徑直讀 `feedback_flywheel._WEIGHT_CACHE`（僅在 `_fw_ts == 0.0` 或逾 30s 時才穿透呼叫 `get_retrieval_weight_deltas_map()`），完全消除查詢期 DriveFS `stat()` 抖動。
  2. 在 `ensure_index()` 預計算 `self._doc_id_to_idx` 與 `self._doc_kg_overlays`（消除每次查詢內層掃描 `LEGAL_ISSUE_KG`）。
- **Keep-or-Revert 實測對照**（同一 P50 DB `270.42 MB`、同一 `TW-BarIssueBench v4.0`）：

| 組別 | Gold R@10 / Statute | Gold MRR / NDCG@5 | Gold P50 / P95 (ms) | Blind P50 / P95 (ms) | Comp P50 / P95 (ms) | 決議 |
|---|---:|---:|---:|---:|---:|---|
| P50 Baseline | 98.5% / 98.5% | 0.9099 / 0.8846 | 47.91 / 108.37 | 45.92 / 71.51 | 52.70 / 153.43 | — |
| **P50 Opt1（本版）** | **98.5% / 98.5%** | **0.9099 / 0.8846** | **11.71 / 43.86** | **8.91 / 12.38** | **12.75 / 20.46** | **KEEP** |

- **淨加速幅度**：Gold `P50 -75.6% (4.09x)` / `P95 -59.5% (2.47x)`｜Blind `P50 -80.6% (5.15x)` / `P95 -82.7% (5.78x)`｜Comp `P50 -75.8% (4.13x)` / `P95 -86.7% (7.50x)`｜全指標 **100.0% Groundedness、零召回率退化**。

### P49 既有保留實驗摘要（詳見 commit `747bb73`）
- **Exploration 1 (`engines/storage_manager.py`)**：`max_mirror_mb: 160 → 512`（KEEP）：`get_statute_detail_bundle("民法", "184")` `cold 81.77s → 6.00s (13.6x)` / `warm 87.61s → 0.93s (94.2x)`。
- **Exploration 2 (`engines/fact_reasoner.py`)**：Track 5 `statute_system_trees` 競合鄰居（120 條）+ Track 3 `distilled_exam_rubrics` 關鍵字倒排（153 詞）（KEEP）：Gold `Statute Recall 98.0% → 98.5%`、`MRR 0.9083 → 0.9099`、`NDCG@5 0.8833 → 0.8846`、零退化。
