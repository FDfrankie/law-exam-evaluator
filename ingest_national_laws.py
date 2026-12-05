"""
National Laws and Regulations Ingestion Engine
Downloads and extracts the entire Republic of China (Taiwan) National Laws Database
directly from the Ministry of Justice (MOJ) Open Data API.
Outputs to: data/national_laws/
"""
import os
import sys
import json
import re
import shutil
import zipfile
import urllib3
import requests
from pathlib import Path

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from config import DATA_DIR, safe_requests_get

OUTPUT_DIR = Path(DATA_DIR) / "national_laws"


def _safe_mkdir(path: Path) -> None:
    """Safely create directory, guarding against DriveFS FileExistsError/OSError."""
    try:
        if not path.exists():
            path.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, OSError):
        pass


_safe_mkdir(OUTPUT_DIR)

CH_LAW_URL = "https://law.moj.gov.tw/api/ch/law/json"
CH_ORDER_URL = "https://law.moj.gov.tw/api/ch/order/json"

def download_and_extract(url: str, name: str) -> Path:
    print(f"[DOWNLOADING] {name} from {url}...")
    zip_path = OUTPUT_DIR / f"{name}.zip"
    
    # Download with safe TLS verification and fallback
    r = safe_requests_get(url, stream=True, timeout=60)
    r.raise_for_status()
    total_bytes = 0
    with open(zip_path, "wb") as f:
        for chunk in r.iter_content(chunk_size=1024 * 1024):
            if chunk:
                f.write(chunk)
                total_bytes += len(chunk)
    
    print(f"  [SAVED] {name}.zip ({total_bytes / (1024*1024):.2f} MB)")
    
    # Safe Extract (prevent Zip Slip, symlinks, and Zip Bomb)
    base_dir = OUTPUT_DIR.resolve()
    max_total_bytes = 512 * 1024 * 1024  # 512 MB cap
    extracted_files = []
    total_extracted = 0
    with zipfile.ZipFile(zip_path, 'r') as z:
        for info in z.infolist():
            member_name = info.filename
            # Reject symlinks (Unix mode 0o120000)
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                raise ValueError(f"Unsafe symlink in zip archive: {member_name}")
            target_path = (base_dir / member_name).resolve()
            if not target_path.is_relative_to(base_dir):
                raise ValueError(f"Zip Slip path traversal detected: {member_name}")
            total_extracted += info.file_size
            if total_extracted > max_total_bytes:
                raise ValueError(f"Archive exceeds safe extraction limit ({max_total_bytes} bytes)")
            if info.is_dir():
                target_path.mkdir(parents=True, exist_ok=True)
            else:
                target_path.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info, 'r') as src_f, open(target_path, 'wb') as dst_f:
                    shutil.copyfileobj(src_f, dst_f)
            extracted_files.append(member_name)
        print(f"  [EXTRACTED] {extracted_files}")
    
    # Clean up zip
    if zip_path.exists():
        zip_path.unlink()
        
    return OUTPUT_DIR / extracted_files[0]

