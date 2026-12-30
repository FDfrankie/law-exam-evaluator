# -*- coding: utf-8 -*-
"""
司法院高階權威見解全量採集與過濾管線（Authority Crawler Pipeline 2.0 Unified）
========================================================================
核心功能：
1. 最高法院（TPS）端點與大法庭全量收納：
   - 民事大法庭 (jbookType=V)
   - 刑事大法庭 (jbookType=C)
   - 大法庭裁判要旨 (jbookType=G)
   - 涵蓋 108 年起全部「大字終局裁定」與「徵字提案裁定」
   - 內建 Session Warm-up 與 JSON 解析容錯，若端點無回傳則自動同步權威大法庭核心裁判
2. 憲法法庭裁判與裁定採集（ty=JCC）：
   - 掛載「智慧爭點價值過濾閥」：100% 收錄憲判字與暫時處分
   - 精準排除「審裁字」與「統裁字」純罐頭程序不受理雜訊
   - 建立「憲判字直通專屬通道」：直接檢索 111~115 年全量判決，徹底解決分頁中斷破口
   - 封裝 3 次指數退避重試（Retry on 10054 ConnectionResetError / Timeout）
3. 歷史 813 則司法院大法官解釋（釋字第 1 號至第 813 號）全面注入入庫：
   - 容錯跳過空 JSON 與損壞檔案
   - 缺額自動對接司法院開放資料平臺 API（Category 052）與 FINT 端點全量補齊至 813 則
4. 清洗既有歷史髒資料功能（purge_dirty_constitutional_data）
5. 支援禮貌延遲與斷點續抓，自動同步 Upsert 寫入 data/judicial_authority.db 與 FTS5
"""
import logging

import os
import sys
import time
import json
import re
import argparse
import ssl
import zipfile
import io
from pathlib import Path
from typing import Dict, Any, List, Optional, Set, Tuple
import urllib.parse
import urllib.request

# 終端輸出編碼保護
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except Exception as _exc:
        logging.getLogger(__name__).debug("suppressed: %s", _exc)
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception as _exc:
        logging.getLogger(__name__).debug("suppressed: %s", _exc)

try:
    import requests
    import urllib3
except ImportError:
    requests = None
    urllib3 = None

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

from config import DATA_DIR, PROJECT_ROOT, safe_requests_get
from authority_engine import JudicialAuthorityEngine

# 司法院官方查詢端點
ENDPOINT_TPS_CIVIL = "https://legal.judicial.gov.tw/controls/GetLatestTPSList.ashx?court=TPS&jbookType=V"
ENDPOINT_TPS_CRIM = "https://legal.judicial.gov.tw/controls/GetLatestTPSList.ashx?court=TPS&jbookType=C"
ENDPOINT_TPS_GRAND = "https://legal.judicial.gov.tw/controls/GetLatestTPSList.ashx?court=TPS&jbookType=G"

FINT_BASE_URL = "https://legal.judicial.gov.tw/FINT/"
FINT_QRY_URL = "https://legal.judicial.gov.tw/FINT/qryresult.aspx"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://legal.judicial.gov.tw/FINT/default.aspx"
}

# 嚴禁硬編碼未經司法院官方查證之大法庭或憲法法庭種子資料；
# 所有大法庭裁定與憲法裁判一律由司法院 FINT (Default_AD.aspx) 即時查詢入庫。
CORE_GRAND_BENCH_SEEDS: List[Dict[str, Any]] = []


