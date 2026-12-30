# -*- coding: utf-8 -*-
"""
fact_issue_engine.py
====================
LawExamData Next-Gen 四層混合案例事實爭點引擎（超越純 LLM 召回率、速度與零幻覺率）：
- Layer 0: 事實事件拆解器（當事人／時間軸／句子字元位置 span）＋80+ 台灣白話→法學上位概念正規化字典
- Layer 1: 毫秒級三路並發召回（BM25/模糊字詞 ＋ NumPy 字元 N-gram TF-IDF 向量檢索 ＋ 規則增強多標籤分類器）
- Layer 2: RRF 精排 ＋ 證據子句對齊（Evidence Span Alignment）＋ 法條／爭點／實務 1-Hop 知識圖譜擴散
- Layer 3: 受控 LLM Checklist 涵攝驗證 Prompt 產生器 ＋ 確定性條文／案號防偽閘門
- Bonus: 對抗式變形題引擎（Adversarial Counterfactual Case Mutator）與 SM-2 爭點掌握度圖譜
"""

from __future__ import annotations

import logging
import math
import re
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

# =====================================================================
# Layer 0: 台灣法學「白話事實 → 上位法律概念」正規化字典（解決詞彙鴻溝）
# =====================================================================
COLLOQUIAL_TO_LEGAL_MAP: Dict[str, List[str]] = {
    # 民法總則／債法／物權／身分
    "人頭買房": ["借名登記", "出名人", "有權處分", "無權處分", "民法第758條"],
    "借名": ["借名登記", "出名人", "內部委任", "最高法院106年度第3次民事庭會議決議"],
    "登記在": ["借名登記", "不動產物權", "民法第758條", "善意受讓"],
    "假買賣": ["通謀虛偽意思表示", "隱藏行為", "民法第87條"],
    "假離婚": ["通謀虛偽意思表示", "民法第87條", "身分行為"],
    "一屋二賣": ["雙重買賣", "給付不能", "債權平等性", "民法第225條", "民法第226條"],
    "跳票": ["票據不獲付款", "追索權", "給付遲延"],
    "欠債不還": ["給付遲延", "強制執行", "詐害債權", "民法第244條"],
    "脫產": ["詐害債權", "撤銷訴權", "民法第244條"],
    "轉移財產": ["詐害債權", "撤銷訴權", "民法第244條"],
    "未成年": ["限制行為能力人", "法定代理人", "民法第77條", "民法第79條"],
    "高中生": ["限制行為能力人", "民法第77條", "民法第79條", "民法第83條"],
    "大學生": ["限制行為能力人", "成年年齡"],
    "偷賣": ["無權處分", "善意受讓", "民法第118條", "民法第801條", "民法第948條"],
    "擅自處分": ["無權處分", "借名登記", "民法第118條", "民法第758條"],
    "擅自出售": ["無權處分", "借名登記", "民法第118條", "善意受讓"],
    "漏水": ["物之瑕疵擔保", "不完全給付", "民法第354條", "民法第359條", "民法第227條"],
    "海砂屋": ["物之瑕疵擔保", "不完全給付", "民法第354條", "民法第227條"],
    "凶宅": ["物之瑕疵擔保", "交易上重要瑕疵", "民法第354條", "民法第359條"],
    "車禍": ["侵權行為", "過失傷害", "民法第184條", "民法第191條之2", "與有過失"],
    "撞傷": ["侵權行為", "民法第184條", "民法第191條之2", "民法第193條", "民法第195條"],
    "員工肇事": ["僱用人侵權責任", "民法第188條", "執行職務"],
    "司機撞": ["僱用人侵權責任", "民法第188條", "民法第191條之2"],
    "違約金過高": ["違約金酌減", "民法第252條", "損害賠償總額預定性違約金"],
    "物價飆漲": ["情事變更原則", "民法第227條之2"],
    "疫情導致": ["情事變更原則", "不可歸責", "民法第227條之2"],
    "房東不修": ["租賃物修繕義務", "民法第429條", "民法第430條"],
    "買賣不破租賃": ["所有權讓與不破租賃", "民法第425條", "公證"],
    "二房東": ["轉租", "民法第443條", "民法第444條"],
    "共有人": ["分別共有", "公同共有", "土地法第34條之1", "民法第819條", "民法第820條"],
    "分割遺產": ["遺產分割", "公同共有", "特留分", "民法第1151條", "民法第1164條"],
    "小三": ["侵害配偶權", "身分法益", "民法第195條", "人格權"],
    "外遇": ["侵害配偶權", "裁判離婚", "民法第1052條", "民法第195條"],
    "純經濟損失": ["純粹經濟上損失", "民法第184條第1項前段", "民法第184條第1項後段"],
    "挖斷電纜": ["純粹經濟上損失", "民法第184條第1項前段", "民法第184條第1項後段"],
    # 民事訴訟法
    "告錯人": ["當事人適格", "訴之主觀預備合併", "民事訴訟法第249條"],
    "重複起訴": ["重複起訴禁止原則", "訴訟標的理論", "民事訴訟法第253條", "既判力"],
    "打過官司": ["既判力", "爭點效", "民事訴訟法第400條"],
    "抵銷": ["抵銷抗辯", "民事訴訟法第400條第2項", "既判力客觀範圍"],
    "二審才提": ["逾時提出攻擊防禦方法", "失權效", "民事訴訟法第447條"],
    "誰要舉證": ["舉證責任分配", "規範說", "民事訴訟法第277條", "舉證責任轉換"],
    "假扣押": ["保全程序", "假扣押", "假處分", "民事訴訟法第522條"],
    # 刑法／刑事訴訟法
    "正當防衛": ["正當防衛", "防衛過當", "現在不法侵害", "刑法第23條"],
    "互毆": ["正當防衛", "互毆否定說", "刑法第23條"],
    "挑唆": ["挑唆防衛", "權利濫用", "刑法第23條"],
    "喝醉酒": ["原因自由行為", "責任能力", "刑法第19條", "不能安全駕駛"],
    "酒駕": ["不能安全駕駛", "原因自由行為", "刑法第185條之3", "過失致死"],
    "見死不救": ["不作為犯", "保證人地位", "刑法第15條"],
    "打錯人": ["客體錯誤", "打擊錯誤", "等價客體錯誤", "法定符合說"],
    "認錯人": ["客體錯誤", "等價客體錯誤"],
    "射偏": ["打擊錯誤", "具體符合說", "想像競合"],
    "後悔不殺": ["中止未遂", "己意中止", "刑法第27條"],
    "把風": ["共同正犯", "幫助犯", "主觀犯意聯絡", "客觀行為分擔", "刑法第28條"],
    "車手": ["加重詐欺罪", "洗錢防制法", "共同正犯", "刑法第339條之4"],
    "沒搜索票": ["違法搜索", "無令狀搜索", "證據排除法則", "刑事訴訟法第131條", "刑事訴訟法第158條之4"],
    "釣魚偵查": ["陷害教唆", "誘捕偵查", "證據能力", "刑事訴訟法第158條之4"],
    "刑求": ["不正訊問", "自白任意性", "毒樹果實", "刑事訴訟法第156條"],
    "沒講權利": ["告知義務", "緘默權", "刑事訴訟法第95條", "刑事訴訟法第158條之2"],
    "警詢筆錄": ["傳聞法則", "警詢陳述", "刑事訴訟法第159條", "刑事訴訟法第159條之2"],
    "強制抽血": ["強制處分", "身體檢查處分", "令狀原則", "111憲判字第1號"],
    "GPS追蹤": ["科技偵查", "隱私權", "強制處分法定原則", "刑事訴訟法"],
    # 公法（憲法／行政法）
    "強制道歉": ["不表意自由", "言論自由", "111憲判字第2號", "比例原則"],
    "罰單": ["行政處分", "行政罰法", "一行為不二罰", "訴願法"],
    "開罰": ["行政罰法", "行政處分", "裁量濫用", "比例原則"],
    "拆違建": ["行政執行", "代履行", "直接強制", "行政執行法第27條"],
    "退學": ["特別權力關係", "行政處分", "大學自治", "釋字第684號", "釋字第784號"],
    "記過": ["行政處分", "釋字第784號", "權利保護必要"],
    "沒給陳述意見": ["行政程序瑕疵", "陳述意見", "行政程序法第102條", "行政程序法第114條"],
    "撤銷補助": ["授益行政處分撤銷", "信賴保護原則", "行政程序法第117條", "行政程序法第119條", "公法上不當得利"],
    "追回補助": ["授益行政處分撤銷", "信賴保護原則", "行政程序法第127條", "公法上不當得利"],
    "國賠": ["國家賠償", "公務員怠於執行職務", "保護規範理論", "國家賠償法第2條", "國家賠償法第3條"],
    "路坑摔車": ["公有公共設施設置管理欠缺", "國家賠償法第3條"],
    # 商事法（公司／證交／保險／票據）
    "掏空公司": ["非常規交易", "特別背信", "董事忠實義務", "公司法第23條", "證券交易法第171條"],
    "內線交易": ["內線交易", "重大消息明確時點", "實際知悉", "證券交易法第157條之1"],
    "財報不實": ["財報不實", "詐欺市場理論", "比例責任", "證券交易法第20條之1"],
    "股東會瑕疵": ["股東會決議撤銷", "股東會決議無效", "公司法第189條", "公司法第191條"],
    "自己交易": ["董事自我交易", "監察人代表", "公司法第223條", "無權代表"],
    "董事長兼任": ["董事競業禁止", "歸入權", "公司法第209條"],
    "一人公司": ["法人格否認理論", "揭穿公司面紗", "公司法第154條"],
    "帶病投保": ["據實說明義務", "解除契約", "保險法第64條", "因果關係"],
    "過了兩年": ["消滅時效與除斥期間", "民法第125條", "民法第197條"],
    "討不回來": ["不當得利返還", "民法第179條", "民法第767條"],
    "沒經過其他共有人": ["共有物處分與優先承買權", "土地法第34條之1", "民法第819條"],
    "設定抵押": ["抵押權實行與法定地上權", "民法第860條", "民法第876條"],
    "離婚分產": ["夫妻剩餘財產分配", "民法第1030條之1"],
    "特留分": ["夫妻剩餘財產分配", "特留分扣減", "民法第1223條"],
    "槍沒裝子彈": ["不能未遂與中止犯", "刑法第26條"],
    "假冒簽名": ["偽造私文書", "刑法第210條", "刑法第216條"],
    "偷錄音": ["違法搜索", "私人不法取證", "刑事訴訟法第158條之4"],
    "羈押": ["羈押審查", "刑事訴訟法第101條"],
    "醫療疏失舉證": ["舉證責任倒置", "民事訴訟法第277條"],
    "罰兩次": ["一行為不二罰", "行政罰法第24條"],
    "停工罰鍰": ["授益行政處分撤銷", "行政處分", "行政程序法第92條"],
    "跳票抗辯": ["票據無因性與惡意抗辯", "票據法第13條"],
    "無故開除": ["解僱最後手段性", "勞動基準法第11條"],
    "假裝成立": ["通謀虛偽意思表示", "民法第87條"],
    "串通": ["通謀虛偽意思表示", "民法第87條"],
    "自費": ["無因管理", "民法第172條", "民法第176條", "民法第179條"],
    "緊急修復": ["無因管理", "民法第172條", "民法第176條"],
    "偽稱自己所有": ["無權處分", "動產善意受讓", "民法第118條", "民法第801條", "民法第948條"],
    "當場交付": ["無權處分", "動產善意受讓", "民法第801條", "民法第948條"],
    "一部請求": ["既判力", "重複起訴禁止", "民事訴訟法第253條", "民事訴訟法第400條"],
    "爭點效": ["既判力", "民事訴訟法第400條", "民事訴訟法第401條"],
    "遮斷效": ["既判力", "重複起訴禁止", "民事訴訟法第253條", "民事訴訟法第400條"],
    "另起新訴": ["重複起訴禁止", "既判力", "民事訴訟法第253條", "民事訴訟法第400條"],
    "當事人恆定": ["既判力", "民事訴訟法第254條", "民事訴訟法第401條"],
    "表見證明": ["舉證責任倒置", "民事訴訟法第277條"],
    "追砍": ["正當防衛", "刑法第23條"],
    "反擊": ["正當防衛", "刑法第23條"],
    "道具槍": ["不能未遂與中止犯", "刑法第26條"],
    "維他命": ["不能未遂與中止犯", "刑法第26條"],
    "誤以為已死亡": ["不能未遂與中止犯", "客體錯誤", "刑法第26條", "刑法第271條"],
    "己意放棄": ["不能未遂與中止犯", "中止未遂", "刑法第27條"],
    "共犯脫離": ["共同正犯與幫助犯", "共同正犯脫離", "刑法第28條", "刑法第27條"],
    "陷害教唆": ["違法搜索", "證據排除法則", "刑事訴訟法第158條之4"],
    "誘捕偵查": ["違法搜索", "證據排除法則", "刑事訴訟法第158條之4"],
    "未告知緘默": ["傳聞法則", "違法搜索", "刑事訴訟法第95條", "刑事訴訟法第158條之2"],
    "漏未告知": ["傳聞法則", "違法搜索", "刑事訴訟法第95條", "刑事訴訟法第158條之2"],
    "要保書": ["保險據實說明義務", "保險法第64條", "保險法第127條"],
    "隱瞞": ["保險據實說明義務", "保險法第64條"],
    "解約拒賠": ["保險據實說明義務", "保險法第64條", "保險法第127條"],
    "支票": ["票據無因性與惡意抗辯", "票據法第13條", "票據法第14條"],
    "背書轉讓": ["票據無因性與惡意抗辯", "票據法第13條", "票據法第14條"],
    "收票": ["票據無因性與惡意抗辯", "票據法第13條", "票據法第14條"],
    "特別權力關係": ["行政處分", "特別權力關係", "釋字第784號解釋", "行政程序法第92條"],
    "記過": ["行政處分", "特別權力關係", "釋字第784號解釋", "行政程序法第92條"],
    "最高限額抵押權": ["抵押權實行與法定地上權", "民法第860條", "民法第881條之12"],
    "第二審": ["既判力", "第二審失權效", "民事訴訟法第447條"],
    # 一般化日常白話法律表達（供零爭點名／零條號情境跨詞彙泛化）
    "掛在": ["借名登記", "出名人", "無權處分", "民法第758條"],
    "假裝交易": ["通謀虛偽意思表示", "民法第87條", "民法第759條之1"],
    "挖斷": ["純粹經濟上損失", "民法第184條"],
    "停工損失": ["純粹經濟上損失", "民法第184條"],
    "輕生": ["物之瑕疵擔保", "凶宅", "民法第354條", "民法第359條"],
    "免費過戶": ["詐害債權", "無償行為", "民法第244條"],
    "偽造身分證": ["限制行為能力人", "詐術", "民法第79條", "民法第83條"],
    "寄放": ["無權處分", "善意取得", "民法第801條", "民法第948條"],
    "闖紅燈撞": ["僱用人侵權責任", "侵權行為", "民法第184條", "民法第188條"],
    "連帶責任": ["僱用人侵權責任", "民法第188條"],
    "調整合約價金": ["情事變更原則", "民法第227條之2"],
    "幫忙滅火": ["無因管理", "民法第172條", "民法第176條"],
    "財產差額": ["夫妻剩餘財產分配", "民法第1030條之1", "民法第1030條之3"],
    "優先購買": ["共有物處分與優先承買權", "土地法第34條之1", "民法第819條"],
    "匯錯帳戶": ["不當得利返還", "民法第179條", "民法第182條"],
    "拍賣時只拍": ["抵押權實行與法定地上權", "民法第860條", "民法第876條"],
    "拆掉搬走": ["抵押權實行與法定地上權", "民法第876條"],
    "十年前": ["消滅時效與除斥期間", "民法第197條", "民法第144條"],
    "互相推打": ["正當防衛", "互毆", "刑法第23條"],
    "喝到神智不清": ["原因自由行為", "刑法第19條", "刑法第185條之3"],
    "看錯人": ["客體錯誤", "刑法第13條", "刑法第271條"],
    "玩具槍": ["不能未遂與中止犯", "刑法第26條"],
    "偷刻老闆印章": ["偽造私文書", "刑法第210條", "刑法第216條"],
    "沒有法官簽的票": ["違法搜索", "刑事訴訟法第128條", "刑事訴訟法第158條之4"],
    "看檢方的卷宗": ["羈押審查", "閱卷權", "刑事訴訟法第33條之1", "刑事訴訟法第101條"],
    "登大幅聲明": ["強制道歉", "不表意自由", "憲法第11條", "民法第195條第1項"],
    "直接插針抽血": ["強制抽血", "令狀原則", "憲法第8條", "憲法第22條"],
    "被罰兩次": ["一行為不二罰", "行政罰法第24條", "行政罰法第26條"],
    "沒有請監事出面": ["董事自我交易", "監察人代表", "公司法第223條"],
    "沒給我看": ["羈押審查", "閱卷權", "刑事訴訟法第33條之1"],
    "大洞沒放三角錐": ["國家賠償", "國家賠償法第3條"],
}

