"""
專屬法學全能智慧問答與特化檢索引擎 (Dedicated Legal Search & Q&A Engine)
支援專為司律考試與實務法學打造之自然語言單一萬能檢索：
1. 🌟 全方位通用諮詢 (跨領域民刑、行政、商事法綜合法理剖析)
2. 📜 條文歸屬速查 ("這情況適用哪一條？"、法規條號定位、構成要件拆解、相鄰易混淆法條辨析)
3. ⚖️ 法學爭點深析 (司法實務通說 vs 學說爭鳴、大法庭裁定、憲法法庭判決、IRAC 破題模板)
4. 🧮 法律金錢與損害賠償精算 (車輛定率遞減法/直線法折舊、勞退新制資遣費、夫妻剩餘財產、遺產特留分、法定遲延利息)
5. 💬 生活與實務法律諮詢 (六大維度評析、存證信函生成、調解要旨生成、時效警示)
"""

import os
import sys
import json
import re
import logging
from typing import Dict, Any, List, Optional, Tuple

from config import DEFAULT_GEMINI_MODEL
from llm_client import generate_content, LlmCallError

logger = logging.getLogger(__name__)

# 檢索意圖模式
QUERY_TYPES = [
    "🌟 智慧綜合判斷 (全自動意圖辨識)",
    "📜 條文歸屬速查 (這是哪一條・構成要件・相鄰法條辨析)",
    "⚖️ 法學爭點深析 (實務通說 vs 學說爭鳴・大法庭裁定・作答架構)",
    "🧮 法律金錢與例題精算 (損害賠償・零件折舊・資遣費・遺產特留分)",
    "💬 生活與實務法律諮詢 (六大維度・證據清單・救濟行動指南)"
]

# 常用法律領域分類
LEGAL_CONSULTATION_DOMAINS = [
    "🌟 自動偵測 (全領域綜合剖析)",
    "🏠 不動產與房屋租賃 (租屋修繕、押金沒收、提前終止、買賣瑕疵)",
    "🚗 交通事故與侵權理賠 (車禍初判表、過失傷害、修車折舊、精神慰撫金)",
    "💼 勞資爭議與勞動權益 (違法解僱、資遣費、加班費、職災補償、離職交接)",
    "💰 金錢借貸與債權保障 (借據本票、本票裁定、支付命令、強制執行、消滅時效)",
    "🛍️ 消費爭議與網路購物 (消保法7天猶豫期、定型化契約無效、商品瑕疵退換貨)",
    "🛡️ 刑法告訴與名譽保障 (妨害名譽、公然侮辱、誹謗、詐欺受害、警示帳戶申訴)",
    "👨‍👩‍👧 婚姻家事與遺產繼承 (裁判離婚、子女親權監護、扶養費、遺產分配特留分)",
    "🏢 公寓大廈與鄰里糾紛 (樓上漏水容忍修繕、噪音擾鄰、管委會規約爭議)",
    "📜 商業契約與智慧財產 (合約審閱修訂、商標著作侵權、營業秘密、競業禁止)"
]

USER_STANDPOINTS = [
    "⚖️ 客觀中立立場 (全面衡平評估法理與雙方勝算)",
    "🛡️ 權利受損方 / 被告 / 弱勢方 (防禦抵抗、自保抗辯與免責主張)",
    "⚔️ 權利主張方 / 原告 / 求償方 (積極求償、權利行使與法律進攻)"
]

OUTPUT_MODES = [
    "📑 完整專業法律諮詢意見書 (定性・條文・權利・證據・流程・時效)",
    "⚡ 核心重點精簡快答 (白話摘要・能要什麼・第一步該做什麼)"
]

# ----------------- 確定性純 Python 法律金錢精算函數 -----------------

def calculate_vehicle_depreciation(
    part_cost: float,
    labor_cost: float,
    age_years: int,
    age_months: int,
    vehicle_type: str = "自用小客車 (耐用年數5年，年折舊率 0.369)",
    method: str = "定率遞減法 (每年折舊率計算，殘值底線 10%)",
    comparative_negligence_pct: float = 0.0
) -> Dict[str, Any]:
    """
    依行政院固定資產耐用年數表與最高法院 77 年度第九次民事庭會議決議精算車損折舊。
    零件折舊，工資不予折舊。殘值保底 10%。
    """
    # 防護負數與極端車齡 DoS
    part_cost = max(0.0, float(part_cost))
    labor_cost = max(0.0, float(labor_cost))
    age_years = max(0, min(int(age_years), 50))
    age_months = max(0, min(int(age_months), 11))

    # 決定耐用年數與定率遞減率（機車優先於泛稱營業，避免營業用機車誤套 4 年）
    if "機車" in vehicle_type:
        useful_years = 3
        rate = 0.536
    elif "營業" in vehicle_type or "計程車" in vehicle_type:
        useful_years = 4
        rate = 0.438
    elif "貨車" in vehicle_type:
        useful_years = 4
        rate = 0.438
    else:  # 自用小客車
        useful_years = 5
        rate = 0.369

    min_residual_limit = round(part_cost * 0.1, 2)
    steps = []
    current_value = part_cost

    if "定率" in method or "遞減" in method:
        # 定率遞減法
        for y in range(1, age_years + 1):
            dep = round(current_value * rate, 2)
            current_value = round(current_value - dep, 2)
            steps.append(f"第 {y} 年折舊：折舊額 NT${dep:,.2f}，未折舊餘額 NT${current_value:,.2f}")

        if age_months > 0:
            month_dep = round(current_value * rate * (age_months / 12.0), 2)
            current_value = round(current_value - month_dep, 2)
            steps.append(f"未滿 1 年之 {age_months} 個月折舊：折舊額 NT${month_dep:,.2f}，未折舊餘額 NT${current_value:,.2f}")

        # 殘值底線保護 (依營利事業所得稅查核準則第 95 條及行政院固定資產折舊率表，定率遞減法最後年度未折減餘額不低於成本 10%)
        if current_value < min_residual_limit:
            steps.append(f"⚠️ 經計算零件餘額 NT${current_value:,.2f} 低於法定殘值底線（取得原價 10% 即 NT${min_residual_limit:,.2f}），依法以法定殘值 NT${min_residual_limit:,.2f} 計入！")
            final_part_value = min_residual_limit
        else:
            final_part_value = current_value
    else:
        # 平均法 (直線法)
        total_months = age_years * 12 + age_months
        useful_months = useful_years * 12
        residual = round(part_cost / (useful_years + 1), 2)
        yearly_dep = round((part_cost - residual) / useful_years, 2)
        monthly_dep = round(yearly_dep / 12.0, 2)

        steps.append(f"法定預留殘值（取得原價 / (耐用年數 + 1)）：NT${residual:,.2f}")
        steps.append(f"每年折舊額：NT${yearly_dep:,.2f}，每月折舊額：NT${monthly_dep:,.2f}")

        if total_months >= useful_months:
            steps.append(f"行車年資 {age_years} 年 {age_months} 月已超過耐用年限 {useful_years} 年，零件僅以法定殘值 NT${residual:,.2f} 計入。")
            final_part_value = residual
        else:
            accum_dep = round(monthly_dep * total_months, 2)
            final_part_value = round(part_cost - accum_dep, 2)
            steps.append(f"累積 {total_months} 個月折舊額：NT${accum_dep:,.2f}，折舊後零件價值：NT${final_part_value:,.2f}")

    part_depreciation_total = round(part_cost - final_part_value, 2)
    total_claim_before_negligence = round(final_part_value + labor_cost, 2)
    
    negligence_factor = max(0.0, min(100.0, comparative_negligence_pct))
    final_award = round(total_claim_before_negligence * (1.0 - (negligence_factor / 100.0)), 2)

    return {
        "part_original": part_cost,
        "part_depreciation_total": part_depreciation_total,
        "part_final_value": final_part_value,
        "labor_cost": labor_cost,
        "subtotal_before_negligence": total_claim_before_negligence,
        "comparative_negligence_pct": negligence_factor,
        "final_award": final_award,
        "steps": steps,
        "legal_basis": "民法第196條（物被毀損之損害賠償）、民法第213條至第215條、最高法院77年度第九次民事庭會議決議、營利事業所得稅查核準則第95條及行政院固定資產折舊率表（固定資產耐用年數表）。"
    }

def calculate_severance_pay(
    monthly_wage: float,
    years: int,
    months: int,
    days: int,
    has_advance_notice: bool = False
) -> Dict[str, Any]:
    """
    依勞工退休金條例第 12 條（勞退新制）及勞基法第 16 條預告期間工資精算資遣費。
    """
    tenure_years = years + (months / 12.0) + (days / 365.0)
    # 勞退新制：每滿 1 年發給 0.5 個月平均工資，未滿 1 年以比例計，最高以 6 個月為限
    base_factor = round(tenure_years * 0.5, 4)
    capped_factor = min(base_factor, 6.0)
    severance_amount = round(capped_factor * monthly_wage, 2)

    # 預告期間工資（勞動基準法第 16 條）：避免先四捨五入日薪再乘 30 造成 0.1 元短少，並精確判定滿 3 個月
    daily_wage = round(monthly_wage / 30.0, 2)
    total_months_approx = years * 12.0 + months + (days / 30.0)
    notice_days = 0
    if not has_advance_notice:
        if total_months_approx < 3.0:
            notice_days = 0
        elif tenure_years < 1.0:
            notice_days = 10
        elif tenure_years < 3.0:
            notice_days = 20
        else:
            notice_days = 30
    notice_pay = round((monthly_wage * notice_days) / 30.0, 2)
    total_due = round(severance_amount + notice_pay, 2)

    return {
        "monthly_wage": monthly_wage,
        "tenure_str": f"{years} 年 {months} 個月 {days} 天 (約 {tenure_years:.2f} 年)",
        "base_factor": base_factor,
        "capped_factor": capped_factor,
        "severance_amount": severance_amount,
        "notice_days": notice_days,
        "notice_pay": notice_pay,
        "total_due": total_due,
        "legal_basis": "勞工退休金條例第12條（新制資遣費）、勞動基準法第16條（預告期間工資）、勞動基準法第17條。"
    }

