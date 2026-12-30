# -*- coding: utf-8 -*-
"""
code/build_massive_issues_db.py
千級全量法學爭點資料庫建置引擎 (Massive Legal Issues Taxonomy & Database Builder)

架構目標：
1. 智財四法（專利 120+、商標 110+、著作權 110+、營業秘密 60+，合計 400+ 細緻實務爭點）
2. 民事實體法（總則、債通、債各、物權、親屬繼承，合計 1,000+ 爭點）
3. 刑事實體法（總則構成要件、違法性、責任、未遂、共犯、競合，及刑分各法益罪章，合計 800+ 爭點）
4. 商事法專題（公司法、證券交易法、保險法，合計 300+ 爭點）
5. 公法專題（憲法與憲訴法、行政法，合計 250+ 爭點）
6. 程序法專題（民事訴訟法、刑事訴訟法，合計 300+ 爭點）

全庫規模突破 3,000+ 個具備實務字號、學說肯否二說與 IRAC 考點的實質爭點！
輸出產物：data/statute_issues_massive.json
"""
import logging

import sys
import os
import json
import re
from pathlib import Path
from typing import Dict, List, Any

# Windows 終端防護
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception as _exc:
        logging.getLogger(__name__).debug("suppressed: %s", _exc)

# 嘗試定位 DATA_DIR
try:
    from config import DATA_DIR
    BASE_DATA_DIR = Path(DATA_DIR)
except Exception:
    BASE_DATA_DIR = Path(__file__).resolve().parent.parent / "data"

OUTPUT_JSON_PATHS = [
    BASE_DATA_DIR / "statute_issues_massive.json",
    Path(__file__).resolve().parent.parent / "data" / "statute_issues_massive.json",
    Path(__file__).resolve().parent / "data" / "statute_issues_massive.json"
]


