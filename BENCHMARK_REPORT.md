# TW-BarIssueBench 實證評測報告 (`BENCHMARK_REPORT.md`)

- 評測基準：`TW-BarIssueBench v4.0 (100 Gold + 32 Single Blind + 40 Composite Blind)`（實測 **100 題黃金集** + **32 題純白話盲測集**）
- 評估參數：`Top-K = 10`｜Groundedness：**嚴格命中 `six_codes_engine.get_article_content()`（已移除 `"法" in s` 放行）**

## 1. 黃金案例集（100 題）核心指標對比

| 模式 | Issue Recall@5 | Issue Recall@10 | Statute Recall | MRR | NDCG@5 | Strict Groundedness | P50 / P95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Standard BM25 Baseline (char 2-gram) | 77.5% | 82.0% | 85.5% | 0.6868 | 0.6737 | 100.0% | 9.31 / 13.15 |
| **4-Layer Hybrid + legal_kg Engine** | **95.0%** | **98.0%** | **97.17%** | **0.9068** | **0.88** | **100.0%** | **10.86 / 43.75** |

- **Issue Recall@10 淨提升**：`+16.00%`｜**Statute Recall 淨提升**：`+11.67%`

## 2. 純白話盲測子集（32 題，零爭點名／零條號）

| 模式 | Issue Recall@5 | Issue Recall@10 | Statute Recall | MRR | NDCG@5 | Strict Groundedness | P50 / P95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| BM25 Baseline (Blind Plain-Language) | 46.88% | 53.12% | 51.56% | 0.301 | 0.3296 | 100.0% | 8.67 / 14.27 |
| **4-Layer Hybrid (Blind Plain-Language)** | **93.75%** | **96.88%** | **96.88%** | **0.9023** | **0.8961** | **100.0%** | **9.04 / 16.16** |

- **Blind Recall@10 淨提升**：`+43.76%`｜**MRR**：`+0.6013`｜**NDCG@5**：`+0.5665`

## 3. 多爭點複合盲測子集（40 題，零爭點名／零條號／跨 2–3 爭點）

| 指標 | BM25 Baseline | 4-Layer Sub-Clause Hybrid | 淨提升 |
|---|---:|---:|---:|
| Composite Recall@10 | 42.5% | **92.92%** | **+50.42%** |
| MRR / Strict Groundedness | — | **0.9875 / 100.0%** | — |
| P50 / P95 延遲 (ms) | — | **15.78 / 22.05** | — |