def calculate_marital_property_division(
    husband_assets: float,
    husband_debts: float,
    husband_exempt: float,
    wife_assets: float,
    wife_debts: float,
    wife_exempt: float
) -> Dict[str, Any]:
    """
    民法第 1030 條之 1 夫妻法定財產制剩餘財產差額分配精算。
    婚後財產扣除婚後負債及無償取得財產（繼承、無償贈與、慰撫金）。
    """
    h_net = max(0.0, round(husband_assets - husband_debts - husband_exempt, 2))
    w_net = max(0.0, round(wife_assets - wife_debts - wife_exempt, 2))
    diff = round(abs(h_net - w_net), 2)
    transfer_amount = round(diff / 2.0, 2)

    if h_net > w_net:
        giver = "夫 (先生)"
        receiver = "妻 (太太)"
    elif w_net > h_net:
        giver = "妻 (太太)"
        receiver = "夫 (先生)"
    else:
        giver = "雙方相等"
        receiver = "無須給付"
        transfer_amount = 0.0

    return {
        "husband_net": h_net,
        "wife_net": w_net,
        "difference": diff,
        "transfer_amount": transfer_amount,
        "giver": giver,
        "receiver": receiver,
        "legal_basis": "民法第1030條之1（剩餘財產分配請求權）、民法第1017條。"
    }

def calculate_inheritance_shares(
    estate_total: float,
    has_spouse: bool,
    order: int,  # 1: 直系卑親屬(子女), 2: 父母, 3: 兄弟姊妹, 4: 祖父母, 0: 無其他順序
    heir_count: int,
    apply_2026_amendment: bool = False,
) -> Dict[str, Any]:
    """
    民法第 1144 條法定應繼分與第 1223 條特留分精算。
    """
    if estate_total < 0:
        estate_total = 0.0
    if order not in (0, 1, 2, 3, 4):
        raise ValueError(f"非法繼承順位 order={order}，僅允許 0（無血親繼承人）或 1~4。")
    if heir_count <= 0:
        order = 0
        heir_count = 0

    heirs_summary = []

    if has_spouse:
        if order == 1:
            # 與子女均分
            total_heads = heir_count + 1
            sp_fraction = 1.0 / total_heads
            sp_amount = round(estate_total * sp_fraction, 2)
            sp_reserved = round(sp_amount * 0.5, 2)
            heirs_summary.append({
                "role": "配偶",
                "fraction": f"1/{total_heads}",
                "amount": sp_amount,
                "reserved": sp_reserved,
                "note": "與第一順序均分，特留分為應繼分之 1/2"
            })
            child_fraction = 1.0 / total_heads
            child_amount = round(estate_total * child_fraction, 2)
            child_reserved = round(child_amount * 0.5, 2)
            for i in range(1, heir_count + 1):
                heirs_summary.append({
                    "role": f"子女 #{i}",
                    "fraction": f"1/{total_heads}",
                    "amount": child_amount,
                    "reserved": child_reserved,
                    "note": "第一順序繼承人，特留分為應繼分之 1/2"
                })
        elif order == 2:
            # 配偶 1/2，父母 1/2
            sp_amount = round(estate_total * 0.5, 2)
            sp_reserved = round(sp_amount * 0.5, 2)
            heirs_summary.append({
                "role": "配偶",
                "fraction": "1/2",
                "amount": sp_amount,
                "reserved": sp_reserved,
                "note": "與第二順序同為繼承，配偶應繼分 1/2"
            })
            p_total = estate_total * 0.5
            p_each_amount = round(p_total / heir_count, 2)
            p_each_reserved = round(p_each_amount * 0.5, 2)
            for i in range(1, heir_count + 1):
                heirs_summary.append({
                    "role": f"父母 #{i}",
                    "fraction": f"1/{2 * heir_count}",
                    "amount": p_each_amount,
                    "reserved": p_each_reserved,
                    "note": "第二順序繼承人，特留分為應繼分之 1/2"
                })
        elif order == 3:
            # 配偶 1/2，兄弟姊妹 1/2
            sp_amount = round(estate_total * 0.5, 2)
            sp_reserved = round(sp_amount * 0.5, 2)
            heirs_summary.append({
                "role": "配偶",
                "fraction": "1/2",
                "amount": sp_amount,
                "reserved": sp_reserved,
                "note": "與第三順序同為繼承，配偶應繼分 1/2"
            })
            sib_total = estate_total * 0.5
            sib_each_amount = round(sib_total / heir_count, 2)
            sib_each_reserved = 0.0 if apply_2026_amendment else round(sib_each_amount * (1.0 / 3.0), 2)
            sib_note = (
                "第三順序繼承人，依 115 年 8 月 17 日修正（116 年 2 月 17 日施行）刪除兄弟姊妹特留分，特留分為 0"
                if apply_2026_amendment
                else "第三順序繼承人，現行舊法特留分為應繼分之 1/3（註：115/08/17 修正、116/02/17 施行後刪除）"
            )
            for i in range(1, heir_count + 1):
                heirs_summary.append({
                    "role": f"兄弟姊妹 #{i}",
                    "fraction": f"1/{2 * heir_count}",
                    "amount": sib_each_amount,
                    "reserved": sib_each_reserved,
                    "note": sib_note
                })
        elif order == 4:
            # 配偶 2/3，祖父母 1/3
            sp_amount = round(estate_total * (2.0 / 3.0), 2)
            sp_reserved = round(sp_amount * 0.5, 2)
            heirs_summary.append({
                "role": "配偶",
                "fraction": "2/3",
                "amount": sp_amount,
                "reserved": sp_reserved,
                "note": "與第四順序同為繼承，配偶應繼分 2/3"
            })
            gp_total = estate_total * (1.0 / 3.0)
            gp_each_amount = round(gp_total / heir_count, 2)
            gp_each_reserved = round(gp_each_amount * (1.0 / 3.0), 2)
            for i in range(1, heir_count + 1):
                heirs_summary.append({
                    "role": f"祖父母 #{i}",
                    "fraction": f"1/{3 * heir_count}",
                    "amount": gp_each_amount,
                    "reserved": gp_each_reserved,
                    "note": "第四順序繼承人，特留分為應繼分之 1/3"
                })
        else:
            # 僅配偶一人單獨繼承
            sp_amount = round(estate_total, 2)
            sp_reserved = round(sp_amount * 0.5, 2)
            heirs_summary.append({
                "role": "配偶 (單獨繼承)",
                "fraction": "全部 (1/1)",
                "amount": sp_amount,
                "reserved": sp_reserved,
                "note": "無第一至四順序血親繼承人，由配偶全部繼承"
            })
    else:
        # 無配偶，由血親繼承人均分；若無第一至第四順位繼承人則依民法第 1185 條歸屬國庫
        if order == 0 or heir_count <= 0:
            heirs_summary.append({
                "role": "國庫（無繼承人）",
                "fraction": "全部 (1/1)",
                "amount": round(estate_total, 2),
                "reserved": 0.0,
                "note": "無配偶且無第一至第四順位血親繼承人，依民法第 1185 條歸屬國庫",
            })
        else:
            fraction_each = 1.0 / heir_count
            amount_each = round(estate_total * fraction_each, 2)
            reserved_ratio = 0.0 if (order == 3 and apply_2026_amendment) else (0.5 if order in (1, 2) else (1.0 / 3.0))
            reserved_each = round(amount_each * reserved_ratio, 2)
            order_names = {1: "子女 (直系血親卑親屬)", 2: "父母", 3: "兄弟姊妹", 4: "祖父母"}
            name_prefix = order_names.get(order, "繼承人")
            note_str = (
                "依 115/08/17 修正（116/02/17 施行）刪除兄弟姊妹特留分，特留分為 0"
                if (order == 3 and apply_2026_amendment)
                else f"特留分為應繼分之 {'1/2' if reserved_ratio == 0.5 else '1/3'}"
            )
            for i in range(1, heir_count + 1):
                heirs_summary.append({
                    "role": f"{name_prefix} #{i}",
                    "fraction": f"1/{heir_count}",
                    "amount": amount_each,
                    "reserved": reserved_each,
                    "note": note_str
                })

    return {
        "estate_total": estate_total,
        "heirs_summary": heirs_summary,
        "legal_basis": "民法第1138條（法定繼承人順序）、民法第1144條（配偶應繼分）、民法第1223條（特留分比例）。"
    }

def calculate_statutory_interest(
    principal: float,
    days: int,
    annual_rate_pct: float = 5.0
) -> Dict[str, Any]:
    """
    民法第 203 條法定年息 5% 遲延利息精算。
    """
    interest_amount = round(principal * (annual_rate_pct / 100.0) * (days / 365.0), 2)
    total_amount = round(principal + interest_amount, 2)
    return {
        "principal": principal,
        "days": days,
        "annual_rate_pct": annual_rate_pct,
        "interest_amount": interest_amount,
        "total_amount": total_amount,
        "legal_basis": "民法第203條（法定遲延利率年息5%）、民法第229條（給付遲延）、民法第233條。"
    }


def get_hoffman_factor(years: int, months: int = 0, timing: str = "start") -> float:
    """
    計算司法院標準年別單利霍夫曼係數（年息 5% 單利扣除中間利息）。
    - timing="start"（期初給付，預設）：H(n) = Σ_{t=0}^{n-1} [1 / (1 + t * 0.05)]
    - timing="end"（期末給付）：H(n) = Σ_{t=1}^{n} [1 / (1 + t * 0.05)]
    """
    if years < 0:
        years = 0
    if months < 0:
        months = 0
    factor = 0.0
    if str(timing).strip().lower() == "end":
        for t in range(1, years + 1):
            factor += 1.0 / (1.0 + t * 0.05)
        if months > 0:
            factor += (months / 12.0) * (1.0 / (1.0 + (years + 1) * 0.05))
    else:
        for t in range(years):
            factor += 1.0 / (1.0 + t * 0.05)
        if months > 0:
            factor += (months / 12.0) * (1.0 / (1.0 + years * 0.05))
    return round(factor, 6)


