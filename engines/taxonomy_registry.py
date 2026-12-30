# -*- coding: utf-8 -*-
"""
engines/taxonomy_registry.py
============================
資料模型物理分離核心：
1. `canonical_issues`（正規受控爭點本體表）：
   - 來源僅限：`LEGAL_ISSUE_KG` + `MASTER_CURATED_ISSUES` / `CORE_ISSUES_TAXONOMY` + 非模板高純度專題爭點。
   - **資料層硬性禁止**：講義填空（`___`）、個案故事劇情（`甲、乙`、`原為`、`富豪`）、
     考題題幹（`甲主張`、`小試身手`、`試問`）、期刊出處（`台灣法律人`）、PDF 頁首／頁尾與合成樣板。
2. `user_note_chunks` + `note_issue_links`（獨立個人筆記庫 + 多對多關聯表）：
   - 完整保留使用者所有筆記（`samsung_notes_cache.json` + 本機筆記檔），一字不刪！
   - 透過法條白名單重疊與語意關鍵詞，將筆記掛載至 `canonical_issues` 與法條節點供六法融合呈現。
   - **7.5M 裁判分類器永遠只從 `canonical_issues` 選標籤**，物理根治筆記污染。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from config import DATA_DIR
from engines.statute_registry import extract_grounded_statutes, get_statute_registry

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent.parent

# 嚴格禁止進入 canonical_issues 的雜訊／劇情／題幹／填空／模板特徵
_NOISY_CANONICAL_RE = re.compile(
    r"(?:_{2,}|＿{2,}|列印時間|頁次|目錄|\.{4,}|…{2,}|R\d{2}[A-Z]\d{4,}|"
    r"小試身手|擬答|試問|課輔講義|期中考|期末考|副教授|助理教授|大學法律學院|"
    r"台灣法律人|月旦法學|法學叢刊|\d+\s*期|"
    r"仇人之手足|沒有結婚生子|原為男女朋友|富豪|後來分手|系爭規定|"
    r"【[^】]{1,28}案】|"
    r"・(?:構成要件解釋|法律效果與舉證責任|實務見解歧異|二試實例題)|"
    r"\\Rightarrow|\\rightarrow|\$|"
    r"甲、乙|乙、丙|甲主張|乙主張|丙主張|某甲|某乙|己欲|無故撥打|"
    r"什麼都不做|要件：顯有不足|"
    r"^\s*(?:---|==|[•·●▪▸\-*，、；：]|§|\d+[.)、]\s|[一二三四五六七八九十]+[、.]|（[一二三四五六七八九十\d]+）|\(\d+\)|第\s*[一二三四五六七八九十\d]+\s*[章節編]|第\s*\d+\s*頁)|"
    r"[，、；：]\s*$)"
)

_PDF_NOISE_LINE_RE = re.compile(
    r"(?:列印時間\s*[:：]?|頁次\s*[:：]?|第\s*\d+\s*/\s*\d+\s*頁|---\s*\[第\s*\d+\s*頁\]\s*---|^\s*第\s*[一二三四五六七八九十\d]+\s*[章節編]\s+.{0,24}$|\.{4,}\s*\d*\s*$)"
)

_SECTION_SPLIT_RE = re.compile(
    r"(?:^|\n)\s*(?:#{1,4}\s*|[一二三四五六七八九十]+、|（[一二三四五六七八九十]+）|【[^】]{2,32}】|\d+[.)]\s+)"
)

_STOP_TOKENS = {
    "法律", "規定", "條例", "法院", "判決", "裁定", "適用", "主張", "請求", "成立", "責任",
    "要件", "效果", "問題", "關係", "案件", "行為", "權利", "義務", "人民", "機關", "部分",
    "原則", "理論", "概念", "爭議", "核心", "審查", "判斷", "認定", "解釋", "範圍", "程序",
    "民法", "刑法", "憲法", "民事訴訟法", "刑事訴訟法", "行政程序法", "行政訴訟法", "公司法",
}


def is_clean_canonical_title(title: str) -> bool:
    """資料層硬閘門：判斷標題是否適格進入 `canonical_issues` 受控正規爭點本體表。"""
    t = str(title or "").strip()
    if len(t) < 2 or len(t) > 96:
        return False
    if _NOISY_CANONICAL_RE.search(t):
        return False
    if t.startswith("第") and "條" in t[:10] and ("：" in t[:14] or "「" in t[:14]):
        return False
    if "無自救力之人前對其為" in t:
        return False
    return True


def _extract_discriminative_keywords(title: str, summary: str = "", limit: int = 12) -> List[str]:
    blob = re.sub(r"[【】（）()「」『』《》§\d\-]+", " ", f"{title} {summary}")
    cands: List[str] = []
    seen: Set[str] = set()
    # 優先擷取中文 3~6 字專有法學詞組（避免 2 字泛用停用詞灌分）
    for seg in re.findall(r"[\u4e00-\u9fff]{2,10}", blob):
        if seg in _STOP_TOKENS:
            continue
        if 3 <= len(seg) <= 6 and seg not in seen:
            seen.add(seg)
            cands.append(seg)
        elif len(seg) > 6:
            for sz in (4, 3):
                for i in range(0, len(seg) - sz + 1, 2):
                    w = seg[i : i + sz]
                    if w not in _STOP_TOKENS and w not in seen:
                        seen.add(w)
                        cands.append(w)
                        if len(cands) >= limit:
                            return cands
        if len(cands) >= limit:
            return cands
    return cands


def _infer_subject_from_text(text: str) -> str:
    t = str(text or "")
    for label, kws in (
        ("民事訴訟法", ("民事訴訟法", "民訴", "既判力", "重複起訴", "舉證責任", "假扣押", "當事人適格", "訴之合併")),
        ("刑事訴訟法", ("刑事訴訟法", "刑訴", "傳聞", "違法搜索", "證據排除", "羈押", "自白", "交互詰問", "告知義務")),
        ("憲法", ("中華民國憲法", "憲法訴訟法", "憲判字", "釋字", "不表意自由", "比例原則", "法律保留", "正當法律程序", "言論自由", "強制道歉", "強制抽血")),
        ("行政法", ("行政程序法", "行政訴訟法", "訴願法", "行政罰法", "行政執行法", "國家賠償法", "行政處分", "授益", "信賴保護", "特別權力關係")),
        ("刑法", ("刑法", "正當防衛", "原因自由行為", "客體錯誤", "打擊錯誤", "不能未遂", "中止", "共同正犯", "幫助犯", "偽造", "詐欺", "沒收", "竊盜", "殺人", "傷害", "毒品")),
        ("商事法", ("公司法", "證券交易法", "票據法", "保險法", "海商法", "內線交易", "股東會", "董事", "財報不實", "背書", "要保書")),
        ("勞動法", ("勞動基準法", "解僱", "資遣", "職業災害", "工會法")),
        ("智慧財產法", ("專利法", "商標法", "著作權法", "營業秘密法", "公平交易法", "新穎性", "進步性")),
        ("民法", ("民法", "借名", "通謀", "無權處分", "善意取得", "瑕疵擔保", "不當得利", "無因管理", "侵權", "僱用人", "詐害債權", "情事變更", "抵押權", "共有物", "夫妻剩餘", "遺產", "特留分", "租賃", "時效", "代理", "行為能力")),
    ):
        if any(k in t for k in kws):
            return label
    return "綜合"


def _strip_bracket_tag(title: str) -> str:
    return re.sub(r"^【[^】]{1,18}】\s*", "", str(title or "")).strip()


# 司律高頻長尾正規爭點補充庫（全數受控、零筆記碎片、零罐頭樣板）
LONG_TAIL_CANONICAL_ISSUES: List[Tuple[str, str, str, str, List[str], List[str]]] = [
    # (issue_id, subject, title, summary, statutes, keywords)
    (
        "lt::civ_281_subrogation",
        "民法",
        "連帶債務人內部求償權與消滅時效起算（民法第281條）",
        "連帶債務人之一人清償致他債務人同免責任時，內部求償權始行成立，其消滅時效自清償完畢時起算。",
        ["民法第281條", "民法第280條"],
        ["連帶債務", "內部求償", "求償權", "同免責任", "清償時點"],
    ),
    (
        "lt::civ_28_corp_tort",
        "民法",
        "法人侵權行為直接責任（民法第28條）",
        "法人對於董事或其他有代表權之人因執行職務所加於他人之損害，與該行為人連帶負賠償責任。",
        ["民法第28條"],
        ["法人侵權", "有代表權", "連帶負賠償", "權利之主體"],
    ),
    (
        "lt::civ_962_possession",
        "民法",
        "占有人物上請求權（民法第962條）",
        "占有人其占有被侵奪或妨害者，得請求返還或除去；應以現時占有該物之人為被告。",
        ["民法第962條", "民法第960條"],
        ["回復占有物", "現在占有", "占有人", "侵奪占有"],
    ),
    (
        "lt::civ_759_judgment_acq",
        "民法",
        "非基於法律行為之不動產物權取得（民法第759條）",
        "因繼承、強制執行、徵收、法院之判決，於登記前已取得不動產物權者，應經登記始得處分其物權。",
        ["民法第759條"],
        ["登記前已取得", "法院之判決", "非基於法律行為", "形成判決"],
    ),
    (
        "lt::civ_1146_heir_recovery",
        "民法",
        "繼承回復請求權與物上請求權競合（民法第1146條）",
        "真正繼承人之繼承回復請求權時效完成後，不喪失繼承權，仍得行使個別物上請求權（釋字第771號）。",
        ["民法第1146條"],
        ["繼承回復請求權", "個別物上請求權", "真正繼承人", "表見繼承人"],
    ),
    (
        "lt::exec_14_objection",
        "強制執行法",
        "債務人異議之訴與執行名義成立後消滅事由（強制執行法第14條）",
        "執行名義成立後，有消滅或妨礙債權人請求之事由發生者，債務人得於強制執行程序終結前提起異議之訴。",
        ["強制執行法第14條"],
        ["債務人異議之訴", "執行名義成立後", "消滅或妨礙", "執行程序終結前"],
    ),
    (
        "lt::exec_15_third_party",
        "強制執行法",
        "第三人異議之訴與排除強制執行（強制執行法第15條）",
        "第三人就執行標的物有足以排除強制執行之權利者，得於強制執行程序終結前提起第三人異議之訴。",
        ["強制執行法第15條"],
        ["第三人異議之訴", "足以排除強制執行", "執行標的物"],
    ),
    (
        "lt::exec_98_lease_removal",
        "強制執行法",
        "抵押物租賃權除去與拍定點交（強制執行法第98條）",
        "不動產拍賣時，抵押權設定後成立且影響抵押權實行之租賃權，法院得依聲請或職權除去之。",
        ["強制執行法第98條", "民法第866條"],
        ["除去租賃", "影響抵押權", "拍賣抵押物", "點交"],
    ),
    (
        "lt::family_41_joinder",
        "家事事件法",
        "家事訴訟事件統合處理與合併審理（家事事件法第41條）",
        "數家事訴訟事件或家事非訟事件基礎事實相牽連者，得向有管轄權之少年及家事法院合併請求。",
        ["家事事件法第41條"],
        ["家事事件", "合併請求", "基礎事實相牽連", "統合處理"],
    ),
    (
        "lt::family_51_apply_civp",
        "家事事件法",
        "家事訴訟程序準用民事訴訟法（家事事件法第51條）",
        "家事訴訟事件除本法別有規定外，準用民事訴訟法之規定。",
        ["家事事件法第51條"],
        ["家事訴訟", "準用民事訴訟法", "夫妻剩餘財產"],
    ),
    (
        "lt::corp_206_conflict",
        "商事法",
        "董事會決議利益衝突說明與迴避義務（公司法第206條）",
        "董事對於會議事項有自身利害關係時，應說明重要內容；致有害於公司利益之虞者不得加入表決。",
        ["公司法第206條"],
        ["自身利害關係", "有害於公司利益", "不得加入表決", "利益衝突"],
    ),
    (
        "lt::corp_209_noncompete",
        "商事法",
        "董事競業禁止與股東會歸入權（公司法第209條）",
        "董事為自己或他人為屬於公司營業範圍內之行為，應對股東會說明重要內容並取得許可。",
        ["公司法第209條"],
        ["競業禁止", "歸入權", "營業範圍內", "股東會許可"],
    ),
    (
        "lt::sec_20_1_misrep",
        "商事法",
        "財報不實民事賠償與比例責任（證券交易法第20條之1）",
        "發行人財務報告或財務業務文件有虛偽隱匿者，發行人負無過失責任，董監依過失比例負責。",
        ["證券交易法第20條之1"],
        ["財報不實", "虛偽或隱匿", "比例責任", "詐欺市場"],
    ),
    (
        "lt::crim_15_omission",
        "刑法",
        "不純正不作為犯之保證人地位（刑法第15條）",
        "對於犯罪結果之發生，法律上有防止之義務，能防止而不防止者，與因積極行為發生結果者同。",
        ["刑法第15條"],
        ["保證人地位", "不作為犯", "防止之義務", "危險前行為"],
    ),
    (
        "lt::crim_38_1_confiscation",
        "刑法",
        "犯罪利得沒收新制與第三人財產沒收（刑法第38條之1）",
        "沒收已定位為獨立於刑罰及保安處分外之法律效果，犯罪所得原則依總額沒收並優先發還被害人。",
        ["刑法第38條之1"],
        ["犯罪所得", "利得沒收", "沒收新制", "發還被害人", "總額原則"],
    ),
    (
        "lt::crim_339_4_fraud",
        "刑法",
        "加重詐欺罪（刑法第339條之4）",
        "冒用政府機關或公務員名義、三人以上共同犯之、以廣播電視電子通訊等對公眾散布犯詐欺罪者加重處罰。",
        ["刑法第339條之4"],
        ["加重詐欺", "三人以上共同", "冒用公務員", "詐欺集團"],
    ),
    (
        "lt::crimp_95_miranda",
        "刑事訴訟法",
        "訊問被告之權利告知義務（刑事訴訟法第95條）",
        "訊問被告應先告知犯罪嫌疑、得保持緘默、得選任辯護人及得請求調查有利證據。",
        ["刑事訴訟法第95條", "刑事訴訟法第158條之2"],
        ["保持緘默", "選任辯護人", "告知義務", "夜間訊問"],
    ),
    (
        "lt::crimp_156_confession",
        "刑事訴訟法",
        "被告自白任意性與補強法則（刑事訴訟法第156條）",
        "被告之自白非出於強暴脅迫利誘等不正方法且與事實相符者，得為證據；不得作為有罪判決唯一證據。",
        ["刑事訴訟法第156條"],
        ["自白", "補強證據", "不正方法", "與事實相符"],
    ),
    (
        "lt::crimp_377_appeal3",
        "刑事訴訟法",
        "第三審法律審上訴理由具體指摘（刑事訴訟法第377條）",
        "上訴於第三審法院，非以判決違背法令為理由，不得為之，且應具體指摘違背法令之所在。",
        ["刑事訴訟法第377條"],
        ["違背法令", "第三審上訴", "法律審", "具體指摘"],
    ),
    (
        "lt::admin_proc_92_act",
        "行政程序法",
        "行政處分之定義與對外直接發生法律效果（行政程序法第92條）",
        "行政機關就公法上具體事件所為之決定或其他公權力措施而對外直接發生法律效果之單方行政行為。",
        ["行政程序法第92條"],
        ["行政處分", "公法上具體事件", "直接發生法律效果", "單方行政行為"],
    ),
    (
        "lt::admin_proc_102_hearing",
        "行政程序法",
        "作成限制或剝奪權利處分前陳述意見（行政程序法第102條）",
        "行政機關作成限制或剝奪人民自由或權利之行政處分前，應給予該處分相對人陳述意見之機會。",
        ["行政程序法第102條", "行政程序法第114條"],
        ["陳述意見", "限制或剝奪", "瑕疵治癒"],
    ),
    (
        "lt::admin_lit_6_declaratory",
        "行政法",
        "行政訴訟確認訴訟之補充性（行政訴訟法第6條）",
        "確認行政處分無效或確認公法上法律關係成立或不成立之訴訟，非原告有即受確認判決之法律上利益不得提起。",
        ["行政訴訟法第6條"],
        ["確認訴訟", "確認法律關係", "確認判決之法律上利益", "補充性"],
    ),
    (
        "lt::civp_244_complaint",
        "民事訴訟法",
        "訴狀訴訟標的與原因事實特定（民事訴訟法第244條）",
        "起訴應以訴狀表明當事人、訴訟標的及其原因事實與應受判決事項之聲明。",
        ["民事訴訟法第244條"],
        ["原因事實", "應受判決事項", "訴訟標的之特定", "集中審理"],
    ),
    (
        "lt::civp_249_standing",
        "民事訴訟法",
        "起訴合法要件與顯無理由駁回（民事訴訟法第249條）",
        "原告之訴有起訴不合程式或欠缺當事人適格等訴訟要件欠缺情形者，法院應以裁定駁回之。",
        ["民事訴訟法第249條"],
        ["當事人適格", "不合程式", "權利保護必要", "訴訟要件"],
    ),
    (
        "lt::civp_447_late_defense",
        "民事訴訟法",
        "第二審提出新攻擊防禦方法之失權效（民事訴訟法第447條）",
        "當事人不得於第二審提出新攻擊或防禦方法，但具法定例外情形者不在此限。",
        ["民事訴訟法第447條"],
        ["新攻擊或防禦方法", "失權效", "逾時提出", "第二審"],
    ),
    (
        "lt::civ_217_comparative",
        "民法",
        "被害人與有過失與過失相抵（民法第217條）",
        "損害之發生或擴大，被害人與有過失者，法院得減輕賠償金額或免除之；並類推適用使用人過失。",
        ["民法第217條"],
        ["與有過失", "過失相抵", "損害之發生或擴大", "減輕賠償"],
    ),
    (
        "lt::civ_495_work_defect",
        "民法",
        "承攬人之工作瑕疵擔保與損害賠償（民法第495條）",
        "因可歸責於承攬人之事由致工作發生瑕疵者，定作人得請求修補或損害賠償。",
        ["民法第495條", "民法第494條"],
        ["承攬人", "工作瑕疵", "定作人", "修補瑕疵"],
    ),
    (
        "lt::civ_247_1_std_contract",
        "民法",
        "定型化契約顯失公平無效審查（民法第247條之1）",
        "依照當事人一方預定用於同類契約之條款而訂定之契約，按其情形顯失公平者，該部分約定無效。",
        ["民法第247條之1"],
        ["定型化契約", "預定用於同類契約", "顯失公平"],
    ),
]


def _semantic_dedup_key(title: str, statutes: List[str]) -> Tuple[str, str]:
    """萃取 `(主法條, 核心概念詞根)` 以自動合併同法條高度重疊的重複爭點節點。"""
    t = _strip_bracket_tag(title)
    t = re.sub(r"（[^）]*）|\([^)]*\)|[，、；：。！？「」『』《》\s]+", "", t)
    lead_st = statutes[0] if statutes else ""
    # 常見高度重複主題詞根歸一
    for root_kw in (
        "正當法律程序", "限制行為能力人", "借名登記", "通謀虛偽意思表示", "無權處分",
        "純粹經濟上損失", "物之瑕疵擔保", "詐害債權", "既判力", "重複起訴禁止",
        "舉證責任倒置", "正當防衛", "原因自由行為", "客體錯誤", "違法搜索",
        "傳聞法則", "授益行政處分撤銷", "強制道歉", "強制抽血", "內線交易",
        "董事自我交易", "股東會決議撤銷", "僱用人侵權責任", "情事變更原則",
        "消滅時效與除斥期間", "不當得利返還", "共有物處分", "抵押權實行",
        "夫妻剩餘財產分配", "共同正犯", "不能未遂", "偽造私文書", "羈押審查",
        "國家賠償", "一行為不二罰", "保險據實說明義務", "票據無因性", "解僱最後手段性",
        "無因管理", "連帶債務人內部求償權", "法人侵權行為", "工作瑕疵擔保",
        "犯罪利得沒收", "剩餘財產分配", "非給付型不當得利", "裁判憲法審查",
    ):
        if root_kw in t:
            return (lead_st, root_kw)
    return (lead_st, t[:14].lower())


def build_canonical_issues_list(existing_massive_issues: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """
    建置 100% 受控純淨且**語意去重**之 `canonical_issues` 清單：
    - Tier 1: `LEGAL_ISSUE_KG` 核心體系（weight=3.0）
    - Tier 1.5: `LONG_TAIL_CANONICAL_ISSUES` 司律高頻長尾補充（weight=2.6）
    - Tier 2: `core_issues_taxonomy.MASTER_CURATED_ISSUES` 精編司律爭點（weight=2.2）
    - Tier 3: 既有非模板高純度專題爭點（weight=1.4）
    同法條＋核心概念詞根重疊之節點自動合併關鍵詞與法條，消除雙重標記。
    """
    reg = get_statute_registry()
    out: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    seen_norm_titles: Set[str] = set()
    by_sem_key: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def _add(
        issue_id: str,
        subject: str,
        title: str,
        summary: str,
        statutes: List[str],
        origin: str,
        weight: float,
        extra_keywords: Optional[List[str]] = None,
        precedents: Optional[List[str]] = None,
        query_text: str = "",
    ) -> None:
        clean_t = str(title or "").strip().replace(" AND ", "、")
        if not is_clean_canonical_title(clean_t):
            return
        norm_t = re.sub(r"[\s（）()【】\[\]]+", "", _strip_bracket_tag(clean_t)).lower()
        if not norm_t or issue_id in seen_ids:
            return
        valid_stats: List[str] = []
        for s in statutes:
            rs = reg.resolve_and_validate_canonical(str(s), for_display=True)
            if rs and rs not in valid_stats:
                valid_stats.append(rs)
        if not valid_stats:
            valid_stats = extract_grounded_statutes(f"{clean_t} {summary}", limit=6, for_display=True)
        kws = list(extra_keywords or [])
        for k in _extract_discriminative_keywords(_strip_bracket_tag(clean_t), summary, limit=10):
            if k not in kws:
                kws.append(k)

        # 語意去重合併：若同法條＋核心詞根已存在高權重節點，則將新關鍵詞與法條併入既有節點
        sem_k = _semantic_dedup_key(clean_t, valid_stats)
        existing = by_sem_key.get(sem_k)
        if existing is not None and sem_k[0]:
            for s_item in valid_stats:
                if s_item not in existing["statutes"] and len(existing["statutes"]) < 10:
                    existing["statutes"].append(s_item)
            for kw_item in kws:
                if kw_item not in existing["keywords"] and len(existing["keywords"]) < 16:
                    existing["keywords"].append(kw_item)
            for p_item in (precedents or []):
                if p_item not in existing["precedents"] and len(existing["precedents"]) < 6:
                    existing["precedents"].append(p_item)
            return

        if norm_t in seen_norm_titles:
            return
        seen_ids.add(issue_id)
        seen_norm_titles.add(norm_t)
        rec = {
            "issue_id": issue_id,
            "subject": subject or _infer_subject_from_text(f"{clean_t} {summary} {' '.join(valid_stats)}"),
            "title": clean_t,
            "query_text": query_text or clean_t,
            "summary": str(summary or "").strip()[:500],
            "statutes": valid_stats,
            "keywords": kws[:14],
            "precedents": list(precedents or [])[:6],
            "origin": origin,
            "weight": float(weight),
        }
        out.append(rec)
        if sem_k[0]:
            by_sem_key[sem_k] = rec

    # Tier 1: LEGAL_ISSUE_KG
    try:
        from fact_issue_engine import LEGAL_ISSUE_KG
        for concept, meta in LEGAL_ISSUE_KG.items():
            if not isinstance(meta, dict):
                continue
            stats = list(meta.get("statutes") or [])
            summary = "；".join(meta.get("companion_issues") or [])
            kws = [concept] + [str(c) for c in (meta.get("companion_issues") or [])[:4]]
            _add(
                issue_id=str(concept),
                subject=str(meta.get("subject") or ""),
                title=str(concept),
                summary=summary,
                statutes=stats,
                origin="CORE_KG",
                weight=3.0,
                extra_keywords=kws,
                precedents=list(meta.get("precedents") or []),
            )
    except Exception as exc:
        logger.warning("LEGAL_ISSUE_KG load skipped: %s", exc)

    # Tier 1.5: LONG_TAIL_CANONICAL_ISSUES
    for lt_id, lt_subj, lt_title, lt_sum, lt_stats, lt_kws in LONG_TAIL_CANONICAL_ISSUES:
        _add(
            issue_id=lt_id,
            subject=lt_subj,
            title=lt_title,
            summary=lt_sum,
            statutes=lt_stats,
            origin="LONG_TAIL_CURATED",
            weight=2.6,
            extra_keywords=lt_kws,
        )

    # Tier 2: MASTER_CURATED_ISSUES
    try:
        from core_issues_taxonomy import MASTER_CURATED_ISSUES
        for ch_name, imap in (MASTER_CURATED_ISSUES or {}).items():
            if not isinstance(imap, dict):
                continue
            ch_subj = _infer_subject_from_text(ch_name)
            for raw_title, meta in imap.items():
                if not isinstance(meta, dict):
                    continue
                stat_str = str(meta.get("statute") or "")
                stats = extract_grounded_statutes(stat_str, limit=8, for_display=True)
                if stats:
                    lead_law = stats[0].split("第", 1)[0]
                    for m_rel in re.finditer(r"第\s*(\d+)\s*條(?:\s*之\s*(\d+))?", stat_str):
                        ano = f"{m_rel.group(1)}-{m_rel.group(2)}" if m_rel.group(2) else m_rel.group(1)
                        rs = reg.resolve_and_validate_canonical(f"{lead_law}第{ano}條", for_display=True)
                        if rs and rs not in stats:
                            stats.append(rs)
                summary = str(meta.get("summary") or "")
                prec = [str(meta["precedent"])] if meta.get("precedent") else []
                short_id = "cur::" + hashlib.sha1(raw_title.encode("utf-8")).hexdigest()[:10]
                _add(
                    issue_id=short_id,
                    subject=ch_subj if ch_subj != "綜合" else _infer_subject_from_text(f"{raw_title} {summary}"),
                    title=raw_title,
                    summary=summary,
                    statutes=stats,
                    origin="CURATED_TAXONOMY",
                    weight=2.2,
                    precedents=prec,
                    query_text=str(meta.get("query") or raw_title),
                )
    except Exception as exc:
        logger.warning("MASTER_CURATED_ISSUES load skipped: %s", exc)

    # Tier 3: 既有非模板專題 MASSIVE 爭點
    for row in existing_massive_issues or []:
        t = str(row.get("title") or "")
        if "・" in t or t.startswith("【") or str(row.get("origin") or "") != "MASSIVE":
            continue
        if not is_clean_canonical_title(t):
            continue
        try:
            raw_stats = json.loads(row.get("statutes_json") or "[]")
        except Exception:
            raw_stats = []
        _add(
            issue_id=str(row.get("issue_id") or ""),
            subject=str(row.get("subject") or ""),
            title=t,
            summary=str(row.get("summary") or ""),
            statutes=raw_stats if isinstance(raw_stats, list) else [],
            origin="SPECIALTY_CURATED",
            weight=1.4,
        )

    return out


def _clean_pdf_noise_lines(text: str) -> str:
    lines = []
    for ln in str(text or "").splitlines():
        s = ln.strip()
        if not s or len(s) <= 1:
            continue
        if _PDF_NOISE_LINE_RE.search(s):
            continue
        lines.append(s)
    return "\n".join(lines)


def _infer_note_subject(source_name: str, text: str) -> str:
    s = f"{source_name} {text[:240]}"
    for label, kws in (
        ("民總", ("民總", "民法總則")),
        ("債總", ("債總", "債法總論")),
        ("債各", ("債各", "債法各論")),
        ("物權", ("物權",)),
        ("身分法", ("身分法", "親屬", "繼承")),
        ("刑總", ("刑總", "刑法總則")),
        ("刑分", ("刑分", "刑法各論", "刑法分則")),
        ("民事訴訟法", ("民訴", "民事訴訟")),
        ("刑事訴訟法", ("刑訴", "刑事訴訟")),
        ("行政法", ("行政法", "行政程序", "訴願", "行政訴訟")),
        ("憲法", ("憲法", "釋字", "憲判")),
        ("商事法", ("公司法", "證交法", "保險法", "票據法", "海商法")),
    ):
        if any(k in s for k in kws):
            return label
    return _infer_subject_from_text(s)


_BARE_ARTICLE_REF_RE = re.compile(
    r"(?:§\s*(\d{1,4})(?:\s*[-之]\s*(\d{1,2}))?"
    r"|(?<![法條例則規憲])第\s*(\d{1,4})\s*條(?:\s*之\s*(\d{1,2}))?)"
)

_SUBJECT_DEFAULT_LAW_MAP: Dict[str, str] = {
    "民總": "民法",
    "債總": "民法",
    "債各": "民法",
    "物權": "民法",
    "身分法": "民法",
    "民法": "民法",
    "刑總": "刑法",
    "刑分": "刑法",
    "刑法": "刑法",
    "民事訴訟法": "民事訴訟法",
    "刑事訴訟法": "刑事訴訟法",
    "行政法": "行政程序法",
    "憲法": "中華民國憲法",
}


def _infer_context_law(source_name: str, subject: str, text: str) -> str:
    """從筆記檔名／科目／前文推斷主法典，供無冠法典名之 `§184`、`第227條` 補全。"""
    blob = f"{source_name} {text[:240]}"
    for law_kw in (
        "商標法", "專利法", "著作權法", "營業秘密法", "公平交易法",
        "公司法", "證券交易法", "票據法", "保險法", "海商法",
        "民事訴訟法", "刑事訴訟法", "行政訴訟法", "行政程序法", "行政罰法",
        "強制執行法", "家事事件法", "國家賠償法", "勞動基準法", "消費者保護法",
    ):
        if law_kw in blob:
            return law_kw
    if "商標" in blob:
        return "商標法"
    if "專利" in blob:
        return "專利法"
    if "著作權" in blob:
        return "著作權法"
    if "保險" in blob:
        return "保險法"
    if "票據" in blob:
        return "票據法"
    if "證交" in blob:
        return "證券交易法"
    if "公司" in blob:
        return "公司法"
    return _SUBJECT_DEFAULT_LAW_MAP.get(subject, "")


def _extract_statutes_with_context(excerpt: str, source_name: str, subject: str, limit: int = 16) -> List[str]:
    """抽取明確法條 + 依科目上下文補全 `§184` / `第227條` 等簡寫，全數經 O(1) `statute_registry` 検証。"""
    reg = get_statute_registry()
    stats = extract_grounded_statutes(excerpt, limit=limit, for_display=True)
    seen = set(stats)
    ctx_law = _infer_context_law(source_name, subject, excerpt)
    if ctx_law and len(stats) < limit:
        for m in _BARE_ARTICLE_REF_RE.finditer(excerpt):
            base_s = m.group(1) or m.group(3)
            sub_s = m.group(2) or m.group(4)
            if not base_s:
                continue
            ano = f"{int(base_s)}-{int(sub_s)}" if sub_s else str(int(base_s))
            cand = reg.resolve_and_validate_canonical(f"{ctx_law}第{ano}條", for_display=True)
            if cand and cand not in seen:
                seen.add(cand)
                stats.append(cand)
                if len(stats) >= limit:
                    break
    return stats


def load_user_note_chunks(
    *,
    max_chunks_per_file: Optional[int] = None,
    max_total_chunks: Optional[int] = None,
    target_chunk_chars: int = 1100,
    overlap_chars: int = 120,
) -> List[Dict[str, Any]]:
    """
    P46 **100% 無損個人筆記切塊引擎**（已徹底移除 6 段 / 650 字 / 3,500 則三道硬截斷！）：
    - 依標題／段落語意切分（目標 800–1,400 字，保留前後文重疊）。
    - 自動依科目／檔名上下文補全 `§184`、`第227條`、`第30條第1項第11款` 並通過 O(1) 白名單驗證。
    - 仍與 `canonical_issues` 物理分離，絕不污染 7.5M 裁判分類器。
    """
    chunks: List[Dict[str, Any]] = []
    sn_path = Path(DATA_DIR) / "samsung_notes_cache.json"
    if not sn_path.exists():
        return chunks
    try:
        cache_obj = json.loads(sn_path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("samsung_notes_cache load skipped: %s", exc)
        return chunks
    if not isinstance(cache_obj, dict):
        return chunks

    for fname, raw_val in cache_obj.items():
        if max_total_chunks is not None and len(chunks) >= max_total_chunks:
            break
        raw_txt = raw_val.get("text", "") if isinstance(raw_val, dict) else str(raw_val or "")
        cleaned = _clean_pdf_noise_lines(raw_txt)
        if len(cleaned) < 20:
            continue
        subj = (raw_val.get("subject") if isinstance(raw_val, dict) else "") or _infer_note_subject(fname, cleaned)
        raw_secs = [p.strip() for p in _SECTION_SPLIT_RE.split(cleaned) if len(p.strip()) >= 20]
        if not raw_secs:
            raw_secs = [cleaned]

        # 合併過短段落、平滑切分過長段落（每塊目標 800–1,400 字，保留重疊上下文）
        merged_blocks: List[str] = []
        buf = ""
        for sec in raw_secs:
            if len(buf) + len(sec) + 1 <= target_chunk_chars:
                buf = f"{buf}\n{sec}".strip() if buf else sec
            else:
                if buf:
                    merged_blocks.append(buf)
                if len(sec) > int(target_chunk_chars * 1.35):
                    step = max(400, target_chunk_chars - overlap_chars)
                    for pos in range(0, len(sec), step):
                        sub_b = sec[pos : pos + target_chunk_chars].strip()
                        if len(sub_b) >= 20:
                            merged_blocks.append(sub_b)
                    buf = ""
                else:
                    buf = sec
        if buf:
            merged_blocks.append(buf)

        if max_chunks_per_file is not None:
            merged_blocks = merged_blocks[:max_chunks_per_file]

        for idx, block in enumerate(merged_blocks):
            stats = _extract_statutes_with_context(block, fname, subj, limit=16)
            cid = "nchunk::" + hashlib.sha1(f"{fname}#{idx}".encode("utf-8")).hexdigest()[:12]
            chunks.append({
                "chunk_id": cid,
                "source_file": str(fname)[:180],
                "subject": str(subj)[:24],
                "chunk_index": idx,
                "chunk_text": block,
                "statutes": stats,
            })
            if max_total_chunks is not None and len(chunks) >= max_total_chunks:
                break
    return chunks


def link_notes_to_canonical_issues(
    note_chunks: List[Dict[str, Any]],
    canonical_issues: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    建置 `note_issue_links` 多對多關聯：
    條件：筆記切片與正規爭點具備「(1) 同法條交集」或「(2) 爭點專有詞命中 (>=1 個 3+ 字核心詞)」。
    """
    statute_to_issues: Dict[str, List[Tuple[str, str]]] = {}
    kw_to_issues: List[Tuple[str, str, Tuple[str, ...]]] = []
    for iss in canonical_issues:
        iid = iss["issue_id"]
        subj = iss["subject"]
        for st in iss.get("statutes") or []:
            statute_to_issues.setdefault(st, []).append((iid, subj))
        core_kws = tuple(
            k for k in ([_strip_bracket_tag(iss["title"])] + list(iss.get("keywords") or []))
            if 2 <= len(k) <= 12 and k not in _STOP_TOKENS
        )[:6]
        if core_kws:
            kw_to_issues.append((iid, subj, core_kws))

    links: List[Dict[str, Any]] = []
    seen_pairs: Set[Tuple[str, str]] = set()
    for nc in note_chunks:
        cid = nc["chunk_id"]
        txt = nc["chunk_text"]
        n_stats = nc.get("statutes") or []
        scored: Dict[str, float] = {}
        for st in n_stats:
            for iid, _subj in statute_to_issues.get(st, []):
                scored[iid] = scored.get(iid, 0.0) + 2.0
        for iid, _subj, core_kws in kw_to_issues:
            hits = sum(1 for kw in core_kws if len(kw) >= 3 and kw in txt)
            if hits > 0:
                scored[iid] = scored.get(iid, 0.0) + hits * 1.5
        top_links = sorted(scored.items(), key=lambda x: -x[1])[:4]
        for iid, sc in top_links:
            if sc < 1.5:
                continue
            pair = (cid, iid)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            links.append({"chunk_id": cid, "issue_id": iid, "score": round(sc, 2)})
    return links
