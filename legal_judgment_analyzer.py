# -*- coding: utf-8 -*-
"""
legal_judgment_analyzer.py
裁判法律爭點檢驗、程序駁回實質排除與歷審裁判脈絡鏈提取核心引擎

核心任務：
1. 【爭點實質性檢驗 (Legal Issue Substance Filtering)】：
   - 自動檢驗輸入之裁判書全文是否包含真實之「實體法律爭點 (Substantive Legal Issues)」。
   - 排除純程序駁回裁定（未繳裁判費、上訴逾期、未委任律師、程式不合駁回等）與通常例行裁定。
   - 修正高價值實體判決誤殺問題：不再因「未含『大法庭』三字」或附帶提及「公示送達」而誤殺實體判決。
   - 擴充通用法規條文萃取正則，涵蓋民刑公商及各式特別法。
2. 【歷審裁判脈絡鏈溯源 (Judicial Instance History & Chain Extraction)】：
   - 自動自裁判書內文正則萃取歷審裁判案號。
   - 遇未具名法院之括號案號時，如實標示「原審法院（未具名）」／「第一審法院（未具名）」，絕不捏造法院名稱。
"""
import re
from typing import Dict, Any, List, Optional

# 純程序駁回裁定特徵庫（僅列嚴格程序不合法態樣；已移除易在實體判決中出現的「公示送達／公示催告」）
PROCEDURAL_DISMISSAL_PATTERNS = [
    r"未繳納(?:第一審|第二審|第三審)?裁判費",
    r"未繳納訴訟費用",
    r"逾期(?:提起)?上訴",
    r"上訴逾期",
    r"逾期(?:提起)?抗告",
    r"未委任律師為訴訟代理人",
    r"未補正委任律師",
    r"程式顯?有不符",
    r"程式不合",
    r"程式不合法",
    r"起訴不合程式",
    r"未具體指摘原判決",
    r"未具體指明原判決",
    r"本件上訴難認合法",
    r"上訴(?:為)?不合法",
    r"抗告(?:為)?不合法",
    r"再抗告(?:為)?不合法",
    r"聲請(?:為)?不合法",
    r"無管轄權.*移送",
]

# 通常例行性無實體法理爭執裁定特徵庫
ROUTINE_FACTUAL_PATTERNS = [
    r"定(?:其)?應執行(?:之)?刑",
    r"(?:聲請|准予)?易科罰金",
    r"(?:定其)?易服勞役",
    r"(?:准予|予以|聲請)?延長羈押",
    r"(?:准予|予以|聲請)?停止羈押",
    r"沒入保證金",
    r"准予公示送達",
    r"准予公示催告",
    r"本票(?:准予)?強制執行",
    r"支付命令",
]

# 純事實爭點特徵庫
PURE_FACTUAL_ISSUE_PATTERNS = [
    r"單純就(?:原審)?取捨證據",
    r"單純就(?:原審)?認定事實",
    r"徒就(?:原審)?採證認事",
    r"徒就(?:原審)?認定事實",
    r"就原審採證認事之職權行使",
    r"就原審取捨證據之職權行使",
    r"原審取捨證據、認定事實之職權行使",
    r"原審採證認事之職權行使",
    r"事實審法院認定事實、取捨證據之職權",
    r"徒就事實審法院認定之事實漫加爭執",
    r"徒憑己見就事實漫為爭執",
    r"核屬事實認定問題",
    r"係屬事實認定問題",
    r"非屬法律問題",
    r"無涉及法律問題",
    r"未涉及法律見解之歧異",
    r"無涉法律爭點",
    r"無法律上爭議",
    r"單純事實有無之爭",
    r"涉訟事實之認定",
    r"量刑輕重屬法院裁量之職權",
    r"量刑裁量職權之適法行使",
    r"就原審量刑職權漫事指摘",
    r"證人證言之憑信性",
    r"證人之證詞是否可信",
    r"供述前後不一之憑信性",
    r"純屬個案認定事實",
    r"漫事指摘原審取捨證據",
    r"原審依自由心證取捨證據",
]

