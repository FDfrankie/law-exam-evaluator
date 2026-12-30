# -*- coding: utf-8 -*-
"""
benchmarks/tw_bar_issue_bench.py
================================
TW-BarIssueBench — 台灣司律二試案例事實爭點查找基準評測（Gold Benchmark）：
- 收錄 100 題涵蓋民法、民訴、刑法、刑訴、憲法、行政法、公司證交法之高擬真白話案例題
- 量化指標：Issue Recall@5/@10、Statute Recall、Citation Groundedness（零幻覺率）、P50/P95 延遲
- 自動對比「Naive 關鍵字基線」vs「P37 四層混合引擎（HybridFactIssueEngine）」
"""

from __future__ import annotations

import json
import math
import re
import statistics
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# 純白話 Blind Test 子集（32 題）：嚴格不含任何核心爭點名稱與法條條號，專測跨白話語義泛化能力
BLIND_PLAIN_CASES: List[Dict[str, Any]] = [
    {"id": "BLIND-01", "subject": "民法", "fact": "老王花錢買房子，為了稅務考量掛在好朋友老李的名字下。後來老李缺錢，沒問過老王就把房子賣給知道內情的小張並完成過戶。老王想把房子登記要回來。", "expected_issues": ["借名登記", "無權處分"], "expected_statutes": ["民法第758條", "民法第118條", "民法第541條"]},
    {"id": "BLIND-02", "subject": "民法", "fact": "陳先生欠銀行錢怕被查封，跟弟弟講好假裝交易把土地過戶到弟弟名下，其實雙方根本沒有買賣意思。弟弟轉手又賣給完全不知情的鄰居。", "expected_issues": ["通謀虛偽意思表示"], "expected_statutes": ["民法第87條", "民法第759條之1"]},
    {"id": "BLIND-03", "subject": "民法", "fact": "包商挖馬路不小心挖斷高壓線，隔壁電子廠沒受傷也沒有機器壞掉，但停電整整三天沒辦法開工，少賺了五百萬元營收。老闆想向包商求償停工損失。", "expected_issues": ["純粹經濟上損失"], "expected_statutes": ["民法第184條"]},
    {"id": "BLIND-04", "subject": "民法", "fact": "林小姐買了一間二手公寓，搬進去後才聽鄰居說前屋主曾在客廳輕生，而且廚房管線大漏水。林小姐想退屋拿回價金並求償裝潢費。", "expected_issues": ["物之瑕疵擔保"], "expected_statutes": ["民法第354條", "民法第359條"]},
    {"id": "BLIND-05", "subject": "民法", "fact": "黃老闆快被銀行查封財產了，把名下僅剩的透天厝免費過戶給太太，造成銀行追不到錢。", "expected_issues": ["詐害債權"], "expected_statutes": ["民法第244條"]},
    {"id": "BLIND-06", "subject": "民法", "fact": "十六歲高二生沒跟爸媽商量，偷偷用修圖偽造的身分證騙機車行自己二十歲，簽了分期契約牽走一台重機。", "expected_issues": ["限制行為能力人"], "expected_statutes": ["民法第79條", "民法第83條"]},
    {"id": "BLIND-07", "subject": "民法", "fact": "大明把價值十萬的名錶放在阿豪家裡寄放，阿豪沒問過大明就把錶以市價賣給完全不知情的小美並交給她。", "expected_issues": ["無權處分"], "expected_statutes": ["民法第801條", "民法第948條"]},
    {"id": "BLIND-08", "subject": "民法", "fact": "宅配員在送貨途中闖紅燈撞傷過馬路的路人，路人除了告宅配員賠醫藥費，也想叫宅配公司負連帶責任。", "expected_issues": ["僱用人侵權責任"], "expected_statutes": ["民法第184條", "民法第188條"]},
    {"id": "BLIND-09", "subject": "民法", "fact": "營造廠簽約蓋廠房後碰上全球原物料大缺貨，鋼材漲到原價三倍，再照原本價錢蓋會直接破產，想請法官調整合約價金。", "expected_issues": ["情事變更原則"], "expected_statutes": ["民法第227條之2"]},
    {"id": "BLIND-10", "subject": "民法", "fact": "隔壁工地失火沒人在家，阿寶見狀破門進去幫忙滅火卻燒壞自己外套，也花了兩千元買滅火器，事後想跟屋主要這筆費用。", "expected_issues": ["無因管理"], "expected_statutes": ["民法第172條", "民法第176條"]},
    {"id": "BLIND-11", "subject": "民法", "fact": "小周離婚了，婚後買的股票和房子都登記在另一半名下，另一半在半年前還把存款轉走一大筆給自己媽媽，小周想算清楚雙方財產差額。", "expected_issues": ["夫妻剩餘財產分配"], "expected_statutes": ["民法第1030條之1", "民法第1030條之3"]},
    {"id": "BLIND-12", "subject": "民法", "fact": "三兄弟一起擁有一塊農地，其中兩人沒通知老三就擅自把整塊地賣給建商，老三氣得主張自己有優先購買的權利。", "expected_issues": ["共有物處分與優先承買權"], "expected_statutes": ["民法第819條", "土地法第34條之1"]},
    {"id": "BLIND-13", "subject": "民法", "fact": "小芬誤把五十萬元匯錯帳戶給陌生人阿國，阿國不知情以為是發薪水拿去吃大餐花掉一半，還剩一半在帳戶裡，小芬要求全部還她。", "expected_issues": ["不當得利返還"], "expected_statutes": ["民法第179條", "民法第182條"]},
    {"id": "BLIND-14", "subject": "民法", "fact": "屋主向銀行借錢把土地與房子一起設定擔保，後來銀行拍賣時只拍掉土地沒拍房子，拍定人說要叫屋主把房子拆掉搬走。", "expected_issues": ["抵押權實行與法定地上權"], "expected_statutes": ["民法第860條", "民法第876條"]},
    {"id": "BLIND-15", "subject": "民法", "fact": "十年前被鄰居開車撞到腳骨折，當時就知道誰撞的也收到診斷書，但一直拖到今年才突然跑去法院提告要醫藥費。", "expected_issues": ["消滅時效與除斥期間"], "expected_statutes": ["民法第197條", "民法第144條"]},
    {"id": "BLIND-16", "subject": "民事訴訟法", "fact": "上一件官司我告阿強還借款一百萬，阿強拿我欠他的貨款來相抵，法官審完說貨款根本不存在判我贏了。沒想到阿強確定後又另案來告同一筆貨款。", "expected_issues": ["既判力"], "expected_statutes": ["民事訴訟法第400條", "民事訴訟法第253條"]},
    {"id": "BLIND-17", "subject": "民事訴訟法", "fact": "病患在手術台上突然休克變成植物人，病歷紀錄全鎖在醫院電腦裡，家屬完全看不懂醫學專業，法官討論要不要把證明沒有疏失的責任改給醫院扛。", "expected_issues": ["舉證責任倒置"], "expected_statutes": ["民事訴訟法第277條"]},
    {"id": "BLIND-18", "subject": "民事訴訟法", "fact": "房東在台北法院告房客討欠租一百萬，官司還在打，房東隔週又去新北法院再遞一張內容一模一樣的訴狀。", "expected_issues": ["重複起訴禁止"], "expected_statutes": ["民事訴訟法第253條"]},
    {"id": "BLIND-19", "subject": "刑法", "fact": "兩人在停車場互罵後捲起袖子互相推打，大胖先出拳打小瘦，小瘦掏出球棒反擊把大胖打斷肋骨，事後小瘦說自己是保護自己。", "expected_issues": ["正當防衛"], "expected_statutes": ["刑法第23條"]},
    {"id": "BLIND-20", "subject": "刑法", "fact": "阿偉知道自己一喝醉就會發酒瘋揮刀，卻故意灌下一整瓶烈酒喝到神智不清後開車上路，果真在路口撞死騎士。", "expected_issues": ["原因自由行為"], "expected_statutes": ["刑法第19條", "刑法第185條之3"]},
    {"id": "BLIND-21", "subject": "刑法", "fact": "槍手晚上埋伏想幹掉仇家，天太黑看錯人把路邊買消夜的路人殺了，另一槍卻打歪打死旁邊遛狗的阿伯。", "expected_issues": ["客體錯誤"], "expected_statutes": ["刑法第13條", "刑法第271條"]},
    {"id": "BLIND-22", "subject": "刑法", "fact": "兩人約好去超商偷東西，一個人負責站在門口把風看有沒有警察進來，另一個人進去撬開收銀機。", "expected_issues": ["共同正犯與幫助犯"], "expected_statutes": ["刑法第28條", "刑法第30條"]},
    {"id": "BLIND-23", "subject": "刑法", "fact": "小偷拿一把根本沒有撞針的壞玩具槍對人開火想殺人，完全不可能打出子彈傷人。", "expected_issues": ["不能未遂與中止犯"], "expected_statutes": ["刑法第26條"]},
    {"id": "BLIND-24", "subject": "刑法", "fact": "會計小姐為了掩蓋挪用的錢，私底下偷刻老闆印章蓋在偽造的銀行轉帳單上拿去櫃檯領錢。", "expected_issues": ["偽造私文書"], "expected_statutes": ["刑法第210條", "刑法第216條"]},
    {"id": "BLIND-25", "subject": "刑事訴訟法", "fact": "警方沒有法官簽的票也沒有急迫危險，直接撞開租屋門翻遍衣櫃找出毒品，律師說這樣抄出來的東西不能拿去定罪。", "expected_issues": ["違法搜索"], "expected_statutes": ["刑事訴訟法第128條", "刑事訴訟法第158條之4"]},
    {"id": "BLIND-26", "subject": "刑事訴訟法", "fact": "目擊路人在警察局做的筆錄說看到被告拿刀，可是正式開庭時路人已經搬去國外不肯回來接受律師發問，檢察官還是想唸警局筆錄。", "expected_issues": ["傳聞法則"], "expected_statutes": ["刑事訴訟法第159條", "刑事訴訟法第159條之2"]},
    {"id": "BLIND-27", "subject": "刑事訴訟法", "fact": "檢察官以嫌疑重大可能會串供逃跑要求把嫌犯關起來，律師在法官決定前要求看檢方的卷宗資料卻被拒絕。", "expected_issues": ["羈押審查"], "expected_statutes": ["刑事訴訟法第33條之1", "刑事訴訟法第101條"]},
    {"id": "BLIND-28", "subject": "憲法", "fact": "網紅在網路貼文罵人敗訴後，法院除了要他賠錢，還強迫他在四大報頭版登大幅聲明向原告道歉認錯，網紅認為不認同憑什麼強迫表態。", "expected_issues": ["強制道歉"], "expected_statutes": ["憲法第11條", "民法第195條第1項"]},
    {"id": "BLIND-29", "subject": "憲法", "fact": "警察抓到疑酒駕肇事的駕駛，對方昏迷不醒，員警沒有問過法官或檢察官就叫醫院護理師直接插針抽血驗酒精濃度。", "expected_issues": ["強制抽血"], "expected_statutes": ["憲法第8條", "憲法第22條"]},
    {"id": "BLIND-30", "subject": "行政法", "fact": "工廠把同一管強酸水排進溪裡，結果同一天先被地方環保局罰一百萬，隔週又被另一個主管單位再用另一條環保規章開罰一次，工廠覺得同一件事被罰兩次。", "expected_issues": ["一行為不二罰"], "expected_statutes": ["行政罰法第24條", "行政罰法第26條"]},
    {"id": "BLIND-31", "subject": "行政法", "fact": "機車騎士半夜騎在市政府養護的馬路上，因為路面破了大洞沒放三角錐摔成重傷，想叫市府賠錢。", "expected_issues": ["國家賠償"], "expected_statutes": ["國家賠償法第3條"]},
    {"id": "BLIND-32", "subject": "商事法", "fact": "公司董事長自己名下的土地高價賣給公司，簽買賣合約時沒有請監事出面代表公司簽字，股東覺得損害公司利益。", "expected_issues": ["董事自我交易"], "expected_statutes": ["公司法第223條"]},
]