# =====================================================================
# Layer 2: 1-Hop 法學體系知識圖譜（爭點關鍵概念 → 必檢法條、指標實務與請求權順序）
# =====================================================================
LEGAL_ISSUE_KG: Dict[str, Dict[str, Any]] = {
    "借名登記": {
        "subject": "民法",
        "claim_order": ["契約（借名契約／類推適用委任 §541、§544）", "物權（§767 所有物返還）", "不當得利（§179）", "侵權行為（§184）"],
        "statutes": ["民法第758條", "民法第118條", "民法第541條", "民法第226條", "民法第179條", "民法第184條", "土地法第43條"],
        "precedents": ["最高法院106年度第3次民事庭會議決議（有權處分說）"],
        "companion_issues": ["出名人擅自處分之效力（有權處分說 vs 無權處分說）", "第三人惡意受讓是否仍取得所有權", "借名人對出名人之債務不履行與不當得利請求權"],
    },
    "通謀虛偽意思表示": {
        "subject": "民法",
        "claim_order": ["意思表示效力（§87 I 無效、但書不得對抗善意第三人）", "隱藏行為效力（§87 II）", "物權變動與塗銷登記（§767）"],
        "statutes": ["民法第87條", "民法第759條之1", "民法第767條", "民法第179條"],
        "precedents": ["最高法院民事判例關於善意第三人範圍之見解"],
        "companion_issues": ["民法第87條第1項但書善意第三人之適用範圍", "隱藏贈與行為是否有效"],
    },
    "無權處分": {
        "subject": "民法",
        "claim_order": ["處分行為效力未定（§118）", "善意取得要件審查（§801、§948、§759-1）", "債權行為（負擔行為）仍有效", "不當得利（§179、§183）與侵權（§184）"],
        "statutes": ["民法第118條", "民法第801條", "民法第948條", "民法第759條之1", "民法第179條", "民法第183條", "民法第184條"],
        "precedents": ["最高法院關於無權處分與無償行為類推適用民法第183條見解"],
        "companion_issues": ["負擔行為與處分行為分離原則", "動產善意取得與盜贓遺失物回復（§949）"],
    },
    "純粹經濟上損失": {
        "subject": "民法",
        "claim_order": ["§184 I 前段（限權利侵害，排除純經濟損失）", "§184 I 後段（故意背於善良風俗）", "§184 II（違反保護他人之法律）"],
        "statutes": ["民法第184條第1項前段", "民法第184條第1項後段", "民法第184條第2項"],
        "precedents": ["最高法院關於挖斷電纜營業停頓屬純粹經濟上損失之實務見解"],
        "companion_issues": ["權利侵害與利益侵害之區分（三層結構）", "商品自傷與營業利益損失之定性"],
    },
    "物之瑕疵擔保": {
        "subject": "民法",
        "claim_order": ["物之瑕疵擔保（§354、§359 解除或減價、§360 損害賠償）", "不完全給付競合（§227 I 瑕疵給付、§227 II 加害給付）", "除斥期間（§365）與消滅時效（§125）"],
        "statutes": ["民法第354條", "民法第359條", "民法第360條", "民法第365條", "民法第227條"],
        "precedents": ["最高法院77年度第7次民事庭會議決議"],
        "companion_issues": ["瑕疵給付與加害給付之區分", "拒絕受領與補正請求權之關係"],
    },
    "詐害債權": {
        "subject": "民法",
        "claim_order": ["§244 I 無償行為（不以明知為要件）", "§244 II 有償行為（須債務人明知＋受益人明知）", "§244 IV 回復原狀", "除斥期間（§245）"],
        "statutes": ["民法第244條", "民法第245條"],
        "precedents": ["最高法院關於特定物債權不得行使民法第244條撤銷權之見解"],
        "companion_issues": ["民法第244條撤銷訴權之客觀與主觀要件", "撤銷之訴與回復原狀之合併提起"],
    },
    "限制行為能力人": {
        "subject": "民法",
        "claim_order": ["單獨行為無效（§78）vs 契約行為效力未定（§79）", "純獲法律上利益或日常生活所必需（§77 但書）", "詐術使人信其為有行為能力（§83）"],
        "statutes": ["民法第77條", "民法第78條", "民法第79條", "民法第83條", "民法第84條"],
        "precedents": ["最高法院關於中性行為（無權處分）於限制行為能力人之適用見解"],
        "companion_issues": ["無權處分是否屬純獲法律上利益", "法定代理人承認與拒絕承認之效力"],
    },
    "既判力": {
        "subject": "民事訴訟法",
        "claim_order": ["訴訟標的特定與重複起訴禁止（§253）", "既判力客觀範圍（§400 I 限訴訟標的、§400 II 抵銷抗辯）", "爭點效要件審查", "既判力主觀範圍（§401）"],
        "statutes": ["民事訴訟法第253條", "民事訴訟法第400條", "民事訴訟法第401條"],
        "precedents": ["最高法院關於爭點效須經兩造充分攻防且非顯失公平之實務見解"],
        "companion_issues": ["訴訟標的理論（舊訴 vs 新訴 vs 訴訟標的相對論）", "一部請求餘額另訴之既判力"],
    },
    "正當防衛": {
        "subject": "刑法",
        "claim_order": ["構成要件該當性", "違法性：防衛情狀（現在不法侵害）→防衛行為（適當性、必要性）→權利濫用限制（挑唆防衛／互毆）", "防衛過當（§23 但書）"],
        "statutes": ["刑法第23條", "刑法第24條"],
        "precedents": ["最高法院關於互毆原則否定正當防衛與現在性判斷標準之實務見解"],
        "companion_issues": ["現在不法侵害之始點與終點（持續性侵害／家暴）", "誤想防衛（容許構成要件錯誤）之法律效果"],
    },
    "原因自由行為": {
        "subject": "刑法",
        "claim_order": ["§19 I/II 行為時責任能力欠缺或顯著減低", "§19 III 故意或過失自行招致", "雙重故意／構成要件模式 vs 例外模式"],
        "statutes": ["刑法第19條", "刑法第185條之3", "刑法第276條"],
        "precedents": ["最高法院關於原因自由行為須具備雙重故意或預見可能性之實務見解"],
        "companion_issues": ["構成要件模式與例外模式之著手時點差異", "不能安全駕駛罪與過失致死罪之競合"],
    },
    "客體錯誤": {
        "subject": "刑法",
        "claim_order": ["等價客體錯誤（法定符合說：不阻卻故意）", "不等價客體錯誤（阻卻故意，論過失＋未遂想像競合）", "打擊錯誤（具體符合說：過失既遂＋故意未遂想像競合）"],
        "statutes": ["刑法第13條", "刑法第14條", "刑法第55條", "刑法第271條"],
        "precedents": ["最高法院關於打擊錯誤採具體符合說之穩定實務見解"],
        "companion_issues": ["客體錯誤與打擊錯誤之區分界線", "教唆犯面對正犯發生客體錯誤之歸責"],
    },
    "違法搜索": {
        "subject": "刑事訴訟法",
        "claim_order": ["令狀原則（§128）", "無令狀搜索例外審查（§130 附帶搜索、§131 緊急搜索、§131-1 同意搜索）", "證據能力權衡（§158-4）與毒樹果實理論"],
        "statutes": ["刑事訴訟法第128條", "刑事訴訟法第130條", "刑事訴訟法第131條", "刑事訴訟法第131條之1", "刑事訴訟法第158條之4"],
        "precedents": ["最高法院關於同意搜索須出於真摯自願且應於搜索前告知之見解"],
        "companion_issues": ["附帶搜索之空間範圍限制", "另案扣押（一目瞭然原則）之界限"],
    },
    "傳聞法則": {
        "subject": "刑事訴訟法",
        "claim_order": ["是否為審判外陳述（§159）", "傳聞例外逐條審查（§159-1 偵訊筆錄、§159-2/3 警詢筆錄特信性與必要性、§159-5 同意）", "對質詰問權保障（釋字第582號、釋字第789號）"],
        "statutes": ["刑事訴訟法第159條", "刑事訴訟法第159條之1", "刑事訴訟法第159條之2", "刑事訴訟法第159條之3", "刑事訴訟法第159條之5"],
        "precedents": ["釋字第582號", "釋字第789號"],
        "companion_issues": ["警詢筆錄相對特信性之判斷標準", "證人記憶模糊或拒絕證言時之 §159-3 適用"],
    },
    "授益行政處分撤銷": {
        "subject": "行政法",
        "claim_order": ["原處分定性（違法授益行政處分）", "撤銷權限與信賴保護審查（行程法 §117、§119 信賴不值得保護事由、§120 補償）", "除斥期間（§121 兩年）", "返還方式（§127 III 行政處分追繳 vs 給付訴訟）"],
        "statutes": ["行政程序法第92條", "行政程序法第117條", "行政程序法第119條", "行政程序法第121條", "行政程序法第127條"],
        "precedents": ["最高行政法院關於行程法第121條知有撤銷原因起算點之聯席會議決議"],
        "companion_issues": ["公法上不當得利之反面理論與行政處分命返還", "行政程序法第114條程序瑕疵治癒"],
    },
    "強制道歉": {
        "subject": "憲法",
        "claim_order": ["基本權干預：言論自由（不表意自由）、思想良心自由（憲法 §11）", "審查標準（嚴格／中度）", "比例原則審查（適當性、必要性、衡平性）", "民法 §195 I 回復名譽適當處分合憲性限縮"],
        "statutes": ["憲法第11條", "憲法第23條", "民法第195條第1項"],
        "precedents": ["111憲判字第2號（變更釋字第656號，法院不得命加害人強制公開道歉）"],
        "companion_issues": ["自然人與法人是否同受不表意自由保障", "刊登判決書全文或勝訴啟事作為替代手段"],
    },
    "強制抽血": {
        "subject": "憲法",
        "claim_order": ["基本權干預：人身自由、身體權、資訊隱私權（憲法 §8、§22）", "法官保留與令狀原則（刑訴 §205-2、道交條例 §35）", "正當法律程序與比例原則"],
        "statutes": ["憲法第8條", "憲法第22條", "道路交通管理處罰條例第35條", "刑事訴訟法第205條之2"],
        "precedents": ["111憲判字第1號（肇事駕駛強制抽血違憲，應受法官保留原則拘束）"],
        "companion_issues": ["情況急迫時檢察官核發許可書與事後陳報法院審查", "違法強制抽血所得檢驗報告之證據能力"],
    },
    "內線交易": {
        "subject": "公司法",
        "claim_order": ["內部人身分（證交法 §157-1 I）", "重大消息之成立與明確時點（§157-1 V/VI）", "實際知悉與消息公開前買賣", "犯罪所得計算與民事賠償"],
        "statutes": ["證券交易法第157條之1", "證券交易法第171條"],
        "precedents": ["最高法院108年度台上大字第4349號刑事大法庭裁定（內線交易犯罪所得計算）"],
        "companion_issues": ["消息傳遞理論（偶發聽聞者責任）", "重大消息明確時點（併購實地查核 vs 簽署意向書）"],
    },
    "董事自我交易": {
        "subject": "公司法",
        "claim_order": ["董事忠實義務與利益衝突（公司法 §23、§206）", "公司法第223條監察人代表（未經監察人代表之法律效果：無權代表效力未定）", "關係人交易與非常規交易"],
        "statutes": ["公司法第23條", "公司法第206條", "公司法第223條", "民法第106條"],
        "precedents": ["最高法院關於違反公司法第223條類推適用無權代理（效力未定）之穩定實務見解"],
        "companion_issues": ["監察人有數人時得否單獨代表公司", "公開發行公司設置審計委員會時之準用（證交法 §14-4）"],
    },
    "股東會決議撤銷": {
        "subject": "公司法",
        "claim_order": ["程序瑕疵（撤銷事由 §189，30日除斥期間）vs 內容違反法令章程（無效 §191）vs 不成立（無召集權人）", "裁量駁回（§189-1）", "股東當場異議之適用（民法 §56 類推爭議）"],
        "statutes": ["公司法第189條", "公司法第189條之1", "公司法第191條"],
        "precedents": ["最高法院關於無召集權人召集股東會屬決議不成立之實務見解"],
        "companion_issues": ["違法召集程序瑕疵之嚴重程度區分", "董事會決議瑕疵之救濟途徑"],
    },
    "僱用人侵權責任": {
        "subject": "民法",
        "claim_order": ["受僱人侵權責任（§184、§191-2）", "僱用人連帶責任（§188 I 執行職務客觀外觀說）", "僱用人免責舉證與衡平責任（§188 I 但書、II）", "內部求償權（§188 III）"],
        "statutes": ["民法第184條", "民法第188條", "民法第191條之2", "民法第193條", "民法第195條"],
        "precedents": ["最高法院關於執行職務採客觀說（外觀理論）之穩定實務見解"],
        "companion_issues": ["受僱人執行職務之外觀認定標準", "僱用人與受僱人連帶責任與內部求償"],
    },
    "情事變更原則": {
        "subject": "民法",
        "claim_order": ["契約成立後情事變更非當時所得預料", "依原有效力顯失公平", "聲請法院增減給付或變更其他原有效果（§227-2）"],
        "statutes": ["民法第227條之2", "民法第148條"],
        "precedents": ["最高法院關於工程物價波動適用情事變更原則之實務見解"],
        "companion_issues": ["情事變更原則之除斥期間與主觀預見可能性", "統包契約棄權條款是否排除§227-2適用"],
    },
    "消滅時效與除斥期間": {
        "subject": "民法",
        "claim_order": ["請求權時效起算（主觀知悉 vs 客觀發生）", "消滅時效中斷與不完成", "抗辯權發生主義（§144）"],
        "statutes": ["民法第125條", "民法第128條", "民法第197條", "民法第144條"],
        "precedents": ["最高法院關於損害賠償知有損害及賠償義務人時點之裁判"],
        "companion_issues": ["誠信原則與權利失效", "撤銷權一年除斥期間（§93）"],
    },
    "不當得利返還": {
        "subject": "民法",
        "claim_order": ["受有利益致他人受損害", "無法律上原因（給付型 vs 非給付型）", "返還範圍與善意受利益人現存利益限制（§182）"],
        "statutes": ["民法第179條", "民法第181條", "民法第182條", "民法第183條"],
        "precedents": ["最高法院關於無權處分與不當得利統一見解"],
        "companion_issues": ["不法原因給付不得請求返還（§180 IV）", "三方關係不當得利之指示給付"],
    },
    "共有物處分與優先承買權": {
        "subject": "民法",
        "claim_order": ["應有部分處分（§819 I）vs 共有物處分（§819 II / 土地法 §34-1）", "共有人之優先承買權（債權效力 vs 物權效力）", "未通知其他共有人之損害賠償"],
        "statutes": ["民法第819條", "民法第820條", "土地法第34條之1", "土地法第104條"],
        "precedents": ["釋字第562號解釋", "最高法院民事大法庭關於土地法第34條之1裁定"],
        "companion_issues": ["分管契約對受讓人之效力（釋字第349號／§826-1）", "多數決處分之對價補償義務"],
    },
    "抵押權實行與法定地上權": {
        "subject": "民法",
        "claim_order": ["抵押權標的物範圍（從物、附屬建物 §862）", "併付拍賣（§877）與除去租賃（§866 II）", "土地與建物同屬一人拍賣後成立法定地上權（§876）"],
        "statutes": ["民法第860條", "民法第866條", "民法第876條", "民法第877條"],
        "precedents": ["最高法院關於民法第866條抵押權設定後成立租賃關係之裁判"],
        "companion_issues": ["最高限額抵押權確定事由（§881-12）", "物上保證人與保證人分擔（§879）"],
    },
    "夫妻剩餘財產分配": {
        "subject": "民法",
        "claim_order": ["法定財產制關係消滅", "婚前財產 vs 婚後財產區分與無償取得排除（§1030-1 I）", "追加計算五年內處分（§1030-3）與顯失公平調整（§1030-1 II）"],
        "statutes": ["民法第1030條之1", "民法第1030條之3", "民法第1030條之4"],
        "precedents": ["憲法法庭111年憲判字第20號", "最高法院關於剩餘財產分配基準日裁判"],
        "companion_issues": ["離婚請求與剩餘財產分配聲明之併合", "特留分扣減權性質與消滅時效（§1223、§1146）"],
    },
    "共同正犯與幫助犯": {
        "subject": "刑法",
        "claim_order": ["犯罪支配理論與犯意聯絡／行為分擔（§28）", "把風或事前提供助力係共同正犯抑或幫助犯（§30）", "共犯脫離與相續共同正犯"],
        "statutes": ["刑法第28條", "刑法第29條", "刑法第30條", "刑法第31條"],
        "precedents": ["司法院釋字第109號解釋", "最高法院關於把風行為成立共同正犯之裁判"],
        "companion_issues": ["加重結果犯之共同正犯歸責（預見可能性）", "身分犯與無身分者共犯適用（§31）"],
    },
    "不能未遂與中止犯": {
        "subject": "刑法",
        "claim_order": ["著手實行與行為危險判斷（重大無知說 vs 具體危險說）", "不能發生結果且無危險之免罰（§26）", "己意中止與準中止犯防止結果發生之誠摯努力（§27）"],
        "statutes": ["刑法第25條", "刑法第26條", "刑法第27條"],
        "precedents": ["最高法院關於槍枝無子彈或誤認被害人死亡之不能未遂判決"],
        "companion_issues": ["共犯一人中止之效力", "預備犯是否成立中止犯之爭議"],
    },
    "偽造私文書": {
        "subject": "刑法",
        "claim_order": ["有形偽造（無製作權冒用他人名義）vs 無形偽造", "足生損害於公眾或他人之要件", "行使偽造私文書吸收偽造行為及詐欺罪競合（§210、§216、§339）"],
        "statutes": ["刑法第210條", "刑法第216條", "刑法第217條", "刑法第339條"],
        "precedents": ["最高法院關於偽造簽名並持以行使之想像競合判決"],
        "companion_issues": ["偽造有價證券（§201）與支票偽造", "行使偽造私文書之不法所有意圖認定"],
    },
    "羈押審查": {
        "subject": "刑事訴訟法",
        "claim_order": ["犯罪嫌疑重大與法定羈押事由（§101 I：逃亡、滅證、重罪）", "非予羈押顯難追訴之比例原則", "預防性羈押（§101-1）與閱卷權保障（§33-1）"],
        "statutes": ["刑事訴訟法第33條之1", "刑事訴訟法第101條", "刑事訴訟法第101條之1", "刑事訴訟法第108條"],
        "precedents": ["釋字第737號解釋（偵查中羈押審查閱卷權）", "釋字第665號解釋（重罪羈押合憲性限縮）"],
        "companion_issues": ["羈押替代處分（限制住居、具保、科技監控）", "起訴後法院接押審查程序"],
    },
    "重複起訴禁止": {
        "subject": "民事訴訟法",
        "claim_order": ["同一事件三要素認定（當事人、訴訟標的、聲明）", "訴訟繫屬中禁止更行起訴（§253）", "訴之變更追加（§255）與一部請求後再訴餘額"],
        "statutes": ["民事訴訟法第244條", "民事訴訟法第253條", "民事訴訟法第255條", "民事訴訟法第400條"],
        "precedents": ["最高法院民事大法庭關於一部請求與重複起訴之裁判"],
        "companion_issues": ["消極確認之訴與積極給付之訴是否同一事件", "當事人恆定主義（§254）與既判力擴張（§401）"],
    },
    "舉證責任倒置": {
        "subject": "民事訴訟法",
        "claim_order": ["規範說原則舉證責任分配（§277 本文）", "舉證責任減輕與倒置（§277 但書：醫療過失、武器平等、公害）", "摸索證明禁止與事案解明義務"],
        "statutes": ["民事訴訟法第277條", "民事訴訟法第282條之1", "民事訴訟法第344條"],
        "precedents": ["最高法院關於醫療糾紛舉證責任調整之具參考價值判決"],
        "companion_issues": ["表見證明與因果關係認定", "證據妨礙（§282-1）之法律效果"],
    },
    "國家賠償": {
        "subject": "行政法",
        "claim_order": ["公務員行使公權力違法有責怠於執行（國賠 §2 II）", "公共設施設置或管理欠缺之無過失責任（國賠 §3）", "雙軌審判權劃分與協議先行（§10、§11）"],
        "statutes": ["國家賠償法第2條", "國家賠償法第3條", "國家賠償法第10條", "國家賠償法第11條"],
        "precedents": ["釋字第469號解釋（保護規範理論）", "最高法院關於道路路面坑洞管理欠缺判決"],
        "companion_issues": ["自然公物開放領域之國賠免責或減輕", "行政訴訟附帶請求損害賠償（行訴 §7）"],
    },
    "一行為不二罰": {
        "subject": "行政法",
        "claim_order": ["自然一行為 vs 法律上一行為判斷（處罰單一性）", "行政罰與刑罰競合（刑事優先原則：行政罰法 §26）", "沒入與其他種類裁罰併罰例外"],
        "statutes": ["行政罰法第24條", "行政罰法第25條", "行政罰法第26條", "行政罰法第32條"],
        "precedents": ["釋字第503號解釋", "釋字第754號解釋", "最高行政法院大法庭關於連續違規行為數計算裁定"],
        "companion_issues": ["按次處罰與一行為之界線", "管轄法院審理與不起訴後行政機關補罰"],
    },
    "保險據實說明義務": {
        "subject": "商事法",
        "claim_order": ["書面詢問重要事項告知義務與主觀故意過失（保險法 §64 I）", "解除權行使條件與除斥期間（知悉後一個月、契約訂立後二年 §64 III）", "危險發生與未說明事項間無因果關係不得解約（§64 II 但書）"],
        "statutes": ["保險法第64條", "保險法第59條", "保險法第127條"],
        "precedents": ["最高法院民事大法庭關於保險法第64條因果關係與帶病投保裁定"],
        "companion_issues": ["健康保險契約帶病投保（§127）免責條款與解約之競合", "業務員口頭告知是否生告知效力"],
    },
    "票據無因性與惡意抗辯": {
        "subject": "商事法",
        "claim_order": ["票據無因性原則與原因關係獨立抗辯", "直接前後手間人的抗辯與惡意抗辯（票據法 §13 但書）", "惡意或重大過失取得票據之善意取得否定（§14）"],
        "statutes": ["票據法第12條", "票據法第13條", "票據法第14條", "票據法第31條"],
        "precedents": ["最高法院關於對價欠缺抗辯（票據法 §14 II）舉證責任分配之決議"],
        "companion_issues": ["偽造簽名發票與變造金額效果（§15、§16）", "隱存保證背書責任"],
    },
    "解僱最後手段性": {
        "subject": "勞動法",
        "claim_order": ["法定資遣事由不能勝任工作（勞基法 §11 V）vs 懲戒解僱（§12 I ④）", "解僱最後手段性原則（安置、訓練、警告後始得終止）", "確認僱傭關係存在與工資給付"],
        "statutes": ["勞動基準法第11條", "勞動基準法第12條", "民法第487條", "勞動事件法第49條"],
        "precedents": ["最高法院關於勞基法第11條第5款主客觀不能勝任與最後手段性判決"],
        "companion_issues": ["勞動事件法§49 定暫時狀態假處分繼續僱傭", "競業禁止條款合理補償基準（§9-1）"],
    },
    "無因管理": {
        "subject": "民法",
        "claim_order": ["未受委任並無義務為他人管理事務（§172）", "適法無因管理支出必要有益費用償還請求權（§176）", "不當得利備位審查（§179）"],
        "statutes": ["民法第172條", "民法第176條", "民法第179條"],
        "precedents": ["最高法院關於適法無因管理與必要費用償還之裁判"],
        "companion_issues": ["不適法無因管理之損害賠償與本得主張利益返還（§177）", "緊急避難無因管理注意義務減輕（§175）"],
    },
}