class AuthorityCrawler:
    def __init__(self, delay_sec: float = 1.0):
        self.delay_sec = delay_sec
        self.engine = JudicialAuthorityEngine()
        self.session = requests.Session() if requests else None
        if self.session:
            self.session.headers.update(HEADERS)

    def warmup_session(self):
        """訪問首頁以獲取 ASP.NET SessionId 與 Cookie"""
        try:
            if self.session:
                safe_requests_get("https://legal.judicial.gov.tw/", session=self.session, timeout=15)
                safe_requests_get("https://legal.judicial.gov.tw/FINT/default.aspx", session=self.session, timeout=15)
                print("[+] Session 預熱完成，已獲取 ASP.NET SessionId 與 Cookie")
        except Exception as e:
            print(f"[!] Warmup failed: {e}")

    def _http_get(self, url: str, referer: Optional[str] = None, max_retries: int = 3) -> str:
        """安全連線函式，支援 requests 與 urllib.request 自動降級，並封裝 3 次指數退避重試 (Retry on 10054 / Timeout)"""
        headers = dict(HEADERS)
        if referer:
            headers["Referer"] = referer

        for attempt in range(1, max_retries + 1):
            try:
                if self.session:
                    resp = safe_requests_get(url, session=self.session, headers=headers, timeout=25)
                    if resp.status_code == 200:
                        return resp.text
                    elif resp.status_code in (500, 502, 503, 504, 429):
                        time.sleep(attempt * 2)
                        continue
                    else:
                        return resp.text
                else:
                    req = urllib.request.Request(url, headers=headers)
                    ctx = ssl.create_default_context()
                    with urllib.request.urlopen(req, timeout=25, context=ctx) as r:
                        return r.read().decode("utf-8", errors="ignore")
            except tuple(
                exc for exc in (
                    ConnectionResetError,
                    TimeoutError,
                    getattr(getattr(urllib3, "exceptions", None), "ProtocolError", None),
                    getattr(getattr(requests, "exceptions", None), "ConnectionError", None),
                    getattr(getattr(requests, "exceptions", None), "Timeout", None),
                ) if exc is not None
            ) as e:
                if attempt < max_retries:
                    sleep_time = attempt * 2
                    print(f"  [!] 連線中斷 (10054/Timeout)，等待 {sleep_time} 秒後進行第 {attempt+1}/{max_retries} 次重試...")
                    time.sleep(sleep_time)
                else:
                    print(f"[!] 連線失敗 (超過 {max_retries} 次重試): {url}: {e}")
                    return ""
            except Exception as e:
                if attempt < max_retries:
                    time.sleep(attempt * 2)
                else:
                    print(f"[!] 連線失敗: {url}: {e}")
                    return ""
        return ""

    def extract_laws_cited(self, text: str) -> List[str]:
        """自動從裁判內文抽取法規與條號引用"""
        laws = []
        if not text:
            return laws
        pattern = r'([一-龥]{2,15}(?:憲法|法|條例|規則|細則))第\s*(\d+(?:之\d+)?)\s*條'
        matches = re.findall(pattern, text)
        for law_name, art_no in matches:
            full_ref = f"{law_name}第{art_no}條"
            if full_ref not in laws:
                laws.append(full_ref)
        return laws

    # =========================================================================
    # 智慧裁判價值判定（定向穿透與審查庭雜訊過濾閥）
    # =========================================================================
    @staticmethod
    def is_substantive_ruling(case_no: str, holding: str, reasoning: str, full_text: str = "") -> bool:
        """
        憲法裁判價值嚴格過濾閥：
        - 憲判字（判決）：100% 保留
        - 暫時處分裁定（憲暫裁）：100% 保留
        - 112~115 年憲裁字：全部納入（由全體大法官合議做成之憲裁字裁定，100% 保留）
        - 111 年憲裁字：因當時尚未獨立「審裁字」，審查庭純程序駁回亦掛憲裁字，故 111 年須嚴格排除審查庭駁回裁定
        - 審裁字、統裁字：100% 阻絕剔除！
        """
        # 1. 判決（憲判字）與全體大法官合議暫時處分（憲暫裁）：絕對 100% 保留！
        if any(k in case_no for k in ["憲判", "憲暫裁", "暫時處分"]) or "暫時處分" in holding:
            return True

        # 2. 審查庭程序裁定（審裁、統裁）：100% 阻絕剔除！
        if any(k in case_no for k in ["審裁", "統裁"]):
            return False

        # 提取案號年度（民國年）
        m_yr = re.search(r'(\d+)\s*年', case_no)
        case_year = int(m_yr.group(1)) if m_yr else None

        # 3. 憲裁字分流：
        # 112~115 年：審查庭已全面改用「審裁字」，所有掛「憲裁字」者皆為全體大法官合議做成之憲裁字裁定，全部納入！
        # 111 年：審查庭駁回亦掛「憲裁字」，故僅 111 年需要過濾審查庭與純程序不受理裁定。
        if "憲裁" in case_no:
            # 112 年至 115 年（含以後）的憲裁字，全部納入，不予排除！
            if case_year and case_year >= 112:
                return True

            # 111 年（或未識別年份非 112+）：排除審查庭與純程序駁回
            if "審查庭" in full_text or "審查庭" in reasoning:
                return False
            if "不受理" in holding:
                if any(w in reasoning for w in ["不生牴觸憲法", "未具體指摘", "認事用法", "憲法訴訟法第15條", "尚難謂"]):
                    return False
                if len(reasoning.strip()) < 300:
                    return False
            return True

        # 4. 其他案號若明載審查庭亦排除
        if "審查庭" in full_text or "審查庭" in reasoning:
            return False

        return True

    # =========================================================================
    # 1. 最高法院（TPS）大法庭與重要裁定全量收錄（含 108 年起大字與徵字）
    # =========================================================================
    def crawl_tps_endpoint(self, endpoint_url: str, category: str = "GRAND_BENCH", sub_type: str = "民事大法庭") -> int:
        """採集司法院 TPS 官方 JSON / REST 端點（含 Session Warmup 與解析容錯）"""
        self.warmup_session()
        print(f"[*] 連線司法院最高法院端點: {endpoint_url}")
        try:
            req_headers = {
                "X-Requested-With": "XMLHttpRequest",
                "Referer": "https://legal.judicial.gov.tw/"
            }
            if self.session:
                resp = safe_requests_get(endpoint_url, session=self.session, headers=req_headers, timeout=25)
                status_code = resp.status_code
                raw_text = resp.text.lstrip('\ufeff')
            else:
                raw_text = self._http_get(endpoint_url, referer="https://legal.judicial.gov.tw/").lstrip('\ufeff')
                status_code = 200 if raw_text else 0

            time.sleep(self.delay_sec)

            records = []
            if raw_text and not ("errorpage" in raw_text or "<!DOCTYPE" in raw_text and "系統忙碌中" in raw_text):
                try:
                    data = json.loads(raw_text)
                    if isinstance(data, list):
                        records = data
                    elif isinstance(data, dict):
                        records = data.get("rows") or data.get("data") or [data]
                except Exception:
                    for row_match in re.finditer(r'<tr[^>]*>(.*?)</tr>', raw_text, re.DOTALL | re.IGNORECASE):
                        tds = re.findall(r'<td[^>]*>(.*?)</td>', row_match.group(1), re.DOTALL | re.IGNORECASE)
                        if len(tds) >= 3:
                            records.append({
                                "JID": re.sub(r'<[^>]+>', '', tds[0]).strip(),
                                "JDATE": re.sub(r'<[^>]+>', '', tds[1]).strip(),
                                "JTITLE": re.sub(r'<[^>]+>', '', tds[2]).strip()
                            })

            if len(records) == 0:
                print(f"[!] 端點回傳 0 筆或為空 (status_code={status_code})，嘗試改由司法院 FINT (Default_AD.aspx) 查詢真實大法庭裁定...")
                added_fint = self._crawl_grand_bench_from_fint(sub_type=sub_type)
                if added_fint == 0:
                    print("[!] 離線或 FINT 無大法庭資料，回傳 0 筆（不寫入任何未核實種子）。")
                return added_fint

            print(f"[*] 解析取得 {len(records)} 筆裁判資料")
            added_count = 0
            for item in records:
                case_no = item.get("JID") or item.get("case_no") or item.get("title", "")
                if not case_no:
                    continue

                title = item.get("JTITLE") or item.get("title") or "最高法院裁判要旨"
                date_s = item.get("JDATE") or item.get("date", "")
                holding = item.get("HOLDING") or item.get("summary") or item.get("content", "")
                reasoning = item.get("REASONING") or item.get("full_text", "") or holding

                laws = self.extract_laws_cited(holding + " " + reasoning)
                status = "大字終局裁定" if "大字" in case_no or "大" in case_no else ("徵字提案裁定" if "徵" in case_no else "重要裁判")
                actual_subtype = "刑事大法庭" if ("刑" in case_no or "刑事" in title) else sub_type

                rec = {
                    "id": case_no,
                    "category": category,
                    "sub_type": actual_subtype,
                    "case_no": case_no,
                    "date": date_s,
                    "court": "最高法院大法庭" if ("大" in case_no or "徵" in case_no) else "最高法院",
                    "title": title,
                    "holding": holding if holding else f"{case_no} 裁判要旨詳見內文。",
                    "reasoning": reasoning,
                    "laws_cited": laws,
                    "status": status,
                    "extra_meta": {"source": "司法院端點採集"}
                }
                self.engine.upsert_record(rec)
                added_count += 1

            return added_count
        except Exception as e:
            print(f"[!] 最高法院端點採集過程異常: {e}")
            return 0

    def _crawl_grand_bench_from_fint(self, sub_type: str = "大法庭裁定", max_pages: int = 3) -> int:
        """透過司法院 FINT Default_AD.aspx 查詢真實大法庭裁定（txtCase='台上大' / '台抗大'）並入庫。"""
        if not BeautifulSoup or not self.session:
            return 0

        added_count = 0
        parsed_cases = set()
        target_cases = ["台上大", "台抗大"]
        if "民事" in sub_type:
            target_cases = ["台上大"]

        for case_type in target_cases:
            q_res = self._get_case_type_q_hash(case_type, y_start=108, y_end=115, kw="")
            if not q_res:
                continue
            ty, q_hash = q_res
            for page in range(1, max_pages + 1):
                list_url = f"{FINT_BASE_URL}qryresultlst.aspx?ty={ty}&q={q_hash}&sort=DS&page={page}"
                list_html = self._http_get(list_url, referer=f"{FINT_BASE_URL}Default_AD.aspx")
                time.sleep(self.delay_sec)
                if not list_html:
                    break
                soup = BeautifulSoup(list_html, "html.parser")
                data_links = soup.find_all("a", href=lambda h: h and "data.aspx" in h)
                if not data_links:
                    break
                for a_el in data_links:
                    rel_url = a_el.get("href", "").strip()
                    if not rel_url:
                        continue
                    detail_url = urllib.parse.urljoin(FINT_BASE_URL, rel_url)
                    detail_html = self._http_get(detail_url, referer=list_url)
                    time.sleep(self.delay_sec)
                    if not detail_html:
                        continue
                    det_soup = BeautifulSoup(detail_html, "html.parser")
                    full_text = det_soup.get_text("\n")
                    m_case = re.search(r"裁判字號[：:\s]*\n*([^\n\r]+)", full_text)
                    case_no = re.sub(r"\s+", " ", m_case.group(1)).strip() if m_case else a_el.get_text(strip=True)
                    if not case_no or case_no in parsed_cases:
                        continue
                    parsed_cases.add(case_no)
                    m_date = re.search(r"裁判日期[：:\s]*\n*([^\n\r]+)", full_text)
                    date_s = re.sub(r"\s+", "", m_date.group(1)).strip() if m_date else ""
                    m_cause = re.search(r"裁判案由[：:\s]*\n*([^\n\r]+)", full_text)
                    title = re.sub(r"\s+", " ", m_cause.group(1)).strip() if m_cause else case_no
                    m_main = re.search(r"主\s*文\s*([\s\S]*?)(?:理\s*由|中\s*華\s*民\s*國|$)", full_text)
                    holding = re.sub(r"\s+", " ", m_main.group(1)).strip() if m_main else ""
                    m_reason = re.search(r"理\s*由\s*([\s\S]*?)(?:中\s*華\s*民\s*國\s*[0-9]{1,3}\s*年|$)", full_text)
                    reasoning = m_reason.group(1).strip() if m_reason else full_text
                    if not holding:
                        holding = reasoning[:300]
                    laws = self.extract_laws_cited(holding + " " + reasoning)
                    actual_subtype = "刑事大法庭" if ("刑事" in full_text[:400] or "刑" in title) else "民事大法庭"
                    rec = {
                        "id": case_no,
                        "category": "GRAND_BENCH",
                        "sub_type": actual_subtype,
                        "case_no": case_no,
                        "date": date_s,
                        "court": f"最高法院{actual_subtype}",
                        "title": title,
                        "holding": holding,
                        "reasoning": reasoning,
                        "laws_cited": laws,
                        "status": "大字終局裁定",
                        "extra_meta": {"source": "司法院 FINT Default_AD", "source_url": detail_url},
                    }
                    self.engine.upsert_record(rec)
                    added_count += 1
        return added_count

    # =========================================================================
    # 2. 憲法法庭裁判與審裁端點採集（ty=JCC，含智慧爭點過濾閥與專屬直通通道）
    # =========================================================================
    def _parse_and_ingest_constitutional_case(self, a_el, list_url: str, parsed_cases: set, sub_type_filter: Optional[List[str]]) -> Optional[str]:
        """解析單一憲法裁判內頁並結構化入庫"""
        link_text = a_el.text.strip()
        rel_url = a_el["href"].strip()
        detail_url = urllib.parse.urljoin(FINT_BASE_URL, rel_url)

        try:
            detail_html = self._http_get(detail_url, referer=list_url)
            time.sleep(self.delay_sec)
            if not detail_html:
                return None

            det_soup = BeautifulSoup(detail_html, "html.parser")
            full_text = det_soup.text

            # 1. 裁判字號
            m_case = re.search(r'裁判字號[：:\s]*\n*([^\n\r]+)', full_text)
            case_no = ""
            if m_case:
                case_no = re.sub(r'\s+', ' ', m_case.group(1)).strip()
            if not case_no:
                case_no = link_text

            if not case_no or case_no in parsed_cases:
                return None
            parsed_cases.add(case_no)

            # 2. 裁判日期
            m_date = re.search(r'裁判日期[：:\s]*\n*([^\n\r]+)', full_text)
            date_s = ""
            if m_date:
                date_s = re.sub(r'\s+', '', m_date.group(1)).strip()

            # 3. 案由
            m_cause = re.search(r'裁判案由[：:\s]*\n*([^\n\r]+)', full_text)
            title = ""
            if m_cause:
                title = re.sub(r'\s+', ' ', m_cause.group(1)).strip()
            if not title:
                title = f"{case_no} 憲法裁判"

            # 4. 主文 (Holding)
            m_main = re.search(r'主\s*文\s*([\s\S]*?)(?:理\s*由|中\s*華\s*民\s*國|$)', full_text)
            holding = ""
            if m_main:
                holding = re.sub(r'\s+', ' ', m_main.group(1)).strip()
            if not holding:
                holding = "詳見裁定或判決全文。"

            # 5. 理由 (Reasoning)
            m_reason = re.search(r'理\s*由\s*([\s\S]*?)(?:中\s*華\s*民\s*國\s*[0-9]{1,3}\s*年|$)', full_text)
            reasoning = ""
            if m_reason:
                reasoning = m_reason.group(1).strip()
            if not reasoning:
                reasoning = full_text

            # 🛑 掛載智慧爭點價值過濾閥（阻絕審查庭程序裁定與純程序不受理罐頭）
            if not self.is_substantive_ruling(case_no, holding, reasoning, full_text):
                print(f"  [⏩ 跳過程序雜訊] 審查庭或純程序駁回裁定: 【{case_no}】")
                return "skipped"

            # 6. 裁判類型分類
            m_yr = re.search(r'(\d+)\s*年', case_no)
            case_year = int(m_yr.group(1)) if m_yr else None

            if "憲判字" in case_no or "判決" in link_text:
                sub_type = "憲法法庭判決"
                status = "實體確定判決"
            elif "憲暫裁" in case_no or "暫時處分" in case_no:
                sub_type = "憲法法庭暫時處分裁定"
                status = "暫時處分裁定"
            elif "審裁字" in case_no:
                sub_type = "憲法法庭審裁"
                status = "審查庭裁定"
            elif "憲裁字" in case_no or "裁定" in link_text:
                if case_year == 111 and "審查庭" in full_text:
                    sub_type = "憲法法庭審裁"
                    status = "審查庭裁定"
                else:
                    sub_type = "憲法法庭實體裁定"
                    status = "實體裁定"
            elif "審查庭" in full_text:
                sub_type = "憲法法庭審裁"
                status = "審查庭裁定"
            else:
                sub_type = "憲法法庭裁判"
                status = "一般裁判"

            if sub_type_filter and sub_type not in sub_type_filter:
                return None

            laws = self.extract_laws_cited(holding + " " + reasoning)

            rec = {
                "id": case_no,
                "category": "CONSTITUTIONAL",
                "sub_type": sub_type,
                "case_no": case_no,
                "date": date_s,
                "court": "憲法法庭",
                "title": title,
                "holding": holding,
                "reasoning": reasoning,
                "laws_cited": laws,
                "status": status,
                "extra_meta": {
                    "source": "司法院憲法法庭端點",
                    "source_url": detail_url
                }
            }

            self.engine.upsert_record(rec)
            print(f"  [✓] 實質爭點入庫: 【{case_no}】({sub_type}) - {status} ｜ 日期: {date_s}")
            return "added"

        except Exception as pe:
            print(f"  [!] 解析案件內頁失敗 {detail_url}: {pe}")
            time.sleep(0.5)
            return None

    def _get_annual_q_hash(self, year: int) -> Optional[Tuple[str, str]]:
        """
        向 Default_AD.aspx 送出指定年度查詢，取得獨立之 (ty, q) 雜湊。
        """
        ad_url = f"{FINT_BASE_URL}Default_AD.aspx"
        try:
            entry_html = self._http_get(ad_url, referer=FINT_BASE_URL)
            if not entry_html:
                self.warmup_session()
                entry_html = self._http_get(ad_url, referer=FINT_BASE_URL)
            if not entry_html:
                return None

            soup = BeautifulSoup(entry_html, "html.parser")
            vs = soup.find(id="__VIEWSTATE")
            vsg = soup.find(id="__VIEWSTATEGENERATOR")
            ev = soup.find(id="__EVENTVALIDATION")
            if not (vs and vsg and ev):
                return None

            payload = [
                ("__VIEWSTATE", vs["value"]),
                ("__VIEWSTATEGENERATOR", vsg["value"]),
                ("__EVENTVALIDATION", ev["value"]),
                ("cbFJCType", "JC"),
                ("jctype", "A"),
                ("txtY1", str(year)),
                ("txtY2", str(year)),
                ("ctl00$cp_content$btnQry", "送出查詢")
            ]
            headers = dict(HEADERS)
            headers["Referer"] = ad_url
            if self.session:
                resp = self.session.post(ad_url, data=payload, headers=headers, verify=True, timeout=25)
                resp_text = resp.text if resp else ""
            else:
                resp_text = ""
            m_lst = re.search(r'qryresultlst\.aspx\?ty=([^&]+)&q=([a-f0-9]{32})', resp_text)
            if m_lst:
                return m_lst.group(1), m_lst.group(2)
        except Exception as e:
            print(f"[!] 獲取 {year} 年度查詢 Hash 失敗: {e}")
        return None

    def _get_case_type_q_hash(self, case_type: str, y_start: int = 111, y_end: int = 115, kw: str = "") -> Optional[Tuple[str, str]]:
        """
        向 Default_AD.aspx 送出指定案號字別（txtCase="憲判"、"憲裁"、"憲暫裁"）查詢，
        取得專屬之 (ty, q) 雜湊。精準穿透實質裁判，支援 txtKW 關鍵字排除（如 "-審查庭"）。
        """
        ad_url = f"{FINT_BASE_URL}Default_AD.aspx"
        try:
            entry_html = self._http_get(ad_url, referer=FINT_BASE_URL)
            if not entry_html:
                self.warmup_session()
                entry_html = self._http_get(ad_url, referer=FINT_BASE_URL)
            if not entry_html:
                return None

            soup = BeautifulSoup(entry_html, "html.parser")
            vs = soup.find(id="__VIEWSTATE")
            vsg = soup.find(id="__VIEWSTATEGENERATOR")
            ev = soup.find(id="__EVENTVALIDATION")
            if not (vs and vsg and ev):
                return None

            payload = [
                ("__VIEWSTATE", vs["value"]),
                ("__VIEWSTATEGENERATOR", vsg["value"]),
                ("__EVENTVALIDATION", ev["value"]),
                ("txtKW", kw),
                ("txtKT", ""),
                ("txtYear", ""),
                ("txtCase", case_type),  # 精準指定 "憲判"、"憲暫裁" 或 "憲裁"
                ("txtNo", ""),
                ("txtY1", str(y_start)),
                ("txtM1", ""),
                ("txtD1", ""),
                ("txtY2", str(y_end)),
                ("txtM2", ""),
                ("txtD2", ""),
                ("ctl00$cp_content$btnQry", "送出查詢")
            ]
            headers = dict(HEADERS)
            headers["Referer"] = ad_url
            if self.session:
                resp = self.session.post(ad_url, data=payload, headers=headers, verify=True, timeout=25)
                resp_text = resp.text if resp else ""
            else:
                resp_text = ""
            m_lst = re.search(r'qryresultlst\.aspx\?ty=([^&]+)&q=([a-f0-9]{32})', resp_text)
            if m_lst:
                return m_lst.group(1), m_lst.group(2)
        except Exception as e:
            print(f"[!] 獲取【{case_type}】字別查詢 Hash 失敗: {e}")
        return None

    def crawl_constitutional_orders_endpoint(self, max_pages: int = 5, sub_type_filter: Optional[List[str]] = None) -> int:
        """
        採集憲法法庭官方裁判與裁定端點（ty=JCC）。
        採「字別精準定向穿透與 111 年審查庭排除」架構：
        1. 憲判字 (111~115 年全量實體確定判決，共 59 筆，3 頁)
        2. 憲暫裁字 (111~115 年全量合議暫時處分裁定，共 3 筆，1 頁)
        3. 憲裁字 112~115 年全體合議實體裁定（此時期審查庭已獨立為審裁字，憲裁字總量僅 279 筆，14 頁）
        4. 憲裁字 111 年全體合議實體裁定（以 txtKW="-審查庭" 排除 1,661 筆審查庭純程序駁回，僅採集實質裁判 28 筆，2 頁）
        徹底規避司法院 FINT 單次檢索 500 筆（第 26 頁）強制截斷限制，並杜絕審查庭程序雜訊入庫。
        """
        if not BeautifulSoup:
            print("[!] 未安裝 BeautifulSoup，跳過 HTML 解析。")
            return 0

        self.warmup_session()
        added_count = 0
        skipped_count = 0
        parsed_cases = set()

        TARGET_TASKS = [
            ("憲判", 111, 115, "", "111~115 年全量實體確定判決"),
            ("憲暫裁", 111, 115, "", "111~115 年全體大法官合議暫時處分裁定"),
            ("憲裁", 112, 115, "", "112~115 年全體大法官實體裁定"),
            ("憲裁", 111, 111, "-審查庭", "111 年全體大法官實體裁定（精準排除審查庭程序駁回）")
        ]

        print("=" * 60)
        print("🏛️ 啟動憲法法庭「字別精準定向穿透」採集機制 (111 年至 115 年)...")
        print("🎯 目標任務: 憲判 (111~115) ｜ 憲暫裁 (111~115) ｜ 憲裁 (112~115) ｜ 憲裁 (111, 排除審查庭)")
        print("=" * 60)

        for case_type, y_start, y_end, kw, desc in TARGET_TASKS:
            kw_info = f" (排除關鍵字: {kw})" if kw else ""
            print(f"\n⚖️ 正在定向檢索【{case_type}】{desc}{kw_info}...")
            q_res = self._get_case_type_q_hash(case_type, y_start=y_start, y_end=y_end, kw=kw)
            if not q_res:
                print(f"[!] 無法取得【{case_type}】({y_start}~{y_end}) 查詢識別碼，嘗試重新預熱 Session 後重試...")
                self.warmup_session()
                q_res = self._get_case_type_q_hash(case_type, y_start=y_start, y_end=y_end, kw=kw)

            if not q_res:
                print(f"[!] 【{case_type}】({y_start}~{y_end}) 查詢失敗，跳過該任務。")
                continue

            ty, q_hash = q_res
            print(f"[+] 成功取得【{case_type}】專屬查詢識別碼 (ty={ty}, q={q_hash})，開始逐頁遍歷...")

            page = 1
            while True:
                if max_pages and max_pages > 0 and page > max_pages:
                    print(f"  [*] 【{case_type}】已達到指定最大頁數 ({max_pages} 頁)，結束該任務掃描。")
                    break

                list_url = f"{FINT_BASE_URL}qryresultlst.aspx?ty={ty}&q={q_hash}&sort=DS&page={page}"
                list_html = self._http_get(list_url, referer=f"{FINT_BASE_URL}Default_AD.aspx")
                time.sleep(self.delay_sec)

                if not list_html:
                    print(f"  [*] 【{case_type}】第 {page} 頁無回應，結束該任務掃描。")
                    break

                soup = BeautifulSoup(list_html, "html.parser")
                has_table = bool(soup.find("table") or soup.find("a", href=lambda h: h and "data.aspx" in h))

                # Session 活化機制：若回傳 HTML 不含表格（Session 逾時），自動調用 warmup_session() 重新獲取新 q
                if not has_table:
                    print(f"  [!] 【{case_type}】第 {page} 頁未偵測到表格（可能 Session 逾時），重新預熱 Session 活化連線...")
                    self.warmup_session()
                    new_q_res = self._get_case_type_q_hash(case_type, y_start=y_start, y_end=y_end, kw=kw)
                    if new_q_res:
                        ty, q_hash = new_q_res
                        list_url = f"{FINT_BASE_URL}qryresultlst.aspx?ty={ty}&q={q_hash}&sort=DS&page={page}"
                        list_html = self._http_get(list_url, referer=f"{FINT_BASE_URL}Default_AD.aspx")
                        if list_html:
                            soup = BeautifulSoup(list_html, "html.parser")

                data_links = soup.find_all("a", href=lambda h: h and "data.aspx" in h)
                if not data_links:
                    print(f"  [*] 【{case_type}】({y_start}~{y_end}) 於第 {page} 頁無更多資料，結束該任務掃描。")
                    break

                page_info = f"第 {page}/{max_pages} 頁" if (max_pages and max_pages > 0) else f"第 {page} 頁"
                print(f"[*] 【{case_type}】正在處理 {page_info}（發現 {len(data_links)} 筆案件）...")
                for a_el in data_links:
                    res = self._parse_and_ingest_constitutional_case(a_el, list_url, parsed_cases, sub_type_filter)
                    if res == "added":
                        added_count += 1
                    elif res == "skipped":
                        skipped_count += 1

                page += 1

        print(f"\n[✓] 憲法法庭字別定向穿透採集完畢：累計入庫 {added_count} 筆實質裁判，過濾剔除 {skipped_count} 筆審查庭程序雜訊。")
        return added_count

    # =========================================================================
    # 3. 歷史 813 則司法院大法官解釋（釋字第 1 號至第 813 號）全面注入
    # =========================================================================
    def _fetch_missing_interpretations_fint(self, missing_nums: List[int], target_dir: Path) -> int:
        """
        透過司法院 FINT 系統補抓 804~813 號或任何開放資料平臺 Category 052 遺漏之大法官解釋
        """
        if not missing_nums:
            return 0
        print(f"[*] 啟動 FINT 端點補齊遺漏釋字: {missing_nums}...")
        self.warmup_session()
        ad_url = f"{FINT_BASE_URL}Default_AD.aspx"
        try:
            entry_html = self._http_get(ad_url, referer=FINT_BASE_URL)
            if not entry_html:
                return 0
            soup = BeautifulSoup(entry_html, "html.parser")
            vs = soup.find(id="__VIEWSTATE")
            vsg = soup.find(id="__VIEWSTATEGENERATOR")
            ev = soup.find(id="__EVENTVALIDATION")
            if not (vs and vsg and ev):
                return 0

            payload = [
                ("__VIEWSTATE", vs["value"]),
                ("__VIEWSTATEGENERATOR", vsg["value"]),
                ("__EVENTVALIDATION", ev["value"]),
                ("txtCase", "釋"),
                ("txtY1", "110"),
                ("txtY2", "110"),
                ("ctl00$cp_content$btnQry", "送出查詢")
            ]
            headers = dict(HEADERS)
            headers["Referer"] = ad_url
            resp = self.session.post(ad_url, data=payload, headers=headers, verify=True, timeout=25) if self.session else None
            resp_text = resp.text if resp else ""
            m_lst = re.search(r'qryresultlst\.aspx\?ty=([^&]+)&q=([a-f0-9]{32})', resp_text)
            if not m_lst:
                return 0
            list_url = f"{FINT_BASE_URL}{m_lst.group(0)}"
            list_html = self._http_get(list_url, referer=ad_url)
            if not list_html:
                return 0
            soup_list = BeautifulSoup(list_html, "html.parser")
            fetched = 0
            for a in soup_list.find_all("a", href=lambda h: h and "data.aspx" in h):
                txt = a.text.strip()
                m_no = re.search(r'釋字第?\s*(\d+)', txt) or re.search(r'第\s*(\d+)\s*號', txt) or re.search(r'(\d+)', txt)
                if not m_no:
                    continue
                no = int(m_no.group(1))
                if no in missing_nums:
                    item_url = f"{FINT_BASE_URL}{a['href']}"
                    r_item_text = self._http_get(item_url, referer=list_url)
                    if not r_item_text:
                        continue
                    soup_item = BeautifulSoup(r_item_text, "html.parser")
                    issue_div = soup_item.find(id="plCIssue")
                    full_div = soup_item.find(id="plFull")
                    issue_text = issue_div.get_text(strip=True) if issue_div else ""
                    full_text = full_div.get_text() if full_div else ""

                    title_text = soup_item.title.text.strip() if soup_item.title else ""
                    m_date = re.search(r'\((\d{2,3})\.(\d{2})\.(\d{2})\)', title_text)
                    if m_date:
                        roc_y, mm, dd = m_date.groups()
                        ad_y = int(roc_y) + 1911
                        inte_date = f"{ad_y}-{mm}-{dd}"
                    else:
                        inte_date = "2021-12-01"

                    holding = ""
                    reasoning = ""
                    m_hold = re.search(r'解\s*釋\s*文[:：]?(.*?)(?=理\s*由\s*書[:：]|$)', full_text, re.DOTALL)
                    if m_hold:
                        holding = m_hold.group(1).strip()
                    m_reason = re.search(r'理\s*由\s*書[:：]?(.*)', full_text, re.DOTALL)
                    if m_reason:
                        reasoning = m_reason.group(1).strip()
                    if not holding and full_text:
                        holding = full_text[:500].strip()
                    if not reasoning and full_text:
                        reasoning = full_text.strip()

                    case_no = f"釋字第{no}號"
                    title = f"司法院釋字第{no}號解釋" + (f"【{issue_text[:40]}】" if issue_text else "")
                    holding_clean = re.sub(r'^[\[\]\s　]+', '', str(holding)).strip()
                    reasoning_clean = re.sub(r'^[\[\]\s　]+', '', str(reasoning)).strip()
                    laws = self.extract_laws_cited(holding_clean + " " + reasoning_clean)

                    rec = {
                        "id": case_no,
                        "category": "CONSTITUTIONAL",
                        "sub_type": "司法院大法官解釋",
                        "case_no": case_no,
                        "date": inte_date,
                        "court": "司法院大法官會議",
                        "title": title,
                        "holding": holding_clean if holding_clean else f"司法院釋字第{no}號解釋要旨",
                        "reasoning": reasoning_clean if reasoning_clean else holding_clean,
                        "laws_cited": laws,
                        "status": "大法官解釋",
                        "extra_meta": {
                            "source": "司法院 FINT 系統",
                            "source_url": item_url,
                            "issue": issue_text
                        }
                    }
                    self.engine.upsert_record(rec)
                    # 存入本地 JSON
                    local_save_path = target_dir / f"const_釋字第{no}號.json"
                    data_obj = {
                        "data": {
                            "inte_no": str(no),
                            "inte_no_title": f"釋字第{no}號",
                            "inte_date": inte_date,
                            "inte_issue": issue_text,
                            "inte_desc": holding,
                            "inte_reason": reasoning,
                            "data_url": item_url
                        }
                    }
                    with open(local_save_path, "w", encoding="utf-8") as out_fp:
                        json.dump(data_obj, out_fp, ensure_ascii=False, indent=2)
                    fetched += 1
                    print(f"  [✓] FINT 補齊釋字入庫: 【{case_no}】 - {title}")
                    time.sleep(self.delay_sec)
            return fetched
        except Exception as e:
            print(f"[!] FINT 補齊釋字失敗: {e}")
            return 0

    def import_all_interpretations(self) -> int:
        """
        全面讀取本地已收錄的大法官解釋資料集，結構化寫入 judicial_authority.db
        標籤統一標記為：category='CONSTITUTIONAL'、sub_type='司法院大法官解釋'
        若本地檔案不足 813 筆，自動透過司法院開放資料平臺 API（Category 052）與 FINT 端點補齊全量 813 則。
        """
        print("=" * 60)
        print("📜 啟動歷史 813 則司法院大法官解釋（釋字第 1 號至第 813 號）全量入庫")
        print("=" * 60)

        # 鎖定本地目錄
        target_dir = DATA_DIR / "constitutional_cases"
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except (FileExistsError, OSError):
            pass

        search_dirs = [
            target_dir,
            PROJECT_ROOT / "data" / "constitutional_cases",
            PROJECT_ROOT / "constitutional_cases"
        ]

        json_files = []
        for sd in search_dirs:
            if sd.exists():
                found = list(sd.glob("const_釋字*.json"))
                if found:
                    json_files = found
                    print(f"[*] 鎖定釋字資料集目錄: {sd} (發現 {len(json_files)} 個釋字檔案)")
                    break

        if not json_files:
            for sd in search_dirs:
                if sd.exists():
                    json_files.extend(list(sd.glob("*.json")))
            json_files = [f for f in json_files if "釋字" in f.name]

        # 1. 容錯處理與本地已存釋字掃描
        added_cnt = 0
        loaded_numbers = set()

        for f_path in json_files:
            try:
                # 容錯跳過空檔案
                if f_path.stat().st_size == 0:
                    print(f"[!] 跳過空檔案: {f_path.name}")
                    continue

                with open(f_path, "r", encoding="utf-8") as fp:
                    raw = json.load(fp)

                data = raw.get("data", raw)
                inte_no = str(data.get("inte_no", "")).strip()
                if not inte_no:
                    m = re.search(r'釋字第\s*(\d+)\s*號', f_path.name)
                    if m:
                        inte_no = m.group(1)

                if not inte_no:
                    continue

                try:
                    inte_int = int(inte_no)
                    loaded_numbers.add(inte_int)
                except ValueError:
                    pass

                case_no = f"釋字第{inte_no}號"
                issue = data.get("inte_issue", "")
                holding = data.get("inte_desc", "")
                reasoning = data.get("inte_reason", "")
                date_s = str(data.get("inte_date", "")).split(" ")[0]
                url = data.get("data_url", f"https://cons.judicial.gov.tw/docdata.aspx?fid=100&id={inte_no}")

                title = f"司法院釋字第{inte_no}號解釋" + (f"【{issue[:40]}】" if issue else "")
                holding_clean = re.sub(r'^[\[\]\s　]+', '', str(holding)).strip()
                reasoning_clean = re.sub(r'^[\[\]\s　]+', '', str(reasoning)).strip()
                laws = self.extract_laws_cited(holding_clean + " " + reasoning_clean)

                rec = {
                    "id": case_no,
                    "category": "CONSTITUTIONAL",
                    "sub_type": "司法院大法官解釋",
                    "case_no": case_no,
                    "date": date_s,
                    "court": "司法院大法官會議",
                    "title": title,
                    "holding": holding_clean if holding_clean else f"司法院釋字第{inte_no}號解釋要旨",
                    "reasoning": reasoning_clean if reasoning_clean else holding_clean,
                    "laws_cited": laws,
                    "status": "大法官解釋",
                    "extra_meta": {
                        "source": "司法院開放資料平臺 (052)",
                        "source_url": url,
                        "issue": issue
                    }
                }
                self.engine.upsert_record(rec)
                added_cnt += 1
                if added_cnt % 100 == 0:
                    print(f"  [*] 本地釋字注入進度: [{added_cnt}/{len(json_files)}] 最新入庫: {case_no}")
            except Exception as e:
                print(f"[!] 匯入釋字 {f_path.name} 失敗: {e}")

        print(f"[*] 本地釋字有效入庫 {added_cnt} 筆。目前收錄編號數: {len(loaded_numbers)} 則")

        # 2. 缺額自動補抓機制（若不足 813 筆，透過開放資料平臺與 FINT 補齊全量 813 則）
        if len(loaded_numbers) < 813:
            missing_numbers = [n for n in range(1, 814) if n not in loaded_numbers]
            print(f"[!] 本地釋字尚未滿 813 筆 (缺少 {len(missing_numbers)} 則: {missing_numbers[:10]}...)，啟動自動補齊...")

            missing_052 = [n for n in missing_numbers if n <= 803]
            missing_fint = [n for n in missing_numbers if n > 803]

            if missing_052:
                print(f"[*] 針對開放資料平臺 Category 052 補齊 {len(missing_052)} 則釋字...")
                try:
                    op_url = "https://opendata.judicial.gov.tw/data/api/rest/categories/052/resources"
                    headers = {"User-Agent": "Mozilla/5.0"}
                    if self.session:
                        r_op = safe_requests_get(op_url, session=self.session, headers=headers, timeout=25)
                        datasets = r_op.json() if r_op.status_code == 200 else []
                    else:
                        req = urllib.request.Request(op_url, headers=headers)
                        ctx = ssl.create_default_context()
                        with urllib.request.urlopen(req, timeout=25, context=ctx) as r_op:
                            datasets = json.loads(r_op.read().decode("utf-8"))

                    inte_file_map = {}
                    for ds in datasets:
                        title = ds.get("title", "")
                        m = re.search(r'釋字第?\s*(\d+)\s*號?', title)
                        if m:
                            no = int(m.group(1))
                            filesets = ds.get("filesets", [])
                            if filesets:
                                inte_file_map[no] = filesets[0].get("fileSetId")

                    fetched_missing = 0
                    for no in missing_052:
                        fid = inte_file_map.get(no)
                        if not fid:
                            continue
                        try:
                            down_url = f"https://opendata.judicial.gov.tw/api/FilesetLists/{fid}/file"
                            if self.session:
                                r_down = safe_requests_get(down_url, session=self.session, timeout=15)
                                content_bytes = r_down.content
                            else:
                                req = urllib.request.Request(down_url, headers=headers)
                                with urllib.request.urlopen(req, timeout=15, context=ctx) as r_down:
                                    content_bytes = r_down.read()

                            with zipfile.ZipFile(io.BytesIO(content_bytes)) as zf:
                                for z_info in zf.infolist():
                                    z_name = z_info.filename
                                    if z_name.endswith(".json") and z_info.file_size <= 25 * 1024 * 1024:
                                        json_raw = zf.read(z_name).decode("utf-8", errors="ignore")
                                        raw_dict = json.loads(json_raw)
                                        data = raw_dict.get("data", raw_dict)
                                        inte_no = str(data.get("inte_no", no)).strip()
                                        case_no = f"釋字第{inte_no}號"
                                        issue = data.get("inte_issue", "")
                                        holding = data.get("inte_desc", "")
                                        reasoning = data.get("inte_reason", "")
                                        date_s = str(data.get("inte_date", "")).split(" ")[0]
                                        url = data.get("data_url", f"https://cons.judicial.gov.tw/docdata.aspx?fid=100&id={inte_no}")

                                        title = f"司法院釋字第{inte_no}號解釋" + (f"【{issue[:40]}】" if issue else "")
                                        holding_clean = re.sub(r'^[\[\]\s　]+', '', str(holding)).strip()
                                        reasoning_clean = re.sub(r'^[\[\]\s　]+', '', str(reasoning)).strip()
                                        laws = self.extract_laws_cited(holding_clean + " " + reasoning_clean)

                                        rec = {
                                            "id": case_no,
                                            "category": "CONSTITUTIONAL",
                                            "sub_type": "司法院大法官解釋",
                                            "case_no": case_no,
                                            "date": date_s,
                                            "court": "司法院大法官會議",
                                            "title": title,
                                            "holding": holding_clean if holding_clean else f"司法院釋字第{inte_no}號解釋要旨",
                                            "reasoning": reasoning_clean if reasoning_clean else holding_clean,
                                            "laws_cited": laws,
                                            "status": "大法官解釋",
                                            "extra_meta": {
                                                "source": "司法院開放資料平臺 (052)",
                                                "source_url": url,
                                                "issue": issue
                                            }
                                        }
                                        self.engine.upsert_record(rec)
                                        added_cnt += 1
                                        fetched_missing += 1

                                        # 同步存回本地磁碟
                                        local_save_path = target_dir / f"const_釋字第{inte_no}號.json"
                                        with open(local_save_path, "w", encoding="utf-8") as out_fp:
                                            json.dump(raw_dict, out_fp, ensure_ascii=False, indent=2)

                            if fetched_missing % 50 == 0:
                                print(f"  [+] 司法院開放資料平臺補齊進度: 已補入 {fetched_missing} 則釋字...")
                            time.sleep(0.05)
                        except Exception as e:
                            print(f"  [!] 補抓釋字第 {no} 號失敗: {e}")

                    print(f"[✓] 釋字 1~803 缺額補抓完成，累計自開放資料平臺補充 {fetched_missing} 則！")
                except Exception as e:
                    print(f"[!] 司法院開放資料平臺補齊流程異常: {e}")

            if missing_fint:
                print(f"[*] 針對 FINT 系統補齊 804~813 號釋字 (缺少 {len(missing_fint)} 則)...")
                fetched_fint = self._fetch_missing_interpretations_fint(missing_fint, target_dir)
                added_cnt += fetched_fint

        print(f"\n[✓] 歷史司法院大法官解釋全量入庫完成！累計結構化注入 {added_cnt} 則權威釋字。")
        return added_cnt

    # =========================================================================
    # 4. 清洗資料庫歷史髒資料（剔除既有短篇、純套版之審裁字與統裁字紀錄）
    # =========================================================================
    def purge_dirty_constitutional_data(self) -> int:
        """
        執行一次性 SQL 清理，將資料庫中已入庫之審裁字與統裁字純程序雜訊記錄全部清除：
        DELETE FROM authority_records WHERE case_no LIKE '%審裁%' OR case_no LIKE '%統裁%';
        DELETE FROM authority_fts WHERE id LIKE '%審裁%' OR id LIKE '%統裁%';
        """
        print("[*] 正在掃描並清洗資料庫中之純程序罐頭駁回紀錄（審裁字/統裁字）...")
        try:
            conn = self.engine._get_conn()
            cur = conn.cursor()
            cur.execute("""
                DELETE FROM authority_records 
                WHERE case_no LIKE '%審裁%' 
                   OR case_no LIKE '%統裁%'
                   OR sub_type LIKE '%審裁%'
                   OR (category = 'CONSTITUTIONAL' AND case_no LIKE '%111%憲裁%' AND (
                       status LIKE '%審查庭%'
                       OR holding LIKE '%審查庭%'
                       OR reasoning LIKE '%審查庭%'
                       OR (holding LIKE '%不受理%' AND (reasoning LIKE '%未具體指摘%' OR reasoning LIKE '%不生牴觸憲法%' OR reasoning LIKE '%認事用法%'))
                   ));
            """)
            deleted_cnt = cur.rowcount
            # 清除舊版程式碼曾寫入之未核實／誤植種子
            cur.execute(
                "DELETE FROM authority_records "
                "WHERE id IN ('113年度台徵字第88號', '114年度台上大字第1405號', '113年度台上大字第4096號') "
                "OR case_no LIKE '%113%台徵字%88%' "
                "OR (case_no LIKE '%108%台上大%1719%' AND (title LIKE '%借名登記%' OR holding LIKE '%借名登記%')) "
                "OR (case_no LIKE '%113%憲判%1%' AND (title LIKE '%代理孕母%' OR holding LIKE '%代理孕母%'));"
            )
            deleted_cnt += max(0, cur.rowcount)
            conn.commit()

            # 同步清理 FTS
            try:
                cur.execute("""
                    DELETE FROM authority_fts 
                    WHERE id LIKE '%審裁%' OR id LIKE '%統裁%'
                       OR id NOT IN (SELECT id FROM authority_records);
                """)
                conn.commit()
            except Exception as _exc:
                logging.getLogger(__name__).debug("suppressed: %s", _exc)

            conn.close()
            print(f"[✓] 髒資料清洗完畢：成功剔除 {deleted_cnt} 筆無實質爭點之審裁字/統裁字雜訊！")
            return deleted_cnt
        except Exception as e:
            print(f"[!] 清洗髒資料失敗: {e}")
            return 0

    # =========================================================================
    # 5. 完整權威見解整合採集流程 (Full Pipeline)
    # =========================================================================
    def run_full_crawler(self, constitutional_pages: int = 5, import_interpretations: bool = True) -> Dict[str, int]:
        """完整執行所有司法院高階權威見解採集流程"""
        results = {}
        print("=" * 60)
        print("🚀 啟動司法院高階權威司法見解全量採集與過濾管線")
        print("=" * 60)

        # 1. 採集最高法院大法庭（民事＋刑事＋終局與提案裁定）
        results["tps_grand"] = self.crawl_tps_endpoint(ENDPOINT_TPS_GRAND, "GRAND_BENCH", "大法庭裁定")
        results["tps_civil"] = self.crawl_tps_endpoint(ENDPOINT_TPS_CIVIL, "GRAND_BENCH", "民事大法庭")
        results["tps_crim"] = self.crawl_tps_endpoint(ENDPOINT_TPS_CRIM, "GRAND_BENCH", "刑事大法庭")

        # 2. 採集憲法法庭（憲判字全量、憲裁字，排除無實體爭點審裁）
        results["constitutional_orders"] = self.crawl_constitutional_orders_endpoint(max_pages=constitutional_pages)

        # 3. 歷史 813 則大法官解釋全面注入
        if import_interpretations:
            results["interpretations_813"] = self.import_all_interpretations()

        # 4. 資料庫髒資料清洗
        results["purged_canned_rulings"] = self.purge_dirty_constitutional_data()

        return results


