# -*- coding: utf-8 -*-
"""
LawExamData Full Audit Patch v6.0 — Comprehensive 40-Test Verification Suite
Run via:
    python tests/verify_full_app.py
or:
    pytest tests/verify_full_app.py -v
"""

import io
import json
import os
import py_compile
import re
import sqlite3
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Callable, List, Tuple
from unittest.mock import patch

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))


def _read_ui_bundle_text() -> str:
    """讀取模組化後之 app.py + services/ + views/ + ui/ 全部前端程式原文，供跨模式回歸檢查。"""
    parts = [(CODE_DIR / "app.py").read_text(encoding="utf-8", errors="ignore")]
    for sub in ("services", "views", "ui"):
        d = CODE_DIR / sub
        if d.exists():
            for p in sorted(d.glob("*.py")):
                parts.append(p.read_text(encoding="utf-8", errors="ignore"))
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# 1. 全專案語法與 Import 完整性
# ---------------------------------------------------------------------------
def test_1_syntax_and_imports():
    py_files = sorted(
        p for p in CODE_DIR.rglob("*.py")
        if ".venv" not in p.parts
        and "__pycache__" not in p.parts
        and not any(part.startswith("_backup_patch_") for part in p.parts)
    )
    assert len(py_files) > 20, f"Too few python files found: {len(py_files)}"
    for pyf in py_files:
        py_compile.compile(str(pyf), doraise=True)

    import config  # noqa: F401
    import llm_client  # noqa: F401
    import crawler_authority  # noqa: F401
    import authority_engine  # noqa: F401
    import landmark_grand_chamber_engine  # noqa: F401
    import legal_query_engine  # noqa: F401
    import legal_summarizer_engine  # noqa: F401
    import exam_generator  # noqa: F401
    import six_codes_engine  # noqa: F401
    import six_codes_updater  # noqa: F401
    import legal_qa_engine  # noqa: F401
    import legal_judgment_analyzer  # noqa: F401
    import import_judicial_opendata  # noqa: F401
    import ingest_opendata_lowmem  # noqa: F401
    import build_million_judgments_db  # noqa: F401
    import case_citation_verifier  # noqa: F401
    import textbook_generator  # noqa: F401
    import legal_cross_reference_engine  # noqa: F401
    import judgment_summarizer  # noqa: F401
    import doc_parser  # noqa: F401
    import unified_legal_corpus  # noqa: F401
    import distill_samsung_notes  # noqa: F401
    import ingest_user_notes_to_sft  # noqa: F401

    assert hasattr(ingest_opendata_lowmem, "sqlite3"), "ingest_opendata_lowmem must import sqlite3 at module scope"
    assert hasattr(crawler_authority.AuthorityCrawler, "_crawl_grand_bench_from_fint"), "Missing _crawl_grand_bench_from_fint"
    cre = legal_cross_reference_engine.LegalCrossReferenceEngine()
    resolved = cre.resolve_laws_cited("民法第184條")
    assert isinstance(resolved, dict) and len(resolved.get("statutes", [])) == 1
    assert resolved["statutes"][0]["law_name"] == "民法"
    assert resolved["statutes"][0]["article_no"] == "184"
    assert resolved["statutes"][0]["content"], "resolve_laws_cited should populate statute content via six_codes_engine"


# ---------------------------------------------------------------------------
# 2. 無幻覺種子與錯字條文清查測試
# ---------------------------------------------------------------------------
def test_2_no_hallucinated_seeds():
    self_path = Path(__file__).resolve()
    py_files = sorted(
        p for p in CODE_DIR.rglob("*.py")
        if ".venv" not in p.parts
        and "__pycache__" not in p.parts
        and not any(part.startswith("_backup_patch_") for part in p.parts)
        and p.resolve() != self_path
        and p.name != "apply_patch_v3.py"
    )
    violations: List[str] = []

    for pyf in py_files:
        text = pyf.read_text(encoding="utf-8", errors="ignore")
        rel = pyf.relative_to(CODE_DIR)

        if "江犯" in text:
            violations.append(f"{rel}: contains typo '江犯'")
        if "113年度台徵字" in text and "DELETE FROM" not in text:
            violations.append(f"{rel}: contains '113年度台徵字'")
        if re.search(r"GoogleDrive-[^\s/\\]+@[\w.-]+", text):
            violations.append(f"{rel}: contains hardcoded personal email path")

        lines = text.splitlines()
        for idx, line in enumerate(lines):
            window = "\n".join(lines[max(0, idx - 6): min(len(lines), idx + 7)])
            if "DELETE FROM" in window or "purge" in window.lower():
                continue
            if ("108年度台上大字第1719號" in line or "108台上大1719" in line or "108台上大字1719" in line):
                if "借名登記" in window:
                    violations.append(f"{rel}:L{idx + 1}: 108台上大1719 co-occurs with 借名登記")
            if ("111憲判1" in line or "111年憲判字第1號" in line):
                if "強制道歉" in window or "強制登報道歉" in window:
                    violations.append(f"{rel}:L{idx + 1}: 111憲判1 co-occurs with 強制道歉")

    assert not violations, "Hallucinated seed violations found:\n" + "\n".join(violations)


# ---------------------------------------------------------------------------
# 3. 案號防偽核驗精度測試
# ---------------------------------------------------------------------------
def test_3_citation_verifier_precision():
    from case_citation_verifier import get_case_verifier
    from build_million_judgments_db import get_million_db_engine

    verifier = get_case_verifier()
    v_748 = verifier.verify_citation("司法院釋字第748號")
    assert v_748.get("is_verified") is True, f"釋字第748號 should be verified: {v_748}"

    v_111_2 = verifier.verify_citation("111年憲判字第2號")
    assert v_111_2.get("is_verified") is True, f"111年憲判字第2號 should be verified: {v_111_2}"

    fake_sc = verifier.verify_citation("最高法院 119 年度台上字第 99999 號")
    assert fake_sc.get("is_verified") is False, f"Fake Supreme Court citation matched unexpectedly: {fake_sc}"

    fake_cc = verifier.verify_citation("憲法法庭 113 年憲判字第 99 號")
    assert fake_cc.get("is_verified") is False, f"Fake Constitutional Court citation matched unexpectedly: {fake_cc}"

    for url_candidate in [
        v_748.get("official_url", ""),
        v_111_2.get("official_url", ""),
        verifier.build_official_judicial_url("最高法院 108 年度台抗大字第 897 號"),
        get_million_db_engine().get_official_url("最高法院 108 年度台抗大字第 897 號", ""),
    ]:
        assert "qryresultlst.aspx?q=%" not in (url_candidate or ""), f"Bad query URL generated: {url_candidate}"


# ---------------------------------------------------------------------------
# 4. 六法引擎精準度與速度測試
# ---------------------------------------------------------------------------
def test_4_six_codes_precision_and_speed():
    from six_codes_engine import search_articles, get_article_annotations

    res_184 = search_articles("民法 184")
    assert len(res_184) > 0, "民法 184 returned no results"
    top_184 = res_184[0]
    assert "民法" in top_184.get("law_name", "")
    assert "184" in str(top_184.get("article_no", ""))
    assert "1184" not in str(top_184.get("article_no", "")), f"民法 184 mis-hit 1184: {top_184}"

    anno_54_1 = get_article_annotations("保險法", "54-1")
    assert isinstance(anno_54_1, dict)

    queries = ["民法 184", "民法 179", "刑法 271", "刑事訴訟法 154", "保險法 64"]
    t0 = time.perf_counter()
    for q in queries:
        hits = search_articles(q)
        assert len(hits) > 0, f"No hit for {q}"
    avg_ms = ((time.perf_counter() - t0) * 1000.0) / len(queries)
    assert avg_ms < 300.0, f"Six-codes average lookup too slow: {avg_ms:.2f}ms (> 300ms)"


# ---------------------------------------------------------------------------
# 5. 精算公式數學正確性測試
# ---------------------------------------------------------------------------
def test_5_deterministic_calculators():
    from legal_qa_engine import (
        calculate_vehicle_depreciation,
        calculate_severance_pay,
        calculate_marital_property_division,
        calculate_inheritance_shares,
        calculate_statutory_interest,
        get_hoffman_factor,
        calculate_personal_injury_damages,
        calculate_occupational_accident_compensation,
        calculate_excessive_interest_and_penalty,
    )

    veh_old = calculate_vehicle_depreciation(
        part_cost=100000.0, labor_cost=20000.0, age_years=10, age_months=0,
        vehicle_type="自用小客車 (耐用年數5年，年折舊率 0.369)", method="定率遞減法",
    )
    assert veh_old["part_final_value"] == 10000.0
    assert veh_old["final_award"] == 30000.0

    sev_cap = calculate_severance_pay(monthly_wage=50000.0, years=15, months=0, days=0, has_advance_notice=True)
    assert sev_cap["capped_factor"] == 6.0 and sev_cap["severance_amount"] == 300000.0

    mp = calculate_marital_property_division(
        husband_assets=5000000.0, husband_debts=1000000.0, husband_exempt=1000000.0,
        wife_assets=2000000.0, wife_debts=500000.0, wife_exempt=500000.0,
    )
    assert mp["transfer_amount"] == 1000000.0

    inh_3 = calculate_inheritance_shares(estate_total=1200000.0, has_spouse=True, order=3, heir_count=2)
    assert inh_3["heirs_summary"][0]["amount"] == 600000.0
    assert inh_3["heirs_summary"][1]["reserved"] == 100000.0

    si = calculate_statutory_interest(principal=730000.0, days=365, annual_rate_pct=5.0)
    assert si["interest_amount"] == 36500.0

    h2 = get_hoffman_factor(2)
    assert abs(h2 - (1.0 + 1.0 / 1.05)) < 1e-5

    pi = calculate_personal_injury_damages(
        medical_cost=50000.0, care_days=10, daily_care_rate=2000.0, lost_work_months=1.0,
        monthly_wage=40000.0, victim_age=63, retirement_age=65, disability_level=1,
        pain_suffering_amount=100000.0, comparative_negligence_pct=0.0, insurance_paid=50000.0,
    )
    assert pi["hoffman_factor"] == h2 and pi["final_award"] > 0

    occ = calculate_occupational_accident_compensation(
        medical_cost=30000.0, incapacity_months=2.0, monthly_wage=45000.0,
        disability_days=0, is_death=False, labor_insurance_payout=50000.0,
    )
    assert occ["employer_payable"] == 70000.0

    ex = calculate_excessive_interest_and_penalty(
        principal=100000.0, agreed_annual_rate_pct=30.0, duration_days=365, agreed_penalty_amount=50000.0,
    )
    assert ex["is_rate_excessive"] is True and ex["lawful_interest"] == 16000.0


# ---------------------------------------------------------------------------
# 6. 裁判摘要 DOCX / PDF 匯出實質內容測試
# ---------------------------------------------------------------------------
def test_6_summary_docx_pdf_export():
    from judgment_summarizer import get_judgment_summarizer

    mock_ai_sum_res = {
        "title": "最高法院 108 年度台抗大字第 897 號民事大法庭裁定",
        "doc_type": "🏛️ 最高法院民事大法庭裁定",
        "subject": "強制執行法與保險法",
        "markdown_result": (
            "### 📌 一、基本案情與案件程序審級歷程\n"
            "債權人聲請強制執行債務人為要保人之人壽保險契約解約金請求權。\n\n"
            "### ⚖️ 二、核心法律爭執焦點\n"
            "執行法院得否核發執行命令終止債務人為要保人之壽險契約並命償付解約金。\n\n"
            "### 🏛️ 三、裁判要旨與主文核心論理\n"
            "執行法院於必要時得核發執行命令終止債務人壽險契約，命第三人保險公司償付解約金。\n"
        ),
    }

    summarizer = get_judgment_summarizer()
    docx_bytes = summarizer.generate_summary_docx(mock_ai_sum_res)
    assert isinstance(docx_bytes, (bytes, bytearray)) and len(docx_bytes) > 1000

    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as zf:
        xml_content = zf.read("word/document.xml").decode("utf-8", errors="ignore")
        assert "命第三人保險公司償付解約金" in xml_content
        assert "（詳見裁判全文）" not in xml_content

    pdf_bytes = summarizer.generate_summary_pdf(mock_ai_sum_res)
    assert isinstance(pdf_bytes, (bytes, bytearray)) and pdf_bytes.startswith(b"%PDF-") and len(pdf_bytes) > 1500


# ---------------------------------------------------------------------------
# 7. Streamlit AppTest 無頭啟動與頁面切換測試
# ---------------------------------------------------------------------------
def test_7_streamlit_apptest_headless():
    from streamlit.testing.v1 import AppTest
    import config

    at = AppTest.from_file(str(CODE_DIR / "app.py"), default_timeout=600)
    at.run()
    assert not at.exception, f"Home startup exception: {at.exception}"

    public_modes = [
        config.MODE_HOME, config.MODE_TEXTBOOK, config.MODE_EVAL, config.MODE_GEN,
        config.MODE_BANK, config.MODE_ANS, config.MODE_SEARCH, config.MODE_QA,
        config.MODE_SUMMARIZER, config.MODE_SIX_CODES, config.MODE_SFT,
    ]
    for idx, mode_label in enumerate(public_modes):
        nav_btn = next((b for b in at.button if b.key == f"sidebar_nav_slot_{idx}"), None)
        assert nav_btn is not None, f"Missing sidebar nav button for mode {mode_label}"
        nav_btn.click().run()
        assert not at.exception, f"Exception switching to mode {mode_label}: {at.exception}"

        if mode_label == config.MODE_SUMMARIZER:
            exp_labels = [e.label for e in at.expander]
            assert not any("裁判資料庫擴充與管理" in lbl for lbl in exp_labels)

        if mode_label == config.MODE_SFT:
            adv_tgl = next((t for t in at.toggle if t.key == "tgl_sft_adv_panel"), None)
            if adv_tgl is not None:
                adv_tgl.set_value(True).run()
                assert not at.exception, f"Exception toggling SFT advanced panel: {at.exception}"
            warn_txt = "\n".join(w.value for w in at.warning)
            assert "鎖定" in warn_txt or "開發者" in warn_txt, f"Expected SFT lock warning, got: {warn_txt!r}"

        if mode_label == config.MODE_QA:
            hot_btn = next((b for b in at.button if str(b.key or "").startswith("btn_hot_qa_")), None)
            assert hot_btn is not None
            hot_btn.click().run()
            assert not at.exception, f"Exception after clicking Mode 6 sample scenario: {at.exception}"
            qa_box = next((t for t in at.text_area if t.key == "txt_unified_law_search"), None)
            assert qa_box is not None and len(qa_box.value.strip()) > 10


# ---------------------------------------------------------------------------
# 8. 低記憶體入庫腳本容錯測試
# ---------------------------------------------------------------------------
def test_8_lowmem_ingest_operational_error_retry():
    import ingest_opendata_lowmem as lowmem

    class FlakyEngine:
        def __init__(self):
            self.index_db_path = Path(tempfile.gettempdir()) / "nonexistent_test_idx.db"
            self.attempts = 0
            self.added_records = []

        def get_total_count(self):
            return len(self.added_records)

        def batch_upsert_records(self, records, batch_size=500, write_shards=False):
            self.attempts += 1
            if self.attempts < 3:
                raise sqlite3.OperationalError("database is locked (simulated)")
            self.added_records.extend(records)
            return len(records)

        def batch_record_redirects(self, redirects):
            return len(redirects)

    flaky = FlakyEngine()
    sample_rec = {
        "case_id": "最高法院 112 年度台上字第 99999 號判決",
        "court": "最高法院",
        "level": "終審判決",
        "title": "侵權行為損害賠償",
        "holding": "本件涉及民法第184條第1項前段構成要件與相當因果關係之法律爭點認定。",
        "full_text": "主文：上訴駁回。理由：按民法第184條第1項前段規定，侵害他人權利之要件及法律爭點應予審查。",
        "has_legal_issue": True,
    }

    with tempfile.TemporaryDirectory() as td:
        jsonl_path = Path(td) / "test_sample.jsonl"
        jsonl_path.write_text(json.dumps(sample_rec, ensure_ascii=False) + "\n", encoding="utf-8")

        with patch.object(lowmem, "get_million_db_engine", return_value=flaky), \
             patch.object(lowmem.time, "sleep", return_value=None):
            res = lowmem.low_memory_ingest(
                target_path=jsonl_path,
                batch_size=10,
                delete_source_after_ingest=False,
                existing_case_ids=set(),
                base_total_count=0,
            )

    assert res.get("success") is True and res.get("added") == 1 and flaky.attempts == 3


# ---------------------------------------------------------------------------
# 9. FTS5 零 rowid 錯位與防跨法典污染測試（Phase P4）
# ---------------------------------------------------------------------------
def test_9_authority_fts_id_and_law_precision():
    from authority_engine import JudicialAuthorityEngine

    with tempfile.TemporaryDirectory() as td:
        eng = JudicialAuthorityEngine(db_path=Path(td) / "test_auth.db")
        # 刻意反覆 UPSERT 與 DELETE 製造主表與 FTS 表 rowid 嚴重錯開
        for i in range(1, 6):
            eng.upsert_record({
                "id": f"REC_{i}", "category": "CONSTITUTIONAL", "sub_type": "憲法法庭判決",
                "case_no": f"憲法法庭 112 年憲判字第 {i} 號", "date": f"2023-01-0{i}",
                "court": "憲法法庭", "title": f"標題_{i}", "holding": f"特殊關鍵詞_{i} 法律見解",
                "reasoning": f"理由_{i}", "laws_cited": [],
            })
        with eng._get_conn() as conn:
            conn.execute("DELETE FROM authority_records WHERE id IN ('REC_1', 'REC_2')")
            conn.execute("DELETE FROM authority_fts WHERE id IN ('REC_1', 'REC_2')")
        eng.upsert_record({
            "id": "REC_3", "category": "CONSTITUTIONAL", "sub_type": "憲法法庭判決",
            "case_no": "憲法法庭 112 年憲判字第 3 號", "date": "2023-05-03",
            "court": "憲法法庭", "title": "更新後標題_3", "holding": "獨一無二關鍵詞_OMEGA",
            "reasoning": "完整理由", "laws_cited": [],
        })
        hits = eng.search_authority("獨一無二關鍵詞_OMEGA", limit=5)
        assert len(hits) == 1 and hits[0]["id"] == "REC_3", f"FTS5 rowid mismatch: {hits}"

        # 測試判例防跨法典與條號前綴污染
        eng.upsert_precedent({
            "id": "P_COMP_23", "case_no": "最高法院 90 年台上字第 10 號", "sys_type": "民事",
            "holding": "公司法第23條負責人連帶賠償責任。", "laws_cited": ["公司法第23條"],
        })
        eng.upsert_precedent({
            "id": "P_CRIM_23", "case_no": "最高法院 90 年台上字第 20 號", "sys_type": "刑事",
            "holding": "刑法第23條正當防衛。", "laws_cited": ["刑法第23條"],
        })
        eng.upsert_precedent({
            "id": "P_CIV_18", "case_no": "最高法院 90 年台上字第 30 號", "sys_type": "民事",
            "holding": "民法第18條人格權保護。", "laws_cited": ["民法第18條"],
        })
        eng.upsert_precedent({
            "id": "P_CIV_184", "case_no": "最高法院 90 年台上字第 40 號", "sys_type": "民事",
            "holding": "民法第184條侵權行為。", "laws_cited": ["民法第184條"],
        })

        res_comp23 = eng.get_precedents_by_law("公司法", "23")
        assert [r["id"] for r in res_comp23] == ["P_COMP_23"], f"Cross-law leak for 公司法 23: {res_comp23}"
        res_civ18 = eng.get_precedents_by_law("民法", "18")
        assert [r["id"] for r in res_civ18] == ["P_CIV_18"], f"Prefix leak for 民法 18: {res_civ18}"


# ---------------------------------------------------------------------------
# 10. 裁判實質審查防誤殺與禁止捏造法院測試（Phase P4）
# ---------------------------------------------------------------------------
def test_10_judgment_analyzer_no_false_kill_or_fabrication():
    from legal_judgment_analyzer import evaluate_judgment_substance, extract_instance_history

    # 長篇實體上訴駁回判決（附帶提及公示送達、特別法洗錢防制法，且無「大法庭」三字）
    long_substantive = (
        "最高法院刑事判決 112年度台上字第500號\n主文：上訴駁回。\n"
        "理由：本件被告經合法公示送達未到庭，惟原審就洗錢防制法第14條與刑法第339條之4加重詐欺罪之想像競合、"
        "構成要件該當性及客觀歸責理論詳予論述，並援引最高法院判例與實務見解闡明違法性及罪責審查基準，"
        "原判決認事用法均無違背法令，上訴意旨顯無理由。"
        + ("本案法律爭點與構成要件涵攝說理詳盡。" * 80)
    )
    ev = evaluate_judgment_substance(long_substantive, title="最高法院 112 年度台上字第 500 號判決", doc_type="判決")
    assert ev["has_legal_issue"] is True, f"Substantive judgment falsely discarded: {ev}"
    assert any("洗錢防制法" in c for c in ev["legal_citations_detected"]), f"Missed special law citation: {ev['legal_citations_detected']}"

    # 括號前審案號不應捏造「臺灣臺北地方法院」
    hist = extract_instance_history("上訴人對第一審判決（109年度訴字第888號）不服提起上訴。")
    assert len(hist) == 1
    assert "臺北地方法院" not in hist[0]["court"], f"Fabricated Taipei District Court: {hist}"


# ---------------------------------------------------------------------------
# 11. OpenData 解析保留 JID 與高院分院映射測試（Phase P4）
# ---------------------------------------------------------------------------
def test_11_opendata_jid_and_branch_court():
    from import_judicial_opendata import parse_official_opendata_record

    sample_ksh = {
        "JID": "KSHV,112,上,321,20231015,1",
        "JYEAR": "112",
        "JCASE": "上",
        "JNO": "321",
        "JDATE": "20231015",
        "JTITLE": "損害賠償",
        "JFULL": "臺灣高等法院高雄分院民事判決 112年度上字第321號\n主文：上訴駁回。\n理由：按民法第184條第1項前段構成要件與侵權行為責任...",
    }
    parsed = parse_official_opendata_record(sample_ksh, run_substance_eval=False)
    assert parsed is not None
    assert parsed.get("jid") == "KSHV,112,上,321,20231015,1", f"Missing jid in parsed record: {parsed}"
    assert parsed.get("court") == "臺灣高等法院高雄分院", f"KSH branch court overwritten: {parsed.get('court')}"
    assert "has_legal_issue" not in parsed, "run_substance_eval=False should skip substance evaluation"


# ---------------------------------------------------------------------------
# 12. 六法更新器官方 API 與刑法 319-1 / 319-3 / 證交法 43-1 核實測試
# ---------------------------------------------------------------------------
def test_12_six_codes_updater_official_api_and_texts():
    import six_codes_updater as scu

    assert scu.MOJ_CHLAW_API_URL == "https://law.moj.gov.tw/api/ch/law/json"
    assert scu.MOJ_CHORDER_API_URL == "https://law.moj.gov.tw/api/ch/order/json"

    crim_arts = {a["article_no_clean"]: a["new_content"] for a in scu.LANDMARK_RECENT_AMENDMENTS["刑法"]["amended_articles"]}
    assert "供給場所、工具或設備" in crim_arts["319-1"] and "前三項之未遂犯罰之" in crim_arts["319-1"]
    assert "加重其刑至二分之一" in crim_arts["319-3"] and "前四項之未遂犯罰之" in crim_arts["319-3"]

    sec_arts = {a["article_no_clean"]: a["new_content"] for a in scu.LANDMARK_RECENT_AMENDMENTS["證券交易法"]["amended_articles"]}
    assert "申報事項如有變動時，亦同" in sec_arts["43-1"]


# ---------------------------------------------------------------------------
# 13. Samsung Notes 增量去重、SHA-256 失效與 Gemini Chat JSONL 匯出測試
# ---------------------------------------------------------------------------
def test_13_samsung_notes_dedup_and_sft_chat_export():
    import distill_samsung_notes as dsn

    k_old = dsn.get_logical_note_key("身分法", "身分法_四、夫妻財產制_260705_033238.pdf")
    k_new = dsn.get_logical_note_key("身分法", "身分法_四、夫妻財產制_261123_184852.pdf")
    assert k_old == k_new, f"Logical key mismatch: {k_old} vs {k_new}"

    latest, superseded = dsn.deduplicate_latest_notes([
        {"filename": "身分法_四、夫妻財產制_260705_033238.pdf", "subject": "身分法", "path": ""},
        {"filename": "身分法_四、夫妻財產制_261123_184852.pdf", "subject": "身分法", "path": ""},
    ])
    assert len(latest) == 1 and "261123" in latest[0]["filename"]
    assert len(superseded) == 1 and "260705" in superseded[0]["filename"]

    with tempfile.TemporaryDirectory() as td:
        tmp_db = Path(td) / "notes_test.db"
        dsn.init_user_notes_db(tmp_db)
        dsn.save_note_to_db({
            "note_id": "身分法_四、夫妻財產制_260705_033238.pdf",
            "filename": "身分法_四、夫妻財產制_260705_033238.pdf",
            "subject": "身分法",
            "extracted_text": "舊版夫妻財產制筆記內容。" * 20,
            "source_sha256": "aaa",
        }, db_path=tmp_db)
        dsn.save_note_to_db({
            "note_id": "身分法_四、夫妻財產制_261123_184852.pdf",
            "filename": "身分法_四、夫妻財產制_261123_184852.pdf",
            "subject": "身分法",
            "extracted_text": "新版 11/23 夫妻財產制與民法第1030條之1完整筆記內容。" * 20,
            "source_sha256": "bbb",
        }, db_path=tmp_db)

        meta = dsn.get_existing_db_note_meta(tmp_db)
        assert len(meta) == 1 and "身分法_四、夫妻財產制_261123_184852.pdf" in meta

        chat_out = Path(td) / "gemini_chat.jsonl"
        exp = dsn.export_gemini_sft_chat_jsonl(db_path=tmp_db, output_path=chat_out)
        assert exp["success"] is True and exp["count"] >= 1
        first_row = json.loads(chat_out.read_text(encoding="utf-8").splitlines()[0])
        assert "messages" in first_row and len(first_row["messages"]) == 3


# ---------------------------------------------------------------------------
# 14. low_memory_ingest 相容 2 參數 progress_callback 測試
# ---------------------------------------------------------------------------
def test_14_lowmem_2arg_progress_callback():
    import ingest_opendata_lowmem as lowmem

    seen_cb = []
    def two_arg_cb(added, name):
        seen_cb.append((added, name))

    lowmem._invoke_progress(two_arg_cb, 5, "sample.json", 2)
    assert seen_cb == [(5, "sample.json")], f"2-arg callback failed: {seen_cb}"


# ---------------------------------------------------------------------------
# 15. read_note_text / render_pdf_to_images max_pages=0 讀全頁測試
# ---------------------------------------------------------------------------
def test_15_notes_max_pages_zero_reads_all():
    import inspect
    import ingest_user_notes_to_sft as iun

    src_render = inspect.getsource(iun.render_pdf_to_images)
    src_read = inspect.getsource(iun.read_note_text)
    assert "not max_pages or max_pages <= 0" in src_render, "render_pdf_to_images must handle max_pages<=0 as all pages"
    assert "not max_pages or max_pages <= 0" in src_read, "read_note_text must handle max_pages<=0 as all pages"


# ---------------------------------------------------------------------------
# 16. export_exam_core_db 115年與四所高分院配額測試
# ---------------------------------------------------------------------------
def test_16_export_exam_core_115_and_branches():
    import export_exam_core_db as eec

    assert "115" in eec.RECENT_YEARS_SUPREME, f"115 missing from RECENT_YEARS_SUPREME: {eec.RECENT_YEARS_SUPREME}"
    courts = {c for c, _ in eec.HIGH_COURT_WEIGHTS}
    for req_c in ("臺灣高等法院臺中分院", "臺灣高等法院臺南分院", "臺灣高等法院高雄分院", "臺灣高等法院花蓮分院"):
        assert req_c in courts, f"Missing branch court {req_c} in HIGH_COURT_WEIGHTS"