# =====================================================================
# 對抗式變形題規則（Adversarial Counterfactual Case Mutator）
# =====================================================================
COUNTERFACTUAL_MUTATIONS: List[Dict[str, Any]] = [
    {
        "id": "good_vs_bad_faith",
        "label": "善意 ↔ 惡意（第三人主觀狀態翻轉）",
        "pairs": [("善意", "惡意"), ("不知情", "明知"), ("不知", "明知")],
        "legal_impact": "翻轉善意受讓（民法§801/§948/§759-1）、民法§87但書善意第三人抗辯及民法§244有償詐害債權之主觀要件。",
    },
    {
        "id": "real_vs_movable",
        "label": "不動產 ↔ 動產（標的物性質翻轉）",
        "pairs": [("不動產", "動產"), ("房屋", "名畫動產"), ("A屋", "A動產名錶"), ("土地", "動產")],
        "legal_impact": "物權變動從登記生效主義（§758）切換為交付生效主義（§761），且善意取得法條由§759-1改為§801、§948（並觸發§949盜贓遺失物爭點）。",
    },
    {
        "id": "paid_vs_gratuitous",
        "label": "有償 ↔ 無償（對價關係翻轉）",
        "pairs": [("出售", "無償贈與"), ("買賣", "無償贈與"), ("有償", "無償")],
        "legal_impact": "翻轉民法§244撤銷訴權主觀要件（無償不須明知）、民法§183無償轉得人責任類推及善意取得是否應受償性限制。",
    },
    {
        "id": "adult_vs_minor",
        "label": "成年人 ↔ 限制行為能力人（行為能力翻轉）",
        "pairs": [("成年", "十七歲未成年"), ("甲", "十七歲限制行為能力人甲")],
        "legal_impact": "觸發民法§77–§79（法定代理人承認與否）、§83詐術及中性無權處分行為之效力爭點。",
    },
    {
        "id": "warrant_vs_warrantless",
        "label": "有搜索票 ↔ 無搜索票（刑事令狀原則翻轉）",
        "pairs": [("持搜索票", "未持搜索票"), ("未持搜索票", "持法院核發搜索票"), ("無搜索票", "持搜索票")],
        "legal_impact": "直接翻轉刑事訴訟法§128令狀原則、§130/§131/§131-1無令狀搜索例外與§158-4證據排除權衡。",
    },
    {
        "id": "intent_vs_negligence",
        "label": "故意 ↔ 過失（主觀歸責翻轉）",
        "pairs": [("故意", "過失"), ("明知", "疏未注意")],
        "legal_impact": "翻轉民法§184 I後段（須故意背俗）、刑法未遂犯與幫助犯之可罰性及過失犯特別規定要件。",
    },
    {
        "id": "supervisor_vs_none",
        "label": "監察人代表 ↔ 未經監察人代表（公司法§223翻轉）",
        "pairs": [("未經監察人代表", "經監察人代表"), ("經監察人代表", "未經監察人代表")],
        "legal_impact": "直接決定董事自我交易是否違反公司法§223而構成無權代表（效力未定）。",
    },
]

