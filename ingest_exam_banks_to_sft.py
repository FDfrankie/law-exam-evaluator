"""
國家考試與頂尖法研所真題題庫 SFT 訓練資料蒸餾引擎 (Ingest Exam Banks to SFT)
1. 完整蒸餾《司律一試行政法 300 題全真模擬題庫暨詳解》（300 題完整解析、選項對比與實務見解）
2. 完整蒸餾臺大法研所、臺大轉學考、考選部司法官律師等 127 份歷年真題與申論實例試題
3. 輸出高品質、標準化之 instruction / input / output SFT 訓練語料
"""
import logging
import os
import sys
import json
import re
import hashlib
import shutil
from pathlib import Path
from typing import List, Dict, Any

# Windows 終端編碼防護
if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception as _exc:
        logging.getLogger(__name__).debug("suppressed: %s", _exc)

from config import DATA_DIR

RAW_EXAMS_DIR = Path(DATA_DIR) / "raw_exams"
TRAINING_DIR = Path(DATA_DIR) / "training_data"


def _safe_mkdir(path: Path) -> None:
    """Safely create directory, guarding against DriveFS FileExistsError/OSError."""
    try:
        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, OSError):
        pass


_safe_mkdir(TRAINING_DIR)

MCQ_300_FILE = RAW_EXAMS_DIR / "admin_law_300_mcqs.json"
EXAMS_CATALOG_FILE = RAW_EXAMS_DIR / "exams_catalog.json"
OUT_SFT_FILE = TRAINING_DIR / "law_exam_exams_and_mcq_sft.jsonl"

try:
    from merge_all_sft_datasets import compute_text_hash as compute_hash
except Exception:
    def compute_hash(text: str) -> str:
        return hashlib.sha256(str(text or "").strip().encode("utf-8", errors="ignore")).hexdigest()

def process_300_mcqs() -> List[Dict[str, Any]]:
    """將 300 題司律一試行政法全真試題轉化為選擇題與推理 SFT 樣本"""
    samples = []
    if not MCQ_300_FILE.exists():
        print(f"  [警示] 找不到 300 題庫檔案: {MCQ_300_FILE}")
        return samples

    try:
        with open(MCQ_300_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"  [錯誤] 讀取 {MCQ_300_FILE} 失敗: {e}")
        return samples

    questions = data.get("questions", [])
    print(f"  正在處理司律一試行政法 300 題模擬題庫（共 {len(questions)} 題）...")

    for q in questions:
        q_no = q.get("question_no")
        cat = q.get("category", "行政法綜合題型")
        q_text = str(q.get("question") or "").strip()
        opts = q.get("options") if isinstance(q.get("options"), dict) else {}
        ans = str(q.get("answer") or "").strip().upper()
        exp = str(q.get("explanation") or "").strip()
        core_issue = str(q.get("core_issue") or "").strip()

        if not q_text or not opts or not ans or not exp:
            continue

        opts_formatted = "\n".join([f"({k}) {v}" for k, v in sorted(opts.items())])
        
        # 樣本 1: 選擇題作答、核心爭點識別與選項正誤全面析述
        prompt_input = (
            f"【考科類別】：司律一試 行政法（{cat}）\n"
            f"【案例事實與題目】：\n{q_text}\n\n"
            f"【選項】：\n{opts_formatted}"
        )

        output_text = (
            f"【正確解答】：({ans})\n\n"
            f"【核心考點與爭點定位】：\n{core_issue if core_issue else '本題涉及依法行政原則與行政行為之定性及法效性。'}\n\n"
            f"【逐項深度法理與判解剖析】：\n{exp}"
        )

        samples.append({
            "id": f"mcq_admin_law_{q_no}_{compute_hash(q_text)[:10]}",
            "source_type": "verified_bar_mcq_bank",
            "instruction": "你是一位具備多年命題閱卷經驗之台灣司法官律師考試閱卷委員。請針對以下【行政法】一試選擇題進行深度法律解析，說明正確選項之法規與實務裁定依據，並逐項析述各選項之適法性與違法瑕疵：",
            "input": prompt_input,
            "output": output_text
        })

    print(f"  └─ 成功生成 {len(samples)} 組司律一試選擇題 SFT 訓練樣本！")
    return samples