def calculate_personal_injury_damages(
    medical_cost: float,
    care_days: int,
    daily_care_rate: float = 2200.0,
    lost_work_months: float = 0.0,
    monthly_wage: float = 40000.0,
    victim_age: int = 35,
    retirement_age: int = 65,
    disability_level: int = 0,
    custom_disability_pct: float = 0.0,
    pain_suffering_amount: float = 200000.0,
    comparative_negligence_pct: float = 0.0,
    insurance_paid: float = 0.0
) -> Dict[str, Any]:
    """
    依司法院與最高法院通說標準精算人身侵權損害賠償：
    1. 醫療費用
    2. 看護費用（含親屬看護，最高法院 94 年度台上字第 1543 號判決）
    3. 醫療期間不能工作之薪作損失
    4. 勞動能力減損（勞工保險失能給付標準失能等級換算實務＋司法院單利霍夫曼係數計算）
    5. 精神慰撫金（民法第 195 條）
    6. 與有過失扣減（民法第 217 條）與強制汽車責任險扣除
    """
    disability_map = {
        1: 100.0, 2: 100.0, 3: 100.0, 4: 92.28, 5: 84.59,
        6: 76.90, 7: 69.21, 8: 61.52, 9: 53.83, 10: 46.14,
        11: 38.45, 12: 30.76, 13: 23.07, 14: 15.38, 15: 7.69
    }
    pct = custom_disability_pct if custom_disability_pct > 0 else disability_map.get(disability_level, 0.0)

    total_care = round(care_days * daily_care_rate, 2)
    total_lost_work = round(lost_work_months * monthly_wage, 2)

    remaining_years = max(0, retirement_age - victim_age)
    hoffman_factor = get_hoffman_factor(remaining_years) if remaining_years > 0 and pct > 0 else 0.0
    annual_loss = round((monthly_wage * 12.0) * (pct / 100.0), 2)
    raw_labor_loss = round(annual_loss * hoffman_factor, 2)
    # 避免醫療不能工作期間（已計 100% 薪資損失）與永久勞動能力減損重疊期間重複計算
    overlap_months = min(max(0.0, lost_work_months), float(remaining_years * 12))
    overlap_deduction = round((overlap_months / 12.0) * annual_loss, 2) if (remaining_years > 0 and pct > 0) else 0.0
    labor_loss_total = max(0.0, round(raw_labor_loss - overlap_deduction, 2))

    subtotal = round(medical_cost + total_care + total_lost_work + labor_loss_total + pain_suffering_amount, 2)

    neg_pct = max(0.0, min(100.0, comparative_negligence_pct))
    after_neg = round(subtotal * (1.0 - (neg_pct / 100.0)), 2)
    final_award = max(0.0, round(after_neg - insurance_paid, 2))

    overlap_note = f"（已扣除與醫療停工期重疊 {overlap_months:.1f} 個月之減損額 NT${overlap_deduction:,.0f} 元，避免重複評價）" if overlap_deduction > 0 else ""
    steps = [
        f"1. 實支醫療與輔具費用：NT${medical_cost:,.0f} 元",
        f"2. 必要看護費用（以每日 NT${daily_care_rate:,.0f} 計，共 {care_days} 日）：NT${total_care:,.0f} 元（最高法院 94 台上 1543 號：親屬看護得比照常情評價）",
        f"3. 醫療不能工作薪資損失（{lost_work_months} 個月 × 月薪 NT${monthly_wage:,.0f}）：NT${total_lost_work:,.0f} 元",
        f"4. 勞動能力減損（失能等級 {disability_level} 級，減損率 {pct:.2f}%，勞動年數自 {victim_age} 歲計至退休 {retirement_age} 歲共 {remaining_years} 年，司法院霍夫曼單利係數 {hoffman_factor:.4f}）：年減損額 NT${annual_loss:,.0f} × 霍夫曼係數{overlap_note} = NT${labor_loss_total:,.0f} 元",
        f"5. 精神慰撫金（民法第 195 條）：NT${pain_suffering_amount:,.0f} 元",
        f"➔ 損害總額合計（過失相抵前）：NT${subtotal:,.0f} 元"
    ]
    if neg_pct > 0:
        steps.append(f"6. 被害人與有過失扣減 {neg_pct:.1f}%（民法第 217 條）：減損 NT${(subtotal * (neg_pct / 100.0)):,.0f} 元 ➔ 餘額 NT${after_neg:,.0f} 元")
    if insurance_paid > 0:
        steps.append(f"7. 強制險或已受領保險給付扣除：-NT${insurance_paid:,.0f} 元 ➔ 最終應受賠償金額 NT${final_award:,.0f} 元")

    return {
        "medical_cost": medical_cost,
        "care_cost": total_care,
        "lost_work_cost": total_lost_work,
        "labor_loss_cost": labor_loss_total,
        "labor_disability_pct": pct,
        "remaining_years": remaining_years,
        "hoffman_factor": hoffman_factor,
        "pain_suffering": pain_suffering_amount,
        "subtotal": subtotal,
        "comparative_negligence_pct": neg_pct,
        "insurance_deduction": insurance_paid,
        "final_award": final_award,
        "steps": steps,
        "legal_basis": "民法第191-2條（動力車輛駕駛人責任）、民法第193條第1項（侵害身體健康之賠償）、民法第195條第1項（非財產上損害賠償）、民法第217條（與有過失）、最高法院94年度台上字第1543號判決、司法院霍夫曼單利扣除中間利息試算標準。"
    }


def calculate_occupational_accident_compensation(
    medical_cost: float,
    incapacity_months: float,
    monthly_wage: float,
    disability_days: int = 0,
    is_death: bool = False,
    labor_insurance_payout: float = 0.0
) -> Dict[str, Any]:
    """
    依勞動基準法第 59 條職業災害補償精算雇主法定無過失補償責任與保險抵充：
    1. 必需醫療費用補償（第1款）
    2. 醫療中不能工作之原領工資補償（第2款）
    3. 殘廢/失能補償（第3款）
    4. 喪葬費 5 個月 + 死亡補償 40 個月 = 45 個月平均工資（第4款）
    5. 勞工保險局職災保險給付全額抵充（第59條但書）
    """
    med_comp = round(medical_cost, 2)
    wage_comp = round(incapacity_months * monthly_wage, 2)
    daily_wage = round(monthly_wage / 30.0, 2)
    disability_comp = round(daily_wage * disability_days, 2)

    if is_death:
        funeral_comp = round(monthly_wage * 5.0, 2)
        death_comp = round(monthly_wage * 40.0, 2)
        death_total = round(funeral_comp + death_comp, 2)
    else:
        funeral_comp = 0.0
        death_comp = 0.0
        death_total = 0.0

    statutory_total = round(med_comp + wage_comp + disability_comp + death_total, 2)
    offset_amount = min(statutory_total, round(labor_insurance_payout, 2))
    employer_payable = max(0.0, round(statutory_total - offset_amount, 2))

    steps = [
        f"1. 醫療費用補償（勞基法第 59 條第 1 款）：必需醫療支出 NT${med_comp:,.0f} 元",
        f"2. 原領工資補償（勞基法第 59 條第 2 款）：醫療不能工作 {incapacity_months} 個月 × 原領工資 NT${monthly_wage:,.0f} = NT${wage_comp:,.0f} 元",
    ]
    if disability_days > 0:
        steps.append(f"3. 失能補償（勞基法第 59 條第 3 款）：按日投保薪資 NT${daily_wage:,.0f} × 勞保失能給付日數 {disability_days} 日 = NT${disability_comp:,.0f} 元")
    if is_death:
        steps.append(f"4. 死亡與喪葬補償（勞基法第 59 條第 4 款）：喪葬費 5 個月 NT${funeral_comp:,.0f} + 遺屬補償 40 個月 NT${death_comp:,.0f} = NT${death_total:,.0f} 元")
    steps.append(f"➔ 雇主法定職災無過失補償責任總額：NT${statutory_total:,.0f} 元")
    if offset_amount > 0:
        steps.append(f"5. 勞保局已給付職業災害保險金額抵充（勞基法第 59 條但書）：-NT${offset_amount:,.0f} 元 ➔ 雇主實質應給付差額 NT${employer_payable:,.0f} 元")

    return {
        "medical_compensation": med_comp,
        "wage_compensation": wage_comp,
        "disability_compensation": disability_comp,
        "funeral_compensation": funeral_comp,
        "death_compensation": death_comp,
        "statutory_total": statutory_total,
        "labor_insurance_offset": offset_amount,
        "employer_payable": employer_payable,
        "steps": steps,
        "legal_basis": "勞動基準法第59條第1款至第4款（職業災害雇主無過失補償責任）、勞動基準法第59條但書（勞保職災給付抵充）、勞動基準法施行細則第31條至第34條。"
    }


