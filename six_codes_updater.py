# -*- coding: utf-8 -*-
"""
六法最新修法官方開放資料同步引擎 (Six Codes Amendment Updater Engine)
功能：
1. 直接對接法務部全國法規資料庫官方開放 API（https://law.moj.gov.tw/api/ch/law/json 與 ch/order/json）
   下載 ChLaw.json / ChOrder.json 並進行真實修法差異比對同步。
2. 嚴禁使用 LLM 臆測覆寫 core_exam_laws_articles.json；若離線或無法連線全國法規資料庫，明確回報錯誤。
3. 歷史修法紀錄持久化存檔（law_amendments_history.json），並支援 UpdateDate 增量比對。
"""
import logging
import io
import json
import os
import re
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List, Optional

from config import DATA_DIR, NATIONAL_LAWS_DIR

ARTICLES_PATH = Path(DATA_DIR) / "national_laws" / "core_exam_laws_articles.json"
AMENDMENTS_HISTORY_PATH = Path(DATA_DIR) / "national_laws" / "law_amendments_history.json"
MOJ_CHLAW_API_URL = "https://law.moj.gov.tw/api/ch/law/json"
MOJ_CHORDER_API_URL = "https://law.moj.gov.tw/api/ch/order/json"
MOJ_CHLAW_ZIP_URL = MOJ_CHLAW_API_URL  # 向下相容別名
MOJ_SEARCH_URL = "https://law.moj.gov.tw/Law/LawSearchLaw.aspx"

