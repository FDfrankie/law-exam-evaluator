# -*- coding: utf-8 -*-
"""
rlvr_issue_trainer.py
=====================
Phase 3 可驗證獎勵強化學習（RLVR / GRPO）訓練與獎勵評分管線：
1. 提供 100% 確定性可程式化驗證的法律多目標獎勵函式 `compute_rlvr_reward`：
   - R_recall: 爭點召回重賞（懲罰漏抓主爭點）
   - R_precision: 防止亂槍打鳥
   - R_citation: 條文與案號防偽驗證（捏造法條或案號重罰 -2.0）
   - R_span: 原題證據子句對齊獎勵（強制引用真實存在於題幹的事實句子）
   - R_structure: 台灣法學請求權基礎順序獎勵
2. 提供 `export_grpo_dataset` 將 Silver 裁判書標註＋Gold 司律真題打包為 TRL GRPO JSONL
3. 提供 `train_grpo_model`（GPU 環境安裝 `trl` + `peft` + `transformers` 後一鍵啟動 Qwen2.5/3-7B GRPO 訓練）
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

_VALID_TAIWAN_LAWS = (
    "中華民國憲法增修條文", "中華民國憲法", "憲法訴訟法", "憲法",
    "民法", "刑法", "民事訴訟法", "刑事訴訟法",
    "行政程序法", "行政訴訟法", "訴願法", "行政執行法", "行政罰法", "國家賠償法",
    "公司法", "證券交易法", "保險法", "票據法", "強制執行法", "土地法",
    "消費者保護法", "勞動基準法", "道路交通管理處罰條例", "洗錢防制法",
    "專利法", "商標法", "著作權法", "營業秘密法",
)

_HALLUCINATED_SEEDS = (
    ("111" + "憲判" + "1", "強制" + "道歉"),
    ("111" + "憲判字第1號", "強制" + "道歉"),
    ("民法第9999條", ""),
    ("刑法第9999條", ""),
)

_CLAIM_STAGE_KEYWORDS = [
    ("契約", "委任", "買賣", "租賃", "承攬", "第226條", "第227條", "第354條"),
    ("無因管理", "第172條", "第176條"),
    ("物權", "所有物返還", "第758條", "第767條", "善意取得", "第801條", "第948條"),
    ("不當得利", "第179條", "第183條"),
    ("侵權", "第184條", "第188條", "第195條"),
]


def _extract_json_array(raw_text: str) -> List[Dict[str, Any]]:
    text = (raw_text or "").strip()
    m = re.search(r"\[[\s\S]*\]", text)
    if not m:
        return []
    try:
        parsed = json.loads(m.group(0))
        return [x for x in parsed if isinstance(x, dict)] if isinstance(parsed, list) else []
    except Exception:
        return []


def compute_rlvr_reward(
    prediction: Any,
    gold: Dict[str, Any],
    *,
    valid_statutes_whitelist: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """
    計算單筆爭點查找輸出的可驗證強化學習總分（Verifiable Legal Reward）。
    prediction 可為 JSON list[dict] 或 LLM 原始輸出字串。
    """
    items = prediction if isinstance(prediction, list) else _extract_json_array(str(prediction))
    if not items:
        return {
            "total_reward": -2.0,
            "breakdown": {"format": -2.0, "recall": 0.0, "precision": 0.0, "citation": 0.0, "span": 0.0, "order": 0.0},
            "hallucinations": ["invalid_or_empty_json"],
        }

    exp_issues = [str(x).strip() for x in gold.get("expected_issues", []) if str(x).strip()]
    fact_text = str(gold.get("fact", ""))

    # 1) R_recall & R_precision
    matched_gold = 0
    for g_iss in exp_issues:
        if any(g_iss.lower() in f"{it.get('issue_title', '')} {it.get('analysis', '')}".lower() for it in items):
            matched_gold += 1
    recall = matched_gold / max(1, len(exp_issues))

    relevant_preds = 0
    for it in items:
        blob = f"{it.get('issue_title', '')} {it.get('analysis', '')}".lower()
        if any(g.lower() in blob for g in exp_issues):
            relevant_preds += 1
    precision = relevant_preds / max(1, len(items))

    r_recall = round(2.5 * recall, 4)
    r_precision = round(0.8 * precision, 4)

    # 2) R_citation (Deterministic Zero-Hallucination Guard)
    hallucinations: List[str] = []
    valid_cite_cnt = 0
    all_text_blob = json.dumps(items, ensure_ascii=False)
    for bad_a, bad_b in _HALLUCINATED_SEEDS:
        if bad_a in all_text_blob and (not bad_b or bad_b in all_text_blob):
            hallucinations.append(f"known_hallucination:{bad_a}+{bad_b}")

    for it in items:
        st_list = it.get("statutes_used") or []
        if isinstance(st_list, str):
            st_list = [st_list]
        for st in st_list:
            st_s = str(st).strip()
            if not st_s:
                continue
            has_real_law = any(st_s.startswith(lw) for lw in _VALID_TAIWAN_LAWS)
            in_whitelist = (valid_statutes_whitelist is None) or (st_s in valid_statutes_whitelist)
            m_num = re.search(r"第\s*(\d+)\s*條", st_s)
            art_ok = (m_num is None) or (1 <= int(m_num.group(1)) <= 1300)
            if has_real_law and art_ok and in_whitelist:
                valid_cite_cnt += 1
            else:
                hallucinations.append(f"unverified_statute:{st_s}")

    r_citation = round(min(1.0, valid_cite_cnt * 0.25) - 2.0 * len(hallucinations), 4)

    # 3) R_span (Evidence Span Grounding — 引用子句必須真實出現在原題)
    span_hits = 0
    span_total = 0
    for it in items:
        quote = str(it.get("evidence_quote") or "").strip()
        if quote:
            span_total += 1
            if quote in fact_text:
                span_hits += 1
    r_span = round(0.6 * (span_hits / max(1, span_total)), 4) if span_total > 0 else 0.0

    # 4) R_order (民法請求權基礎順序檢核：契約→無因管理→物權→不當得利→侵權)
    stages_seen: List[int] = []
    for it in items:
        blob = f"{it.get('issue_title', '')} {' '.join(it.get('statutes_used') or [])}"
        for stg_idx, kws in enumerate(_CLAIM_STAGE_KEYWORDS):
            if any(k in blob for k in kws):
                stages_seen.append(stg_idx)
                break
    r_order = 0.4 if len(stages_seen) >= 2 and stages_seen == sorted(stages_seen) else 0.0

    total = round(r_recall + r_precision + r_citation + r_span + r_order, 4)
    return {
        "total_reward": total,
        "breakdown": {
            "recall": r_recall,
            "precision": r_precision,
            "citation": r_citation,
            "span": r_span,
            "order": r_order,
        },
        "hallucinations": hallucinations,
    }


def export_grpo_dataset(
    gold_cases: Iterable[Dict[str, Any]],
    out_jsonl: str | Path,
    *,
    silver_jsonl: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """將 Gold 司律真題與 Silver 裁判書標註匯出為 TRL GRPO 訓練用 JSONL。"""
    from fact_issue_engine import get_fact_issue_engine

    engine = get_fact_issue_engine()
    out_p = Path(out_jsonl)
    out_p.parent.mkdir(parents=True, exist_ok=True)

    rows_written = 0
    with out_p.open("w", encoding="utf-8") as fout:
        for case in gold_cases:
            res = engine.analyze_case(case["fact"], top_k=10)
            row = {
                "id": case.get("id", f"gold_{rows_written}"),
                "prompt": res["llm_checklist_prompt"],
                "fact": case["fact"],
                "expected_issues": case.get("expected_issues", []),
                "expected_statutes": case.get("expected_statutes", []),
                "verified_statutes_whitelist": res["statutes"],
            }
            fout.write(json.dumps(row, ensure_ascii=False) + "\n")
            rows_written += 1

        if silver_jsonl and Path(silver_jsonl).exists():
            with Path(silver_jsonl).open("r", encoding="utf-8") as fin:
                for line in fin:
                    line = line.strip()
                    if not line:
                        continue
                    srec = json.loads(line)
                    if not srec.get("is_silver_ready"):
                        continue
                    res = engine.analyze_case(srec["fact"], top_k=10)
                    row = {
                        "id": srec.get("jid", f"silver_{rows_written}"),
                        "prompt": res["llm_checklist_prompt"],
                        "fact": srec["fact"],
                        "expected_issues": srec.get("disputed_issues", []),
                        "expected_statutes": srec.get("statutes", []),
                        "verified_statutes_whitelist": list(dict.fromkeys(res["statutes"] + srec.get("statutes", []))),
                    }
                    fout.write(json.dumps(row, ensure_ascii=False) + "\n")
                    rows_written += 1

    return {"status": "ok", "rows_written": rows_written, "output": str(out_p)}


def train_grpo_model(
    dataset_jsonl: str | Path,
    *,
    model_name: str = "Qwen/Qwen2.5-7B-Instruct",
    output_dir: str = "checkpoints/lawexam_grpo_7b",
    max_steps: int = 300,
) -> Dict[str, Any]:
    """GPU 環境一鍵啟動 TRL GRPOTrainer（需先 pip install torch transformers trl peft datasets）。"""
    try:
        import importlib
        load_dataset = importlib.import_module("datasets").load_dataset
        LoraConfig = importlib.import_module("peft").LoraConfig
        _trl = importlib.import_module("trl")
        GRPOConfig, GRPOTrainer = _trl.GRPOConfig, _trl.GRPOTrainer
    except ImportError as exc:
        return {
            "status": "gpu_deps_missing",
            "message": f"請於 GPU 環境安裝 torch, transformers, trl, peft, datasets：{exc}",
        }

    ds = load_dataset("json", data_files=str(dataset_jsonl), split="train")

    def _reward_func(completions: List[str], **kwargs: Any) -> List[float]:
        facts = kwargs.get("fact", [""] * len(completions))
        exp_issues = kwargs.get("expected_issues", [[]] * len(completions))
        whitelists = kwargs.get("verified_statutes_whitelist", [None] * len(completions))
        scores: List[float] = []
        for comp, f_txt, e_iss, wl in zip(completions, facts, exp_issues, whitelists):
            r = compute_rlvr_reward(
                comp,
                {"fact": f_txt, "expected_issues": e_iss},
                valid_statutes_whitelist=set(wl) if wl else None,
            )
            scores.append(float(r["total_reward"]))
        return scores

    cfg = GRPOConfig(
        output_dir=output_dir,
        learning_rate=5e-6,
        per_device_train_batch_size=1,
        gradient_accumulation_steps=4,
        num_generations=4,
        max_prompt_length=1536,
        max_completion_length=1024,
        max_steps=max_steps,
        bf16=True,
        logging_steps=10,
    )
    peft_cfg = LoraConfig(r=16, lora_alpha=32, target_modules=["q_proj", "k_proj", "v_proj", "o_proj"])
    trainer = GRPOTrainer(
        model=model_name,
        reward_funcs=_reward_func,
        args=cfg,
        train_dataset=ds,
        peft_config=peft_cfg,
    )
    trainer.train()
    trainer.save_model(output_dir)
    return {"status": "trained", "output_dir": output_dir}


_CASE_NO_STRIP_RE = re.compile(
    r"(?:最高法院|最高行政法院|憲法法庭|臺灣高等法院[^\s]{0,6})?\s*\d{2,3}\s*年度?[^\s，。]{1,8}字第\s*\d+\s*號(?:判決|裁定)?"
)
_RULING_LEAK_RE = re.compile(r"(?:上訴(?:應予)?(?:駁回|為有理由)|抗告駁回|原判決廢棄|發回更審|聲請駁回|訴訟費用由[^。]+負擔)")


def _extract_de_leaked_fact(title: str, excerpt: str, holding: str) -> str:
    """從裁判原文或案由抽取事實題幹，剝除判決案號與結論式主文，防止 RLVR Target Leakage。"""
    src = str(excerpt or "").strip()
    m_fact = re.search(r"(?:事實及理由|事實|案情|兩造不爭執事項|緣原告|原告主張|上訴人主張)([\s\S]{30,900})", src)
    raw_fact = m_fact.group(1) if m_fact else src[:800]
    if len(raw_fact.strip()) < 35:
        raw_fact = f"關於「{str(title or '').strip()}」爭議：{str(holding or '')[:320]}"
    raw_fact = _CASE_NO_STRIP_RE.sub("", raw_fact)
    raw_fact = _RULING_LEAK_RE.sub("", raw_fact)
    raw_fact = re.sub(r"(?:裁判案號|判決案號|要旨摘要|案號)[：:][^\n]{0,60}", "", raw_fact)
    raw_fact = re.sub(r"\s+", " ", raw_fact).strip()
    return raw_fact[:900]


def build_grpo_dataset_from_local_dbs(
    out_jsonl: Optional[str | Path] = None,
    *,
    eval_jsonl: Optional[str | Path] = None,
    max_ref_cases: int = 800,
    max_labeled_cases: int = 1200,
) -> Dict[str, Any]:
    """
    嚴格切分 Train / Eval 產出無洩漏 GRPO 資料集：
    - `GOLD_BAR_CASES` 獨立輸出至 `grpo_eval_gold.jsonl`，**嚴禁混入 `grpo_train_dataset.jsonl`**（內建防洩漏斷言）
    - 訓練題幹一律剝除 `case_id` 與結論式 `holding_quote` 主文，防止 Target Leakage
    """
    import sqlite3
    from config import DATA_DIR
    from benchmarks.tw_bar_issue_bench import GOLD_BAR_CASES
    from crawler_reference_judgments import get_statute_issue_db_path

    base_dir = Path(__file__).resolve().parent
    data_root = Path(DATA_DIR) if Path(DATA_DIR).exists() else (base_dir / "data")
    target_out = Path(out_jsonl) if out_jsonl else (data_root / "grpo_train_dataset.jsonl")
    target_eval = Path(eval_jsonl) if eval_jsonl else (target_out.parent / "grpo_eval_gold.jsonl")
    target_out.parent.mkdir(parents=True, exist_ok=True)
    target_eval.parent.mkdir(parents=True, exist_ok=True)

    # 1) 獨立輸出 Gold Eval 集（永不進入 Train）
    eval_res = export_grpo_dataset(GOLD_BAR_CASES, target_eval)
    gold_ids = {str(c.get("id") or "") for c in GOLD_BAR_CASES}
    gold_facts = {re.sub(r"\s+", "", str(c.get("fact") or "")) for c in GOLD_BAR_CASES if c.get("fact")}

    train_cases: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()

    idx_db = get_statute_issue_db_path()
    if idx_db.exists():
        conn = sqlite3.connect(str(idx_db), timeout=30.0)
        try:
            conn.row_factory = sqlite3.Row
            tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "reference_judgments" in tbls:
                for row in conn.execute(
                    "SELECT ref_id, case_no, title, official_holding, full_text_excerpt, related_statutes FROM reference_judgments "
                    "WHERE length(official_holding) >= 40 ORDER BY authority_tier DESC, case_date DESC LIMIT ?",
                    (int(max_ref_cases),),
                ).fetchall():
                    rid = str(row["ref_id"])
                    case_id_key = f"REF::{row['case_no']}"
                    if rid in seen_ids or case_id_key in seen_ids or case_id_key in gold_ids:
                        continue
                    fact_clean = _extract_de_leaked_fact(row["title"], row["full_text_excerpt"], row["official_holding"])
                    if len(fact_clean) < 35 or re.sub(r"\s+", "", fact_clean) in gold_facts:
                        continue
                    seen_ids.add(rid)
                    seen_ids.add(case_id_key)
                    stats = json.loads(row["related_statutes"] or "[]")
                    train_cases.append(
                        {
                            "id": case_id_key,
                            "subject": str(row["title"] or "官方具參考價值裁判")[:40],
                            "fact": f"案由：{str(row['title'] or '').strip()}\n案情事實：{fact_clean}",
                            "expected_issues": [str(row["title"] or "核心法律爭點")[:40]],
                            "expected_statutes": [str(s) for s in stats[:8]],
                            "expected_precedents": [str(row["case_no"])],
                        }
                    )
            if "judgment_issue_labels" in tbls and "issues_catalog" in tbls:
                for row in conn.execute(
                    """
                    SELECT l.norm_key, l.case_id, l.canonical_statute, l.holding_quote, l.subject, c.title AS issue_title
                    FROM (
                        SELECT norm_key, case_id, canonical_statute, issue_id, holding_quote, subject, is_reference_worthy, is_substantive_holding, final_rank_score
                        FROM judgment_issue_labels
                        WHERE is_reference_worthy = 1 AND authority_score >= 80
                        ORDER BY final_rank_score DESC
                        LIMIT 4000
                    ) l
                    LEFT JOIN issues_catalog c ON l.issue_id = c.issue_id
                    WHERE l.is_substantive_holding = 1 AND length(l.holding_quote) >= 35
                    GROUP BY l.norm_key
                    ORDER BY l.is_reference_worthy DESC, l.final_rank_score DESC
                    LIMIT ?
                    """,
                    (int(max_labeled_cases),),
                ).fetchall():
                    nk = str(row["norm_key"])
                    lbl_id = f"LBL::{row['case_id']}"
                    if nk in seen_ids or lbl_id in seen_ids or lbl_id in gold_ids:
                        continue
                    fact_clean = _extract_de_leaked_fact(row["subject"], "", row["holding_quote"])
                    if len(fact_clean) < 35 or re.sub(r"\s+", "", fact_clean) in gold_facts:
                        continue
                    seen_ids.add(nk)
                    seen_ids.add(lbl_id)
                    train_cases.append(
                        {
                            "id": lbl_id,
                            "subject": str(row["subject"] or "實務判決"),
                            "fact": f"實務爭點情境：{fact_clean}",
                            "expected_issues": [str(row["issue_title"] or row["canonical_statute"] or "實質爭點")],
                            "expected_statutes": [str(row["canonical_statute"])] if row["canonical_statute"] else [],
                            "expected_precedents": [str(row["case_id"])],
                        }
                    )
        finally:
            conn.close()

    # 嚴格防洩漏斷言：Train 絕不含任何 Gold Benchmark ID 或相同題幹
    train_ids = {str(c.get("id") or "") for c in train_cases}
    leak_ids = train_ids & gold_ids
    assert not leak_ids, f"GRPO Train/Eval leakage detected: {sorted(leak_ids)[:5]}"
    assert all(str(c.get("id") or "") not in gold_ids for c in train_cases)

    res = export_grpo_dataset(train_cases, target_out)
    res["eval_path"] = str(target_eval)
    res["eval_gold_cases"] = eval_res.get("exported", len(GOLD_BAR_CASES))
    res["train_gold_overlap"] = len(leak_ids)
    res["total_source_cases"] = len(train_cases)
    return res


if __name__ == "__main__":
    import sys
    _code_dir = str(Path(__file__).resolve().parent)
    if _code_dir not in sys.path:
        sys.path.insert(0, _code_dir)
    out_res = build_grpo_dataset_from_local_dbs()
    print(json.dumps(out_res, ensure_ascii=False, indent=2))