# 多爭點複合盲測集（40 題）：零爭點名、零條號，涵蓋民/民訴/刑/刑訴/憲/行/商/勞 2-3 爭點交錯
COMPOSITE_BLIND_CASES: List[Dict[str, Any]] = [
    {"id": "COMP-01", "subject": "民法", "fact": "張三出錢買透天厝掛在表弟名下，表弟卻私自把房子抵押給銀行借款後跑路。", "expected_issues": ["借名登記", "無權處分", "抵押權"]},
    {"id": "COMP-02", "subject": "民法", "fact": "清潔工拖地沒放警示牌又撞翻推車導致顧客骨折，顧客要求賣場跟清潔工一起負責，並已拖了三年對方拒不賠。", "expected_issues": ["僱用人侵權責任", "侵權行為", "消滅時效"]},
    {"id": "COMP-03", "subject": "民法", "fact": "老大沒跟老二商量就把共有農地賣給建商，老二主張優先購買；同時建商發現地下埋滿廢棄物要求退錢。", "expected_issues": ["共有物處分", "物之瑕疵擔保"]},
    {"id": "COMP-04", "subject": "刑法", "fact": "男子喝到爛醉還堅持開車撞飛騎士，警方沒經法院許可叫醫院抽血驗酒精，筆錄也沒先告知可以不說話。", "expected_issues": ["原因自由行為", "強制抽血", "傳聞法則"]},
    {"id": "COMP-05", "subject": "公司法", "fact": "董事長把自家舊工廠高價賣給自家公司且沒請監事代表；後來董事會召開程序也有問題，股東抗議撤銷決議。", "expected_issues": ["董事自我交易", "股東會決議撤銷"]},
    {"id": "COMP-06", "subject": "商事法", "fact": "投保人填問卷時隱瞞三年前看診紀錄，後來車禍受傷請求給付；同時對方主張簽發的支票不能領。", "expected_issues": ["保險據實說明義務", "票據無因性"]},
    {"id": "COMP-07", "subject": "行政法", "fact": "環保單位同一天對工廠排同一管酸水連開兩張罰單，而且沒先給說明機會就直接宣布停工。", "expected_issues": ["一行為不二罰", "授益行政處分撤銷"]},
    {"id": "COMP-08", "subject": "民法", "fact": "買家發現新買公寓曾經發生不幸事件而且浴室整片壁癌滲水，賣家卻把唯一資產無償轉給配偶躲債。", "expected_issues": ["物之瑕疵擔保", "詐害債權"]},
    {"id": "COMP-09", "subject": "刑法", "fact": "男子持壞掉打不開的玩具槍搶超商，同夥在店門外幫忙留意警察，兩人辯稱根本不可能傷人。", "expected_issues": ["不能未遂", "共同正犯"]},
    {"id": "COMP-10", "subject": "民事訴訟法", "fact": "上一場官司告房客討租金，房客拿裝潢費相抵卻被駁回確定；結果房客隔月又去另一家法院再告同一筆裝潢費。", "expected_issues": ["既判力", "重複起訴禁止"]},
    {"id": "COMP-11", "subject": "民法", "fact": "未成年高中生沒獲父母同意買重機，同時父母把名下房子假裝賣給朋友避免被查封求償。", "expected_issues": ["限制行為能力人", "通謀虛偽"]},
    {"id": "COMP-12", "subject": "行政法", "fact": "騎士在市區馬路因為路面大坑沒燈摔癱想向政府要錢，同時市府撤銷他先前領取的急難補助要求退回。", "expected_issues": ["國家賠償", "授益行政處分撤銷"]},
    {"id": "COMP-13", "subject": "民法", "fact": "包商挖路不小心挖斷電纜害工廠停工三天少賺五百萬；同時誤匯款項給陌生人沒討回。", "expected_issues": ["純粹經濟上損失", "不當得利"]},
    {"id": "COMP-14", "subject": "民法", "fact": "隔壁工地起火屋主不在，鄰居破門幫忙救火燒壞外套；屋主事後卻把房屋私自移轉給朋友躲債。", "expected_issues": ["無因管理", "詐害債權"]},
    {"id": "COMP-15", "subject": "民法", "fact": "夫妻離婚要求算清楚婚後股票房產財產差額，但其中一筆土地早已掛在親友名下。", "expected_issues": ["夫妻剩餘財產分配", "借名登記"]},
    {"id": "COMP-16", "subject": "民法", "fact": "建商承攬工程碰上全球原物料漲價三倍想調整合約價金；同時買方主張地下室嚴重漏水要求退費。", "expected_issues": ["情事變更原則", "物之瑕疵擔保"]},
    {"id": "COMP-17", "subject": "民法", "fact": "司機送貨闖紅燈撞傷行人被要求跟貨運公司連帶負責；拖了三年對方沒賠還說已經過了請求年限。", "expected_issues": ["僱用人侵權責任", "消滅時效"]},
    {"id": "COMP-18", "subject": "民法", "fact": "朋友寄放名錶被私下轉讓給不知情第三人；屋主同時發現家裡浴室管線壁癌滲水。", "expected_issues": ["無權處分", "物之瑕疵擔保"]},
    {"id": "COMP-19", "subject": "民事訴訟法", "fact": "手術病患休克變植物人且病歷都在醫院形成武器不平等；同時原告又去另一家法院再告一次相同請求。", "expected_issues": ["舉證責任倒置", "重複起訴禁止"]},
    {"id": "COMP-20", "subject": "民事訴訟法", "fact": "前案拿債權相抵被法官認定不成立確定，後案卻又提起同一訴求且未通知另一共有人行使優先購買。", "expected_issues": ["既判力", "共有物處分"]},
    {"id": "COMP-21", "subject": "刑法", "fact": "兩人在停車場互罵後互相推打致重傷，警方到場未經同意進門翻箱倒櫃找出證物。", "expected_issues": ["正當防衛", "違法搜索"]},
    {"id": "COMP-22", "subject": "刑法", "fact": "槍手晚上埋伏看錯人殺死路人；事後警方沒有法官簽的票就強行搜查住處。", "expected_issues": ["客體錯誤", "違法搜索"]},
    {"id": "COMP-23", "subject": "刑法", "fact": "會計冒名簽字偷刻老闆印章轉走公司錢，同夥還在外面幫忙留意警察把風。", "expected_issues": ["偽造私文書", "共同正犯"]},
    {"id": "COMP-24", "subject": "刑法", "fact": "男子喝到神智不清仍開車撞死行人，而且警察偵訊時沒說可以不說話就直接做筆錄。", "expected_issues": ["原因自由行為", "傳聞法則"]},
    {"id": "COMP-25", "subject": "刑事訴訟法", "fact": "目擊證人移民國外拒絕出庭發問，檢方仍想用警局筆錄；同時嫌犯律師在審判前不給閱卷看卷宗。", "expected_issues": ["傳聞法則", "羈押審查"]},
    {"id": "COMP-26", "subject": "刑事訴訟法", "fact": "警員未持搜索票也沒有急迫危險就擅自闖入租屋處搜毒，之後偵訊還偷偷錄音並刑求逼供。", "expected_issues": ["違法搜索", "刑求"]},
    {"id": "COMP-27", "subject": "刑事訴訟法", "fact": "檢方聲請羈押不給閱卷，而且另一名證人已出國拒絕出庭接受詰問。", "expected_issues": ["羈押審查", "傳聞法則"]},
    {"id": "COMP-28", "subject": "憲法", "fact": "法院判網紅敗訴除賠錢外還要強制登報聲明道歉，同時警察對昏迷駕駛沒問法官就直接插針抽血。", "expected_issues": ["強制道歉", "強制抽血"]},
    {"id": "COMP-29", "subject": "行政法", "fact": "高中生因朝會服裝不整被記過兩次提起救濟，同時工廠排酸水在同一天遭連開兩張罰單。", "expected_issues": ["特別權力關係", "一行為不二罰"]},
    {"id": "COMP-30", "subject": "行政法", "fact": "市府撤銷已核發的急難補助追回款項，而且先前未給陳述意見機會就直接宣布停工。", "expected_issues": ["授益行政處分撤銷", "行政處分"]},
    {"id": "COMP-31", "subject": "行政法", "fact": "夜間騎士因道路大坑沒放三角錐摔傷向市府請求賠錢，同時主管機關對同一違規罰鍰重複處罰。", "expected_issues": ["國家賠償", "一行為不二罰"]},
    {"id": "COMP-32", "subject": "商事法", "fact": "主管提前知道併購內線消息搶先買股；同時董事長將自有土地高價賣給自家公司未請監事代表。", "expected_issues": ["內線交易", "董事自我交易"]},
    {"id": "COMP-33", "subject": "商事法", "fact": "投保人填問卷隱瞞病史後來申請住院理賠被拒；同時股東會召開程序瑕疵被訴請撤銷。", "expected_issues": ["保險據實說明義務", "股東會決議撤銷"]},
    {"id": "COMP-34", "subject": "商事法", "fact": "收票人明知未交貨仍低價受讓支票要求付款；同時賣家把唯一資產免費過戶給太太脫產。", "expected_issues": ["票據無因性", "詐害債權"]},
    {"id": "COMP-35", "subject": "勞動法", "fact": "公司沒安排訓練也沒有警告就直接開除員工不給資遣費；同時員工離職時被發現先前假冒老闆簽字領款。", "expected_issues": ["解僱最後手段性", "偽造私文書"]},
    {"id": "COMP-36", "subject": "民法", "fact": "高中生偽造身分證簽約買車；同時店員在路上送貨闖紅燈撞傷路人要求連帶賠償。", "expected_issues": ["限制行為能力人", "僱用人侵權責任"]},
    {"id": "COMP-37", "subject": "民法", "fact": "老友把土地設定抵押給銀行後只拍掉土地要求把房子拆掉搬走；同時另外兩人未通知老三就賣掉共有農地。", "expected_issues": ["抵押權實行", "共有物處分"]},
    {"id": "COMP-38", "subject": "民法", "fact": "雙方串通假裝交易將房屋過戶給弟弟；後來弟弟將房屋寄放的古董拿去賣給不知情鄰居。", "expected_issues": ["通謀虛偽", "無權處分"]},
    {"id": "COMP-39", "subject": "刑法", "fact": "男子拿壞掉的玩具槍行搶失敗，警方在未經同意進門搜出證物時還沒有說可以不說話。", "expected_issues": ["不能未遂", "違法搜索"]},
    {"id": "COMP-40", "subject": "行政法", "fact": "學校記過處分學生不服，同時市政府撤銷補助要求退還且沒給答辯機會。", "expected_issues": ["行政處分", "授益行政處分撤銷"]},
]

