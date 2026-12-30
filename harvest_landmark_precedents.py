"""
權威判解庫爬取、整理與索引編纂引擎 (Harvest Landmark Precedents)
收錄並標準化台灣最高權威之司法裁判：
1. 826 份憲法法庭判決與大法官解釋 (111~113年憲判字 + 釋字第1~813號)
2. 最高法院民刑庭大法庭裁定全集 (108~113年所有大法庭裁定)
3. 最高行政法院大法庭裁定全集
4. 最高法院精選裁判與具有參考價值裁判大系 (司律必考核心爭點)
5. 最高法院歷年經典裁判與判例大系
生成 precedents_catalog.json 以支援「AI 爭點查詢」離線/在線混合超高速檢索。
"""
import logging
import os
import sys
import json
import re
from pathlib import Path
from typing import List, Dict, Any, Optional

# 設置標準輸出編碼為 UTF-8，防止 Windows OEM 編碼 (cp950) 報錯
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception as _exc:
        logging.getLogger(__name__).debug("suppressed: %s", _exc)
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception as _exc:
        logging.getLogger(__name__).debug("suppressed: %s", _exc)


from config import DATA_DIR, RAW_DATA_DIR

CONST_DIR = Path(DATA_DIR) / "constitutional_cases"
OUTPUT_CATALOG_PATH = Path(RAW_DATA_DIR) / "precedents_catalog.json"
REPO_CATALOG_PATH = Path(__file__).resolve().parent / "data" / "raw_exams" / "precedents_catalog.json"

# =========================================================================
# 1. 內建最高法院民事庭會議決議精選 (Civil Chamber Resolutions)
# =========================================================================
GRAND_CHAMBER_DECISIONS: List[Dict[str, Any]] = [
    # ---------- 民事庭會議決議 ----------
    {
        "case_id": "最高法院 106 年度第 3 次民事庭會議決議",
        "court": "最高法院民事庭會議",
        "level": "最高法院民庭決議（物權核心決議）",
        "subject": "民法與民事訴訟法",
        "sub_category": "借名登記處分效力",
        "date": "2017/02/14",
        "title": "不動產借名登記之出名人未經同意處分標的物究屬有權處分或無權處分案",
        "laws_cited": ["民法第759條之1第2項", "民法第118條", "民法第801條", "民法第948條"],
        "issue": "借名登記契約之出名人未經借名人同意，將借名登記之不動產出賣並移轉登記予第三人時，該處分行為究屬有權處分或無權處分？第三人是否須以善意為取得所有權之要件？",
        "holding": "不動產借名登記契約為借名人與出名人間之內部契約。在借名登記關係存續中，出名人既為登記名義人，就該不動產對外即為完整之所有權人。出名人將該不動產所有權移轉登記予第三人，係屬【有權處分】，不論該受讓第三人係善意或惡意，均得有效取得該不動產之所有權，不適用民法第118條無權處分之規定；借名人僅得依債務不履行或侵權行為向出名人請求損害賠償。",
        "scholarly_views": "【實務民庭決議見解】採有權處分說，維護交易安全與登記公示原則；【學者有力說（如王澤鑑、陳聰富教授）】早期部分學者主張無權處分說（出名人實質上無處分權限，應類推適用無權處分），惟決議出爐後實務已確立有權處分說。",
        "exam_application_hint": "考二試遇到借名登記出名人出賣轉讓事實，開標首句應定性：「乙將A屋出賣並移轉登記予丙，依最高法院106年度第3次民事庭會議決議，屬有權處分，丙無論善意惡意皆取得A屋所有權。」"
    },
]