def process_exam_catalog() -> List[Dict[str, Any]]:
    """將具真實擬答/詳解之歷年法研所與國考題目拆解為 SFT 樣本（絕不填入罐頭範本）"""
    samples = []
    if not EXAMS_CATALOG_FILE.exists():
        print(f"  [警示] 找不到歷年真題目錄檔案: {EXAMS_CATALOG_FILE}")
        return samples

    try:
        with open(EXAMS_CATALOG_FILE, "r", encoding="utf-8") as f:
            catalog = json.load(f)
    except Exception as e:
        print(f"  [錯誤] 讀取 {EXAMS_CATALOG_FILE} 失敗: {e}")
        return samples

    print(f"  正在處理歷年法學真題目錄（共收錄 {len(catalog)} 份試卷）...")

    for exam in catalog:
        exam_id = exam.get("exam_id", "")
        yr = str(exam.get("year", ""))
        sch = exam.get("school", "")
        dept = exam.get("department", "")
        subj = exam.get("subject", "")
        cat = exam.get("category", "")
        exam_text = str(exam.get("exam_text") or "").strip()

        if (
            not exam_text
            or len(exam_text) < 60
            or "[試題掃描檔" in exam_text
            or "[PDF 解析警示" in exam_text
            or "詳細題庫資料已結構化存放在" in exam_text
            or (re.match(r"^【考選部\s*\d+\s*年國家考題】[：:]", exam_text) and len(exam_text) < 120)
        ):
            continue

        # 僅在資料本身附有實質參考擬答／解析時生成 SFT 樣本，嚴禁生成空泛罐頭範本
        verified_ans = str(
            exam.get("reference_answer")
            or exam.get("model_answer")
            or exam.get("explanation")
            or ""
        ).strip()
        if not verified_ans and ("【答案】" in exam_text or "【解析】" in exam_text):
            ans_match = re.split(r"(?=【答案】|【解析】)", exam_text, maxsplit=1)
            if len(ans_match) == 2 and len(ans_match[1].strip()) >= 40:
                q_only = ans_match[0].strip()
                verified_ans = ans_match[1].strip()
                exam_text = q_only

        if len(verified_ans) < 40:
            continue

        sample_input = (
            f"【考試出處】：{sch} {dept} ({yr} 年度) ｜ 類別：{cat}\n"
            f"【考試科目】：{subj}\n\n"
            f"【案件事實與問題】：\n{exam_text[:3000]}"
        )
        samples.append({
            "id": f"past_exam_{compute_hash(exam_id + exam_text[:100])[:12]}",
            "source_type": "verified_past_bar_exam",
            "instruction": f"你是一位具備多年命題閱卷經驗之台灣司法官律師考試閱卷委員。請針對以下【{sch} {dept} {subj}】試題，依據嚴謹三段論法（爭點開標、大前提法規要件、實務判解學說對比、小前提案例涵攝）提出標準答題架構與完整解析：",
            "input": sample_input,
            "output": verified_ans[:4000]
        })

    print(f"  └─ 成功生成 {len(samples)} 組附真實詳解之歷年考題 SFT 訓練樣本！")
    return samples

def ingest_all_exams_and_mcqs():
    print("=" * 75)
    print("  開始執行：國家考試與法研所真題題庫 SFT 資料蒸餾管道")
    print("=" * 75)

    all_samples = []
    seen_hashes = set()

    # 1. 處理 300 題一試行政法全真題目
    mcq_samples = process_300_mcqs()
    for s in mcq_samples:
        h = compute_hash(s["instruction"] + s["input"])
        if h not in seen_hashes:
            seen_hashes.add(h)
            all_samples.append(s)

    # 2. 處理 127 份歷年法研所與國考真題試卷
    exam_samples = process_exam_catalog()
    for s in exam_samples:
        h = compute_hash(s["instruction"] + s["input"])
        if h not in seen_hashes:
            seen_hashes.add(h)
            all_samples.append(s)

    # 3. 原子性寫入專屬 SFT 檔案（含 DriveFS 備援）
    _safe_mkdir(OUT_SFT_FILE.parent)
    tmp_out = OUT_SFT_FILE.with_name(f".{OUT_SFT_FILE.name}.{os.getpid()}.tmp")
    try:
        with open(tmp_out, "w", encoding="utf-8") as f:
            for item in all_samples:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        try:
            os.replace(str(tmp_out), str(OUT_SFT_FILE))
        except OSError:
            shutil.copyfile(str(tmp_out), str(OUT_SFT_FILE))
    finally:
        try:
            tmp_out.unlink(missing_ok=True)
        except OSError:
            pass

    size_mb = OUT_SFT_FILE.stat().st_size / (1024 * 1024)
    print("\n" + "=" * 75)
    print(f"  [蒸餾完成] 題庫 SFT 樣本總計：{len(all_samples):,} 組！")
    print(f"  輸出檔案：{OUT_SFT_FILE} ({size_mb:.2f} MB)")
    print("=" * 75)

if __name__ == "__main__":
    ingest_all_exams_and_mcqs()