GOLD_BAR_CASES: List[Dict[str, Any]] = [
    {
        "id": "TW-CIV-01",
        "subject": "民法",
        "fact": "甲出資購買A屋，但為了避稅找人頭買房，將A屋借名登記在好友乙名下。事後乙缺錢，竟未經甲同意擅自出售並移轉登記給明知借名情事的惡意買受人丙。問甲得否向丙請求塗銷登記？",
        "expected_issues": ["借名登記", "無權處分"],
        "expected_statutes": ["民法第758條", "民法第118條", "民法第541條", "民法第179條"],
        "expected_precedents": ["最高法院106年度第3次民事庭會議決議"],
    },
    {
        "id": "TW-CIV-02",
        "subject": "民法",
        "fact": "甲為了逃避債權人追討，與乙串通假買賣將名下B土地移轉登記給乙，實際上並無買賣真意而是想無償贈與。乙隨後又將該地賣給不知情的善意第三人丙並完成登記。",
        "expected_issues": ["通謀虛偽意思表示"],
        "expected_statutes": ["民法第87條", "民法第759條之1"],
        "expected_precedents": [],
    },
    {
        "id": "TW-CIV-03",
        "subject": "民法",
        "fact": "營造商甲施工時疏未注意挖斷電纜，導致鄰近乙工廠停電三天、產線停擺受有營業利益損失五百萬元，但工廠機器設備並未毀損。乙向甲請求純經濟損失賠償。",
        "expected_issues": ["純粹經濟上損失"],
        "expected_statutes": ["民法第184條第1項前段", "民法第184條第1項後段"],
        "expected_precedents": [],
    },
    {
        "id": "TW-CIV-04",
        "subject": "民法",
        "fact": "甲向乙購買中古屋一棟，交屋後發現屋內曾經發生非自然身故事件屬於凶宅，且浴室嚴重漏水。甲主張解除契約並請求損害賠償。",
        "expected_issues": ["物之瑕疵擔保"],
        "expected_statutes": ["民法第354條", "民法第359條", "民法第227條"],
        "expected_precedents": ["最高法院77年度第7次民事庭會議決議"],
    },
    {
        "id": "TW-CIV-05",
        "subject": "民法",
        "fact": "債務人甲欠債不還，面臨銀行強制執行前，故意將名下唯一房產脫產，無償轉移財產登記給配偶乙，害及債權人丙之金錢債權受償。",
        "expected_issues": ["詐害債權"],
        "expected_statutes": ["民法第244條", "民法第245條"],
        "expected_precedents": [],
    },
    {
        "id": "TW-CIV-06",
        "subject": "民法",
        "fact": "十七歲未成年高中生甲未得法定代理人同意，向車行乙分期購買重型機車，且甲偽造身分證讓乙誤信其已成年。",
        "expected_issues": ["限制行為能力人"],
        "expected_statutes": ["民法第77條", "民法第79條", "民法第83條"],
        "expected_precedents": [],
    },
    {
        "id": "TW-CIV-07",
        "subject": "民法",
        "fact": "甲將名貴手錶寄放在乙處保管，乙竟未經授權偷賣給不知情且給付市價的善意第三人丙並完成交付。問丙是否取得手錶所有權？",
        "expected_issues": ["無權處分"],
        "expected_statutes": ["民法第118條", "民法第801條", "民法第948條"],
        "expected_precedents": [],
    },
    {
        "id": "TW-CIV-08",
        "subject": "民法",
        "fact": "貨運公司司機乙在送貨途中發生車禍撞傷行人甲，甲除請求醫藥費與精神慰撫金外，並要求僱用人公司連帶賠償。",
        "expected_issues": ["侵權行為", "僱用人侵權責任"],
        "expected_statutes": ["民法第184條", "民法第188條", "民法第191條之2"],
        "expected_precedents": [],
    },
    {
        "id": "TW-CIV-09",
        "subject": "民法",
        "fact": "承攬人甲承包大樓興建工程，簽約後因全球疫情導致鋼筋水泥物價飆漲三倍，依原契約價格履行顯失公平，甲訴請法院增加給付。",
        "expected_issues": ["情事變更原則"],
        "expected_statutes": ["民法第227條之2"],
        "expected_precedents": [],
    },
    {
        "id": "TW-CIVP-10",
        "subject": "民事訴訟法",
        "fact": "甲前訴請求乙返還借款一百萬元，乙在該訴訟中提出貨款債權一百萬元主張抵銷，法院審理後認定抵銷不成立判甲勝訴確定。事後乙就同一貨款債權另行起訴，甲主張前案已有既判力且不得重複起訴。",
        "expected_issues": ["既判力", "抵銷抗辯"],
        "expected_statutes": ["民事訴訟法第400條", "民事訴訟法第253條"],
        "expected_precedents": [],
    },
    {
        "id": "TW-CRIM-11",
        "subject": "刑法",
        "fact": "甲乙因停車糾紛起口角演變為互毆，甲先出手推倒乙，乙隨即持鐵棍反擊致甲重傷，事後乙抗辯自己係出於正當防衛。",
        "expected_issues": ["正當防衛"],
        "expected_statutes": ["刑法第23條"],
        "expected_precedents": [],
    },
    {
        "id": "TW-CRIM-12",
        "subject": "刑法",
        "fact": "甲明知自己喝醉酒後會失去控制力，仍為了壯膽故意喝下大量高粱酒至精神耗弱後酒駕上路，果真於路口撞死行人乙。",
        "expected_issues": ["原因自由行為"],
        "expected_statutes": ["刑法第19條", "刑法第185條之3"],
        "expected_precedents": [],
    },
    {
        "id": "TW-CRIM-13",
        "subject": "刑法",
        "fact": "甲計畫槍殺仇人乙，夜色昏暗中誤把路人丙認錯人當成乙而開槍射殺致死；另一次埋伏時開槍卻射偏擊中旁邊無辜的丁。",
        "expected_issues": ["客體錯誤"],
        "expected_statutes": ["刑法第13條", "刑法第55條", "刑法第271條"],
        "expected_precedents": [],
    },
    {
        "id": "TW-CRIMP-14",
        "subject": "刑事訴訟法",
        "fact": "警員未持搜索票也未經住戶同意，便強行破門進入甲住宅搜索並扣得安非他命與帳冊，檢察官以此作為起訴證據。辯護人主張屬於違法搜索應排除證據能力。",
        "expected_issues": ["違法搜索"],
        "expected_statutes": ["刑事訴訟法第128條", "刑事訴訟法第131條", "刑事訴訟法第158條之4"],
        "expected_precedents": [],
    },
    {
        "id": "TW-CRIMP-15",
        "subject": "刑事訴訟法",
        "fact": "證人乙於警詢筆錄中指證甲涉犯詐欺，但於審判期日出庭時翻供稱當時記憶不清，檢察官聲請將該警詢筆錄作為證據，辯護人主張違反傳聞法則。",
        "expected_issues": ["傳聞法則"],
        "expected_statutes": ["刑事訴訟法第159條", "刑事訴訟法第159條之2"],
        "expected_precedents": ["釋字第582號"],
    },
    {
        "id": "TW-CONST-16",
        "subject": "憲法",
        "fact": "名嘴甲在電視節目上發表不實言論侵害乙名譽，乙依民法第195條訴請法院命甲在四大報頭版刊登強制道歉啟事。甲抗辯強制道歉侵害其言論自由與不表意自由。",
        "expected_issues": ["強制道歉"],
        "expected_statutes": ["憲法第11條", "憲法第23條", "民法第195條第1項"],
        "expected_precedents": ["111憲判字第2號"],
    },
    {
        "id": "TW-CONST-17",
        "subject": "憲法",
        "fact": "甲酒後駕車肇事昏迷送醫，警員未報請檢察官核發許可書也未聲請法官令狀，逕行委託醫院對甲強制抽血檢測酒精濃度並作為有罪證據。",
        "expected_issues": ["強制抽血"],
        "expected_statutes": ["憲法第8條", "憲法第22條", "刑事訴訟法第205條之2"],
        "expected_precedents": ["111憲判字第1號"],
    },
    {
        "id": "TW-ADMIN-18",
        "subject": "行政法",
        "fact": "主管機關核發甲一百萬元創業補助金，一年半後發現甲當初附具虛偽不實資料，遂作成處分撤銷補助並直接以行政處分命甲限期返還追回補助款。甲主張信賴保護。",
        "expected_issues": ["授益行政處分撤銷"],
        "expected_statutes": ["行政程序法第117條", "行政程序法第119條", "行政程序法第127條"],
        "expected_precedents": [],
    },
    {
        "id": "TW-CORP-19",
        "subject": "公司法",
        "fact": "上市公司董事長甲在併購案簽署意向書前夕，獲悉該重大消息後，於消息尚未公開前即透過親友帳戶大量買進目標公司股票獲利，檢方以內線交易罪起訴。",
        "expected_issues": ["內線交易"],
        "expected_statutes": ["證券交易法第157條之1", "證券交易法第171條"],
        "expected_precedents": ["最高法院108年度台上大字第4349號刑事大法庭裁定"],
    },
    {
        "id": "TW-CORP-20",
        "subject": "公司法",
        "fact": "A股份有限公司董事甲將自己私人名下土地高價賣給A公司，簽約時竟由甲自己代表公司用印，完全未經監察人代表。股東乙主張該自己交易違反公司法規定無效。",
        "expected_issues": ["董事自我交易"],
        "expected_statutes": ["公司法第223條", "公司法第23條"],
        "expected_precedents": [],
    },
    # --- 擴充至 100 題司律二試黃金案例 (TW-021 ~ TW-100) ---
    {"id": "TW-CIV-21", "subject": "民法", "fact": "甲向建商乙購買預售屋，交屋後發現衛浴牆壁嚴重滲水漏水，過了兩年才委請律師發存證信函請求修繕或減少價金。", "expected_issues": ["物之瑕疵擔保"], "expected_statutes": ["民法第354條", "民法第359條"], "expected_precedents": []},
    {"id": "TW-CIV-22", "subject": "民法", "fact": "甲駕車不慎擦撞路邊停放的名車，直到過了兩年三個月後車主乙才提告請求賠償修車費及營業損失。", "expected_issues": ["消滅時效"], "expected_statutes": ["民法第197條", "民法第144條"], "expected_precedents": []},
    {"id": "TW-CIV-23", "subject": "民法", "fact": "甲未經乙允許擅自占用乙所有的空地作為收費停車場獲利數十萬元，乙發覺後請求甲吐出所收租金與不法利益。", "expected_issues": ["不當得利"], "expected_statutes": ["民法第179條", "民法第181條"], "expected_precedents": []},
    {"id": "TW-CIV-24", "subject": "民法", "fact": "甲乙丙三人共有A筆建地各三分之一，甲丙未通知乙即依土地法多數決將全筆土地賣給丁，乙憤而主張行使優先購買權。", "expected_issues": ["共有物處分"], "expected_statutes": ["土地法第34條之1", "民法第819條"], "expected_precedents": []},
    {"id": "TW-CIV-25", "subject": "民法", "fact": "甲將名下土地及地上三層樓透天厝均歸甲所有，嗣因欠債土地遭銀行實行抵押權拍賣並由乙拍定，乙向法院訴請甲拆屋還地。", "expected_issues": ["抵押權實行"], "expected_statutes": ["民法第876條", "民法第860條"], "expected_precedents": []},
    {"id": "TW-CIV-26", "subject": "民法", "fact": "甲與乙離婚時主張於婚姻關係存續中所購買的房產為婚後財產應納入剩餘財產分配，乙抗辯該屋係乙繼承父母遺產而來。", "expected_issues": ["夫妻剩餘財產分配"], "expected_statutes": ["民法第1030條之1"], "expected_precedents": []},
    {"id": "TW-CIV-27", "subject": "民法", "fact": "貨運公司司機甲送貨途中闖紅燈撞傷行人乙致殘，乙除了告司機甲，也要求貨運公司負連帶賠償責任。", "expected_issues": ["僱用人侵權責任"], "expected_statutes": ["民法第188條"], "expected_precedents": []},
    {"id": "TW-CIV-28", "subject": "民法", "fact": "包商甲承攬政府大型公共工程，施工期間遭遇國際鋼價與建材物價飆漲逾三倍，甲訴請法院調整增加工程報酬。", "expected_issues": ["情事變更原則"], "expected_statutes": ["民法第227條之2"], "expected_precedents": []},
    {"id": "TW-CIV-29", "subject": "民法", "fact": "甲為逃避債權人乙強制執行，竟與親友丙串通假裝成立高價買賣契約，將名下唯一別墅移轉登記給丙，隨後丙又轉賣不知情的丁。", "expected_issues": ["通謀虛偽意思表示"], "expected_statutes": ["民法第87條"], "expected_precedents": []},
    {"id": "TW-CIV-30", "subject": "民法", "fact": "施工包商甲怪手操作不慎挖斷台電地下電纜線，導致附近科學園區工廠停電一天營業停擺，工廠業者向甲請求純經濟上損失賠償。", "expected_issues": ["純粹經濟上損失"], "expected_statutes": ["民法第184條"], "expected_precedents": []},
    {"id": "TW-CIV-31", "subject": "民法", "fact": "年僅十六歲的高中生甲未事先獲得父母同意，刷卡簽約向車行分期購買價值十萬元的機車並已牽車上路，父母知情後拒不承認。", "expected_issues": ["限制行為能力人"], "expected_statutes": ["民法第79條", "民法第78條"], "expected_precedents": []},
    {"id": "TW-CIV-32", "subject": "民法", "fact": "欠債累累的甲在訴訟前將值錢古董字畫無償贈與兒子並移轉交付，導致原本債權人乙無從受償，乙向法院訴請撤銷該贈與。", "expected_issues": ["詐害債權"], "expected_statutes": ["民法第244條"], "expected_precedents": []},
    {"id": "TW-CIV-33", "subject": "民法", "fact": "乙未受甲委任也無授權，卻冒充是甲名下土地所有人名義，擅自把甲的建地賣給丙並完成所有權登記，丙明知實情仍配合受讓。", "expected_issues": ["無權處分"], "expected_statutes": ["民法第118條", "民法第758條"], "expected_precedents": []},
    {"id": "TW-CIV-34", "subject": "民法", "fact": "甲為了規避豪宅稅，請好友乙當人頭出面登記購買B屋並由甲繳納全部頭期款與貸款，嗣後乙偷偷將B屋出賣予惡意第三人丙。", "expected_issues": ["借名登記", "無權處分"], "expected_statutes": ["民法第118條", "民法第541條"], "expected_precedents": []},
    {"id": "TW-CIV-35", "subject": "民法", "fact": "房屋所有權人甲將住處出租給乙三年並未通知乙就將該屋賣給丙，丙取得所有權後要求乙立刻搬離，乙抗辯買賣不破租賃。", "expected_issues": ["不破租賃", "租賃"], "expected_statutes": ["民法第425條"], "expected_precedents": []},
    {"id": "TW-CIV-36", "subject": "民法", "fact": "甲租賃乙之店面經營餐飲，承租沒多久就將店面一半轉租給丙使用卻沒經過乙的同意，乙認為構成違法轉租並終止租約。", "expected_issues": ["轉租"], "expected_statutes": ["民法第443條"], "expected_precedents": []},
    {"id": "TW-CIV-37", "subject": "民法", "fact": "甲購買二手車後過戶始發現該車曾為嚴重泡水事故車，車商卻在契約以定型化條款免除瑕疵責任，甲請求減少價金或解約。", "expected_issues": ["物之瑕疵擔保"], "expected_statutes": ["民法第354條", "民法第359條"], "expected_precedents": []},
    {"id": "TW-CIV-38", "subject": "民法", "fact": "甲借款一百萬給乙並以丙之房屋設定抵押權後，乙另將該房屋低價長租給丁，使抵押權拍賣無人應買，銀行向法院聲請除去租賃。", "expected_issues": ["抵押權實行"], "expected_statutes": ["民法第866條", "民法第860條"], "expected_precedents": []},
    {"id": "TW-CIV-39", "subject": "民法", "fact": "甲死後遺有現金五百萬，但立有公證遺囑將遺產全部留給小兒子丙，大兒子乙遭剝奪應繼分，主張依遺囑行使特留分扣減權。", "expected_issues": ["夫妻剩餘財產分配", "遺產"], "expected_statutes": ["民法第1223條", "民法第1030條之1"], "expected_precedents": []},
    {"id": "TW-CIV-40", "subject": "民法", "fact": "甲因過失在網路轉帳輸入錯誤帳號，將貨款五十萬元誤匯入陌生人乙帳戶，乙竟迅速領光花用一空，甲請求返還五十萬元。", "expected_issues": ["不當得利"], "expected_statutes": ["民法第179條", "民法第182條"], "expected_precedents": []},
    {"id": "TW-CIV-41", "subject": "民法", "fact": "甲見乙出國旅遊屋頂鐵皮遭颱風吹落恐砸傷路人，遂自費請工人緊急修復，事後向返國的乙請求支出的修繕費用。", "expected_issues": ["不當得利", "委任"], "expected_statutes": ["民法第179條"], "expected_precedents": []},
    {"id": "TW-CIV-42", "subject": "民法", "fact": "外送平台司機甲趕單超速衝撞行人乙，乙主張平台業者於系統派單與懲戒具有監督關係，應依僱用人規定連帶負責。", "expected_issues": ["僱用人侵權責任"], "expected_statutes": ["民法第188條"], "expected_precedents": []},
    {"id": "TW-CIV-43", "subject": "民法", "fact": "建商乙與地主甲合建期間突遇全球疫情導致關鍵進口設備斷鏈與營建人工暴漲，雙方就工期延宕與給付追加發生嚴重爭執。", "expected_issues": ["情事變更原則"], "expected_statutes": ["民法第227條之2"], "expected_precedents": []},
    {"id": "TW-CIV-44", "subject": "民法", "fact": "甲將名錶委託友人乙保管，乙竟偽稱自己所有以市價賣給不知情的路人丙並當場交付，甲發現後向丙要求返還名錶。", "expected_issues": ["無權處分"], "expected_statutes": ["民法第118條", "民法第801條"], "expected_precedents": []},
    {"id": "TW-CIV-45", "subject": "民法", "fact": "共有人甲擅自把共有森林大樹砍伐出售給知情木材商，其餘共有人乙、丙不服，主張甲處分共有物未經全體同意無效。", "expected_issues": ["共有物處分"], "expected_statutes": ["民法第819條", "土地法第34條之1"], "expected_precedents": []},
    {"id": "TW-CIV-46", "subject": "民法", "fact": "甲於網路拍賣下單標購高價古董花瓶後超過四年才發覺賣家所付鑑定書不實，卻早過了三年時效與一年除斥期間始提告撤銷。", "expected_issues": ["消滅時效"], "expected_statutes": ["民法第197條", "民法第125條"], "expected_precedents": []},
    {"id": "TW-CIV-47", "subject": "民法", "fact": "甲公司以名下廠房設定最高限額抵押權向銀行貸款，嗣廠房遭第三人假扣押查封，雙方爭議擔保債權原債權確定與實行範圍。", "expected_issues": ["抵押權實行"], "expected_statutes": ["民法第860條", "民法第881條之12"], "expected_precedents": []},
    {"id": "TW-CIV-48", "subject": "民法", "fact": "甲受配偶長期外遇侵害精神痛苦，訴請離婚並於同一訴訟中併同請求損害賠償與婚後財產剩餘分配。", "expected_issues": ["夫妻剩餘財產分配", "侵害配偶權"], "expected_statutes": ["民法第1030條之1", "民法第195條"], "expected_precedents": []},
    {"id": "TW-CP-49", "subject": "民事訴訟法", "fact": "甲對乙提起所有物返還之訴獲得勝訴確定判決後，甲在判決後竟又將土地賣給丙，嗣丙向法院另案再告乙主張先前既判力及於自己。", "expected_issues": ["既判力"], "expected_statutes": ["民事訴訟法第400條", "民事訴訟法第401條"], "expected_precedents": []},
    {"id": "TW-CP-50", "subject": "民事訴訟法", "fact": "甲先以乙為被告訴請返還借款一百萬尚在台北地院審理中，卻又在士林地院針對同一筆借款契約再告乙請求給付本息。", "expected_issues": ["重複起訴禁止"], "expected_statutes": ["民事訴訟法第253條", "民事訴訟法第244條"], "expected_precedents": []},
    {"id": "TW-CP-51", "subject": "民事訴訟法", "fact": "病患家屬甲控告醫院醫師手術醫療疏失請求賠償，因病歷專業門檻極高無法證明確切過失環節，向法院聲請舉證責任倒置或減輕。", "expected_issues": ["舉證責任倒置"], "expected_statutes": ["民事訴訟法第277條"], "expected_precedents": []},
    {"id": "TW-CP-52", "subject": "民事訴訟法", "fact": "甲就車禍損害對乙先聲明一部請求五十萬獲勝確定，事後傷勢惡化又就同一車禍另行提起前訴未請求的一百萬元餘額之訴。", "expected_issues": ["既判力", "重複起訴禁止"], "expected_statutes": ["民事訴訟法第400條", "民事訴訟法第253條"], "expected_precedents": []},
    {"id": "TW-CP-53", "subject": "民事訴訟法", "fact": "被告乙於第二審言詞辯論期日才突然提出第一審從未主張過的時效抗辯與抵銷抗辯，原告甲主張已逾時應予失權駁回。", "expected_issues": ["既判力", "逾時提出"], "expected_statutes": ["民事訴訟法第400條", "民事訴訟法第447條"], "expected_precedents": []},
    {"id": "TW-CP-54", "subject": "民事訴訟法", "fact": "乙對甲起訴請求確認甲的五十萬元本票債權不存在，審理中甲竟另行提起反訴請求乙給付同張本票借款，兩造爭議訴訟標的重複。", "expected_issues": ["重複起訴禁止"], "expected_statutes": ["民事訴訟法第253條", "民事訴訟法第400條"], "expected_precedents": []},
    {"id": "TW-CP-55", "subject": "民事訴訟法", "fact": "公害污染訴訟中工廠偷偷銷毀廢水排放監測紀錄使被害居民無法舉證污染源，被害人聲請法院依證據妨礙法則轉換舉證責任。", "expected_issues": ["舉證責任倒置"], "expected_statutes": ["民事訴訟法第277條", "民事訴訟法第282條之1"], "expected_precedents": []},
    {"id": "TW-CP-56", "subject": "民事訴訟法", "fact": "原告甲告錯人把已經轉手的貨物受託人當作所有權人起訴，一審後才想追加真正所有人為主觀預備合併之被告。", "expected_issues": ["當事人適格"], "expected_statutes": ["民事訴訟法第249條"], "expected_precedents": []},
    {"id": "TW-CP-57", "subject": "民事訴訟法", "fact": "債權人甲擔心債務人乙將僅存豪宅脫產，於起訴前向法院繳納擔保金聲請假扣押裁定禁止乙處分不動產。", "expected_issues": ["假扣押"], "expected_statutes": ["民事訴訟法第522條"], "expected_precedents": []},
    {"id": "TW-CP-58", "subject": "民事訴訟法", "fact": "債務人乙在一審判決敗訴確定後，竟又對債權人甲提起債務人異議之訴主張訴訟確定前已經清償或抵銷完畢，法院審查既判力基準時。", "expected_issues": ["既判力"], "expected_statutes": ["民事訴訟法第400條"], "expected_precedents": []},
    {"id": "TW-CP-59", "subject": "民事訴訟法", "fact": "醫療訴訟中原告主張醫院提出不完整護理紀錄，主張依據民事訴訟法第277條但書減輕因果關係之舉證難度。", "expected_issues": ["舉證責任倒置"], "expected_statutes": ["民事訴訟法第277條"], "expected_precedents": []},
    {"id": "TW-CP-60", "subject": "民事訴訟法", "fact": "原告甲在訴訟繫屬中將系爭土地所有權移轉給第三人丙，法官釐清當事人恆定主義下該判決既判力對丙是否發生效力。", "expected_issues": ["既判力"], "expected_statutes": ["民事訴訟法第254條", "民事訴訟法第401條"], "expected_precedents": []},
    {"id": "TW-CP-61", "subject": "民事訴訟法", "fact": "甲乙就共有土地分割訴訟歷經確定判決後，共有人之一丙就分割補償價金又另起新訴，爭議確定判決遮斷效範圍。", "expected_issues": ["重複起訴禁止", "既判力"], "expected_statutes": ["民事訴訟法第253條", "民事訴訟法第400條"], "expected_precedents": []},
    {"id": "TW-CP-62", "subject": "民事訴訟法", "fact": "車禍被害人甲主張加害人乙夜間逆向超速，依表見證明法則要求由被告乙就無過失負擔舉證責任。", "expected_issues": ["舉證責任倒置"], "expected_statutes": ["民事訴訟法第277條"], "expected_precedents": []},
    {"id": "TW-CP-63", "subject": "民事訴訟法", "fact": "甲先起訴請求確認租賃關係存在尚未確定，房東乙另案起訴請求返還租賃房屋，法院審查二訴有無重複起訴或先行中止問題。", "expected_issues": ["重複起訴禁止"], "expected_statutes": ["民事訴訟法第253條"], "expected_precedents": []},
    {"id": "TW-CP-64", "subject": "民事訴訟法", "fact": "遺產繼承人之一甲訴請確認遺囑無效並請求給付特留分價額，他繼承人抗辯前案已就遺囑效力作成確定判決具爭點效。", "expected_issues": ["既判力"], "expected_statutes": ["民事訴訟法第400條", "民事訴訟法第401條"], "expected_precedents": []},
    {"id": "TW-CRIM-65", "subject": "刑法", "fact": "甲與乙密謀行竊超商收銀機，約定由乙在店門口把風通報警車動向、甲入內行竊並分贓，乙抗辯自己沒動手拿錢僅算幫助犯。", "expected_issues": ["共同正犯"], "expected_statutes": ["刑法第28條", "刑法第30條"], "expected_precedents": ["司法院釋字第109號解釋"]},
    {"id": "TW-CRIM-66", "subject": "刑法", "fact": "甲恨仇家乙入骨，深夜持未裝填子彈的玩具道具槍對著乙扣下扳機欲射殺之，扣板機發現沒有實彈驚呆，檢方起訴殺人未遂。", "expected_issues": ["不能未遂"], "expected_statutes": ["刑法第26條", "刑法第25條"], "expected_precedents": []},
    {"id": "TW-CRIM-67", "subject": "刑法", "fact": "甲擅自偽刻公司董事長印章，並在空白借據及本票上假冒簽名蓋印後持以向融資公司辦理借款，事後資金週轉不靈遭揭穿。", "expected_issues": ["偽造私文書"], "expected_statutes": ["刑法第210條", "刑法第216條"], "expected_precedents": []},
    {"id": "TW-CRIM-68", "subject": "刑法", "fact": "甲持美工刀追砍手無寸鐵的乙，乙緊急撿起地上鐵棍反擊一棍將甲手腕打折奪刀制止攻擊，甲反過來控告乙傷害罪。", "expected_issues": ["正當防衛"], "expected_statutes": ["刑法第23條"], "expected_precedents": []},
    {"id": "TW-CRIM-69", "subject": "刑法", "fact": "甲蓄意砍殺仇人乙事先喝下整瓶高粱酒壯膽陷於不能辨識狀態，酒後果然持刀砍死乙，審判時甲主張刑法第19條無責任能力。", "expected_issues": ["原因自由行為"], "expected_statutes": ["刑法第19條"], "expected_precedents": []},
    {"id": "TW-CRIM-70", "subject": "刑法", "fact": "殺手甲埋伏暗巷欲殺乙，見一名穿著乙外套身形極似乙的路人丙經過，直接舉槍一發擊中丙心臟致死，事後才知認錯人。", "expected_issues": ["客體錯誤"], "expected_statutes": ["刑法第13條", "刑法第271條"], "expected_precedents": []},
    {"id": "TW-CRIM-71", "subject": "刑法", "fact": "甲乙二人深夜與鄰桌互毆打成一團，甲順手拿酒瓶砸傷丙卻辯稱自己是正當防衛，檢察官主張互毆雙方並無防衛意思。", "expected_issues": ["正當防衛"], "expected_statutes": ["刑法第23條"], "expected_precedents": []},
    {"id": "TW-CRIM-72", "subject": "刑法", "fact": "甲在網路購買高濃度安眠藥想毒殺女友卻被賣家欺騙買到維他命C粉末，甲渾然不知地混入飲品讓女友喝下。", "expected_issues": ["不能未遂"], "expected_statutes": ["刑法第26條"], "expected_precedents": []},
    {"id": "TW-CRIM-73", "subject": "刑法", "fact": "小偷甲闖入乙宅行竊時原本想一併殺害驚醒的屋主乙，剛舉刀劃傷乙手臂突然於心不忍己意放棄，還幫忙打119送醫急救。", "expected_issues": ["不能未遂與中止犯", "中止"], "expected_statutes": ["刑法第27條"], "expected_precedents": []},
    {"id": "TW-CRIM-74", "subject": "刑法", "fact": "詐騙集團車手甲受指使在超商ATM領取被害人遭詐匯入款項交給上游水房，討論甲與詐欺取財及洗錢間共同正犯或幫助犯關係。", "expected_issues": ["共同正犯"], "expected_statutes": ["刑法第28條", "刑法第339條之4"], "expected_precedents": []},
    {"id": "TW-CRIM-75", "subject": "刑法", "fact": "甲未經客戶授權冒用客戶簽名偽造保險要保書並送件賺取業績佣金，法院審理有形偽造文書及行使偽造私文書之競合關係。", "expected_issues": ["偽造私文書"], "expected_statutes": ["刑法第210條", "刑法第216條"], "expected_precedents": []},
    {"id": "TW-CRIM-76", "subject": "刑法", "fact": "甲為報復乙長期欺負，故意每日上門挑釁激怒乙先出手揮拳，再順勢拿出預藏彈簧刀將乙刺成重傷並主張正當防衛。", "expected_issues": ["正當防衛"], "expected_statutes": ["刑法第23條"], "expected_precedents": []},
    {"id": "TW-CRIM-77", "subject": "刑法", "fact": "酒醉男子甲吐氣酒測值超標仍駕駛汽車上國道失控撞毀護欄波及後車致死，檢討不能安全駕駛與原因自由行為免責之適用。", "expected_issues": ["原因自由行為"], "expected_statutes": ["刑法第19條", "刑法第185條之3"], "expected_precedents": []},
    {"id": "TW-CRIM-78", "subject": "刑法", "fact": "甲持槍瞄準屋內甲欲射殺之乙，卻因手抖射偏貫穿乙身旁之玻璃窗砸中路過無辜路人丙，釐清打擊錯誤與客體錯誤效果區別。", "expected_issues": ["客體錯誤"], "expected_statutes": ["刑法第13條"], "expected_precedents": []},
    {"id": "TW-CRIM-79", "subject": "刑法", "fact": "甲受僱擔任倉庫管理員負責門口把風掩護竊盜團伙搬運高價晶片，主張自己全程未接觸貨品不構成加重竊盜共同正犯。", "expected_issues": ["共同正犯"], "expected_statutes": ["刑法第28條", "刑法第30條"], "expected_precedents": []},
    {"id": "TW-CRIM-80", "subject": "刑法", "fact": "甲誤以為乙已死亡而為毀屍滅跡將昏迷之乙推落懸崖導致真正摔死，分析因果歷程錯誤與不能未遂或概括故意。", "expected_issues": ["不能未遂", "客體錯誤"], "expected_statutes": ["刑法第26條", "刑法第271條"], "expected_precedents": []},
    {"id": "TW-CRIM-81", "subject": "刑法", "fact": "會計甲為掩蓋挪用公款缺口，私刻總經理印章並偽簽發銀行轉帳授權書提交行庫使用，檢察官起訴行使偽造私文書與詐欺罪。", "expected_issues": ["偽造私文書"], "expected_statutes": ["刑法第210條", "刑法第216條", "刑法第339條"], "expected_precedents": []},
    {"id": "TW-CRIM-82", "subject": "刑法", "fact": "甲乙計畫搶劫銀樓，臨出發前一天甲臨時後悔告知乙退出不參與並收回原提供之安全帽，乙仍找丙前往犯案，檢討共犯脫離。", "expected_issues": ["共同正犯"], "expected_statutes": ["刑法第28條", "刑法第27條"], "expected_precedents": []},
    {"id": "TW-CRIM-83", "subject": "刑法", "fact": "乙深夜見醉漢甲拿塑膠水瓶追打自己卻以為是匕首誤認陷入現在不法侵害，一拳擊昏甲致重傷，論述誤想防衛之故意阻卻。", "expected_issues": ["正當防衛"], "expected_statutes": ["刑法第23條"], "expected_precedents": []},
    {"id": "TW-CRIM-84", "subject": "刑法", "fact": "甲喝得酩酊大醉後與友口角持酒瓶打破乙頭部，法院審查甲在飲酒當時是否已預見飲酒後極易暴走傷人而構成原因自由行為。", "expected_issues": ["原因自由行為"], "expected_statutes": ["刑法第19條"], "expected_precedents": []},
    {"id": "TW-CRP-85", "subject": "刑事訴訟法", "fact": "檢察官以甲涉犯最輕本刑五年以上重罪且有串證逃亡之虞聲請羈押，甲辯護人請求法院於偵查中羈押審查程序閱覽檢方卷宗及證物。", "expected_issues": ["羈押審查"], "expected_statutes": ["刑事訴訟法第33條之1", "刑事訴訟法第101條"], "expected_precedents": ["釋字第737號解釋"]},
    {"id": "TW-CRP-86", "subject": "刑事訴訟法", "fact": "警員未聲請搜索票也無緊急情形，擅自闖入甲租屋處翻箱倒櫃扣得安非他命一包，辯護人主張違法搜索所得證據無證據能力。", "expected_issues": ["違法搜索"], "expected_statutes": ["刑事訴訟法第131條", "刑事訴訟法第158條之4"], "expected_precedents": []},
    {"id": "TW-CRP-87", "subject": "刑事訴訟法", "fact": "警察在偵訊室漏未告知犯罪嫌疑人甲得保持緘默及選任辯護人之權利即製作警詢筆錄，嗣後在審判庭提出作為有罪自白證據。", "expected_issues": ["違法搜索", "傳聞法則"], "expected_statutes": ["刑事訴訟法第95條", "刑事訴訟法第158條之2", "刑事訴訟法第159條"], "expected_precedents": []},
    {"id": "TW-CRP-88", "subject": "刑事訴訟法", "fact": "配偶懷疑另一半外遇在臥室裝設針孔偷錄音蒐證取得通姦自白錄音檔，私人不法取證所得在刑事或民事法院應否採為證據。", "expected_issues": ["違法搜索"], "expected_statutes": ["刑事訴訟法第158條之4"], "expected_precedents": []},
    {"id": "TW-CRP-89", "subject": "刑事訴訟法", "fact": "目擊證人乙在警詢中曾作不利被告甲的筆錄陳述，但開庭審判時乙已移民國外拒絕返台對質詰問，檢方仍執意提示警詢筆錄。", "expected_issues": ["傳聞法則"], "expected_statutes": ["刑事訴訟法第159條", "刑事訴訟法第159條之2"], "expected_precedents": []},
    {"id": "TW-CRP-90", "subject": "刑事訴訟法", "fact": "員警喬裝網路買家對原本無犯意的大學生甲反覆慫恿說服販售大麻並於交易現場逮捕，甲主張陷害教唆及誘捕偵查應排除證據。", "expected_issues": ["違法搜索"], "expected_statutes": ["刑事訴訟法第158條之4"], "expected_precedents": []},
    {"id": "TW-CRP-91", "subject": "刑事訴訟法", "fact": "被告涉犯多次加重詐欺嫌犯一審遭羈押後延押次數屆滿，法院審理預防性羈押再犯之虞與無罪推定原則衝突之審查界限。", "expected_issues": ["羈押審查"], "expected_statutes": ["刑事訴訟法第101條", "刑事訴訟法第101條之1"], "expected_precedents": []},
    {"id": "TW-CRP-92", "subject": "刑事訴訟法", "fact": "嫌犯甲遭警方刑求逼供後才說出藏匿凶器水溝位置，檢方據該衍生證據起獲凶器主張實體發現應具證據能力，辯方爭執毒樹果實。", "expected_issues": ["違法搜索"], "expected_statutes": ["刑事訴訟法第156條", "刑事訴訟法第158條之4"], "expected_precedents": []},
    {"id": "TW-ADM-93", "subject": "行政法", "fact": "騎士甲深夜騎車經過市府養工處維管的省道因馬路坑洞未鋪設警示燈當場摔車重傷癱瘓，甲向市政府請求國家賠償醫藥及勞動力減損。", "expected_issues": ["國家賠償"], "expected_statutes": ["國家賠償法第3條", "國家賠償法第2條"], "expected_precedents": []},
    {"id": "TW-ADM-94", "subject": "行政法", "fact": "工廠非法排放強酸廢水污染河川同一行為，先後分別遭環保局依水污法裁處罰鍰一百萬元及市長依廢清法開罰，工廠主張罰兩次違憲。", "expected_issues": ["一行為不二罰"], "expected_statutes": ["行政罰法第24條", "行政罰法第26條"], "expected_precedents": ["釋字第503號解釋"]},
    {"id": "TW-ADM-95", "subject": "行政法", "fact": "市政府曾合法授益處分發給甲青創補助一百萬元，三年後發覺承辦人誤審但已超過兩年除斥期間，主管機關仍下令撤銷補助追回款項。", "expected_issues": ["授益行政處分撤銷"], "expected_statutes": ["行政程序法第117條", "行政程序法第121條", "行政程序法第127條"], "expected_precedents": []},
    {"id": "TW-ADM-96", "subject": "行政法", "fact": "勞工局未給予雇主甲任何陳述意見通知，逕行以甲工廠超時加班裁處停工罰鍰處分，甲提起訴願主張程序瑕疵應予撤銷。", "expected_issues": ["授益行政處分撤銷", "行政處分"], "expected_statutes": ["行政程序法第92條", "行政程序法第102條"], "expected_precedents": []},
    {"id": "TW-ADM-97", "subject": "行政法", "fact": "高中生乙僅因在朝會服裝不整遭校方記過兩次處分，不服校方維持原決定提起訴願，探討釋字第784號後對各級學校措施行政救濟權。", "expected_issues": ["行政處分", "特別權力關係"], "expected_statutes": ["行政程序法第92條"], "expected_precedents": ["釋字第784號解釋"]},
    {"id": "TW-ADM-98", "subject": "商事法", "fact": "甲投保高額終身醫療險時在要保書病史勾選無糖尿病，實則隱瞞高血糖確診事實，一年後卻因車禍骨折住院申請理賠，保險公司欲解約拒賠。", "expected_issues": ["保險據實說明義務"], "expected_statutes": ["保險法第64條", "保險法第127條"], "expected_precedents": []},
    {"id": "TW-ADM-99", "subject": "商事法", "fact": "甲簽發一百萬元支票給付乙貨款但乙未交貨，乙隨即將支票背書轉讓給明知交貨未完成仍低價收票的惡意第三人丙，丙持票向甲請求給付。", "expected_issues": ["票據無因性與惡意抗辯"], "expected_statutes": ["票據法第13條", "票據法第14條"], "expected_precedents": []},
    {"id": "TW-LAB-100", "subject": "勞動法", "fact": "工程師甲工作表現偶有延誤，公司完全未安排教育訓練、調整職務或發給懲戒警告，某日突然無故開除甲並拒付資遣費，甲訴請確認僱傭關係。", "expected_issues": ["解僱最後手段性"], "expected_statutes": ["勞動基準法第11條", "勞動基準法第12條"], "expected_precedents": []},
]