# 實質法律爭點陽性特徵庫
SUBSTANTIVE_ISSUE_KEYWORDS = [
    "法律爭點", "法律問題", "見解歧異", "見解分歧", "學說爭鳴", "提案大法庭", "大法庭", "憲判字", "司法院解釋",
    "最高法院民事庭會議", "最高法院刑事庭會議", "最高行政法院庭長法官聯席會議", "法律座談會", "最高法院判例", "判例變更",
    "肯定說", "否定說", "折衷說", "甲說", "乙說", "丙說",
    "有權處分", "無權處分", "善意受讓", "不當得利", "侵權行為", "債務不履行", "契約解釋",
    "構成要件", "違法性", "罪責", "阻卻違法", "正當防衛", "緊急避難", "自首", "共同正犯",
    "想像競合", "法規競合", "實質競合", "法律保留", "比例原則", "正當法律程序", "不確定法律概念", "行政裁量", "信賴保護", "不當聯結禁止",
    "既判力", "爭點效", "遮斷效", "舉證責任", "傳聞法則", "證據能力", "合法聽審", "權利失效",
    "適用法規顯有錯誤", "判決不備理由", "判決理由矛盾", "違背法令", "類推適用", "目的性限縮",
]

# 台灣法院正規名稱庫（先匹配分院再匹配本院）
COURT_NAME_PATTERN = (
    r"(臺灣高等法院[^\s0-9]{2,6}分院|福建高等法院[^\s0-9]{2,6}分院|"
    r"臺灣[^\s0-9]+?法院|福建[^\s0-9]+?法院|"
    r"最高法院|最高行政法院|"
    r"臺北高等行政法院|台北高等行政法院|臺中高等行政法院|台中高等行政法院|高雄高等行政法院|"
    r"智慧財產及商業法院|智慧財產法院)"
)

# 通用中華民國法規條文萃取正則（涵蓋六法與全部特別法、條例、規則、細則）
UNIVERSAL_STATUTE_REGEX = re.compile(
    r"(?:中華民國)?(憲法增修條文|憲法訴訟法|民事訴訟法|刑事訴訟法|行政訴訟法|行政程序法|行政罰法|行政執行法|國家賠償法|勞動基準法|證券交易法|強制執行法|消費者保護法|公司法|票據法|保險法|海商法|民法|刑法|憲法|[一-龥]{2,16}(?:施行法|訴訟法|法|條例|通則|規則|細則|辦法|準則))\s*第\s*([0-9\-]+(?:之[0-9]+)?)\s*條(?:\s*之\s*([0-9]+))?"
)


