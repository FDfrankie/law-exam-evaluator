# TW-BarIssueBench 實證評測報告 (`BENCHMARK_REPORT.md`)

- 評測基準：`TW-BarIssueBench v3.0 (100 Gold + 32 Blind Plain-Language)`（實測 **100 題黃金集** + **32 題純白話盲測集**）
- 評估參數：`Top-K = 10`｜Groundedness：**嚴格命中 `six_codes_engine.get_article_content()`（已移除 `"法" in s` 放行）**

## 1. 黃金案例集（100 題）核心指標對比

| 模式 | Issue Recall@5 | Issue Recall@10 | Statute Recall | MRR | NDCG@5 | Strict Groundedness | P50 / P95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Standard BM25 Baseline (char 2-gram) | 77.5% | 82.0% | 85.5% | 0.6868 | 0.6737 | 100.0% | 5.19 / 10.7 |
| **4-Layer Hybrid + legal_kg Engine** | **95.0%** | **98.0%** | **96.67%** | **0.9068** | **0.88** | **100.0%** | **26.18 / 36.59** |

- **Issue Recall@10 淨提升**：`+16.00%`｜**Statute Recall 淨提升**：`+11.17%`

## 2. 純白話盲測子集（32 題，零爭點名／零條號）

| 模式 | Issue Recall@5 | Issue Recall@10 | Statute Recall | MRR | NDCG@5 | Strict Groundedness | P50 / P95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| BM25 Baseline (Blind Plain-Language) | 46.88% | 53.12% | 51.56% | 0.301 | 0.3296 | 100.0% | 6.77 / 8.72 |
| **4-Layer Hybrid (Blind Plain-Language)** | **90.62%** | **93.75%** | **93.75%** | **0.8711** | **0.8648** | **100.0%** | **28.47 / 34.37** |

- **Blind Recall@10 淨提升**：`+40.63%`｜**MRR**：`+0.5701`｜**NDCG@5**：`+0.5352`