def _match_issue(expected: str, predicted_items: List[Dict[str, Any]]) -> bool:
    exp_low = expected.strip().lower()
    for it in predicted_items:
        blob = f"{it.get('title', '')} {it.get('concept', '')} {it.get('summary', '')}".lower()
        if exp_low in blob:
            return True
    return False


def _normalize_statute_tuple(s: str) -> Tuple[str, str, str]:
    txt = str(s or "").replace(" ", "").replace("中華民國憲法", "憲法").replace("中華民國刑法", "刑法")
    txt = txt.replace("之", "-")
    m = re.match(r"^([\u4e00-\u9fff]+?(?:法|條例|規則|憲法))第?(\d+(?:-\d+)?)條?(?:第?([0-9一二三四五六]+項))?(前段|後段|但書|本文)?", txt)
    if not m:
        return (txt, "", "")
    return (m.group(1), m.group(2), f"{m.group(3) or ''}{m.group(4) or ''}")


def _match_statute(expected: str, predicted_statutes: List[str]) -> bool:
    e_law, e_art, e_sub = _normalize_statute_tuple(expected)
    if not e_art:
        exp_norm = str(expected or "").replace(" ", "")
        return any(exp_norm == str(ps or "").replace(" ", "") for ps in predicted_statutes)
    for ps in predicted_statutes:
        p_law, p_art, p_sub = _normalize_statute_tuple(ps)
        if p_law != e_law or p_art != e_art:
            continue
        # 若期望值指定項/段/但書，預測值不得只用粗粒度條號免費命中
        if e_sub:
            if p_sub == e_sub:
                return True
        else:
            return True
    return False


