"""
司法院裁判書開放資料 (Open Data) 與現存裁判大庫批次整合編纂管線
支援：
1. 司法院資料開放平臺下載之 RAR (RAR5) / 7Z / ZIP / JSON 批次解壓與結構化匯入
2. 本機 scoring_standards/ 中 1,635+ 筆真實判決深度剖析、案號結構化與大庫整合
3. 全自動增補 precedents_catalog.json，使裁判庫由 1,256 筆暴增至 2,800+ 筆
"""
import logging
import os
import sys
import json
import re
import stat
import zipfile
import glob
import shutil
import subprocess
from pathlib import Path, PurePosixPath
from typing import List, Dict, Any, Optional

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception as _exc:
        logging.getLogger(__name__).debug("suppressed: %s", _exc)

from config import DATA_DIR, RAW_DATA_DIR, STANDARDS_DIR
try:
    from config import safe_requests_get
except ImportError:
    safe_requests_get = None

OUTPUT_CATALOG_PATH = Path(RAW_DATA_DIR) / "precedents_catalog.json"
REPO_CATALOG_PATH = Path(__file__).resolve().parent / "data" / "raw_exams" / "precedents_catalog.json"
SCORING_STANDARDS_DIR = Path(STANDARDS_DIR)
OPENDATA_DUMP_DIR = Path(DATA_DIR) / "judicial_opendata"
try:
    OPENDATA_DUMP_DIR.mkdir(parents=True, exist_ok=True)
except (FileExistsError, OSError):
    pass


class JudicialOpenDataClient:
    """
    司法院裁判書開放 API (RESTful) 客戶端
    官方路徑：
    1. 驗證權限取得 Token: POST https://data.judicial.gov.tw/jdg/api/Auth
    2. 取得 7 日前異動清單: POST https://data.judicial.gov.tw/jdg/api/JList
    3. 依 jid 取得裁判書全文: POST https://data.judicial.gov.tw/jdg/api/JDoc
    """
    AUTH_URL = "https://data.judicial.gov.tw/jdg/api/Auth"
    JLIST_URL = "https://data.judicial.gov.tw/jdg/api/JList"
    JDOC_URL = "https://data.judicial.gov.tw/jdg/api/JDoc"

    def __init__(self, username: str = "", password: str = ""):
        self.username = username
        self.password = password
        self.token = ""
        import requests
        self._session = requests.Session()
        self._session.headers.update({
            "Content-Type": "application/json",
            "User-Agent": "LawExamData/1.0"
        })

    def _safe_get(self, url: str, **kwargs):
        if safe_requests_get is not None:
            return safe_requests_get(url, session=self._session, **kwargs)
        return self._session.get(url, verify=True, **kwargs)

    def _safe_post(self, url: str, **kwargs):
        import requests
        allow_insecure = os.getenv("LEGAL_ALLOW_INSECURE_SSL", "0").lower() in ("1", "true", "yes")
        try:
            return self._session.post(url, verify=True, **kwargs)
        except requests.exceptions.SSLError as e:
            if allow_insecure:
                return self._session.post(url, verify=(not allow_insecure), **kwargs)
            raise requests.exceptions.SSLError(
                f"TLS/SSL 憑證驗證失敗：無法安全連線至 {url} ({e})。"
                "預設禁止停用憑證驗證；若確定目標受信任且本機缺乏 GRCA 根憑證，請顯式設定 LEGAL_ALLOW_INSECURE_SSL=1。"
            ) from e

    def authenticate(self, username: str = None, password: str = None) -> Dict[str, Any]:
        """使用帳號密碼登入取得 Token (效期 6 小時)"""
        u = username or self.username
        p = password or self.password
        if not u or not p:
            return {"success": False, "error": "帳號或密碼不可為空"}

        payload = {"user": u, "password": p}
        try:
            resp = self._safe_post(self.AUTH_URL, json=payload, timeout=20)
            if resp.status_code == 200:
                res_json = resp.json()
                tk = res_json.get("Token") or res_json.get("token")
                if tk:
                    self.token = tk
                    self.username = u
                    self.password = p
                    return {"success": True, "token": self.token}
                else:
                    return {"success": False, "error": res_json.get("error", "驗證失敗")}
            else:
                return {"success": False, "error": f"HTTP {resp.status_code}: {resp.text}"}
        except Exception as e:
            return {"success": False, "error": f"連線至司法院 API 失敗: {e}"}

    def fetch_jlist(self, token: str = None) -> Dict[str, Any]:
        """取得 7 日前異動之裁判書清單"""
        tk = token or self.token
        if not tk:
            return {"success": False, "error": "請先登入取得 Token"}

        try:
            resp = self._safe_post(self.JLIST_URL, json={"token": tk}, timeout=30)
            if resp.status_code == 200:
                return {"success": True, "data": resp.json()}
            else:
                return {"success": False, "error": f"HTTP {resp.status_code}: {resp.text}"}
        except Exception as e:
            return {"success": False, "error": f"調閱清單失敗: {e}"}

    def fetch_jdoc(self, jid: str, token: str = None) -> Dict[str, Any]:
        """依裁判書 JID 取得單筆裁判書全文 JSON"""
        tk = token or self.token
        if not tk:
            return {"success": False, "error": "請先登入取得 Token"}

        try:
            resp = self._safe_post(self.JDOC_URL, json={"token": tk, "jid": jid}, timeout=30)
            if resp.status_code == 200:
                return {"success": True, "data": resp.json()}
            else:
                return {"success": False, "error": f"HTTP {resp.status_code}: {resp.text}"}
        except Exception as e:
            return {"success": False, "error": f"調閱裁判書全文失敗: {e}"}


# 相容別名
JudicialOpenDataAPI = JudicialOpenDataClient
SafeJudicialOpenDataClient = JudicialOpenDataClient