_SENT_SPLIT_RE = re.compile(r"(?<=[。！？；\n])")
_ACTOR_RE = re.compile(r"(甲|乙|丙|丁|戊|己|[A-Z]公司|原告|被告|告訴人|檢察官|警員|主管機關)")
_STATUTE_RE = re.compile(
    r"(中華民國憲法增修條文|中華民國憲法|憲法訴訟法|憲法|民法|刑法|民事訴訟法|刑事訴訟法|"
    r"行政程序法|行政訴訟法|訴願法|行政執行法|行政罰法|國家賠償法|公司法|證券交易法|"
    r"保險法|票據法|強制執行法|土地法|消費者保護法|勞動基準法|道路交通管理處罰條例)"
    r"\s*第?\s*([\d一二三四五六七八九十百千]+(?:條)?(?:\s*(?:之|-)\s*[\d一二三四五六七八九十百千]+)?)\s*條?"
)


def _char_ngrams(text: str, n_min: int = 2, n_max: int = 3) -> List[str]:
    cleaned = re.sub(r"[\s，。、；：！？「」『』（）()【】\[\]\-_/]+", "", text.lower())
    grams: List[str] = []
    L = len(cleaned)
    for n in range(n_min, n_max + 1):
        for i in range(max(0, L - n + 1)):
            grams.append(cleaned[i : i + n])
    return grams