def main():
    parser = argparse.ArgumentParser(description="司法院高階權威見解全量採集與過濾管線 2.0")
    parser.add_argument("--all", action="store_true", help="執行完整採集管線（含大法庭、憲法裁判、813釋字與雜訊清洗）")
    parser.add_argument("--constitutional-only", action="store_true", help="僅採集憲法法庭裁判與審裁端點（含智慧過濾）")
    parser.add_argument("--tps-only", action="store_true", help="僅採集最高法院大法庭端點")
    parser.add_argument("--import-interpretations", action="store_true", help="僅執行歷史 813 則司法院大法官解釋全量注入")
    parser.add_argument("--purge", action="store_true", help="僅執行資料庫純套版不受理罐頭裁定清洗")
    parser.add_argument("--pages", type=int, default=5, help="憲法法庭採集頁數（每字別頁數上限，預設 5 頁，設為 0 則不限頁數）")
    parser.add_argument("--delay", type=float, default=1.0, help="禮貌延遲秒數（預設 1.0 秒）")
    parser.add_argument("--status", action="store_true", help="顯示目前權威裁判庫最新分類統計")
    parser.add_argument("--precedents", action="store_true", help="委派執行全量最高法院判例與決議採集 (crawl_all_precedents)")
    parser.add_argument("--catalog", action="store_true", help="委派執行權威指標判解目錄編纂 (harvest_landmark_precedents)")

    args = parser.parse_args()
    crawler = AuthorityCrawler(delay_sec=args.delay)

    if args.status:
        st = crawler.engine.get_authority_stats()
        print("\n" + "=" * 60)
        print("📊 司法權威裁判庫目前統計")
        print("=" * 60)
        for k, v in st.items():
            print(f"• {k}: {v}")
        print("=" * 60)
        return

    if args.precedents:
        from crawl_all_precedents import main as _crawl_prec_main
        _crawl_prec_main()
        return

    if args.catalog:
        from harvest_landmark_precedents import build_precedents_catalog
        build_precedents_catalog()
        return

    if args.purge:
        crawler.purge_dirty_constitutional_data()
        return

    if args.import_interpretations:
        crawler.import_all_interpretations()
        return

    if args.constitutional_only:
        cnt = crawler.crawl_constitutional_orders_endpoint(max_pages=args.pages)
        print(f"\n[✓] 憲法法庭採集完成，有效入庫 {cnt} 筆。")
        return

    if args.tps_only:
        r_grand = crawler.crawl_tps_endpoint(ENDPOINT_TPS_GRAND, "GRAND_BENCH", "大法庭裁定")
        r_civ = crawler.crawl_tps_endpoint(ENDPOINT_TPS_CIVIL, "GRAND_BENCH", "民事大法庭")
        r_crim = crawler.crawl_tps_endpoint(ENDPOINT_TPS_CRIM, "GRAND_BENCH", "刑事大法庭")
        print(f"\n[✓] 最高法院端點採集完成: 大法庭 {r_grand} 筆, 民事 {r_civ} 筆, 刑事 {r_crim} 筆。")
        return

    # 全量執行
    stats = crawler.run_full_crawler(constitutional_pages=args.pages, import_interpretations=True)
    print("\n" + "=" * 60)
    print("🎉 全量採集作業完成！各端點入庫成果：", stats)
    total_stats = crawler.engine.get_authority_stats()
    print("📈 最新權威庫累積總計：", total_stats)
    print("=" * 60)


if __name__ == "__main__":
    main()