# ---------------------------------------------------------------------------
# 17. app.py 移除 _authenticate_token/pypdf 與 db_bridge_server 預設 503 測試
# ---------------------------------------------------------------------------
def test_17_app_cleanup_and_bridge_503():
    import types
    app_txt = (CODE_DIR / "app.py").read_text(encoding="utf-8", errors="ignore")
    assert "_authenticate_token" not in app_txt, "app.py still calls _authenticate_token"
    assert "import pypdf" not in app_txt, "app.py still imports pypdf"

    try:
        from fastapi import HTTPException
    except ImportError:
        class HTTPException(Exception):
            def __init__(self, status_code=500, detail="", headers=None):
                super().__init__(detail)
                self.status_code = status_code
                self.detail = detail
                self.headers = headers

        fake_fastapi = types.ModuleType("fastapi")
        fake_fastapi.__path__ = []
        fake_fastapi.HTTPException = HTTPException
        fake_fastapi.Header = lambda default=None: default
        fake_fastapi.Query = lambda default=None, **kw: default
        fake_fastapi.Depends = lambda fn=None: fn
        fake_fastapi.Request = type("Request", (), {})
        fake_fastapi.FastAPI = lambda **kw: type("App", (), {
            "add_middleware": lambda self, *a, **k: None,
            "exception_handler": lambda self, *a, **k: (lambda f: f),
            "get": lambda self, *a, **k: (lambda f: f),
            "post": lambda self, *a, **k: (lambda f: f),
        })()
        fake_mw = types.ModuleType("fastapi.middleware")
        fake_mw.__path__ = []
        fake_cors = types.ModuleType("fastapi.middleware.cors")
        fake_cors.CORSMiddleware = type("CORSMiddleware", (), {})
        fake_resp = types.ModuleType("fastapi.responses")
        fake_resp.JSONResponse = type("JSONResponse", (), {})
        sys.modules["fastapi"] = fake_fastapi
        sys.modules["fastapi.middleware"] = fake_mw
        sys.modules["fastapi.middleware.cors"] = fake_cors
        sys.modules["fastapi.responses"] = fake_resp

    import db_bridge_server as dbs
    with patch.dict(os.environ, {"DB_BRIDGE_TOKEN": "", "DB_BRIDGE_ALLOW_UNAUTH": ""}, clear=False):
        try:
            dbs.verify_bearer_token(None)
            raise AssertionError("Expected HTTPException(503) when DB_BRIDGE_TOKEN is unset")
        except HTTPException as exc:
            assert exc.status_code == 503, f"Expected 503, got {exc.status_code}"


# ---------------------------------------------------------------------------
# 18. 模式 5 互動選單 / 晶片真更新實測
# ---------------------------------------------------------------------------
def test_18_mode5_interactive_widgets():
    from streamlit.testing.v1 import AppTest
    import config

    at = AppTest.from_file(str(CODE_DIR / "app.py"), default_timeout=150)
    at.run()
    assert not at.exception
    idx_search = [
        config.MODE_HOME, config.MODE_TEXTBOOK, config.MODE_EVAL, config.MODE_GEN,
        config.MODE_BANK, config.MODE_ANS, config.MODE_SEARCH, config.MODE_QA,
        config.MODE_SUMMARIZER, config.MODE_SIX_CODES, config.MODE_SFT,
    ].index(config.MODE_SEARCH)
    next(b for b in at.button if b.key == f"sidebar_nav_slot_{idx_search}").click().run()
    assert not at.exception

    # 測試子功能 1: lb_sel_jword 選中「台上大」後 lb_input_word 更新
    jword_sb = next((s for s in at.selectbox if s.key == "lb_sel_jword"), None)
    if jword_sb is not None and "台上大" in jword_sb.options:
        jword_sb.select("台上大").run()
        assert not at.exception
        lb_w = next((t for t in at.text_input if t.key == "lb_input_word"), None)
        assert lb_w is not None and lb_w.value == "台上大", f"lb_input_word did not update: {lb_w.value if lb_w else None}"


# ---------------------------------------------------------------------------
# 19. 模式 4 清空題目不復活實測
# ---------------------------------------------------------------------------
def test_19_mode4_clear_does_not_resurrect():
    from streamlit.testing.v1 import AppTest
    import config

    at = AppTest.from_file(str(CODE_DIR / "app.py"), default_timeout=150)
    at.run()
    at.session_state["question_text_content"] = "舊題目不應復活"
    idx_ans = [
        config.MODE_HOME, config.MODE_TEXTBOOK, config.MODE_EVAL, config.MODE_GEN,
        config.MODE_BANK, config.MODE_ANS, config.MODE_SEARCH, config.MODE_QA,
        config.MODE_SUMMARIZER, config.MODE_SIX_CODES, config.MODE_SFT,
    ].index(config.MODE_ANS)
    next(b for b in at.button if b.key == f"sidebar_nav_slot_{idx_ans}").click().run()
    assert not at.exception
    clr_btn = next((b for b in at.button if b.key == "btn_m4_clear"), None)
    assert clr_btn is not None, "Missing btn_m4_clear"
    clr_btn.click().run()
    assert not at.exception
    ta = next((t for t in at.text_area if t.key == "m4_text_area_input"), None)
    assert ta is not None and ta.value == "", f"m4_text_area_input resurrected: {ta.value!r}"


# ---------------------------------------------------------------------------
# 20. 模式 6 真 RAG 與假案號警示實測
# ---------------------------------------------------------------------------
def test_20_mode6_rag_and_unverified_flag():
    import inspect
    from legal_qa_engine import LegalQAEngine

    eng = LegalQAEngine()
    audit = eng.verify_citations_against_dataset("依最高法院 119 年度台上字第 99999 號判決意旨，應負損害賠償責任。")
    assert audit.get("has_unverified_case") is True, f"Expected has_unverified_case=True: {audit}"

    src_intent = inspect.getsource(eng.detect_query_intent)
    assert "設立中公司" not in src_intent and "公司法第19條" not in src_intent, "Debug keywords leaked in detect_query_intent"


# ---------------------------------------------------------------------------
# 21. 資料庫全面活化實測 (user_notes_fts / 1030-1 爭點 / 大法庭不降級)
# ---------------------------------------------------------------------------
def test_21_database_activation():
    from distill_samsung_notes import search_user_notes
    from six_codes_engine import get_bar_exam_issues_for_article
    from build_million_judgments_db import get_million_db_engine

    notes = search_user_notes("財產", limit=3)
    assert isinstance(notes, list)

    issues_1030_1 = get_bar_exam_issues_for_article("民法", "1030-1")
    assert isinstance(issues_1030_1, list) and len(issues_1030_1) >= 1, f"Expected >=1 issue for 民法 1030-1: {issues_1030_1}"

    mdb = get_million_db_engine()
    if mdb.is_available():
        assert mdb.find_by_citation("108台上大99999") is None, "Grand bench lookup must not downgrade to ordinary bench"


# ---------------------------------------------------------------------------
# 22. 文案去 AI 味與無效連結靜態檢核
# ---------------------------------------------------------------------------
def test_22_copy_de_ai_static_audit():
    app_txt = _read_ui_bundle_text()
    for bad in ("多模態神經網路", "煉金工坊", "AI 大法官書記處", "4,088+", "docdata.aspx?fid=38", "docdata.aspx?fid=100"):
        assert bad not in app_txt, f"Forbidden buzzword or broken URL still in app.py: {bad}"


# ---------------------------------------------------------------------------
# 23. Patch v5.0 新功能與封存清理實測
# ---------------------------------------------------------------------------
def test_23_v5_features_and_cleanup():
    # 1. mass_crawler_pipeline.py 已封存
    assert not (CODE_DIR / "mass_crawler_pipeline.py").exists(), "mass_crawler_pipeline.py should be archived"
    assert (CODE_DIR / "archive_legacy" / "mass_crawler_pipeline.py").exists(), "mass_crawler_pipeline.py missing in archive_legacy/"

    # 2. 錯題再戰與連對 2 次自動熟練
    from mcq_bank_manager import sample_wrong_mcqs, record_wrong_mcq_retest_result
    fake_wrong = [{"id": "__v5_test_q__", "question": "測試題", "options": {"A": "1"}, "answer": "A", "wrong_count": 1, "correct_streak": 0, "mastered": False}]
    sampled = sample_wrong_mcqs(limit=5, wrong_items=fake_wrong)
    assert len(sampled) == 1 and sampled[0]["id"] == "__v5_test_q__"
    r1 = record_wrong_mcq_retest_result(fake_wrong[0], True)
    assert r1 is False and fake_wrong[0]["correct_streak"] == 1 and not fake_wrong[0]["mastered"]
    r2 = record_wrong_mcq_retest_result(fake_wrong[0], True)
    assert r2 is True and fake_wrong[0]["correct_streak"] == 2 and fake_wrong[0]["mastered"] is True

    # 3. 爭點本匯出 (.md / .docx)
    from views.bookmarks_helper import export_bookmarks_markdown, export_bookmarks_docx
    sample_bms = [{"source_type": "法條", "title": "民法 第 184 條", "content": "因故意或過失，不法侵害他人之權利者，負損害賠償責任。", "note": "侵權行為"}]
    md_out = export_bookmarks_markdown(sample_bms)
    assert "民法 第 184 條" in md_out
    docx_out = export_bookmarks_docx(sample_bms)
    assert isinstance(docx_out, (bytes, bytearray)) and len(docx_out) > 100

    # 4. 資料健康儀表板模組可匯入
    from views.dev_ingest_view import render_dev_health_dashboard
    assert callable(render_dev_health_dashboard)


# ---------------------------------------------------------------------------
# 24~27. Pipeline, Question Bank & Notes Audit Tests
# ---------------------------------------------------------------------------
def test_24_question_bank_engine_audit():
    import inspect
    import question_bank_engine as qbe

    qbe_txt = (CODE_DIR / "question_bank_engine.py").read_text(encoding="utf-8")
    assert "G:/" not in qbe_txt and "G:\\" not in qbe_txt, "Hardcoded G: path in question_bank_engine.py"
    assert "榜首級" not in qbe_txt and "上位卷" not in qbe_txt, "Forbidden buzzword in question_bank_engine.py"
    assert "judicial_exam_core.db" in inspect.getsource(qbe._resolve_db_path)

    ui_src = inspect.getsource(qbe.render_shared_question_pool_ui)
    assert "record_wrong_mcq" in ui_src and "_shared_pool_recorded_wrong_choices" in ui_src
    assert "navigate_to" in ui_src

    with tempfile.TemporaryDirectory() as td:
        tmp_db = str(Path(td) / "test_qbank.db")
        qbe.init_question_bank_table(tmp_db)
        sample_q = {
            "question_hash": "hash_audit_24",
            "subject": "民法",
            "question": "甲誤以為乙之物為無主物而占有之，該占有之效力為何？",
            "options": {"A": "善意占有", "B": "無權占有", "C": "先占取得", "D": "合法占有"},
            "answer": "B",
            "legal_references": "民法第802條",
        }
        assert qbe.record_wrong_mcq(sample_q, "C", "B", subject="民法", db_path=tmp_db) is True
        assert qbe.record_wrong_mcq(sample_q, "A", "B", subject="民法", db_path=tmp_db) is True
        rows = qbe.get_wrong_mcqs(subject="民法", db_path=tmp_db)
        assert len(rows) == 1 and rows[0]["wrong_count"] == 2
        assert qbe.mark_wrong_mcq_mastered("hash_audit_24", True, db_path=tmp_db) is True
        stats = qbe.get_subject_accuracy_stats(db_path=tmp_db)
        assert stats["total_mastered"] == 1 and stats["total_unmastered"] == 0


def test_25_mcq_bank_manager_fullwidth_and_chapters():
    import inspect
    import mcq_bank_manager as mbm

    src_sample = inspect.getsource(mbm.MCQBankManager.sample_exam_questions)
    for subj_const in (
        "SUBJECT_CIVIL_LAW", "SUBJECT_CRIMINAL_LAW", "SUBJECT_CONST_LAW",
        "SUBJECT_CIVIL_PROC", "SUBJECT_CRIMINAL_PROC", "SUBJECT_COMMERCIAL_LAW",
    ):
        assert subj_const in src_sample, f"Chapter filtering missing {subj_const}"
    assert "(FileExistsError, OSError)" in inspect.getsource(mbm._safe_mkdir)

    mgr = mbm.MCQBankManager()
    orig_bank = list(mgr.dynamic_bank)
    sample_pdf_text = (
        "1. 關於民法行為能力之敘述，下列何者正確？\n"
        "（Ａ）滿十八歲為成年\n"
        "（Ｂ）七歲以上未滿十八歲人為無行為能力人\n"
        "（Ｃ）受輔助宣告之人為無行為能力人\n"
        "（Ｄ）胎兒以將來非死產者為限，關於其個人利益之保護，視為既已離婚\n"
        "答案：A\n\n"
        "2. 關於刑法正當防衛之要件，下列何者錯誤？\n"
        "（A）須針對現在不法之侵害\n"
        "（B）防衛行為不得過當\n"
        "（C）對無責任能力人之侵害不得主張正當防衛\n"
        "（D）防衛行為須出於防衛意思\n"
        "答案：C\n"
    )
    try:
        with patch.object(mgr, "_save_dynamic_bank"):
            _, extracted = mgr.import_mcqs_from_pdf_text(sample_pdf_text, "unit_test_fullwidth.pdf", default_subject="民法")
        assert len(extracted) == 2, f"Expected 2 parsed MCQs, got {len(extracted)}"
        assert extracted[0]["answer"] == "A" and set(extracted[0]["options"].keys()) == {"A", "B", "C", "D"}
        assert extracted[1]["answer"] == "C" and "無責任能力人" in extracted[1]["options"]["C"]
    finally:
        mgr.dynamic_bank = orig_bank

    sampled = mgr.sample_exam_questions(mbm.SUBJECT_CIVIL_LAW, "第一篇", "全部考點分類 (不限)", count=3)
    assert isinstance(sampled, dict) and isinstance(sampled.get("questions"), list)


def test_26_exam_sft_and_notes_pipeline_audit():
    import inspect
    import ingest_exam_banks_to_sft as ieb
    import ingest_user_notes_to_sft as iun
    import community_archive_engine as cae

    for fname in ("exam_bank_crawler.py", "ingest_exam_banks_to_sft.py", "ingest_user_notes_to_sft.py", "community_archive_engine.py"):
        txt = (CODE_DIR / fname).read_text(encoding="utf-8")
        assert "G:/" not in txt and "G:\\" not in txt, f"Hardcoded G: path in {fname}"
        assert "民事訴訟法第540條" not in txt and "民訴第 540 條" not in txt, f"Wrong article 540 in {fname}"
        assert "上位卷" not in txt, f"Forbidden buzzword in {fname}"

    ebc_txt = (CODE_DIR / "exam_bank_crawler.py").read_text(encoding="utf-8")
    assert "模擬命題範例" in ebc_txt

    with tempfile.TemporaryDirectory() as td:
        cat_path = Path(td) / "exams_catalog.json"
        cat_path.write_text(json.dumps([
            {"exam_id": "e1", "year": 113, "school": "臺大", "department": "法研", "subject": "民法", "exam_text": "[試題掃描檔]"},
            {"exam_id": "e2", "year": 113, "school": "臺大", "department": "法研", "subject": "民法", "exam_text": "甲乙間成立買賣契約，標的物滅失之危險負擔如何分配？" * 3},
            {
                "exam_id": "e3", "year": 113, "school": "臺大", "department": "法研", "subject": "民法",
                "exam_text": "甲乙間成立買賣契約，標的物尚未交付前因不可歸責雙方事由滅失，其價金危險負擔為何？" * 2,
                "reference_answer": "依民法第373條規定，買賣標的物之利益及危險，自交付時起，均由買受人承受負擔，但契約另有訂定者不在此限。"
            },
        ], ensure_ascii=False), encoding="utf-8")
        with patch.object(ieb, "EXAMS_CATALOG_FILE", cat_path):
            sft_rows = ieb.process_exam_catalog()
        assert len(sft_rows) == 1 and "民法第373條" in sft_rows[0]["output"], f"Unexpected catalog SFT rows: {sft_rows}"

    assert "get_resources_dirs" in inspect.getsource(iun.get_full_drive_note_content)
    assert inspect.signature(iun.extract_subject_text_corpus).parameters["max_pages_per_note"].default == 0
    note_src = inspect.getsource(cae.archive_uploaded_note)
    assert "safe_subject" in note_src and "clear_six_codes_cache" in note_src


def test_27_ingest_pipeline_drivefs_guards():
    import inspect
    import judicial_open_data as jod
    import merge_all_sft_datasets as msd

    iar_txt = (CODE_DIR / "ingest_academic_resources.py").read_text(encoding="utf-8")
    assert "LAW_RESOURCES_DIR" in iar_txt and "LEGAL_RESOURCES_DIR" in iar_txt and ".docx" in iar_txt
    assert "G:/" not in iar_txt and "G:\\" not in iar_txt

    inl_txt = (CODE_DIR / "ingest_national_laws.py").read_text(encoding="utf-8")
    assert "(FileExistsError, OSError)" in inl_txt and "G:/" not in inl_txt and "G:\\" not in inl_txt

    for mod, fname in ((jod, "judicial_open_data.py"), (msd, "merge_all_sft_datasets.py")):
        txt = (CODE_DIR / fname).read_text(encoding="utf-8")
        assert "G:/" not in txt and "G:\\" not in txt
        rep_src = inspect.getsource(mod._safe_replace)
        assert "PermissionError" in rep_src and "copyfile" in rep_src


# ---------------------------------------------------------------------------
# 28~33. Deep Audit Patch v5.2 深層漏洞清創實測
# ---------------------------------------------------------------------------
def test_28_dev_ingest_view_imports_and_utf8():
    txt = (CODE_DIR / "views" / "dev_ingest_view.py").read_text(encoding="utf-8")
    assert "export_exam_core_database" in txt
    assert 'encoding="utf-8"' in txt


def test_29_evaluator_branch_article_regex():
    from evaluator import _verify_statutes_in_text
    res = _verify_statutes_in_text("依民法第1030條之1、刑法第319條之1規定")
    arts = {s["article_no"]: s["verified"] for s in res.get("statutes", [])}
    assert arts.get("1030-1") is True, f"1030-1 failed: {res}"
    assert arts.get("319-1") is True, f"319-1 failed: {res}"


def test_30_boolean_parser_and_authority_citation():
    from legal_summarizer_engine import BooleanQueryParser, find_legal_doc_by_citation
    tokens = BooleanQueryParser("民法 1030-1").tokens
    assert ("TERM", "1030-1") in tokens, f"1030-1 split unexpectedly: {tokens}"
    doc = find_legal_doc_by_citation("釋字第748號")
    assert doc and doc.get("found") is True, f"釋字第748號 not found: {doc}"


def test_31_doc_parser_docx_tables():
    import io
    from docx import Document
    from doc_parser import parse_document
    d = Document()
    tbl = d.add_table(rows=1, cols=2)
    tbl.cell(0, 0).text = "爭點一"
    tbl.cell(0, 1).text = "民法第184條侵權責任"
    buf = io.BytesIO()
    d.save(buf)
    txt, _ = parse_document(buf.getvalue(), "table_test.docx", auto_ocr_handwriting=False)
    assert "爭點一" in txt and "民法第184條侵權責任" in txt, f"Table text missing: {txt}"


def test_32_uri_and_notes_cache_isolation():
    import inspect
    import textbook_generator as tg
    import judgment_summarizer as js
    assert ".as_uri()" in inspect.getsource(tg._open_ro_sqlite)
    assert ".as_uri()" in inspect.getsource(js.JudgmentSummarizer._get_cache)
    assert "not include_user_notes" in inspect.getsource(tg.TextbookGenerator.get_or_generate_chapter)


def test_33_no_897_insurance_or_fsc_and_bookmarks_remove():
    from views.bookmarks_helper import remove_bookmark, export_bookmarks_docx
    assert callable(remove_bookmark)
    docx_bytes = export_bookmarks_docx([{"category": "法條", "title": "測試", "content": "**粗體**內容"}])
    assert isinstance(docx_bytes, (bytes, bytearray)) and len(docx_bytes) > 100
    lse_txt = (CODE_DIR / "legal_summarizer_engine.py").read_text(encoding="utf-8")
    assert "1090494553" not in lse_txt
    assert "108年度台上大字第897號" not in lse_txt


def test_34_legislative_catalog_v6_accuracy():
    from build_legislative_catalog import DATA_CORE_ARTICLES
    c1223 = DATA_CORE_ARTICLES["民法_第1223條"]["current_article_text"]
    assert "兄弟姊妹" not in c1223 and "二分之一" in c1223
    c23 = DATA_CORE_ARTICLES["公司法_第23條"]["current_article_text"]
    assert "股東會得以決議" in c23 and "實質董事" not in c23
    c759 = DATA_CORE_ARTICLES["民法_第759-1條"]["current_article_text"]
    assert "善意第三人" in c759 and "登記原因無效" not in c759
    c159 = DATA_CORE_ARTICLES["刑事訴訟法_第159條"]["current_article_text"]
    assert "簡式審判程序" in c159
    c1030 = DATA_CORE_ARTICLES["民法_第1030-1條"]["current_article_text"]
    assert "不得讓與或繼承" in c1030


def test_35_no_wrong_grand_bench_or_fake_admin_docs():
    lqe = (CODE_DIR / "legal_query_engine.py").read_text(encoding="utf-8")
    assert "108年度台上大字第897號" not in lqe
    hlp = (CODE_DIR / "harvest_landmark_precedents.py").read_text(encoding="utf-8")
    assert "108 年度台上大字第 897 號" not in hlp
    are = (CODE_DIR / "admin_rulings_engine.py").read_text(encoding="utf-8")
    assert "智著字第 1120418 號函" not in are
    assert "法律字第 11103512340 號函" not in are


def test_36_massive_issues_and_crawl_fts_schema():
    bmi = (CODE_DIR / "build_massive_issues_db.py").read_text(encoding="utf-8")
    assert "build_massive_taxonomy()" in bmi and "Mosaic Mosaic" not in bmi
    cap = (CODE_DIR / "crawl_all_precedents.py").read_text(encoding="utf-8")
    assert "id UNINDEXED" in cap and "PRAGMA journal_mode = WAL;" not in cap


def test_37_cloud_deploy_and_timer_future_date():
    from datetime import date
    from ui.components import _next_aug_first_saturday
    assert _next_aug_first_saturday() > date.today().isoformat()
    pkg = (CODE_DIR / "packages.txt").read_text(encoding="utf-8")
    assert "fonts-noto-cjk" in pkg
    readme = (CODE_DIR / "README.md").read_text(encoding="utf-8")
    assert "DEVELOPER_PASSWORD" in readme and "DEVELOPER_ACCESS_KEY" not in readme


def test_38_inheritance_2026_amendment():
    from legal_qa_engine import calculate_inheritance_shares
    res = calculate_inheritance_shares(1200000, has_spouse=True, order=3, heir_count=2, apply_2026_amendment=True)
    sibs = [h for h in res["heirs_summary"] if "兄弟姊妹" in h["role"]]
    assert sibs and all(h["reserved"] == 0.0 for h in sibs), f"Expected 0 reserved: {sibs}"


def test_39_ui_components_iframe_and_no_forced_a():
    import inspect
    from ui.components import build_wrong_mcq_retry_exam, _render_html_iframe

    retry = build_wrong_mcq_retry_exam([
        {"question_hash": "miss_ans_1", "subject": "民法", "question": "缺答案測試題", "options": {"A": "甲", "B": "乙"}},
    ])
    assert retry["questions"][0]["answer"] == "", f"Missing answer must stay empty: {retry}"
    assert retry["answer_key"]["1"] == ""
    assert "st.iframe" in inspect.getsource(_render_html_iframe)

    app_txt = _read_ui_bundle_text()
    for forbidden in (
        "st.components.v1.html",
        "components.v1",
        "108年度台上大字第897號",
        "108台上大3594",
        "1090494553",
        "上位卷",
        "榜首級",
        "G:/",
        "G:\\",
    ):
        assert forbidden not in app_txt, f"Forbidden pattern in app.py: {forbidden}"
    assert "remove_bookmark(" in app_txt, "app.py must wire remove_bookmark()"


def test_40_repo_hygiene_gitignore_and_archive():
    gi_txt = (CODE_DIR / ".gitignore").read_text(encoding="utf-8")
    for pat in ("desktop.ini", "Thumbs.db", "scratch/", "*.db", "*.sqlite3", "data/judicial_exam_core.db", "data/ingest_log.jsonl"):
        assert pat in gi_txt, f"Missing .gitignore rule: {pat}"

    moved_md = (CODE_DIR / "archive_legacy" / "MOVED_FILES.md").read_text(encoding="utf-8")
    for archived in (
        "generate_1m_judicial_reasoning.py",
        "ingest_lost_and_found.py",
        "law_master_theories_matrix.py",
        "main.py",
        "mass_crawler_pipeline.py",
        "train_evaluator.py",
        "run_crawler.bat",
        "run_train.bat",
    ):
        assert not (CODE_DIR / archived).exists(), f"Archived file still in root: {archived}"
        assert (CODE_DIR / "archive_legacy" / archived).exists(), f"Missing from archive_legacy/: {archived}"
        assert archived in moved_md, f"Missing from MOVED_FILES.md: {archived}"

    readme_txt = (CODE_DIR / "README.md").read_text(encoding="utf-8")
    assert "52 項" in readme_txt, "README.md should reflect 52 automated tests"


def test_41_exam_generator_clean_mcqs_and_no_forced_a():
    import exam_generator as eg
    mcqs = eg.load_all_existing_stage1_mcqs()
    joined = "\n".join(str(m.get("question", "")) + str(m.get("explanation", "")) for m in mcqs)
    assert "108年度台上大字第3594號" not in joined
    assert "108年度台上大字第897號" not in joined
    assert "109年度台上大字第4861號" in joined

    md = eg.format_stage1_exam_markdown({
        "exam_title": "測試卷",
        "questions": [{"question_no": 1, "subject": "民法", "category": "總則", "question": "測試題幹", "options": {"A": "甲", "B": "乙"}, "explanation": ""}],
        "answer_key": {},
    })
    ans_sec = md.split("標準答案速查表")[1] if "標準答案速查表" in md else md
    assert "(待確認)" in ans_sec and "(A)" not in ans_sec and "(None)" not in md


def test_42_legal_qa_engine_zero_div_and_prompts():
    import inspect
    import legal_qa_engine as lqa
    res = lqa.calculate_inheritance_shares(1_000_000, has_spouse=False, order=0, heir_count=0)
    assert res["heirs_summary"][0]["amount"] == 1_000_000.0 and res["heirs_summary"][0]["reserved"] == 0.0 and "1185" in res["heirs_summary"][0]["note"]
    src = inspect.getsource(lqa.LegalQAEngine.answer_legal_question)
    assert src.count("{specific_statute_guide}") >= 4
    assert "audit_res.get(\"total_cases_checked\", 0) <= 0" in inspect.getsource(lqa.LegalQAEngine._verify_and_append_audits)


def test_43_six_codes_strict_boundary_and_grounding():
    import inspect
    import six_codes_engine as sce
    iss18 = sce.get_bar_exam_issues_for_article("民法", "18")
    assert not any("184" in str(it.get("issue_text", "")) for it in iss18), f"民法 18 mis-hit 184: {iss18}"
    admin_laws = sce.get_laws_in_branch("🏢 公法與行政法典")
    assert any("行政" in l for l in admin_laws), f"Admin laws missing: {admin_laws[:5]}"
    ann_src = inspect.getsource(sce.SixCodesDeepAnnotator.annotate_article)
    assert "get_dynamic_legal_grounding" in ann_src and "verify_and_decorate_response" in ann_src


def test_44_unified_corpus_multiword_and_constitution():
    from unified_legal_corpus import get_unified_corpus
    uc = get_unified_corpus()
    multi_hits = uc.search_corpus("借名登記 有權處分", category="ALL", limit=5)
    assert len(multi_hits) >= 1, "Multi-word search_corpus returned empty"
    c748 = uc.search_corpus("748", category="CONSTITUTION", limit=5)
    assert any("748" in str(h.get("title", "")) for h in c748), f"釋字 748 missing: {c748}"