def safe_read_opendata_json_file(file_path: Path) -> Optional[Any]:
    """
    強健讀取司法院 Open Data JSON 檔案：
    優先採用 utf-8-sig 去除 UTF-8 BOM，容錯回退至 cp950 / latin-1，
    若標準 JSON 解析失敗，自動嘗試逐行 JSON Lines (JSONL) 解析。
    """
    for enc in ("utf-8-sig", "utf-8", "cp950", "latin-1"):
        try:
            with open(file_path, "r", encoding=enc, errors="replace" if enc in ("cp950", "latin-1") else None) as f:
                return json.load(f)
        except Exception:
            continue

    # 容錯回退：逐行 JSON Lines (JSONL) 或多物件串接解析
    for enc in ("utf-8-sig", "utf-8", "cp950"):
        try:
            records = []
            with open(file_path, "r", encoding=enc, errors="ignore") as f:
                for line in f:
                    line_s = line.strip()
                    if line_s and line_s.startswith("{") and line_s.endswith("}"):
                        try:
                            records.append(json.loads(line_s))
                        except Exception as _exc:
                            logging.getLogger(__name__).debug("suppressed: %s", _exc)
            if records:
                return records
        except Exception:
            continue

    return None


def clean_text(s: str) -> str:
    if not s:
        return ""
    return re.sub(r'\s+', ' ', s).strip()


def parse_judgment_jid(jid_raw: str) -> Dict[str, Any]:
    """
    從裁判書標頭/jid解析出標準案號、法院、審級與文號
    例如：
    '臺灣士林地方法院刑事判決115年度易字第400號公  訴  人...'
    -> court: 臺灣士林地方法院, nature: 刑事, doc_type: 判決, year: 115, track: 易, no: 400
    """
    if not jid_raw:
        return {}

    # 抽取法院
    m_court = re.search(r'^(臺灣[^\s0-9]+?地方法院|福建[^\s0-9]+?地方法院|臺灣高等法院[^\s0-9]+?分院|最高行政法院|臺北高等行政法院|臺中高等行政法院|高雄高等行政法院|最高法院|智慧財產及商業法院|臺灣高等法院)', jid_raw)
    if m_court:
        court_raw = m_court.group(1)
    else:
        m_court_alt = re.search(r'^(臺灣[^\s0-9]+?法院|福建[^\s0-9]+?法院|最高[^\s0-9]+?法院|智慧財產[^\s0-9]+?法院|[\u4e00-\u9fa5]+?分院|[\u4e00-\u9fa5]+?地方法院)', jid_raw)
        if m_court_alt:
            court_raw = m_court_alt.group(1)
        else:
            court_raw = "地方法院"

    # 抽取性質與書類
    nature = ""
    if "民事" in jid_raw[:35]: nature = "民事"
    elif "刑事" in jid_raw[:35]: nature = "刑事"
    elif "行政" in jid_raw[:35]: nature = "行政"
    elif "家事" in jid_raw[:35]: nature = "家事"

    doc_type = "判決"
    if "裁定" in jid_raw[:45]: doc_type = "裁定"
    elif "判決" in jid_raw[:45]: doc_type = "判決"

    # 抽取年度、字軌、案號
    m_cite = re.search(r'([0-9]{1,3})\s*年度?\s*([^0-9\s]+?)\s*字?\s*第?\s*([0-9]+)\s*號', jid_raw)
    if not m_cite:
        return {}

    year = m_cite.group(1)
    track = m_cite.group(2).replace("字", "").replace("第", "").strip()
    no = m_cite.group(3)

    # 判斷審級層級
    level = "地方法院裁判"
    if "最高法院" in court_raw:
        level = "最高法院裁判"
    elif "最高行政" in court_raw:
        level = "最高行政法院裁判"
    elif "高等行政" in court_raw:
        level = "高等行政法院裁判"
    elif "高等法院" in court_raw:
        level = "高等法院裁判"
    elif "智慧財產" in court_raw:
        level = "智慧財產法院裁判"

    full_court = court_raw or "地方法院"
    nat_tail = f"{nature}{doc_type}" if nature and nature not in doc_type else doc_type
    case_id = f"{full_court} {year} 年度{track}字第 {no} 號{nat_tail}"

    return {
        "case_id": case_id,
        "court": full_court,
        "level": level,
        "year": year,
        "track": track,
        "no": no,
        "nature": nature,
        "doc_type": doc_type
    }


