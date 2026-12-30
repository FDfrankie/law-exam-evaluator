# LawExamData (`code/`)

台灣司法官／律師考試與實務法學研究 AI 平台（Python 3 + SQLite FTS5 + Streamlit + Google Gemini）。

## 核心功能模組
- **實務判解統一檢索**：百萬裁判母庫／精萃核心子庫／大法庭／憲判字／釋字／行政函釋整合檢索與案號防偽核驗。
- **智慧六法與法條沿革**：全國現行法規、條號精準邊界檢索、新舊條文對照、克漏字記憶與爭點書籤。
- **司律實戰演練**：手寫試卷 OCR 掃描批閱（IRAC 評分）、司律一二試模擬命題、歷屆真題庫、錯題弱點特訓與 Anki `.apkg` 匯出。
- **體系教科書與裁判精鍊**：AI 結構化講次生成、多裁判比較矩陣、Word（`.docx` 東亞字型完整綁定）與 PDF 匯出。

## AI-First 文件地圖
- `AGENTS.md` — 61 支 Python 模組行數與職責索引（AI 必先閱讀）。
- `ARCHITECTURE.md` — SQLite 拓樸、多租戶隔離、RAG 防幻覺與 11 槽位導覽契約。
- `DESIGN.md` — Harvey AI x Perplexity x Lawsnote AI x Linear 法學工作台設計系統。
- `RUNBOOK.md` — 零 `.pyc` 測試指令、ETL 管線與安全規範。
- `SKILL.md` & `skills/` — AI Agent 專屬操作技能與硬性不變量。

## 自動化測試閘門
本倉庫已由早期 52 項自動化測試持續擴展至 **76 項全自動化驗收閘門**，執行前請一律加上 `-B` 避免產生 `__pycache__`：

```powershell
python -B tests/verify_full_app.py
```

## Secrets 與環境設定
- Streamlit Cloud Secrets 或本機環境變數請設定 `GEMINI_API_KEY`（選填，亦可由前端 BYOK 輸入）與 `DEVELOPER_PASSWORD`（開發者模式解鎖密碼）。
- 切勿將 `.env` 提交至 Git 或留在雲端同步資料夾內。