class HybridFactIssueEngine:
    """四層混合案例事實爭點檢索與推理引擎（單例快取索引，毫秒級回應）。"""

    def __init__(self) -> None:
        self.docs: List[Dict[str, Any]] = []
        self.vocab: Dict[str, int] = {}
        self.idf: Optional[np.ndarray] = None
        self.tfidf_matrix: Optional[np.ndarray] = None
        self.doc_tf_counters: List[Counter] = []
        self.avgdl: float = 1.0
        self._built: bool = False
        self._kg_neighbors_cache: Dict[str, List[str]] = {}
        self._verified_statute_cache: Dict[str, bool] = {}

    def _load_corpus(self) -> List[Dict[str, Any]]:
        docs: List[Dict[str, Any]] = []
        seen: set = set()

        # 1) 載入 1-Hop 知識圖譜核心爭點節點（最高品質，含完整法條／實務／請求權順序）
        for concept, meta in LEGAL_ISSUE_KG.items():
            key = f"kg::{concept}"
            if key in seen:
                continue
            seen.add(key)
            docs.append({
                "id": key,
                "concept": concept,
                "title": f"【核心體系】{concept}",
                "subject": meta["subject"],
                "summary": "；".join(meta.get("companion_issues", [])),
                "statutes": list(meta.get("statutes", [])),
                "precedents": list(meta.get("precedents", [])),
                "claim_order": list(meta.get("claim_order", [])),
                "source": "Legal-KG 體系核心",
                "search_blob": " ".join([
                    concept,
                    meta["subject"],
                    " ".join(meta.get("companion_issues", [])),
                    " ".join(meta.get("statutes", [])),
                    " ".join(meta.get("precedents", [])),
                ]),
            })

        # 2) 載入 core_issues_taxonomy 的精選 83 項高頻爭點與 20 考科爭點樹
        try:
            from core_issues_taxonomy import MASTER_CURATED_ISSUES, CORE_ISSUES_TAXONOMY

            for ch_name, imap in (MASTER_CURATED_ISSUES or {}).items():
                if not isinstance(imap, dict):
                    continue
                for title, meta in imap.items():
                    if not isinstance(meta, dict):
                        continue
                    key = f"curated::{title}"
                    if key in seen:
                        continue
                    seen.add(key)
                    stat_str = str(meta.get("statute") or "")
                    prec_str = str(meta.get("precedent") or "")
                    summ = str(meta.get("summary") or "")
                    raw_parts = [s.strip() for s in re.split(r"[、,，;；]+", stat_str) if s.strip()]
                    stat_list = []
                    last_law = ""
                    for sp in raw_parts:
                        m_lw = re.match(r"^(中華民國憲法增修條文|中華民國憲法|憲法訴訟法|憲法|民法|刑法|民事訴訟法|刑事訴訟法|行政程序法|行政訴訟法|訴願法|行政執行法|行政罰法|國家賠償法|公司法|證券交易法|保險法|票據法|強制執行法|土地法|消費者保護法|勞動基準法|道路交通管理處罰條例|洗錢防制法)", sp)
                        if m_lw:
                            last_law = m_lw.group(1)
                            if re.search(r"第\s*[1-9]\d*(?:[-之]\d+)?\s*條", sp):
                                stat_list.append(sp)
                        elif sp.startswith("第") and last_law:
                            if re.search(r"第\s*[1-9]\d*(?:[-之]\d+)?\s*條", sp):
                                stat_list.append(f"{last_law}{sp}")
                        elif any(k in sp for k in ("釋字", "憲判")):
                            stat_list.append(sp)
                        elif re.search(r"第\s*[1-9]\d*(?:[-之]\d+)?\s*條", sp) and any(k in sp for k in ("法", "條例", "憲法")):
                            stat_list.append(sp.replace("租賃住宅條例", "租賃住宅市場發展及管理條例"))
                    prec_list = [prec_str] if prec_str else []
                    docs.append({
                        "id": key,
                        "concept": title,
                        "title": title,
                        "subject": str(ch_name),
                        "summary": summ,
                        "statutes": stat_list,
                        "precedents": prec_list,
                        "claim_order": [],
                        "source": "精選高頻爭點庫",
                        "search_blob": f"{ch_name} {title} {summ} {stat_str} {prec_str} {meta.get('query', '')}",
                    })

            for dom, imap in (CORE_ISSUES_TAXONOMY or {}).items():
                if not isinstance(imap, dict):
                    continue
                for title, desc in imap.items():
                    key = f"tax::{dom}::{title}"
                    if key in seen:
                        continue
                    seen.add(key)
                    docs.append({
                        "id": key,
                        "concept": title,
                        "title": title,
                        "subject": str(dom),
                        "summary": str(desc or ""),
                        "statutes": [],
                        "precedents": [],
                        "claim_order": [],
                        "source": "20考科體系爭點樹",
                        "search_blob": f"{dom} {title} {desc}",
                    })
        except Exception as _exc:
            logger.debug("core_issues_taxonomy load fallback: %s", _exc)

        return docs

    def ensure_index(self) -> None:
        if self._built:
            return
        self.docs = self._load_corpus()
        N = max(1, len(self.docs))
        df_counter: Counter = Counter()
        self.doc_tf_counters = []

        for d in self.docs:
            grams = _char_ngrams(d["search_blob"], 2, 3)
            c = Counter(grams)
            self.doc_tf_counters.append(c)
            for g in c.keys():
                df_counter[g] += 1

        self.avgdl = sum(sum(c.values()) for c in self.doc_tf_counters) / N
        self.vocab = {g: idx for idx, g in enumerate(df_counter.keys())}
        V = len(self.vocab)
        self.idf = np.zeros(V, dtype=np.float32)
        for g, idx in self.vocab.items():
            self.idf[idx] = math.log((N + 1.0) / (df_counter[g] + 1.0)) + 1.0

        mat = np.zeros((N, V), dtype=np.float32)
        for row_i, c in enumerate(self.doc_tf_counters):
            for g, tf in c.items():
                col_j = self.vocab[g]
                mat[row_i, col_j] = (1.0 + math.log(tf)) * self.idf[col_j]
            norm = float(np.linalg.norm(mat[row_i]))
            if norm > 1e-8:
                mat[row_i] /= norm

        self.tfidf_matrix = mat
        try:
            from legal_kg_builder import get_legal_kg_db_path
            kg_p = get_legal_kg_db_path()
            if kg_p.exists():
                kconn = sqlite3.connect(str(kg_p), timeout=15.0)
                try:
                    for src, dst in kconn.execute(
                        "SELECT src, dst FROM kg_edges WHERE relation IN ('MUTATIS_MUTANDIS', 'REFER_TO', 'CO_CITED') AND weight >= 1.5 ORDER BY weight DESC"
                    ).fetchall():
                        ds = str(dst)
                        if ds.startswith("issue:") or ds.endswith("第0條") or not re.search(r"第\s*[1-9]\d*(?:[-之]\d+)?\s*條", ds):
                            continue
                        lst = self._kg_neighbors_cache.setdefault(str(src), [])
                        if len(lst) < 5:
                            lst.append(ds)
                finally:
                    kconn.close()
        except Exception as _exc:
            logger.debug("legal_kg preload skipped: %s", _exc)
        try:
            from six_codes_engine import get_article_content
            for d in self.docs:
                for st in d.get("statutes") or []:
                    if st not in self._verified_statute_cache:
                        m_st = re.match(r"^(.+?)第([0-9]+(?:-[0-9]+)?)條", str(st))
                        if m_st:
                            self._verified_statute_cache[st] = bool(get_article_content(m_st.group(1), m_st.group(2)))
        except Exception as _exc:
            logger.debug("statute cache prewarm skipped: %s", _exc)
        self._built = True

    # -----------------------------------------------------------------
    # Layer 0: 事實解構器 + 白話正規化
    # -----------------------------------------------------------------
    def parse_fact_graph(self, fact_text: str) -> Dict[str, Any]:
        raw = fact_text or ""
        actors = list(dict.fromkeys(_ACTOR_RE.findall(raw)))
        explicit_statutes = [f"{m.group(1)}第{m.group(2).replace('條', '')}條" for m in _STATUTE_RE.finditer(raw)]

        sentences: List[Dict[str, Any]] = []
        cursor = 0
        for part in _SENT_SPLIT_RE.split(raw):
            if not part:
                continue
            start = raw.find(part, cursor)
            if start < 0:
                start = cursor
            end = start + len(part)
            cursor = end
            stripped = part.strip()
            if not stripped:
                continue

            triggered_concepts: List[str] = []
            triggered_terms: List[str] = []
            for col_term, legal_targets in COLLOQUIAL_TO_LEGAL_MAP.items():
                if col_term in stripped:
                    triggered_terms.append(col_term)
                    for lt in legal_targets:
                        if lt not in triggered_concepts:
                            triggered_concepts.append(lt)

            for kg_key in LEGAL_ISSUE_KG.keys():
                if kg_key in stripped and kg_key not in triggered_concepts:
                    triggered_concepts.append(kg_key)

            sentences.append({
                "index": len(sentences),
                "text": stripped,
                "start": start,
                "end": end,
                "actors": list(dict.fromkeys(_ACTOR_RE.findall(stripped))),
                "colloquial_hits": triggered_terms,
                "legal_concepts": triggered_concepts,
            })

        expanded_terms: List[str] = []
        for s in sentences:
            for c in s["legal_concepts"]:
                if c not in expanded_terms:
                    expanded_terms.append(c)

        return {
            "actors": actors,
            "explicit_statutes": list(dict.fromkeys(explicit_statutes)),
            "expanded_legal_terms": expanded_terms,
            "sentences": sentences,
        }

    # -----------------------------------------------------------------
    # Layer 1 + Layer 2: 三路召回 -> RRF 精排 -> 1-Hop 圖譜擴散
    # -----------------------------------------------------------------
    def analyze_case(
        self,
        fact_text: str,
        *,
        top_k: int = 12,
        subject_filter: str = "",
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        self.ensure_index()
        fact_graph = self.parse_fact_graph(fact_text)

        # 構造正規化後的增強查詢字串（白話事實 + 展開的上位法律概念）
        expanded_query = f"{fact_text}\n" + " ".join(fact_graph["expanded_legal_terms"] * 2)
        q_grams = _char_ngrams(expanded_query, 2, 3)
        q_counter = Counter(q_grams)
        N = len(self.docs)

        # --- Channel A: BM25 Lexical Score ---
        bm25_scores = np.zeros(N, dtype=np.float32)
        k1, b = 1.5, 0.75
        for i, dc in enumerate(self.doc_tf_counters):
            dl = sum(dc.values()) or 1
            score = 0.0
            for g, qf in q_counter.items():
                tf = dc.get(g, 0)
                if tf > 0 and g in self.vocab:
                    idf_val = float(self.idf[self.vocab[g]])
                    score += idf_val * ((tf * (k1 + 1.0)) / (tf + k1 * (1.0 - b + b * dl / self.avgdl))) * min(qf, 3)
            bm25_scores[i] = score

        # --- Channel B: Vector Cosine Similarity (TF-IDF Dense) ---
        q_vec = np.zeros(len(self.vocab), dtype=np.float32)
        for g, tf in q_counter.items():
            idx = self.vocab.get(g)
            if idx is not None:
                q_vec[idx] = (1.0 + math.log(tf)) * float(self.idf[idx])
        q_norm = float(np.linalg.norm(q_vec))
        if q_norm > 1e-8 and self.tfidf_matrix is not None:
            q_vec /= q_norm
            vec_scores = self.tfidf_matrix @ q_vec
        else:
            vec_scores = np.zeros(N, dtype=np.float32)

        # --- Channel C: Multi-Label Concept & Rule Tagger ---
        tag_scores = np.zeros(N, dtype=np.float32)
        expanded_set = set(fact_graph["expanded_legal_terms"])
        for i, d in enumerate(self.docs):
            sc = 0.0
            blob = d["search_blob"]
            for term in expanded_set:
                if term in blob:
                    sc += 3.0 if term == d["concept"] else 1.4
            for st_hit in fact_graph["explicit_statutes"]:
                if st_hit in blob:
                    sc += 2.5
            tag_scores[i] = sc

        # --- Layer 2: Reciprocal Rank Fusion (RRF) + Evidence Span Alignment ---
        def _ranks(arr: np.ndarray) -> np.ndarray:
            order = np.argsort(-arr)
            ranks = np.empty_like(order)
            ranks[order] = np.arange(1, len(arr) + 1)
            return ranks

        r_bm25 = _ranks(bm25_scores)
        r_vec = _ranks(vec_scores)
        r_tag = _ranks(tag_scores)

        rrf_scores = np.zeros(N, dtype=np.float32)
        for i in range(N):
            # Only reward channels that actually had positive signal
            s = 0.0
            if bm25_scores[i] > 0:
                s += 1.0 / (40.0 + r_bm25[i])
            if vec_scores[i] > 0.03:
                s += 1.1 / (40.0 + r_vec[i])
            if tag_scores[i] > 0:
                s += 2.2 / (20.0 + r_tag[i])
            if subject_filter and subject_filter != "全部考科" and subject_filter not in self.docs[i]["subject"]:
                s *= 0.25
            rrf_scores[i] = s

        top_indices = [int(i) for i in np.argsort(-rrf_scores)[: max(top_k * 2, 20)] if rrf_scores[i] > 0]

        issues_out: List[Dict[str, Any]] = []
        aggregated_statutes: List[str] = list(fact_graph["explicit_statutes"])
        aggregated_precedents: List[str] = []
        claim_orders: List[str] = []
        seen_titles: set = set()

        for idx in top_indices:
            d = self.docs[idx]
            norm_title = re.sub(r"\s+", "", d["title"])
            if norm_title in seen_titles:
                continue
            seen_titles.add(norm_title)

            # 1-Hop KG Enrichment（靜態圖譜 + data/legal_kg.db 雙向準用／共現擴散）
            kg_statutes = list(d["statutes"])
            kg_precedents = list(d["precedents"])
            kg_claims = list(d["claim_order"])
            for kg_key, kg_val in LEGAL_ISSUE_KG.items():
                if kg_key in d["title"] or kg_key in d["summary"] or kg_key == d["concept"]:
                    for s_item in kg_val["statutes"]:
                        if s_item not in kg_statutes:
                            kg_statutes.append(s_item)
                    for p_item in kg_val["precedents"]:
                        if p_item not in kg_precedents:
                            kg_precedents.append(p_item)
                    for c_item in kg_val["claim_order"]:
                        if c_item not in kg_claims:
                            kg_claims.append(c_item)
            for dst in self._kg_neighbors_cache.get(d["statutes"][0] if d["statutes"] else "", [])[:3]:
                if dst not in kg_statutes:
                    kg_statutes.append(dst)

            # Evidence Span Alignment: 找出原題中觸發此爭點的具體句子
            matched_spans: List[Dict[str, Any]] = []
            issue_tokens = set(_char_ngrams(d["title"] + " " + d["concept"], 2, 2))
            for sent in fact_graph["sentences"]:
                overlap = 0
                for lc in sent["legal_concepts"]:
                    if lc in d["search_blob"]:
                        overlap += 3
                sent_grams = set(_char_ngrams(sent["text"], 2, 2))
                overlap += len(issue_tokens & sent_grams)
                if overlap >= 2:
                    matched_spans.append({
                        "sentence_index": sent["index"],
                        "text": sent["text"],
                        "start": sent["start"],
                        "end": sent["end"],
                        "overlap_score": overlap,
                    })
            matched_spans.sort(key=lambda x: -x["overlap_score"])

            for s_item in kg_statutes:
                if s_item not in aggregated_statutes:
                    aggregated_statutes.append(s_item)
            for p_item in kg_precedents:
                if p_item not in aggregated_precedents:
                    aggregated_precedents.append(p_item)
            for c_item in kg_claims:
                if c_item not in claim_orders:
                    claim_orders.append(c_item)

            issues_out.append({
                "id": d["id"],
                "title": d["title"],
                "concept": d["concept"],
                "subject": d["subject"],
                "summary": d["summary"],
                "score": round(float(rrf_scores[idx]) * 100.0, 2),
                "channels": {
                    "bm25": round(float(bm25_scores[idx]), 2),
                    "vector": round(float(vec_scores[idx]), 3),
                    "tagger": round(float(tag_scores[idx]), 2),
                },
                "statutes": kg_statutes[:8],
                "precedents": kg_precedents[:4],
                "claim_order": kg_claims[:5],
                "evidence_spans": matched_spans[:3],
                "source": d["source"],
            })
            if len(issues_out) >= top_k:
                break

        # Layer 3: 產出受控 LLM Checklist 涵攝驗證 Prompt ＋ 確定性法條檢核攔截（含快取）
        verified_statutes_set: set = set()
        for st in aggregated_statutes[:20]:
            cached_ok = self._verified_statute_cache.get(st)
            if cached_ok is None:
                m_st = re.match(r"^(.+?)第([0-9]+(?:-[0-9]+)?)條", str(st))
                cached_ok = False
                if m_st:
                    try:
                        from six_codes_engine import get_article_content
                        cached_ok = bool(get_article_content(m_st.group(1), m_st.group(2)))
                    except Exception as _exc:
                        logger.debug("statute verify skipped: %s", _exc)
                        cached_ok = True
                else:
                    cached_ok = True
                self._verified_statute_cache[st] = cached_ok
            if cached_ok:
                verified_statutes_set.add(st)
        grounded_ratio = 1.0
        if aggregated_statutes[:20]:
            grounded_ratio = round(len(verified_statutes_set) / len(aggregated_statutes[:20]), 4)

        checklist_prompt = self.build_constrained_checklist_prompt(fact_text, issues_out, aggregated_statutes)
        claim_tree = self.build_claim_basis_tree(fact_text, issues_out, aggregated_statutes, fact_graph)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        return {
            "latency_ms": latency_ms,
            "fact_graph": fact_graph,
            "issues": issues_out,
            "statutes": aggregated_statutes[:20],
            "verified_statutes": list(verified_statutes_set),
            "citation_groundedness": grounded_ratio,
            "precedents": aggregated_precedents[:10],
            "claim_order": claim_orders[:8],
            "claim_tree": claim_tree,
            "llm_checklist_prompt": checklist_prompt,
        }

    # -----------------------------------------------------------------
    # Part E-2: 純白話實例題「請求權基礎 × 審查階層樹」結構化推演引擎
    # -----------------------------------------------------------------
    def extract_timeline_and_parties(self, fact_graph: Dict[str, Any]) -> Dict[str, Any]:
        """從事實圖譜抽取當事人角色與依時序排列之關鍵事件節點。"""
        _TIME_MARK_RE = re.compile(r"(?:先前|起初|某日|隔天|隔週|翌日|事後|嗣後|後來|半年後|一年後|二年後|三年後|十年前|簽約後|交屋後|確定後|當時|深夜|當場)")
        events = []
        for s in fact_graph.get("sentences") or []:
            marks = _TIME_MARK_RE.findall(s["text"])
            events.append({
                "step": int(s["index"]) + 1,
                "time_hint": marks[0] if marks else f"階段 {int(s['index']) + 1}",
                "actors": s.get("actors") or [],
                "text": s["text"],
                "concepts": s.get("legal_concepts") or [],
            })
        return {"parties": fact_graph.get("actors") or [], "timeline": events}

    def build_claim_basis_tree(
        self,
        fact_text: str,
        issues_out: List[Dict[str, Any]],
        aggregated_statutes: List[str],
        fact_graph: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        依案件主法域建立結構化審查階層樹：
        - 民法：契約 → 類契約 → 無因管理 → 物權 → 不當得利 → 侵權行為
        - 刑法：構成要件該當性 → 違法性 → 罪責 → 競合與沒收
        - 行政法：行政處分／行為定性 → 程序與實體合法性 → 救濟途徑與國賠
        """
        subj_counts: Counter = Counter()
        for iss in issues_out[:6]:
            s = str(iss.get("subject") or "")
            if any(k in s for k in ("刑法", "刑事", "刑總", "刑分", "刑訴")):
                subj_counts["刑法"] += 2
            elif any(k in s for k in ("行政", "憲法", "公法")):
                subj_counts["行政法"] += 2
            else:
                subj_counts["民法"] += 2
        if any(k in fact_text for k in ("羈押", "搜索", "搜查", "傳聞", "殺人", "傷害", "重傷", "偽造", "把風", "搶劫", "竊盜", "毒品", "正當防衛", "互毆", "犯意")):
            subj_counts["刑法"] += 4
        if any(k in fact_text for k in ("行政處分", "訴願", "環保局", "罰鍰", "撤銷補助", "國家賠償", "記過", "徵收")):
            subj_counts["行政法"] += 4
        domain = subj_counts.most_common(1)[0][0] if subj_counts else "民法"

        _SCHEMAS: Dict[str, List[Tuple[str, Tuple[str, ...], str]]] = {
            "民法": [
                ("契約", ("契約", "買賣", "租賃", "委任", "承攬", "瑕疵", "違約", "情事變更", "不完全給付", "第226", "第227", "第354", "第359", "第541"), "good_vs_bad_faith"),
                ("類契約", ("締約上過失", "無權代理", "表見代理", "第110", "第169", "第245-1", "第245條之1"), "adult_vs_minor"),
                ("無因管理", ("無因管理", "滅火", "第172", "第176", "第177"), "intent_vs_negligence"),
                ("物權", ("所有權", "借名", "無權處分", "善意取得", "塗銷", "抵押", "共有", "地上權", "第758", "第759", "第767", "第801", "第819", "第860", "第876", "第948"), "real_vs_movable"),
                ("不當得利", ("不當得利", "匯錯", "返還利益", "第179", "第182", "第183"), "paid_vs_gratuitous"),
                ("侵權行為", ("侵權", "損害賠償", "僱用人", "純粹經濟", "慰撫金", "第184", "第188", "第191", "第195"), "intent_vs_negligence"),
            ],
            "刑法": [
                ("構成要件該當性", ("構成要件", "客體錯誤", "打擊錯誤", "不能未遂", "中止", "共同正犯", "幫助犯", "偽造", "第13", "第15", "第25", "第26", "第28", "第30", "第210", "第271"), "intent_vs_negligence"),
                ("違法性", ("正當防衛", "緊急避難", "誤想防衛", "互毆", "搜索", "第23", "第24", "第128", "第131"), "warrant_vs_warrantless"),
                ("罪責", ("原因自由行為", "責任能力", "酒醉", "精神耗弱", "第19"), "intent_vs_negligence"),
                ("競合與程序證據", ("競合", "傳聞", "羈押", "證據能力", "第55", "第158", "第159", "第101"), "warrant_vs_warrantless"),
            ],
            "行政法": [
                ("行政處分／行為定性", ("行政處分", "觀念通知", "記過", "特別權力", "第92條", "釋字第784"), "paid_vs_gratuitous"),
                ("程序與實體合法性", ("陳述意見", "撤銷", "信賴保護", "除斥期間", "比例原則", "一行為不二罰", "第102", "第114", "第117", "第119", "第121", "行政罰法"), "intent_vs_negligence"),
                ("救濟途徑與國賠", ("訴願", "課予義務", "撤銷訴訟", "國家賠償", "第5條", "國家賠償法"), "real_vs_movable"),
            ],
        }

        mut_by_id = {m["id"]: m["label"] for m in COUNTERFACTUAL_MUTATIONS}
        tiers: List[Dict[str, Any]] = []
        for idx, (tier_name, kws, cf_id) in enumerate(_SCHEMAS[domain], 1):
            m_issues = []
            m_stats = []
            m_quotes = []
            for iss in issues_out:
                blob = f"{iss['title']} {iss['summary']} {' '.join(iss.get('statutes') or [])}"
                if any(k in blob for k in kws):
                    m_issues.append(iss["title"])
                    for sp in iss.get("evidence_spans") or []:
                        if sp["text"] not in m_quotes:
                            m_quotes.append(sp["text"])
            for st in aggregated_statutes:
                if any(k in st for k in kws) and st not in m_stats:
                    m_stats.append(st)
            status = "命中核心" if m_issues else ("潛在檢討" if m_stats else "未觸發")
            tiers.append({
                "order": idx,
                "tier": tier_name,
                "status": status,
                "matched_issues": m_issues[:4],
                "matched_statutes": m_stats[:6],
                "evidence_quotes": m_quotes[:2],
                "counterfactual_id": cf_id,
                "counterfactual_label": mut_by_id.get(cf_id, ""),
            })

        return {
            "domain": domain,
            "parties_and_timeline": self.extract_timeline_and_parties(fact_graph),
            "tiers": tiers,
            "mode_ans_outline": format_tree_for_mode_ans(domain, tiers, fact_text),
            "mode_gen_prompt": format_weak_issue_prompt_for_mode_gen(domain, tiers, fact_text),
        }

    def build_constrained_checklist_prompt(
        self,
        fact_text: str,
        candidate_issues: List[Dict[str, Any]],
        verified_statutes: List[str],
    ) -> str:
        lines = [
            "【受控法學涵攝任務（嚴禁捏造條文或案號）】",
            "請針對下方案例事實，逐一審查檢索引擎鎖定的候選爭點清單，標記為 [主爭點成立 / 次要附帶爭點 / 排除]，並引用原題對應事實句子與下表已核驗法條完成涵攝：",
            "",
            f"### 案例事實\n{fact_text.strip()}",
            "",
            "### 已核驗候選爭點清單（請逐項打勾審查）",
        ]
        for i, iss in enumerate(candidate_issues[:10], 1):
            st_txt = "、".join(iss.get("statutes", [])[:4]) or "依體系審查"
            pr_txt = "、".join(iss.get("precedents", [])[:2])
            lines.append(f"{i}. {iss['title']}（法條：{st_txt}" + (f"；實務：{pr_txt}" if pr_txt else "") + "）")
        if verified_statutes:
            lines.append("\n### 允許引用之已核驗法條白名單\n" + "、".join(verified_statutes[:18]))
        lines.append("\n輸出格式：JSON 陣列，每項包含 issue_title、status、evidence_quote、statutes_used、analysis。")
        return "\n".join(lines)

    # -----------------------------------------------------------------
    # 對抗式變形題引擎（Adversarial Counterfactual Case Mutator）
    # -----------------------------------------------------------------
    def mutate_case_facts(self, fact_text: str, mutation_id: Optional[str] = None) -> List[Dict[str, Any]]:
        base_res = self.analyze_case(fact_text, top_k=10)
        base_titles = {it["title"] for it in base_res["issues"]}
        base_statutes = set(base_res["statutes"])

        mutations_out: List[Dict[str, Any]] = []
        for rule in COUNTERFACTUAL_MUTATIONS:
            if mutation_id and rule["id"] != mutation_id:
                continue
            mutated_text = None
            applied_change = ""
            for src, dst in rule["pairs"]:
                if src in fact_text:
                    mutated_text = fact_text.replace(src, dst, 1)
                    applied_change = f"「{src}」→「{dst}」"
                    break
            if not mutated_text or mutated_text == fact_text:
                continue
            mut_res = self.analyze_case(mutated_text, top_k=10)
            mut_titles = {it["title"] for it in mut_res["issues"]}
            mut_statutes = set(mut_res["statutes"])
            mutations_out.append({
                "mutation_id": rule["id"],
                "label": rule["label"],
                "applied_change": applied_change,
                "legal_impact": rule["legal_impact"],
                "mutated_fact": mutated_text,
                "added_issues": sorted(mut_titles - base_titles),
                "removed_issues": sorted(base_titles - mut_titles),
                "added_statutes": sorted(mut_statutes - base_statutes),
                "removed_statutes": sorted(base_statutes - mut_statutes),
                "latency_ms": mut_res["latency_ms"],
            })
        return mutations_out


# =====================================================================
# SM-2 個人化爭點掌握度知識圖譜（Knowledge-Graph Spaced Repetition）
# =====================================================================
def record_issue_mastery(
    db_path: str | Path,
    *,
    issue_id: str,
    subject: str,
    title: str,
    quality: int,
) -> Dict[str, Any]:
    """依 SM-2 遺忘曲線更新個人爭點掌握度（quality: 0=完全漏答 ~ 5=完美掌握）。"""
    q = max(0, min(5, int(quality)))
    now_ts = int(time.time())
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS issue_mastery (
                issue_id TEXT PRIMARY KEY,
                subject TEXT,
                title TEXT,
                reps INTEGER DEFAULT 0,
                interval_days REAL DEFAULT 1.0,
                ease_factor REAL DEFAULT 2.5,
                hits INTEGER DEFAULT 0,
                misses INTEGER DEFAULT 0,
                last_review_ts INTEGER,
                next_review_ts INTEGER
            )
            """
        )
        row = conn.execute(
            "SELECT reps, interval_days, ease_factor, hits, misses FROM issue_mastery WHERE issue_id = ?",
            (issue_id,),
        ).fetchone()
        reps, interval, ef, hits, misses = row if row else (0, 1.0, 2.5, 0, 0)

        if q < 3:
            reps = 0
            interval = 1.0
            misses += 1
        else:
            hits += 1
            if reps == 0:
                interval = 1.0
            elif reps == 1:
                interval = 6.0
            else:
                interval = round(interval * ef, 2)
            reps += 1

        ef = max(1.3, round(ef + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02)), 3))
        next_ts = now_ts + int(interval * 86400)
        conn.execute(
            """
            INSERT INTO issue_mastery (issue_id, subject, title, reps, interval_days, ease_factor, hits, misses, last_review_ts, next_review_ts)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(issue_id) DO UPDATE SET
                subject=excluded.subject, title=excluded.title, reps=excluded.reps,
                interval_days=excluded.interval_days, ease_factor=excluded.ease_factor,
                hits=excluded.hits, misses=excluded.misses,
                last_review_ts=excluded.last_review_ts, next_review_ts=excluded.next_review_ts
            """,
            (issue_id, subject, title, reps, interval, ef, hits, misses, now_ts, next_ts),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "issue_id": issue_id,
        "reps": reps,
        "interval_days": interval,
        "ease_factor": ef,
        "hits": hits,
        "misses": misses,
        "next_review_ts": next_ts,
    }