def test_45_db_bridge_list_redaction_and_bookmarks_eastasia():
    import db_bridge_server as dbs
    from views.bookmarks_helper import export_bookmarks_docx
    redacted = dbs._redact_local_paths({"items": [{"path": r"C:\secret\a.db", "name": "ok"}, r"G:\drive\b.db"]})
    assert "path" not in redacted["items"][0] and redacted["items"][0]["name"] == "ok" and len(redacted["items"]) == 1
    docx_bytes = export_bookmarks_docx([{"category": "法條", "title": "民法 184", "content": "**故意**或過失"}])
    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as zf:
        styles_xml = zf.read("word/styles.xml").decode("utf-8", errors="ignore")
        assert "微軟正黑體" in styles_xml


def test_46_llm_timeout_sync_dedup_and_harvest_date():
    import inspect
    import llm_client
    assert "HttpOptions" in inspect.getsource(llm_client.generate_content)
    sync_txt = (CODE_DIR / "sync_gdrive_from_net.py").read_text(encoding="utf-8")
    assert sync_txt.count("if not target_path.exists():") == 1
    hlp_txt = (CODE_DIR / "harvest_landmark_precedents.py").read_text(encoding="utf-8")
    assert "2017/02/14" in hlp_txt


def test_47_source_inspector_and_qa_sources_key():
    import inspect
    import legal_qa_engine as lqa
    from views.source_inspector import normalize_source_item
    s1 = normalize_source_item({"kind": "statute", "title": "民法 第 184 條", "full_text": "因故意或過失..."}, 1)
    s2 = normalize_source_item({"kind": "case", "title": "106 年度第 3 次民事庭會議決議", "full_text": "有權處分說"}, 2)
    s3 = normalize_source_item({"kind": "note", "title": "民法物權筆記.pdf", "full_text": "借名登記爭點"}, 3)
    assert s1["tag"] == "[法1]" and s2["tag"] == "[判2]" and s3["tag"] == "[筆3]"
    assert '"sources": structured_sources' in inspect.getsource(lqa.LegalQAEngine.answer_legal_question)


def test_48_judgment_matrix_build_and_exports():
    from views.judgment_matrix import build_judgment_matrix_df, export_matrix_xlsx, export_matrix_docx
    df = build_judgment_matrix_df([
        {"case_id": "最高法院 108 年度台抗大字第 897 號裁定", "court": "最高法院", "date": "2022/12/09", "holding": "執行法院得終止壽險契約命償付**解約金**", "laws_cited": ["強制執行法第115條"]},
        {"case_id": "最高法院 106 年度第 3 次民事庭會議決議", "court": "最高法院", "date": "2017/02/14", "holding": "借名登記出名人處分採有權處分說", "laws_cited": ["民法第758條"]},
    ], use_llm=False)
    assert len(df) == 2 and "案號" in df.columns
    xlsx_b = export_matrix_xlsx(df)
    assert isinstance(xlsx_b, (bytes, bytearray)) and xlsx_b.startswith(b"PK")
    docx_b = export_matrix_docx(df)
    with zipfile.ZipFile(io.BytesIO(docx_b)) as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8", errors="ignore")
        assert "**" not in doc_xml and "108" in doc_xml


def test_49_sidebar_4_groups_and_all_11_slots():
    from streamlit.testing.v1 import AppTest
    import config
    app_txt = (CODE_DIR / "app.py").read_text(encoding="utf-8")
    for grp in ("📚 法學研究", "✍️ 司律實戰演練", "⚖️ 法典與實務", "🗂️ 個人筆記與管理"):
        assert grp in app_txt, f"Missing sidebar group header: {grp}"
    at = AppTest.from_file(str(CODE_DIR / "app.py"), default_timeout=600)
    at.run()
    assert not at.exception
    slot_keys = {b.key for b in at.button if str(b.key or "").startswith("sidebar_nav_slot_")}
    assert slot_keys == {f"sidebar_nav_slot_{i}" for i in range(11)}, f"Unexpected sidebar keys: {slot_keys}"


# ---------------------------------------------------------------------------
# 50~52. Stage 3 P0 Security, Anti-Hallucination & Atomic I/O Regressions
# ---------------------------------------------------------------------------
def test_50_stage3_tls_auth_and_sft_guard():
    import config

    app_txt = _read_ui_bundle_text()
    assert "verify=False" not in app_txt, "UI bundle must not contain verify=False"
    assert "_DB_ASSETS_LOCK" in app_txt and "PRAGMA quick_check" in app_txt

    idx_tab4 = app_txt.find("        with sft_tab4:")
    assert idx_tab4 != -1, "with sft_tab4: must be dedented to 8 spaces outside sft_tab3"
    tab4_snippet = app_txt[idx_tab4: idx_tab4 + 400]
    assert "if not is_developer():" in tab4_snippet, "sft_tab4 must enforce is_developer()"

    ca_txt = (CODE_DIR / "crawler_authority.py").read_text(encoding="utf-8")
    assert "verify=False" not in ca_txt and "CERT_NONE" not in ca_txt, "crawler_authority.py must verify TLS"

    cfg_txt = (CODE_DIR / "config.py").read_text(encoding="utf-8")
    assert "_LEGACY_DEVELOPER_PASSWORD_SHA256" not in cfg_txt
    with patch.dict(os.environ, {"DEVELOPER_PASSWORD": ""}, clear=False):
        with patch.object(config, "_get_streamlit_secret", return_value=""):
            assert config.verify_developer_password("any_pwd") is False


def test_51_stage3_citation_verifier_and_summarizer():
    from case_citation_verifier import CaseCitationVerifier
    from legal_summarizer_engine import parse_case_abbreviation_query
    from judgment_summarizer import JudgmentSummarizer

    with tempfile.TemporaryDirectory() as td:
        tmp_auth_db = Path(td) / "auth.db"
        conn = sqlite3.connect(str(tmp_auth_db), timeout=30.0)
        try:
            with conn:
                conn.execute(
                    "CREATE TABLE authority_records (id TEXT, category TEXT, sub_type TEXT, case_no TEXT, date TEXT, court TEXT, title TEXT, holding TEXT, reasoning TEXT, extra_meta TEXT)"
                )
                conn.execute(
                    "INSERT INTO authority_records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("I_748", "CONSTITUTIONAL", "大法官解釋", "司法院釋字第748號解釋", "2017-05-24", "司法院大法官", "同性二人婚姻自由案", "民法未保障同性婚姻違憲", "", '{"source_url": "https://cons.judicial.gov.tw/docdata.aspx?fid=100"}'),
                )
        finally:
            conn.close()
        verifier = CaseCitationVerifier()
        verifier.authority_db_path = tmp_auth_db
        with patch.object(verifier, "_get_const_file_map", return_value={}), \
             patch.object(verifier, "_get_precedents_catalog", return_value=[]):
            empty_res = verifier.verify_citation("")
            junk_res = verifier.verify_citation("完全不是案號的文字")
            assert empty_res["is_verified"] is False and junk_res["is_verified"] is False
            interp_res = verifier.verify_citation("司法院釋字第748號")
            assert interp_res["is_verified"] is True and interp_res["match_source"] == "AUTHORITY_DB_INTERPRETATION"

    parsed = parse_case_abbreviation_query("111憲判1")
    assert parsed.get("year") == "111" and parsed.get("track") == "憲判" and parsed.get("no") == "1"
    assert parsed.get("court") == "憲法法庭"

    assert JudgmentSummarizer._is_case_verified({
        "case_id": "最高法院 110 年度台上字第 15 號判決",
        "citations": [{"case_id": "最高法院 110 年度台上字第 1500 號判決", "is_verified": True}],
    }) is False
    assert JudgmentSummarizer._is_case_verified({
        "case_id": "最高法院 110 年度台上字第 15 號判決",
        "citations": [{"case_id": "最高法院 110 年度台上字第 15 號判決", "is_verified": True}],
    }) is True


def test_52_stage3_security_hoffman_and_zipslip():
    import question_bank_engine as qbe
    import mcq_bank_manager as mbm
    import import_judicial_opendata as ijo
    from legal_qa_engine import get_hoffman_factor

    assert qbe._is_submission_file_allowed(Path(r"C:\Windows\System32\drivers\etc\hosts")) is False
    assert qbe._is_submission_file_allowed(Path("/etc/passwd")) is False

    mgr = mbm.MCQBankManager()
    orig_bank = list(mgr.dynamic_bank)
    orig_log = dict(mgr.reports_log)
    try:
        q_item = {
            "id": "__stage3_test_mcq__",
            "subject": "民法",
            "question": "測試報錯審查不得自動覆寫",
            "options": {"A": "甲說", "B": "乙說", "C": "丙說", "D": "丁說"},
            "answer": "A",
            "explanation": "原詳解",
        }
        ai_patch = {
            "success": True,
            "is_valid": True,
            "verdict": "建議改選 B",
            "legal_rationale": "測試理由",
            "corrected_question": "遭竄改題幹",
            "corrected_options": {"A": "1", "B": "2", "C": "3", "D": "4"},
            "corrected_answer": "B",
            "corrected_explanation": "遭竄改詳解",
        }
        with patch.object(mgr, "_save_dynamic_bank"), \
             patch.object(mgr, "_save_reports_log"), \
             patch.object(mgr, "_call_ai_adjudicator", return_value=ai_patch):
            rep_res = mgr.report_and_adjudicate_question(q_item, "答案應為B")
        assert rep_res["status"] == "pending_admin_approval", f"Expected pending_admin_approval, got {rep_res}"
        assert q_item["answer"] == "A", "Live question item must not be overwritten before admin approval"
    finally:
        mgr.dynamic_bank = orig_bank
        mgr.reports_log = orig_log

    assert abs(get_hoffman_factor(2, timing="start") - (1.0 + 1.0 / 1.05)) < 1e-5
    assert abs(get_hoffman_factor(2, timing="end") - (1.0 / 1.05 + 1.0 / 1.10)) < 1e-5

    with tempfile.TemporaryDirectory() as td:
        ex_dir = Path(td) / "out"
        ex_dir.mkdir()
        assert ijo._is_safe_archive_member_path(ex_dir, "../../evil.txt") is None
        assert ijo._is_safe_archive_member_path(ex_dir, "/etc/passwd") is None
        assert ijo._is_safe_archive_member_path(ex_dir, "sub/ok.json") is not None
        bad_zip = Path(td) / "slip.zip"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../../outside.txt", "pwned")
        try:
            ijo._safe_extract_zip(bad_zip, ex_dir)
            raise AssertionError("Zip Slip archive should have been rejected")
        except ValueError:
            pass


def test_53_master_patch_v9_to_v13_regression():
    import re
    import legal_summarizer_engine as lse
    import legal_qa_engine as lqa
    import six_codes_engine as sce

    # 1. BooleanQueryParser 尾端懸空 OR 不可誤中無關文件
    assert lse.evaluate_boolean_query("民法 +", "完全無關刑法文字") is False
    assert lse.evaluate_boolean_query("民法 +", "民法第184條侵權行為") is True

    # 2. 六法中文年代與枝條沿革精準驗證
    assert sce.parse_enactment_year_from_text("中華民國一百零八年公布") == "108"
    assert sce.parse_enactment_year_from_text("中華民國一零八年公布") == "108"
    assert sce.is_article_in_history_entry("185-3", "修正第 185 條之 3 條文") is True
    assert sce.is_article_in_history_entry("185", "修正第 185 條之 3 條文") is False

    # 3. 資遣費預告工資精度與車損營業用機車耐用年數
    sev = lqa.calculate_severance_pay(40000.0, years=3, months=0, days=0, has_advance_notice=False)
    assert sev["notice_pay"] == 40000.0, sev
    dep = lqa.calculate_vehicle_depreciation(100000.0, 0.0, age_years=1, age_months=0, vehicle_type="營業用機車")
    assert dep["part_final_value"] == 46400.0, dep

    # 4. 全專案靜態安全鎖（禁止硬編碼 verify=False 與無防護 z.extractall）
    for pyf in CODE_DIR.rglob("*.py"):
        if "archive_legacy" in pyf.parts or "tests" in pyf.parts:
            continue
        src = pyf.read_text(encoding="utf-8", errors="ignore")
        assert "verify=False" not in src, f"{pyf.name} still contains verify=False"
        assert "z.extractall(" not in src, f"{pyf.name} still contains unprotected z.extractall("




def test_54_v15_v3_features_and_zero_regression():
    """Patch v15: 驗證 v3 五大進階備考功能 (A-E) + Anki/Analytics/Stage2 零崩潰，且 v8-v14 安全修復零回退。"""
    import io
    import json
    import tempfile
    import zipfile
    from views.anki_exporter import build_anki_apkg
    from views.analytics_helper import load_evaluation_history, summarize_evaluation_analytics
    from views.eval_post_tools import analyze_handwriting_pacing, build_missed_issues_anki_cards
    from views.six_codes_study_tools import (
        _extract_roc_year_from_precedent,
        annotate_precedent_evolution,
        get_article_exam_frequency,
        render_cloze_article_html,
    )
    from ui.components import compute_stage2_pacing_plan

    # 1. Feature A: 命題熱度與真題反查
    with tempfile.TemporaryDirectory() as td:
        cat = Path(td) / "exams_catalog.json"
        cat.write_text(
            json.dumps(
                [
                    {"year": "113", "school": "司律", "subject": "民法", "exam_text": "甲依民法第184條請求賠償"},
                    {"year": "112", "school": "司律", "subject": "民法", "exam_text": "依民法第一百八十四條第一項"},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        freq = get_article_exam_frequency("民法", "184", catalog_path=cat, current_roc_year=115)
        assert freq["count"] == 2 and freq["tier"] == "⭐ B級高頻", f"Unexpected freq: {freq}"

    # 2. Feature B & C: 手寫配速體檢 + 漏寫爭點 Anki 匯出
    pacing = analyze_handwriting_pacing("一、" + "甲" * 300 + "\n二、" + "乙" * 80, allocated_mins=90)
    assert pacing["effective_chars"] >= 380 and len(pacing["sections"]) == 2
    assert pacing["imbalance_warning"], "Expected imbalance warning for 3.75x ratio"
    cards = build_missed_issues_anki_cards(
        {"missed_issues": ["表見代理之歸責性"], "suggested_revision": "應併論民法第169條"},
        question_text="甲無權代理乙出賣A地",
    )
    apkg = build_anki_apkg(cards, deck_name="v15_test")
    with zipfile.ZipFile(io.BytesIO(apkg), "r") as zf:
        assert "collection.anki2" in zf.namelist() and "media" in zf.namelist()

    # 3. Feature D: 挖空默背 XSS + HTML 實體安全
    cloze = render_cloze_article_html('<script>alert(1)</script>因故意或過失，非經"書面"同意，逾30日無效', "民法184")
    assert "<script>" not in cloze and "&quot;" in cloze and "<details" in cloze

    # 4. Feature E: 西元年 2024 不誤判為民國 24 年 & 演變分級
    assert _extract_roc_year_from_precedent({"date": "2024年5月1日"}) == 113
    ev = annotate_precedent_evolution([
        {"case_id": "最高法院 98 年台上字第 100 號判例", "holding": "舊見解"},
        {"case_id": "最高法院 109 年度台上大字第 4861 號大法庭裁定", "holding": "新見解"},
    ])
    assert ev[0]["evolution_level"] == "grand_chamber" and ev[1]["evolution_level"] == "legacy_caution"

    # 5. Feature #4 & #6: Analytics (含 0 分不丟失) & Stage 2 配速
    with tempfile.TemporaryDirectory() as td:
        rp = Path(td) / "report_01.json"
        rp.write_text(
            json.dumps(
                {
                    "total_score": 0,
                    "issue_spotting_score": 0,
                    "legal_reasoning_score": 0,
                    "precedent_scholarship_score": 0,
                    "subsumption_score": 0,
                    "missed_issues": ["消滅時效"],
                }
            ),
            encoding="utf-8",
        )
        recs = load_evaluation_history(reports_dir=Path(td))
        assert len(recs) == 1 and summarize_evaluation_analytics(recs)["count"] == 1
    plan = compute_stage2_pacing_plan(180, 200, 100)
    assert plan["allocated_mins"] == 90

    # 6. Zero-Regression Guards (v8-v14)
    comp_txt = (CODE_DIR / "ui" / "components.py").read_text(encoding="utf-8")
    assert "safe_date_js = _json.dumps" in comp_txt, "v11 components.py XSS fix regressed!"
    assert "html.escape(preset_name)" not in comp_txt, "v15 NameError html.escape must use _html.escape!"
    bm_txt = (CODE_DIR / "views" / "bookmarks_helper.py").read_text(encoding="utf-8")
    assert "user_bookmarks.db" in bm_txt, "v8/v9 user_bookmarks.db isolation regressed!"
    app_txt = _read_ui_bundle_text()
    assert 'subprocess.Popen(["explorer", f"/select,{str(resolved_path)}"])' in app_txt, "v9 explorer fix regressed!"
    assert "[-20:]" in app_txt, "v14 qa_conversation_history cap regressed!"




def test_55_master_patch_v16_core_hardening():
    """Patch v16: 驗證 config TLS 防降級、doc_parser 異常圖片與合併格去重、community_archive 副檔名白名單與去重、judgment_summarizer 東亞字型與雙端截斷、unified_corpus 執行緒安全。"""
    import io
    import zipfile
    import community_archive_engine as cae
    import doc_parser
    from judgment_summarizer import JudgmentSummarizer

    # 1. config.safe_requests_get pops caller verify kwarg
    cfg_txt = (CODE_DIR / "config.py").read_text(encoding="utf-8")
    assert 'kwargs.pop("verify", None)' in cfg_txt, "config.py missing verify kwarg pop!"

    # 2. doc_parser handles empty bytes & corrupt image without uncaught crash
    txt_e, imgs_e = doc_parser.parse_document(b"", "empty.pdf", auto_ocr_handwriting=False)
    assert txt_e == "" and imgs_e == []
    txt_bad, imgs_bad = doc_parser.parse_document(b"not-a-real-png", "broken.png", auto_ocr_handwriting=False)
    assert "失敗" in txt_bad and imgs_bad == []

    # 3. community_archive_engine blocks dangerous extensions (.exe/.py/.html)
    assert cae.archive_uploaded_note(b"MZ...", "malware.exe", subject="民法") == {}
    assert cae.archive_uploaded_note(b"<script>", "xss.html", subject="民法") == {}
    assert cae.archive_uploaded_note(b"print(1)", "evil.py", subject="民法") == {}

    # 4. judgment_summarizer DOCX includes w:eastAsia CJK font XML binding
    js = JudgmentSummarizer()
    docx_bytes = js.generate_summary_docx({
        "case_id": "109年度台上大字第4861號",
        "court": "最高法院",
        "summary_markdown": "### 一、基礎事實\n測試內文",
    })
    assert docx_bytes and len(docx_bytes) > 500
    with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8", errors="replace")
        assert "w:eastAsia" in doc_xml, "judgment_summarizer DOCX missing w:eastAsia!"

    # 5. unified_legal_corpus has RLock on _query_cache and safe .get() for MY_NOTES
    ulc_txt = (CODE_DIR / "unified_legal_corpus.py").read_text(encoding="utf-8")
    assert "_query_cache_lock" in ulc_txt and 'n.get("filename"' in ulc_txt




def test_56_master_patch_v17_pipeline_and_verifier():
    """Patch v17: 驗證 CI Gate 2 extractall 合規、RAR/7z 目錄與磁碟機路徑防護、crawler 例外安全、case_citation_verifier 大寫中文數字與 URL 編碼。"""
    import re
    from case_citation_verifier import chinese_to_number, get_case_verifier

    # 1. Formal legal numerals & 10000+ in case_citation_verifier
    assert chinese_to_number("壹佰零玖") == 109
    assert chinese_to_number("一萬二千三百四十五") == 12345
    assert chinese_to_number("貳拾參") == 23
    ver = get_case_verifier()
    u = ver.build_official_judicial_url("109台上大4861", jid="TPSV,109,台上大,4861&evil=1")
    assert "&evil=1" not in u and "%26evil%3D1" in u

    # 2. CI Gate 2 extractall compliance on import_judicial_opendata.py & build_million_judgments_db.py
    for fname in ("import_judicial_opendata.py", "build_million_judgments_db.py"):
        ls = (CODE_DIR / fname).read_text(encoding="utf-8").splitlines()
        for i, l in enumerate(ls, 1):
            if ".extractall(" in l and not l.strip().startswith("#"):
                ctx = "\n".join(ls[max(0, i - 6):i])
                assert "is_relative_to" in ctx or "_validate_member_names" in ctx, f"CI Gate 2 fail in {fname}:{i}"

    # 3. crawler_authority safe retry tuple & ZipFile context manager
    ca_txt = (CODE_DIR / "crawler_authority.py").read_text(encoding="utf-8")
    assert "with zipfile.ZipFile(io.BytesIO(content_bytes)) as zf:" in ca_txt
    assert "getattr(getattr(urllib3" in ca_txt

    # 4. export_exam_core_db VACUUM busy_timeout
    ex_txt = (CODE_DIR / "export_exam_core_db.py").read_text(encoding="utf-8")
    assert "PRAGMA busy_timeout=60000" in ex_txt




def test_57_master_patch_v18_final_polish():
    """Patch v18: 驗證 Streamlit Cloud requirements.txt 補齊 openpyxl/pandas、sync_gdrive 0xFFFFFFFF 防護、SFT 腳本 None 安全與原子寫入。"""
    import merge_all_sft_datasets as ms

    # 1. requirements.txt includes openpyxl & pandas
    req_txt = (CODE_DIR / "requirements.txt").read_text(encoding="utf-8")
    assert "openpyxl>=" in req_txt and "pandas>=" in req_txt, "requirements.txt missing openpyxl or pandas!"

    # 2. merge_all_sft_datasets.compute_hash tolerates None fields & weighted write is atomic
    h = ms.compute_hash({"instruction": None, "input": "民法184", "output": None})
    assert isinstance(h, str) and len(h) == 64
    ms_txt = (CODE_DIR / "merge_all_sft_datasets.py").read_text(encoding="utf-8")
    assert "rng = random.Random(random_seed)" in ms_txt and "_safe_replace(tmp_weighted, out_weighted_file)" in ms_txt

    # 3. sync_gdrive_from_net guards 0xFFFFFFFF INVALID_FILE_ATTRIBUTES & prunes backup dirs
    sg_txt = (CODE_DIR / "sync_gdrive_from_net.py").read_text(encoding="utf-8")
    assert "0xFFFFFFFF" in sg_txt and 'd.startswith("_backup_patch_")' in sg_txt

    # 4. ingest_exam_banks_to_sft & ingest_academic_resources use atomic writes
    assert "os.replace(str(tmp_out), str(OUT_SFT_FILE))" in (CODE_DIR / "ingest_exam_banks_to_sft.py").read_text(encoding="utf-8")
    assert "def _atomic_write_text(" in (CODE_DIR / "ingest_academic_resources.py").read_text(encoding="utf-8")




def test_58_master_patch_v19_cross_audit_zero_defect():
    """Patch v19: 驗證外部跨審計 5 項缺陷全數收斂（Mode 9 方案 B 權限鎖、app.py 3 處 XSS 轉義、900 參數上限分批、dfm 路徑白名單與按需 PDF、零 G: 硬編碼）。"""
    app_txt = _read_ui_bundle_text()
    # 1. Mode 9 Plan B developer lock
    assert "elif not is_developer():" in app_txt and "SFT 筆記蒸餾上傳已鎖定" in app_txt
    # 2. 3x html.escape XSS fixes
    assert '{html.escape(str(court or ""), quote=True)}' in app_txt
    assert '{html.escape(str(cause or ""), quote=True)}' in app_txt
    assert "html.escape(str(meta.get('generated_at')), quote=True)" in app_txt

    # 3. build_million_judgments_db <= 900 SQLite variable chunking & no G:/ hardcode
    bm_txt = (CODE_DIR / "build_million_judgments_db.py").read_text(encoding="utf-8")
    assert "sql_chunk = min(max(1, int(batch_size or 500)), 900)" in bm_txt
    assert "G:/我的雲端硬碟" not in bm_txt

    # 4. developer_file_manager internal _is_in_allowed_roots & on-demand PDF toggle
    dfm_txt = (CODE_DIR / "developer_file_manager.py").read_text(encoding="utf-8")
    assert "if cand and _is_in_allowed_roots(cand) and cand.exists()" in dfm_txt
    assert 'key=f"tgl_dfm_pdf_{idx}"' in dfm_txt

    # 5. Zero hardcoded G: drive paths in export_exam_core_db & ingest_opendata_lowmem
    for fname in ("export_exam_core_db.py", "ingest_opendata_lowmem.py"):
        ftxt = (CODE_DIR / fname).read_text(encoding="utf-8")
        assert "G:/我的雲端硬碟" not in ftxt and "G:\\我的雲端硬碟" not in ftxt, f"Hardcoded G: path in {fname}"




def test_59_master_patch_v20_app_hardening():
    """Patch v20: 驗證 app.py 社群題庫寫入權限鎖、quick_up 拒絕後不誤重跑、雙處 PDF 15MB 上限與按需載入、up_note_file.getvalue() 防重複讀取空白。"""
    app_txt = _read_ui_bundle_text()
    assert "社群題庫寫入已鎖定" in app_txt
    assert 'key=f"tgl_m8_pdf_{idx}_{m_idx}"' in app_txt
    assert "up_note_file.read()" not in app_txt
    assert "up_note_file.getvalue()" in app_txt
    assert 'st.success(f"✅ 檔案 `{safe_up_name}`' in app_txt




def test_60_master_patch_v21_summarizer_upload_unification():
    """Patch v21: 驗證 Mode 7 雙處裁判上傳統一改用 parse_document(.getvalue())（零 .read() EOF、支援 Word 表格與 CP950）及教科書進度原子寫入。"""
    app_txt = _read_ui_bundle_text()
    assert "init_uploaded_file.read()" not in app_txt
    assert "docx.Document(init_uploaded_file)" not in app_txt
    assert "parse_document(init_uploaded_file.getvalue(), init_uploaded_file.name)" in app_txt
    assert "parse_document(uploaded_doc_file.getvalue(), uploaded_doc_file.name)" in app_txt
    assert "os.replace(str(tmp_pf), str(progress_file))" in app_txt




def test_61_master_patch_v22_p0_re_and_no_missing_imports():
    """Patch v22: 驗證 question_bank_engine 補齊 import re 防 P0 NameError，並清除 ingest_lost_and_found 與 legal_rag_helper 遺失模組引用。"""
    import question_bank_engine as qbe

    assert hasattr(qbe, "re"), "question_bank_engine missing module-level import re!"
    m = qbe.re.search(r"[A-D]", "(C)")
    assert m and m.group(0) == "C"

    for fname in ("app.py", "ingest_user_notes_to_sft.py"):
        ftxt = (CODE_DIR / fname).read_text(encoding="utf-8")
        assert "ingest_lost_and_found" not in ftxt, f"Missing module ingest_lost_and_found still referenced in {fname}"

    tb_txt = (CODE_DIR / "textbook_generator.py").read_text(encoding="utf-8")
    assert "legal_rag_helper" not in tb_txt, "Missing module legal_rag_helper still referenced in textbook_generator.py"
    assert "get_unified_corpus_engine" in tb_txt




def test_62_full_project_ast_undefined_names_and_imports():
    """Patch v23: 全專案 AST 靜態掃描所有 .py 檔（模組層級與函式作用域未定義名稱＋遺失本地模組），永久杜絕漏 import 引發 NameError。"""
    import ast
    import builtins
    import sys

    builtins_set = set(dir(builtins)) | {
        "__file__", "__name__", "__doc__", "__package__", "__spec__",
        "__annotations__", "__all__", "__builtins__", "self", "cls",
    }
    py_files = [
        p for p in sorted(CODE_DIR.rglob("*.py"))
        if "__pycache__" not in p.parts and "archive_legacy" not in p.parts
    ]
    assert len(py_files) >= 50, f"Unexpectedly few Python files scanned: {len(py_files)}"

    local_mods = {"views", "ui", "tests"}
    for fp in py_files:
        rel = fp.relative_to(CODE_DIR)
        if rel.name == "__init__.py":
            local_mods.add(rel.parent.as_posix().replace("/", "."))
        else:
            local_mods.add(rel.with_suffix("").as_posix().replace("/", "."))
            if len(rel.parts) == 1:
                local_mods.add(rel.stem)

    known_3p = {
        "streamlit", "pandas", "openpyxl", "docx", "fitz", "pymupdf", "pdfplumber",
        "pypdfium2", "PIL", "pydantic", "requests", "urllib3", "bs4", "dotenv",
        "tqdm", "pptx", "rarfile", "py7zr", "google", "fastapi", "uvicorn",
        "starlette", "Foundation", "yaml", "numpy", "lxml", "certifi",
        "charset_normalizer", "opencc", "jieba",
    }
    stdlib_mods = set(sys.stdlib_module_names) | {"__future__"}

    def _add_target(t, s):
        if isinstance(t, ast.Name):
            s.add(t.id)
        elif isinstance(t, (ast.Tuple, ast.List)):
            for e in t.elts:
                _add_target(e, s)
        elif isinstance(t, ast.Starred):
            _add_target(t.value, s)

    def _collect_shallow(stmts, s):
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                s.add(st.name)
            elif isinstance(st, (ast.Import, ast.ImportFrom)):
                for a in st.names:
                    if a.name != "*":
                        s.add(a.asname or a.name.split(".")[0])
            elif isinstance(st, ast.Assign):
                for t in st.targets:
                    _add_target(t, s)
            elif isinstance(st, (ast.AnnAssign, ast.AugAssign)):
                _add_target(st.target, s)
            elif isinstance(st, (ast.For, ast.AsyncFor)):
                _add_target(st.target, s)
                _collect_shallow(st.body, s)
                _collect_shallow(st.orelse, s)
            elif isinstance(st, (ast.With, ast.AsyncWith)):
                for it in st.items:
                    if it.optional_vars:
                        _add_target(it.optional_vars, s)
                _collect_shallow(st.body, s)
            elif isinstance(st, (ast.If, ast.While)):
                _collect_shallow(st.body, s)
                _collect_shallow(st.orelse, s)
            elif isinstance(st, ast.Try):
                _collect_shallow(st.body, s)
                for h in st.handlers:
                    if h.name:
                        s.add(h.name)
                    _collect_shallow(h.body, s)
                _collect_shallow(st.orelse, s)
                _collect_shallow(st.finalbody, s)

    undef_hits = []
    missing_mod_hits = []

    for fp in py_files:
        rel_str = fp.relative_to(CODE_DIR).as_posix()
        tree = ast.parse(fp.read_text(encoding="utf-8", errors="replace"))

        # 1. Missing local module check
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods = [node.module]
            for m in mods:
                top = m.split(".")[0]
                if top in stdlib_mods or top in known_3p or top in local_mods or m in local_mods:
                    continue
                missing_mod_hits.append(f"{rel_str}:{node.lineno} -> {m}")

        # 2. Function-scope undefined-name check (skip star-import files)
        if any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names) for n in ast.walk(tree)):
            continue
        mod_bindings = set(builtins_set)
        _collect_shallow(tree.body, mod_bindings)

        def _check_fn(fn_node, parent_bindings):
            local_defs = set(parent_bindings)
            for sub in ast.walk(fn_node):
                if isinstance(sub, ast.arg):
                    local_defs.add(sub.arg)
                elif isinstance(sub, (ast.Import, ast.ImportFrom)):
                    for a in sub.names:
                        if a.name != "*":
                            local_defs.add(a.asname or a.name.split(".")[0])
                elif isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    local_defs.add(sub.name)
                elif isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                    local_defs.add(sub.id)
                elif isinstance(sub, ast.ExceptHandler) and sub.name:
                    local_defs.add(sub.name)
                elif isinstance(sub, ast.NamedExpr):
                    local_defs.add(sub.target.id)
            for sub in ast.walk(fn_node):
                if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load):
                    if sub.id not in local_defs:
                        undef_hits.append(f"{rel_str}:{sub.lineno} ({fn_node.name}) -> {sub.id}")

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                _check_fn(node, mod_bindings)
            elif isinstance(node, ast.ClassDef):
                cls_defs = set(mod_bindings)
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        cls_defs.add(item.name)
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        _check_fn(item, cls_defs)

    assert not missing_mod_hits, f"Missing module imports detected: {missing_mod_hits[:10]}"
    assert not undef_hits, f"Undefined names (potential NameError) detected: {undef_hits[:10]}"




