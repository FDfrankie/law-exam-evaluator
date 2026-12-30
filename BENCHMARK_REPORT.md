# TW-BarIssueBench 實證評測報告 (`BENCHMARK_REPORT.md`)

- 評測基準：`TW-BarIssueBench v2.0 (100 Cases)`（實測 **100 題** 台灣司律二試跨科案例）
- 評估參數：`Top-K = 10`

## 1. 核心指標對比

| 模式 | 案例數 | Issue Recall@5 | Issue Recall@10 | Statute Recall | Citation Groundedness | P50 延遲 (ms) | P95 延遲 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Naive Keyword Baseline | 100 | 21.5% | 21.5% | 21.5% | 100.0% | 0.12 ms | 0.39 ms |
| **4-Layer Hybrid + legal_kg Engine** | **100** | **95.0%** | **98.0%** | **95.33%** | **100.0%** | **34.78 ms** | **57.26 ms** |

- **Issue Recall@10 淨提升**：`+76.5%`
- **Statute Recall 淨提升**：`+73.83%`
- **原生 LLM 對照狀態**：`skipped_no_api_key`（無外部 API Key 時本地引擎仍保持毫秒級離線全綠）