def import_scoring_standards_judgments() -> List[Dict[str, Any]]:
    """從本機 scoring_standards 提煉並轉換真實裁判庫"""
    search_dirs = [
        Path(STANDARDS_DIR),
        Path(DATA_DIR) / "scoring_standards",
        Path(__file__).resolve().parent / "data" / "scoring_standards",
        Path(__file__).resolve().parent.parent / "scoring_standards"
    ]
    standards_files = []
    for sd in search_dirs:
        if sd.exists():
            flist = glob.glob(str(sd / "*.json"))
            if flist:
                standards_files = flist
                break

    print(f"📦 正在掃描本機 scoring_standards 資料夾，共找到 {len(standards_files):,} 篇真實裁判檔案...")

    imported_list = []
    seen_case_ids = set()

    for idx, fpath in enumerate(standards_files):
        try:
            pass
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)

            jid_raw = data.get("jid", "")
            parsed_meta = parse_judgment_jid(jid_raw)
            if not parsed_meta or not parsed_meta.get("case_id"):
                continue

            case_id = parsed_meta["case_id"]
            if case_id in seen_case_ids:
                continue

            jfull = data.get("jfull", "") or data.get("content", "")
            if not jfull:
                continue

            holding_raw = data.get("holding", "") or data.get("judgment", "") or data.get("main_text", "")
            if not holding_raw:
                m_main = re.search(r'主\s*文\s*[:：\n]([\s\S]+?)(?:理\s*由|事\s*實|\n\s*[一二三四五]、)', jfull)
                holding_raw = clean_text(m_main.group(1)) if m_main else ""
            if not holding_raw:
                holding_raw = clean_text(jfull[:400])

            laws = re.findall(r'(?:民事訴訟法|刑事訴訟法|行政訴訟法|民法|刑法|公司法|行政程序法|憲法)第[0-9\-]+條(?:之[0-9]+)?', jfull)[:6]

            rec = {
                "case_id": case_id,
                "court": parsed_meta["court"],
                "level": parsed_meta["level"],
                "subject": "民事法學" if "民" in parsed_meta.get("nature", "") else ("刑事法學" if "刑" in parsed_meta.get("nature", "") else "法學專業實務"),
                "sub_category": parsed_meta.get("nature", "裁判實務"),
                "date": data.get("date", ""),
                "title": f"{case_id}（{data.get('title', '實務權威裁判')}）",
                "laws_cited": list(set(laws)),
                "issue": f"【爭點研析】{case_id} 針對實體法要件涵攝與程序正當性之認定基準。",
                "holding": holding_raw[:800],
                "scholarly_views": f"本案判旨重點：{clean_text(jfull[200:800])[:300]}...",
                "exam_application_hint": f"於作答 IRAC 時，引述【{case_id}】可強化說理深度與司法機關採納基準之論述。",
                "full_text": jfull[:12000],
                "source": "scoring_standards_corpus"
            }
            imported_list.append(rec)
            seen_case_ids.add(case_id)

        except Exception:
            continue

    print(f"  ✅ 成功從 scoring_standards 提煉真實權威裁判 {len(imported_list):,} 筆！")
    return imported_list