def test_63_master_patch_v24_deep_audit_p0_closure():
    """Patch v24: 驗證 17k 深度總檢全量 P0 閉環（CORS/XSRF 安全、未停止適用防誤判、10級失能與繼承不崩潰、零嵌套 expander、權限鎖與引文 HTML 渲染）。"""
    from views.six_codes_study_tools import annotate_precedent_evolution

    # 1. .streamlit/config.toml does not disable CORS or XSRF and caps upload size
    toml_p = CODE_DIR / ".streamlit" / "config.toml"
    if toml_p.exists():
        toml_txt = toml_p.read_text(encoding="utf-8")
        assert "enableCORS = false" not in toml_txt and "enableXsrfProtection = false" not in toml_txt
        assert "maxUploadSize = 5000" not in toml_txt

    # 2. six_codes_study_tools does NOT misclassify 未停止適用 as superseded
    ev = annotate_precedent_evolution([
        {"case_id": "最高法院 108 年度台上大字第 1636 號", "status": "未停止適用", "holding": "有效見解"},
        {"case_id": "最高法院 80 年台上字第 100 號判例", "status": "不再援用", "holding": "舊見解"},
    ])
    by_cid = {x["case_id"]: x for x in ev}
    assert by_cid["最高法院 108 年度台上大字第 1636 號"]["evolution_level"] != "superseded"
    assert by_cid["最高法院 80 年台上字第 100 號判例"]["evolution_level"] == "superseded"

    # 3. app.py / views P0 regression locks
    app_txt = _read_ui_bundle_text()
    assert 'if "0級" not in c_pi_dis_lvl' not in app_txt, "10級 contains 0級 bug regressed!"
    assert "calc_i_order.split('：')[1]" not in app_txt, "Inheritance IndexError regressed!"
    assert 'stage1_draft_answers' in app_txt, "Stage 1 hidden-answer persistence missing!"
    assert 'with st.expander("📜 【判決理由與主文全文】"' not in app_txt, "Nested expander in judgment card regressed!"
    assert 'with st.expander("🔍 檢視出題者提供之評分要點/參考答案")' not in app_txt
    assert 'if is_developer() and st.button("🔄 一鍵刷新最新司律與專技考題"' in app_txt
    assert 'if is_developer() and st.button(f"🌐 連線主管機關資料庫即時爬取' in app_txt
    # All render_formatted_article_quote markdown calls include unsafe_allow_html=True
    for line in app_txt.splitlines():
        if "st.markdown(render_formatted_article_quote(" in line:
            assert "unsafe_allow_html=True" in line, f"Missing unsafe_allow_html=True: {line}"




def test_64_zero_nested_expanders_and_v25_p1_fixes():
    """Patch v25: 全專案 AST 永久鎖定零嵌套 st.expander，並驗證職災互斥、剩餘財產零差額文案、存證信函重生成版本遞增與錯題科目不污染。"""
    import ast

    def _is_exp(node):
        for item in node.items:
            ce = item.context_expr
            if isinstance(ce, ast.Call) and isinstance(ce.func, ast.Attribute) and ce.func.attr == "expander":
                return True
        return False

    nested = []
    for fp in sorted(CODE_DIR.rglob("*.py")):
        if "__pycache__" in fp.parts or "archive_legacy" in fp.parts or "tests" in fp.parts:
            continue
        tree = ast.parse(fp.read_text(encoding="utf-8", errors="replace"))
        rel = fp.relative_to(CODE_DIR).as_posix()

        def _walk(n, depth, outer_ln):
            if isinstance(n, ast.With) and _is_exp(n):
                if depth >= 1:
                    nested.append(f"{rel}:L{outer_ln}->L{n.lineno}")
                for ch in ast.iter_child_nodes(n):
                    _walk(ch, depth + 1, outer_ln or n.lineno)
            else:
                for ch in ast.iter_child_nodes(n):
                    _walk(ch, depth, outer_ln)

        _walk(tree, 0, None)

    assert not nested, f"Nested st.expander detected (StreamlitAPIException risk): {nested[:10]}"

    app_txt = _read_ui_bundle_text()
    assert "disability_days=0 if c_occ_death else int(c_occ_dis_days)" in app_txt
    assert 'st.session_state["qa_notice_rev"] = int(st.session_state.get("qa_notice_rev", 0)) + 1' in app_txt
    assert 'subject=str(exam_data.get("subject") or q.get("category") or "法學綜合")' in app_txt
    assert "雙方婚後淨財產相等，無剩餘財產差額可資分配" in app_txt




def test_65_master_patch_v26_p1_closure():
    """Patch v26: 驗證大小寫壓縮檔掃描、清除講義殘留、熱搜跳轉同步、QA 審計卡零引用不亮假綠燈、SFT 空白提取與錯誤不吞沒。"""
    app_txt = _read_ui_bundle_text()
    assert 'f.suffix.lower() in (".rar", ".7z", ".zip", ".json", ".jsonl")' in app_txt
    assert 'st.session_state["chosen_eval_lecture_full_text"] = ""' in app_txt
    assert 'pending_widgets={"ai_query_text_area": active_q}' in app_txt
    assert 'audit.get("has_unverified_case") or audit.get("has_unverified_statute")' in app_txt
    assert "本回覆未包含待查核之具體裁判案號或條號引用" in app_txt
    assert "未能自上傳檔案提取到有效文字" in app_txt
    assert "模型生成逾時，請確認 API Key 與網路連線。" not in app_txt




def test_66_master_patch_v27_consolidation():
    """Patch v27: 驗證低風險架構整併（爭點分類樹合併＋相容 shim、app.get_db_path 去重、SFT 共用雜湊與統一 CLI、法規／權威爬蟲統一入口）。"""
    import core_issues_taxonomy as core_t
    import comprehensive_issues_taxonomy as comp_t
    from merge_all_sft_datasets import compute_text_hash

    assert core_t.get_available_domains is comp_t.get_available_domains
    assert core_t.get_issues is comp_t.get_issues
    assert len(compute_text_hash("民法第184條")) == 64

    app_txt = _read_ui_bundle_text()
    assert "from core_issues_taxonomy import (" in app_txt
    assert "from config import get_db_path as _config_get_db_path" in app_txt

    for fn in ("ingest_exam_banks_to_sft.py", "ingest_academic_resources.py"):
        assert "from merge_all_sft_datasets import compute_text_hash" in (CODE_DIR / fn).read_text(encoding="utf-8")
    assert "--ingest-national" in (CODE_DIR / "six_codes_updater.py").read_text(encoding="utf-8")
    assert "--precedents" in (CODE_DIR / "crawler_authority.py").read_text(encoding="utf-8")
    assert "--catalog" in (CODE_DIR / "crawler_authority.py").read_text(encoding="utf-8")




def test_67_master_patch_v28_nav_and_export_errors():
    """Patch v28: 驗證 Mode 5 七子頁整數索引與字串完全對齊（不再誤跳舊 5 頁映射），以及摘要匯出失敗不再假稱產生中。"""
    from ui.navigation import M5_SUB_MODES, resolve_m5_sub_mode

    for idx, expected in enumerate(M5_SUB_MODES):
        assert resolve_m5_sub_mode(idx) == expected, f"Index {idx} mapped to {resolve_m5_sub_mode(idx)} instead of {expected}"

    app_txt = _read_ui_bundle_text()
    assert 'st.session_state["m5_sub_mode_idx"] = m5_active_tab' in app_txt
    assert 'st.button("📄 Word 產生中"' not in app_txt
    assert 'st.button("📕 PDF 產生中"' not in app_txt



def test_68_v29_cross_module_contracts_and_ui_wiring():
    """驗證 v29 全專案跨模組 import 符號/函式簽章一致性、判決矩陣審級判定與 UI 清除/跳轉接線。"""
    import ast
    import sys

    code_root = Path(__file__).resolve().parent.parent
    py_files = sorted(code_root.rglob("*.py"))

    mod_exports = {}
    mod_funcs = {}
    for pf in py_files:
        rel = pf.relative_to(code_root)
        if str(rel).startswith("tests"):
            continue
        mod_name = ".".join(rel.with_suffix("").parts)
        tree = ast.parse(pf.read_text(encoding="utf-8", errors="replace"), filename=str(rel))
        exports = set()
        funcs = {}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                exports.add(node.name)
                args = node.args
                pos_args = [a.arg for a in args.posonlyargs] + [a.arg for a in args.args]
                all_kw = set(a.arg for a in args.args) | set(a.arg for a in args.kwonlyargs)
                funcs[node.name] = (len(pos_args), all_kw, args.vararg is not None, args.kwarg is not None)
            elif isinstance(node, ast.ClassDef):
                exports.add(node.name)
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        exports.add(t.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                exports.add(node.target.id)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    exports.add(a.asname or a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                for a in node.names:
                    exports.add("*" if a.name == "*" else (a.asname or a.name))
            elif isinstance(node, (ast.Try, ast.If)):
                for sub in ast.walk(node):
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        exports.add(sub.name)
                    elif isinstance(sub, ast.Assign):
                        for t in sub.targets:
                            if isinstance(t, ast.Name):
                                exports.add(t.id)
                    elif isinstance(sub, ast.ImportFrom):
                        for a in sub.names:
                            exports.add("*" if a.name == "*" else (a.asname or a.name))
        mod_exports[mod_name] = exports
        mod_exports[rel.stem] = exports
        mod_funcs[mod_name] = funcs
        mod_funcs[rel.stem] = funcs

    missing_syms = []
    sig_errors = []
    for pf in py_files:
        rel = str(pf.relative_to(code_root))
        if rel.startswith("tests"):
            continue
        tree = ast.parse(pf.read_text(encoding="utf-8", errors="replace"), filename=rel)
        imp_funcs = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module in mod_exports:
                ex = mod_exports[node.module]
                for a in node.names:
                    if a.name != "*":
                        if "*" not in ex and a.name not in ex:
                            missing_syms.append(f"{rel}:{node.lineno} from {node.module} import {a.name}")
                        imp_funcs[a.asname or a.name] = (node.module, a.name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in imp_funcs:
                m, fn = imp_funcs[node.func.id]
                if fn in mod_funcs.get(m, {}):
                    max_pos, all_kw, has_varargs, has_varkw = mod_funcs[m][fn]
                    if any(isinstance(a, ast.Starred) for a in node.args) or any(kw.arg is None for kw in node.keywords):
                        continue
                    if not has_varargs and len(node.args) > max_pos:
                        sig_errors.append(f"{rel}:{node.lineno} {m}.{fn} too many pos args ({len(node.args)} > {max_pos})")
                    if not has_varkw:
                        for kw in node.keywords:
                            if kw.arg not in all_kw:
                                sig_errors.append(f"{rel}:{node.lineno} {m}.{fn} unexpected kwarg '{kw.arg}'")

    assert not missing_syms, f"跨模組 import 不存在符號: {missing_syms}"
    assert not sig_errors, f"跨模組函式呼叫簽章不符: {sig_errors}"

    if str(code_root) not in sys.path:
        sys.path.insert(0, str(code_root))
    import ingest_national_laws
    assert callable(getattr(ingest_national_laws, "main", None)), "ingest_national_laws.main 必須存在且可呼叫"

    jm_src = (code_root / "views" / "judgment_matrix.py").read_text(encoding="utf-8")
    assert "infer_disposition_intelligence(raw_body)" in jm_src
    assert 'disp_info.get("badge")' in jm_src
    from judicial_appeal_chain import infer_disposition_intelligence
    disp = infer_disposition_intelligence("最高法院認原判決違背法令，原判決廢棄發回臺灣高等法院更審。")
    assert disp.get("is_reversal") is True and "廢棄發回" in (disp.get("badge") or "")

    app_src = _read_ui_bundle_text()
    assert 'st.session_state.pop("gen_from_statute_topic"' in app_src
    for wkey in [
        'set_pending_widget_value("lb_filter_no_issue_cb", True)',
        'set_pending_widget_value("cb_lp_filter_no_issue", True)',
        'set_pending_widget_value("ai_query_text_area", "")',
        'set_pending_widget_value("txt_input_issue_doctrine_topic", "")',
    ]:
        assert wkey in app_src, f"缺少清除 widget key 呼叫: {wkey}"


def test_69_v30_all_sqlite_connects_have_timeout():
    """驗證全專案所有非測試模組之 sqlite3.connect() 皆已顯式設定 timeout，防止併發鎖庫。"""
    import ast

    code_root = Path(__file__).resolve().parent.parent
    missing_timeout = []
    for pf in sorted(code_root.rglob("*.py")):
        rel = str(pf.relative_to(code_root))
        if rel.startswith("tests"):
            continue
        tree = ast.parse(pf.read_text(encoding="utf-8", errors="replace"), filename=rel)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "connect"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "sqlite3"
            ):
                if not any(kw.arg == "timeout" for kw in node.keywords):
                    missing_timeout.append(f"{rel}:{node.lineno}")
    assert not missing_timeout, f"發現未設 timeout 的 sqlite3.connect(): {missing_timeout}"



def test_70_p29_multi_tenant_perf_and_wiring():
    """驗證 P29 雲端多租戶隔離、N+1 全文快取、行政命令/擬答狀態持久化、子庫參數接線與雜湊統一。"""
    import inspect
    import sys

    code_root = Path(__file__).resolve().parent.parent
    if str(code_root) not in sys.path:
        sys.path.insert(0, str(code_root))

    # 1. exam_bank_crawler.ocr_exam_by_id 支援 persist=False 隔離
    from exam_bank_crawler import LawExamBankCrawler
    sig_ocr = inspect.signature(LawExamBankCrawler.ocr_exam_by_id)
    assert "persist" in sig_ocr.parameters and sig_ocr.parameters["persist"].default is True

    # 2. export_exam_core_database 支援 filter_substantive_issue / prioritize_high_courts
    from export_exam_core_db import export_exam_core_database
    sig_exp = inspect.signature(export_exam_core_database)
    assert "filter_substantive_issue" in sig_exp.parameters
    assert "prioritize_high_courts" in sig_exp.parameters

    # 3. ingest_user_notes_to_sft.compute_hash 與 merge_all_sft_datasets.compute_text_hash 一致
    from ingest_user_notes_to_sft import compute_hash
    from merge_all_sft_datasets import compute_text_hash
    assert compute_hash("  民法第184條  ") == compute_text_hash("  民法第184條  ")

    # 4. app.py / services / views 多租戶、快取、狀態持久化與接線檢查
    app_src = _read_ui_bundle_text()
    for needle in [
        "def _cached_get_full_text(",
        "def _cached_get_order_details(",
        "_max_q_cap = 100 if is_developer() else 15",
        '"guest_wrong_mcqs"',
        "crawler.ocr_exam_by_id(e_id, persist=is_developer())",
        "bank_tab1_model_ans_",
        "bank_tab3_model_ans_",
        '"ao_last_results"',
        "filter_substantive_issue=opt_filter_issue",
        "prioritize_high_courts=opt_include_high",
    ]:
        assert needle in app_src, f"app.py 缺少 P29 必備修補標記: {needle}"



def test_71_p31_editorial_ui_and_skill_md():
    """驗證 P31 去 AI 感編輯室法律 UI 規範、零 balloons/gradient、職災喪葬費與 SKILL.md/AGENTS.md 存在。"""
    code_root = Path(__file__).resolve().parent.parent

    # 1. SKILL.md & AGENTS.md 必須存在且具備核心契約
    skill_path = code_root / "SKILL.md"
    agents_path = code_root / "AGENTS.md"
    assert skill_path.exists(), "缺少 code/SKILL.md"
    assert agents_path.exists(), "缺少 code/AGENTS.md"
    skill_txt = skill_path.read_text(encoding="utf-8")
    assert "name: lawexamdata-platform" in skill_txt and "#1B365D" in skill_txt

    # 2. 視覺去 AI 感：禁止 st.balloons 與 linear-gradient
    styles_txt = (code_root / "ui" / "styles.py").read_text(encoding="utf-8")
    comp_txt = (code_root / "ui" / "components.py").read_text(encoding="utf-8")
    app_txt = _read_ui_bundle_text()
    cfg_txt = (code_root / ".streamlit" / "config.toml").read_text(encoding="utf-8")

    assert "linear-gradient" not in styles_txt, "ui/styles.py 不可含 linear-gradient"
    assert "linear-gradient" not in comp_txt, "ui/components.py 不可含 linear-gradient"
    assert "linear-gradient" not in app_txt, "app.py 不可含 linear-gradient"
    assert "st.balloons(" not in app_txt, "app.py 不可含 st.balloons()"
    assert "#1B365D" in styles_txt and "Noto Serif TC" in styles_txt
    assert "#FAF9F6" in cfg_txt and "#1B365D" in cfg_txt
    assert "occr.get('funeral_compensation', 0.0)" in app_txt



def test_72_p32_ai_native_diet_dedup_and_observability():
    """驗證 P32 app.py 交錯空行瘦身、全站零霓虹藍、單一真源委派與 8 核心模組零靜默 except Exception: pass。"""
    import ast
    import re

    code_root = Path(__file__).resolve().parent.parent
    app_txt = (code_root / "app.py").read_text(encoding="utf-8")
    app_lines = app_txt.splitlines()
    assert len(app_lines) < 11500, f"app.py 行數過長 ({len(app_lines)}L)，請維持交錯空行瘦身規範"

    # 1. 全站 UI 零霓虹藍殘留
    for rel in ("app.py", "ui/styles.py", "ui/components.py"):
        txt = (code_root / rel).read_text(encoding="utf-8")
        assert not re.search(r"#2563eb|#1d4ed8|#3b82f6", txt, re.I), f"{rel} 殘留霓虹藍 inline CSS"

    # 2. app.py:get_subject_topics_taxonomy 委派至 core_issues_taxonomy
    assert "from core_issues_taxonomy import get_subject_topics_taxonomy as _core_get_taxonomy" in app_txt

    # 3. 8 大核心模組零靜默 except Exception: pass
    hardened = [
        "app.py",
        "build_million_judgments_db.py",
        "ingest_user_notes_to_sft.py",
        "developer_file_manager.py",
        "authority_engine.py",
        "question_bank_engine.py",
        "six_codes_engine.py",
        "legal_query_engine.py",
    ]
    silent_hits = []
    for rel in hardened:
        tree = ast.parse((code_root / rel).read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ExceptHandler)
                and isinstance(node.type, ast.Name)
                and node.type.id == "Exception"
                and len(node.body) == 1
                and isinstance(node.body[0], ast.Pass)
            ):
                silent_hits.append(f"{rel}:{node.lineno}")
    assert not silent_hits, f"發現未記錄日誌的靜默 except Exception: pass: {silent_hits[:10]}"



def test_73_p33_harvey_editorial_workspace_ui():
    """驗證 P33 Harvey AI x Perplexity x Lawsnote AI x Linear 法學工作台 UI 設計系統。"""
    code_root = Path(__file__).resolve().parent.parent
    styles_txt = (code_root / "ui" / "styles.py").read_text(encoding="utf-8")
    comp_txt = (code_root / "ui" / "components.py").read_text(encoding="utf-8")
    app_txt = _read_ui_bundle_text()

    # 1. Design system tokens & Streamlit chrome cleanup
    for token in ("#0F0E0D", "stDecoration", "JetBrains Mono", "law-masthead", "stChatMessage", "blockquote"):
        assert token in styles_txt, f"ui/styles.py 缺少 P33 設計規範項目: {token}"

    # 2. Homepage Harvey dark-ink masthead + 4-card quick workflow launcher
    assert 'class="law-masthead"' in app_txt, "app.py 缺少 Harvey 深墨色 Masthead"
    for qkey in ("btn_home_quick_search", "btn_home_quick_six", "btn_home_quick_qa", "btn_home_quick_eval"):
        assert qkey in app_txt, f"app.py 缺少首頁快速工作流入口: {qkey}"

    # 3. Emoji-free archival timer widgets in ui/components.py
    for banned in ("📅 司律備考倒數", "🍅 專注衝刺", "☕ 護眼休息", "⏱️ <strong>全真限時配速器</strong>"):
        assert banned not in comp_txt, f"ui/components.py 仍殘留非專業介面 emoji: {banned}"



def test_74_p34_project_reorg_docs_and_skills():
    """驗證 P34 專案整併後之完整 AI-First 文件架構與模組化 Skill 檔案均存在且結構有效。"""
    code_root = Path(__file__).resolve().parent.parent
    required_docs = [
        "README.md",
        "AGENTS.md",
        "ARCHITECTURE.md",
        "DESIGN.md",
        "RUNBOOK.md",
        "SKILL.md",
        "skills/ui-design-system.md",
        "skills/legal-grounding-qa.md",
        "skills/sqlite-etl-ops.md",
    ]
    for rel in required_docs:
        fp = code_root / rel
        assert fp.exists(), f"缺少 P34 必要文件或技能檔: {rel}"
        txt = fp.read_text(encoding="utf-8")
        assert len(txt.strip()) >= 200, f"文件內容過短: {rel}"

    skill_txt = (code_root / "SKILL.md").read_text(encoding="utf-8")
    assert "verify_compile.py" not in skill_txt, "SKILL.md 不應再引用不存在的 verify_compile.py"
    assert "skills/ui-design-system.md" in skill_txt
    assert "Automated Gates" in skill_txt



def test_75_p35_zero_dup_keys_and_observability():
    """驗證 P35 全站 UI 零重複靜態 widget key、零 Tailwind 霓虹殘留、20 核心執行期模組零靜默吞錯。"""
    import ast
    import re

    code_root = Path(__file__).resolve().parent.parent

    # 1. Zero duplicate static Streamlit widget key="..." within each UI file
    ui_targets = [code_root / "app.py"] + sorted((code_root / "ui").glob("*.py")) + sorted((code_root / "views").glob("*.py"))
    dup_hits = []
    for fp in ui_targets:
        rel = str(fp.relative_to(code_root)).replace("\\", "/")
        txt = fp.read_text(encoding="utf-8")
        tree = ast.parse(txt, filename=rel)
        seen = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "key" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        seen.setdefault(kw.value.value, []).append(node.lineno)
        for k, lns in seen.items():
            if len(lns) > 1:
                dup_hits.append(f"{rel}:{k}@{lns}")
    assert not dup_hits, f"發現重複靜態 Streamlit widget key: {dup_hits[:10]}"

    # 2. Zero Tailwind neon-green/blue leftovers in UI
    for rel in ("app.py", "ui/styles.py", "ui/components.py"):
        txt = (code_root / rel).read_text(encoding="utf-8")
        assert not re.search(r"#10b981|#2563eb|#1d4ed8|#3b82f6", txt, re.I), f"{rel} 殘留 Tailwind 霓虹色碼"

    # 3. 20 core runtime modules: zero silent except Exception: pass
    hardened_20 = [
        "app.py",
        "build_million_judgments_db.py",
        "ingest_user_notes_to_sft.py",
        "developer_file_manager.py",
        "authority_engine.py",
        "question_bank_engine.py",
        "six_codes_engine.py",
        "legal_query_engine.py",
        "unified_legal_corpus.py",
        "case_citation_verifier.py",
        "distill_samsung_notes.py",
        "textbook_generator.py",
        "legal_summarizer_engine.py",
        "legal_cross_reference_engine.py",
        "views/bookmarks_helper.py",
        "legal_qa_engine.py",
        "mcq_bank_manager.py",
        "doc_parser.py",
        "admin_rulings_engine.py",
        "document_exporter.py",
    ]
    silent_hits = []
    for rel in hardened_20:
        tree = ast.parse((code_root / rel).read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ExceptHandler)
                and isinstance(node.type, ast.Name)
                and node.type.id == "Exception"
                and len(node.body) == 1
                and isinstance(node.body[0], ast.Pass)
            ):
                silent_hits.append(f"{rel}:{node.lineno}")
    assert not silent_hits, f"20 核心模組發現靜默 except Exception: pass: {silent_hits[:10]}"