def calculate_excessive_interest_and_penalty(
    principal: float,
    agreed_annual_rate_pct: float,
    duration_days: int,
    agreed_penalty_amount: float = 0.0
) -> Dict[str, Any]:
    """
    依現行民法第 205 條與第 252 條精算借貸約定利率與違約金合法性：
    1. 民法第 205 條法定最高利率上限為年息 16%（110年7月20日施行，超過部分之約定自始無效）
    2. 超過 16% 部分之利息為不當得利（民法第179條），債務人得請求返還或抵充本金
    3. 違約金檢驗：民法第 252 條違約金額過高者法院得職權酌減
    """
    STATUTORY_CAP_PCT = 16.0

    agreed_interest = round(principal * (agreed_annual_rate_pct / 100.0) * (duration_days / 365.0), 2)
    effective_cap_pct = min(STATUTORY_CAP_PCT, agreed_annual_rate_pct)
    lawful_interest = round(principal * (effective_cap_pct / 100.0) * (duration_days / 365.0), 2)
    excess_void_interest = max(0.0, round(agreed_interest - lawful_interest, 2))

    penalty_ratio_to_principal = round((agreed_penalty_amount / principal) * 100.0, 2) if principal > 0 else 0.0
    penalty_risk_warning = ""
    if penalty_ratio_to_principal > 20.0:
        penalty_risk_warning = f"⚠️ 約定違約金高達本金之 {penalty_ratio_to_principal:.1f}%，司法實務上極可能被法院依民法第 252 條認定過高而依職權大幅酌減！"

    total_lawful_claim = round(principal + lawful_interest, 2)

    steps = [
        f"1. 借款本金：NT${principal:,.0f} 元，借款天數：{duration_days} 天",
        f"2. 契約約定年利率：{agreed_annual_rate_pct:.2f}%，約定利息總額：NT${agreed_interest:,.0f} 元",
        f"3. 現行民法第 205 條法定最高利率上限：年息 {STATUTORY_CAP_PCT}%（民國 110 年 7 月 20 日修正施行）",
        f"4. 法定合法上限利息：NT${lawful_interest:,.0f} 元",
    ]
    if agreed_annual_rate_pct > STATUTORY_CAP_PCT:
        steps.append(f"⚠️ 5. 超額無效利息：NT${excess_void_interest:,.0f} 元（依民法第 205 條修正案，超過 16% 之約定自始當然絕對無效，債權人無受領權；若已給付得依民法第 179 條請求返還或抵充本金！）")
    else:
        steps.append("5. 約定年利率未超過法定上限 16%，全部約定利息均屬合法有效。")

    if agreed_penalty_amount > 0:
        steps.append(f"6. 約定違約金：NT${agreed_penalty_amount:,.0f} 元（佔本金比例 {penalty_ratio_to_principal:.1f}%）")
        if penalty_risk_warning:
            steps.append(f"   {penalty_risk_warning}")

    steps.append(f"➔ 債權人合法得受領本利和上限：NT${total_lawful_claim:,.0f} 元")

    return {
        "principal": principal,
        "agreed_rate_pct": agreed_annual_rate_pct,
        "duration_days": duration_days,
        "agreed_interest": agreed_interest,
        "statutory_cap_pct": STATUTORY_CAP_PCT,
        "lawful_interest": lawful_interest,
        "excess_void_interest": excess_void_interest,
        "is_rate_excessive": agreed_annual_rate_pct > STATUTORY_CAP_PCT,
        "agreed_penalty": agreed_penalty_amount,
        "penalty_ratio": penalty_ratio_to_principal,
        "penalty_risk_warning": penalty_risk_warning,
        "total_lawful_claim": total_lawful_claim,
        "steps": steps,
        "legal_basis": "民法第205條（約定最高利率週年16%，超過部分無效）、民法第179條（不當得利返還請求權）、民法第252條（違約金過高法院得減至相當之數額）、最高法院50年台上字第19號判例。"
    }