def _bm25_char_grams(text: str) -> List[str]:
    cleaned = re.sub(r"[\s，。、；：！？「」『』（）()【】\[\]\-_/]+", "", str(text or "").lower())
    return [cleaned[i : i + 2] for i in range(max(0, len(cleaned) - 1))]


def _build_bm25_index(docs: List[Dict[str, Any]]) -> Dict[str, Any]:
    N = max(1, len(docs))
    tfs = [Counter(_bm25_char_grams(f"{d.get('title','')} {d.get('concept','')} {d.get('summary','')}")) for d in docs]
    df: Counter = Counter()
    for c in tfs:
        for g in c.keys():
            df[g] += 1
    avgdl = sum(sum(c.values()) for c in tfs) / N
    idf = {g: math.log((N - cnt + 0.5) / (cnt + 0.5) + 1.0) for g, cnt in df.items()}
    return {"tfs": tfs, "idf": idf, "avgdl": max(1.0, avgdl)}


def _bm25_baseline(fact: str, docs: List[Dict[str, Any]], bm25_idx: Dict[str, Any], top_k: int = 10) -> Dict[str, Any]:
    """標準 BM25（字元 2-gram）對照組：無白話正規化字典、無向量融合、無知識圖譜擴展。"""
    t0 = time.perf_counter()
    q_cnt = Counter(_bm25_char_grams(fact))
    tfs, idf, avgdl = bm25_idx["tfs"], bm25_idx["idf"], bm25_idx["avgdl"]
    k1, b = 1.5, 0.75
    scored = []
    for i, c in enumerate(tfs):
        dl = sum(c.values()) or 1
        sc = 0.0
        for g, qf in q_cnt.items():
            tf = c.get(g, 0)
            if tf > 0:
                sc += idf.get(g, 0.0) * ((tf * (k1 + 1.0)) / (tf + k1 * (1.0 - b + b * dl / avgdl))) * min(qf, 3)
        if sc > 0:
            scored.append((sc, docs[i]))
    scored.sort(key=lambda x: -x[0])
    picked = [d for _, d in scored[:top_k]]
    stats: List[str] = []
    for d in picked:
        stats.extend(d.get("statutes", []))
    return {
        "issues": picked,
        "statutes": list(dict.fromkeys(stats)),
        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _naive_keyword_baseline(fact: str, docs: List[Dict[str, Any]], top_k: int = 10) -> Dict[str, Any]:
    """保留舊函式簽章以相容既有測試。"""
    t0 = time.perf_counter()
    scored = [(1.0, d) for d in docs if d["concept"] in fact]
    picked = [d for _, d in scored[:top_k]]
    stats: List[str] = []
    for d in picked:
        stats.extend(d.get("statutes", []))
    return {"issues": picked, "statutes": list(dict.fromkeys(stats)), "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2)}


_VALID_STATUTE_CACHE_BENCH: Dict[str, bool] = {}


def _is_statute_strictly_grounded(s: str) -> bool:
    """嚴格驗證法條是否存在於智慧六法資料庫，完全移除 `"法" in s` 無條件放行分支。"""
    key = str(s or "").strip()
    if not key:
        return False
    cached = _VALID_STATUTE_CACHE_BENCH.get(key)
    if cached is not None:
        return cached
    ok = False
    m_st = re.match(r"^([\u4e00-\u9fff]+?(?:法|條例|規則|憲法))\s*第\s*([0-9]+(?:[-之][0-9]+)?)\s*條", key)
    if m_st:
        law_n = m_st.group(1)
        art_n = m_st.group(2).replace("之", "-")
        try:
            from six_codes_engine import get_article_content
            art_txt = get_article_content(law_n, art_n)
            if not art_txt and law_n == "憲法":
                art_txt = get_article_content("中華民國憲法", art_n)
            elif not art_txt and law_n == "刑法":
                art_txt = get_article_content("中華民國刑法", art_n)
            ok = bool(art_txt and len(str(art_txt).strip()) > 3)
        except Exception:
            ok = False
    _VALID_STATUTE_CACHE_BENCH[key] = ok
    return ok


def _compute_mrr_ndcg5(exp_issues: List[str], preds_k: List[Dict[str, Any]]) -> Tuple[float, float]:
    first_rank = 0
    dcg = 0.0
    matched_gold: set = set()
    for idx, it in enumerate(preds_k, 1):
        blob = f"{it.get('title', '')} {it.get('concept', '')} {it.get('summary', '')}".lower()
        hit_new = False
        hit_any = False
        for e in exp_issues:
            el = e.strip().lower()
            if el and el in blob:
                hit_any = True
                if el not in matched_gold:
                    matched_gold.add(el)
                    hit_new = True
        if hit_any and first_rank == 0:
            first_rank = idx
        if idx <= 5 and hit_new:
            dcg += 1.0 / math.log2(idx + 1)
    mrr = (1.0 / first_rank) if first_rank > 0 else 0.0
    ideal_cnt = min(5, max(1, len(exp_issues)))
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, ideal_cnt + 1))
    ndcg5 = min(1.0, dcg / idcg) if idcg > 0 else 0.0
    return mrr, ndcg5