def test_76_p36_pocket_code_issue_search_and_eval_upgrade():
    """驗證 P36 小六法收合介面、法條體系網格跳轉、爭點體系速查與進階閱卷診斷升級。"""
    import views.issue_search_panel as isp
    from views.six_codes_study_tools import extract_statute_system_links, render_statute_system_network_panel

    code_root = Path(__file__).resolve().parent.parent
    assert callable(isp.render_issue_search_panel)
    assert callable(render_statute_system_network_panel)

    # 1. Statute system network extraction works for cross-law, same-law, and adjacent articles
    links = extract_statute_system_links(
        "民法",
        "184",
        "因故意或過失，不法侵害他人之權利者，負損害賠償責任。依第195條及消費者保護法第7條規定準用之。",
        precedents=[{"summary": "參照民法第188條、民事訴訟法第277條舉證責任分配"}],
    )
    assert ("民法", "195") in links["explicit"] and ("消費者保護法", "7") in links["explicit"]
    assert ("民法", "183") in links["neighbors"] and ("民法", "185") in links["neighbors"]
    assert ("民法", "188") in links["co_cited"]

    # 2. Pocket Six Codes CSS & evaluator structured rubric schema
    styles_txt = (code_root / "ui" / "styles.py").read_text(encoding="utf-8")
    assert "details[open]" in styles_txt and ".pocket-code-card" in styles_txt
    eval_txt = (code_root / "evaluator.py").read_text(encoding="utf-8")
    assert "issue_rubric_table" in eval_txt and "upgrade_sentences" in eval_txt

    # 3. app.py / views wiring & README DEVELOPER_PASSWORD check
    app_txt = _read_ui_bundle_text()
    assert "render_statute_system_network_panel(" in app_txt
    assert "render_issue_search_panel(" in app_txt
    assert "tgl_six_pocket_expand_all" in app_txt
    readme_txt = (code_root / "README.md").read_text(encoding="utf-8")
    assert "DEVELOPER_PASSWORD" in readme_txt and "DEVELOPER_ACCESS_KEY" not in readme_txt




def test_77_p37_nextgen_fact_issue_engine_rlvr_and_api():
    """[P37] 四層混合爭點引擎、TW-BarIssueBench、裁判自動標註、RLVR 獎勵與 FastAPI IDE 契約檢核"""
    from benchmarks.tw_bar_issue_bench import run_benchmark, GOLD_BAR_CASES
    from fact_issue_engine import get_fact_issue_engine
    from legal_issue_labeller import extract_structured_judgment_labels
    from rlvr_issue_trainer import compute_rlvr_reward

    rep = run_benchmark(top_k=10)
    h = rep["hybrid"]
    assert h["issue_recall_at_5"] >= 95.0, f"Issue Recall@5 too low: {h['issue_recall_at_5']}"
    assert h["statute_recall"] >= 95.0, f"Statute Recall too low: {h['statute_recall']}"
    assert h["citation_groundedness"] >= 99.0, f"Groundedness too low: {h['citation_groundedness']}"
    assert h["p95_latency_ms"] < 250.0, f"P95 latency too high: {h['p95_latency_ms']}"

    eng = get_fact_issue_engine()
    muts = eng.mutate_case_facts(GOLD_BAR_CASES[0]["fact"])
    assert len(muts) >= 2, "Counterfactual mutator should generate >=2 variants"

    lbl = extract_structured_judgment_labels(
        "原審認定之事實：甲借名登記A屋於乙名下，乙擅自出售移轉給丙。\n"
        "兩造爭執事項：\n(1) 乙擅自處分借名不動產是否為有權處分？\n"
        "本院之判斷：依最高法院106年度第3次民事庭會議決議及民法第758條、民法第541條...",
        jid="TEST_JID",
    )
    assert lbl["is_silver_ready"] and lbl["disputed_issues"] and lbl["statutes"] and lbl["precedents"]

    r_good = compute_rlvr_reward(
        [{"issue_title": "借名登記", "statutes_used": ["民法第758條"], "evidence_quote": "借名登記在好友乙名下"}],
        GOLD_BAR_CASES[0],
    )
    r_bad = compute_rlvr_reward(
        [{"issue_title": "強制道歉", "statutes_used": ["民法第9999條"], "evidence_quote": "捏造"}],
        GOLD_BAR_CASES[0],
    )
    assert r_good["total_reward"] > 1.5 and r_bad["total_reward"] < 0.0

    for rel in ("api_server.py", "web/legal_fact_ide.html", "views/fact_xray_panel.py"):
        assert (CODE_DIR / rel).exists(), f"Missing P37 deliverable: {rel}"


def test_78_reference_judgments_and_modular_app():
    """驗證官方具參考價值裁判正規化、Exact Join Schema 與 app.py 瘦身 < 1,000 行結構。"""
    import crawler_reference_judgments as crj

    app_lines = (CODE_DIR / "app.py").read_text(encoding="utf-8").splitlines()
    assert len(app_lines) < 1000, f"app.py 必須瘦身至 < 1,000 行（目前 {len(app_lines)} 行）"
    for req_view in ("views/mode_home.py", "views/mode_six_codes.py", "views/mode_eval.py", "services/db_service.py", "services/app_core.py"):
        assert (CODE_DIR / req_view).exists(), f"Missing modular file: {req_view}"

    assert crj.normalize_case_key("最高法院 115 年度台上字第 879 號判決") == "最高法院:115:台上:879"
    assert crj.normalize_case_key("司法院釋字第791號") == "釋字::791"
    assert crj.roc_to_iso_date("民國 115 年 08 月 21 日") == "2026-08-21"
    stats = crj.extract_related_statutes("依公司法第一百五十八條之四與民法第184條規定")
    assert "公司法第158-4條" in stats and "民法第184條" in stats

    with tempfile.TemporaryDirectory() as td:
        tmp_db = Path(td) / "ref_test.db"
        conn = crj.open_issue_index_db(tmp_db)
        try:
            crj.init_reference_judgments_schema(conn)
            cnt = crj._upsert_ref_rows(
                conn,
                [
                    {
                        "case_no": "最高法院 115 年度台上字第 879 號判決",
                        "court": "最高法院",
                        "case_date": "民國 115 年 08 月 21 日",
                        "title": "請求侵權行為損害賠償",
                        "official_holding": "按故意以背於善良風俗之方法加損害於他人者，負損害賠償責任。",
                        "related_statutes": ["民法第184條"],
                        "source_name": "TEST_FINT",
                        "authority_tier": 90,
                    }
                ],
            )
            assert cnt == 1
            row = conn.execute("SELECT is_reference_worthy, authority_tier, case_date FROM reference_judgments LIMIT 1").fetchone()
            assert row["is_reference_worthy"] == 1 and row["authority_tier"] == 90 and row["case_date"] == "2026-08-21"
        finally:
            conn.close()