def evaluate_judgment_substance(
    text: str,
    title: str = "",
    doc_type: str = "",
) -> Dict[str, Any]:
    """
    【爭點實質性評鑑核心】：
    判定輸入之裁判文書是否具備「實質法律爭點」。
    - 嚴格排除純程序性駁回、例行性事實裁定與純事實爭點。
    - 保護長篇實體上訴駁回判決（具備法學實質詞彙與法條引用者），絕不因不含「大法庭」而誤殺。
    """
    clean_text = str(text or "").strip()
    if not clean_text:
        return {
            "has_legal_issue": False,
            "issue_type": "無文字",
            "is_pure_factual_dispute": False,
            "is_procedural_dismissal": True,
            "is_routine_factual_order": False,
            "discard_reason": "輸入文字為空，無法提取法律爭點。",
            "substantive_score": 0,
            "issue_density": "無",
            "extracted_history_instances": [],
            "substantive_prior_instance": None,
            "legal_citations_detected": [],
        }

    # 1. 通用法條萃取（涵蓋特別法、條例、規則、細則）
    citations: List[str] = []
    seen_cits = set()
    for raw_law_n, art_no, post_sub in UNIVERSAL_STATUTE_REGEX.findall(clean_text):
        law_n = re.sub(r"^(?:依|依據|按|違反|適用|參照|準用|就|於|及|與|或)", "", raw_law_n).strip() or raw_law_n
        norm_art = art_no.replace("之", "-")
        if post_sub and "-" not in norm_art:
            norm_art = f"{norm_art}-{post_sub}"
        c_str = f"{law_n}第{norm_art}條"
        if c_str not in seen_cits:
            seen_cits.add(c_str)
            citations.append(c_str)

    # 2. 檢測歷審裁判案號
    history_instances = extract_instance_history(clean_text, current_case_id=title)

    # 3. 檢測純程序性駁回（聚焦前 1800 字之主文與理由前段，避免長篇實體判決附帶提及程序背景而誤殺）
    head_text = clean_text[:1800]
    matched_proc_patterns = [pat for pat in PROCEDURAL_DISMISSAL_PATTERNS if re.search(pat, head_text)]

    is_dismissal_phrase = bool(
        re.search(r"(上訴|抗告|聲請|再抗告)(為不合法|不合法)?(，|\s*)(應予|即應|爰予|逕予)?駁回", head_text)
    )
    is_inadmissible_ruling = bool(
        re.search(r"(上訴|抗告|再抗告|聲請)(?:為)?不合法", head_text)
    )
    has_substantive_terms = any(kw in clean_text for kw in SUBSTANTIVE_ISSUE_KEYWORDS)

    # 4. 檢測通常例行裁定
    matched_routine_patterns = [pat for pat in ROUTINE_FACTUAL_PATTERNS if re.search(pat, head_text)]
    is_routine_order = bool(matched_routine_patterns) and not has_substantive_terms and len(clean_text) < 2000

    # 5. 檢測純事實爭點
    matched_factual_patterns = [pat for pat in PURE_FACTUAL_ISSUE_PATTERNS if re.search(pat, clean_text)]
    is_pure_factual = False

    if matched_factual_patterns and not any(
        kw in clean_text for kw in ["大法庭", "見解歧異", "提案", "判例變更", "學說爭鳴", "肯否"]
    ):
        if not has_substantive_terms or len(citations) <= 1:
            is_pure_factual = True

    if not is_pure_factual and not matched_proc_patterns and len(clean_text) > 150:
        is_evidentiary_dispute = bool(
            re.search(
                r"(證人.*之證言|監視器畫面|估價單|煞車痕|酒精濃度測定|過失比例|借款是否交付|簽名是否真實)",
                clean_text,
            )
        )
        has_legal_doctrine = bool(
            re.search(
                r"(構成要件|法律效果|法律上原因|違法性|故意過失之界定|契約之定性|無權處分|侵權行為責任|法律保留|比例原則|法律解釋|適用法規)",
                clean_text,
            )
        )
        if is_evidentiary_dispute and not has_legal_doctrine and not has_substantive_terms and len(citations) <= 1:
            is_pure_factual = True

    # 判定排除類型與原因
    is_procedural = False
    discard_reason = ""
    issue_type = "實質法律爭點"

    # 情境 A: 純程序駁回（修復：須為短篇且缺乏實質論辯，或明文宣告程式不合法且為裁定／短文）
    if matched_proc_patterns and (is_dismissal_phrase or "應予駁回" in head_text or "上訴駁回" in head_text):
        is_short_without_substance = (len(clean_text) < 1500 and not has_substantive_terms)
        is_clear_inadmissible_order = (
            is_inadmissible_ruling
            and ("裁定" in (doc_type or "") or "裁定" in head_text[:80])
            and len(clean_text) < 2200
            and len(citations) <= 2
        )
        if is_short_without_substance or is_clear_inadmissible_order:
            is_procedural = True
            issue_type = "純程序駁回"
            if "未繳納" in head_text and ("裁判費" in head_text or "訴訟費用" in head_text):
                discard_reason = "【純程序駁回】未依法繳納訴訟或裁判費，經裁定命補正逾期未補正，屬程式欠缺之純程序裁定，無實體法律爭點。"
            elif "未委任律師" in head_text:
                discard_reason = "【純程序駁回】民事或刑事訴訟提起第三審未依法委任律師為代理人，程式不合法逕予駁回，欠缺實體法律爭點。"
            elif "未具體指摘" in head_text or "未具體指明" in head_text:
                discard_reason = "【程序駁回】上訴理由僅就原審取捨證據為指摘，未具體表明原判決違背法令要件，上訴不合法駁回。真實實體法律爭點位於【原審實體判決】中。"
            elif "逾期" in head_text and ("上訴" in head_text or "抗告" in head_text):
                discard_reason = "【純程序駁回】上訴或抗告已逾法定不變期間，程式不合法駁回，無法律爭點。"
            else:
                discard_reason = "【純程序駁回】本件裁判屬法定程式不合之形式駁回裁定，欠缺實體法律爭點論辯。"

    # 情境 B: 純事實爭點排除
    elif is_pure_factual:
        is_procedural = True
        issue_type = "純事實爭點"
        discard_reason = (
            "【純事實爭點・排除納入】本裁判之實質爭執僅限於原審採證認事、證人證詞憑信性、"
            "事故現場經過、單據真偽或事實審自由心證職權行使，欠缺實質法律爭點，依規定予以排除。"
        )

    # 情境 C: 單純例行量刑或處分裁定
    elif is_routine_order:
        is_procedural = True
        issue_type = "例行事實裁定"
        discard_reason = "【例行性事實裁定】屬於通常定應執行刑、易科罰金或無法律爭議之通常裁量，欠缺實體法條要件涵攝與法理爭鳴價值。"

    # 情境 D: 字數極短 (< 350 字) 且通篇為駁回且無實體條文
    elif len(clean_text) < 350 and ("駁回" in clean_text or "不合法" in clean_text) and not citations:
        is_procedural = True
        issue_type = "短文無爭點"
        discard_reason = "【篇幅過短/欠缺爭點】內文字數過短且無實體法規論理，不具備法學實體爭點與 IRAC 實質分析價值。"

    # 綜合評分 (0 ~ 100)
    substantive_score = 80
    if is_procedural or is_pure_factual:
        substantive_score = 15 if history_instances else 5
    else:
        if has_substantive_terms:
            substantive_score += 15
        if len(citations) >= 2:
            substantive_score += 10
        if len(clean_text) > 1500:
            substantive_score += 10
        substantive_score = min(100, substantive_score)

    has_legal_issue = not is_procedural and not is_pure_factual

    # 尋找承載真實爭點之歷審判決
    substantive_prior = None
    if history_instances:
        for inst in history_instances:
            if "高等" in inst.get("court", "") or "第二審" in inst.get("role", "") or "原審" in inst.get("role", ""):
                substantive_prior = inst
                break
        if not substantive_prior:
            substantive_prior = history_instances[0]

    issue_density = (
        "無 (純程序性或純事實爭點裁判)"
        if not has_legal_issue
        else ("高 (具備多項核心實體法律爭點)" if substantive_score >= 85 else "中 (具備基礎法律爭點)")
    )

    return {
        "has_legal_issue": has_legal_issue,
        "issue_type": issue_type,
        "is_pure_factual_dispute": is_pure_factual,
        "is_procedural_dismissal": (is_procedural and not is_pure_factual and not is_routine_order),
        "is_routine_factual_order": is_routine_order,
        "discard_reason": discard_reason,
        "substantive_score": substantive_score,
        "issue_density": issue_density,
        "extracted_history_instances": history_instances,
        "substantive_prior_instance": substantive_prior,
        "legal_citations_detected": citations,
    }