def run_benchmark(top_k: int = 10, *, include_blind: bool = True, include_composite: bool = True) -> Dict[str, Any]:
    from fact_issue_engine import get_fact_issue_engine

    engine = get_fact_issue_engine()
    engine.ensure_index()
    bm25_idx = _build_bm25_index(engine.docs)

    def _eval_mode(mode_name: str, cases: List[Dict[str, Any]], runner_kind: str) -> Dict[str, Any]:
        issue_recalls_5: List[float] = []
        issue_recalls_k: List[float] = []
        statute_recalls: List[float] = []
        mrrs: List[float] = []
        ndcg5s: List[float] = []
        latencies: List[float] = []
        grounded_hits = 0
        grounded_total = 0
        per_case: List[Dict[str, Any]] = []

        for case in cases:
            if runner_kind == "hybrid":
                res = engine.analyze_case(case["fact"], top_k=top_k)
            elif runner_kind == "bm25":
                res = _bm25_baseline(case["fact"], engine.docs, bm25_idx, top_k=top_k)
            else:
                res = _naive_keyword_baseline(case["fact"], engine.docs, top_k=top_k)

            latencies.append(res["latency_ms"])
            preds_5 = res["issues"][:5]
            preds_k = res["issues"][:top_k]

            exp_iss = case["expected_issues"]
            hit_5 = sum(1 for e in exp_iss if _match_issue(e, preds_5))
            hit_k = sum(1 for e in exp_iss if _match_issue(e, preds_k))
            r5 = hit_5 / max(1, len(exp_iss))
            rk = hit_k / max(1, len(exp_iss))
            issue_recalls_5.append(r5)
            issue_recalls_k.append(rk)
            mrr_v, ndcg_v = _compute_mrr_ndcg5(exp_iss, preds_k)
            mrrs.append(mrr_v)
            ndcg5s.append(ndcg_v)

            exp_st = case["expected_statutes"]
            st_hit = sum(1 for s in exp_st if _match_statute(s, res["statutes"]))
            sr = st_hit / max(1, len(exp_st))
            statute_recalls.append(sr)

            for s in res["statutes"]:
                grounded_total += 1
                if _is_statute_strictly_grounded(s):
                    grounded_hits += 1

            per_case.append({
                "id": case["id"],
                "subject": case["subject"],
                "issue_recall_at_5": round(r5, 3),
                "issue_recall_at_k": round(rk, 3),
                "statute_recall": round(sr, 3),
                "mrr": round(mrr_v, 3),
                "ndcg5": round(ndcg_v, 3),
                "latency_ms": res["latency_ms"],
                "top3_titles": [x["title"] for x in preds_5[:3]],
            })

        lat_sorted = sorted(latencies)
        p95_idx = min(len(lat_sorted) - 1, int(len(lat_sorted) * 0.95))
        return {
            "mode": mode_name,
            "cases_count": len(cases),
            "issue_recall_at_5": round(statistics.mean(issue_recalls_5) * 100.0, 2),
            "issue_recall_at_k": round(statistics.mean(issue_recalls_k) * 100.0, 2),
            "statute_recall": round(statistics.mean(statute_recalls) * 100.0, 2),
            "mrr": round(statistics.mean(mrrs), 4),
            "ndcg_at_5": round(statistics.mean(ndcg5s), 4),
            "citation_groundedness": round((grounded_hits / max(1, grounded_total)) * 100.0, 2),
            "grounded_hits": grounded_hits,
            "grounded_total": grounded_total,
            "p50_latency_ms": round(statistics.median(latencies), 2),
            "p95_latency_ms": round(lat_sorted[p95_idx], 2),
            "per_case": per_case,
        }

    engine.analyze_case(GOLD_BAR_CASES[0]["fact"], top_k=top_k)
    baseline = _eval_mode("Standard BM25 Baseline (char 2-gram)", GOLD_BAR_CASES, "bm25")
    hybrid = _eval_mode("4-Layer Hybrid + legal_kg Engine", GOLD_BAR_CASES, "hybrid")

    blind_out: Dict[str, Any] = {}
    if include_blind:
        blind_bm25 = _eval_mode("BM25 Baseline (Blind Plain-Language)", BLIND_PLAIN_CASES, "bm25")
        blind_hyb = _eval_mode("4-Layer Hybrid (Blind Plain-Language)", BLIND_PLAIN_CASES, "hybrid")
        blind_out = {
            "cases_count": len(BLIND_PLAIN_CASES),
            "baseline": blind_bm25,
            "hybrid": blind_hyb,
            "delta_issue_recall_at_k": round(blind_hyb["issue_recall_at_k"] - blind_bm25["issue_recall_at_k"], 2),
            "delta_mrr": round(blind_hyb["mrr"] - blind_bm25["mrr"], 4),
            "delta_ndcg_at_5": round(blind_hyb["ndcg_at_5"] - blind_bm25["ndcg_at_5"], 4),
        }

    composite_out: Dict[str, Any] = {}
    if include_composite:
        c_bm_rec, c_hy_rec, c_hy_mrr, c_hy_lat = [], [], [], []
        c_g_ok, c_g_tot = 0, 0
        for cc in COMPOSITE_BLIND_CASES:
            res_cb = _bm25_baseline(cc["fact"], engine.docs, bm25_idx, top_k=top_k)
            res_ch = engine.analyze_case(cc["fact"], top_k=top_k)
            exp_i = cc["expected_issues"]
            c_bm_rec.append(sum(1 for e in exp_i if _match_issue(e, res_cb["issues"])) / max(1, len(exp_i)))
            c_hy_rec.append(sum(1 for e in exp_i if _match_issue(e, res_ch["issues"])) / max(1, len(exp_i)))
            mv, _ = _compute_mrr_ndcg5(exp_i, res_ch["issues"])
            c_hy_mrr.append(mv)
            c_hy_lat.append(res_ch["latency_ms"])
            for st in res_ch["statutes"]:
                c_g_tot += 1
                if _is_statute_strictly_grounded(st):
                    c_g_ok += 1
        c_ls = sorted(c_hy_lat)
        composite_out = {
            "cases_count": len(COMPOSITE_BLIND_CASES),
            "bm25_recall_at_k": round(statistics.mean(c_bm_rec) * 100.0, 2),
            "hybrid_recall_at_k": round(statistics.mean(c_hy_rec) * 100.0, 2),
            "delta_recall_at_k": round((statistics.mean(c_hy_rec) - statistics.mean(c_bm_rec)) * 100.0, 2),
            "hybrid_mrr": round(statistics.mean(c_hy_mrr), 4),
            "citation_groundedness": round((c_g_ok / max(1, c_g_tot)) * 100.0, 2),
            "p50_latency_ms": round(statistics.median(c_hy_lat), 2),
            "p95_latency_ms": round(c_ls[min(len(c_ls) - 1, int(len(c_ls) * 0.95))], 2),
        }

    native_llm: Dict[str, Any] = {"mode": "Native LLM (Gemini 2.5 Flash)", "status": "skipped_no_api_key"}
    try:
        from config import get_gemini_api_key
        if get_gemini_api_key():
            native_llm = {"mode": "Native LLM (Gemini 2.5 Flash)", "status": "available_on_demand"}
    except Exception as _exc:
        native_llm = {"mode": "Native LLM", "status": f"unavailable: {_exc}"}

    return {
        "benchmark": "TW-BarIssueBench v4.0 (100 Gold + 32 Single Blind + 40 Composite Blind)",
        "top_k": top_k,
        "cases_count": len(GOLD_BAR_CASES),
        "baseline": baseline,
        "native_llm": native_llm,
        "hybrid": hybrid,
        "blind_test": blind_out,
        "composite_blind": composite_out,
        "delta_issue_recall_at_k": round(hybrid["issue_recall_at_k"] - baseline["issue_recall_at_k"], 2),
        "delta_statute_recall": round(hybrid["statute_recall"] - baseline["statute_recall"], 2),
    }