def test_79_judgment_issue_labels_three_reps_and_notes_fusion():
    """驗證權威層級計分順序、具參考價值／最早／最新三代表精選邏輯與雙向 FTS5。"""
    import crawler_reference_judgments as crj
    import legal_issue_labeller as lil

    assert lil._compute_authority_score("憲法法庭", "111年憲判字第2號") == 100.0
    assert lil._compute_authority_score("憲法法庭", "114年憲裁字第72號", text="本件不受理。") <= 35.0
    assert lil._compute_authority_score("最高法院民事大法庭") == 95.0
    assert lil._compute_authority_score("最高法院", is_ref_worthy=1) == 90.0
    assert lil._compute_authority_score("最高法院", is_ref_worthy=0) == 80.0
    assert lil._compute_authority_score("臺灣高等法院") == 60.0
    assert lil._compute_authority_score("臺灣臺北地方法院") == 40.0

    group = [
        {"norm_key": "K1", "case_id": "地院早期判例A", "case_date": "2010-01-05", "authority_score": 40, "is_reference_worthy": 0, "final_rank_score": 45.0},
        {"norm_key": "K2", "case_id": "最高法院具參考價值代表B", "case_date": "2022-05-10", "authority_score": 90, "is_reference_worthy": 1, "final_rank_score": 92.0},
        {"norm_key": "K3", "case_id": "最新實務見解C", "case_date": "2026-08-01", "authority_score": 80, "is_reference_worthy": 0, "final_rank_score": 78.0},
        {"norm_key": "K4", "case_id": "其餘保留判決D", "case_date": "2024-03-12", "authority_score": 60, "is_reference_worthy": 0, "final_rank_score": 61.0},
    ]
    picked = lil.pick_three_representatives_for_group(group)
    assert picked["reference_rep"]["norm_key"] == "K2"
    assert picked["earliest_rep"]["norm_key"] == "K1"
    assert picked["latest_rep"]["norm_key"] == "K3"
    assert len(picked["others"]) == 1 and picked["others"][0]["norm_key"] == "K4"

    with tempfile.TemporaryDirectory() as td:
        tmp_db = Path(td) / "idx_test.db"
        conn = crj.open_issue_index_db(tmp_db)
        try:
            crj.init_reference_judgments_schema(conn)
            lil.init_statute_issue_index_schema(conn)
            conn.execute(
                "INSERT INTO issues_catalog (issue_id, subject, title, statutes_json, note_excerpt, note_source, has_user_note, weight) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("iss_184", "民法", "純粹經濟損失侵權責任", '["民法第184條"]', "[筆記] 前段權利保護與後段故意悖俗之區分", "民總筆記.pdf", 1, 3.0),
            )
            conn.execute(
                "INSERT INTO statute_issues_map (law_name, article_no, canonical_statute, issue_id, relevance, has_user_note) VALUES (?, ?, ?, ?, ?, ?)",
                ("民法", "184", "民法第184條", "iss_184", 3.0, 1),
            )
            conn.execute(
                "INSERT INTO issues_fts (issue_id, subject, title, statutes_text, note_excerpt, search_tokens) VALUES (?, ?, ?, ?, ?, ?)",
                ("iss_184", "民法", "純粹經濟損失侵權責任", "民法第184條", "前段權利保護", lil._extract_cjk_search_tokens("純粹經濟損失 侵權責任 民法184")),
            )
            conn.execute(
                """
                INSERT INTO judgment_issue_labels
                (jid, norm_key, case_id, court, case_date, law_name, article_no, canonical_statute, issue_id, authority_score, holding_score, is_substantive_holding, is_reference_worthy, final_rank_score, stance_cluster, holding_quote, subject, source_db)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("J1", "最高法院:115:台上:879", "最高法院 115 年度台上字第 879 號", "最高法院", "2026-08-21", "民法", "184", "民法第184條", "iss_184", 90.0, 90.0, 1, 1, 95.0, "肯定說", "故意背俗加害應負第184條第1項後段責任。", "民事法", "TEST"),
            )
            conn.execute(
                "INSERT INTO labeled_judgments_fts (norm_key, case_id, court, case_date, canonical_statute, issue_id, subject, stance_cluster, holding_quote, search_tokens) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("最高法院:115:台上:879", "最高法院 115 年度台上字第 879 號", "最高法院", "2026-08-21", "民法第184條", "iss_184", "民事法", "肯定說", "故意背俗加害", lil._extract_cjk_search_tokens("純粹經濟損失 第184條 故意背俗")),
            )
            conn.commit()
        finally:
            conn.close()

        fused = lil.get_statute_fused_issues_and_reps("民法", "184", db_path=tmp_db)
        assert fused["canonical_statute"] == "民法第184條" and len(fused["issues"]) == 1
        assert fused["issues"][0]["has_user_note"] == 1
        assert fused["issues"][0]["stance_groups"][0]["reference_rep"]["case_id"] == "最高法院 115 年度台上字第 879 號"

        fts_res = lil.search_fused_issues_and_judgments("純粹經濟", db_path=tmp_db, only_with_notes=True, only_reference_worthy=True)
        assert len(fts_res["issues"]) == 1 and len(fts_res["judgments"]) == 1

    # Negative regression gates (Part A): domain isolation, strict statute key, article mismatch, PDF noise, substantive holding
    assert not lil._is_valid_canon_statute("主要審查系爭法律或命令規範是否逾越憲法第23條")
    assert not lil._is_valid_canon_statute("綜合爭點")
    assert lil._is_valid_canon_statute("民法第184條") and lil._is_valid_canon_statute("刑法第185-3條")
    assert not lil._is_domain_compatible("criminal", "民法第71條", {"subject": "民事訴訟法", "title": "當事人適格"})
    assert not lil._is_domain_compatible("admin", "民事訴訟法第79條", {"subject": "民事訴訟法", "title": "訴訟費用"})
    assert not lil._is_domain_compatible("constitutional", "民法第71條", {"subject": "民事訴訟法", "title": "當事人適格"})
    assert lil._has_article_mismatch("刑法第4條", "【中華民國刑法 第 42 條・構成要件解釋】")
    assert lil._has_article_mismatch("民法第7條", "僱用人侵權責任")
    assert lil._has_article_mismatch("民法第3條", "無法律上原因")
    assert not lil._has_article_mismatch("刑法第62條", "【中華民國刑法 第 62 條・構成要件解釋】")
    cleaned_pdf = lil._clean_pdf_noise_lines("第 一 章 通則\n列印時間：114/05/01\n頁次：1/10\n民法第184條構成要件為故意過失侵害權利。")
    assert "列印時間" not in cleaned_pdf and "頁次" not in cleaned_pdf and "民法第184條" in cleaned_pdf
    assert not lil._is_substantive_legal_holding("最高法院108年度台上字第1343號", "原判決關於命上訴人再給付新臺幣八十四萬元本息部分廢棄，發回臺灣高等法院。", "")
    assert not lil._is_substantive_legal_holding("憲法法庭112年憲裁字第122號裁定", "本件不受理。", "")
    assert not lil._is_substantive_legal_holding("臺灣橋頭地方法院107年度訴字第148號判決", "被告應給付原告新臺幣參拾萬貳仟伍佰參拾元，及自民國106年起計算之利息。", "")
    assert lil._is_substantive_legal_holding("最高法院113年度台抗字第842號裁定", "按所謂類推適用，係就法律未規定之事項，比附援引與其性質相類似事項之規定。", "", is_official_ref=True)
    assert "navigate_to(\n                            MODE_EVAL" in (CODE_DIR / "views" / "mode_six_codes.py").read_text(encoding="utf-8")


def test_80_legal_kg_and_tw_bar_issue_bench_100():
    """驗證雙向法學知識圖譜與 100 題 TW-BarIssueBench（Recall@10>=95%、Groundedness>=99.9%、P95<100ms）。"""
    import legal_kg_builder as kgb
    from benchmarks.tw_bar_issue_bench import GOLD_BAR_CASES, run_benchmark

    assert len(GOLD_BAR_CASES) == 100, f"Expected 100 gold benchmark cases, got {len(GOLD_BAR_CASES)}"
    rep = run_benchmark(top_k=10)
    hyb = rep["hybrid"]
    assert hyb["cases_count"] == 100
    assert hyb["issue_recall_at_k"] >= 95.0, f"Issue Recall@10 {hyb['issue_recall_at_k']}% < 95%"
    assert hyb["statute_recall"] >= 95.0, f"Statute Recall {hyb['statute_recall']}% < 95%"
    assert hyb["citation_groundedness"] >= 99.9, f"Groundedness {hyb['citation_groundedness']}% < 99.9%"
    assert hyb["p95_latency_ms"] < 100.0, f"P95 latency {hyb['p95_latency_ms']} ms >= 100 ms"

    with tempfile.TemporaryDirectory() as td:
        tmp_kg = Path(td) / "kg_test.db"
        conn = kgb._open_kg_db(tmp_kg)
        try:
            kgb.init_legal_kg_schema(conn)
            conn.execute(
                "INSERT INTO kg_edges (src, dst, relation, weight, evidence_count, sample_source) VALUES (?, ?, ?, ?, ?, ?)",
                ("民法第227條", "民法第226條", "MUTATIS_MUTANDIS", 3.0, 1, "test"),
            )
            conn.commit()
        finally:
            conn.close()
        nbs = kgb.get_kg_neighbors("民法第227條", kg_db_path=tmp_kg)
        assert nbs and nbs[0]["dst"] == "民法第226條"


def test_81_mcp_server_and_three_pane_ide_contracts():
    """驗證標準 7 工具 MCP Server JSON-RPC 協定契約與三欄式 Legal Fact IDE API。"""
    import lawexam_mcp_server as mcp_srv
    import api_server

    init_resp = mcp_srv.dispatch_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp["result"]["protocolVersion"] == mcp_srv.MCP_PROTOCOL_VERSION

    lst_resp = mcp_srv.dispatch_mcp_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    tool_names = {t["name"] for t in lst_resp["result"]["tools"]}
    expected_tools = {
        "search_judgments",
        "get_judgment_fulltext",
        "verify_citation",
        "get_issues_for_statute",
        "search_labeled_issues",
        "extract_case_issues",
        "mutate_case_facts",
    }
    assert expected_tools.issubset(tool_names), f"MCP tools missing core 7: {expected_tools - tool_names}"
    assert len(tool_names) >= 12, f"Expected >= 12 MCP tools (P47), got {len(tool_names)}"

    call_ext = mcp_srv.dispatch_mcp_request({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "extract_case_issues", "arguments": {"facts_text": "甲將A地借名登記於乙名下，乙擅自出售於丙。"}},
    })
    assert call_ext["result"]["isError"] is False
    assert "issues" in call_ext["result"]["structuredContent"]

    call_ver = mcp_srv.dispatch_mcp_request({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {"name": "verify_citation", "arguments": {"text": "依民法第184條與民法第99999條規定"}},
    })
    vc_sc = call_ver["result"]["structuredContent"]
    assert any(v["statute"] == "民法第184條" for v in vc_sc["verified_statutes"])
    assert "民法第99999條" in vc_sc["missing_statutes"]

    ide_res = api_server.handle_api_analyze({"facts_text": "甲酒駕撞傷行人乙致重傷"})
    assert "issues" in ide_res and "statute_bundles" in ide_res
    html_txt = (CODE_DIR / "web" / "legal_fact_ide.html").read_text(encoding="utf-8")
    for pane_id in ("leftPane", "middlePane", "rightPane"):
        assert pane_id in html_txt


def test_82_sm2_evaluator_loop_and_rlvr_rewards():
    """驗證改考卷漏寫爭點 SM-2 遺忘曲線閉環與 RLVR 五維確定性獎勵邊界。"""
    import evaluator
    from fact_issue_engine import get_due_weak_issues
    from rlvr_issue_trainer import compute_rlvr_reward

    with tempfile.TemporaryDirectory() as td:
        sm2_db = Path(td) / "sm2_test.db"
        res_sync = evaluator.sync_evaluation_to_sm2(
            {"identified_issues": ["侵權行為因果關係"], "missed_issues": ["借名登記無權處分"]},
            subject="民法",
            mastery_db_path=sm2_db,
        )
        assert res_sync["recorded_missed"] == 1 and res_sync["recorded_identified"] == 1
        due = get_due_weak_issues(sm2_db, limit=10)
        assert due and due[0]["title"] == "借名登記無權處分" and due[0]["misses"] == 1

    gold = {
        "expected_issues": ["借名登記", "無權處分"],
        "expected_statutes": ["民法第118條", "民法第758條"],
    }
    perfect_pred = [
        {"issue_title": "借名登記", "statutes_used": ["民法第118條", "民法第758條"], "evidence_quote": "借名登記"},
        {"issue_title": "無權處分", "statutes_used": ["民法第118條"], "evidence_quote": "借名登記"},
    ]
    bad_pred = [{"issue_title": "無關爭點", "statutes_used": ["民法第999條", "釋字第9999號"], "evidence_quote": "捏造"}]
    r_good = compute_rlvr_reward(perfect_pred, gold, valid_statutes_whitelist={"民法第118條", "民法第758條"})
    r_bad = compute_rlvr_reward(bad_pred, gold, valid_statutes_whitelist={"民法第118條", "民法第758條"})
    assert r_good["total_reward"] > r_bad["total_reward"]
    assert r_bad["total_reward"] < 0.0


def test_83_strict_benchmark_v3_blind_and_ndcg_bounds() -> None:
    from benchmarks.tw_bar_issue_bench import (
        BLIND_PLAIN_CASES,
        _compute_mrr_ndcg5,
        _is_statute_strictly_grounded,
        _match_statute,
    )
    assert len(BLIND_PLAIN_CASES) >= 30
    assert _is_statute_strictly_grounded("隨便編造法第9999條") is False
    assert _is_statute_strictly_grounded("民法第184條") is True
    # 粗粒度條號不得免費命中特定項/段
    assert _match_statute("民法第184條第1項前段", ["民法第184條"]) is False
    assert _match_statute("民法第184條第1項前段", ["民法第184條第1項前段"]) is True
    # NDCG@5 去重後必落在 [0, 1]
    mrr, ndcg = _compute_mrr_ndcg5(
        ["借名登記"],
        [{"title": "借名登記 A"}, {"title": "借名登記 B"}, {"title": "借名登記 C"}],
    )
    assert 0.0 <= ndcg <= 1.0 and mrr == 1.0


def test_84_rlvr_train_eval_zero_leakage() -> None:
    import json
    from pathlib import Path
    from benchmarks.tw_bar_issue_bench import GOLD_BAR_CASES
    from rlvr_issue_trainer import _extract_de_leaked_fact

    cleaned = _extract_de_leaked_fact("借名登記", "事實及理由：甲與乙約定借名登記。最高法院110年度台上字第999號判決。上訴駁回。", "要旨")
    assert "999號" not in cleaned and "上訴駁回" not in cleaned
    gold_ids = {str(c.get("id") or "") for c in GOLD_BAR_CASES}
    data_root = Path(__file__).resolve().parent.parent.parent / "data"
    train_p = data_root / "grpo_train_dataset.jsonl"
    eval_p = data_root / "grpo_eval_gold.jsonl"
    if train_p.exists() and eval_p.exists():
        train_ids = set()
        for ln in train_p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                train_ids.add(str(json.loads(ln).get("id") or ""))
        assert len(train_ids) >= 500
        assert not (train_ids & gold_ids), f"GRPO leakage: {train_ids & gold_ids}"
        eval_rows = [ln for ln in eval_p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(eval_rows) == len(GOLD_BAR_CASES)


def test_85_mcp_pure_jsonrpc_stdout_and_cross_env_doc() -> None:
    import json, subprocess, sys
    from pathlib import Path

    cfg_p = Path(__file__).resolve().parent.parent / "mcp_config_examples.json"
    cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
    assert "_cross_env_guide" in cfg and "lawexamdata" in cfg["mcpServers"]
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    proc = subprocess.run(
        [sys.executable, "-B", "lawexam_mcp_server.py"],
        cwd=str(Path(__file__).resolve().parent.parent),
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert proc.returncode == 0
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(lines) == 2
    for ln in lines:
        obj = json.loads(ln)
        assert obj.get("jsonrpc") == "2.0"


def test_86_api_server_and_engine_concurrency_hardening() -> None:
    from pathlib import Path
    import api_server
    import fact_issue_engine

    assert api_server.MAX_POST_BYTES == 2 * 1024 * 1024
    assert hasattr(api_server, "_BENCHMARK_CACHE_LOCK")
    src = Path(api_server.__file__).read_text(encoding="utf-8")
    assert "Connection" in src and "413" in src and "def do_GET" in src and "except Exception" in src
    assert hasattr(fact_issue_engine, "_ENGINE_LOCK")


def test_87_jurisprudence_evolution_timeline_and_warnings() -> None:
    from jurisprudence_evolution import WARNING_BADGE_TEXT, build_evolution_timeline

    sample = [
        {"case_no": "99年台上字第100號", "case_date": "2010-03-01", "authority_score": 80, "holding_quote": "採否定說，原則不得請求。", "stance_cluster": "否定說"},
        {"case_no": "108年度台上大字第1636號", "case_date": "2020-07-01", "authority_score": 95, "is_reference_worthy": True, "holding_quote": "大法庭裁定統一見解認應肯定。", "stance_cluster": "肯定說"},
        {"case_no": "113年度台上字第500號", "case_date": "2024-05-10", "authority_score": 85, "is_reference_worthy": True, "holding_quote": "依大法庭見解予以肯認。", "stance_cluster": "肯定說"},
    ]
    evo = build_evolution_timeline(sample, issue_title="測試爭點", law_name="民法", article_no="184")
    assert evo["total_cases"] == 3
    assert evo["origin"]["case_no"] == "99年台上字第100號"
    assert evo["latest"]["case_no"] == "113年度台上字第500號"
    assert len(evo["unification_nodes"]) == 1
    assert evo["has_outdated_risk"] is True
    assert evo["warning_badge"] == WARNING_BADGE_TEXT


def test_88_claim_basis_review_tree_all_domains() -> None:
    from fact_issue_engine import get_fact_issue_engine

    eng = get_fact_issue_engine()
    civ = eng.analyze_case("甲出資買A屋借名登記於乙名下，乙擅自出售移轉予惡意丙。", top_k=6)
    assert civ["claim_tree"]["domain"] == "民法" and len(civ["claim_tree"]["tiers"]) == 6
    assert "契約" in civ["claim_tree"]["mode_ans_outline"] and len(civ["claim_tree"]["mode_gen_prompt"]) > 20
    crim = eng.analyze_case("甲互毆中持鐵棍正當防衛反擊乙致重傷，警方無搜索票闖入搜查。", top_k=6)
    assert crim["claim_tree"]["domain"] == "刑法" and len(crim["claim_tree"]["tiers"]) == 4
    adm = eng.analyze_case("主管機關未給予陳述意見即撤銷補助並處罰鍰，甲提起訴願及國家賠償。", top_k=6)
    assert adm["claim_tree"]["domain"] == "行政法" and len(adm["claim_tree"]["tiers"]) == 3


def test_89_four_layer_legal_kg_and_blind_spot_radar() -> None:
    from pathlib import Path
    from legal_kg_builder import get_blind_spot_radar, get_legal_kg_db_path

    kg_p = get_legal_kg_db_path()
    assert kg_p.exists()
    for ext in ("-wal", "-shm", "-journal"):
        assert not Path(str(kg_p) + ext).exists(), f"Unexpected sidecar: {kg_p}{ext}"
    radar = get_blind_spot_radar(limit=10)
    assert len(radar) >= 5
    assert all(not str(r["node_id"]).endswith("第0條") for r in radar), f"Found invalid 第0條 in radar: {radar[:3]}"
    assert all(r["blind_spot_score"] > 0 for r in radar)


def test_90_app_context_decoupling_and_shared_views_split() -> None:
    import re
    from pathlib import Path
    import services.app_context as ac
    import views.shared_views as sv

    code_root = Path(__file__).resolve().parent.parent
    app_src = (code_root / "app.py").read_text(encoding="utf-8")
    assert "_ctx = dict(globals())" not in app_src
    assert "_build_app_context" in app_src

    used_keys = set()
    for p in (code_root / "views").glob("mode_*.py"):
        for m in re.finditer(r'ctx\.get\("([^"]+)"', p.read_text(encoding="utf-8")):
            used_keys.add(m.group(1))
    missing = used_keys - set(ac.APP_CONTEXT_REQUIRED_KEYS)
    assert not missing, f"Missing keys in APP_CONTEXT_REQUIRED_KEYS: {sorted(missing)}"

    sv_lines = (code_root / "views" / "shared_views.py").read_text(encoding="utf-8").splitlines()
    assert len(sv_lines) < 60
    assert callable(sv.render_textbook_learning_view) and callable(sv.render_judgements_ingest_view) and callable(sv.is_developer)


def test_91_e2e_audit_script_and_git_push_bat() -> None:
    import ast
    from pathlib import Path

    code_root = Path(__file__).resolve().parent.parent
    e2e_p = code_root / "tests" / "e2e_streamlit_audit.py"
    assert e2e_p.exists()
    ast.parse(e2e_p.read_text(encoding="utf-8"))

    bat_txt = (code_root / "git_push.bat").read_text(encoding="utf-8")
    assert "git add -A" not in bat_txt and "git add ." not in bat_txt
    assert "origin main" in bat_txt


def test_92_p42_autonomous_bug_fixes_and_zero_wal_sidecars() -> None:
    from pathlib import Path
    import authority_engine as ae
    code_root = Path(__file__).resolve().parent.parent
    data_root = code_root.parent / "data"
    # 1. legal_fact_ide.html 修復 string n[0]->n[1] 與 iss.claim_order 欄位對齊
    html_txt = (code_root / "web" / "legal_fact_ide.html").read_text(encoding="utf-8")
    assert 'typeof n === "string"' in html_txt
    assert "iss.claim_order || iss.claims" in html_txt
    # 2. authority_engine mtime 快取失效簽章存在
    assert hasattr(ae, "_REF_KG_SIG")
    # 3. judicial_authority.db / statute_issue_index.db / legal_kg.db 皆無殘留 -wal / -shm / -journal
    for nm in ("judicial_authority.db", "statute_issue_index.db", "legal_kg.db"):
        p = data_root / nm
        if p.exists():
            for ext in ("-wal", "-shm", "-journal"):
                assert not Path(str(p) + ext).exists(), f"Unexpected sidecar: {p}{ext}"


def test_93_p42_law_name_repair_note_filter_and_stance_precision() -> None:
    from legal_issue_labeller import _is_noisy_note_title, _repair_truncated_law_name
    from jurisprudence_evolution import _classify_stance

    assert _repair_truncated_law_name("治及感染者權益保障條例第21條") == "人類免疫缺乏病毒傳染防治及感染者權益保障條例第21條"
    assert _is_noisy_note_title("• 【養子棄養生父案】 富豪甲沒有結婚生子") is True
    assert _is_noisy_note_title("己欲殺害仇人，開槍後始知對象實乃仇人之手足") is True
    assert _is_noisy_note_title("系爭規定反比例原則 (1) 系爭規定以偵查犯罪為目的") is True
    assert _is_noisy_note_title("借名登記出名人擅自處分效力") is False
    # 負向後顧：不得請求／不成立不得誤觸肯定說「得請求／成立」
    assert _classify_stance({"holding_quote": "本院採否定說，不得請求損害賠償。"}) == "否定說"
    assert _classify_stance({"holding_quote": "上開規定限制言論自由，應宣告違憲不成立。"}) == "否定說"
    assert _classify_stance({"holding_quote": "原則上肯定，惟仍應視個案具體情形衡平判斷。"}) == "折衷說"
    assert _classify_stance({"holding_quote": "認借名登記出名人之處分採有權處分說。"}) == "肯定說"


def test_94_p43_final_semantic_tail_guards() -> None:
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    lab_src = (root / "legal_issue_labeller.py").read_text(encoding="utf-8") + "\n" + (root / "engines" / "judgment_classifier.py").read_text(encoding="utf-8")
    assert "_sample_" in lab_src and "核實實務判決_" in lab_src
    assert "訴訟標的價額" in lab_src and "訴訟標的理論" in lab_src
    assert "強制道歉" in lab_src and "強制抽血" in lab_src


def test_95_p43_llm_gold_refiner_mock_e2e_and_resume() -> None:
    import json, sqlite3, tempfile
    from pathlib import Path
    from legal_issue_labeller import init_statute_issue_index_schema
    from llm_gold_refiner import ensure_llm_refiner_schema, refine_gold_judgments

    with tempfile.TemporaryDirectory() as td:
        dbp = Path(td) / "mock_idx.db"
        conn = sqlite3.connect(str(dbp), timeout=30.0)
        try:
            init_statute_issue_index_schema(conn)
            ensure_llm_refiner_schema(conn)
            conn.execute(
                "INSERT INTO judgment_issue_labels (jid, norm_key, case_id, court, case_date, law_name, article_no, canonical_statute, issue_id, authority_score, holding_score, is_substantive_holding, is_reference_worthy, citation_count, final_rank_score, stance_cluster, holding_quote, subject, source_db, llm_verified) "
                "VALUES ('j1','nk1','108年度台上大字第1636號','最高法院','2020-07-01','民法','184','民法第184條','iss1',95,90,1,1,5,98,'主流實務見解','民法第184條純粹經濟損失構成要件討論。','民法','auth',0)"
            )
            conn.commit()
        finally:
            conn.close()

        def mock_llm(_prompt: str) -> str:
            return json.dumps({
                "core_issue_name": "純粹經濟上損失保護界線",
                "stance": "否定說",
                "is_superseded": False,
                "superseded_reason": "",
                "plain_summary": "民法第184條第1項前段僅保護絕對權，純粹經濟上損失原則上不得依前段請求。",
                "keywords": ["純粹經濟損失", "絕對權"],
                "verified_statutes": ["民法第184條", "隨便幻覺法第9999條"],
            }, ensure_ascii=False)

        r1 = refine_gold_judgments(db_path=dbp, limit=10, llm_callable=mock_llm)
        assert r1["refined"] == 1 and r1["accepted_statutes_total"] == 1 and r1["rejected_statutes_total"] == 1
        r2 = refine_gold_judgments(db_path=dbp, limit=10, llm_callable=mock_llm)
        assert r2["refined"] == 0 and r2["resumed_from_checkpoint"] == 1


def test_96_p43_subclause_composite_engine_and_40_case_bench() -> None:
    from benchmarks.tw_bar_issue_bench import COMPOSITE_BLIND_CASES, run_benchmark
    from fact_issue_engine import get_fact_issue_engine

    assert len(COMPOSITE_BLIND_CASES) >= 36
    eng = get_fact_issue_engine()
    res = eng.analyze_case("張三出錢買透天厝掛在表弟名下，表弟私自把房子抵押給銀行借款。同時清潔工拖地沒放警示牌撞翻推車致人骨折。", top_k=10)
    assert len(res.get("sentence_evidence") or []) >= 2
    assert any(se.get("triggered_issues") for se in res["sentence_evidence"])

    rep = run_benchmark(top_k=10, include_blind=False, include_composite=True)
    cb = rep["composite_blind"]
    assert cb["hybrid_recall_at_k"] >= 90.0, f"Composite R@10 too low: {cb['hybrid_recall_at_k']}"
    assert cb["citation_groundedness"] == 100.0, f"Composite groundedness < 100%: {cb['citation_groundedness']}"


def test_97_p43_incremental_pipeline_idempotent_status() -> None:
    from incremental_pipeline import check_sidecars_and_mother_dbs, get_pipeline_status, run_incremental_pipeline

    st = get_pipeline_status()
    assert "needs_sync" in st and "llm_refine" in st
    dr = run_incremental_pipeline(dry_run=True)
    assert dr["status"] == "dry_run"
    chk = check_sidecars_and_mother_dbs()
    assert chk["sidecars_clean"] is True, f"Sidecars found: {chk['sidecars']}"


def test_98_p43_ui_ide_dev_manager_llm_and_clause_wiring() -> None:
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    assert "LLM精標" in (root / "views" / "mode_six_codes.py").read_text(encoding="utf-8")
    assert "incremental_pipeline" in (root / "views" / "mode_sft.py").read_text(encoding="utf-8")
    assert "llm_gold_refiner" in (root / "views" / "mode_sft.py").read_text(encoding="utf-8")
    assert "sentence_evidence" in (root / "views" / "fact_xray_panel.py").read_text(encoding="utf-8")
    ide = (root / "web" / "legal_fact_ide.html").read_text(encoding="utf-8")
    assert "sentence_evidence" in ide and "LLM精標" in ide


def test_99_p43_three_bar_exam_long_journeys_claim_trees() -> None:
    from fact_issue_engine import get_fact_issue_engine
    eng = get_fact_issue_engine()
    journeys = [
        ("民法", "出資買房掛在親友名下，對方未同意私自出售移轉給惡意第三人；另賣方交付之房屋係凶宅且嚴重漏水，拖了三年請求賠償。"),
        ("刑法", "男子互毆中持鐵棍防衛致人重傷，警員沒有法官簽的票強行搜查住處，並在偵訊時沒說可以不說話即製作筆錄。"),
        ("行政法", "環保單位對工廠排廢水同一行為連開兩張罰單，未給陳述意見即宣布停工；市府另撤銷已核發之急難補助要求退還。"),
    ]
    for exp_domain, fact in journeys:
        r = eng.analyze_case(fact, top_k=10)
        assert r["claim_tree"]["domain"] == exp_domain, f"Expected {exp_domain}, got {r['claim_tree']['domain']}"
        assert len(r["sentence_evidence"]) >= 2
        assert len(r["issues"]) >= 3


def test_100_p43_global_invariants_zero_samples_and_zero_sidecars() -> None:
    import sqlite3
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    assert len((root / "app.py").read_text(encoding="utf-8").splitlines()) < 1000
    data_root = root.parent / "data"
    for nm in ("judicial_authority.db", "statute_issue_index.db", "legal_kg.db"):
        p = data_root / nm
        if p.exists():
            for ext in ("-wal", "-shm", "-journal"):
                assert not Path(str(p) + ext).exists(), f"Sidecar residue: {p}{ext}"
    idx_p = data_root / "statute_issue_index.db"
    if idx_p.exists():
        conn = sqlite3.connect(f"{idx_p.resolve().as_uri()}?mode=ro", uri=True, timeout=30.0)
        try:
            # 僅檢查索引表前幾筆結構完整性（避免全表掃描 DriveFS 超時）
            cnt_s = conn.execute("SELECT COUNT(*) FROM judgment_issue_labels INDEXED BY idx_jil_stat_rank WHERE canonical_statute = '保險法第64條' AND case_id LIKE '%_sample_%'").fetchone()[0]
            assert cnt_s == 0, f"Found {cnt_s} leftover sample rows in 保險法第64條"
        finally:
            conn.close()


def test_101_v5_engines_package_and_thin_facades() -> None:
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    eng_dir = root / "engines"
    for mod in (
        "__init__.py",
        "storage_manager.py",
        "statute_registry.py",
        "taxonomy_registry.py",
        "fact_kb.py",
        "fact_reasoner.py",
        "evolution_engine.py",
        "llm_refiner.py",
        "pipeline.py",
        "judgment_classifier.py",
        "query_service.py",
    ):
        assert (eng_dir / mod).exists(), f"Missing engines/{mod}"
    # Strangler-Fig 薄相容層瘦身驗證
    assert len((root / "legal_issue_labeller.py").read_text(encoding="utf-8").splitlines()) < 260
    assert len((root / "fact_issue_engine.py").read_text(encoding="utf-8").splitlines()) < 100
    assert len((root / "jurisprudence_evolution.py").read_text(encoding="utf-8").splitlines()) < 80
    assert len((root / "llm_gold_refiner.py").read_text(encoding="utf-8").splitlines()) < 100
    assert len((root / "incremental_pipeline.py").read_text(encoding="utf-8").splitlines()) < 100


def test_102_v5_statute_registry_write_time_grounding() -> None:
    from engines.statute_registry import get_statute_registry
    reg = get_statute_registry()
    st = reg.get_stats()
    assert st["law_count"] >= 1000 and st["article_count"] >= 40000
    # 必須阻斷案號誤抽、第0條與不存在條號
    assert not reg.is_valid_canonical_statute("毒品危害防制條例第1769條")
    assert not reg.is_valid_canonical_statute("民法第0條")
    assert not reg.is_valid_canonical_statute("民法第9999條")
    # 必須接受 2 字核心法典與枝條
    assert reg.is_valid_canonical_statute("民法第184條")
    assert reg.is_valid_canonical_statute("刑法第23條")
    assert reg.is_valid_canonical_statute("憲法第23條")
    assert reg.is_valid_canonical_statute("刑事訴訟法第158-4條")
    # 案號上下文遮罩驗證
    extracted = reg.extract_grounded_statutes("違反毒品危害防制條例第4條，經臺灣高等法院99年度上訴字第1769號刑事判決")
    assert extracted == ["毒品危害防制條例第4條"], f"Unexpected extracted: {extracted}"
    assert reg.resolve_and_validate_canonical("治及感染者權益保障條例第21條") == "人類免疫缺乏病毒傳染防治及感染者權益保障條例第21條"


def test_103_v5_physical_separation_canonical_vs_notes() -> None:
    from pathlib import Path
    from engines.storage_manager import open_sqlite_ro
    from engines.taxonomy_registry import is_clean_canonical_title
    assert not is_clean_canonical_title("甲、乙原為男女朋友，後來分手")
    assert not is_clean_canonical_title("地上權乃是以__________為")
    assert not is_clean_canonical_title("小試身手 甲深夜酒駕")
    assert not is_clean_canonical_title("【民法 第 1 條・構成要件解釋】")
    assert is_clean_canonical_title("借名登記")
    assert is_clean_canonical_title("【正當法律程序】憲法第8條人身自由保障")

    idx_p = Path(__file__).resolve().parent.parent.parent / "data" / "statute_issue_index.db"
    if idx_p.exists():
        conn = open_sqlite_ro(idx_p, timeout=30.0)
        try:
            tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            for req_t in ("canonical_issues", "user_note_chunks", "note_issue_links", "issues_catalog"):
                assert req_t in tbls, f"Missing v5 table: {req_t}"
            assert conn.execute("SELECT COUNT(*) FROM canonical_issues").fetchone()[0] >= 100
            assert conn.execute("SELECT COUNT(*) FROM issues_catalog WHERE issue_id LIKE 'note::%'").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM issues_catalog WHERE title LIKE '%・構成要件解釋%'").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM judgment_issue_labels WHERE canonical_statute LIKE '%第1769條' OR canonical_statute LIKE '%第0條'").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM reference_judgments").fetchone()[0] >= 3000
        finally:
            conn.close()


def test_104_v5_sparse_fact_reasoner_latency_under_50ms() -> None:
    from engines.fact_reasoner import get_fact_issue_engine
    eng = get_fact_issue_engine()
    samples = [
        "甲出資購買A屋借名登記於乙，乙擅自出售給惡意丙；同時警員未持搜索票破門搜出毒品。",
        "老王買到漏水凶宅想退屋，賣方同時將僅存透天厝無償過戶給太太脫產。",
        "環保局同一天對工廠排酸水連開兩張罰單且沒給陳述意見直接停工，市府並撤銷急難補助。",
    ]
    eng.analyze_case(samples[0], top_k=10)
    lats = [eng.analyze_case(s, top_k=10)["latency_ms"] for s in samples * 3]
    p95 = sorted(lats)[int(len(lats) * 0.95) - 1]
    assert p95 < 50.0, f"Expected P95 < 50ms, got {p95:.2f}ms ({lats})"


def test_105_v5_query_service_typed_contract() -> None:
    from engines.query_service import (
        analyze_case_bundle,
        get_statute_detail_bundle,
        search_issues_and_judgments_bundle,
    )
    sd = get_statute_detail_bundle("民法", "184", max_issues=4, per_issue_limit=30)
    for k in ("law_name", "article_no", "canonical_statute", "issues", "user_notes", "is_valid_statute", "evolution_timeline"):
        assert k in sd, f"StatuteDetailBundle missing {k}"
    assert sd["is_valid_statute"] is True
    ab = analyze_case_bundle("老王借名登記房產於好友，好友偷賣給第三人。", top_k=5)
    for k in ("latency_ms", "issues", "statutes", "citation_groundedness", "claim_tree", "sentence_evidence"):
        assert k in ab, f"CaseAnalysisBundle missing {k}"
    sb = search_issues_and_judgments_bundle("不當得利", limit=5)
    assert "issues" in sb and "judgments" in sb


def test_106_v5_kg_zero_invalid_statutes_and_grpo_deleaked() -> None:
    import json
    from pathlib import Path
    from engines.storage_manager import open_sqlite_ro
    data_root = Path(__file__).resolve().parent.parent.parent / "data"
    kg_p = data_root / "legal_kg.db"
    if kg_p.exists():
        conn = open_sqlite_ro(kg_p, timeout=30.0)
        try:
            bad = conn.execute("SELECT COUNT(*) FROM kg_nodes WHERE node_type='statute' AND (label LIKE '%第0條' OR label LIKE '%第1769條')").fetchone()[0]
            assert bad == 0, f"Found {bad} invalid statute nodes in legal_kg.db"
        finally:
            conn.close()
    grpo_tr = data_root / "grpo_train_dataset.jsonl"
    grpo_ev = data_root / "grpo_eval_gold.jsonl"
    if grpo_tr.exists() and grpo_ev.exists():
        tr_facts = {json.loads(ln).get("fact", "") for ln in grpo_tr.read_text(encoding="utf-8").splitlines() if ln.strip()}
        ev_facts = {json.loads(ln).get("fact", "") for ln in grpo_ev.read_text(encoding="utf-8").splitlines() if ln.strip()}
        assert len(tr_facts & ev_facts) == 0, "Train/Gold overlap detected!"


def test_107_v5_precedent_authority_score_fix() -> None:
    from engines.judgment_classifier import compute_authority_score
    assert compute_authority_score("", "62年台上字第2號") >= 80.0
    assert compute_authority_score("", "48年台上字第661號") >= 80.0
    assert compute_authority_score("", "71年台抗字第8號") >= 80.0
    assert compute_authority_score("憲法法庭", "111年憲判字第2號") == 100.0
    assert compute_authority_score("最高法院", "108年度台上大字第4349號") == 95.0


def test_108_v5_storage_manager_temp_staging_and_zero_sidecars() -> None:
    from pathlib import Path
    from engines.storage_manager import find_sidecars, open_sqlite_ro, temp_staged_sqlite_build
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        tp = Path(td) / "test_v5.db"
        with temp_staged_sqlite_build(tp, vacuum=True) as (_sp, conn):
            conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, val TEXT)")
            conn.execute("INSERT INTO t (val) VALUES ('ok')")
        assert tp.exists()
        assert find_sidecars([tp]) == []
        ro = open_sqlite_ro(tp)
        try:
            assert ro.execute("SELECT val FROM t").fetchone()[0] == "ok"
        finally:
            ro.close()
    data_root = Path(__file__).resolve().parent.parent.parent / "data"
    assert find_sidecars([
        data_root / "judicial_authority.db",
        data_root / "statute_issue_index.db",
        data_root / "legal_kg.db",
    ]) == []


def test_109_v51_1m_mother_db_coverage_and_substantive_split() -> None:
    from pathlib import Path
    from engines.storage_manager import open_sqlite_ro
    idx_p = Path(__file__).resolve().parent.parent.parent / "data" / "statute_issue_index.db"
    if not idx_p.exists():
        return
    conn = open_sqlite_ro(idx_p, timeout=30.0, use_ssd_mirror=True)
    try:
        cnt_1m = conn.execute("SELECT COUNT(*) FROM judgment_issue_labels WHERE source_db IN ('judicial_1m_index', '1m_index')").fetchone()[0]
        assert cnt_1m >= 5000, f"Expected real 1M mother DB coverage >= 5000, got {cnt_1m}"
        sub_cnt = conn.execute("SELECT COUNT(*) FROM judgment_issue_labels WHERE is_substantive_holding = 1").fetchone()[0]
        nonsub_cnt = conn.execute("SELECT COUNT(*) FROM judgment_issue_labels WHERE is_substantive_holding = 0").fetchone()[0]
        assert sub_cnt >= 1000 and nonsub_cnt >= 1000, f"Expected real substantive split, got ✅={sub_cnt}, ⚪={nonsub_cnt}"
        dist_cnt = conn.execute("SELECT COUNT(*) FROM judgment_issue_labels WHERE authority_score = 40.0").fetchone()[0]
        high_cnt = conn.execute("SELECT COUNT(*) FROM judgment_issue_labels WHERE authority_score = 60.0").fetchone()[0]
        assert dist_cnt >= 1000 and high_cnt >= 1000, f"Expected High/District coverage, got 60={high_cnt}, 40={dist_cnt}"
        cp = conn.execute("SELECT processed_judgments, written_labels, status FROM label_sync_checkpoints WHERE source_key IN ('1m_index_v5_1', '1m_index_p46') ORDER BY updated_at DESC LIMIT 1").fetchone()
        assert cp and int(cp[0]) >= 500000 and cp[2] == "done", f"Unexpected 1M checkpoint: {cp}"
    finally:
        conn.close()


def test_110_v51_zero_boilerplate_and_classic_precedent_scores() -> None:
    from pathlib import Path
    from engines.judgment_classifier import strip_boilerplate_summary
    from engines.storage_manager import open_sqlite_ro
    cleaned = strip_boilerplate_summary("【案件爭執主題】：請求撤銷股東會決議等。涉及主管機關法定構成要件、權利義務歸屬與法條涵攝折衝。 原判決廢棄。")
    assert "案件爭執主題" not in cleaned and "涵攝折衝" not in cleaned and "原判決廢棄" in cleaned

    idx_p = Path(__file__).resolve().parent.parent.parent / "data" / "statute_issue_index.db"
    if not idx_p.exists():
        return
    conn = open_sqlite_ro(idx_p, timeout=30.0, use_ssd_mirror=True)
    try:
        bp_cnt = conn.execute("SELECT COUNT(*) FROM judgment_issue_labels WHERE holding_quote LIKE '%【案件爭執主題】%' OR holding_quote LIKE '%【爭點主題】%'").fetchone()[0]
        assert bp_cnt == 0, f"Found {bp_cnt} leftover old boilerplate holding quotes"
        for cid in ("62年台上字第2號", "48年台上字第661號"):
            rows = conn.execute("SELECT authority_score FROM judgment_issue_labels WHERE case_id = ?", (cid,)).fetchall()
            assert rows and all(float(r[0]) >= 80.0 for r in rows), f"Classic precedent {cid} score < 80: {rows}"
        hit_281 = conn.execute("SELECT COUNT(*) FROM judgment_issue_labels WHERE case_id LIKE '%109%2169%' AND canonical_statute = '民法第281條'").fetchone()[0]
        assert hit_281 >= 1, "109台上大2169 should map to 民法第281條"
    finally:
        conn.close()


def test_111_v51_dedup_canonical_and_audit_50_unique() -> None:
    import re
    from pathlib import Path
    from engines.storage_manager import open_sqlite_ro
    data_root = Path(__file__).resolve().parent.parent.parent / "data"
    idx_p = data_root / "statute_issue_index.db"
    if idx_p.exists():
        conn = open_sqlite_ro(idx_p, timeout=30.0, use_ssd_mirror=True)
        try:
            assert conn.execute("SELECT COUNT(*) FROM canonical_issues WHERE title LIKE '% AND %'").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM canonical_issues WHERE issue_id LIKE 'note::%'").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM judgment_issue_labels WHERE canonical_statute LIKE '%第1769條' OR canonical_statute LIKE '%第0條'").fetchone()[0] == 0
        finally:
            conn.close()
    audit_p = data_root / "label_audit_sample_50.md"
    if audit_p.exists():
        txt = audit_p.read_text(encoding="utf-8")
        cids = [ln.split("|")[2].strip() for ln in txt.splitlines() if re.match(r"^\|\s*\d+\s*\|", ln)]
        assert len(cids) == 50, f"Expected 50 audit rows, got {len(cids)}"
        assert len(set(cids)) == 50, f"Duplicate case IDs in audit 50: {len(cids) - len(set(cids))}"
        assert "【案件爭執主題】" not in txt and "【爭點主題】" not in txt
        assert "✅" in txt and "⚪" in txt, "Audit 50 must show both ✅ and ⚪ discrimination"


def test_112_v51_six_codes_cold_start_optimizations_and_strict_e2e_gate() -> None:
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    db_src = (root / "services" / "db_service.py").read_text(encoding="utf-8")
    assert "corpus_stats_cache.json" in db_src and "import time as _time" in db_src
    sce_src = (root / "six_codes_engine.py").read_text(encoding="utf-8")
    assert "skip_1m_fallback" in sce_src
    cre_src = (root / "legal_cross_reference_engine.py").read_text(encoding="utf-8")
    assert "skip_1m_fallback" in cre_src
    e2e_src = (root / "tests" / "e2e_streamlit_audit.py").read_text(encoding="utf-8")
    assert "eff_timeout = 90" not in e2e_src, "MODE_SIX_CODES timeout must remain strict 45s!"


def test_113_p46_lossless_notes_context_law_and_fts() -> None:
    from pathlib import Path
    from engines.taxonomy_registry import _extract_statutes_with_context
    from engines.judgment_classifier import search_user_note_chunks_fts
    from engines.storage_manager import open_sqlite_ro

    # 科目上下文補全：無冠法典名 §184 / 第227條 應補全為 民法第184條 / 民法第227條
    res = _extract_statutes_with_context("討論 §184 侵權與 第227條 不完全給付之競合", "債總筆記.pdf", "債總")
    assert "民法第184條" in res and "民法第227條" in res, f"Context law inference failed: {res}"
    res_tm = _extract_statutes_with_context("審查 第30條第1項第11款 著名商標保護", "商標講義.pdf", "智慧財產法")
    assert "商標法第30條" in res_tm, f"Trademark context inference failed: {res_tm}"

    idx_p = Path(__file__).resolve().parent.parent.parent / "data" / "statute_issue_index.db"
    if idx_p.exists():
        conn = open_sqlite_ro(idx_p, timeout=20.0, use_ssd_mirror=True)
        try:
            nc_cnt = conn.execute("SELECT COUNT(*) FROM user_note_chunks").fetchone()[0]
            assert nc_cnt >= 3500, f"Expected lossless note chunks >= 3500 (no old cap), got {nc_cnt}"
            fts_cnt = conn.execute("SELECT COUNT(*) FROM user_note_chunks_fts").fetchone()[0]
            assert fts_cnt >= nc_cnt - 5, f"FTS5 note chunk count mismatch: chunks={nc_cnt}, fts={fts_cnt}"
        finally:
            conn.close()
        hits = search_user_note_chunks_fts("不當得利", limit=5)
        assert len(hits) >= 1, "user_note_chunks_fts should return hits for 不當得利"


def test_114_p46_stance_disposition_strip_short_title_superseded() -> None:
    from engines.judgment_classifier import (
        detect_stance_cluster,
        detect_superseded_ref,
        extract_short_title,
    )
    # 「上訴無理由、上訴駁回」不得被誤判為否定說！
    st_res = detect_stance_cluster("經核原判決認事用法尚無違誤，上訴無理由，上訴駁回，訴訟費用由上訴人負擔。")
    assert "否定說" not in st_res, f"Disposition phrase misclassified as negative stance: {st_res}"

    # 「變更見解／不再援用」應能精準抽取指標字號
    sup = detect_superseded_ref("本院認為應變更釋字第509號解釋意旨，並不再援用48年台上字第661號判例。")
    assert "釋字第509號" in sup, f"Failed to detect superseded_ref: {sup}"

    # 括號一句話核心標題應剝除程序與舊罐頭模板
    sh = extract_short_title("【爭點主題】：商標。本案核心在於事實涵攝、法律效果判定及實務見解適用。按商標註冊申請案僅有全案准駁，無部分准駁。")
    assert sh.startswith("（") and sh.endswith("）") and "商標註冊" in sh and "爭點主題" not in sh, f"Bad short_title: {sh}"


def test_115_p46_data_integrator_manifest_and_exam_links() -> None:
    import json
    from pathlib import Path
    from engines.query_service import get_statute_detail_bundle
    from engines.storage_manager import open_sqlite_ro

    data_root = Path(__file__).resolve().parent.parent.parent / "data"
    man_p = data_root / "unocr_media_manifest.json"
    assert man_p.exists(), "unocr_media_manifest.json missing"
    man = json.loads(man_p.read_text(encoding="utf-8"))
    assert int(man.get("count") or 0) >= 7, f"Expected >=7 unOCR media items (incl. 7 jpgs), got {man.get('count')}"

    idx_p = data_root / "statute_issue_index.db"
    if idx_p.exists():
        conn = open_sqlite_ro(idx_p, timeout=20.0, use_ssd_mirror=True)
        try:
            el_cnt = conn.execute("SELECT COUNT(*) FROM statute_exam_links").fetchone()[0]
            assert el_cnt >= 50, f"Expected >=50 statute_exam_links, got {el_cnt}"
        finally:
            conn.close()
        b = get_statute_detail_bundle("民法", "184", include_evolution=False)
        assert "notes_total_count" in b and "exam_links" in b


def test_116_p46_feedback_flywheel_loop_a_b_temp_db() -> None:
    import tempfile
    from pathlib import Path
    from engines.feedback_flywheel import (
        add_quick_user_note,
        ensure_flywheel_schema,
        get_flywheel_metrics,
        get_label_overrides_map,
        record_xray_feedback,
        set_label_override,
    )
    from engines.judgment_classifier import init_statute_issue_index_schema, search_user_note_chunks_fts
    from engines.storage_manager import open_sqlite_rw

    with tempfile.TemporaryDirectory() as td:
        tp = Path(td) / "fw_test.db"
        conn = open_sqlite_rw(tp, timeout=15.0)
        init_statute_issue_index_schema(conn)
        ensure_flywheel_schema(conn)
        conn.execute(
            "INSERT INTO judgment_issue_labels (jid, norm_key, case_id, court, case_date, law_name, article_no, canonical_statute, issue_id, final_rank_score, stance_cluster) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("J1", "110_台上_1", "110年台上字第1號", "最高法院", "2021-01-01", "民法", "184", "民法第184條", "test_iss", 80.0, "主流實務見解"),
        )
        conn.commit()
        conn.close()

        qn = add_quick_user_note(law_name="民法", article_no="184", note_text="測試即時補充口訣：故意背於善良風俗加害他人", db_path=tp)
        assert qn["status"] == "ok"
        hits = search_user_note_chunks_fts("善良風俗", db_path=tp, limit=5)
        assert len(hits) == 1

        ov = set_label_override(norm_key="110_台上_1", issue_id="test_iss", override_stance="肯定說／認成立或具請求權", rank_delta=20.0, db_path=tp)
        assert ov["status"] == "ok"
        ov_map = get_label_overrides_map(db_path=tp)
        assert ("110_台上_1", "test_iss") in ov_map

        rf = record_xray_feedback(fact_text="甲借名登記在乙名下未經同意出售給丙", issue_id="借名登記", is_positive=True, db_path=tp)
        assert rf["status"] == "ok" and rf["tokens_updated"] > 0

        fm = get_flywheel_metrics(db_path=tp)
        assert fm["feedback_events"] >= 3 and fm["human_overrides"] == 1 and fm["rerank_weights"] > 0


def test_117_p46_default_include_notes_and_xray_notes() -> None:
    import inspect
    from legal_qa_engine import LegalQAEngine
    from textbook_generator import TextbookGenerator
    from engines.fact_reasoner import get_fact_issue_engine

    assert inspect.signature(LegalQAEngine.answer_legal_question).parameters["include_user_notes"].default is True
    assert inspect.signature(TextbookGenerator.generate_chapter).parameters["include_user_notes"].default is True
    res = get_fact_issue_engine().analyze_case("甲將A屋借名登記在好友乙名下，乙擅自出售給惡意第三人丙。")
    assert "user_notes" in res and isinstance(res["user_notes"], list)


def test_118_p46_study_six_codes_double_col_pdf_export() -> None:
    import pymupdf
    from engines.study_six_codes_pdf import export_study_six_codes_pdf_bytes, format_short_citation

    assert format_short_citation("109年度台上大字第2169號") == "109台上大2169"
    assert format_short_citation("釋字第771號") == "釋771"
    pdf_bytes = export_study_six_codes_pdf_bytes("民法", "184-185", max_articles=4)
    assert pdf_bytes.startswith(b"%PDF-") and len(pdf_bytes) > 20000, f"Invalid PDF size={len(pdf_bytes)}"
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        assert len(doc) >= 1
        full_txt = "\n".join(pg.get_text("text") for pg in doc)
        assert "民法" in full_txt and "184" in full_txt
    finally:
        doc.close()


def test_119_p46_whole_repo_ui_and_api_flywheel_wiring() -> None:
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    api_src = (root / "api_server.py").read_text(encoding="utf-8")
    for ep in ("/api/feedback/xray", "/api/feedback/label", "/api/notes/quick"):
        assert ep in api_src, f"Missing endpoint {ep}"
    ide_src = (root / "web" / "legal_fact_ide.html").read_text(encoding="utf-8")
    assert "sendXrayFeedback" in ide_src and "user_notes" in ide_src
    six_src = (
        (root / "views" / "mode_six_codes.py").read_text(encoding="utf-8")
        + "\n"
        + (root / "views" / "six_codes_p49_panels.py").read_text(encoding="utf-8")
    )
    for k in ("btn_six_gen_study_pdf", "btn_six_quick_note_save_", "btn_six_boost_", "btn_six_excl_", "statute_exam_links"):
        assert k in six_src, f"Missing Six Codes P46 key/marker: {k}"
    sft_src = (root / "views" / "mode_sft.py").read_text(encoding="utf-8")
    assert "btn_dev_run_flywheel_export" in sft_src
    fx_src = (root / "views" / "fact_xray_panel.py").read_text(encoding="utf-8")
    assert "fb_pos_" in fx_src and "fb_neg_" in fx_src and "missed_btn" in fx_src


def test_120_p47_constitutional_dismissal_demotion_and_stance() -> None:
    from engines.judgment_classifier import (
        compute_authority_score,
        detect_stance_cluster,
        is_constitutional_procedural_dismissal,
        is_substantive_legal_holding,
    )
    txt_dismiss = "本件不受理。 一、聲請人認最高法院112年度台抗字第1743號刑事裁定違憲，聲請裁判憲法審查。"
    assert is_constitutional_procedural_dismissal("憲法法庭 114 年憲裁字第 72 號裁定", txt_dismiss) is True
    assert compute_authority_score("憲法法庭", "憲法法庭 114 年憲裁字第 72 號裁定", text=txt_dismiss) <= 35.0
    assert is_substantive_legal_holding(txt_dismiss, is_ref=1, auth_score=100.0, case_id="憲法法庭 114 年憲裁字第 72 號裁定") is False
    assert detect_stance_cluster(txt_dismiss, court="憲法法庭", auth_score=100.0, case_id="憲法法庭 114 年憲裁字第 72 號裁定") == "程序不受理／駁回聲請"
    # 實質憲判字／釋字維持 100 分
    assert compute_authority_score("憲法法庭", "111年憲判字第2號", text="主文：系爭規定違憲，失其效力。") == 100.0
    assert compute_authority_score("司法院大法官", "釋字第656號", text="系爭規定違憲。") == 100.0


def test_121_p47_audit_50_zero_const_dismissal_at_100() -> None:
    import re
    from pathlib import Path
    audit_p = Path(__file__).resolve().parent.parent.parent / "data" / "label_audit_sample_50.md"
    if not audit_p.exists():
        return
    for ln in audit_p.read_text(encoding="utf-8").splitlines():
        if not re.match(r"^\|\s*\d+\s*\|", ln):
            continue
        cols = [c.strip() for c in ln.split("|")]
        if len(cols) < 9:
            continue
        cid, auth, quote = cols[2], cols[3], cols[8]
        if ("憲裁" in cid or quote.startswith("本件不受理")) and auth.isdigit():
            assert int(auth) < 100, f"Constitutional procedural dismissal mis-scored 100: {cid} ({auth})"


def test_122_p47_data_integrator_four_corpora_and_resource_lnk() -> None:
    from pathlib import Path
    from engines.storage_manager import open_sqlite_ro
    idx_p = Path(__file__).resolve().parent.parent.parent / "data" / "statute_issue_index.db"
    if not idx_p.exists():
        return
    conn = open_sqlite_ro(idx_p, timeout=20.0, use_ssd_mirror=True)
    try:
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "exam_scoring_standards" in tbls and "constitutional_cases_index" in tbls
        ss_cnt = conn.execute("SELECT COUNT(*) FROM exam_scoring_standards").fetchone()[0]
        cc_cnt = conn.execute("SELECT COUNT(*) FROM constitutional_cases_index").fetchone()[0]
        im_cnt = conn.execute("SELECT COUNT(*) FROM issue_mastery").fetchone()[0]
        assert ss_cnt >= 100, f"Expected real exam_scoring_standards >= 100, got {ss_cnt}"
        assert cc_cnt >= 50, f"Expected real constitutional_cases_index >= 50, got {cc_cnt}"
        assert im_cnt >= 1, f"Expected issue_mastery seeded from evaluation_reports, got {im_cnt}"
        # 憲法索引中不得混入純「本件不受理」憲裁字
        bad_cc = conn.execute("SELECT COUNT(*) FROM constitutional_cases_index WHERE case_no LIKE '%憲裁%' AND holding LIKE '本件不受理%'").fetchone()[0]
        assert bad_cc == 0, f"Found {bad_cc} procedural dismissals inside constitutional_cases_index"
    finally:
        conn.close()


def test_123_p47_loop_b_corpus_seeds_non_empty_zero_overlap() -> None:
    import json
    from pathlib import Path
    data_root = Path(__file__).resolve().parent.parent.parent / "data"
    dpo_p = data_root / "dpo_preference_pairs.jsonl"
    grpo_fb_p = data_root / "grpo_user_feedback.jsonl"
    gold_p = data_root / "grpo_eval_gold.jsonl"
    assert dpo_p.exists() and dpo_p.stat().st_size > 100, "dpo_preference_pairs.jsonl empty!"
    assert grpo_fb_p.exists() and grpo_fb_p.stat().st_size > 100, "grpo_user_feedback.jsonl empty!"
    dpo_items = [json.loads(ln) for ln in dpo_p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    grpo_items = [json.loads(ln) for ln in grpo_fb_p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(dpo_items) >= 20 and all(
        it.get("source") in ("corpus_seed", "user_live", "track1_dpo", "track3_dpo", "track5_dpo") for it in dpo_items
    )
    assert len(grpo_items) >= 20 and all(
        it.get("source") in ("corpus_seed", "user_live", "track1_grpo", "track3_grpo", "track5_grpo", "note_chunk_grpo")
        for it in grpo_items
    )
    if gold_p.exists():
        gold_facts = {json.loads(ln).get("fact", "").strip() for ln in gold_p.read_text(encoding="utf-8").splitlines() if ln.strip()}
        assert not any(str(it.get("fact") or "").strip() in gold_facts for it in grpo_items), "GRPO feedback overlaps Gold eval!"


def test_124_p47_mcp_12_tools_and_api_new_endpoints() -> None:
    from pathlib import Path
    import lawexam_mcp_server as srv
    for name in (
        "search_user_notes",
        "get_statute_scoring_standards",
        "record_learning_feedback",
        "get_weak_statutes",
        "export_study_six_codes_pdf",
    ):
        assert name in srv.TOOL_REGISTRY, f"Missing MCP tool: {name}"
    assert len(srv.TOOL_REGISTRY) >= 12
    api_src = (Path(__file__).resolve().parent.parent / "api_server.py").read_text(encoding="utf-8")
    for ep in ("/api/scoring_standards", "/api/notes/search", "/api/media_manifest"):
        assert ep in api_src, f"Missing API endpoint: {ep}"


def test_125_p47_ui_bank_search_six_codes_full_wiring() -> None:
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    bank_src = (root / "views" / "mode_bank.py").read_text(encoding="utf-8")
    assert "btn_bank_weak_" in bank_src and "get_scoring_standards_for_statute" in bank_src
    srch_src = (root / "views" / "mode_search.py").read_text(encoding="utf-8")
    assert "btn_m5_fb_pos_" in srch_src and "btn_m5_fb_neg_" in srch_src and "btn_m5_fb_sft_" in srch_src
    six_src = (
        (root / "views" / "mode_six_codes.py").read_text(encoding="utf-8")
        + "\n"
        + (root / "views" / "six_codes_p49_panels.py").read_text(encoding="utf-8")
    )
    for k in ("_cached_search_articles_six", "tgl_six_only_weak_articles", "inp_six_unocr_kw", "six_codes_pdf_scope_sel", "six_codes_pdf_detail_sel", "exam_scoring_standards"):
        assert k in six_src, f"Missing Six Codes P47 feature: {k}"


def test_126_p47_untruncated_study_pdf_full_and_weak_modes() -> None:
    import pymupdf
    from engines.study_six_codes_pdf import export_study_six_codes_pdf_bytes
    b_full = export_study_six_codes_pdf_bytes("民法", "184-185", detail_mode="full", scope_mode="range")
    b_cmp = export_study_six_codes_pdf_bytes("民法", "184-185", detail_mode="compact", scope_mode="range")
    assert b_full.startswith(b"%PDF-") and b_cmp.startswith(b"%PDF-")
    assert len(b_full) < 2 * 1024 * 1024, f"PDF should stay subsetted (<2MB), got {len(b_full)}"
    doc = pymupdf.open(stream=b_full, filetype="pdf")
    try:
        txt = "\n".join(pg.get_text("text") for pg in doc)
        assert "完整精讀版" in txt and "民法" in txt
    finally:
        doc.close()


def test_127_p48_data_integrator_unlimited_and_pptx_support() -> None:
    import inspect, tempfile
    from pathlib import Path
    from engines.data_integrator import _extract_pptx_text, sync_all_notes_and_media_manifest

    sig = inspect.signature(sync_all_notes_and_media_manifest)
    assert sig.parameters["max_new_pdfs"].default == 0, "max_new_pdfs default must be 0 (unlimited)"
    assert sig.parameters["max_resource_files"].default == 0, "max_resource_files default must be 0 (unlimited)"
    assert sig.parameters["max_pdf_pages"].default == 0, "max_pdf_pages default must be 0 (unlimited)"

    from pptx import Presentation
    with tempfile.TemporaryDirectory() as td:
        tp = Path(td) / "sample_law.pptx"
        prs = Presentation()
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = "民法第184條侵權責任"
        s.placeholders[1].text = "故意或過失不法侵害他人權利"
        s.notes_slide.notes_text_frame.text = "備忘稿：注意純粹經濟上損失"
        prs.save(str(tp))
        txt, scnt = _extract_pptx_text(tp)
        assert scnt == 1 and "民法第184條" in txt and "純粹經濟上損失" in txt, f"Bad PPTX extract: {scnt}, {txt}"


def test_128_p48_zero_synthetic_prompts_in_live_db_and_audit_50() -> None:
    import re
    from pathlib import Path
    from engines.storage_manager import open_sqlite_ro

    data_root = Path(__file__).resolve().parent.parent.parent / "data"
    idx_p = data_root / "statute_issue_index.db"
    if idx_p.exists():
        c = open_sqlite_ro(idx_p, timeout=20.0, use_ssd_mirror=True)
        try:
            b1 = c.execute("SELECT COUNT(*) FROM judgment_issue_labels WHERE case_id GLOB '憲法法庭判決_[0-9]*' OR holding_quote LIKE '%你是一位憲法與公法學專精%' OR holding_quote LIKE '%司律閱卷委員%'").fetchone()[0]
            b2 = c.execute("SELECT COUNT(*) FROM labeled_judgments_fts WHERE case_id LIKE '憲法法庭判決_%' OR holding_quote LIKE '%你是一位憲法與公法學專精%' OR holding_quote LIKE '%司律閱卷委員%'").fetchone()[0]
            c100 = c.execute("SELECT COUNT(*) FROM judgment_issue_labels WHERE (case_id LIKE '%憲裁%' OR holding_quote LIKE '本件不受理%') AND authority_score >= 100").fetchone()[0]
            assert b1 == 0 and b2 == 0 and c100 == 0, f"Synthetic/const-100 residue: labels={b1}, fts={b2}, const100={c100}"
        finally:
            c.close()
    audit_p = data_root / "label_audit_sample_50.md"
    if audit_p.exists():
        txt = audit_p.read_text(encoding="utf-8")
        assert "你是一位憲法與公法學專精" not in txt and "憲法法庭判決_" not in txt
        cids = [ln.split("|")[2].strip() for ln in txt.splitlines() if re.match(r"^\|\s*\d+\s*\|", ln)]
        assert len(cids) == 50 and len(set(cids)) == 50


def test_129_p48_fact_reasoner_stat_throttle_and_lru() -> None:
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "engines" / "fact_reasoner.py").read_text(encoding="utf-8")
    assert "_notes_fts_last_stat_ts" in src and ">= 60.0" in src and ">= 512" in src


def test_130_p48_batch_ocr_pipeline_mock_and_graceful_fallback() -> None:
    import json, tempfile
    from pathlib import Path
    from PIL import Image
    from engines.batch_ocr_pipeline import detect_available_ocr_backends, run_batch_ocr
    from engines.judgment_classifier import init_statute_issue_index_schema
    from engines.storage_manager import open_sqlite_rw

    info = detect_available_ocr_backends()
    assert "available_backends" in info and "preferred" in info
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        img_p = td_p / "note_184.png"
        Image.new("RGB", (64, 32), color=(255, 255, 255)).save(str(img_p))
        man_p = td_p / "manifest.json"
        man_p.write_text(json.dumps({"items": [{"filename": "note_184.png", "path": str(img_p), "subject": "債總", "kind": "image", "ocr_status": "pending_ocr"}]}, ensure_ascii=False), encoding="utf-8")
        cap_p = td_p / "cache.json"
        cap_p.write_text("{}", encoding="utf-8")
        db_p = td_p / "test_ocr.db"
        conn = open_sqlite_rw(db_p, timeout=15.0)
        init_statute_issue_index_schema(conn)
        conn.close()
        res = run_batch_ocr(
            max_files=2,
            custom_ocr_fn=lambda _b: "民法第184條故意過失侵害權利與純粹經濟上損失之區分重點",
            manifest_path=man_p,
            cache_path=cap_p,
            db_path=db_p,
            index_to_db=True,
        )
        assert res["status"] == "ok" and res["succeeded_files"] == 1 and res["chunks_added"] >= 1
        man_after = json.loads(man_p.read_text(encoding="utf-8"))
        assert man_after["items"][0]["ocr_status"] == "ocr_done"


def test_131_p48_ui_batch_ocr_wiring() -> None:
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    six_src = (
        (root / "views" / "mode_six_codes.py").read_text(encoding="utf-8")
        + "\n"
        + (root / "views" / "six_codes_p49_panels.py").read_text(encoding="utf-8")
    )
    assert "btn_six_run_batch_ocr" in six_src
    assert "btn_dev_run_batch_ocr" in (root / "views" / "mode_sft.py").read_text(encoding="utf-8")


def test_132_p49_track1_refined_judgment_insights() -> None:
    from pathlib import Path
    from engines.storage_manager import open_sqlite_ro

    idx_p = Path(__file__).resolve().parent.parent.parent / "data" / "statute_issue_index.db"
    assert idx_p.exists(), "statute_issue_index.db missing"
    conn = open_sqlite_ro(idx_p, timeout=20.0, use_ssd_mirror=True)
    try:
        tot = conn.execute("SELECT COUNT(*) FROM refined_judgment_insights").fetchone()[0]
        assert tot >= 5000, f"Expected refined_judgment_insights >= 5000, got {tot}"
        ungrounded = conn.execute(
            "SELECT COUNT(*) FROM refined_judgment_insights WHERE grounded_ok != 1"
        ).fetchone()[0]
        assert ungrounded == 0, f"Found {ungrounded} ungrounded refined_judgment_insights rows"
        bad_const = conn.execute(
            "SELECT COUNT(*) FROM refined_judgment_insights "
            "WHERE stance_cluster_refined LIKE '%違憲%' AND "
            "(case_no LIKE '%憲裁%' AND (core_issue_one_liner LIKE '%不受理%' OR opposing_or_superseded_view LIKE '%不受理%'))"
        ).fetchone()[0]
        assert bad_const == 0, f"Found {bad_const} procedural dismissal rows misclassified as 違憲"
        r813 = conn.execute(
            "SELECT case_date, stance_cluster_refined FROM refined_judgment_insights "
            "WHERE case_no LIKE '%釋字第813號%' OR norm_key LIKE '%813%' LIMIT 5"
        ).fetchall()
        assert any(str(r[0] or "") == "2021-12-24" for r in r813), f"釋字第813號 date 2021-12-24 missing: {r813}"
    finally:
        conn.close()


def test_133_p49_track2_ocr_fts_and_manifest() -> None:
    import json
    from collections import Counter
    from pathlib import Path
    from engines.judgment_classifier import search_user_note_chunks_fts
    from engines.storage_manager import open_sqlite_ro

    data_root = Path(__file__).resolve().parent.parent.parent / "data"
    idx_p = data_root / "statute_issue_index.db"
    assert idx_p.exists()
    conn = open_sqlite_ro(idx_p, timeout=20.0, use_ssd_mirror=True)
    try:
        nc_cnt = conn.execute("SELECT COUNT(*) FROM user_note_chunks").fetchone()[0]
        fts_cnt = conn.execute("SELECT COUNT(*) FROM user_note_chunks_fts").fetchone()[0]
        assert nc_cnt == fts_cnt and nc_cnt >= 13000, f"Expected 1:1 user_note_chunks==fts >= 13000, got {nc_cnt}/{fts_cnt}"
    finally:
        conn.close()

    for kw in (
        "運動神經元疾病",
        "蛋殼頭蓋骨理論",
        "台積電條款",
        "大同條款",
        "差額理論",
        "113台簡抗大246",
        "閉鎖性股份有限公司",
    ):
        hits = search_user_note_chunks_fts(kw, limit=5)
        assert len(hits) >= 1, f"Expected Track 2 OCR FTS hit for {kw}, got 0"

    man_p = data_root / "unocr_media_manifest.json"
    assert man_p.exists()
    man = json.loads(man_p.read_text(encoding="utf-8"))
    items = man.get("items") or []
    assert len(items) == 242, f"Expected 242 manifest items, got {len(items)}"
    sc = Counter(it.get("ocr_status") for it in items)
    assert sc.get("ocr_done") == 67 and sc.get("partial_ocr") == 1 and sc.get("pending_ocr") == 174, (
        f"Unexpected manifest status counts: {dict(sc)}"
    )


def test_134_p49_track3_rubrics_intl_private_law_and_mode_eval() -> None:
    from pathlib import Path
    from engines.statute_registry import get_statute_registry
    from engines.storage_manager import open_sqlite_ro
    from views.mode_eval import _detect_statute_pairs, _evaluate_rubric_checklist, _render_red_pen_rubric_table

    idx_p = Path(__file__).resolve().parent.parent.parent / "data" / "statute_issue_index.db"
    assert idx_p.exists()
    conn = open_sqlite_ro(idx_p, timeout=20.0, use_ssd_mirror=True)
    try:
        cnt = conn.execute("SELECT COUNT(*) FROM distilled_exam_rubrics").fetchone()[0]
        assert cnt == 2870, f"Expected 2870 distilled_exam_rubrics, got {cnt}"
    finally:
        conn.close()

    reg = get_statute_registry()
    assert reg.resolve_and_validate_canonical("涉外民事法律適用法第1條") == "涉外民事法律適用法第1條"
    assert reg.resolve_and_validate_canonical("涉民法第1條") == "涉外民事法律適用法第1條"

    pairs = _detect_statute_pairs("本題涉及民法第184條與涉外民事法律適用法第25條之適用。")
    assert pairs, "Expected _detect_statute_pairs to extract statutes"
    chk = _evaluate_rubric_checklist(
        "甲故意背於善良風俗加害乙，請依民法第184條析論損害賠償責任。",
        "依民法第184條第1項前段與後段，須具備故意過失、不法性、侵害權利及因果關係。",
    )
    assert isinstance(chk, dict) and callable(_render_red_pen_rubric_table)


def test_135_p49_track4_datasets_deployed_and_zero_overlap() -> None:
    import json
    from pathlib import Path
    from engines.feedback_flywheel import get_flywheel_metrics

    data_root = Path(__file__).resolve().parent.parent.parent / "data"

    def _cnt_lines(fp: Path) -> int:
        assert fp.exists(), f"Missing dataset: {fp}"
        with open(fp, "r", encoding="utf-8") as f:
            return sum(1 for ln in f if ln.strip())

    sft_n = _cnt_lines(data_root / "law_exam_verified_sft.jsonl")
    dpo_n = _cnt_lines(data_root / "dpo_preference_pairs.jsonl")
    grpo_n = _cnt_lines(data_root / "grpo_user_feedback.jsonl")
    assert sft_n >= 5000, f"Expected SFT >= 5000, got {sft_n}"
    assert dpo_n >= 2000, f"Expected DPO >= 2000 (P50 capped <=8/statute & <=3/prefix), got {dpo_n}"
    assert grpo_n >= 3000, f"Expected GRPO >= 3000, got {grpo_n}"
    assert (sft_n + dpo_n + grpo_n) >= 10000

    sum_p = data_root / "llm_enrichment" / "track4_datasets" / "summary.json"
    assert sum_p.exists(), "Track 4 summary.json missing"
    summary = json.loads(sum_p.read_text(encoding="utf-8"))
    for key in ("law_exam_verified_sft", "dpo_preference_pairs", "grpo_user_feedback"):
        ds = summary["datasets"][key]
        assert float(ds["grounded_pct"]) == 100.0, f"{key} grounded_pct != 100.0: {ds['grounded_pct']}"
        assert int(ds["train_gold_overlap"]) == 0, f"{key} train_gold_overlap != 0: {ds['train_gold_overlap']}"

    fm = get_flywheel_metrics()
    assert fm["sft_verified_rows"] >= 5000 and fm["dpo_pairs"] >= 2000 and fm["grpo_feedback_rows"] >= 3000


def test_136_p49_track5_systree_mcp13_api_and_ssd_mirror() -> None:
    import inspect
    from pathlib import Path
    import api_server
    import lawexam_mcp_server as mcp
    from engines import storage_manager
    from engines.storage_manager import open_sqlite_ro

    idx_p = Path(__file__).resolve().parent.parent.parent / "data" / "statute_issue_index.db"
    assert idx_p.exists()
    conn = open_sqlite_ro(idx_p, timeout=20.0, use_ssd_mirror=True)
    try:
        tot = conn.execute("SELECT COUNT(*) FROM statute_system_trees").fetchone()[0]
        bad = conn.execute("SELECT COUNT(*) FROM statute_system_trees WHERE grounded_ok != 1").fetchone()[0]
        assert tot == 500 and bad == 0, f"Expected 500 grounded statute_system_trees, got {tot} (bad={bad})"
    finally:
        conn.close()

    assert len(mcp.TOOL_REGISTRY) == 13, f"Expected 13 MCP tools, got {len(mcp.TOOL_REGISTRY)}"
    for tool_name in ("get_statute_system_tree", "get_statute_scoring_standards"):
        assert tool_name in mcp.TOOL_REGISTRY, f"Missing MCP tool: {tool_name}"
    tree_res = mcp.TOOL_REGISTRY["get_statute_system_tree"]["handler"]("民法", "184")
    assert tree_res and tree_res.get("found") is True
    std_res = mcp.TOOL_REGISTRY["get_statute_scoring_standards"]["handler"]("民法", "184")
    assert std_res and int(std_res.get("count") or 0) >= 1

    api_tree = api_server.handle_api_statute_system_tree("民法", "184")
    assert api_tree and api_tree.get("statute_key") == "民法第184條"
    api_std = api_server.handle_api_scoring_standards("民法", "184")
    assert api_std and int(api_std.get("distilled_count") or 0) >= 1 and len(api_std.get("items") or []) >= 1
    api_ins = api_server.handle_api_refined_insight(case_no="釋字第813號")
    assert api_ins and api_ins.get("found") is True

    sig = inspect.signature(storage_manager.resolve_fast_ro_path)
    assert int(sig.parameters["max_mirror_mb"].default) >= 512, (
        f"Expected max_mirror_mb >= 512, got {sig.parameters['max_mirror_mb'].default}"
    )


def test_137_p50_track5_zero_empty_defense_and_1030_1_parser() -> None:
    import json
    from pathlib import Path
    from engines.storage_manager import open_sqlite_ro

    idx_p = Path(__file__).resolve().parent.parent.parent / "data" / "statute_issue_index.db"
    assert idx_p.exists()
    conn = open_sqlite_ro(idx_p, timeout=20.0, use_ssd_mirror=True)
    try:
        rows = conn.execute(
            "SELECT statute_key, source_backend, requirement_tree_json FROM statute_system_trees"
        ).fetchall()
        assert len(rows) == 500, f"Expected 500 trees, got {len(rows)}"
        empty_primary = 0
        empty_defense = 0
        native_cnt = 0
        r1030 = None
        for sk, backend, rt_j in rows:
            if backend == "native_llm":
                native_cnt += 1
            rt = json.loads(rt_j or "{}")
            if not (rt.get("primary_claim_or_rule") or []):
                empty_primary += 1
            if not (rt.get("defenses_and_exceptions") or []):
                empty_defense += 1
            if sk == "民法第1030-1條":
                r1030 = rt
        assert empty_primary == 0 and empty_defense == 0, f"empty_primary={empty_primary}, empty_defense={empty_defense}"
        assert native_cnt >= 180, f"Expected native_llm >= 180, got {native_cnt}"
        assert r1030 is not None, "民法第1030-1條 missing from statute_system_trees"
        for node in (r1030.get("primary_claim_or_rule") or []) + (r1030.get("defenses_and_exceptions") or []):
            blob = f"{node.get('node', '')} {node.get('basis', '')}"
            assert not ("第2項" in blob and "慰撫金" in blob), f"Fake 第2項=慰撫金 detected: {node}"
    finally:
        conn.close()


def test_138_p50_track4_dpo_grpo_diversity_and_purity_gates() -> None:
    import json
    from pathlib import Path

    sum_p = Path(__file__).resolve().parent.parent.parent / "data" / "llm_enrichment" / "track4_datasets" / "summary.json"
    assert sum_p.exists()
    summary = json.loads(sum_p.read_text(encoding="utf-8"))
    dpo = summary["datasets"]["dpo_preference_pairs"]
    grpo = summary["datasets"]["grpo_user_feedback"]
    assert int(dpo["max_primary_statute_count"]) <= 8, f"DPO max_primary_statute_count={dpo['max_primary_statute_count']}"
    assert int(dpo["max_chosen_prefix40_repeat"]) <= 3, f"DPO chosen prefix repeat={dpo['max_chosen_prefix40_repeat']}"
    assert int(dpo["max_rejected_prefix40_repeat"]) <= 3, f"DPO rejected prefix repeat={dpo['max_rejected_prefix40_repeat']}"
    assert float(dpo["procedural_pct"]) <= 5.0, f"DPO procedural_pct={dpo['procedural_pct']}"
    assert float(dpo["grounded_pct"]) == 100.0 and int(dpo["train_gold_overlap"]) == 0
    assert int(grpo["grpo_vague_label_count"]) == 0, f"GRPO vague_label={grpo['grpo_vague_label_count']}"
    assert int(grpo["grpo_dup_title_count"]) == 0, f"GRPO dup_title={grpo['grpo_dup_title_count']}"
    assert int(grpo["train_gold_overlap"]) == 0 and float(grpo["grounded_pct"]) == 100.0


def test_139_p50_track2_merged_manifest_and_8_new_ocr_hits() -> None:
    import json
    from collections import Counter
    from pathlib import Path
    from engines.judgment_classifier import search_user_note_chunks_fts

    data_root = Path(__file__).resolve().parent.parent.parent / "data"
    man = json.loads((data_root / "unocr_media_manifest.json").read_text(encoding="utf-8"))
    items = man.get("items") or []
    assert len(items) >= 240, f"Expected >= 240 merged manifest items, got {len(items)}"
    srcs = {str(it.get("source_dir") or "") for it in items}
    assert "SamsungNotes" in srcs and "資源" in srcs, f"Missing source_dir: {srcs}"
    sc = Counter(it.get("ocr_status") for it in items)
    assert sc.get("ocr_done", 0) >= 67, f"Expected ocr_done >= 67, got {dict(sc)}"

    for kw in (
        "平準保費制",
        "回頭背書",
        "保付支票",
        "利益償還請求權",
        "揭穿公司面紗原則",
        "附負擔遺贈",
        "成年人意定監護",
        "釋字第632號",
    ):
        hits = search_user_note_chunks_fts(kw, limit=5)
        assert len(hits) >= 1, f"Expected P50 Track 2 OCR FTS hit for {kw}, got 0"


def test_140_p50_track1_and_track3_native_llm_expansion() -> None:
    from pathlib import Path
    from engines.storage_manager import open_sqlite_ro

    idx_p = Path(__file__).resolve().parent.parent.parent / "data" / "statute_issue_index.db"
    assert idx_p.exists()
    conn = open_sqlite_ro(idx_p, timeout=20.0, use_ssd_mirror=True)
    try:
        t1_nat = conn.execute("SELECT COUNT(*) FROM refined_judgment_insights WHERE source_backend='native_llm'").fetchone()[0]
        t1_bad = conn.execute(
            "SELECT COUNT(*) FROM refined_judgment_insights "
            "WHERE stance_cluster_refined LIKE '%違憲%' AND case_no LIKE '%憲裁%' "
            "AND (core_issue_one_liner LIKE '%不受理%' OR opposing_or_superseded_view LIKE '%不受理%')"
        ).fetchone()[0]
        t3_nat = conn.execute("SELECT COUNT(*) FROM distilled_exam_rubrics WHERE source_backend='native_llm'").fetchone()[0]
        assert t1_nat >= 250, f"Expected Track 1 native_llm >= 250, got {t1_nat}"
        assert t1_bad == 0, f"Expected 0 procedural dismissal misclass, got {t1_bad}"
        assert t3_nat >= 220, f"Expected Track 3 native_llm >= 220, got {t3_nat}"
    finally:
        conn.close()


def test_141_p50_common_utils_wiring_panels_and_batch_query() -> None:
    import importlib
    from engines import common_utils, query_service

    for fn_name in (
        "now_iso",
        "atomic_write_json",
        "atomic_write_jsonl",
        "load_jsonl",
        "detect_available_backend",
        "is_procedural_dismissal",
        "normalize_subject",
    ):
        assert callable(getattr(common_utils, fn_name, None)), f"Missing common_utils.{fn_name}"

    for mod_name, alias_name in (
        ("engines.llm_backend", "load_jsonl"),
        ("engines.llm_judgment_refiner", "_is_procedural_dismissal"),
        ("engines.rubric_distiller", "_atomic_write_json"),
        ("engines.statute_system_tree", "_is_procedural_dismissal"),
        ("engines.dataset_synthesizer", "atomic_write_jsonl"),
        ("engines.p49_db_publisher", "_now_iso"),
        ("engines.feedback_flywheel", "_now_iso"),
    ):
        mod = importlib.import_module(mod_name)
        assert callable(getattr(mod, alias_name, None)), f"Missing {mod_name}.{alias_name}"

    panels = importlib.import_module("views.six_codes_p49_panels")
    for fn_name in ("render_p49_statute_panels", "render_unocr_media_drawer", "render_study_pdf_export_bar"):
        assert callable(getattr(panels, fn_name, None)), f"Missing views.six_codes_p49_panels.{fn_name}"

    bundle = query_service.get_statute_enrichment_bundle("民法", "184")
    assert bundle and len(bundle.get("refined_insights") or []) >= 1
    assert len(bundle.get("distilled_rubrics") or []) >= 1 and bundle.get("system_tree") is not None


def main() -> int:
    checks: List[Tuple[str, Callable[[], None]]] = [
        ("1. 全專案語法與 Import 完整性", test_1_syntax_and_imports),
        ("2. 無幻覺種子與錯字條文清查測試", test_2_no_hallucinated_seeds),
        ("3. 案號防偽核驗精度測試", test_3_citation_verifier_precision),
        ("4. 六法引擎精準度與速度測試", test_4_six_codes_precision_and_speed),
        ("5. 精算公式數學正確性測試", test_5_deterministic_calculators),
        ("6. 裁判摘要 DOCX/PDF 匯出實質內容測試", test_6_summary_docx_pdf_export),
        ("7. Streamlit AppTest 無頭啟動與頁面切換測試", test_7_streamlit_apptest_headless),
        ("8. 低記憶體入庫腳本容錯測試", test_8_lowmem_ingest_operational_error_retry),
        ("9. FTS5 零 rowid 錯位與防跨法典污染測試", test_9_authority_fts_id_and_law_precision),
        ("10. 裁判實質審查防誤殺與禁止捏造法院測試", test_10_judgment_analyzer_no_false_kill_or_fabrication),
        ("11. OpenData 保留 JID 與高院分院映射測試", test_11_opendata_jid_and_branch_court),
        ("12. 六法更新器官方 API 與條文核實測試", test_12_six_codes_updater_official_api_and_texts),
        ("13. Samsung Notes 增量去重與 Gemini SFT 匯出測試", test_13_samsung_notes_dedup_and_sft_chat_export),
        ("14. low_memory_ingest 2參數 callback 相容測試", test_14_lowmem_2arg_progress_callback),
        ("15. 筆記讀取 max_pages=0 全頁數邏輯測試", test_15_notes_max_pages_zero_reads_all),
        ("16. 核心子庫 115年與四所高分院配額測試", test_16_export_exam_core_115_and_branches),
        ("17. app.py 依賴清理與 DB Bridge 預設 503 測試", test_17_app_cleanup_and_bridge_503),
        ("18. 模式 5 互動選單與晶片真更新實測", test_18_mode5_interactive_widgets),
        ("19. 模式 4 清空題目不復活實測", test_19_mode4_clear_does_not_resurrect),
        ("20. 模式 6 真 RAG 與假案號警示實測", test_20_mode6_rag_and_unverified_flag),
        ("21. 資料庫全面活化實測", test_21_database_activation),
        ("22. 文案去 AI 味與無效連結靜態檢核", test_22_copy_de_ai_static_audit),
        ("23. Patch v5.0 新功能與封存清理實測", test_23_v5_features_and_cleanup),
        ("24. 共享題庫與錯題引擎 DB 路徑及去重實測", test_24_question_bank_engine_audit),
        ("25. MCQ 題庫全形選項正規化與全科篇章過濾實測", test_25_mcq_bank_manager_fullwidth_and_chapters),
        ("26. 考題與筆記 SFT 管線去罐頭化及快取實測", test_26_exam_sft_and_notes_pipeline_audit),
        ("27. 學術/法規/OpenData 管線 DriveFS 防護實測", test_27_ingest_pipeline_drivefs_guards),
        ("28. dev_ingest_view 匯入與 UTF-8 實測", test_28_dev_ingest_view_imports_and_utf8),
        ("29. evaluator 枝條法條正則實測", test_29_evaluator_branch_article_regex),
        ("30. 布林查詢與 authority_engine 檢索實測", test_30_boolean_parser_and_authority_citation),
        ("31. doc_parser Word 表格抽取實測", test_31_doc_parser_docx_tables),
        ("32. SQLite URI 與個人筆記快取隔離實測", test_32_uri_and_notes_cache_isolation),
        ("33. 897/1090494553 清創與書籤刪除匯出實測", test_33_no_897_insurance_or_fsc_and_bookmarks_remove),
        ("34. 法條沿革庫 1223/23/759-1/159/1030-1 核實", test_34_legislative_catalog_v6_accuracy),
        ("35. 無錯配大法庭與假公文流水號實測", test_35_no_wrong_grand_bench_or_fake_admin_docs),
        ("36. 爭點庫語法與 6 欄 FTS5 Schema 一致性", test_36_massive_issues_and_crawl_fts_schema),
        ("37. 雲端字型、Secrets 文件與未來考期實測", test_37_cloud_deploy_and_timer_future_date),
        ("38. 民法 1223 刪除兄弟姊妹特留分精算實測", test_38_inheritance_2026_amendment),
        ("39. UI iframe 零棄用警告與錯題不預設 A 實測", test_39_ui_components_iframe_and_no_forced_a),
        ("40. 倉庫衛生、.gitignore 與封存檔核實", test_40_repo_hygiene_gitignore_and_archive),
        ("41. exam_generator 清潔題庫與缺答待確認實測", test_41_exam_generator_clean_mcqs_and_no_forced_a),
        ("42. legal_qa 繼承除零防護與 RAG/審計實測", test_42_legal_qa_engine_zero_div_and_prompts),
        ("43. 六法嚴格條號邊界與 Grounding 註釋實測", test_43_six_codes_strict_boundary_and_grounding),
        ("44. unified_corpus 多詞檢索與憲法字號實測", test_44_unified_corpus_multiword_and_constitution),
        ("45. DB Bridge 列表脫敏與書籤東亞字型實測", test_45_db_bridge_list_redaction_and_bookmarks_eastasia),
        ("46. LLM 逾時、雲端同步去重與決議日期實測", test_46_llm_timeout_sync_dedup_and_harvest_date),
        ("47. 雙欄來源抽屜與 QA structured_sources 實測", test_47_source_inspector_and_qa_sources_key),
        ("48. 多裁判比較矩陣 DataFrame 與雙匯出實測", test_48_judgment_matrix_build_and_exports),
        ("49. 側邊欄 4 大分組與 11 槽位全切換實測", test_49_sidebar_4_groups_and_all_11_slots),
        ("50. Stage 3 TLS 憑證驗證、密碼強度與 sft_tab4 權限鎖實測", test_50_stage3_tls_auth_and_sft_guard),
        ("51. Stage 3 案號防偽空輸入阻斷與精準摘要核驗實測", test_51_stage3_citation_verifier_and_summarizer),
        ("52. Stage 3 路徑白名單、報錯待審保護、期末霍夫曼與 ZipSlip 防護", test_52_stage3_security_hoffman_and_zipslip),
        ("53. Master Patch v9-v13 全量安全與法學邏輯回歸鎖定", test_53_master_patch_v9_to_v13_regression),
        ("54. Master Patch v15 (v3 五大備考功能 + 零回退鎖定)", test_54_v15_v3_features_and_zero_regression),
        ("55. Master Patch v16 核心引擎安全與穩定性加固", test_55_master_patch_v16_core_hardening),
        ("56. Master Patch v17 底層管線 CI Gate 2 與案號核驗加固", test_56_master_patch_v17_pipeline_and_verifier),
        ("57. Master Patch v18 雲端依賴補齊與離線管線收尾加固", test_57_master_patch_v18_final_polish),
        ("58. Master Patch v19 跨審計 5 項 P1/P2 零遺留閉環", test_58_master_patch_v19_cross_audit_zero_defect),
        ("59. Master Patch v20 app.py 殘餘寫入權限與 PDF/串流加固", test_59_master_patch_v20_app_hardening),
        ("60. Master Patch v21 Mode 7 上傳解析統一與原子存檔", test_60_master_patch_v21_summarizer_upload_unification),
        ("61. Master Patch v22 P0 import re 與遺失模組引用清理", test_61_master_patch_v22_p0_re_and_no_missing_imports),
        ("62. 全專案 AST 未定義名稱與遺失模組永久閘門", test_62_full_project_ast_undefined_names_and_imports),
        ("63. Master Patch v24 17k 深度總檢 P0 全量閉環", test_63_master_patch_v24_deep_audit_p0_closure),
        ("64. 全專案 AST 零嵌套 Expander 與 v25 P1 邏輯加固", test_64_zero_nested_expanders_and_v25_p1_fixes),
        ("65. Master Patch v26 剩餘 P1 狀態、審計與錯誤顯性化閉環", test_65_master_patch_v26_p1_closure),
        ("66. Master Patch v27 低風險架構整併與統一 CLI 入口", test_66_master_patch_v27_consolidation),
        ("67. Master Patch v28 Mode 5 七子頁導航修復與匯出狀態誠實化", test_67_master_patch_v28_nav_and_export_errors),
        ("68. Master Patch v29 跨模組符號與簽章靜態閘門、判決矩陣與 UI 接線", test_68_v29_cross_module_contracts_and_ui_wiring),
        ("69. Master Patch v30 全專案 SQLite 連線逾時防護閘門", test_69_v30_all_sqlite_connects_have_timeout),
        ("70. Master Patch P29 雲端多租戶隔離、熱路徑快取與 UI 持久化全閉環", test_70_p29_multi_tenant_perf_and_wiring),
        ("71. Master Patch P31 去 AI 感法律編輯室 UI、SKILL.md 與 AGENTS.md 閘門", test_71_p31_editorial_ui_and_skill_md),
        ("72. Master Patch P32 AI-First 空行瘦身、零霓虹藍、單一真源與零靜默吞錯閘門", test_72_p32_ai_native_diet_dedup_and_observability),
        ("73. Master Patch P33 Harvey x Perplexity x Lawsnote 法學工作台 UI 設計系統閘門", test_73_p33_harvey_editorial_workspace_ui),
        ("74. Master Patch P34 專案整併、AI-First 文件體系與模組化 Skill 閘門", test_74_p34_project_reorg_docs_and_skills),
        ("75. Master Patch P35 全站零重複 Key、零霓虹色與 20 核心模組零靜默吞錯閘門", test_75_p35_zero_dup_keys_and_observability),
        ("76. Master Patch P36 小六法收合體系跳轉、爭點速查與進階閱卷診斷閘門", test_76_p36_pocket_code_issue_search_and_eval_upgrade),
        ("77. P37 四層混合爭點引擎、TW-BarIssueBench、RLVR 與 IDE 契約測試", test_77_p37_nextgen_fact_issue_engine_rlvr_and_api),
        ("78. 官方具參考價值裁判同步、Exact Join 與 app.py <1,000 行模組化測試", test_78_reference_judgments_and_modular_app),
        ("79. 裁判分類打分、具參考價值／最早／最新三代表與筆記雙向 FTS5 測試", test_79_judgment_issue_labels_three_reps_and_notes_fusion),
        ("80. 雙向知識圖譜與 100 題 TW-BarIssueBench Recall/Groundedness/Latency 測試", test_80_legal_kg_and_tw_bar_issue_bench_100),
        ("81. 標準 7 工具 MCP Server 協定契約與三欄式 Legal Fact IDE 測試", test_81_mcp_server_and_three_pane_ide_contracts),
        ("82. SM-2 改考卷漏寫爭點閉環與 RLVR 五維確定性獎勵邊界測試", test_82_sm2_evaluator_loop_and_rlvr_rewards),
        ("83. TW-BarIssueBench v3.0 嚴格 Groundedness、純白話盲測與 NDCG 邊界", test_83_strict_benchmark_v3_blind_and_ndcg_bounds),
        ("84. RLVR GRPO Train/Eval 零洩漏隔離與題幹去案號／主文檢查", test_84_rlvr_train_eval_zero_leakage),
        ("85. MCP Server 純淨 JSON-RPC 2.0 stdout 與跨環境設定契約", test_85_mcp_pure_jsonrpc_stdout_and_cross_env_doc),
        ("86. API Server 2MB/快取鎖防護與引擎雙重檢查鎖檢查", test_86_api_server_and_engine_concurrency_hardening),
        ("87. 實務見解演變譜系與推翻／過時見解自動預警測試", test_87_jurisprudence_evolution_timeline_and_warnings),
        ("88. 民／刑／行請求權基礎與審查階層樹結構化推演測試", test_88_claim_basis_review_tree_all_domains),
        ("89. 四維異質知識圖譜與考點盲區熱力雷達（零第0條與零 sidecar）", test_89_four_layer_legal_kg_and_blind_spot_radar),
        ("90. AppContext 強型別解耦與 shared_views 三模組拆分閘門", test_90_app_context_decoupling_and_shared_views_split),
        ("91. E2E 巡檢腳本語法與 git_push.bat 安全推送相容閘門", test_91_e2e_audit_script_and_git_push_bat),
        ("92. P42 自主獵錯（IDE 字串欄位、mtime 快取失效、零 WAL/SHM 殘留）", test_92_p42_autonomous_bug_fixes_and_zero_wal_sidecars),
        ("93. P42 長法典名修復、筆記劇情過濾與見解分群負向後顧精度", test_93_p42_law_name_repair_note_filter_and_stance_precision),
        ("94. P43 最後三項語意尾項閘門（sample_/價額vs理論/道歉抽血）", test_94_p43_final_semantic_tail_guards),
        ("95. P43 Top 黃金裁判 LLM 精標 Mock 端對端、防幻覺與斷點續跑", test_95_p43_llm_gold_refiner_mock_e2e_and_resume),
        ("96. P43 分句多爭點複合引擎與 40 題盲測 R@10>=90% & Groundedness 100%", test_96_p43_subclause_composite_engine_and_40_case_bench),
        ("97. P43 一鍵增量維運閉環狀態／Dry-Run／零 Sidecar 檢查", test_97_p43_incremental_pipeline_idempotent_status),
        ("98. P43 UI/IDE/開發者總管 LLM 徽章與句級證據全面接通", test_98_p43_ui_ide_dev_manager_llm_and_clause_wiring),
        ("99. P43 三題司律二試長題幹（民/刑/行）審查階層樹與句級拆解旅程", test_99_p43_three_bar_exam_long_journeys_claim_trees),
        ("100. P43 全域不變量（app<1000行、零 sidecar、零 sample_* 殘留）", test_100_p43_global_invariants_zero_samples_and_zero_sidecars),
        ("101. v5.0 engines 套件結構與 Strangler-Fig 薄相容層瘦身", test_101_v5_engines_package_and_thin_facades),
        ("102. v5.0 StatuteRegistry Write-Time 實存白名單與案號數字隔離", test_102_v5_statute_registry_write_time_grounding),
        ("103. v5.0 canonical_issues 與 user_note_chunks 物理分離驗證", test_103_v5_physical_separation_canonical_vs_notes),
        ("104. v5.0 稀疏 Posting Table fact_reasoner P95 < 50ms 延遲", test_104_v5_sparse_fact_reasoner_latency_under_50ms),
        ("105. v5.0 query_service 全棧強型別查詢契約", test_105_v5_query_service_typed_contract),
        ("106. v5.0 legal_kg 零無效條號節點與 GRPO 零洩漏", test_106_v5_kg_zero_invalid_statutes_and_grpo_deleaked),
        ("107. v5.0 最高法院舊判例字別權威分數修正", test_107_v5_precedent_authority_score_fix),
        ("108. v5.0 storage_manager %TEMP% 原子建置與三庫零 sidecar", test_108_v5_storage_manager_temp_staging_and_zero_sidecars),
        ("109. v5.1 750萬主庫全範圍分層納管與跨審級／實質核心區辨", test_109_v51_1m_mother_db_coverage_and_substantive_split),
        ("110. v5.1 零舊罐頭摘要前綴、經典判例實盤 80 分與民法第281條對位", test_110_v51_zero_boilerplate_and_classic_precedent_scores),
        ("111. v5.1 canonical_issues 去重純淨與 50 列抽檢零重複案號", test_111_v51_dedup_canonical_and_audit_50_unique),
        ("112. v5.1 六法冷啟動根治（disk cache + skip_1m_fallback）與嚴格 45s 閘門", test_112_v51_six_codes_cold_start_optimizations_and_strict_e2e_gate),
        ("113. P46 無損個人筆記切塊、科目上下文法典補全與 FTS5 全文索引", test_113_p46_lossless_notes_context_law_and_fts),
        ("114. P46 立場精析剝除程序主文、簡短括號標題與變更見解字號", test_114_p46_stance_disposition_strip_short_title_superseded),
        ("115. P46 雙目錄媒體清單 (unocr_media_manifest) 與考題反查連結", test_115_p46_data_integrator_manifest_and_exam_links),
        ("116. P46 雙層飛輪 Loop A/B 隔離 DB 寫入、覆寫與線上重排", test_116_p46_feedback_flywheel_loop_a_b_temp_db),
        ("117. P46 QA/教科書預設啟用個人筆記與案情 X 光 user_notes 回傳", test_117_p46_default_include_notes_and_xray_notes),
        ("118. P46 紙本雙欄學習式六法 PDF 匯出（字型內嵌與實質內容）", test_118_p46_study_six_codes_double_col_pdf_export),
        ("119. P46 API/IDE/Streamlit 全站 Loop A/B 互動接線閘門", test_119_p46_whole_repo_ui_and_api_flywheel_wiring),
        ("120. P47 憲裁字不受理降級、非實質核心與立場分類根治", test_120_p47_constitutional_dismissal_demotion_and_stance),
        ("121. P47 抽檢表 50 列零「憲裁不受理誤評 100 分」閘門", test_121_p47_audit_50_zero_const_dismissal_at_100),
        ("122. P47 四大歷史語料實質入庫（評分標準/憲法/弱點）與零不受理污染", test_122_p47_data_integrator_four_corpora_and_resource_lnk),
        ("123. P47 Loop B 訓練種子非空、來源標記與 Gold 零洩漏", test_123_p47_loop_b_corpus_seeds_non_empty_zero_overlap),
        ("124. P47 MCP 擴充至 12 Tools 與 API 新增 3 端點契約", test_124_p47_mcp_12_tools_and_api_new_endpoints),
        ("125. P47 mode_bank / mode_search / mode_six_codes 全閉環與快取接線", test_125_p47_ui_bank_search_six_codes_full_wiring),
        ("126. P47 無截斷完整精讀版／弱點急救版雙欄學習式六法 PDF", test_126_p47_untruncated_study_pdf_full_and_weak_modes),
        ("127. P48 解除資源/PDF 截斷上限與 PPTX 投影片＋備忘稿抽取", test_127_p48_data_integrator_unlimited_and_pptx_support),
        ("128. P48 線上 DB 與 50 列抽檢表淨空假判決 LLM Prompt（0 殘留）", test_128_p48_zero_synthetic_prompts_in_live_db_and_audit_50),
        ("129. P48 fact_reasoner 60 秒 stat() 節流與 512 LRU 快取", test_129_p48_fact_reasoner_stat_throttle_and_lru),
        ("130. P48 斷點續跑批次 OCR 管線（Mock 端對端＋FTS5 寫入）", test_130_p48_batch_ocr_pipeline_mock_and_graceful_fallback),
        ("131. P48 六法未 OCR 櫃與開發者總管批次 OCR UI 接線", test_131_p48_ui_batch_ocr_wiring),
        ("132. P49 Track 1 精煉實務洞察 (>=5,000/零不受理誤標違憲/釋813日期)", test_132_p49_track1_refined_judgment_insights),
        ("133. P49 Track 2 筆記 OCR FTS 7詞命中、1:1索引與96項清單", test_133_p49_track2_ocr_fts_and_manifest),
        ("134. P49 Track 3 評分模板2,870筆、涉民法修正與紅筆表", test_134_p49_track3_rubrics_intl_private_law_and_mode_eval),
        ("135. P49 Track 4 SFT/DPO/GRPO部署(>10,000/100% grounded/零洩漏)", test_135_p49_track4_datasets_deployed_and_zero_overlap),
        ("136. P49 Track 5 體系樹500筆、MCP 13工具、API與SSD鏡像>=512MB", test_136_p49_track5_systree_mcp13_api_and_ssd_mirror),
        ("137. P50 Track 5 零empty_defense、native>=180與民1030-1項款正確", test_137_p50_track5_zero_empty_defense_and_1030_1_parser),
        ("138. P50 Track 4 DPO/GRPO多樣性、前綴去重、程序上限與純淨閘門", test_138_p50_track4_dpo_grpo_diversity_and_purity_gates),
        ("139. P50 Track 2 合併清單242筆(雙目錄)與8個新OCR詞FTS命中", test_139_p50_track2_merged_manifest_and_8_new_ocr_hits),
        ("140. P50 Track 1(native>=250)與Track 3(native>=220)擴編驗證", test_140_p50_track1_and_track3_native_llm_expansion),
        ("141. P50 common_utils 7工具別名、p49_panels拆分與單連線批次查詢", test_141_p50_common_utils_wiring_panels_and_batch_query),
    ]

    print("=" * 74)
    print(f"LawExamData Full Audit Patch v7.0 — {len(checks)}-Test Automated Report")
    print("=" * 74)
    passed = 0
    total_t0 = time.perf_counter()

    for name, fn in checks:
        t0 = time.perf_counter()
        try:
            fn()
            dt = time.perf_counter() - t0
            print(f"[PASS] {name} ({dt:.2f}s)")
            passed += 1
        except Exception as exc:
            dt = time.perf_counter() - t0
            print(f"[FAIL] {name} ({dt:.2f}s) -> {type(exc).__name__}: {exc}")

    total_dt = time.perf_counter() - total_t0
    print("=" * 74)
    print(f"Summary: {passed}/{len(checks)} PASSED in {total_dt:.2f}s")
    print("=" * 74)
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