def extract_instance_history(text: str, current_case_id: str = "") -> List[Dict[str, Any]]:
    """
    從裁判書內文或案號中，全自動萃取「歷審裁判案號」(Instance History Chain)。
    模式 B 無法確認具體法院名稱時，嚴禁捏造「臺灣臺北地方法院」或「臺灣高等法院」，一律標示未具名審級。
    """
    if not text or len(text.strip()) < 15:
        return []

    results: List[Dict[str, Any]] = []
    seen_keys = set()
    clean_cur = re.sub(r"[\s\-_，,。號字第（）()]+", "", str(current_case_id)).lower()

    cur_year, cur_track, cur_no = "", "", ""
    if current_case_id:
        m_cur = re.search(r"([0-9]{1,3})\s*年度?\s*([^0-9\s，,。]{1,8}?)\s*字?\s*第?\s*([0-9]+)\s*號", str(current_case_id))
        if m_cur:
            cur_year, cur_track, cur_no = (
                m_cur.group(1),
                m_cur.group(2).replace("字", "").replace("第", ""),
                m_cur.group(3),
            )

    # 模式 A: 法院全名 + 年度 + 字軌 + 號數 + 判決/裁定
    pattern_standard = re.compile(
        rf"{COURT_NAME_PATTERN}[^\n\r]{{0,35}}?([0-9]{{1,3}})\s*年度?\s*([^0-9\s，,。]{{1,8}}?)\s*字?\s*第?\s*([0-9]+)\s*號\s*(判決|裁定)?"
    )
    for m in pattern_standard.finditer(text):
        court_raw = m.group(1).strip()
        year = m.group(2).strip()
        track = m.group(3).strip().replace("字", "").replace("第", "")
        no = m.group(4).strip()
        doc_type = m.group(5) or ("裁定" if "裁" in track else "判決")

        clean_match = f"{court_raw}{year}{track}{no}".lower()
        if clean_cur and (clean_match == clean_cur or clean_match in clean_cur or clean_cur in clean_match):
            continue
        if cur_year and cur_no and year == cur_year and no == cur_no and (track in cur_track or cur_track in track):
            continue
        if clean_match in seen_keys:
            continue

        seen_keys.add(clean_match)
        role = _determine_instance_role(court_raw, track, doc_type, m.start(), text)
        action = _determine_instance_action(m.start(), text)

        full_cid = f"{court_raw} {year} 年度{track}字第 {no} 號{doc_type}"
        results.append({
            "case_id": full_cid,
            "court": court_raw,
            "year": year,
            "track": track,
            "no": no,
            "doc_type": doc_type,
            "role": role,
            "action": action,
            "snippet": text[max(0, m.start() - 40):min(len(text), m.end() + 60)].replace("\n", " ").strip(),
        })

    # 模式 B: 括號中之案號（如「原審判決（108年度上字第567號）」）——僅在附近找得到真實法院才填入，否則標示未具名
    pattern_paren = re.compile(
        r"(原審|第一審|前審|二審|本院前次發回)[^\n\r]{0,25}?[（(]\s*([0-9]{1,3})\s*年度?\s*([^0-9\s，,。]{1,8}?)\s*字?\s*第?\s*([0-9]+)\s*號\s*[)）]"
    )
    for m in pattern_paren.finditer(text):
        ctx_word = m.group(1)
        year = m.group(2).strip()
        track = m.group(3).strip().replace("字", "").replace("第", "")
        no = m.group(4).strip()

        # 先檢查同案號是否已由模式 A 精確捕獲
        if any(r["year"] == year and r["track"] == track and r["no"] == no for r in results):
            continue

        # 嘗試從前文 80 字內抓取真實法院名，查無則絕不捏造地院/高院
        nearby_before = text[max(0, m.start() - 80):m.start()]
        c_matches = re.findall(COURT_NAME_PATTERN, nearby_before)
        if c_matches:
            court_resolved = c_matches[-1].strip()
        elif "第一審" in ctx_word:
            court_resolved = "第一審法院（未具名）"
        else:
            court_resolved = "原審法院（未具名）"

        doc_type = "裁定" if "裁" in track or "抗" in track else "判決"
        clean_match = f"{court_resolved}{year}{track}{no}".lower()
        if clean_cur and clean_match == clean_cur:
            continue
        if clean_match in seen_keys:
            continue

        seen_keys.add(clean_match)
        role = (
            "原審裁判 (第二審上訴審)"
            if "原審" in ctx_word
            else ("第一審裁判 (事實審)" if "第一審" in ctx_word else "歷審相關裁判")
        )
        action = _determine_instance_action(m.start(), text)

        results.append({
            "case_id": f"{court_resolved} {year} 年度{track}字第 {no} 號{doc_type}",
            "court": court_resolved,
            "year": year,
            "track": track,
            "no": no,
            "doc_type": doc_type,
            "role": role,
            "action": action,
            "snippet": text[max(0, m.start() - 30):min(len(text), m.end() + 50)].replace("\n", " ").strip(),
        })

    return results