def write_benchmark_report(res: Dict[str, Any], out_path: Optional[Path] = None) -> Path:
    """輸出真實實測之 `BENCHMARK_REPORT.md`（含標準 BM25 對照、嚴格六法 Groundedness 與純白話 Blind Test）。"""
    b = res["baseline"]
    h = res["hybrid"]
    lines = [
        "# TW-BarIssueBench 實證評測報告 (`BENCHMARK_REPORT.md`)",
        "",
        f"- 評測基準：`{res['benchmark']}`（實測 **{res['cases_count']} 題黃金集** + **{res.get('blind_test', {}).get('cases_count', 0)} 題純白話盲測集**）",
        f"- 評估參數：`Top-K = {res['top_k']}`｜Groundedness：**嚴格命中 `six_codes_engine.get_article_content()`（已移除 `\"法\" in s` 放行）**",
        "",
        "## 1. 黃金案例集（100 題）核心指標對比",
        "",
        "| 模式 | Issue Recall@5 | Issue Recall@10 | Statute Recall | MRR | NDCG@5 | Strict Groundedness | P50 / P95 (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
        f"| {b['mode']} | {b['issue_recall_at_5']}% | {b['issue_recall_at_k']}% | {b['statute_recall']}% | {b['mrr']} | {b['ndcg_at_5']} | {b['citation_groundedness']}% | {b['p50_latency_ms']} / {b['p95_latency_ms']} |",
        f"| **{h['mode']}** | **{h['issue_recall_at_5']}%** | **{h['issue_recall_at_k']}%** | **{h['statute_recall']}%** | **{h['mrr']}** | **{h['ndcg_at_5']}** | **{h['citation_groundedness']}%** | **{h['p50_latency_ms']} / {h['p95_latency_ms']}** |",
        "",
        f"- **Issue Recall@10 淨提升**：`{res['delta_issue_recall_at_k']:+.2f}%`｜**Statute Recall 淨提升**：`{res['delta_statute_recall']:+.2f}%`",
        "",
    ]
    bt = res.get("blind_test") or {}
    if bt:
        bb, bh = bt["baseline"], bt["hybrid"]
        lines.extend([
            "## 2. 純白話盲測子集（32 題，零爭點名／零條號）",
            "",
            "| 模式 | Issue Recall@5 | Issue Recall@10 | Statute Recall | MRR | NDCG@5 | Strict Groundedness | P50 / P95 (ms) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
            f"| {bb['mode']} | {bb['issue_recall_at_5']}% | {bb['issue_recall_at_k']}% | {bb['statute_recall']}% | {bb['mrr']} | {bb['ndcg_at_5']} | {bb['citation_groundedness']}% | {bb['p50_latency_ms']} / {bb['p95_latency_ms']} |",
            f"| **{bh['mode']}** | **{bh['issue_recall_at_5']}%** | **{bh['issue_recall_at_k']}%** | **{bh['statute_recall']}%** | **{bh['mrr']}** | **{bh['ndcg_at_5']}** | **{bh['citation_groundedness']}%** | **{bh['p50_latency_ms']} / {bh['p95_latency_ms']}** |",
            "",
            f"- **Blind Recall@10 淨提升**：`{bt['delta_issue_recall_at_k']:+.2f}%`｜**MRR**：`{bt['delta_mrr']:+.4f}`｜**NDCG@5**：`{bt['delta_ndcg_at_5']:+.4f}`",
            "",
        ])
    cb = res.get("composite_blind") or {}
    if cb:
        lines.extend([
            f"## 3. 多爭點複合盲測子集（{cb['cases_count']} 題，零爭點名／零條號／跨 2–3 爭點）",
            "",
            "| 指標 | BM25 Baseline | 4-Layer Sub-Clause Hybrid | 淨提升 |",
            "|---|---:|---:|---:|",
            f"| Composite Recall@10 | {cb['bm25_recall_at_k']}% | **{cb['hybrid_recall_at_k']}%** | **{cb['delta_recall_at_k']:+.2f}%** |",
            f"| MRR / Strict Groundedness | — | **{cb['hybrid_mrr']} / {cb['citation_groundedness']}%** | — |",
            f"| P50 / P95 延遲 (ms) | — | **{cb['p50_latency_ms']} / {cb['p95_latency_ms']}** | — |",
            "",
        ])
    target = out_path or (Path(__file__).resolve().parent.parent / "BENCHMARK_REPORT.md")
    target.write_text("\n".join(lines), encoding="utf-8")
    return target


