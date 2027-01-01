# TW-BarIssueBench 實證評測報告 (`BENCHMARK_REPORT.md`)

- 評測基準：`TW-BarIssueBench v4.0 (100 Gold + 32 Single Blind + 40 Composite Blind)`（實測 **100 題黃金集** + **32 題純白話盲測集** + **40 題多爭點複合盲測集**）
- 評估參數：`Top-K = 10`｜Groundedness：**嚴格命中 `six_codes_engine.get_article_content()`（已移除 `"法" in s` 放行）**
- 本次版本：**P49 (v5.5)**（`statute_issue_index.db` 270.23 MB + `%TEMP%` SSD RO mirror `max_mirror_mb=512` + Exploration 2 跨軌協同 `statute_system_trees` & `distilled_exam_rubrics`）

## 1. 黃金案例集（100 題）核心指標對比（P49 Standalone）

| 模式 | Issue Recall@5 | Issue Recall@10 | Statute Recall | MRR | NDCG@5 | Strict Groundedness | P50 / P95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Standard BM25 Baseline (char 2-gram) | 78.0% | 82.5% | 87.33% | 0.6876 | 0.6742 | 100.0% | 10.27 / 13.58 |
| **4-Layer Hybrid + legal_kg Engine (P49)** | **96.0%** | **98.5%** | **98.5%** | **0.9099** | **0.8846** | **100.0%** | **33.2 / 95.5** |

- **Issue Recall@10 淨提升**：`+16.00%`｜**Statute Recall 淨提升**：`+11.17%`（`98.5%` 為歷版新高！）
- **暖機獨立量測參考**（`ablate_exp2.py`，無同時並行腳本）：`Gold P50 = 14.88 ms / P95 = 26.49 ms`；`run_exp2.py`：`Gold P50 = 20.59 ms / P95 = 50.52 ms`（Blind `17.83 / 24.84 ms`）。

## 2. 純白話盲測子集（32 題，零爭點名／零條號）

| 模式 | Issue Recall@5 | Issue Recall@10 | Statute Recall | MRR | NDCG@5 | Strict Groundedness | P50 / P95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| BM25 Baseline (Blind Plain-Language) | 46.88% | 53.12% | 51.56% | 0.301 | 0.3296 | 100.0% | 10.66 / 15.49 |
| **4-Layer Hybrid (Blind Plain-Language, P49)** | **93.75%** | **96.88%** | **96.88%** | **0.9008** | **0.8947** | **100.0%** | **34.4 / 59.88** |

- **Blind Recall@10 淨提升**：`+43.76%`｜**MRR**：`+0.5998`｜**NDCG@5**：`+0.5651`

## 3. 多爭點複合盲測子集（40 題，零爭點名／零條號／跨 2–3 爭點）

| 指標 | BM25 Baseline | 4-Layer Sub-Clause Hybrid (P49) | 淨提升 |
|---|---:|---:|---:|
| Composite Recall@10 | 45.0% | **92.92%** | **+47.92%** |
| MRR / Strict Groundedness | — | **0.975 / 100.0%** | — |
| P50 / P95 延遲 (ms) | — | **35.72 / 55.24** | — |

> 註：單獨執行 `ablate_exp2.py` 暖機量測得 `Comp MRR = 0.9875`（`0.975` vs `0.9875` 差異源自 `set`/`dict` 雜湊序對單一同分題之平手排序）。

---

## 4. 跨版本實證對照表（P44 / P46 / P47 / P48 / P49，來源：Git 歷史實測快照）

| 版本 | Gold R@5 | Gold R@10 | Gold Statute | Gold MRR | Gold NDCG@5 | Gold P50 / P95 (ms) | Single Blind R@10 | Comp Blind R@10 | Strict Groundedness |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **P44 (`6897a1d`)** | 95.0% | 98.0% | 97.17% | 0.9068 | 0.88 | 10.86 / 43.75 | 96.88% | 92.92% | 100.0% |
| **P46 (`cae3897`)** | 95.0% | 98.0% | 96.17% | 0.9068 | 0.88 | 30.59 / 46.65 | 96.88% | 92.92% | 100.0% |
| **P47 (`a13d3a5`)** | 96.0% | 98.5% | 98.0% | 0.9083 | 0.8833 | 44.81 / 157.53 | 96.88% | 92.92% | 100.0% |
| **P48 (`775b169`)** | 96.0% | 98.5% | 98.0% | 0.9083 | 0.8833 | 26.36 / 50.05 | 96.88% | 92.92% | 100.0% |
| **P49（本版 Standalone）** | **96.0%** | **98.5%** | **98.5%** | **0.9099** | **0.8846** | **33.2 / 95.5*** | **96.88%** | **92.92%** | **100.0%** |