# 已知重大修法參考索引（經全國法規資料庫核實官方原文；僅作離線參考，絕不覆寫主法條庫）
LANDMARK_RECENT_AMENDMENTS: Dict[str, Dict[str, Any]] = {
    "證券交易法": {
        "law_name": "證券交易法",
        "latest_amendment_date": "民國 112 年 05 月 10 日修正，113 年 05 月 10 日施行",
        "summary": "大量持股申報門檻由 10% 調降至 5%；強化獨立董事職能與裁罰額度。",
        "amended_articles": [
            {
                "article_no": "第 43-1 條",
                "article_no_clean": "43-1",
                "new_content": (
                    "任何人單獨或與他人共同取得任一公開發行公司已發行股份總額超過百分之五之股份者，"
                    "應向主管機關申報及公告；申報事項如有變動時，亦同。"
                    "有關申報取得股份之股數、目的、資金來源、變動事項、公告、期限及其他應遵行事項之辦法，由主管機關定之。"
                ),
                "amendment_reason": "為落實公司股權透明度，將大量持股申報門檻由百分之十調降至百分之五。",
                "exam_points": "【司律二試商事法熱點】：共同取得人實質認定標準、5% 大量申報時點與變動申報義務。",
            }
        ],
    },
    "刑法": {
        "law_name": "刑法",
        "latest_amendment_date": "民國 112 年 02 月 08 日增訂公布",
        "summary": "增訂第二十八章之一「妨害性隱私及不實性影像罪章」，防制未經同意攝錄及散布性影像。",
        "amended_articles": [
            {
                "article_no": "第 319-1 條",
                "article_no_clean": "319-1",
                "new_content": (
                    "未經他人同意，無故以照相、錄影、電磁紀錄或其他科技方法攝錄其性影像者，處三年以下有期徒刑。\n"
                    "意圖營利供給場所、工具或設備，便利他人為前項之行為者，處五年以下有期徒刑，得併科五十萬元以下罰金。\n"
                    "意圖營利、散布、播送、公然陳列或以他法供人觀覽，而犯第一項之罪者，依前項規定處斷。\n"
                    "前三項之未遂犯罰之。"
                ),
                "amendment_reason": "為保障個人性自主權與性隱私權，針對未經同意攝錄性影像行為增訂獨立處罰構成要件及營利加重。",
                "exam_points": "【刑法各論高頻爭點】：性影像定義（刑法第10條第8項）、與第315條之1窺視竊錄罪之競合、未遂犯處罰。",
            },
            {
                "article_no": "第 319-3 條",
                "article_no_clean": "319-3",
                "new_content": (
                    "未經他人同意，無故重製、散布、播送、交付、公然陳列，或以他法供人觀覽其性影像者，處五年以下有期徒刑，得併科五十萬元以下罰金。\n"
                    "犯前項之罪，其性影像係第三百十九條之一第一項至第三項攝錄之內容者，處六月以上五年以下有期徒刑，得併科五十萬元以下罰金。\n"
                    "犯第一項之罪，其性影像係前條第一項至第三項攝錄之內容者，處一年以上七年以下有期徒刑，得併科七十萬元以下罰金。\n"
                    "意圖營利而犯前三項之罪者，依各該項之規定，加重其刑至二分之一。販賣前三項性影像者，亦同。\n"
                    "前四項之未遂犯罰之。"
                ),
                "amendment_reason": "遏止未經同意散布私密性影像，並依性影像原始取得方式（偷拍或強暴脅迫）及營利販賣分層加重法定刑。",
                "exam_points": "【刑法與科技法學】：第1項至第3項分層加重結構、意圖營利加重至二分之一、網路轉傳與未遂認定。",
            },
        ],
    },
    "民法": {
        "law_name": "民法",
        "latest_amendment_date": "民國 110 年 01 月 13 日修正，112 年 01 月 01 日施行",
        "summary": "成年年齡調降為 18 歲；男女最低結婚年齡一律調整為 18 歲；修正剩餘財產分配請求權審酌事由。",
        "amended_articles": [
            {
                "article_no": "第 12 條",
                "article_no_clean": "12",
                "new_content": "滿十八歲為成年。",
                "amendment_reason": "將滿二十歲為成年調降為滿十八歲。",
                "exam_points": "【民總行為能力核心】：18 歲完全行為能力與代理權授與。",
            },
            {
                "article_no": "第 980 條",
                "article_no_clean": "980",
                "new_content": "男女未滿十八歲者，不得結婚。",
                "amendment_reason": "統一男女最低結婚年齡為 18 歲。",
                "exam_points": "【身分法結婚要件】：未滿 18 歲結婚之效力（民法第989條得撤銷）。",
            },
            {
                "article_no": "第 1030-1 條",
                "article_no_clean": "1030-1",
                "new_content": (
                    "法定財產制關係消滅時，夫或妻現存之婚後財產，扣除婚姻關係存續所負債務後，如有剩餘，其雙方剩餘財產之差額，應平均分配。"
                    "但下列財產不在此限：一、因繼承或其他無償取得之財產。二、慰撫金。\n"
                    "夫妻之一方對於婚姻生活無貢獻或協力，或有其他情事，致平均分配有失公平者，法院得調整或免除其分配額。\n"
                    "法院為前項裁判時，應綜合衡酌夫妻婚姻存續期間之家事勞動、子女照顧養育、對家庭付出之整體協力狀況、共同生活及分居時間之久暫、婚後財產取得時間、雙方之經濟能力等因素。"
                ),
                "amendment_reason": "明定法院調整或免除剩餘財產分配之具體客觀審酌標準。",
                "exam_points": "【身分法必考最高頻爭點】：第 1030-1 條第 2、3 項家事勞動價值衡量與分配額調整。",
            },
        ],
    },
    "公司法": {
        "law_name": "公司法",
        "latest_amendment_date": "民國 110 年 12 月 29 日修正公布",
        "summary": "放寬非公開發行公司召開視訊股東會之法源依據。",
        "amended_articles": [
            {
                "article_no": "第 172-2 條",
                "article_no_clean": "172-2",
                "new_content": (
                    "公司章程得訂明股東會開會時，以視訊會議或其他經中央主管機關公告之方式為之。\n"
                    "因天災、事變或其他不可抗力情事，中央主管機關得公告公司在一定期間內，得不經章程訂明，以視訊會議或其公告之方式開會。"
                ),
                "amendment_reason": "引進視訊股東會常態化與例外公告授權機制。",
                "exam_points": "【公司法股東會召集程序】：視訊會議要件與撤銷決議之關聯。",
            }
        ],
    },
}


def _safe_mkdir(p: Path) -> None:
    try:
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, OSError):
        pass