if __name__ == "__main__":
    import sys
    _code_dir = str(Path(__file__).resolve().parent.parent)
    if _code_dir not in sys.path:
        sys.path.insert(0, _code_dir)
    report = run_benchmark(top_k=10)
    out = write_benchmark_report(report)
    b, h = report["baseline"], report["hybrid"]
    print(f"=== {report['benchmark']} ({h['cases_count']} Gold Bar Exam Cases) ===")
    print(f"{'Metric':<28} {'Naive Baseline':>16} {'P37 Hybrid Engine':>20} {'Delta':>10}")
    print("-" * 78)
    print(f"{'Issue Recall@5 (%)':<28} {b['issue_recall_at_5']:>15.2f}% {h['issue_recall_at_5']:>19.2f}% {h['issue_recall_at_5']-b['issue_recall_at_5']:>+9.2f}%")
    print(f"{'Issue Recall@10 (%)':<28} {b['issue_recall_at_k']:>15.2f}% {h['issue_recall_at_k']:>19.2f}% {report['delta_issue_recall_at_k']:>+9.2f}%")
    print(f"{'Statute Recall (%)':<28} {b['statute_recall']:>15.2f}% {h['statute_recall']:>19.2f}% {report['delta_statute_recall']:>+9.2f}%")
    print(f"{'Citation Groundedness (%)':<28} {b['citation_groundedness']:>15.2f}% {h['citation_groundedness']:>19.2f}%")
    print(f"{'P50 / P95 Latency (ms)':<28} {b['p50_latency_ms']:>6.2f}/{b['p95_latency_ms']:<8.2f} {h['p50_latency_ms']:>9.2f}/{h['p95_latency_ms']:<9.2f}")
    print("WROTE:", out)