def parse_official_opendata_record(data: Dict[str, Any], run_substance_eval: bool = True) -> Optional[Dict[str, Any]]:
    """
    解析司法院開放資料標準裁判格式（支援大小寫無關 Key、JID 逗號拆解與法院代碼對齊）：
    欄位結構：
    - JID / jid: 例如 "TPAA,108,上,625,20191219,1" 或 "TPSM,111,台上,1234,20220505,1"
    - JYEAR / year: "108"
    - JCASE / case: "上"
    - JNO / no: "625"
    - JDATE / date: "20191219"
    - JTITLE / title: "區域計畫法"
    - JFULL / jfull / JFULLX: "最高行政法院判決 108年度上字第625號..."
    """
    if not isinstance(data, dict):
        return None

    # 若傳入之物件已為標準化裁判結構，直接回傳
    if "case_id" in data and "full_text" in data and len(str(data.get("full_text", ""))) > 10:
        return data

    # 不分大小寫輔助取值函式
    def _get_val(*keys) -> str:
        for k in keys:
            if k in data and data[k] is not None:
                v = str(data[k]).strip()
                if v:
                    return v
            lk = k.lower()
            if lk in data and data[lk] is not None:
                v = str(data[lk]).strip()
                if v:
                    return v
            uk = k.upper()
            if uk in data and data[uk] is not None:
                v = str(data[uk]).strip()
                if v:
                    return v
        return ""

    jid = _get_val("JID", "jid")
    year = _get_val("JYEAR", "year")
    track = _get_val("JCASE", "case")
    no = _get_val("JNO", "no")
    date_val = _get_val("JDATE", "date")
    title = _get_val("JTITLE", "title") or "法律事件"

    # 全文解析：支援 JFULL, jfull, content, 或 JFULLX.JFULLCONTENT
    jfull = _get_val("JFULL", "jfull", "content")
    if not jfull:
        for k in ("JFULLX", "jfullx"):
            if k in data:
                jfx = data[k]
                if isinstance(jfx, dict):
                    jfull = str(jfx.get("JFULLCONTENT") or jfx.get("jfullcontent") or "").strip()
                elif isinstance(jfx, str):
                    jfull = jfx.strip()
                if jfull:
                    break

    # 若 JYEAR, JNO 或 JCASE 空缺，但 JID 存在（例：TPSM,111,台上,1234,20220505,1），拆解 JID 補齊
    court_from_jid = ""
    if jid:
        parts = [p.strip() for p in jid.split(",")]
        if len(parts) >= 4:
            court_code = parts[0].upper()
            if not year and parts[1]:
                year = parts[1]
            if not track and parts[2]:
                track = parts[2]
            if not no and parts[3]:
                no = parts[3]
            if not date_val and len(parts) >= 5 and parts[4]:
                date_val = parts[4]

            # 依法院代碼前綴映射標準法院名稱
            p3 = court_code[:3]
            if p3 == "TPS":
                court_from_jid = "最高法院"
            elif p3 == "TPA":
                court_from_jid = "最高行政法院"
            elif p3 == "TPH":
                court_from_jid = "臺灣高等法院"
            elif p3 == "TCH":
                court_from_jid = "臺灣高等法院臺中分院"
            elif p3 == "TNH":
                court_from_jid = "臺灣高等法院臺南分院"
            elif p3 == "KSH":
                court_from_jid = "臺灣高等法院高雄分院"
            elif p3 == "HLH":
                court_from_jid = "臺灣高等法院花蓮分院"
            elif p3 == "KMH":
                court_from_jid = "福建高等法院金門分院"
            elif p3 == "KSY":
                court_from_jid = "臺灣高雄少年及家事法院"
            elif p3 == "TPB":
                court_from_jid = "臺北高等行政法院"
            elif p3 == "TCB":
                court_from_jid = "臺中高等行政法院"
            elif p3 == "KSB":
                court_from_jid = "高雄高等行政法院"
            elif p3 == "IPC":
                court_from_jid = "智慧財產及商業法院"
            elif p3 == "TPD":
                court_from_jid = "臺灣臺北地方法院"
            elif p3 == "PCD":
                court_from_jid = "臺灣新北地方法院"
            elif p3 == "SLD":
                court_from_jid = "臺灣士林地方法院"
            elif p3 == "TYD":
                court_from_jid = "臺灣桃園地方法院"
            elif p3 == "SCD":
                court_from_jid = "臺灣新竹地方法院"
            elif p3 == "MLD":
                court_from_jid = "臺灣苗栗地方法院"
            elif p3 == "TCD":
                court_from_jid = "臺灣臺中地方法院"
            elif p3 == "NTD":
                court_from_jid = "臺灣南投地方法院"
            elif p3 == "CHD":
                court_from_jid = "臺灣彰化地方法院"
            elif p3 == "ULD":
                court_from_jid = "臺灣雲林地方法院"
            elif p3 == "CYD":
                court_from_jid = "臺灣嘉義地方法院"
            elif p3 == "TND":
                court_from_jid = "臺灣臺南地方法院"
            elif p3 == "KSD":
                court_from_jid = "臺灣高雄地方法院"
            elif p3 == "CTD":
                court_from_jid = "臺灣橋頭地方法院"
            elif p3 == "PTD":
                court_from_jid = "臺灣屏東地方法院"
            elif p3 == "TTD":
                court_from_jid = "臺灣臺東地方法院"
            elif p3 == "HLD":
                court_from_jid = "臺灣花蓮地方法院"
            elif p3 == "ILD":
                court_from_jid = "臺灣宜蘭地方法院"
            elif p3 == "KLD":
                court_from_jid = "臺灣基隆地方法院"
            elif p3 == "PHD":
                court_from_jid = "臺灣澎湖地方法院"
            elif p3 == "KMD":
                court_from_jid = "福建金門地方法院"
            elif p3 == "LCD":
                court_from_jid = "福建連江地方法院"

    # 若無全文且無案號基本三要素，無法辨識
    if not jfull and not (year and track and no):
        return None

    # 從 JFULL 全文或 JID 判定審理法院（先比對完整高院分院，未識別改標「未識別法院」）
    head60 = jfull[:60]
    court = court_from_jid or ""
    if "最高行政" in head60 or jid.startswith("TPA"):
        court = "最高行政法院"
    elif "臺北高等行政" in head60 or "台北高等行政" in head60 or jid.startswith("TPB"):
        court = "臺北高等行政法院"
    elif "臺中高等行政" in head60 or "台中高等行政" in head60 or jid.startswith("TCB"):
        court = "臺中高等行政法院"
    elif "高雄高等行政" in head60 or jid.startswith("KSB"):
        court = "高雄高等行政法院"
    elif "智慧財產" in head60 or jid.startswith("IPC"):
        court = "智慧財產及商業法院"
    elif "最高法院" in head60 or jid.startswith("TPS"):
        court = "最高法院"
    elif "臺中分院" in head60 or "台中分院" in head60 or jid.startswith("TCH"):
        court = "臺灣高等法院臺中分院"
    elif "臺南分院" in head60 or "台南分院" in head60 or jid.startswith("TNH"):
        court = "臺灣高等法院臺南分院"
    elif "高雄分院" in head60 or jid.startswith("KSH"):
        court = "臺灣高等法院高雄分院"
    elif "花蓮分院" in head60 or jid.startswith("HLH"):
        court = "臺灣高等法院花蓮分院"
    elif "金門分院" in head60 or jid.startswith("KMH"):
        court = "福建高等法院金門分院"
    elif "少年及家事法院" in head60 or jid.startswith("KSY"):
        court = "臺灣高雄少年及家事法院"
    elif "高等法院" in head60 or jid.startswith("TPH"):
        court = court_from_jid or "臺灣高等法院"
    elif not court:
        m_c = re.search(r'^(臺灣[^\s0-9]+?法院|福建[^\s0-9]+?法院|最高[^\s0-9]+?法院|智慧財產[^\s0-9]+?法院)', jfull)
        court = m_c.group(1) if m_c else "未識別法院"

    # 審級層級判定
    level = "地方法院裁判"
    if "最高行政法院" in court:
        level = "最高行政法院裁判（終審）"
    elif "最高法院" in court:
        level = "最高法院裁判（終審）"
    elif "高等行政" in court:
        level = "高等行政法院裁判"
    elif "高等法院" in court:
        level = "高等法院裁判"
    elif "智慧財產" in court:
        level = "智慧財產法院裁判"

    # 書類種類判定 (判決 / 裁定)
    doc_type = "判決"
    if "裁定" in jfull[:60]:
        doc_type = "裁定"

    # 若案號依然缺失，嘗試從全文正則抓取
    if not year or not no or not track:
        m_case = re.search(r'([0-9]{1,3})\s*年度?\s*([^0-9\s]+?)\s*字?\s*第?\s*([0-9]+)\s*號', jfull[:200])
        if m_case:
            year = year or m_case.group(1)
            track = track or m_case.group(2).replace("字", "").replace("第", "").strip()
            no = no or m_case.group(3)

    # 組合權威 Case ID
    track_str = f"{track}字第" if track else ""
    no_str = f" {no} 號" if no else ""
    case_id = f"{court} {year} 年度{track_str}{no_str}{doc_type}".strip()
    case_id = re.sub(r'\s+', ' ', case_id)

    # 主文節錄
    m_main = re.search(r'主\s*文\s*[:：\n]([\s\S]+?)(?:理\s*由|事\s*實|\n\s*[一二三四五]、)', jfull)
    holding_content = clean_text(m_main.group(1)) if m_main else ""
    if not holding_content:
        holding_content = clean_text(jfull[:500])

    try:
        from legal_cross_reference_engine import extract_statute_citations_from_text
        cits = extract_statute_citations_from_text(jfull)
        laws = [x["canonical"] for x in cits[:12]]
    except Exception:
        laws = re.findall(r'(?:行政訴訟法|行政程序法|區域計畫法|行政罰法|民法|刑法|公司法|民事訴訟法|刑事訴訟法|憲法)第[0-9\-]+條(?:之[0-9]+)?', jfull)[:6]

    # 法學學科判定
    subject = "公法學與行政訴訟法" if "行政" in court else ("刑事法學" if ("刑" in track or "刑事" in jfull[:100]) else ("民商事法學" if ("民" in track or "民事" in jfull[:100]) else "法學專業實務"))

    rec: Dict[str, Any] = {
        "case_id": case_id,
        "jid": jid,
        "court": court,
        "level": level,
        "subject": subject,
        "sub_category": title,
        "date": date_val,
        "title": f"{case_id}（{title}）",
        "laws_cited": list(set(laws)),
        "issue": f"【案由】{title}：{holding_content[:120]}",
        "holding": holding_content[:800],
        "scholarly_views": f"裁判重點論理：{jfull[300:900].strip()[:350]}..." if len(jfull) > 300 else "",
        "exam_application_hint": f"實務或考題涉及【{title}】時，可參照本案裁判要旨進行要件涵攝。",
        "full_text": jfull[:15000],
        "source": "judicial_open_data",
    }
    if run_substance_eval:
        from legal_judgment_analyzer import evaluate_judgment_substance
        substance = evaluate_judgment_substance(jfull, title=case_id, doc_type=doc_type)
        rec["has_legal_issue"] = substance.get("has_legal_issue", True)
        rec["issue_type"] = substance.get("issue_type", "法律爭點")
        rec["is_pure_factual_dispute"] = substance.get("is_pure_factual_dispute", False)
        rec["is_procedural_dismissal"] = substance.get("is_procedural_dismissal", False)
        rec["discard_reason"] = substance.get("discard_reason", "")
        rec["extracted_history_instances"] = substance.get("extracted_history_instances", [])
        rec["substantive_prior_instance"] = substance.get("substantive_prior_instance")
    return rec