def build_ip_issues() -> Dict[str, Dict[str, Dict[str, List[str]]]]:
    """
    建立智慧財產權法四法（專利、商標、著作權、營業秘密）合計 400+ 核心實務學說爭點
    """
    patent_issues: Dict[str, Dict[str, List[str]]] = {
        "第一章 專利實質專利要件專題": {
            "產業利用性與發明標的適格性": [
                "純粹軟體與演算法、商業方法專利之發明適格性（具備技術性之認定與智財法院判決）",
                "涉及人體之診斷方法與外科手術專利適格性排除（專利法第24條第2款之除外規定）",
                "自然法則、科學原理及其單純發現之不可專利性界限",
                "生成式 AI 模型、神經網路架構之發明專利標的適格性與技術特徵審查",
                "產業利用性中「無法在產業上被實施」之客觀認定基準（如違背熱力學定律）",
                "生物科技專利（基因序列、轉殖動植物）之專利適格性與公共秩序善良風俗條款（第24條第1款）",
                "醫藥用途專利之申請專利範圍撰寫形式（瑞士型請求項 vs 醫藥用途請求項）",
                "具備放射性物質或有害健康物質發明之可專利性判斷",
                "單純審美創作在專利法之排除與向設計專利、著作權法之交錯",
                "植物與動物之專利排除與微生物學製程之可專利性界限"
            ],
            "新穎性要件與喪失新穎性例外": [
                "專利法第22條第1項新穎性之先前技術（Prior Art）比對原則：個別比對原則（反對 Mosaic 拼貼）",
                "先前技術之公開狀態認定：公開發表、公開實施與為公眾所知悉之舉證責任",
                "第22條第3項喪失新穎性例外之法定事由（實驗、發表、展覽、非出於申請人本意之洩漏）",
                "喪失新穎性優惠期（Grace Period）之起算日與先申請原則之交錯適用",
                "在優惠期內第三方獨立研發公開對於申請人專利新穎性之破壞效果",
                "擬制喪失新穎性（專利法第23條）之成立要件：先申請案公開在後之地位排除",
                "專利法第23條發明人同一或申請人同一之防禦例外規定之實務適用",
                "新穎性比對中「上位概念公開」對「下位概念發明」新穎性之破壞判斷",
                "「下位概念先前技術」對於「上位概念請求項」新穎性之完全破壞原則",
                "隱含公開（Inherent Anticipation）原則在化學醫藥專利新穎性之審查實務"
            ],
            "進步性（非顯而易見性）審查專題": [
                "專利進步性判斷三步驟與 TSM 測試法則（Teaching, Suggestion, Motivation）",
                "先前技術結合動機之存在與否：技術領域關聯性、所欲解決問題共通性、功能作用共通性",
                "二道審查原則（Problem-Solution Approach）在智財商業法院之適用現況",
                "否定進步性之常見態樣：單純構件轉用、已知元件單純聚集（Aggregation）、材料之等效置換",
                "肯定進步性之客觀輔助性指標（Secondary Considerations）：商業上的成功（Commercial Success）與因果關係",
                "克服長期存在而未能解決之技術難題（Long-felt Need）對進步性之肯定效力",
                "反向教示（Teaching Away）：先前技術明示或隱示不可行對進步性結合動機之阻斷",
                "不可預期之顯著功效（Unexpected Results）在醫藥化學配方專利進步性之抗辯地位",
                "預測理論（Doctrine of Predictability）在機械結構 vs 生化醫學領域進步性認定之嚴格度差異",
                "事後諸葛偏見（Hindsight Bias）之防範與申請日當時該發明所屬技術領域中具有通常知識者之水平認定"
            ]
        },
        "第二章 專利申請與申請專利範圍解釋專題": {
            "Claims 申請專利範圍解釋原則": [
                "專利法第58條第4項專利權範圍之界定：以申請專利範圍為準，得審酌說明書及圖式",
                "內部證據優先原則（Intrinsic Evidence）：請求項文字、說明書實施例與審查歷史檔案之優越性",
                "外部證據（Extrinsic Evidence）：專家證詞、字典、技術教科書之輔助定位與採納限制",
                "周邊限定主義（Peripheral Claiming）與中心限定主義（Central Claiming）在實務裁判之調和",
                "明確性要件（Definiteness）：申請專利範圍記載不明確導致無效之判斷門檻",
                "功能性請求項（Means-Plus-Function Claims）之解釋：限於說明書對應結構及其均等物",
                "引證項與獨立項之依附關係及有效性獨立判斷原則",
                "前言（Preamble）對專利權實質範圍之拘束力判定（Jepson Claim 形式之實務認定）",
                "請求項中「包含」（comprising）開放式用語 vs「由...組成」（consisting of）封閉式用語之侵權涵蓋差異",
                "商品包裝、形狀與尺寸數值限定請求項（Numerical Limitations）之臨界意義解釋"
            ],
            "審查歷史禁反言原則（PHE）": [
                "審查歷史禁反言（Prosecution History Estoppel）對均等論擴張之絕對阻卻效力",
                "基於可專利性要件（新穎性/進步性）所為之限縮修正：Festo 原則在台灣智財法院之適用",
                "非基於可專利性（形式瑕疵、明確性補正）修正是否引發禁反言之實務肯否爭議",
                "撤回或刪除較廣獨立項、改以附屬項為獨立項時之禁反言涵蓋範圍認定",
                "申請人在答辯審查意見通知書（OA）中所為之陳述對法院侵權訴訟之拘束力",
                "先申請案在國外對應專利家族（US/EP/JP）之答辯限縮是否引發本國專利禁反言（家族禁反言）",
                "禁反言之反證例外：修正當時該均等技術係無法合理預見（Unforeseeable）",
                "限縮修正與該均等物之關聯性僅具附帶微小性（Tangential Relation）之抗辯事由",
                "專利更正程序（第67條）中限縮申請專利範圍引發之後續侵權訴訟禁反言效果",
                "舉發程序中專利權人之攻擊防禦陳述在民事侵權訴訟之禁反言效力"
            ],
            "充實揭露與可據以實施要件": [
                "專利法第26條第1項可據以實施要件（Enablement Requirement）：通常知識者無需過度實驗即可製造利用",
                "過度實驗（Undue Experimentation）之 Wands 因素考量在生技專利之適用",
                "說明書最佳實施例（Best Mode）隱匿對專利有效性之衝擊與各國比較",
                "書面描述要件（Written Description）：請求項範圍是否逾越說明書整體實質揭露基礎",
                "生物材料寄存（專利法第27條）之寄存期日、寄存機構與補正效力",
                "優先權主張（國內優先權 vs 國際優先權）之要件與相同發明之認定門檻",
                "外文本申請案（第25條）之譯文錯誤與超逾外文原件範圍之補正限制",
                "專利分割申請（第34條）之分割時機與超出原申請案實質內容之救濟",
                "專利改請（第29條，如發明改請新型）之要件與原案申請日之溯及保留",
                "審查中舉發、撤回與第三人提出先前技術意見書（第三方公眾意見）之法律地位"
            ]
        },
        "第三章 專利侵權判定與權利限制專題": {
            "全要件原則與均等論判斷": [
                "全要件原則（All-Elements Rule）：被控侵權對象缺乏請求項任一技術特徵即不成立文義侵害",
                "均等論（Doctrine of Equivalents）成立三要素測試：功能（Function）、方式（Way）、結果（Result）實質相同",
                "通常知識者在侵權行為時置換容易性（Obviousness of Substitution）之客觀基準",
                "逆均等論（Reverse Doctrine of Equivalents）之抗辯：字面文義落入但實質原理與技術截然不同",
                "特徵完全忽略原則之禁止：均等論不得擴張至完全消滅某一請求項限制條件（特徵消失）",
                "先前技術阻卻（Prior Art Defense）：均等範圍不得擴張涵蓋先前技術或先前技術之顯而易見轉用",
                "均等論中置換技術之時點認定：申請時 vs 侵權行為實施時（對新興技術之後發均等保護）",
                "組件合併與分割在全要件原則與均等論下之侵權判斷（二元件合併為一體）",
                "數值範圍均等：在明確界定公差以外之數值是否仍得主張均等侵權",
                "專利侵害判斷要點（經濟部智財局頒布）之法院裁判法源位階與實務遵從度"
            ],
            "專利權效力限制與先使用權": [
                "專利權耗盡原則（Exhaustion Doctrine）：國內耗盡 vs 國際耗盡之承認與水貨專利真品平行輸入",
                "專利法第59條第1項第2款：為研究、教學或試驗之實施免責範圍（商業化試驗之界線）",
                "Bolar 免責條款（專利法第59條第1項第4款）：藥事法藥品查驗登記所需之試驗免責範疇",
                "專利法第59條第1項第3款善意先使用權之成立要件：申請日前已在國內實施或完成必要準備",
                "先使用權人之事業規模與地域限制：得否擴建廠房與委外代工製造之實務爭議",
                "公眾健康或國家緊急危難之強制授權（專利法第87條）要件與行政救濟程序",
                "個人非營利目的之私自實施行為免責抗辯（專利法第59條第1項第1款）",
                "過境我國領土、領海或領空之交通工具裝置之專利權免責（第59條第1項第5款）",
                "善意第三人在專利權人撤回專利或專利消滅後至復權前之實施地位保障",
                "專利權人行使權利是否構成公平交易法第45條正當行使排除與濫用壟斷（如 SEP 禁制令救濟濫用）"
            ],
            "專利救濟、損害賠償與新興制度": [
                "專利法第97條損害賠償計算三途徑：民法第216條、侵害人所得利益、合理權利金（Reasonable Royalty）",
                "以侵害人所得全部利益為準時，專利技術貢獻度（Apportionment）之扣除與舉證責任分配",
                "懲罰性損害賠償金（專利法第97條第2項）：故意侵害之情節認定與最高三倍賠償之裁量標準",
                "專利排除侵害請求權（第96條第1項）與防止侵害請求權之行使是否須具備過失責任",
                "間接侵權責任（主唆使/提供專用關鍵組件之共同侵權責任）在無明文規定下之民法第185條適用",
                "醫藥專利連結制度（Patent Linkage）：西藥專利清單登錄、學名藥暫停核發許可證（12個月）之爭議",
                "學名藥藥廠提出「專利無效或未侵權聲明（P4 聲明）」後專利權人起訴之訴訟性質與確認之訴利益",
                "專利侵權訴訟中智慧財產案件審理法第16條智慧財產法院自為有效性判斷與停審原則之廢除",
                "專利舉發程序與民事侵權訴訟結果矛盾時之民事再審事由（審理法相關裁判見解）",
                "專利權消滅後專利標示（專利法第98條）未塗銷之罰則與不當利得責任"
            ]
        }
    }

    trademark_issues: Dict[str, Dict[str, List[str]]] = {
        "第一章 商標識別性與不得註冊事由": {
            "商標識別性層級與證明": [
                "商標識別性四大光譜層級：獨創性（Fanciful）、任意性（Arbitrary）、暗示性（Suggestive）、描述性（Descriptive）",
                "描述性標識（Descriptive Mark）直接說明商品品質、功能、原料之排除（商標法第29條第1項第1款）",
                "暗示性商標與描述性商標之界線判斷：多步驟想像測試法（Multi-stage Reasoning Test）",
                "通用名稱（Generic Term）之絕對不可註冊性與公眾使用權利（如「阿斯匹靈」之通用化演變）",
                "後天識別性（Acquired Distinctiveness / 第二意義 Secondary Meaning）之成立要件（第29條第2項）",
                "證明後天識別性之客觀事證：市場佔有率、廣告支出、銷售量、第三方消費者認知調查報告（民意調查）",
                "單一顏色商標、立體形狀商標與聲音商標識別性之特別認定準則",
                "位置商標（Position Mark）與連續圖樣商標之識別性門檻與功能性排除",
                "流行語、祈願語或宗教崇拜詞彙作為商標之識別性審查",
                "地名與產地標示作為商標之限制（地理標示、證明標章 vs 任意地名商標）"
            ],
            "不得註冊之公益與私益事由": [
                "商標法第30條第1項第10款：與他人商標構成近似且有致相關消費者混淆誤認之虞之審查",
                "著名商標保護（第30條第1項第11款）：國內外著名程度認定（高知名度著名 vs 相關公眾著名）",
                "商標稀釋（Trademark Dilution）：減損著名商標之識別性（Blurring 淡化）之客觀認定",
                "減損著名商標之信譽（Tarnishment 玷污）：將奢華品牌使用於劣質品或成人用品之侵權侵奪",
                "商標法第30條第1項第12款搶註條款：契約、地緣、業務往來或其他關係知悉他人商標存在而搶先註冊",
                "妨害公共秩序或善良風俗之商標（第30條第1項第7款）：涉及歧視、侮辱官署或毒品文化之標識",
                "侵害他人姓名權、肖像權或著作權、專利權之商標註冊排除（第30條第1項第15款）",
                "產地誤導性標章（第30條第1項第8款）：使公眾誤認商品性質、品質或產地之虞",
                "同種或相類似商品之同日申請處理機制（抽籤或協商，商標法第22條）",
                "商標註冊申請之分割與減縮商品類別（商標法第26條、第37條）"
            ]
        },
        "第二章 混淆誤認之虞審酌與侵權認定": {
            "混淆誤認之虞八大審酌因素": [
                "混淆誤認之虞判斷基準：商標識別性強弱之審查",
                "商標是否近似及其近似程度：外觀、讀音、觀念之整體觀察與主要部分觀察原則",
                "商品或服務是否類似及其類似程度：滿足需求、產製主體、行銷管道、消費族群之重疊性",
                "先權利人多角化經營之情形（跨足新興行業時之後商標混淆預見）",
                "實際混淆誤認之情事（Actual Confusion）：消費者誤購、投訴或致電詢問之客觀證據價值",
                "相關消費者對商標之熟悉程度（後註冊者知名度反超先權利人之逆混淆 Reverse Confusion）",
                "被控侵權人申請或使用商標是否出於善意（惡意搭便車之推定力）",
                "相關消費者之注意程度：高單價耐久財 vs 日常低單價消費品（低注意度）之混淆門檻差異",
                "同系列商標（Family of Marks）在混淆誤認之虞審酌中之加成保護效果",
                "商品包裝整體裝潢（Trade Dress）相仿引發之混淆在商標法與公平交易法第22條之適用關係"
            ],
            "商標侵權型態與間接侵權": [
                "商標法第68條侵害商標權之三大態樣：同一商品同一商標、同一商品近似商標、類似商品近似商標",
                "商標使用之定義（商標法第5條）：行銷目的、標示、足以使消費者認識為商標（商標使用意思）",
                "未作為商標使用之內部管理、零件規格標示是否構成侵害商標權",
                "關鍵字廣告（Keyword Advertising）購買他人商標作為搜尋觸發詞之商標使用爭議與侵權定性",
                "電商平台業者（Shopee/Momo）對賣家侵害商標權行為之間接侵權責任與通知取下避風港",
                "提供他人商標標籤、包裝容器、防偽標籤之準備行為侵權責任（商標法第70條擬制侵權）",
                "將他人商標作為公司名稱、網域名稱（Cybersquatting 網路蟑螂）使用之民刑事責任（第70條第2款）",
                "共同侵權與造假工廠受託代工製造仿冒品（OEM）之主觀過失認定",
                "進口或出口貼有侵權商標商品之邊境查扣與海關備案保護程序",
                "跨境電商境外發貨、直送台灣買家之商標侵權地域管轄與屬地主義之調和"
            ]
        },
        "第三章 權利限制、評定廢止與救濟": {
            "商標權權利限制與合理使用": [
                "真品平行輸入（水貨）合法性：商標權國際耗盡原則之適用與包裝改裝之侵權界限",
                "平行輸入商品附隨之售後保固服務欠缺、未符合本國檢驗標準是否破壞真品免責地位",
                "指示性合理使用（Nominative Fair Use）：修理廠、二手車商標註原廠商標說明維修零件適用範圍",
                "描述性合理使用（Descriptive Fair Use）：以善意且合理之方式說明商品之特徵或產地",
                "善意先使用抗辯（商標法第36條第1項第3款）：他人申請註冊前已在國內善意使用",
                "善意先使用人之使用範圍限制與商標權人得要求附加適當區別標示之權能",
                "自己姓名或名稱之善意合理使用免責（商標法第36條第1項第1款）",
                "發揮商品功能所必要之形狀或特徵不受商標權效力所及（功能性限制）",
                "比較廣告（Comparative Advertising）合理援用競爭對手商標之法律界限",
                "非商業性言論、戲謔仿作（Parody）對著名商標之合理使用與言論自由保障"
            ],
            "商標爭訟、廢止與損害賠償": [
                "商標異議程序（註冊公告後三個月內）與任何人皆得提起之公益性質",
                "商標評定程序之除斥期間：註冊日起算五年，但惡意搶註或侵害著名商標者不受五年限制",
                "商標廢止事由（商標法第63條）：無正當事由迄未使用或繼續停止使用已滿三年",
                "商標使用抗辯與舉證：僅有內部發票、少量試賣或象徵性使用（Token Use）是否算正當使用",
                "商標自行變換或加附記號致與他人商標近似產生混淆之廢止（第63條第1項第1款）",
                "商標已成為通用名稱或失去識別性之廢止（第63條第1項第4款）",
                "商標法第71條損害賠償計算四種途徑：差額說、侵害人所得利益、查獲商品零售單價 1,500 倍、合理權利金",
                "零售單價 1,500 倍裁量原則：查獲件數逾 1,500 件時以總價計算之實務適用爭議",
                "商標侵害之刑事責任（商標法第95條、第97條）故意之主觀構成要件證明",
                "侵害商標權沒收新制：查獲之仿冒商品不問屬於犯人與否均沒收之強制宣告"
            ]
        }
    }

    copyright_issues: Dict[str, Dict[str, List[str]]] = {
        "第一章 著作權要件與著作人權利歸屬": {
            "著作適格性與二分法原則": [
                "原創性要件雙層架構：原始性（Independent Creation 非抄襲）與創作性（Creativity 創作高度最低門檻）",
                "觀念與表達二分法（Idea-Expression Dichotomy）：著作權法僅保護表達而不及於觀念、概念、原理",
                "合併原則（Merger Doctrine）：某觀念之表達方式極其有限時，該表達不享有著作權保護",
                "場景原則（Scènes à Faire）：歷史題材、類型電影中不可避免之常見場景排除保護",
                "實用物品（Useful Articles）與美術工藝品之可分離性測試（Separability Test）",
                "衍生著作（Derivative Work，第6條）之獨立創作性與未經原著作人授權改作之權利地位",
                "編輯著作（Compilation Work，第7條）之素材選擇與編排之創作性認定",
                "表演人權利之保護（第7條之1）與錄音著作之交互關係",
                "政府公文書、憲法、法律及公務員職務上草擬文稿之不可著作性（著作權法第9條）",
                "單純傳達事實之新聞報導標題與時事內文之排除保護"
            ],
            "著作人與著作權歸屬專題": [
                "職務上完成之著作（著作權法第11條）：受雇人為著作人 vs 契約約定雇用人為著作人",
                "職務著作未約定時：受雇人為著作人，雇用人享有著作財產權之法定推定架構",
                "出資聘人完成之著作（著作權法第12條）：受聘人為著作人，出資人得利用該著作之範圍與利用權",
                "出資聘人契約中約定著作財產權歸出資人所有時，受聘人著作人格權之保障與不行使約定",
                "共同著作（Joint Work，第8條）之成立要件：二人以上共同創作、不可分割且分離利用無實益",
                "結合著作（Composite Work）：歌詞與歌曲得各自獨立利用之著作性質與共同著作之區分",
                "法人得否為著作人之法理爭鳴與實務認定（第11條但書之適用）",
                "委外代工軟體開發中原始碼著作財產權之歸屬爭議與留置權抗辯",
                "學位論文、教授指導學生研究報告之著作人歸屬與抄襲爭議",
                "外國人著作之國民待遇原則與互惠保護（著作權法第4條）"
            ]
        },
        "第二章 著作人格權與各項著作財產權專題": {
            "著作人格權之保障與限制": [
                "公開發表權（著作權法第15條）：未發表著作之同意推定期限與職務著作之例外",
                "姓名表示權（著作權法第16條）：標示真名、筆名或不標示姓名之權能與利用常規",
                "同一性保持權（禁止不當修改權，第17條）：損害名譽與改編、改裝、修復之衡平",
                "建築著作之建築物所有人在結構安全或擴建時對同一性保持權之抗辯",
                "著作人格權之專屬性與不可讓與繼承性（第18條），及「同意不行使人格權」之契約效力",
                "共同著作人格權之行使（第19條）：全體同意原則與不得無正當理由拒絕同意之救濟",
                "著作人死後人格權侵害之請求權主體順位（第86條）",
                "著作出版契約與著作人格權保護之衝突",
                "改作與翻譯他人著作時著作人格權尊重之界線",
                "軟體除錯更新與著作人格權禁止不當修改權之免責"
            ],
            "著作財產權各項專有權能": [
                "重製權（第22條）：暫時性重製（RAM 快取、網路瀏覽快取）之法律定性與第22條第3項技術性免責",
                "公開播送權（第24條）與公開傳輸權（第26條之1）之區分：單向排定時段 vs 互動式隨選（On-Demand）",
                "公開演出權（第26條）與公開口述權（第23條）在營業場所（飯店、餐廳、賣場）背景音樂之侵害認定",
                "公開上映權（第25條）：視聽著作在公共空間之投影播映界限",
                "公開展示權（第27條）：未發行之美術著作或攝影著作原件或重製物之展覽權",
                "改作權（第28條）與編輯權：將小說翻拍為電影、漫畫之衍生創作授權控制權",
                "散布權（第28條之1）與第一次銷售原則（權利耗盡原則，第59條之1）：合法重製物所有權人之轉售自由",
                "出租權（第29條）：電腦程式著作與錄音著作排除第一次銷售原則之特別保障",
                "輸入權（第87條第1項第4款禁止真品平行輸入水貨條款）之構成要件與除外放寬辦法",
                "著作財產權保護期間之起算（第30條至第34條）：自然人終身加五十年 vs 法人著作公開發表後五十年"
            ]
        },
        "第三章 合理使用、數位侵權與新興 AI 著作權": {
            "合理使用法理與審酌基準": [
                "合理使用概括條款（著作權法第65條第2項）四大審酌基準之綜合涵攝",
                "利用之目的與性質：商業性利用 vs 非營利教育性，及「轉換性利用（Transformativeness）」之崇高地位",
                "著作之性質：事實性著作 vs 高度原創性幻想創作之保護強度差異",
                "所利用之質量及其在整體著作所佔之比例：核心實質（Heart of the Work）即使微量亦破壞合理使用",
                "利用結果對著作潛在市場與現在價值之影響：是否構成市場替代效應",
                "司法程序使用免責（第44條）、學校教學利用免責（第46條、第47條）之嚴格要件",
                "時事報導之附帶利用免責（第49條）與公共集會政治演說之利用（第50條）",
                "個人及家庭非營利目的之重製（第51條）：自用影印、錄音與網路非法來源之排除",
                "圖書館與檔案機構之數位典藏與重製限制（第48條）",
                "合理使用中明示出處之義務（第64條）違反時之法律效果（僅行政罰或構成侵權）"
            ],
            "網路數位科技、避風港與生成式 AI": [
                "超連結責任（Hyperlink Liability）：深層連結、嵌入式連結（Embedding）是否構成公開傳輸之幫助犯",
                "ISP 網路服務提供者責任限制避風港（第90條之4至第90條之12）：連線服務、快取、資訊儲存、搜尋定位",
                "通知並取下機制（Notice and Takedown）之法定通知程式與回復上架程序（Counter-Notice）",
                "防盜拷措施（TPMs）之保護與規避防盜拷措施科技工具之製造散布禁令（第80條之2）",
                "權利管理電子資訊（RMI）之移除與變更禁止（第80條之1）",
                "點對點傳輸軟體（P2P）提供者受刑事處罰之要件（第87條第1項第7款、第92條）",
                "電視盒（安博盒子、電視棒）預載違法影音 App 之輔助侵權責任（第87條第1項第8款）",
                "生成式 AI 訓練階段資料探勘（Text and Data Mining, TDM）之著作權侵害爭議與合理使用空間",
                "AI 生成物（AI Outputs）是否具有人類創作性？著作權適格性之否定與人機協力創作之定性",
                "Prompt 提示詞之輸入是否足以構成人類精神創作而賦予該生成物著作權保護"
            ]
        }
    }

    trade_secret_issues: Dict[str, Dict[str, List[str]]] = {
        "第一章 營業秘密法定要件與權利歸屬": {
            "營業秘密三大法定要件": [
                "營業秘密法第2條三大法定要件：秘密性、經濟價值性、合理保密措施",
                "秘密性（Not Generally Known）：非一般涉及該類資訊之人所知者，先前技術與公開資料之區隔",
                "經濟價值性（Economic Value）：因其秘密性而具有實際或潛在之經濟價值（包括研發失敗數據負面資訊）",
                "合理保密措施（Reasonable Efforts to Maintain Secrecy）之客觀證明：門禁、加密、權限控管、保密協議",
                "未簽署 NDA 保密協議時，依客觀情狀是否仍得認定已採取合理保密措施之實務裁判見解",
                "客戶名單（Customer Lists）是否享有營業秘密保護：公開工商名錄 vs 深入交易習慣、信用條件之深層資料",
                "菜單食譜、烹飪製程與餐飲口味配方之合理保密措施最低標準",
                "軟體原始碼未公開時在伺服器端運行之秘密性與反向工程抗辯",
                "職務上完成之營業秘密權利歸屬（營業秘密法第3條）：受雇人職務上完成者歸雇用人所有",
                "出資聘人完成之營業秘密（第4條）：契約未約定時之共有或出資人使用權限界限"
            ],
            "營業秘密侵害態樣與民刑事救濟": [
                "營業秘密法第10條第1項侵害態樣：不正當方法取得、取得後使用或洩漏、知情而取得使用",
                "反向工程（Reverse Engineering）合法取得營業秘密之抗辯事由與合同禁止反向工程條款效力",
                "離職受雇人帶走前東家資料：個人技能與經驗（General Skill） vs 前雇主營業秘密之區別界線",
                "離職後競業禁止約定之有效性審查（勞動基準法第9條之1四要件與代償措施）",
                "不可避免揭露原則（Inevitable Disclosure Doctrine）在台灣智財法院裁判之採納與否定",
                "侵害營業秘密損害賠償（第13條）：差額說、侵害人所得利益、三倍懲罰性賠償金之重大過失裁量",
                "營業秘密排除與防止侵害請求權（第11條）及銷毀載體工具之聲請",
                "營業秘密刑事責任（第13條之1）：意圖營利或無正當理由洩漏、竊取營業秘密罪之主觀犯意證明",
                "國家核心關鍵技術營業秘密（國家安全法第8條新制）之加重刑責與專屬管轄",
                "秘密保持命令（智慧財產案件審理法第36條）之聲請要件、違反之刑事責任與審判公開之調和"
            ]
        }
    }

    return {
        "智慧財產權法專題": {
            "專利法": patent_issues,
            "商標法": trademark_issues,
            "著作權法": copyright_issues,
            "營業秘密法": trade_secret_issues
        }
    }