def _determine_instance_role(court: str, track: str, doc_type: str, pos: int, text: str) -> str:
    nearby_context = text[max(0, pos - 50):min(len(text), pos + 50)]
    if "更審" in nearby_context or "更一" in track or "更二" in track or "更" in track:
        return "更審裁判 (高等法院更審)"
    if "大法庭" in court or "大字" in track:
        return "大法庭終局定錨裁定"
    if "第一審" in nearby_context or "原起訴" in nearby_context:
        if "地方法院" in court or not any(k in track for k in ["上", "抗"]):
            return "第一審裁判 (事實審初審)"
    if "原審" in nearby_context or "第二審" in nearby_context:
        return "原審裁判 (上一審級/事實審)"
    if "最高" in court:
        return "第三審法律審裁判"
    if "高等" in court or any(k in track for k in ["上", "重上", "上易"]):
        return "第二審上訴審裁判"
    if "地方法院" in court or any(k in track for k in ["訴", "重訴", "易", "簡"]):
        return "第一審事實審裁判"
    return "歷審關聯裁判"


def _determine_instance_action(pos: int, text: str) -> str:
    nearby_context = text[max(0, pos - 100):min(len(text), pos + 200)]
    if re.search(r"原判決廢棄[，,\s]*發回", nearby_context) or "發回更審" in nearby_context:
        return "廢棄發回更審"
    if re.search(r"原判決廢棄[，,\s]*改判", nearby_context) or "自為改判" in nearby_context:
        return "廢棄自為改判"
    if "上訴駁回" in nearby_context or "維持原判" in nearby_context:
        return "維持原判 (駁回上訴)"
    if "抗告駁回" in nearby_context or "維持原裁定" in nearby_context:
        return "維持原裁定 (駁回抗告)"
    if "原處分撤銷" in nearby_context:
        return "撤銷原處分"
    return "審級審理中"