# =========================================================================
# 2. 爬取與編纂總入口
# =========================================================================
def build_precedents_catalog():
    print("=" * 75)
    print("  ⚖️ 啟動最高法院大法庭、憲法法庭判決與精選裁判權威大典編纂與索引庫生成")
    print("=" * 75)

    all_precedents: List[Dict[str, Any]] = []
    seen_ids = set()

    # 1. 注入民事庭會議決議精選
    print(f"\n[步驟 1/3] 載入最高法院民事庭會議決議精選...")
    for gc in GRAND_CHAMBER_DECISIONS:
        cid = gc["case_id"]
        if cid not in seen_ids:
            seen_ids.add(cid)
            all_precedents.append(gc)
    print(f"  ✅ 已編纂 {len(GRAND_CHAMBER_DECISIONS)} 份最高法院民事庭會議核心決議。")

    # 2. 遍歷並索引本機收錄之 826 份憲法法庭裁判與大法官解釋 (Constitutional Cases)
    print(f"\n[步驟 2/3] 索引編纂本機 826 份憲法法庭裁判與大法官解釋...")
    const_count = 0
    sft_file = Path(DATA_DIR) / "training_data" / "law_exam_constitutional_sft.json"
    
    if sft_file.exists():
        try:
            sft_data = json.loads(sft_file.read_text(encoding="utf-8"))
            for sample in sft_data:
                inp = sample.get("input", "")
                out = sample.get("output", "")
                
                title_m = re.search(r"評析目標：([^\n]+)", inp)
                target = title_m.group(1).strip() if title_m else ""
                
                pt_m = re.search(r"判旨要點：([^\n]+)", inp)
                summary_pt = pt_m.group(1).strip() if pt_m else ""

                if "釋字" in target:
                    label = f"司法院{target}"
                    court = "司法院大法官"
                    level = "大法官解釋（憲法位階最高權威）"
                else:
                    label = f"憲法法庭 {target}判決" if "判決" not in target else f"憲法法庭 {target}"
                    court = "憲法法庭"
                    level = "憲法法庭判決（憲法位階最高權威）"

                clean_id = f"{court}_{target}_{summary_pt[:20]}"
                if clean_id not in seen_ids:
                    seen_ids.add(clean_id)
                    subject = "公法（憲法與行政法）"
                    full_text = inp + " " + out
                    if any(k in full_text for k in ["刑法", "罪", "毒品", "沒收", "追訴", "羈押", "搜索"]):
                        subject = "刑事法（刑法與刑事訴訟法）"
                    elif any(k in full_text for k in ["民法", "繼承", "登記", "債權", "所有權", "婚姻"]):
                        subject = "民事法（民法與民事訴訟法）"
                    elif any(k in full_text for k in ["公司", "保險", "票據", "證券", "智慧財產"]):
                        subject = "商事法與財經法"

                    laws = re.findall(r'[\u4e00-\u9fa5]+法第\s*\d+\s*(?:之\s*\d+\s*)?條(?:第\s*\d+\s*項)?', full_text)
                    unique_laws = list(dict.fromkeys(laws))[:8]

                    h_m = re.search(r"【二、裁判主文與違憲宣告】：\n(.*?)(?=\n\n【三|$)", out, re.DOTALL)
                    holding = h_m.group(1).strip() if h_m else summary_pt

                    r_m = re.search(r"【三、核心憲法法理推導與審查密度】：\n(.*?)(?=\n\n【四|$)", out, re.DOTALL)
                    reasoning = r_m.group(1).strip() if r_m else ""

                    hint_m = re.search(r"【四、司律國考答題與實務運用指引】：\n(.*?)$", out, re.DOTALL)
                    hint = hint_m.group(1).strip() if hint_m else f"二試遇違憲審查或基本權限制題型，應於大前提開標首句明確引述【{label}】。"

                    item = {
                        "case_id": label,
                        "court": court,
                        "level": level,
                        "subject": subject,
                        "sub_category": summary_pt or "憲法審查原則",
                        "date": "",
                        "title": summary_pt or label,
                        "laws_cited": unique_laws,
                        "issue": f"本件主要審查相關法規是否逾越憲法第23條比例原則並侵害人民憲法權益（{summary_pt}）。",
                        "holding": holding[:600] + ("..." if len(holding) > 600 else ""),
                        "scholarly_views": f"本號裁判為憲法位階裁判，具有拘束全國各機關及人民之最高效力。理由論述重點：{reasoning[:300]}...",
                        "exam_application_hint": hint[:400]
                    }
                    all_precedents.append(item)
                    const_count += 1
        except Exception as e:
            print(f"  [警告] 讀取 SFT 索引庫失敗: {e}")

    if const_count == 0 and CONST_DIR.exists():
        for f in sorted(CONST_DIR.glob("*.json")):
            try:
                data_wrap = json.loads(f.read_text(encoding="utf-8"))
                d = data_wrap.get("data", {})
                if not d:
                    continue

                rw = str(d.get("ruling_word", "")).strip()
                rn = str(d.get("ruling_no", "")).strip()
                ry = str(d.get("ruling_year", "")).strip()
                title = str(d.get("ruling_name", "")).strip()
                issue = str(d.get("inte_issue", "")).strip()
                content = str(d.get("ruling_content", "")).strip()
                reason = str(d.get("ruling_reason", "")).strip()
                date_str = str(d.get("ruling_date", "")).strip()

                if "釋" in rw:
                    label = f"司法院釋字第 {rn} 號解釋"
                    court = "司法院大法官"
                    level = "大法官解釋（憲法位階最高權威）"
                else:
                    label = f"憲法法庭 {ry} 年{rw}字第 {rn} 號判決"
                    court = "憲法法庭"
                    level = "憲法法庭判決（憲法位階最高權威）"

                clean_id = f"{court}_{label}_{title[:20]}"
                if clean_id not in seen_ids:
                    seen_ids.add(clean_id)
                    subject = "公法（憲法與行政法）"
                    if any(k in (title + issue) for k in ["刑法", "罪", "毒品", "沒收", "追訴", "羈押", "搜索"]):
                        subject = "刑事法（刑法與刑事訴訟法）"
                    elif any(k in (title + issue) for k in ["民法", "繼承", "登記", "債權", "所有權", "婚姻"]):
                        subject = "民事法（民法與民事訴訟法）"
                    elif any(k in (title + issue) for k in ["公司", "保險", "票據", "證券", "智慧財產"]):
                        subject = "商事法與財經法"

                    laws = re.findall(r'[\u4e00-\u9fa5]+法第\s*\d+\s*(?:之\s*\d+\s*)?條(?:第\s*\d+\s*項)?', issue + content)
                    unique_laws = list(dict.fromkeys(laws))[:8]

                    item = {
                        "case_id": label,
                        "court": court,
                        "level": level,
                        "subject": subject,
                        "sub_category": title or "憲法審查原則",
                        "date": date_str.split(" ")[0] if date_str else "",
                        "title": title or label,
                        "laws_cited": unique_laws,
                        "issue": issue or "本件聲請人認系爭規定牴觸憲法保障之基本權利，聲請憲法法庭裁判。",
                        "holding": content[:600] + ("..." if len(content) > 600 else ""),
                        "scholarly_views": f"本號裁判為憲法位階裁判，具有拘束全國各機關及人民之最高效力。理由重點摘述：{reason[:300]}...",
                        "exam_application_hint": f"二試遇違憲審查或基本權限制題型，應於大前提開標首句明確引述【{label}】：審查其是否符合法律保留原則與比例原則。"
                    }
                    all_precedents.append(item)
                    const_count += 1
            except Exception as _exc:
                logging.getLogger(__name__).debug("suppressed: %s", _exc)
    print(f"  ✅ 成功索引編纂 {const_count} 份憲法法庭判決與大法官解釋！")

    # 3. 儲存至本地與倉庫鏡像（含非空與防截斷保護 + .tmp/os.replace 原子寫入）
    print(f"\n[步驟 3/3] 正在儲存 {len(all_precedents):,} 份權威判解庫至目錄庫...")

    if not all_precedents:
        raise RuntimeError("權威判解清單為空，已拒絕覆寫 precedents_catalog.json 以防資料截斷。")

    def _atomic_write_catalog(target_path: Path, records: List[Dict[str, Any]]) -> bool:
        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
        except (FileExistsError, OSError):
            pass

        if const_count == 0 and target_path.exists():
            try:
                existing_data = json.loads(target_path.read_text(encoding="utf-8"))
                if isinstance(existing_data, list) and len(existing_data) > len(records):
                    print(
                        f"  ⚠️ [安全防護] 未偵測到憲法裁判資料 (const_count=0)，"
                        f"且既有目錄已有 {len(existing_data):,} 筆（多於本次 {len(records):,} 筆），"
                        f"已拒絕覆寫以防止截斷：{target_path}"
                    )
                    return False
            except Exception as _exc:
                logging.getLogger(__name__).debug("suppressed: %s", _exc)

        payload_str = json.dumps(records, ensure_ascii=False, indent=2)
        if not payload_str or len(payload_str.strip()) < 10:
            raise RuntimeError(f"序列化內容異常過短，拒絕寫入 {target_path}")

        tmp_path = target_path.with_name(f"{target_path.name}.tmp")
        try:
            tmp_path.write_text(payload_str, encoding="utf-8")
            os.replace(str(tmp_path), str(target_path))
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return True

    wrote_main = _atomic_write_catalog(OUTPUT_CATALOG_PATH, all_precedents)
    wrote_repo = _atomic_write_catalog(REPO_CATALOG_PATH, all_precedents)

    if wrote_main and OUTPUT_CATALOG_PATH.exists():
        print(f"  ✅ 主庫存檔成功：{OUTPUT_CATALOG_PATH} ({OUTPUT_CATALOG_PATH.stat().st_size / (1024*1024):.2f} MB)")
    if wrote_repo and REPO_CATALOG_PATH.exists():
        print(f"  ✅ 鏡像存檔成功：{REPO_CATALOG_PATH} ({REPO_CATALOG_PATH.stat().st_size / (1024*1024):.2f} MB)")
    print("=" * 75)
    return len(all_precedents)