- `*` P49 同引擎暖機消融量測：`Gold P50 = 14.88 ms / P95 = 26.49 ms`；首輪 EXP2 基準對照：`Gold P50 = 20.59 ms / P95 = 50.52 ms`（Blind `17.83 / 24.84 ms`）。

---

## 5. P49 開放探索 Keep-or-Revert 實驗紀錄

### Exploration 1：SSD RO Mirror 體積門檻調升（`engines/storage_manager.py`）
- **問題**：P49 發布後 `data/statute_issue_index.db` 成長至 **`270.23 MB`**（`283,353,088 B`），超過原 `max_mirror_mb = 160` 門檻，導致唯讀查詢退回 DriveFS 隨機 I/O。
- **變更**：將 `resolve_fast_ro_path()` 預設 `max_mirror_mb` 由 `160` 調升至 **`512`**（仍安全繞過 16.7 GB `judicial_1m_index.db` 母庫）。
- **量測目標**：`query_service.get_statute_detail_bundle("民法", "184")`（回傳 `issues=6, refined=8, rubrics=6, tree=True`）：

| 條件 | `cold` (首次查詢) | `warm` (二次查詢) | 路徑 | 決議 |
|---|---:|---:|---|---|
| BEFORE (`max_mirror_mb=160`) | **81.77 s** | **87.61 s** | DriveFS 直讀 | — |
| AFTER (`max_mirror_mb=512`) | **6.00 s** | **0.93 s** | `%TEMP%\lawexam_ro_cache\` SSD | **KEEP（cold 13.6x / warm 94.2x 加速）** |

### Exploration 2：跨軌協同增強（`engines/fact_reasoner.py`）
- **設計**：於 `ensure_index()` 一次性自 SSD RO mirror 載入（零查詢期 DriveFS `stat()` 抖動）：
  1. **Track 5 (`statute_system_trees`)**：高權重（`weight >= 4.0`）`concurrence_and_related` 競合鄰居（**122 條法條**，每條最多附掛 2 條已核驗關聯條文）。
  2. **Track 3 (`distilled_exam_rubrics`)**：專精 `must_hit_keywords`（長度 3–10、`df <= 18`）倒排索引（**155 組高辨識關鍵字**，命中時加權 `tag_scores += 0.8`）。
- **對照實測**（相同 `TW-BarIssueBench v4.0` 腳本）：

| 組別 | Gold R@5 / R@10 | Gold Statute | Gold MRR | Gold NDCG@5 | Gold P50 / P95 (ms) | Blind R@10 | Comp R@10 / MRR | Groundedness |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| P49 Baseline（未啟用 EXP2） | 96.0% / 98.5% | 98.0% | 0.9083 | 0.8833 | 43.73 / 181.05 | 96.88% | 92.92% / 0.9875 | 100.0% |
| **EXP2（Track 5 + Track 3，`run_exp2.py`）** | **96.0% / 98.5%** | **98.5% (+0.50%)** | **0.9099 (+0.0016)** | **0.8846 (+0.0013)** | **20.59 / 50.52** | **96.88%** | **92.92% / 0.975** | **100.0%** |
| 消融：`SYSTREE_ONLY`（`ablate_exp2.py`） | — | — | 0.9083 | — | 17.95 / 43.92 | — | — / 0.9875 | — |
| 消融：`SYSTREE+RUBRIC`（`ablate_exp2.py`） | — | — | **0.9099** | — | **14.88 / 26.49** | — | — / **0.9875** | — |

- **逐題正向變化（零退化）**：
  - `TW-CIV-23`（民法不當得利）：`Statute Recall 0.50 → 1.00`（Track 5 `民法第179條 → 民法第181條` `CURATED_CONCURRENCE` 命中）。
  - `TW-CRP-92`（刑訴）：`MRR 0.333 → 0.500`（Track 3 `must_hit_keywords` 加權命中）。
- **決議**：**KEEP**（Gold `Statute Recall` 達 **98.5%**、`MRR` **0.9099**、`NDCG@5` **0.8846** 皆創歷版新高，零 Gold 退化，`Strict Groundedness 100.0%`，且消融實測延遲優於基準與 `SYSTREE_ONLY`）。