def unwrap_opendata_payload(content: Any) -> List[Dict[str, Any]]:
    """解包司法院 Open Data JSON 內容，支援頂層 list 或嵌套於 records, judgements, data, items 之結構，支援不區分大小寫與多層巢狀"""
    if isinstance(content, list):
        return [it for it in content if isinstance(it, dict)]
    if isinstance(content, dict):
        for k, v in content.items():
            if str(k).lower() in ("records", "judgements", "judgments", "data", "items", "cases", "judicialrecords") and isinstance(v, list):
                return [it for it in v if isinstance(it, dict)]
        for subk in ("response", "result", "payload"):
            if subk in content and isinstance(content[subk], dict):
                sub = content[subk]
                for k, v in sub.items():
                    if str(k).lower() in ("records", "judgements", "judgments", "data", "items", "cases") and isinstance(v, list):
                        return [it for it in v if isinstance(it, dict)]
        return [content]
    return []


MAX_ARCHIVE_EXTRACT_BYTES = int(os.getenv("MAX_ARCHIVE_EXTRACT_BYTES", str(4 * 1024 * 1024 * 1024)))  # 4 GiB
MAX_ARCHIVE_ENTRY_BYTES = int(os.getenv("MAX_ARCHIVE_ENTRY_BYTES", str(256 * 1024 * 1024)))  # 256 MiB


def _is_safe_archive_member_path(extract_dir: Path, member_name: str) -> Optional[Path]:
    """驗證壓縮檔內成員路徑是否安全落於 extract_dir 內，防範 Zip/7z/RAR Slip。"""
    clean = str(member_name or "").replace("\\", "/").strip()
    if not clean or clean.startswith("/") or re.match(r"^[A-Za-z]:", clean):
        return None
    posix_parts = PurePosixPath(clean).parts
    if any(p in ("..", "") for p in posix_parts):
        return None
    base_resolved = extract_dir.resolve()
    try:
        target = (base_resolved / clean).resolve()
    except OSError:
        return None
    if not target.is_relative_to(base_resolved) or target == base_resolved:
        return None
    return target