def load_amendments_history() -> List[Dict[str, Any]]:
    """載入歷史修法更新紀錄"""
    if AMENDMENTS_HISTORY_PATH.exists():
        try:
            with open(AMENDMENTS_HISTORY_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


def save_amendments_history(records: List[Dict[str, Any]]) -> None:
    """持久化保存修法紀錄（防護 Google Drive WinError 183）"""
    _safe_mkdir(AMENDMENTS_HISTORY_PATH.parent)
    try:
        with open(AMENDMENTS_HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump(records, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Failed to save amendments history: {e}")


def _clean_article_no(ano: str) -> str:
    return re.sub(r"[第條\s]", "", str(ano or "")).replace("之", "-")


def _parse_moj_bytes(raw_bytes: bytes) -> Dict[str, Any]:
    """同時相容法務部全國法規資料庫回傳之 ZIP 壓縮包或直接 JSON 串流。"""
    if raw_bytes[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            json_names = [n for n in zf.namelist() if n.lower().endswith(".json")]
            if not json_names:
                raise ValueError("官方壓縮包內找不到 JSON 檔案")
            with zf.open(json_names[0]) as jf:
                text = jf.read().decode("utf-8-sig", errors="replace")
                return json.loads(text)
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    return json.loads(text)


def _fetch_official_chlaw_json(timeout: int = 30, url: str = MOJ_CHLAW_API_URL) -> Dict[str, Any]:
    """連線法務部全國法規資料庫官方開放 API 下載並解析 ChLaw.json / ChOrder.json。"""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; LawExamData/3.0)",
            "Accept": "application/json, application/zip, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw_bytes = resp.read()
    return _parse_moj_bytes(raw_bytes)


def _find_law_in_chlaw_payload(payload: Dict[str, Any], law_name: str) -> Optional[Dict[str, Any]]:
    laws = payload.get("Laws") or payload.get("laws") or []
    clean_target = law_name.strip()
    aliases = {
        "刑法": "中華民國刑法",
        "憲法": "中華民國憲法",
    }
    target_names = [clean_target]
    if clean_target in aliases:
        target_names.append(aliases[clean_target])
    for item in laws:
        lname = str(item.get("LawName") or "").strip()
        if lname in target_names:
            return item
    return None


def update_law_amendments(law_name: str, force_ai_crawl: bool = False) -> Dict[str, Any]:
    """
    從法務部全國法規資料庫官方開放 API (https://law.moj.gov.tw/api/ch/law/json) 下載並比對指定法規之真實修正條文，
    僅於取得官方資料時才同步更新 core_exam_laws_articles.json。
    若離線或無法連線全國法規資料庫，明確回報錯誤，絕不以 AI 臆測覆寫法條庫。
    """
    _ = force_ai_crawl
    clean_name = (law_name or "").strip()
    if not clean_name:
        return {
            "success": False,
            "law_name": "",
            "status": "錯誤：未指定法規名稱",
            "error": "請提供欲同步之法規名稱。",
            "amended_count": 0,
            "articles_updated_count": 0,
            "amended_articles": [],
            "articles_details": [],
        }

    try:
        official_payload = _fetch_official_chlaw_json(timeout=25, url=MOJ_CHLAW_API_URL)
    except Exception as net_err:
        return {
            "success": False,
            "law_name": clean_name,
            "status": "連線全國法規資料庫失敗（無法取得官方修法資料，未改動本地法條庫）",
            "error": f"無法連線法務部全國法規資料庫開放 API ({MOJ_CHLAW_API_URL}): {net_err}",
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "latest_amendment_date": "",
            "summary": "離線或網路受限，無法取得官方修法資料；為確保法條真實性，已拒絕使用 AI 推論覆寫本地法條庫。",
            "amended_count": 0,
            "articles_updated_count": 0,
            "amended_articles": [],
            "articles_details": [],
            "official_url": f"{MOJ_SEARCH_URL}?keyword={urllib.parse.quote(clean_name)}",
        }

    dataset_update_date = str(official_payload.get("UpdateDate") or "").strip()
    official_law = _find_law_in_chlaw_payload(official_payload, clean_name)
    if not official_law:
        return {
            "success": False,
            "law_name": clean_name,
            "status": f"於全國法規資料庫查無《{clean_name}》",
            "error": f"官方 ChLaw.json 未找到法規：{clean_name}",
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "dataset_update_date": dataset_update_date,
            "amended_count": 0,
            "articles_updated_count": 0,
            "amended_articles": [],
            "articles_details": [],
        }

    mod_date = str(official_law.get("LawModifiedDate") or "").strip()
    official_articles = official_law.get("LawArticles") or []

    updated_articles_count = 0
    changed_details: List[Dict[str, Any]] = []
    target_articles_path = (
        ARTICLES_PATH if ARTICLES_PATH.exists() else (Path(NATIONAL_LAWS_DIR) / "core_exam_laws_articles.json")
    )

    if target_articles_path.exists():
        try:
            with open(target_articles_path, "r", encoding="utf-8") as f:
                local_articles = json.load(f)

            # 僅針對具非空條號的條文建立索引，嚴禁 (lname, "") 碰撞覆寫編章標題或無條號項目
            art_index_map: Dict[tuple, List[int]] = {}
            for idx, a in enumerate(local_articles):
                lname = str(a.get("law_name") or "").strip()
                c_no = str(a.get("article_no_clean") or _clean_article_no(a.get("article_no", ""))).strip()
                if lname and c_no:
                    art_index_map.setdefault((lname, c_no), []).append(idx)

            for off_art in official_articles:
                if off_art.get("ArticleType") and off_art.get("ArticleType") != "A":
                    continue
                raw_no = str(off_art.get("ArticleNo") or "").strip()
                off_content = str(off_art.get("ArticleContent") or "").strip()
                if not raw_no or not off_content:
                    continue
                c_no = _clean_article_no(raw_no).strip()
                if not c_no:
                    continue
                key = (clean_name, c_no)
                matched_indices = art_index_map.get(key)
                if matched_indices:
                    changed_this_art = False
                    for idx in matched_indices:
                        existing = local_articles[idx]
                        if str(existing.get("content") or "").strip() != off_content:
                            existing["content"] = off_content
                            existing["modified_date"] = mod_date
                            existing["is_latest_amendment"] = True
                            existing["source"] = "法務部全國法規資料庫官方開放 API (ChLaw.json)"
                            changed_this_art = True
                    if changed_this_art:
                        updated_articles_count += 1
                        changed_details.append({
                            "article_no": raw_no,
                            "article_no_clean": c_no,
                            "new_content": off_content,
                            "amendment_reason": f"依全國法規資料庫 {mod_date} 官方修正條文同步",
                            "exam_points": "",
                        })
                else:
                    new_entry = {
                        "law_name": clean_name,
                        "article_no": raw_no,
                        "article_no_clean": c_no,
                        "content": off_content,
                        "modified_date": mod_date,
                        "is_latest_amendment": True,
                        "source": "法務部全國法規資料庫官方開放 API (ChLaw.json)",
                    }
                    art_index_map.setdefault(key, []).append(len(local_articles))
                    local_articles.append(new_entry)
                    updated_articles_count += 1
                    changed_details.append({
                        "article_no": raw_no,
                        "article_no_clean": c_no,
                        "new_content": off_content,
                        "amendment_reason": f"依全國法規資料庫 {mod_date} 官方增訂條文同步",
                        "exam_points": "",
                    })

            if updated_articles_count > 0:
                payload_str = json.dumps(local_articles, ensure_ascii=False, indent=2)
                tmp_path = target_articles_path.with_name(f"{target_articles_path.name}.tmp")
                try:
                    tmp_path.write_text(payload_str, encoding="utf-8")
                    os.replace(str(tmp_path), str(target_articles_path))
                except (PermissionError, OSError):
                    target_articles_path.write_text(payload_str, encoding="utf-8")
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                try:
                    from six_codes_engine import clear_six_codes_cache
                    clear_six_codes_cache()
                except Exception as _exc:
                    logging.getLogger(__name__).debug("suppressed: %s", _exc)
        except Exception as e:
            return {
                "success": False,
                "law_name": clean_name,
                "status": f"比對更新本地法條庫時發生異常: {e}",
                "error": str(e),
                "amended_count": 0,
                "articles_updated_count": 0,
                "amended_articles": [],
                "articles_details": [],
            }

    log_entry = {
        "success": True,
        "law_name": clean_name,
        "status": f"已自法務部全國法規資料庫同步比對（更新 {updated_articles_count} 條）",
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "dataset_update_date": dataset_update_date,
        "latest_amendment_date": mod_date,
        "summary": f"已比對官方《{official_law.get('LawName', clean_name)}》（最新修正日期：{mod_date or '未標示'}），同步差異條文共 {updated_articles_count} 條。",
        "amended_count": updated_articles_count,
        "amended_articles": changed_details,
        "articles_updated_count": updated_articles_count,
        "articles_details": changed_details,
    }
    history = load_amendments_history()
    history.insert(0, log_entry)
    save_amendments_history(history[:50])
    return log_entry


def main() -> None:
    """統一法規同步 CLI 入口（整合 ingest_national_laws 與單法差異比對更新）。"""
    import argparse
    parser = argparse.ArgumentParser(description="全國法規資料庫與智慧六法統一同步工具")
    parser.add_argument("--ingest-national", action="store_true", help="執行全量全國法規資料庫下載入庫 (ingest_national_laws)")
    parser.add_argument("--law", type=str, default="", help="指定單一法規名稱執行差異比對更新（例如：民法）")
    args = parser.parse_args()
    if args.ingest_national:
        from ingest_national_laws import main as _ingest_nat_main
        _ingest_nat_main()
        return
    if args.law:
        print(update_law_amendments(args.law))
        return
    parser.print_help()


if __name__ == "__main__":
    main()
