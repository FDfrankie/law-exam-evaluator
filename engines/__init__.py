# -*- coding: utf-8 -*-
"""
engines — LawExamData v5.0 (P44) Clean Architecture Core Package
================================================================
以 Strangler-Fig 模式拆解雙巨石單體（`legal_issue_labeller.py`、`fact_issue_engine.py`），
落實：
- 資料模型物理分離：`canonical_issues`（正規受控爭點）vs `user_note_chunks` + `note_issue_links`
- 寫入期強制實存白名單驗證：`engines.statute_registry`（51,450 條全國法規實存 + 案號數字隔離）
- 統一 DriveFS 安全儲存層：`engines.storage_manager`（`mode=ro`、`DELETE` 模式、`%TEMP%` 原子建置）
- 向量化低延遲四層混合推論：`engines.fact_reasoner`（目標 P95 < 50ms）
- 強型別單一權威查詢契約：`engines.query_service`
"""

__version__ = "5.0.0"

__all__ = [
    "__version__",
]