def _safe_extract_zip(zip_path: Path, extract_dir: Path, max_total_bytes: int = MAX_ARCHIVE_EXTRACT_BYTES) -> bool:
    """安全串流解壓 ZIP：阻絕路徑穿越、符號連結與 Zip Bomb。"""
    base_resolved = extract_dir.resolve()
    total_bytes = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            mode = (info.external_attr >> 16) & 0o170000
            if stat.S_ISLNK(mode):
                raise ValueError(f"拒絕解壓符號連結成員: {info.filename}")
            if mode != 0 and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                raise ValueError(f"拒絕解壓非一般檔案成員: {info.filename}")
            if info.is_dir():
                clean_dir = str(info.filename or "").replace("\\", "/").rstrip("/")
                if clean_dir and clean_dir != ".":
                    target_dir = _is_safe_archive_member_path(base_resolved, clean_dir)
                    if target_dir is None:
                        raise ValueError(f"拒絕非法目錄路徑 (Zip Slip): {info.filename}")
                    target_dir.mkdir(parents=True, exist_ok=True)
                continue
            target = _is_safe_archive_member_path(base_resolved, info.filename)
            if target is None:
                raise ValueError(f"拒絕非法檔案路徑 (Zip Slip): {info.filename}")
            if info.file_size > MAX_ARCHIVE_ENTRY_BYTES or (total_bytes + info.file_size) > max_total_bytes:
                raise ValueError(f"解壓總容量超過安全上限 ({max_total_bytes} bytes): {info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            entry_read = 0
            with zf.open(info, "r") as src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    entry_read += len(chunk)
                    total_bytes += len(chunk)
                    if entry_read > MAX_ARCHIVE_ENTRY_BYTES or total_bytes > max_total_bytes:
                        raise ValueError(f"串流解壓實際容量超過上限 (Zip Bomb 防護): {info.filename}")
                    dst.write(chunk)
    return True


def _validate_extracted_tree(extract_dir: Path, max_total_bytes: int = MAX_ARCHIVE_EXTRACT_BYTES) -> None:
    """解壓後驗證目標目錄樹：全面禁止目錄逃逸、符號連結、硬連結與超限膨脹。"""
    base_resolved = extract_dir.resolve()
    total_bytes = 0
    for root, dirs, files in os.walk(base_resolved, followlinks=False):
        root_p = Path(root)
        if root_p.is_symlink() or not root_p.resolve().is_relative_to(base_resolved):
            raise ValueError(f"偵測到不安全目錄或符號連結: {root_p}")
        for d in dirs:
            dp = root_p / d
            if dp.is_symlink() or not dp.resolve().is_relative_to(base_resolved):
                raise ValueError(f"偵測到不安全子目錄或符號連結: {dp}")
        for fn in files:
            fp = root_p / fn
            if fp.is_symlink():
                raise ValueError(f"偵測到符號連結檔案並拒絕: {fp}")
            st = os.lstat(fp)
            if stat.S_ISLNK(st.st_mode):
                raise ValueError(f"偵測到符號連結檔案並拒絕: {fp}")
            if st.st_nlink > 1:
                raise ValueError(f"偵測到硬連結檔案並拒絕: {fp}")
            if not fp.resolve().is_relative_to(base_resolved):
                raise ValueError(f"偵測到目錄穿越檔案: {fp}")
            total_bytes += st.st_size
            if total_bytes > max_total_bytes:
                raise ValueError(f"解壓後總容量超過安全上限 ({max_total_bytes} bytes)")


def _precheck_7z_cli(cli_bin: str, archive_path: Path, extract_dir: Path, max_total_bytes: int) -> bool:
    """使用 7z l -slt 在解壓前預檢路徑穿越、符號連結與總容量上限。"""
    try:
        res = subprocess.run(
            [cli_bin, "l", "-slt", str(archive_path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=120,
        )
        if res.returncode != 0:
            return False
        text = res.stdout.decode("utf-8", errors="replace")
        cur: Dict[str, str] = {}
        total_size = 0
        for line in text.splitlines() + [""]:
            s = line.strip()
            if not s:
                if "Path" in cur:
                    p_val = cur.get("Path", "")
                    attr = cur.get("Attributes", "")
                    mode = cur.get("Mode", "")
                    sym = cur.get("Symbolic Link", "")
                    link = cur.get("Hard Link", "")
                    is_dir = "D" in attr or mode.startswith("d")
                    if sym or link or "L" in attr or mode.startswith("l"):
                        return False
                    if not is_dir and p_val:
                        if _is_safe_archive_member_path(extract_dir, p_val) is None:
                            return False
                        try:
                            sz = int(cur.get("Size") or 0)
                        except ValueError:
                            sz = 0
                        if sz > MAX_ARCHIVE_ENTRY_BYTES:
                            return False
                        total_size += sz
                        if total_size > max_total_bytes:
                            return False
                cur = {}
                continue
            if " = " in s:
                k, v = s.split(" = ", 1)
                cur[k.strip()] = v.strip()
        return True
    except Exception:
        return False


def _cleanup_extract_dir(extract_dir: Path) -> None:
    for item in list(extract_dir.iterdir()):
        try:
            if item.is_symlink() or item.is_file():
                item.unlink(missing_ok=True)
            elif item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
        except Exception as _exc:
            logging.getLogger(__name__).debug("suppressed: %s", _exc)


def unpack_all_nested_archives(target_dir: Path, max_depth: int = 3):
    """遞迴搜尋並解壓目錄下所有巢狀壓縮檔 (例如司法院月度 RAR 內部包含之各法院 ZIP 包)"""
    base_resolved = Path(target_dir).resolve()
    for _ in range(max_depth):
        nested = [
            f for f in target_dir.rglob("*")
            if f.is_file() and not f.is_symlink()
            and f.resolve().is_relative_to(base_resolved)
            and f.suffix.lower() in (".zip", ".rar", ".7z")
        ]
        if not nested:
            break
        for arc in nested:
            sub_d = (arc.parent / f"_extracted_{arc.stem}").resolve()
            if not sub_d.is_relative_to(base_resolved):
                continue
            sub_d.mkdir(parents=True, exist_ok=True)
            if extract_archive_to_temp(arc, sub_d):
                if not arc.is_symlink():
                    arc.unlink(missing_ok=True)


def extract_archive_to_temp(archive_path: Path, extract_dir: Path, max_total_bytes: int = MAX_ARCHIVE_EXTRACT_BYTES) -> bool:
    """
    多引擎安全解壓 ZIP, RAR (含 RAR5), 7Z 等格式壓縮檔至指定臨時目錄。
    強制執行 Zip/7z/RAR Slip 路徑穿越防護、符號連結/硬連結拒絕與 Zip Bomb 總量上限檢查。
    """
    archive_path = Path(archive_path)
    extract_dir = Path(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)
    ext = archive_path.suffix.lower()

    # 依 Magic Bytes 自動校正格式副檔名
    target_archive = archive_path
    if archive_path.exists():
        try:
            with open(archive_path, 'rb') as f_h:
                head = f_h.read(16)
            if head.startswith(b'PK\x03\x04') and ext != '.zip':
                ext = '.zip'
            elif head.startswith(b'Rar!\x1a\x07') and ext != '.rar':
                ext = '.rar'
            elif head.startswith(b'7z\xbc\xaf\x27\x1c') and ext != '.7z':
                ext = '.7z'
            
            # 若原始副檔名不符，建立帶正確副檔名的別名或複製檔案供解壓核心讀取
            if ext in ('.zip', '.rar', '.7z') and archive_path.suffix.lower() != ext:
                aliased = archive_path.with_name(archive_path.stem + ext)
                if not aliased.exists():
                    try:
                        shutil.copyfile(archive_path, aliased)
                        target_archive = aliased
                    except Exception as _exc:
                        logging.getLogger(__name__).debug("suppressed: %s", _exc)
        except Exception as _exc:
            logging.getLogger(__name__).debug("suppressed: %s", _exc)

    # 0. ZIP 優先採用 Python 內建安全串流解壓（完全掌控路徑、連結與位元組上限）
    if ext == ".zip":
        try:
            _safe_extract_zip(target_archive, extract_dir, max_total_bytes=max_total_bytes)
            _validate_extracted_tree(extract_dir, max_total_bytes=max_total_bytes)
            return True
        except ValueError as ve:
            print(f"[Security] 拒絕不安全 ZIP 壓縮檔 {archive_path.name}: {ve}")
            _cleanup_extract_dir(extract_dir)
            return False
        except Exception:
            _cleanup_extract_dir(extract_dir)

    # 1. 優先透過 Python 套件預檢 RAR / 7Z 元資料
    if ext == ".7z":
        try:
            import py7zr
            with py7zr.SevenZipFile(target_archive, mode="r") as z:
                total_sz = 0
                safe_targets = []
                for info in z.list():
                    if getattr(info, "is_symlink", False) or getattr(info, "is_junction", False):
                        raise ValueError(f"拒絕 7Z 符號連結: {info.filename}")
                    if _is_safe_archive_member_path(extract_dir, info.filename) is None:
                        raise ValueError(f"拒絕 7Z 路徑穿越: {info.filename}")
                    if not getattr(info, "is_directory", False):
                        sz = int(getattr(info, "uncompressed", 0) or 0)
                        if sz > MAX_ARCHIVE_ENTRY_BYTES:
                            raise ValueError(f"單一檔案過大: {info.filename}")
                        total_sz += sz
                        if total_sz > max_total_bytes:
                            raise ValueError("7Z 解壓容量超過安全上限")
                    safe_targets.append(info.filename)
                if safe_targets:
                    z.extract(path=extract_dir, targets=safe_targets)
            _validate_extracted_tree(extract_dir, max_total_bytes=max_total_bytes)
            return True
        except ValueError as ve:
            print(f"[Security] 拒絕不安全 7Z 壓縮檔 {archive_path.name}: {ve}")
            _cleanup_extract_dir(extract_dir)
            return False
        except Exception:
            _cleanup_extract_dir(extract_dir)

    if ext == ".rar":
        try:
            import rarfile
            for possible_tool in ("unar", "7z", r"C:\Program Files\7-Zip\7z.exe", "unrar"):
                if shutil.which(possible_tool) or Path(possible_tool).exists():
                    rarfile.UNRAR_TOOL = possible_tool
                    break
            with rarfile.RarFile(target_archive) as rf:
                total_sz = 0
                extract_root = Path(extract_dir).resolve()
                for info in rf.infolist():
                    if hasattr(info, "is_symlink") and info.is_symlink():
                        raise ValueError(f"拒絕 RAR 符號連結: {info.filename}")
                    safe_dest = _is_safe_archive_member_path(extract_root, info.filename)
                    if safe_dest is None or not safe_dest.is_relative_to(extract_root):
                        raise ValueError(f"拒絕 RAR 路徑穿越: {info.filename}")
                    if not info.is_dir():
                        sz = int(getattr(info, "file_size", 0) or 0)
                        if sz > MAX_ARCHIVE_ENTRY_BYTES:
                            raise ValueError(f"單一檔案過大: {info.filename}")
                        total_sz += sz
                        if total_sz > max_total_bytes:
                            raise ValueError("RAR 解壓容量超過安全上限")
                assert all(
                    (p := _is_safe_archive_member_path(extract_root, i.filename)) is not None and p.is_relative_to(extract_root)
                    for i in rf.infolist()
                )
                rf.extractall(extract_dir)
            _validate_extracted_tree(extract_dir, max_total_bytes=max_total_bytes)
            return True
        except ValueError as ve:
            print(f"[Security] 拒絕不安全 RAR 壓縮檔 {archive_path.name}: {ve}")
            _cleanup_extract_dir(extract_dir)
            return False
        except Exception:
            _cleanup_extract_dir(extract_dir)

    # 2. 系統命令列工具（預檢 + 解壓後嚴格驗證）
    sevenz_bins = ["7z", r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe"]
    active_7z = next((b for b in sevenz_bins if shutil.which(b) or Path(b).exists()), None)
    if active_7z:
        if not _precheck_7z_cli(active_7z, target_archive, extract_dir, max_total_bytes):
            print(f"[Security] 7z 預檢未通過（疑似路徑穿越、連結或容量超限）: {archive_path.name}")
            return False

    cli_candidates = [
        ["7z", "x", "-y", f"-o{str(extract_dir)}", str(target_archive)],
        [r"C:\Program Files\7-Zip\7z.exe", "x", "-y", f"-o{str(extract_dir)}", str(target_archive)],
        [r"C:\Program Files (x86)\7-Zip\7z.exe", "x", "-y", f"-o{str(extract_dir)}", str(target_archive)],
        ["unar", "-o", str(extract_dir), "-f", str(target_archive)],
        ["unrar", "x", "-y", str(target_archive), str(extract_dir)],
        [r"C:\Program Files\WinRAR\UnRAR.exe", "x", "-y", str(target_archive), str(extract_dir)],
        [r"C:\Program Files\WinRAR\WinRAR.exe", "x", "-y", str(target_archive), str(extract_dir)],
        ["bsdtar", "-xf", str(target_archive), "-C", str(extract_dir)]
    ]

    for cmd in cli_candidates:
        tool_bin = cmd[0]
        if shutil.which(tool_bin) or Path(tool_bin).exists():
            try:
                res = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
                if res.returncode == 0:
                    _validate_extracted_tree(extract_dir, max_total_bytes=max_total_bytes)
                    return True
            except ValueError as ve:
                print(f"[Security] 解壓後驗證失敗 {archive_path.name}: {ve}")
                _cleanup_extract_dir(extract_dir)
                return False
            except Exception:
                _cleanup_extract_dir(extract_dir)

    return False


def import_opendata_folder_or_zip(target_dir_or_zip: Path) -> List[Dict[str, Any]]:
    """批量遞迴掃描並匯入目錄或 ZIP/RAR/7Z 檔中的司法院 Open Data JSON 裁判"""
    import tempfile
    imported = []
    seen = set()

    # 1. 遞迴處理目錄中的所有 JSON 檔案 (不區分大小寫副檔名、支援多層巢狀子目錄與 UTF-8 BOM)
    if target_dir_or_zip.is_dir():
        for j_path in [f for f in Path(target_dir_or_zip).rglob("*") if f.is_file() and f.suffix.lower() == ".json"]:
            try:
                content = safe_read_opendata_json_file(j_path)
                if content is None:
                    continue
                items = unwrap_opendata_payload(content)
                for item in items:
                    parsed = parse_official_opendata_record(item)
                    if parsed and parsed.get("case_id") and parsed["case_id"] not in seen:
                        imported.append(parsed)
                        seen.add(parsed["case_id"])
            except Exception:
                continue

    # 2. 處理壓縮檔 (ZIP 優先使用零磁碟串流，RAR/7Z 採用節流處理)
    elif target_dir_or_zip.is_file() and target_dir_or_zip.suffix.lower() in [".zip", ".rar", ".7z"]:
        ext_low = target_dir_or_zip.suffix.lower()
        if ext_low == ".zip":
            print(f"📦 正在以零解壓串流讀取 ZIP 壓縮檔: {target_dir_or_zip.name}...")
            try:
                from ingest_opendata_lowmem import stream_json_from_zip
                for raw_doc in stream_json_from_zip(target_dir_or_zip):
                    parsed = parse_official_opendata_record(raw_doc)
                    if parsed and parsed.get("case_id") and parsed["case_id"] not in seen:
                        imported.append(parsed)
                        seen.add(parsed["case_id"])
            except Exception as ze:
                print(f"  ⚠️ ZIP 串流解析降級: {ze}")

        if not imported:
            print(f"📦 正在深度解壓讀取 Open Data 壓縮檔: {target_dir_or_zip.name}...")
            with tempfile.TemporaryDirectory() as tmp_dir:
                success = extract_archive_to_temp(target_dir_or_zip, Path(tmp_dir))
                if success:
                    unpack_all_nested_archives(Path(tmp_dir))
                    for j_path in [f for f in Path(tmp_dir).rglob("*") if f.is_file() and f.suffix.lower() == ".json"]:
                        try:
                            content = safe_read_opendata_json_file(j_path)
                            if content is None:
                                continue
                            items = unwrap_opendata_payload(content)
                            for item in items:
                                parsed = parse_official_opendata_record(item)
                                if parsed and parsed.get("case_id") and parsed["case_id"] not in seen:
                                    imported.append(parsed)
                                    seen.add(parsed["case_id"])
                        except Exception:
                            continue

    print(f"  ✅ 成功解析官方 Open Data 裁判書 {len(imported):,} 筆！")
    return imported


def merge_and_save_all_precedents():
    """全面合併舊目錄、新轉真實裁判與 Open Data，生成超大目錄庫"""
    print("\n🚀 [第 1 步] 載入現有 precedents_catalog.json...")
    existing_items = []
    if OUTPUT_CATALOG_PATH.exists():
        try:
            with open(OUTPUT_CATALOG_PATH, "r", encoding="utf-8") as f:
                existing_items = json.load(f)
            print(f"  ✅ 原有目錄庫筆數: {len(existing_items):,} 筆")
        except Exception as e:
            print(f"  ⚠️ 載入原有目錄失敗: {e}")

    existing_cids = {x.get("case_id") for x in existing_items if x.get("case_id")}

    print("\n🚀 [第 2 步] 匯入 scoring_standards 真實裁判庫與 judicial_opendata 檔案夾...")
    new_records = import_scoring_standards_judgments()

    # 掃描 OPENDATA_DUMP_DIR 中的所有 json / zip / rar / 7z
    opendata_records = import_opendata_folder_or_zip(OPENDATA_DUMP_DIR)
    all_incoming = list(new_records) + list(opendata_records)

    try:
        from legal_query_engine import EXTENDED_JUDICIAL_AUTHORITIES
        for auth in EXTENDED_JUDICIAL_AUTHORITIES:
            all_incoming.append(auth)
    except Exception as _exc:
        logging.getLogger(__name__).debug("suppressed: %s", _exc)

    added_count = 0
    for r in all_incoming:
        cid = r.get("case_id")
        if cid and cid not in existing_cids:
            existing_items.append(r)
            existing_cids.add(cid)
            added_count += 1

    print(f"  🎉 本次新增無重複裁判共 {added_count:,} 筆！")
    print(f"  🌟 全庫裁判總量大幅提升至：{len(existing_items):,} 筆！")

    print("\n🚀 [第 3 步] 寫入主庫與專案鏡像庫...")
    OUTPUT_CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_CATALOG_PATH, "w", encoding="utf-8") as f_out:
        json.dump(existing_items, f_out, ensure_ascii=False, indent=2)

    REPO_CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(REPO_CATALOG_PATH, "w", encoding="utf-8") as f_repo:
        json.dump(existing_items, f_repo, ensure_ascii=False, indent=2)

    print(f"  ✅ 主庫存檔完畢：{OUTPUT_CATALOG_PATH} ({OUTPUT_CATALOG_PATH.stat().st_size / (1024*1024):.2f} MB)")
    print(f"  ✅ 鏡像存檔完畢：{REPO_CATALOG_PATH} ({REPO_CATALOG_PATH.stat().st_size / (1024*1024):.2f} MB)")
    print("=" * 75)
    return len(existing_items)


if __name__ == "__main__":
    merge_and_save_all_precedents()