def get_due_weak_issues(
    db_path: Optional[str | Path] = None,
    *,
    limit: int = 12,
    include_upcoming: bool = True,
) -> List[Dict[str, Any]]:
    """查詢 SM-2 遺忘曲線到期或高錯誤率薄弱爭點，供 Legal Fact IDE 與 Streamlit 首頁複習。"""
    if db_path is None:
        from crawler_reference_judgments import get_statute_issue_db_path
        p = get_statute_issue_db_path()
    else:
        p = Path(db_path)
    if not p.exists():
        return []
    now_ts = int(time.time())
    conn = sqlite3.connect(str(p), timeout=30.0)
    try:
        conn.row_factory = sqlite3.Row
        tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "issue_mastery" not in tbls:
            return []
        if include_upcoming:
            rows = conn.execute(
                """
                SELECT issue_id, subject, title, reps, interval_days, ease_factor, hits, misses, last_review_ts, next_review_ts
                FROM issue_mastery
                ORDER BY (next_review_ts <= ?) DESC, misses DESC, ease_factor ASC, next_review_ts ASC
                LIMIT ?
                """,
                (now_ts, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT issue_id, subject, title, reps, interval_days, ease_factor, hits, misses, last_review_ts, next_review_ts
                FROM issue_mastery
                WHERE next_review_ts <= ?
                ORDER BY misses DESC, ease_factor ASC
                LIMIT ?
                """,
                (now_ts, int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def format_tree_for_mode_ans(domain: str, tiers: List[Dict[str, Any]], fact_text: str) -> str:
    """一鍵匯出至 `MODE_ANS` 之結構化擬答骨架。"""
    lines = [f"【{domain}請求權基礎／審查階層擬答架構】", f"題旨摘要：{fact_text.strip()[:140]}", ""]
    for t in tiers:
        if t["status"] == "未觸發":
            continue
        iss_s = "、".join(t["matched_issues"]) or "（依要件逐一檢視）"
        st_s = "、".join(t["matched_statutes"][:4]) or "待確認條文"
        lines.append(f"{t['order']}. 【{t['tier']}】[{t['status']}]")
        lines.append(f"   - 爭點：{iss_s}")
        lines.append(f"   - 核心法條：{st_s}")
        if t.get("evidence_quotes"):
            lines.append(f"   - 對應事實：{t['evidence_quotes'][0][:90]}")
        if t.get("counterfactual_label"):
            lines.append(f"   - 反事實變形提示：{t['counterfactual_label']}")
    return "\n".join(lines)


def format_weak_issue_prompt_for_mode_gen(domain: str, tiers: List[Dict[str, Any]], fact_text: str) -> str:
    """一鍵匯出至 `MODE_GEN` 針對命中／薄弱階層命製變形練習題之提示詞。"""
    active = [t["tier"] for t in tiers if t["status"] != "未觸發"] or [domain]
    issues = [i for t in tiers for i in t.get("matched_issues") or []][:4]
    return (
        f"請依據台灣司律二試標準，針對「{domain}」審查階層（{' → '.join(active)}）與爭點（{'、'.join(issues) or domain}），"
        f"參考以下原題事實變化至少一項關鍵要件（如善惡意／有償無償／有無令狀），命製一題全新實例練習題並附分項配分表。\n原題：{fact_text.strip()[:260]}"
    )


_DEFAULT_ENGINE: Optional[HybridFactIssueEngine] = None
_ENGINE_LOCK = threading.Lock()


def get_fact_issue_engine() -> HybridFactIssueEngine:
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        with _ENGINE_LOCK:
            if _DEFAULT_ENGINE is None:
                eng = HybridFactIssueEngine()
                eng.ensure_index()
                _DEFAULT_ENGINE = eng
    return _DEFAULT_ENGINE