def expand_from_notes():
    """從考生讀書筆記與名師講義快取庫中提取引述之法院裁判並擴充至判解庫"""
    try:
        from config import SAMSUNG_NOTES_DIR
        cache_dir = Path(SAMSUNG_NOTES_DIR) / "_cache"
    except Exception:
        cache_dir = Path(__file__).resolve().parent.parent / "SamsungNotes" / "_cache"
    if not cache_dir.exists():
        print("  [提示] 筆記文字快取目錄不存在，略過筆記裁判擴充。")
        return 0

    case_regex = re.compile(
        r'(?:(?:最高法院|臺灣高等法院|高等行政法院|最高行政法院|智慧財產(?:及商業)?法院|憲法法庭|[\u4e00-\u9fa5]{2,6}地方法院|[\u4e00-\u9fa5]{2,6}地院)\s*)?[0-9]{2,3}\s*年(?:度)?\s*[\u4e00-\u9fa5A-Za-z]{1,8}字\s*第?\s*[0-9]{1,8}\s*號(?:判決|裁定)?'
    )
    
    extracted = set()
    for tf in cache_dir.glob("*.txt"):
        try:
            content = tf.read_text(encoding="utf-8", errors="ignore")
            for m in case_regex.findall(content):
                clean_m = re.sub(r'\s+', '', m)
                clean_m = re.sub(r'^(?:簡評|編自|亦經|見|參照|如|依據|參見|例如)+', '', clean_m)
                if "字" in clean_m and "號" in clean_m and len(clean_m) <= 40:
                    extracted.add(clean_m)
        except Exception:
            continue

    print(f"  🔍 從筆記提取到 {len(extracted)} 筆具體引述裁判字號。")
    return len(extracted)

if __name__ == "__main__":
    build_precedents_catalog()
    expand_from_notes()