def format_instance_evolution_markdown(instances: List[Dict[str, Any]], current_case_id: str = "") -> str:
    if not instances:
        return "本裁判內文中未直接引述其他審級案號（可能為初審裁判或獨立終局審裁判）。"

    rows = []
    pipeline_parts = []
    for i, inst in enumerate(instances, 1):
        cid = inst.get("case_id", "")
        role = inst.get("role", "關聯審級")
        action = inst.get("action", "審理")
        court = inst.get("court", "")
        rows.append(f"| {i} | **{role}** | `{cid}` | {court} | :blue[{action}] |")
        pipeline_parts.append(f"【{role}：{cid[:18]}】")

    if current_case_id:
        pipeline_parts.append(f"🌟 **【當前研析：{current_case_id[:18]}】**")

    pipeline_str = " ➔ ".join(pipeline_parts)
    table_header = (
        "\n| 審級序 | 審級角色 | 歷審裁判案號 | 承審法院 | 裁判結果 / 審理關係 |\n"
        "| :---: | :--- | :--- | :--- | :--- |\n"
    )
    return (
        f"#### 🌿 裁判審級更迭脈絡鏈 (Judgement History Pipeline)\n\n"
        f"`{pipeline_str}`\n\n{table_header}\n" + "\n".join(rows) + "\n"
    )