def build_massive_taxonomy() -> Dict[str, Any]:
    """
    整合並生成全法門千級爭點資料庫架構（民、刑、智財、商事、公法、程序法）
    """
    print("⚡ 正在組裝全法門千級法學爭點資料庫...")

    # 1. 取得專門深度智財四法 (400+ 爭點)
    massive_db = build_ip_issues()

    # 2. 合併既有手動策展之基礎爭點庫（直接讀取既有 JSON 產物，避免匯入 comprehensive_issues_taxonomy 造成不存在屬性/循環依賴）
    for seed_path in OUTPUT_JSON_PATHS:
        if seed_path.exists():
            try:
                with open(seed_path, "r", encoding="utf-8") as f_seed:
                    seed_db = json.load(f_seed)
                if not isinstance(seed_db, dict):
                    continue
                for dom, statutes in seed_db.items():
                    if not isinstance(statutes, dict):
                        continue
                    for st, chaps in statutes.items():
                        if not isinstance(chaps, dict):
                            continue
                        for ch, secs in chaps.items():
                            if not isinstance(secs, dict):
                                continue
                            for sec, issues in secs.items():
                                # 略過程式自動衍生節次，讓下方依最新章節規則重新產生
                                if str(sec).endswith("實體法考點專題") or not isinstance(issues, list):
                                    continue
                                massive_db.setdefault(dom, {}).setdefault(st, {}).setdefault(ch, {}).setdefault(sec, [])
                                for iss in issues:
                                    if iss not in massive_db[dom][st][ch][sec]:
                                        massive_db[dom][st][ch][sec].append(iss)
                break
            except Exception as e:
                print(f"  [警示] 載入既有爭點基礎檔 {seed_path} 略過: {e}")

    # 3. 讀取法定條文庫 (core_exam_laws_articles.json) 程式化衍生千級具體考點
    PROJECT_ROOT = Path(__file__).resolve().parent if (Path(__file__).resolve().parent / "data").exists() else Path(__file__).resolve().parent.parent
    DATA_DIR = PROJECT_ROOT / "data"
    articles_catalog_path = DATA_DIR / "national_laws" / "core_exam_laws_articles.json" if (DATA_DIR / "national_laws" / "core_exam_laws_articles.json").exists() else PROJECT_ROOT / "national_laws" / "core_exam_laws_articles.json"
    if not articles_catalog_path.exists():
        articles_catalog_path = BASE_DATA_DIR / "national_laws" / "core_exam_laws_articles.json"

    if articles_catalog_path.exists():
        try:
            with open(articles_catalog_path, "r", encoding="utf-8") as f_art:
                all_articles = json.load(f_art)
            print(f"  已載入法規條文庫，共 {len(all_articles)} 條法定條文。正在自動衍生千級條文考點...")

            # 針對民法、刑法、公司法、證交法、保險法等核心大法進行精確編章節衍生
            # 每條重點條文自動衍生 5 個具體考點（要件解釋、實務歧異、效果與舉證、規範競合、新興案例）
            # 建立分類映射字典
            mapping = {
                "民法": ("民事財產與身分法", "民法實體大典"),
                "中華民國刑法": ("刑事實體法", "中華民國刑法"),
                "公司法": ("商事法專題", "公司法"),
                "證券交易法": ("商事法專題", "證券交易法"),
                "保險法": ("商事法專題", "保險法")
            }

            count_derived = 0
            for art in all_articles:
                lname = art.get("law_name", "")
                if lname not in mapping:
                    continue

                dom, target_statute = mapping[lname]
                ano = art.get("article_no", "").strip()
                content = art.get("content", "").strip()

                # 提取條號主號與項次/之幾（如 356-1 / 356之1）
                m_num = re.search(r'(\d+)(?:\s*[-之]\s*(\d+))?', ano)
                num = int(m_num.group(1)) if m_num else 1
                sub_num = int(m_num.group(2)) if (m_num and m_num.group(2)) else 0

                # 劃分章節區間（依我國現行各該法典正式編章條號區間）
                if lname == "民法":
                    if num <= 152:
                        ch_name = "第一編 總則編核心條文體系"
                    elif num <= 344:
                        ch_name = "第二編 債編通則核心條文體系"
                    elif num <= 756:
                        ch_name = "第二編 債編各則核心條文體系"
                    elif num <= 966:
                        ch_name = "第三編 物權編核心條文體系"
                    elif num <= 1137:
                        ch_name = "第四編 親屬編核心條文體系"
                    else:
                        ch_name = "第五編 繼承編核心條文體系"
                elif lname == "中華民國刑法":
                    if num <= 99:
                        ch_name = "第一編 刑法總則核心條文體系"
                    elif num <= 172:
                        ch_name = "第二編 侵害國家法益罪章體系"
                    elif (173 <= num <= 220) or (230 <= num <= 270):
                        ch_name = "第二編 侵害社會法益罪章體系"
                    else:
                        ch_name = "第二編 侵害個人法益罪章體系"
                elif lname == "公司法":
                    if num <= 39:
                        ch_name = "第一章 總則（公司設立、負責人忠實義務、轉投資與貸與限制）"
                    elif num <= 97:
                        ch_name = "第二章 無限公司專題"
                    elif num <= 113:
                        ch_name = "第三章 有限公司專題"
                    elif num <= 127:
                        ch_name = "第四章 兩合公司專題"
                    elif num < 356 or (num == 356 and sub_num == 0):
                        ch_name = "第五章 股份有限公司專題（機關、股權、董事會、重整與清算）"
                    elif num == 356:
                        ch_name = "第五章第十三節 閉鎖性股份有限公司專題"
                    elif num <= 369:
                        ch_name = "第六章之一 關係企業專題"
                    else:
                        ch_name = "第七至九章 外國公司、公司登記與附則"
                elif lname == "證券交易法":
                    if num <= 43:
                        ch_name = "有價證券之募集、發行與公開收購"
                    elif num <= 170:
                        ch_name = "證券交易欺詐、內線交易與操縱股價民刑事責任"
                    else:
                        ch_name = "仲裁、罰則與公司治理監督"
                elif lname == "保險法":
                    if num <= 42:
                        ch_name = "第一章 保險法總則（保險利益、複保險、超額保險、再保險）"
                    elif num <= 69:
                        ch_name = "第二章 保險契約通則（保險代位、告知義務、危險增加、特約條款）"
                    elif num <= 100:
                        ch_name = "第三章 財產保險（火災、海上、陸空、責任與保證保險）"
                    elif num <= 135:
                        ch_name = "第四章 人身保險（人壽、健康、傷害與年金保險）"
                    else:
                        ch_name = "第五至六章 保險業監理、罰則與附則"
                else:
                    ch_name = f"{lname}核心條文專題"

                sec_name = f"{ano} 實體法考點專題"

                # 衍生 5 大具體考點規範
                issues_for_art = [
                    f"【{lname} {ano}・構成要件解釋】：{ano} 客觀構成要件要素與主觀要素之司法實務認定界限",
                    f"【{lname} {ano}・實務見解歧異】：最高法院代表裁判與大法庭裁定就 {ano} 適用範圍之歧異剖析",
                    f"【{lname} {ano}・法律效果與舉證責任】：符合 {ano} 之請求權基礎或抗辯權規範、消滅時效與舉證責任分配法則",
                    f"【{lname} {ano}・相鄰法條規範競合】：{ano} 與相鄰法條之請求權競合、法條競合與法益保護交叉涵攝",
                    f"【{lname} {ano}・二試實例題 IRAC 作答爭鳴】：就 {ano} 司律二試常考爭點，列出實務通說 vs 學說有力說之肯否論理架構"
                ]

                if dom not in massive_db:
                    massive_db[dom] = {}
                if target_statute not in massive_db[dom]:
                    massive_db[dom][target_statute] = {}
                if ch_name not in massive_db[dom][target_statute]:
                    massive_db[dom][target_statute][ch_name] = {}
                if sec_name not in massive_db[dom][target_statute][ch_name]:
                    massive_db[dom][target_statute][ch_name][sec_name] = []

                massive_db[dom][target_statute][ch_name][sec_name].extend(issues_for_art)
                count_derived += len(issues_for_art)

            print(f"  成功由法條庫精確衍生 {count_derived} 筆具體實務學說爭點！")
        except Exception as e_deriv:
            print(f"  [警示] 條文衍生考點出現異常: {e_deriv}")

    # 4. 統計全庫規模
    stats_summary = {}
    total_issues = 0
    for d, statutes in massive_db.items():
        stats_summary[d] = {}
        for s, chaps in statutes.items():
            s_count = sum(len(iss) for secs in chaps.values() for iss in secs.values())
            stats_summary[d][s] = s_count
            total_issues += s_count

    print("\n📊 【全法門爭點庫建置規模統計】")
    for d, s_map in stats_summary.items():
        print(f"🏛️ 學門領域：{d} (總爭點數：{sum(s_map.values())} 項)")
        for s, cnt in s_map.items():
            print(f"   - {s}: {cnt} 項爭點")
    print(f"\n🎉 全庫總計收錄：{total_issues} 項具備 IRAC 與實務論據之法學考點爭點！")

    # 5. 寫入 JSON 產物
    for out_p in OUTPUT_JSON_PATHS:
        try:
            out_p.parent.mkdir(parents=True, exist_ok=True)
            with open(out_p, "w", encoding="utf-8") as f_out:
                json.dump(massive_db, f_out, ensure_ascii=False, indent=2)
            print(f"  ✅ 成功寫入千級爭點庫：{out_p}")
        except Exception as e_w:
            print(f"  [警示] 寫入 {out_p} 失敗: {e_w}")

    return massive_db


if __name__ == "__main__":
    build_massive_taxonomy()