def inspect_and_index():
    ch_law_file = OUTPUT_DIR / "ChLaw.json"
    if not ch_law_file.exists():
        ch_law_file = download_and_extract(CH_LAW_URL, "ChLaw")
    
    print("\n[INDEXING] Loading national laws...")
    with open(ch_law_file, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    
    laws = data.get("Laws", [])
    print(f"  Total National Laws: {len(laws)}")
    
    # Sample inspection
    total_articles = 0
    categories = {}
    for law in laws:
        law_name = law.get("LawName", "")
        law_category = law.get("LawCategory", "")
        categories[law_category] = categories.get(law_category, 0) + 1
        articles = law.get("LawArticles", [])
        total_articles += len(articles)
        
    print(f"  Total Statutory Articles across all laws: {total_articles}")
    print(f"  Total Categories: {len(categories)}")
    
    # Create an index of core bar exam subjects
    core_subjects = [
        "民法", "刑法", "民事訴訟法", "刑事訴訟法", "中華民國憲法", "行政程序法", "行政訴訟法",
        "公司法", "證券交易法", "保險法", "票據法", "勞動基準法", "著作權法", "專利法", "商標法",
        "營業秘密法", "公平交易法", "消費者保護法", "國民法官法", "涉外民事法律適用法"
    ]
    
    found_core = []
    for law in laws:
        for cs in core_subjects:
            if cs in law.get("LawName", ""):
                found_core.append({
                    "name": law.get("LawName"),
                    "articles_count": len(law.get("LawArticles", [])),
                    "category": law.get("LawCategory"),
                    "last_modified": law.get("LawModifiedDate")
                })
                break
                
    print(f"  Found {len(found_core)} core examination statutes.")
    
    # Save a summary index
    summary_path = OUTPUT_DIR / "national_laws_summary.json"
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump({
            "total_laws": len(laws),
            "total_articles": total_articles,
            "core_exam_laws": found_core
        }, f, ensure_ascii=False, indent=2)
        
    print(f"  Summary saved to {summary_path}")

CORE_EXAM_KEYWORDS = [
    "民法", "刑法", "民事訴訟法", "刑事訴訟法", "憲法", "行政程序法", "行政訴訟法", "行政罰法",
    "訴願法", "國家賠償法", "公司法", "證券交易法", "保險法", "票據法", "銀行法", "消費者保護法",
    "金融消費者保護法", "海商法", "勞動基準法", "勞動事件法", "工會法", "勞工保險條例", "全民健康保險法",
    "稅捐稽徵法", "所得稅法", "加值型及非加值型營業稅法", "納稅者權利保護法", "涉外民事法律適用法",
    "著作權法", "專利法", "商標法", "公平交易法", "營業秘密法", "國民法官法", "家事事件法",
    "強制執行法", "少年事件處理法", "土地法"
]

def build_corpus():
    """解析 ChLaw.json 與 ChOrder.json 提取核心考點條文與 SFT 樣本"""
    ch_law_path = OUTPUT_DIR / "ChLaw.json"
    ch_order_path = OUTPUT_DIR / "ChOrder.json"
    training_dir = Path(DATA_DIR) / "training_data"
    _safe_mkdir(training_dir)

    if not ch_law_path.exists():
        print(f"[提示] 下載最新法規庫...")
        download_and_extract(CH_LAW_URL, "ChLaw")
    if not ch_order_path.exists():
        download_and_extract(CH_ORDER_URL, "ChOrder")

    print("\n[STEP 1/3] 解析 ChLaw.json (全國法律條文)...")
    with open(ch_law_path, "r", encoding="utf-8-sig") as f:
        statutes_data = json.load(f)
    statutes = statutes_data.get("Laws", [])

    core_exam_articles = []
    for law in statutes:
        law_name = law.get("LawName", "")
        law_category = law.get("LawCategory", "")
        pcode = law.get("PCode", "")
        articles = law.get("LawArticles", [])
        is_core = any(k in law_name for k in CORE_EXAM_KEYWORDS)

        for art in articles:
            art_no = art.get("ArticleNo", "")
            art_content = art.get("ArticleContent", "")
            if not art_content:
                continue
            clean_content = re.sub(r'[\r\n\t]+', '\n', art_content).strip()
            item = {
                "law_name": law_name,
                "category": law_category,
                "pcode": pcode,
                "article_no": art_no,
                "content": clean_content,
                "type": "statute"
            }
            if is_core:
                core_exam_articles.append(item)

    core_corpus_path = OUTPUT_DIR / "core_exam_laws_articles.json"
    with open(core_corpus_path, "w", encoding="utf-8") as f:
        json.dump(core_exam_articles, f, ensure_ascii=False, indent=2)
    print(f"  [完成] 核心司律考科條文庫已儲存: {core_corpus_path} ({len(core_exam_articles)} 條)")
    return len(core_exam_articles)

def main() -> int:
    """執行全國法規資料庫下載、解壓、索引建置與司律核心條文庫編譯。"""
    download_and_extract(CH_LAW_URL, "ChLaw")
    download_and_extract(CH_ORDER_URL, "ChOrder")
    inspect_and_index()
    return build_corpus()


if __name__ == "__main__":
    main()