class LegalQAEngine:
    """
    全方位通用法律智慧問答與全能檢索引擎
    """
    def __init__(self):
        pass

    def _call_model(self, prompt: str, temperature: float = 0.2) -> str:
        """透過統一 llm_client 呼叫 Gemini（每次動態讀取 API Key，失敗時明確拋出例外）。"""
        return generate_content(
            prompt,
            primary_model=DEFAULT_GEMINI_MODEL,
            temperature=temperature,
            max_output_tokens=4096,
        )

    def _verify_and_append_audits(
        self,
        raw_text: str,
        context_topic: str = "",
        always_include_audit: bool = False,
    ) -> Tuple[str, Dict[str, Any], Dict[str, Any]]:
        """執行案號防偽核驗與現行法規核對，並附加防幻覺審計附錄。"""
        text = raw_text
        case_ver_res: Dict[str, Any] = {}
        try:
            from case_citation_verifier import get_case_verifier
            verifier = get_case_verifier()
            case_ver_res = verifier.verify_and_decorate_response(
                text, context_topic=context_topic, auto_badge=True
            )
            if case_ver_res.get("annotated_text"):
                text = case_ver_res["annotated_text"]
        except Exception as exc:
            logger.warning("CaseCitationVerifier failed in LegalQAEngine: %s", exc)

        audit_res = self.verify_citations_against_dataset(text)
        statute_audit_md = audit_res.get("audit_markdown", "")
        case_audit_md = case_ver_res.get("audit_markdown", "")

        has_findings = bool(
            audit_res.get("total_statutes_checked")
            or audit_res.get("total_cases_checked")
            or case_audit_md
        )

        final_appendices = []
        if statute_audit_md and (always_include_audit or has_findings):
            final_appendices.append(statute_audit_md)
        if (
            case_audit_md
            and "Ground Truth Case Audit" not in statute_audit_md
            and audit_res.get("total_cases_checked", 0) <= 0
        ):
            final_appendices.append(case_audit_md)

        final_content = text.rstrip()
        if final_appendices:
            final_content += "\n\n" + "\n\n".join(final_appendices)

        return final_content, audit_res, case_ver_res

    def _generate_verified_document(
        self,
        prompt: str,
        doc_label: str,
        temperature: float = 0.2,
        context_topic: str = "",
    ) -> str:
        """生成法律延伸文書並自動完成裁判字號與現行法條核驗。"""
        try:
            raw_text = self._call_model(prompt, temperature=temperature)
        except Exception as exc:
            logger.warning("LegalQAEngine %s failed: %s", doc_label, exc)
            return f"⚠️ {doc_label}生成失敗（{exc}）。請確認 Gemini API 金鑰設定有效後再試。"

        verified_text, _, _ = self._verify_and_append_audits(
            raw_text,
            context_topic=context_topic,
            always_include_audit=False,
        )
        return verified_text

    def detect_query_intent(self, text: str) -> str:
        """
        全自動法學意圖特化辨識與定性：
        - 條文歸屬定位 ("這是哪一條")
        - 法學爭點深析 ("實務通說 vs 學說")
        - 法律金錢與例題精算 ("折舊/資遣費/特留分算式")
        - 通用/生活法律諮詢
        """
        t = text.lower()
        # 1. 條文定位
        if any(k in t for k in ["哪一條", "何條", "條文是", "法條是", "第幾條", "法條依據是哪", "條文為何", "適用何條", "這是哪條", "條文代號", "法條名稱"]):
            return "📜 條文歸屬速查 (這是哪一條・構成要件・相鄰法條辨析)"
        # 2. 爭點深析
        if any(k in t for k in ["爭點", "學說", "實務見解", "通說", "有力說", "大法庭", "決議", "判例", "憲判", "爭鳴", "見解歧異", "折衷說", "有權處分", "無權處分", "保證人地位", "不作為犯", "利益衡量", "irac", "擬答", "僅適用於", "目的性限縮", "限縮", "擴張解釋", "類推適用", "得否", "是否適用", "能否", "如何涵攝"]):
            return "⚖️ 法學爭點深析 (實務通說 vs 學說爭鳴・大法庭裁定・作答架構)"
        # 3. 金錢與損害賠償精算
        if any(k in t for k in ["計算", "算式", "試算", "多少錢", "折舊", "定率遞減", "直線法", "資遣費", "預告工資", "特留分", "應繼分", "剩餘財產", "年資", "月薪", "利息", "遲延利息", "本利和", "賠償多少", "幾成", "比例", "工資折舊", "扣抵"]):
            return "🧮 法律金錢與例題精算 (損害賠償・零件折舊・資遣費・遺產特留分)"
        # 4. 預設生活與實務法扶諮詢
        return "💬 生活與實務法律諮詢 (六大維度・證據清單・救濟行動指南)"

    def answer_legal_question(
        self,
        question: str,
        domain: str = "🌟 自動偵測 (全領域綜合剖析)",
        standpoint: str = "⚖️ 客觀中立立場 (全面衡平評估法理與雙方勝算)",
        output_mode: str = "📑 完整專業法律諮詢意見書 (定性・條文・權利・證據・流程・時效)",
        query_type: str = "🌟 智慧綜合判斷 (全自動意圖辨識)",
        history: Optional[List[Dict[str, str]]] = None,
        include_user_notes: bool = True,
    ) -> Dict[str, Any]:
        """
        解答一般及進階法律問題，根據 query_type 自動切換至最合適之法學架構輸出。
        """
        if not question or not question.strip():
            return {
                "success": False,
                "error": "請輸入欲查詢或諮詢之法律問題、條文疑義、爭點或案件事實！",
                "content": ""
            }

        q_clean = question.strip()
        detected_domain = self.detect_question_domain(q_clean) if "自動偵測" in domain else domain
        
        # 決定實際檢索意圖
        actual_intent = self.detect_query_intent(q_clean) if "智慧綜合" in query_type or "全自動" in query_type else query_type

        history_context = ""
        if history and len(history) > 0:
            history_context = "【先前對話紀錄與追問脈絡】：\n"
            for h in history[-4:]:
                history_context += f"- 提問者: {h.get('question', '')}\n- 顧問回答重點: {h.get('answer', '')[:200]}...\n"
            history_context += "\n"

        # 針對不同意圖構建專屬 Prompt
        # 動態提取使用者問題中提及的法規條號與關鍵法學爭點
        mentioned_statute_match = re.search(
            r'([^\s，。\n()（）:：]{1,15}(?:憲法|法|條例|規則|細則))\s*第\s*(\d+(?:[-之]\d+)?)\s*條(?:\s*之\s*(\d+))?',
            q_clean,
        )
        specific_statute_guide = ""
        if mentioned_statute_match:
            spec_law = mentioned_statute_match.group(1).strip()
            spec_art = mentioned_statute_match.group(2).strip()
            if mentioned_statute_match.group(3):
                spec_art = f"{spec_art}-{mentioned_statute_match.group(3).strip()}"
            specific_statute_guide = (
                f"\n【使用者提問鎖定法規：《{spec_law}》第{spec_art}條】：\n"
                f"- 請以《{spec_law}》第{spec_art}條為主軸解析立法意旨、規範爭議與實務走向。\n"
            )

        # 真 RAG 檢索增強並建構編號來源清單 structured_sources ([法1]/[判1]/[筆1])
        rag_blocks: List[str] = []
        structured_sources: List[Dict[str, Any]] = []
        try:
            from six_codes_engine import search_articles, normalize_article_no, get_moj_article_url
            if mentioned_statute_match:
                _s_art = mentioned_statute_match.group(2).strip()
                if mentioned_statute_match.group(3):
                    _s_art = f"{_s_art}-{mentioned_statute_match.group(3).strip()}"
                _s_hits = search_articles(_s_art, selected_law=mentioned_statute_match.group(1).strip())
            else:
                _s_hits = search_articles(q_clean[:40])
            if _s_hits:
                stat_lines = []
                for idx, a in enumerate(_s_hits[:3], 1):
                    tag = f"[法{idx}]"
                    lname = a.get("law_name", "")
                    ano = a.get("article_no", "")
                    clean_ano = normalize_article_no(ano)
                    ano_disp = f"第 {clean_ano} 條" if clean_ano else str(ano).strip()
                    acontent = str(a.get("content", ""))
                    title = f"{lname} {ano_disp}".strip()
                    stat_lines.append(f"- {tag} {title}：{acontent[:260]}")
                    structured_sources.append({
                        "tag": tag,
                        "kind": "statute",
                        "title": title,
                        "citation_copy": title,
                        "snippet": acontent[:220],
                        "full_text": acontent,
                        "official_url": get_moj_article_url(lname, clean_ano or str(ano)),
                        "verified": True,
                    })
                rag_blocks.append("【現行法條參考】：\n" + "\n".join(stat_lines))
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)
        try:
            from authority_engine import get_dynamic_legal_grounding
            _g_res = get_dynamic_legal_grounding(q_clean[:1200], limit=3) or {}
            _g_items = _g_res.get("cases") or _g_res.get("precedents") or _g_res.get("items") or []
            _g_txt = _g_res.get("grounding_prompt_block", "")
            if _g_items and isinstance(_g_items, list):
                case_lines = []
                for idx, c in enumerate(_g_items[:3], 1):
                    tag = f"[判{idx}]"
                    ctitle = c.get("case_number") or c.get("title") or c.get("precedent_id") or f"實務裁判 #{idx}"
                    chold = str(c.get("holding") or c.get("summary") or c.get("full_text") or "")
                    case_lines.append(f"- {tag} {ctitle}：{chold[:260]}")
                    structured_sources.append({
                        "tag": tag,
                        "kind": "case",
                        "title": ctitle,
                        "citation_copy": ctitle,
                        "snippet": chold[:220],
                        "full_text": str(c.get("full_text") or chold),
                        "official_url": c.get("url") or "https://judgment.judicial.gov.tw/",
                        "verified": True,
                    })
                rag_blocks.append("【權威判解參考】：\n" + "\n".join(case_lines))
            elif _g_txt:
                structured_sources.append({
                    "tag": "[判1]",
                    "kind": "case",
                    "title": "權威判解檢索摘錄",
                    "citation_copy": "司法院權威判解檢索資料",
                    "snippet": str(_g_txt)[:220],
                    "full_text": str(_g_txt),
                    "official_url": "https://judgment.judicial.gov.tw/",
                    "verified": True,
                })
                rag_blocks.append(f"[判1] {_g_txt}")
        except Exception as _exc:
            logger.debug("suppressed: %s", _exc)
        if include_user_notes:
            try:
                _n_hits: List[Dict[str, Any]] = []
                try:
                    from engines.judgment_classifier import search_user_note_chunks_fts
                    _raw_fts = search_user_note_chunks_fts(q_clean[:120], limit=4)
                    for r in _raw_fts:
                        _n_hits.append({
                            "filename": r.get("source_file", "個人筆記"),
                            "excerpt": str(r.get("chunk_text") or "")[:400],
                            "content": str(r.get("chunk_text") or ""),
                        })
                except Exception:
                    _n_hits = []
                if not _n_hits:
                    from distill_samsung_notes import search_user_notes
                    _n_hits = search_user_notes(q_clean[:120], limit=3) or []
                if _n_hits:
                    note_lines = []
                    for idx, n in enumerate(_n_hits, 1):
                        tag = f"[筆{idx}]"
                        fname = n.get("filename", f"筆記 #{idx}")
                        excerpt = str(n.get("excerpt", ""))
                        note_lines.append(f"- {tag} 《{fname}》：{excerpt[:280]}")
                        structured_sources.append({
                            "tag": tag,
                            "kind": "note",
                            "title": fname,
                            "citation_copy": f"個人法學筆記《{fname}》",
                            "snippet": excerpt[:220],
                            "full_text": str(n.get("content") or excerpt),
                            "official_url": "",
                            "verified": True,
                        })
                    rag_blocks.append("【個人筆記與講義參考段落】：\n" + "\n".join(note_lines))
            except Exception as _exc:
                logger.debug("suppressed: %s", _exc)
        if rag_blocks:
            specific_statute_guide += (
                "\n\n" + "\n\n".join(rag_blocks)
                + "\n【引用規範】：引用上述資料時請於句末標註對應編號（如 [法1]、[判1]、[筆1]），嚴禁引用清單以外之未查證具體裁判字號。\n"
            )

        if "條文歸屬" in actual_intent or "哪一條" in actual_intent:
            prompt = f"""你是一名熟悉中華民國法典體系的法學檢索顧問。使用者正在詢問某特定生活事實、法律關係或交易行為「適用現行法律之哪一條條文」。
請針對該事實將適用條文精準定位，並進行要件拆解與相鄰條文辨析。

【使用者查詢事實或情境】：
{q_clean}

- 領域歸屬：{detected_domain}
- 諮詢立場：{standpoint}
{specific_statute_guide}
{history_context}
【核心指示】：你必須嚴密針對使用者輸入的具體法律爭點、條文、法學概念進行深度論述。嚴禁輸出無具體涵攝之抽象套話（如空泛羅列『主體要件：具備權利能力』、『客觀行為：具備客觀給付』等無意義通用模板）！

請以繁體中文與台灣法學專業術語，依循以下標準架構進行權威條文定位解答：

### 🎯 一、精準核心適用法條 (Primary Statutory Provision)
- 明確列出主掌此行為之【法規全有名稱】、【具體條號】與【項款】。
- 引述該條文最新修正之完整現行條文內容。

### 🧩 二、法定構成要件拆解與該當性 (Elements Analysis)
- 拆解該條文必備之核心構成要件：
  1. 主體要件（權利人與義務人身分限制）
  2. 客觀行為要件（具體客觀行為態樣）
  3. 主觀歸責要件（故意、重大過失或一般過失）
  4. 結果與因果關係（損害之發生或狀態改變）
- 緊密結合使用者的具體案件事實進行深度涵攝說明。

### ⚡ 三、法定法律效果與請求權依據 (Legal Effects & Remedies)
- 該條文被引動後，當事人能主張哪些具體法律效果？
- 提示消滅時效或行使除斥期間。

### 🔍 四、相鄰與易混淆條文對比辨析 (Adjacent Confusing Provisions)
- 列出實務與考試最容易混淆的 1~2 條相鄰條文，對比說明關鍵差異與適用邊界。

### 🏛️ 五、司法院實務權威指標字號 (Landmark Court Precedents)
- 提供 1~2 則最高法院確定判決字號、決議或大法庭裁定，說明司法實務對此法條之核心解釋心證。
"""

        elif "爭點深析" in actual_intent or "學說" in actual_intent:
            prompt = f"""你是一名具備最高法院大法庭調解心證與法研所講座級功力的權威法學論辯教授。使用者正在詢問一個具備重大實務或學說分歧之【法學核心爭點】。
請針對該爭點，進行深入之司法實務通說、各派學者理論爭鳴與 IRAC 作答模板剖析。

【使用者詢問之爭點或法律題目】：
{q_clean}

- 領域歸屬：{detected_domain}
- 諮詢立場：{standpoint}
{specific_statute_guide}
{history_context}
【核心指示】：
1. 你必須發揮高階法律專家水準，以使用者問題【{q_clean}】為絕對核心主體，嚴禁輸出偏離該爭點之任何無關公版寫死套話模板！
2. 必須嚴密針對使用者輸入的具體法律爭點、條文與法學概念進行深度論述。
3. 嚴禁輸出無具體涵攝之抽象套話骨架（如空泛羅列『主體要件：具備權利能力』、『客觀行為：具備客觀給付』等無意義通用模板）！

請以繁體中文與台灣法學專業術語，嚴格依照以下學術與實務論辯架構輸出：

### 📌 一、爭點源起與法律問題核心 (Issue Identification)
- 提煉核心法理爭點，指出文義極限、規範目的與價值衡平取捨。
- 指明相關核心法條與法益保護目的。

### 🏛️ 二、司法實務通說與最高法院統一見解 (Judicial Practice)
- 闡述最高法院民/刑事庭會議決議、大法庭裁定、指標判決或憲法法庭判決之主流立場。
- 完整引述具代表性裁判字號與其法理推論依據。

### 📚 三、法學界通說與有力說爭鳴 (Academic Theories)
- **學說通說論點**：多數學者之看法與法理邏輯。
- **有力說 / 少數說論點**：著名學者之精闢見解、批判與反對理由。

### ⚖️ 四、各說深入評析與綜合審查 (Comparative Analysis)
- 衡平比較實務說與學說之優劣利弊（法安定性 vs 實質正義 vs 交易效率）。
- 闡述當前法學演進與立法論趨勢。

### 💡 五、司法考試與實務作答 IRAC 三段論法模板 (IRAC Model Answer)
- 提供一段標準的【IRAC 擬答實戰範本】：
  - **Issue (爭點提出)**
  - **Rule (法條大前提與實務學說規範)**
  - **Application (案件事實精密涵攝)**
  - **Conclusion (最終結論定奪)**
"""

        elif "金錢" in actual_intent or "精算" in actual_intent:
            prompt = f"""你是一名精通臺灣民事賠償計算、勞資資遣計算與家事財產分配的法律精算顧問。
使用者提出了一道包含金額、數值、年資、車齡或傷損之具體法律例題，需要精確之算式推導、法律扣抵及最終金額定奪。

【使用者提供之金錢例題與案件事實】：
{q_clean}

- 領域歸屬：{detected_domain}
- 諮詢立場：{standpoint}
{specific_statute_guide}
{history_context}
請以繁體中文與台灣法學專業術語，按以下步驟進行嚴謹數學與法理推導：

### 📋 一、金錢請求項目定性與法理依據 (Classification of Claims)
- 梳理題目中之各項金額請求（如：車損零件費、修車工資、醫療費用、工作損失、精神慰撫金、勞退新制資遣費、預告工資等）。
- 標明各項目之請求權法條基礎（如民法第196條、第193條、第195條、勞退條例第12條、民法第1030條之1等）。

### 📜 二、法院認可之法定標準與計算公式 (Statutory Formula & Standards)
- 詳細說明適用之法定標準（例如：行政院固定資產耐用年數表與定率遞減法折舊率、直線平均法、殘值10%保底原則、工資不折舊原則、過失相抵百分比、勞退新制每滿1年0.5個月等）。

### 🧮 三、逐步算式推導與代入運算 (Step-by-Step Mathematical Derivation)
- 一步一步列出詳細的數學算式、數值代入過程與計算結果：
  - [步驟一] ...
  - [步驟二] ...
  - [步驟三] ...
- 明確交代小數點與四捨五入處理。

### 📊 四、最終得請求 / 應給付金額彙整表 (Final Financial Summary Table)
- 以 Markdown 表格清晰呈現：項目名稱、原始主張金額、扣除或折舊額、法定應得淨額。
- 計算最終總金額（含過失相抵後之實得賠償額）。

### 💡 五、實務求償策略與法定利息計算提醒 (Strategic Advice & Interest)
- 提醒起訴或調解時之遲延利息（民法第203條年息5%，起算日通常為起訴狀繕本送達翌日或催告期滿翌日）。
- 提醒假扣押擔保金預估與裁判費徵收標準。
"""

        else:
            # 完整六大維度通用生活與實務法扶意見書
            prompt = f"""你是一名具備台灣實務經驗與法理分析能力的法律諮詢顧問。
請針對當事人所提出之生活或實務法律問題，依據現行《中華民國法律》與實務通說，提出清晰且具可操作性的法律意見。

【使用者諮詢案件資訊】：
- 法律問題事實：
{q_clean}

- 指定法律範疇：{detected_domain}
- 諮詢立場角度：{standpoint}
- 輸出模式：{output_mode}
{specific_statute_guide}
{history_context}
請使用繁體中文（台灣法學專業術語），並嚴格按照以下六大標準結構進行深度剖析：

### 🎯 一、案件法律關係定性與爭端核心 (Legal Characterization)
- 精準定義當事人間之法律關係（民事契約關係、侵權責任、刑事犯罪告訴、行政裁罰或勞資關係）。
- 釐清爭議焦點本質與可能之法律責任歸屬。

### 📜 二、適用法律條文依據與實務見解 (Applicable Laws & Precedents)
- 具體列出所適用之中華民國現行法條（如：民法第OO條、勞動基準法第OO條、消費者保護法第OO條、刑法第OO條）。
- 引述條文關鍵構成要件，並引用實務指標裁判意旨、憲法法庭判決或最高法院大法庭裁定之重要見解。

### ⚖️ 三、權利主張、法律效果與抗辯評估 (Claims, Rights & Defenses)
- 站在指定立場（{standpoint}）評估：依法能主張哪些具體權利或請求權？能請求多少金額或何種法律效果？
- 分析相對人可能提出的法理抗辯（如：時效抗辯、過失相抵、契約免責條款無效、未催告等），以及我方應如何反駁拆招。

### 📋 四、關鍵證據清單與舉證責任 (Evidence & Burden of Proof)
- 詳列實務上進入調解或訴訟「最關鍵、最具決定性」的證據清單（如：LINE/通訊軟體對話截圖、銀行匯款單據、簽約正本、驗傷單/診斷書、監視器影像、車禍初判表等）。
- 提示舉證責任分配法則（民事訴訟法第277條本文）與保全證據之具體步驟。

### 🚀 五、實務救濟程序與分階段行動指南 (Action Roadmap & Remedies)
- 提供明確的下一步實務行動清單：
  1. 【階段一：自保與證據保全】
  2. 【階段二：正式協商與催告】（存證信函寄發要點）
  3. 【階段三：行政或調解途徑】（鄉鎮市區公所調解委員會、消保官申訴、勞動局勞資爭議調解）
  4. 【階段四：司法救濟程序】（聲請支付命令、本票裁定、提起民事訴訟/小額訴訟、提出刑事告訴附帶民事賠償）

### ⏳ 六、法定期限、時效警示與自律提醒 (Statute of Limitations & Crucial Deadlines)
- 列出本案致命的法律時效（例如：刑事告訴乃論6個月告訴期、民法侵權行為2年/10年時效、借貸買賣消滅時效、租約提前終止預告期）。
- 專業法學免責聲明：本分析係依當事人提供之事實簡述進行法理推論，如涉具體重大訴訟案情，仍應攜帶完整事證諮詢合格執業律師。
"""

        try:
            analysis_result = self._call_model(prompt)
        except Exception as exc:
            err_msg = str(exc) or "Gemini AI 服務暫時無法使用"
            logger.warning("answer_legal_question LLM call failed: %s", err_msg)
            return {
                "success": False,
                "error": err_msg,
                "domain": detected_domain,
                "standpoint": standpoint,
                "output_mode": output_mode,
                "query_type": actual_intent,
                "question": q_clean,
                "content": f"⚠️ AI 法律諮詢分析暫時無法完成（{err_msg}）。請確認 Gemini API 金鑰設定或稍後重試。",
                "raw_content": "",
                "verification_audit": {},
                "case_verification": {},
                "sources": structured_sources,
            }

        final_content, audit_res, case_ver_res = self._verify_and_append_audits(
            analysis_result,
            context_topic=q_clean,
            always_include_audit=True,
        )
        raw_annotated = case_ver_res.get("annotated_text") or analysis_result

        return {
            "success": True,
            "domain": detected_domain,
            "standpoint": standpoint,
            "output_mode": output_mode,
            "query_type": actual_intent,
            "question": q_clean,
            "content": final_content,
            "raw_content": raw_annotated,
            "verification_audit": audit_res,
            "case_verification": case_ver_res,
            "sources": structured_sources,
        }

    def generate_legal_notice(
        self,
        question: str,
        legal_advice: str,
        sender_name: str = "【寄件人姓名】",
        receiver_name: str = "【相對人姓名/公司名稱】",
        deadline_days: int = 7
    ) -> str:
        """
        根據諮詢案件事實與法律分析，一鍵生成正式標準格式的「郵局存證信函」草稿
        """
        prompt = f"""請以專業臺灣執業律師之筆觸，針對以下法律爭議與法理分析，自動草擬一份符合中華民國郵局標準格式之【存證信函】：

【案件事實】：
{question}

【法學分析依據】：
{legal_advice[:1000]}

【發函基本資訊】：
- 寄件人：{sender_name}
- 相對人（收件人）：{receiver_name}
- 催告/限期履行天數：{deadline_days} 日內

【格式要求】：
1. 嚴格遵循郵局存證信函標準結構：
   - 寄件人、收件人及副本收件人欄位
   - 信函主旨（明確敘明要求目的，如：催告限期返還房屋租賃押金、催告給付工程尾款、依法解除契約通知等）
   - 事實經過說明（清晰、簡練、客觀陳述人、事、時、地、物）
   - 法律依據（精準引用法條，宣告若未於期限內履行將採取之法律途徑：民事訴訟、聲請強制執行、提起刑事告訴）
   - 限期催告結論（明確記載文到後 {deadline_days} 日內履行）
2. 語氣堅定、依法有據、用字嚴謹，直接可供當事人填妥住址後至郵局或線上存證信函系統寄發。
"""
        return self._generate_verified_document(
            prompt,
            doc_label="存證信函草稿",
            temperature=0.1,
            context_topic=question,
        )

    def generate_mediation_summary(
        self,
        question: str,
        legal_advice: str
    ) -> str:
        """
        一鍵生成鄉鎮市區公所調解委員會【民事/刑事調解聲請書】要旨與調解方案建議
        """
        prompt = f"""請依據以下案件事實與法學分析，草擬一份提交予【鄉鎮市區調解委員會】的調解聲請要旨與和解談判方案建議：

【案件事實】：
{question}

【法理分析】：
{legal_advice[:1000]}

【輸出架構】：
1. 聲請調解事由（明確案由，如：車禍損害賠償事件、房屋租賃押金返還事件、買賣價金爭議）
2. 聲請調解標的與請求金額/條件（明確列出我方請求相對人給付之具體項目與新臺幣金額）
3. 爭議事實與理由要旨（條列說明發生經過、損害項目與法律依據）
4. 預備性退讓與和解談判底線建議（提供當事人於調解會議上可接受之底線方案、分期清償約定或拋棄其餘請求條款）
"""
        return self._generate_verified_document(
            prompt,
            doc_label="調解聲請要旨",
            temperature=0.2,
            context_topic=question,
        )

    def generate_litigation_advice(
        self,
        question: str,
        legal_advice: str,
        party_role: str = "原告 / 聲請人",
        stage: str = "起訴前評估與保全證據",
        case_type: str = "民事/一般",
        **kwargs
    ) -> str:
        """
        根據爭議事實與法學研析，產生具體之【訴訟程序策略、管轄指引與舉證實務評估建議】。
        注意：本系統嚴格恪遵律師法與避免濫訴規範，僅提供實體爭點分析、管轄法院評估、舉證責任分配
        及訴訟風險策略指引，絕不自動撰擬或產出向法院呈遞之訴訟書狀（起訴狀/答辯狀/告訴狀）。
        """
        user_role = kwargs.get("user_role", party_role)
        case_stage = kwargs.get("case_stage", stage)

        prompt = f"""請以精通臺灣司法實務之高階法學幕僚筆觸，為當事人提供一份客觀、縝密的【訴訟策略與實務評估建議書】：

【案件事實經過】：
{question}

【專業法學研析與爭議要點】：
{legal_advice[:1500]}

【評估參數】：
- 當前訴訟或救濟階段：{case_stage}
- 當事人訴訟地位：{user_role}
- 案件類型：{case_type}

【建議書標準輸出架構】：
1. 📌 **管轄法院與先期程序評估**：
   - 依法定管轄原則（民事訴訟法第1條以原就被原則、第10條不動產專屬管轄、第24條合意管轄等），分析適格之受訴管轄法院。
   - 是否屬民事訴訟法第403條強制調解事件？有無聲請支付命令或督促程序之實益？
2. ⚖️ **請求權基礎與構成要件檢討**：
   - 明確指出本案實體法最有力之請求權基礎條文。
   - 檢討各構成要件之成就情況與可能之消滅時效抗辯風險。
3. 🛡️ **舉證責任分配與證據補強指引**：
   - 依民事訴訟法第277條舉證責任分配法則，條列我方必須負擔舉證之待證事實。
   - 建議應蒐集並保全之核心證據清單（如對話紀錄、匯款水單、受傷診斷書、契約書面等）。
4. ⚔️ **對造可能防禦抗辯與破防攻防策略**：
   - 預判對方可能提出之主要抗辯（如過失相抵、無損害、時效消滅、瑕疵擔保免除等）。
   - 建議我方可行之反駁或破防主張。
5. 💡 **訴訟成本效益與和解談判底線衡量**：
   - 訴訟費用負擔估算（裁判費、送達費）、可能之訴訟審級期間耗時。
   - 評估是否接受調解或和解之利益衡平建議。
6. ⚠️ **法律免責與專業委任聲明**：
   - 醒目標註：「本建議書係基於法學理論與現行實務判解之研究分析，僅供當事人理解法律程序與評估訴訟風險之學術參考，絕非向法院呈遞之正式司法訴狀。各具體個案之事實與訴訟攻防極具個殊性，於正式開啟訴訟程序時，強烈建請當事人依法委任中華民國合格執業律師進行代理或閱卷，以確保憲法保障之實質訴訟權益。」
"""
        return self._generate_verified_document(
            prompt,
            doc_label="訴訟程序策略與實務評估建議書",
            temperature=0.1,
            context_topic=question,
        )

    def verify_citations_against_dataset(self, text: str) -> Dict[str, Any]:
        """
        【事後真實性核實審計核心 (Post-Generation Grounding Audit)】：
        掃描回答中出現的所有「法規條號」與「裁判案號」，逐一與本機資料庫進行高精確比對：
        1. 修正抽取正則，嚴格過濾「如|依|按|見|參|準用|適用|照|根據|依照」等前置助詞，杜絕出現《如民法》。
        2. 精確法典比對（支援法規簡稱/別名正規化如『刑法』≡『中華民國刑法』、『憲法』≡『中華民國憲法』）。
        3. 嚴禁 Fallback 隨意抓其他法規條文（找不到標記為未收錄，絕不張冠李戴）！
        """
        from six_codes_engine import search_articles, normalize_law_name, are_equivalent_law_names

        # 1. 萃取所有法條引用
        # 排除書名號、括號與各類句讀標點符號，並在「第X條/項/款/目」後補空白，避免「憲法第8條及民法」沾黏
        clean_text_for_laws = re.sub(r'[《》「」『』【】\[\]()（）"\'\'，。；;、：:！？!?\n\r\t]+', ' ', text)
        clean_text_for_laws = re.sub(
            r'(第\s*[0-9\-]+\s*條(?:\s*之\s*[0-9]+)?(?:\s*第\s*[0-9一二三四五六七八九十]+\s*[項款目])*)',
            r'\1 ',
            clean_text_for_laws,
        )
        
        # 匹配類似：公司法第19條、民法第184條、行政訴訟法第227條
        # 嚴格過濾助詞並匹配包含 法、條例、通則、細則 等法規全稱
        raw_law_matches = re.findall(
            r'([^\s]{1,15}(?:法|條例|通則|細則|辦法|規則|規程))\s*第\s*([0-9\-]+)\s*條(?:之([0-9]+))?',
            clean_text_for_laws
        )

        verified_statutes = []
        unverified_statutes = []
        seen_statute_signatures = set()

        # 前置助詞過濾正規表達式
        prefix_clean_pat = re.compile(r'^(如|依|按|見|參|準用|適用|照|依據|依照|根據|依照現行|依現行|依據現行|現行|另依|以及|及其|及|與|另|或|並)+')

        for raw_lname, ano, sub_no in raw_law_matches:
            # 去除前綴贅字助詞
            clean_lname = prefix_clean_pat.sub('', raw_lname).strip()
            # 確保結尾為法且長度合理
            if not clean_lname or clean_lname == "法" or len(clean_lname) < 2:
                continue

            norm_lname = normalize_law_name(clean_lname)
            full_ano = f"{ano}之{sub_no}" if sub_no else ano
            sig = f"{norm_lname}_{full_ano}"
            if sig in seen_statute_signatures:
                continue
            seen_statute_signatures.add(sig)

            is_verified = False
            statute_preview = ""
            try:
                # 精確指定正規化後法典名稱，杜絕跨法典張冠李戴且支援「刑法」/「中華民國刑法」別名
                matched_arts = search_articles(full_ano, selected_law=norm_lname)
                for cand in matched_arts:
                    cand_lname = cand.get("law_name", "")
                    cand_ano = str(cand.get("article_no", ""))
                    if are_equivalent_law_names(cand_lname, clean_lname):
                        clean_cand_ano = re.sub(r'[第條\s]', '', cand_ano).replace('之', '-')
                        clean_target_ano = full_ano.replace('之', '-')
                        if clean_cand_ano == clean_target_ano:
                            is_verified = True
                            statute_preview = cand.get("content", "").strip()[:100]
                            break
            except Exception as exc:
                logger.warning("Statute verification failed for %s 第%s條: %s", clean_lname, full_ano, exc)

            statute_item = {
                "law_name": clean_lname,
                "canonical_law_name": norm_lname,
                "article_no": f"第 {full_ano} 條",
                "verified": is_verified,
                "official_preview": statute_preview
            }
            if is_verified:
                verified_statutes.append(statute_item)
            else:
                unverified_statutes.append(statute_item)

        # 2. 萃取裁判案號並以毫秒級複合索引進行實體查核 (CaseCitationVerifier)
        verified_cases = []
        unverified_cases = []
        try:
            from case_citation_verifier import get_case_verifier
            verifier = get_case_verifier()
            citations = verifier.extract_citations(text)
            seen_signatures = set()
            for cit in citations:
                sig = f"{cit.get('court')}_{cit.get('year')}_{cit.get('word')}_{cit.get('no')}"
                if sig in seen_signatures:
                    continue
                seen_signatures.add(sig)
                v_res = verifier.verify_citation(cit)
                c_item = {
                    "raw_citation": v_res.get("raw", ""),
                    "official_case_id": v_res.get("case_id") or v_res.get("raw", ""),
                    "verified": v_res.get("is_verified", False),
                    "match_details": v_res.get("holding")[:60] if v_res.get("holding") else (v_res.get("title") or "權威裁判"),
                    "external_url": v_res.get("official_url") or "https://judgment.judicial.gov.tw/FJUD/default.aspx"
                }
                if v_res.get("is_verified"):
                    verified_cases.append(c_item)
                else:
                    unverified_cases.append(c_item)
        except Exception as exc:
            logger.warning("CaseCitationVerifier failed in verify_citations_against_dataset: %s", exc)

        # 3. 產出 Markdown 審計卡片
        audit_lines = [
            "---",
            "### 🛡️ 【實時資料庫真實性核實報告 (Anti-Hallucination Grounding Audit)】",
            "*本系統已自動將回答內容引用之「法規條號」與「裁判案號」，逐一與全國現行法規庫及司法院裁判數據庫進行嚴格交叉比對：*"
        ]

        if verified_statutes or unverified_statutes:
            audit_lines.append("\n#### 📜 法規條號現行有效性檢驗：")
            for vs in verified_statutes:
                prev_snippet = f"（{vs['official_preview'][:45]}...）" if vs['official_preview'] else ""
                audit_lines.append(f"- ✅ **【官方現行法條核實】**：`《{vs['law_name']}》{vs['article_no']}` {prev_snippet}")
            for us in unverified_statutes:
                audit_lines.append(f"- ⚠️ **【條號疑義・非典型法條】**：`《{us['law_name']}》{us['article_no']}`（未在核心法典命中或法名不存在，請核實正確法規名稱）")

        if verified_cases or unverified_cases:
            audit_lines.append("\n#### 🏛️ 裁判案號與司法先例真實性檢驗：")
            for vc in verified_cases:
                audit_lines.append(f"- ✅ **【本機裁判庫正本核實】**：`{vc['official_case_id']}` ➔ [🔗 司法院正本檢索]({vc['external_url']})（收錄主題：{vc['match_details'] or '權威指標判旨'}）")
            for uc in unverified_cases:
                audit_lines.append(f"- ⚠️ **【未於本機權威大庫收錄・請謹慎核對】**：`{uc['raw_citation']}` ➔ [🔍 點此前往司法院官方查詢系統核實]({uc['external_url']})")

        audit_markdown = "\n".join(audit_lines)

        return {
            "verified_cases": verified_cases,
            "unverified_cases": unverified_cases,
            "verified_statutes": verified_statutes,
            "unverified_statutes": unverified_statutes,
            "has_unverified_case": len(unverified_cases) > 0,
            "has_unverified_statute": len(unverified_statutes) > 0,
            "audit_markdown": audit_markdown,
            "total_cases_checked": len(verified_cases) + len(unverified_cases),
            "total_statutes_checked": len(verified_statutes) + len(unverified_statutes)
        }

    def detect_question_domain(self, text: str) -> str:
        """
        根據輸入文字關鍵字，智能判斷法律領域
        """
        t = text.lower()
        if any(k in t for k in ["租屋", "房東", "房客", "租約", "押金", "修繕", "提前解約", "點交", "轉租", "搬家"]):
            return "🏠 不動產與房屋租賃 (租屋修繕、押金沒收、提前終止、買賣瑕疵)"
        elif any(k in t for k in ["車禍", "車輛", "撞到", "行車", "追撞", "過失傷害", "初判表", "肇責", "車損", "折舊", "理賠", "強制險"]):
            return "🚗 交通事故與侵權理賠 (車禍初判表、過失傷害、修車折舊、精神慰撫金)"
        elif any(k in t for k in ["老闆", "資遣", "非自願", "加班費", "開除", "解僱", "勞基法", "離職", "特休", "試用期", "職災", "薪水", "扣薪"]):
            return "💼 勞資爭議與勞動權益 (違法解僱、資遣費、加班費、職災補償、離職交接)"
        elif any(k in t for k in ["借錢", "本票", "借據", "利息", "欠錢", "還錢", "本票裁定", "支付命令", "債務", "擔保", "保證人"]):
            return "💰 金錢借貸與債權保障 (借據本票、本票裁定、支付命令、強制執行、消滅時效)"
        elif any(k in t for k in ["網購", "退貨", "猶豫期", "七天", "瑕疵", "消保法", "詐購", "退款", "買賣", "定型化"]):
            return "🛍️ 消費爭議與網路購物 (消保法7天猶豫期、定型化契約無效、商品瑕疵退換貨)"
        elif any(k in t for k in ["罵人", "公然侮辱", "誹謗", "名譽", "網路霸凌", "告人", "詐騙", "人頭帳戶", "警示帳戶", "告訴", "地檢署"]):
            return "🛡️ 刑法告訴與名譽保障 (妨害名譽、公然侮辱、誹謗、詐欺受害、警示帳戶申訴)"
        elif any(k in t for k in ["離婚", "外遇", "監護權", "親權", "扶養費", "遺產", "繼承", "特留分", "應繼分", "立遺囑", "分配"]):
            return "👨‍👩‍👧 婚姻家事與遺產繼承 (裁判離婚、子女親權監護、扶養費、遺產分配特留分)"
        elif any(k in t for k in ["漏水", "天花板", "樓上", "管委會", "管理費", "住戶", "規約", "噪音", "鄰居", "管線"]):
            return "🏢 公寓大廈與鄰里糾紛 (樓上漏水容忍修繕、噪音擾鄰、管委會規約爭議)"
        elif any(k in t for k in ["商標", "著作權", "侵權", "營業秘密", "競業禁止", "抄襲", "專利", "授權"]):
            return "📜 商業契約與智慧財產 (合約審閱修訂、商標著作侵權、營業秘密、競業禁止)"
        return "🌟 自動偵測 (全領域綜合剖析)"

    def _generate_offline_legal_fallback(self, prompt: str) -> str:
        """
        當網路不通或 API 額度耗盡時，提供權威詳盡的離線結構化法理分析指南
        """
        if "存證信函" in prompt:
            return """### 📮 中華民國郵局存證信函（標準格式範本）

**寄件人**：【發信人姓名/名稱】  
**詳細地址**：【發信人設籍或通訊地址】  
**聯絡電話**：【發信人聯絡電話】  

**收件人**：【相對人姓名/公司名稱/負責人】  
**詳細地址**：【相對人戶籍地或營業所地址】  

**副本收件人**：無（或載明：所在地鄉鎮市區調解委員會）

---

#### 【主旨】：
為依法催告台端於函到後【七】日內履行給付義務（或返還擔保金/賠償損害），逾期將依法提起訴訟追究民刑事責任，絕不寬貸，請查照辦理。

#### 【事實與說明】：
一、緣本人與台端間前於民國【OOO】年【OO】月【OO】日發生法律爭端（如簽訂房屋租賃契約/發生交通事故/成立承攬買賣關係）。
二、按中華民國現行法令明文保障人民權益，按民法及相關特別法規定，台端應負履行給付或損害賠償之法律義務。詎料經本人多次善意溝通與催請，台端迄今仍未依約給付，顯已違反誠信原則並損及本人法定權益甚鉅。
三、為免訟累並維法制，特以此存證信函再次正式催告台端，限於收受本函送達之日起【七】日內，出面與本人結清相關款項或完成履約。
四、倘若台端仍置若罔聞、逾期未見妥處，本人定將循法定程序檢具相關通訊截圖、匯款明細及單據，逕行向臺灣地方法院依法提起民事訴訟（或提出刑事告訴），並依法聲請假扣押或強制執行，屆時一切訴訟費用、法定利息及所衍生之損害賠償，悉由台端負全責。

**此致**  
【相對人姓名/公司名稱】 台照  

**發函人**：【發信人簽章】  
**中華民國 年 月 日**"""

        if "條文" in prompt or "哪一條" in prompt:
            # Dynamically generate prompt based on the specific statute mentioned by the user
            import re
            match = re.search(r"(民法|公司法|行政訴訟法|刑法|其他法規)\s*第\s*\d+\s*條", prompt)
            statute = match.group(0) if match else "相關法條"
            return f"""### 🎯 一、精準核心適用法條 (Primary Statutory Provision)
以下根據使用者所提及的具體法條（例如「{statute}」），直接引用該條文內容，說明要件與適用範圍。請勿加入與案件無關的民法或其他法典模板。

### 🧩 二、法定構成要件拆解與該當性 (Elements Analysis)
請針對上述引用的條文，說明：
1. 主體要件
2. 客觀要件
3. 主觀歸責要件
4. 損害與因果關係

### 📜 三、相關案例與法理見解
列出最高法院或大法庭相關判例，說明該條文之實務解釈與適用。"""

        if "折舊" in prompt or "資遣" in prompt or "算式" in prompt or "精算" in prompt:
            return """### 📋 一、金錢請求項目定性與法理依據 (Classification of Claims)
本案金錢請求涉及損害賠償與法定給付，其法定計算基礎如下：

### 📜 二、法院認可之法定標準與計算公式 (Statutory Formula & Standards)
1. **車輛車損折舊（定率遞減法）**：
   - 自用小客車耐用年數 5 年，年折舊率為 0.369。
   - 零件每年按前一年未折舊餘額乘以 0.369 折舊，最後殘值不得低於 10%（殘值保底）。
   - 修車之「工資」費用全額賠償，依法不予折舊。
2. **勞退新制資遣費（勞工退休金條例第12條）**：
   - 每滿 1 年發給 0.5 個月平均工資，未滿 1 年以比例計算。
   - 最高發給 6 個月平均工資為限。
3. **預告期間工資（勞基法第16條）**：
   - 年資滿 3 個月未滿 1 年：10 日工資。
   - 年資滿 1 年未滿 3 年：20 日工資。
   - 年資滿 3 年以上：30 日工資。

### 🧮 三、精算步驟示範與結果總結
- 依上述法定公式代入實際數字即可得出精確得請求賠償或給付金額。"""

        # 通用六大維度離線指南
        domain = self.detect_question_domain(prompt)
        return f"""### 🎯 一、案件法律關係定性與爭端核心 (Legal Characterization)
本件諮詢案件涉及【{domain}】之法律權利義務關係。當事人間首應釐清究竟係屬民法上之契約不履行（違約責任）、侵權行為損害賠償、抑或構成刑事特別責任，並確認有無合法解除、終止或抗辯之事由。

### 📜 二、適用法律條文依據與實務見解 (Applicable Laws & Precedents)
1. **實體法請求權核心**：依據本案事實或爭點涉及之專屬法典與具體法規明文規定（例如專屬商事法規、刑事法規、行政法規或民事實體法條，嚴格禁止無關套話）。
2. **法律效果判定**：需檢驗法定要件是否具備（如故意過失、損害發生、相當因果關係），並遵循民法誠實信用原則（民法第 148 條）。

### ⚖️ 三、權利主張、法律效果與抗辯評估 (Claims, Rights & Defenses)
- 權利人依法得行使返還財物、解除契約、損害賠償或履行給付之請求。
- 相對人如主張抗辯，須證明有不可歸責事由、已依債之本旨清償、或罹於法定消滅時效。

### 📋 四、關鍵證據清單與舉證責任 (Evidence & Burden of Proof)
1. 當事人間之書面協議、契約正本或電子紀錄。
2. 匯款證明、收據、發票或交付憑證。
3. 通訊軟體對話紀錄、電子郵件紀錄（需完整保存時間戳記與上下文）。
4. 第三者證人、公務機關函文或警察/公所處理紀錄。

### 🚀 五、實務救濟程序與分階段行動指南 (Action Roadmap & Remedies)
1. **階段一：蒐證與正式書面催告**：寄發郵局存證信函，載明事實、法律條文及履行期限（通常為文到 7 至 10 日）。
2. **階段二：調解委員會調解**：向各鄉鎮市區調解委員會聲請調解，調解成立經法院核定後與確定判決具同一效力。
3. **階段三：民事訴訟或非訟督促程序**：向法院聲請發支付命令（若債務人未於 20 日內異議即具執行力）或提起民事訴訟。

### ⏳ 六、法定期限、時效警示與自律提醒 (Statute of Limitations & Crucial Deadlines)
- 一般民事債權消滅時效為 **15 年**（民法第 125 條）；侵權行為損害賠償時效為 **2 年/10 年**（民法第 197 條）；短期給付（如利息、租金）為 **5 年**（民法第 126 條）。
- *免責聲明：本意見為法學實務分析原則指引，具體個案請依完整契約與事證委請專業律師辦理。*
"""
