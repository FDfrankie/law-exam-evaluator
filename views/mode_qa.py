# -*- coding: utf-8 -*-
"""Mode view module extracted from app.py: mode_qa."""
from __future__ import annotations
import html, json, logging, os, re, shutil, sqlite3, subprocess, sys, threading, time, urllib.parse, uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import pandas as pd
import streamlit as st
logger = logging.getLogger(__name__)

def render(ctx: Dict[str, Any]) -> None:
    LEGAL_CONSULTATION_DOMAINS = ctx.get("LEGAL_CONSULTATION_DOMAINS")
    LegalQAEngine = ctx.get("LegalQAEngine")
    M5_SUB_HOT_SEARCH = ctx.get("M5_SUB_HOT_SEARCH")
    MODE_SEARCH = ctx.get("MODE_SEARCH")
    MODE_SIX_CODES = ctx.get("MODE_SIX_CODES")
    OUTPUT_MODES = ctx.get("OUTPUT_MODES")
    QUERY_TYPES = ctx.get("QUERY_TYPES")
    USER_STANDPOINTS = ctx.get("USER_STANDPOINTS")
    calculate_excessive_interest_and_penalty = ctx.get("calculate_excessive_interest_and_penalty")
    calculate_inheritance_shares = ctx.get("calculate_inheritance_shares")
    calculate_marital_property_division = ctx.get("calculate_marital_property_division")
    calculate_occupational_accident_compensation = ctx.get("calculate_occupational_accident_compensation")
    calculate_personal_injury_damages = ctx.get("calculate_personal_injury_damages")
    calculate_severance_pay = ctx.get("calculate_severance_pay")
    calculate_statutory_interest = ctx.get("calculate_statutory_interest")
    calculate_vehicle_depreciation = ctx.get("calculate_vehicle_depreciation")
    export_legal_notice_docx = ctx.get("export_legal_notice_docx")
    export_legal_notice_pdf = ctx.get("export_legal_notice_pdf")
    export_litigation_advice_docx = ctx.get("export_litigation_advice_docx")
    export_litigation_advice_pdf = ctx.get("export_litigation_advice_pdf")
    export_mediation_pdf = ctx.get("export_mediation_pdf")
    navigate_to = ctx.get("navigate_to")
    render_citation_quick_cards = ctx.get("render_citation_quick_cards")
    set_pending_widget_value = ctx.get("set_pending_widget_value")
    sync_pending_widget_keys = ctx.get("sync_pending_widget_keys")

    st.markdown("""<div style="text-align: center; margin-top: 5px; margin-bottom: 20px;">
    <h1 style="font-size: 2.2rem; margin-bottom: 6px;">🔍 司律與實務法學萬能檢索樞紐</h1>
    <p style="color: #555; font-size: 1.05rem; margin-bottom: 0;">專為本專案特化之全能法學檢索系統：單一搜尋欄支援法條定位（這情況適用哪一條？）、爭點論辯、例題金錢精算或生活法律爭議</p>
    </div>""", unsafe_allow_html=True)


    # 1. 專屬特化單一整體搜尋欄
    sync_pending_widget_keys(["txt_unified_law_search"])
    if "txt_unified_law_search" not in st.session_state:
        st.session_state["txt_unified_law_search"] = st.session_state.get("current_qa_question_input", "")
    col_search_box, col_search_act = st.columns([4.2, 1.2])
    with col_search_box:
        user_question = st.text_area(
            "請輸入欲搜尋之法律問題、條文疑義、爭點或計算例題：",
            height=95,
            placeholder="🔍 例如：\n1. 把別人的油漆塗在自己車上是民法哪一條？所有權歸誰？\n2. 借名登記出名人擅自出賣不動產之效力？實務與學說見解為何？\n3. 車齡2年8個月車禍零件14萬工資6萬，依定率遞減法折舊應賠償多少？\n4. 房東藉故扣留2個月押金不退還，我該如何合法要回？",
            key="txt_unified_law_search",
            label_visibility="collapsed"
        )
    with col_search_act:
        btn_start_qa = st.button("🔍 啟動全能法學檢索", type="primary", width="stretch", key="btn_run_legal_qa")
        if st.button("✖️ 清除搜尋", width="stretch", key="btn_clear_legal_qa"):
            st.session_state.pop("current_qa_result", None)
            st.session_state.pop("current_qa_question_input", None)
            st.session_state.pop("qa_conversation_history", None)
            st.session_state.pop("qa_generated_notice", None)
            st.session_state.pop("qa_generated_mediation", None)
            set_pending_widget_value("txt_unified_law_search", "")
            st.rerun()


    # 快捷檢索意圖分類標籤 (預設全自動偵測，亦可手動快切)
    cur_qt = st.session_state.get("rad_qa_query_type", QUERY_TYPES[0])
    cur_qt_idx = QUERY_TYPES.index(cur_qt) if cur_qt in QUERY_TYPES else 0
    qa_query_type = st.radio(
        "檢索意圖標籤：",
        QUERY_TYPES,
        horizontal=True,
        index=cur_qt_idx,
        key="rad_qa_query_type",
        label_visibility="collapsed"
    )


    # 🌟 人性化體驗升級：生活與實務高頻情境一鍵帶入
    st.markdown("**💡 常見實務情境範例（點擊一鍵帶入問題）**：")
    c_q1, c_q2, c_q3, c_q4, c_q5 = st.columns(5)
    sample_scenarios = [
        ("車齡2年8個月自用小客車發生車禍，修復工資6萬元、零件費用14萬元，依定率遞減法折舊應賠償多少？", "🚘 車輛折舊試算"),
        ("房東於租約到期後藉故屋況瑕疵苛扣2個月押金不還，承租人該如何依租賃條例合法要回？請草擬存證信函。", "🏠 租賃押金自救"),
        ("借名登記出名人擅自出賣登記於其名下之不動產給第三人，其處分效力如何？最高法院 106 年度第 3 次民事庭會議決議見解為何？", "🏷️ 借名登記爭點"),
        ("把別人的油漆塗在自己汽車上，依民法添附規定所有權歸誰？何人應向何人為償金請求？", "🎨 動產添附歸屬"),
        ("雇主以業務緊縮為由預告解雇勞工，勞工工作滿3年6個月，法定資遣費及預告工資應如何計算？", "💼 資遣費精算")
    ]
    for q_col, (s_txt, s_lbl) in zip([c_q1, c_q2, c_q3, c_q4, c_q5], sample_scenarios):
        with q_col:
            if st.button(s_lbl, key=f"btn_hot_qa_{s_lbl}", width="stretch"):
                st.session_state["current_qa_question_input"] = s_txt
                set_pending_widget_value("txt_unified_law_search", s_txt)
                st.rerun()

    # 2. 原本那個功能也不錯可以保留 (保留在優雅收合的進階設定與專屬精算工具箱中)
    if st.toggle("⚙️ 展開進階設定與專用金錢精算工具箱 (領域自選・立場選擇・輸出規格・五大多功能試算機)", value=False, key="tgl_qa_adv_calc_box"):
        st.markdown("##### 🎯 諮詢立場與報告規格設定：")
        col_q1, col_q2, col_q3 = st.columns([1.5, 1.2, 1.3])
        with col_q1:
            qa_domain = st.selectbox(
                "法律範疇分類（可自選或交由系統自動辨識）：",
                LEGAL_CONSULTATION_DOMAINS,
                index=0,
                key="sel_qa_domain"
            )
        with col_q2:
            qa_standpoint = st.selectbox(
                "諮詢立場與評估角度：",
                USER_STANDPOINTS,
                index=0,
                key="sel_qa_standpoint"
            )
        with col_q3:
            qa_output_mode = st.selectbox(
                "諮詢報告架構模式：",
                OUTPUT_MODES,
                index=0,
                key="sel_qa_output_mode"
            )


        st.divider()
        st.markdown("##### 🧮 專用法律金錢精算機（純 Python 零誤差精算法定公式，亦可點擊帶入上方搜尋欄進行 AI 深度剖析）：")
        calc_tab1, calc_tab2, calc_tab3, calc_tab4, calc_tab5, calc_tab6, calc_tab7, calc_tab8 = st.tabs([
            "🚗 車損零件折舊",
            "🩹 人身侵權霍夫曼",
            "💼 勞退新制資遣費",
            "🏭 勞基職災補償抵充",
            "👨‍👩‍👧 夫妻剩餘財產",
            "📜 遺產應繼與特留分",
            "💰 法定遲延利息",
            "⚖️ 約定利率與違約金"
        ])


        with calc_tab1:
            st.caption("依行政院固定資產耐用年數表與最高法院77年度第九次民事庭會議決議：工資全額賠償不折舊，零件依法折舊，殘值底線不低於取得原價10%。")
            cv_c1, cv_c2, cv_c3 = st.columns(3)
            with cv_c1:
                calc_v_part = st.number_input("零件維修費 (元)：", min_value=0.0, value=120000.0, step=1000.0, key="num_c_v_part")
            with cv_c2:
                calc_v_labor = st.number_input("工資板烤費 (元)：", min_value=0.0, value=40000.0, step=1000.0, key="num_c_v_labor")
            with cv_c3:
                calc_v_type = st.selectbox("車輛種類與耐用年數：", [
                    "自用小客車 (耐用年數5年，年折舊率 0.369)",
                    "營業小客車/計程車 (耐用年數4年，年折舊率 0.438)",
                    "機車 (耐用年數3年，年折舊率 0.536)",
                    "貨車 (耐用年數4年，年折舊率 0.438)"
                ], key="sel_c_v_type")


            cv_c4, cv_c5, cv_c6 = st.columns(3)
            with cv_c4:
                calc_v_years = st.number_input("出廠車齡（滿幾年）：", min_value=0, max_value=30, value=2, key="num_c_v_years")
            with cv_c5:
                calc_v_months = st.number_input("畸零月數（幾個月）：", min_value=0, max_value=11, value=6, key="num_c_v_months")
            with cv_c6:
                calc_v_method = st.selectbox("折舊計算方式：", [
                    "定率遞減法 (每年折舊率計算，殘值底線 10%)",
                    "平均法 (直線法，每年平均折舊)"
                ], key="sel_c_v_method")


            calc_v_neg = st.slider("我方過失相抵比例 (%)：", min_value=0, max_value=100, value=0, key="sli_c_v_neg")


            btn_run_v, btn_pass_v = st.columns([1, 1])
            with btn_run_v:
                if st.button("🧮 立即精算車損折舊", width="stretch", key="btn_calc_vehicle_run"):
                    res_v = calculate_vehicle_depreciation(
                        part_cost=calc_v_part,
                        labor_cost=calc_v_labor,
                        age_years=int(calc_v_years),
                        age_months=int(calc_v_months),
                        vehicle_type=calc_v_type,
                        method=calc_v_method,
                        comparative_negligence_pct=calc_v_neg
                    )
                    st.session_state["calc_v_result"] = res_v
            with btn_pass_v:
                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_v_search"):
                    _q_v = f"車輛車損賠償精算案例：車輛種類為【{calc_v_type.split(' ')[0]}】，車齡【{calc_v_years} 年 {calc_v_months} 個月】，維修支出：更換新零件 NT${calc_v_part:,.0f} 元，工資 NT${calc_v_labor:,.0f} 元，我方過失責任比例為 {calc_v_neg}%。請依【{calc_v_method.split(' ')[0]}】折舊計算，拆解得請求之損害賠償總金額與法理要件。"
                    st.session_state["current_qa_question_input"] = _q_v
                    set_pending_widget_value("txt_unified_law_search", _q_v)
                    st.session_state["qa_auto_run_trigger"] = True
                    st.rerun()


            if "calc_v_result" in st.session_state:
                vr = st.session_state["calc_v_result"]
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("零件折舊後殘值", f"NT${vr['part_final_value']:,.0f}")
                m2.metric("工資不折舊", f"NT${vr['labor_cost']:,.0f}")
                m3.metric("折舊前損害總額", f"NT${(vr['part_original'] + vr['labor_cost']):,.0f}")
                m4.metric("最終應獲賠金額", f"NT${vr['final_award']:,.0f}", delta=f"-NT${vr['part_depreciation_total']:,.0f} (折舊)")
                with st.expander("🔍 查看詳細計算步驟與法院折舊明細", expanded=True):
                    for step in vr["steps"]:
                        st.write(f"- {step}")
                    st.caption(f"**法律依據**：{vr['legal_basis']}")


        with calc_tab2:
            st.caption("依民法第 191-2、193、195 條、最高法院 94 年度台上字第 1543 號判決（親屬看護比照常情）及司法院標準單利霍夫曼係數（年息 5% 扣除中間利息）精算人身侵權賠償。")
            pi_c1, pi_c2, pi_c3 = st.columns(3)
            with pi_c1:
                c_pi_med = st.number_input("實支醫療/輔具費用 (元)：", min_value=0.0, value=65000.0, step=5000.0, key="num_c_pi_med")
            with pi_c2:
                c_pi_care_days = st.number_input("需專人全日看護日數 (天)：", min_value=0, max_value=3650, value=30, key="num_c_pi_care_days")
            with pi_c3:
                c_pi_daily_care = st.number_input("每日看護費行情 (元)：", min_value=0.0, value=2200.0, step=100.0, key="num_c_pi_daily_care")


            pi_c4, pi_c5, pi_c6 = st.columns(3)
            with pi_c4:
                c_pi_wage = st.number_input("被害人受害前平均月薪 (元)：", min_value=0.0, value=45000.0, step=1000.0, key="num_c_pi_wage")
            with pi_c5:
                c_pi_lost_m = st.number_input("醫療休養不能工作月數：", min_value=0.0, max_value=60.0, value=3.0, step=0.5, key="num_c_pi_lost_m")
            with pi_c6:
                c_pi_age = st.number_input("被害人案發年齡 (歲)：", min_value=1, max_value=99, value=35, key="num_c_pi_age")


            pi_c7, pi_c8, pi_c9 = st.columns(3)
            with pi_c7:
                c_pi_dis_lvl = st.selectbox("勞工保險失能等級 (減損比例)：", [
                    "0級：無永久失能 (0%)",
                    "1級：全殘 (100%)", "2級：全殘 (100%)", "3級：全殘 (100%)",
                    "4級：重度失能 (92.28%)", "5級：重度失能 (84.59%)", "6級：中重度 (76.90%)",
                    "7級：顯著障害 (69.21%)", "8級：中度障害 (61.52%)", "9級：輕中度 (53.83%)",
                    "10級：輕度障害 (46.14%)", "11級：輕微失能 (38.45%)", "12級：輕微失能 (30.76%)",
                    "13級：局部失能 (23.07%)", "14級：局部失能 (15.38%)", "15級：輕微局部 (7.69%)"
                ], index=7, key="sel_c_pi_dis_lvl")
            with pi_c8:
                c_pi_pain = st.number_input("精神慰撫金請求額 (元)：", min_value=0.0, value=300000.0, step=50000.0, key="num_c_pi_pain")
            with pi_c9:
                c_pi_ins = st.number_input("強制責任險已獲理賠 (元)：", min_value=0.0, value=50000.0, step=10000.0, key="num_c_pi_ins")


            c_pi_neg = st.slider("被害人與有過失責任比例 (%)：", min_value=0, max_value=100, value=0, key="sli_c_pi_neg")


            lvl_num = 0 if str(c_pi_dis_lvl).startswith("0級") else int(str(c_pi_dis_lvl).split("級")[0])


            btn_run_pi, btn_pass_pi = st.columns([1, 1])
            with btn_run_pi:
                if st.button("🧮 立即精算人身侵權霍夫曼賠償", width="stretch", key="btn_calc_pi_run"):
                    res_pi = calculate_personal_injury_damages(
                        medical_cost=c_pi_med,
                        care_days=int(c_pi_care_days),
                        daily_care_rate=c_pi_daily_care,
                        lost_work_months=c_pi_lost_m,
                        monthly_wage=c_pi_wage,
                        victim_age=int(c_pi_age),
                        retirement_age=65,
                        disability_level=lvl_num,
                        pain_suffering_amount=c_pi_pain,
                        comparative_negligence_pct=c_pi_neg,
                        insurance_paid=c_pi_ins
                    )
                    st.session_state["calc_pi_result"] = res_pi
            with btn_pass_pi:
                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_pi_search"):
                    _q_pi = f"人身傷害侵權賠償案例：被害人現年 {c_pi_age} 歲，受害前月薪 NT${c_pi_wage:,.0f}，支出醫療費 NT${c_pi_med:,.0f}，需專人看護 {c_pi_care_days} 日（每日行情 NT${c_pi_daily_care:,.0f}），醫療休養 {c_pi_lost_m} 個月，經醫院評定為【{c_pi_dis_lvl}】，請求精神慰撫金 NT${c_pi_pain:,.0f}。請依民法第191-2、193、195條與司法院霍夫曼扣除中間利息公式，試算賠償清單與實務勝算。"
                    st.session_state["current_qa_question_input"] = _q_pi
                    set_pending_widget_value("txt_unified_law_search", _q_pi)
                    st.session_state["qa_auto_run_trigger"] = True
                    st.rerun()


            if "calc_pi_result" in st.session_state:
                pir = st.session_state["calc_pi_result"]
                pim1, pim2, pim3, pim4 = st.columns(4)
                pim1.metric("勞損總額 (霍夫曼)", f"NT${pir['labor_loss_cost']:,.0f}", help=f"係數 {pir['hoffman_factor']:.4f}")
                pim2.metric("看護與休養損失", f"NT${(pir['care_cost'] + pir['lost_work_cost']):,.0f}")
                pim3.metric("過失相抵前總計", f"NT${pir['subtotal']:,.0f}")
                pim4.metric("最終應獲賠金額", f"NT${pir['final_award']:,.0f}", delta=f"過失扣減 {pir['comparative_negligence_pct']}%")
                with st.expander("🔍 查看詳細精算公式步驟與司法院依據", expanded=True):
                    for s in pir["steps"]:
                        st.write(f"- {s}")
                    st.caption(f"**法律依據**：{pir['legal_basis']}")


        with calc_tab3:
            st.caption("依勞工退休金條例第 12 條（勞退新制）每滿 1 年發給 0.5 個月平均工資，未滿 1 年以比例計，最高 6 個月為限；及勞動基準法第 16 條預告期間工資。")
            cs_c1, cs_c2 = st.columns(2)
            with cs_c1:
                calc_s_wage = st.number_input("月平均工資 (元)：", min_value=0.0, value=65000.0, step=1000.0, key="num_c_s_wage")
            with cs_c2:
                calc_s_notice = st.checkbox("雇主是否已依法給足預告期？（若未給足依法應給付預告工資）", value=False, key="chk_c_s_notice")
            cs_c3, cs_c4, cs_c5 = st.columns(3)
            with cs_c3:
                calc_s_years = st.number_input("工作年資（滿幾年）：", min_value=0, max_value=50, value=3, key="num_c_s_years")
            with cs_c4:
                calc_s_months = st.number_input("畸零月數：", min_value=0, max_value=11, value=7, key="num_c_s_months")
            with cs_c5:
                calc_s_days = st.number_input("畸零天數：", min_value=0, max_value=30, value=15, key="num_c_s_days")


            btn_run_s, btn_pass_s = st.columns([1, 1])
            with btn_run_s:
                if st.button("🧮 立即精算資遣費與預告工資", width="stretch", key="btn_calc_sev_run"):
                    res_s = calculate_severance_pay(
                        monthly_wage=calc_s_wage,
                        years=int(calc_s_years),
                        months=int(calc_s_months),
                        days=int(calc_s_days),
                        has_advance_notice=calc_s_notice
                    )
                    st.session_state["calc_s_result"] = res_s
            with btn_pass_s:
                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_s_search"):
                    _q_s = f"勞工資遣費與預告工資精算案例：勞工月平均工資 NT${calc_s_wage:,.0f} 元，總年資【{calc_s_years} 年 {calc_s_months} 個月 {calc_s_days} 天】，雇主無預警終止勞動契約（{'已給預告期' if calc_s_notice else '未給預告期'}）。請依勞工退休金條例第12條與勞基法第16、17條，精算勞工依法應得之資遣費、預告工資及救濟途徑。"
                    st.session_state["current_qa_question_input"] = _q_s
                    set_pending_widget_value("txt_unified_law_search", _q_s)
                    st.session_state["qa_auto_run_trigger"] = True
                    st.rerun()


            if "calc_s_result" in st.session_state:
                sr = st.session_state["calc_s_result"]
                sm1, sm2, sm3, sm4 = st.columns(4)
                sm1.metric("新制資遣基數", f"{sr['capped_factor']:.3f} 個月")
                sm2.metric("新制資遣費", f"NT${sr['severance_amount']:,.0f}")
                sm3.metric("預告期工資", f"NT${sr['notice_pay']:,.0f}", help=f"法定預告期 {sr['notice_days']} 日")
                sm4.metric("合計應給付總額", f"NT${sr['total_due']:,.0f}")
                st.caption(f"**年資計算**：{sr['tenure_str']} ｜ **法條依據**：{sr['legal_basis']}")


        with calc_tab4:
            st.caption("依勞動基準法第 59 條職業災害補償規定：雇主負無過失之醫療費用、原領工資補償、失能與死亡補償責任；並依第 59 條但書由勞保局職災保險給付全額抵充。")
            occ_c1, occ_c2, occ_c3 = st.columns(3)
            with occ_c1:
                c_occ_med = st.number_input("必需醫療支出補償 (元)：", min_value=0.0, value=30000.0, step=5000.0, key="num_c_occ_med")
            with occ_c2:
                c_occ_wage = st.number_input("勞工原領月工資 (元)：", min_value=0.0, value=48000.0, step=1000.0, key="num_c_occ_wage")
            with occ_c3:
                c_occ_incap_m = st.number_input("醫療中不能工作月數：", min_value=0.0, max_value=60.0, value=6.0, step=0.5, key="num_c_occ_incap_m")


            occ_c4, occ_c5, occ_c6 = st.columns(3)
            with occ_c4:
                c_occ_dis_days = st.number_input("勞保失能給付標準日數 (日)：", min_value=0, max_value=1200, value=440, help="例如失能第7級為440日、第1級為1200日", key="num_c_occ_dis_days")
            with occ_c5:
                c_occ_death = st.checkbox("是否為罹難不幸死亡？（喪葬5個月+死亡40個月）", value=False, key="chk_c_occ_death")
            with occ_c6:
                c_occ_ins = st.number_input("勞保局已給付職災保險金額 (元)：", min_value=0.0, value=300000.0, step=20000.0, key="num_c_occ_ins")


            btn_run_occ, btn_pass_occ = st.columns([1, 1])
            with btn_run_occ:
                if st.button("🧮 立即精算職災補償與雇主責任", width="stretch", key="btn_calc_occ_run"):
                    res_occ = calculate_occupational_accident_compensation(
                        medical_cost=c_occ_med,
                        incapacity_months=c_occ_incap_m,
                        monthly_wage=c_occ_wage,
                        disability_days=0 if c_occ_death else int(c_occ_dis_days),
                        is_death=c_occ_death,
                        labor_insurance_payout=c_occ_ins
                    )
                    st.session_state["calc_occ_result"] = res_occ
            with btn_pass_occ:
                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_occ_search"):
                    _occ_status_txt = "勞工不幸罹難死亡（請求喪葬費 5 個月及死亡補償 40 個月）" if c_occ_death else f"勞保失能給付標準 {c_occ_dis_days} 日"
                    _q_occ = f"勞基法第59條職業災害雇主補償責任案例：勞工原領月工資 NT${c_occ_wage:,.0f} 元，醫療不能工作 {c_occ_incap_m} 個月，醫療費 NT${c_occ_med:,.0f}，{_occ_status_txt}，勞保局已理賠 NT${c_occ_ins:,.0f}。請依勞基法第59條第1款至第4款及但書抵充規定，精算雇主實質尚須給付之差額與勞資權利義務。"
                    st.session_state["current_qa_question_input"] = _q_occ
                    set_pending_widget_value("txt_unified_law_search", _q_occ)
                    st.session_state["qa_auto_run_trigger"] = True
                    st.rerun()


            if "calc_occ_result" in st.session_state:
                occr = st.session_state["calc_occ_result"]
                ocm1, ocm2, ocm3, ocm4 = st.columns(4)
                ocm1.metric("原領工資補償", f"NT${occr['wage_compensation']:,.0f}")
                ocm2.metric("失能/死亡與喪葬補償", f"NT${(occr['disability_compensation'] + occr['death_compensation'] + occr.get('funeral_compensation', 0.0)):,.0f}")
                ocm3.metric("法定補償總額", f"NT${occr['statutory_total']:,.0f}")
                ocm4.metric("雇主實質應給付", f"NT${occr['employer_payable']:,.0f}", delta=f"-NT${occr['labor_insurance_offset']:,.0f} (勞保抵充)")
                with st.expander("🔍 查看詳細計算步驟與勞動部法理", expanded=True):
                    for stp in occr["steps"]:
                        st.write(f"- {stp}")
                    st.caption(f"**法律依據**：{occr['legal_basis']}")


        with calc_tab5:
            st.caption("民法第 1030 條之 1 法定財產制剩餘財產分配：婚後現存財產扣除婚後負債，並扣除因繼承、無償取得之財產與慰撫金後，計算雙方差額並平均分配。")
            cm_col1, cm_col2 = st.columns(2)
            with cm_col1:
                st.markdown("**【夫 (先生) 財產與負債】**")
                calc_h_assets = st.number_input("夫婚後現存財產總額 (元)：", min_value=0.0, value=8000000.0, step=100000.0, key="num_c_h_a")
                calc_h_debts = st.number_input("夫婚後所負債務總額 (元)：", min_value=0.0, value=2000000.0, step=100000.0, key="num_c_h_d")
                calc_h_exempt = st.number_input("夫因繼承/無償贈與/慰撫金取得 (元)：", min_value=0.0, value=1000000.0, step=50000.0, key="num_c_h_e")
            with cm_col2:
                st.markdown("**【妻 (太太) 財產與負債】**")
                calc_w_assets = st.number_input("妻婚後現存財產總額 (元)：", min_value=0.0, value=3000000.0, step=100000.0, key="num_c_w_a")
                calc_w_debts = st.number_input("妻婚後所負債務總額 (元)：", min_value=0.0, value=500000.0, step=50000.0, key="num_c_w_d")
                calc_w_exempt = st.number_input("妻因繼承/無償贈與/慰撫金取得 (元)：", min_value=0.0, value=0.0, step=50000.0, key="num_c_w_e")


            btn_run_m, btn_pass_m = st.columns([1, 1])
            with btn_run_m:
                if st.button("🧮 立即精算剩餘財產分配額", width="stretch", key="btn_calc_mar_run"):
                    res_m = calculate_marital_property_division(
                        husband_assets=calc_h_assets,
                        husband_debts=calc_h_debts,
                        husband_exempt=calc_h_exempt,
                        wife_assets=calc_w_assets,
                        wife_debts=calc_w_debts,
                        wife_exempt=calc_w_exempt
                    )
                    st.session_state["calc_m_result"] = res_m
            with btn_pass_m:
                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_m_search"):
                    _q_m = f"夫妻剩餘財產分配案例：夫婚後財產 NT${calc_h_assets:,.0f}，負債 NT${calc_h_debts:,.0f}，無償取得 NT${calc_h_exempt:,.0f}；妻婚後財產 NT${calc_w_assets:,.0f}，負債 NT${calc_w_debts:,.0f}，無償取得 NT${calc_w_exempt:,.0f}。請依民法第1030條之1分析雙方淨財產、差額分配金額、時效與抗辯事由。"
                    st.session_state["current_qa_question_input"] = _q_m
                    set_pending_widget_value("txt_unified_law_search", _q_m)
                    st.session_state["qa_auto_run_trigger"] = True
                    st.rerun()


            if "calc_m_result" in st.session_state:
                mr = st.session_state["calc_m_result"]
                mm1, mm2, mm3 = st.columns(3)
                mm1.metric("夫婚後淨財產", f"NT${mr['husband_net']:,.0f}")
                mm2.metric("妻婚後淨財產", f"NT${mr['wife_net']:,.0f}")
                mm3.metric("雙方差額", f"NT${mr['difference']:,.0f}")
                if float(mr.get("transfer_amount", 0) or 0) <= 0:
                    st.info("⚖️ 分配結論：雙方婚後淨財產相等，無剩餘財產差額可資分配（NT$0 元）。")
                else:
                    st.success(f"⚖️ 分配結論：由 **{mr['giver']}** 給付 **{mr['receiver']}** 剩餘財產差額半數 **NT${mr['transfer_amount']:,.0f}** 元！")


        with calc_tab6:
            st.caption("民法第 1138、1144 條法定應繼分與第 1223 條特留分精算。")
            ci_c1, ci_c2, ci_c3 = st.columns(3)
            with ci_c1:
                calc_i_estate = st.number_input("被繼承人遺產總淨額 (元)：", min_value=0.0, value=12000000.0, step=100000.0, key="num_c_i_estate")
            with ci_c2:
                calc_i_spouse = st.checkbox("配偶是否在世為共同繼承人？", value=True, key="chk_c_i_spouse")
            with ci_c3:
                calc_i_order = st.selectbox("其他順序繼承人血親類別：", [
                    "第一順序：子女 (直系血親卑親屬)",
                    "第二順序：父母",
                    "第三順序：兄弟姊妹",
                    "第四順序：祖父母",
                    "無其他順序血親繼承人 (僅配偶單獨繼承)"
                ], key="sel_c_i_order")


            calc_i_count = st.number_input("該順序血親繼承人人數（人）：", min_value=0, max_value=20, value=3, key="num_c_i_count")


            btn_run_i, btn_pass_i = st.columns([1, 1])
            with btn_run_i:
                if st.button("🧮 立即精算應繼分與特留分", width="stretch", key="btn_calc_inh_run"):
                    order_idx = 1
                    if "第二順序" in calc_i_order: order_idx = 2
                    elif "第三順序" in calc_i_order: order_idx = 3
                    elif "第四順序" in calc_i_order: order_idx = 4
                    elif "無其他" in calc_i_order: order_idx = 0
                    res_i = calculate_inheritance_shares(
                        estate_total=calc_i_estate,
                        has_spouse=calc_i_spouse,
                        order=order_idx,
                        heir_count=int(calc_i_count)
                    )
                    st.session_state["calc_i_result"] = res_i
            with btn_pass_i:
                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_i_search"):
                    _q_i = f"遺產繼承應繼分與特留分例題：被繼承人遺留遺產總額 NT${calc_i_estate:,.0f} 元，繼承人有配偶（{'有' if calc_i_spouse else '無'}）以及【{calc_i_order.split('：', 1)[1] if '：' in calc_i_order else calc_i_order}】共 {calc_i_count} 人。請依民法第1138、1144與1223條，逐一計算各繼承人之應繼分比例、金額與特留分扣減原則。"
                    st.session_state["current_qa_question_input"] = _q_i
                    set_pending_widget_value("txt_unified_law_search", _q_i)
                    st.session_state["qa_auto_run_trigger"] = True
                    st.rerun()


            if "calc_i_result" in st.session_state:
                ir = st.session_state["calc_i_result"]
                st.markdown("##### 📊 各繼承人應繼分與特留分試算分配清單：")
                i_rows = []
                for h in ir["heirs_summary"]:
                    i_rows.append({
                        "繼承人身分": h["role"],
                        "法定應繼分比例": h["fraction"],
                        "應繼分金額 (NT$)": f"{h['amount']:,.0f}",
                        "法定特留分金額 (NT$)": f"{h['reserved']:,.0f}",
                        "法律註記": h["note"]
                    })
                st.table(i_rows)
                st.caption(f"**法律依據**：{ir['legal_basis']}")


        with calc_tab7:
            st.caption("民法第 203 條：應付利息之債務，其利率未經約定，亦無法律可據者，週年利率為百分之五。")
            cnt_c1, cnt_c2, cnt_c3 = st.columns(3)
            with cnt_c1:
                calc_n_p = st.number_input("請求本金金額 (元)：", min_value=0.0, value=500000.0, step=10000.0, key="num_c_n_p")
            with cnt_c2:
                calc_n_d = st.number_input("經過天數（日）：", min_value=1, max_value=3650, value=180, key="num_c_n_d")
            with cnt_c3:
                calc_n_r = st.number_input("週年利率 (%)：", min_value=0.1, max_value=20.0, value=5.0, step=0.5, key="num_c_n_r")


            btn_run_int, btn_pass_int = st.columns([1, 1])
            with btn_run_int:
                if st.button("🧮 立即精算遲延利息", width="stretch", key="btn_calc_int_run"):
                    res_int = calculate_statutory_interest(
                        principal=calc_n_p,
                        days=int(calc_n_d),
                        annual_rate_pct=calc_n_r
                    )
                    st.session_state["calc_int_result"] = res_int
            with btn_pass_int:
                if st.button("📝 帶入上方搜尋欄進行法理剖析", width="stretch", key="btn_apply_int_search"):
                    _q_int = f"法定遲延利息試算案例：本金 NT${calc_n_p:,.0f} 元，經過 {int(calc_n_d)} 日，年利率 {calc_n_r}%。請依民法第203條及第233條分析法定遲延利息計算、起算日與請求權基礎。"
                    st.session_state["current_qa_question_input"] = _q_int
                    set_pending_widget_value("txt_unified_law_search", _q_int)
                    st.session_state["qa_auto_run_trigger"] = True
                    st.rerun()
            if "calc_int_result" in st.session_state:
                res_int = st.session_state["calc_int_result"]
                im1, im2, im3 = st.columns(3)
                im1.metric("請求本金", f"NT${res_int['principal']:,.0f}")
                im2.metric("法定利息金額", f"NT${res_int['interest_amount']:,.0f}", delta=f"{res_int['days']} 天")
                im3.metric("本利和總額", f"NT${res_int['total_amount']:,.0f}")


        with calc_tab8:
            st.caption("現行民法第 205 條（110 年 7 月 20 日施行）：約定最高利率週年 16%，超過部分之約定自始無效；及民法第 252 條約定違約金過高之法院職權酌減審查。")
            ex_c1, ex_c2 = st.columns(2)
            with ex_c1:
                c_ex_p = st.number_input("借款本金 (元)：", min_value=0.0, value=1000000.0, step=50000.0, key="num_c_ex_p")
                c_ex_days = st.number_input("約定借貸期 (天)：", min_value=1, max_value=3650, value=365, key="num_c_ex_days")
            with ex_c2:
                c_ex_rate = st.number_input("契約約定週年利率 (%)：", min_value=0.0, max_value=100.0, value=24.0, step=0.5, key="num_c_ex_rate")
                c_ex_pen = st.number_input("契約約定違約金金額 (元)：", min_value=0.0, value=200000.0, step=10000.0, key="num_c_ex_pen")


            btn_run_ex, btn_pass_ex = st.columns([1, 1])
            with btn_run_ex:
                if st.button("🧮 立即精算合法利息與無效超額", width="stretch", key="btn_calc_ex_run"):
                    res_ex = calculate_excessive_interest_and_penalty(
                        principal=c_ex_p,
                        agreed_annual_rate_pct=c_ex_rate,
                        duration_days=int(c_ex_days),
                        agreed_penalty_amount=c_ex_pen
                    )
                    st.session_state["calc_ex_result"] = res_ex
            with btn_pass_ex:
                if st.button("📝 帶入上方搜尋欄進行 AI 深度剖析", width="stretch", key="btn_apply_ex_search"):
                    _q_ex = f"借貸約定利率與違約金爭議：借款本金 NT${c_ex_p:,.0f} 元，約定年利率 {c_ex_rate}%（借期 {c_ex_days} 天），違約金 NT${c_ex_pen:,.0f} 元。請依民國110年新修民法第205條16%上限與第252條，分析超過部分無效、不當得利返還及違約金酌減之實務主張。"
                    st.session_state["current_qa_question_input"] = _q_ex
                    set_pending_widget_value("txt_unified_law_search", _q_ex)
                    st.session_state["qa_auto_run_trigger"] = True
                    st.rerun()


            if "calc_ex_result" in st.session_state:
                exr = st.session_state["calc_ex_result"]
                exm1, exm2, exm3, exm4 = st.columns(4)
                exm1.metric("法定合法利息", f"NT${exr['lawful_interest']:,.0f}")
                exm2.metric("超額無效利息", f"NT${exr['excess_void_interest']:,.0f}", delta="自始無效" if exr['is_rate_excessive'] else "合法範圍")
                exm3.metric("合法受領本利和", f"NT${exr['total_lawful_claim']:,.0f}")
                exm4.metric("約定違約金比率", f"{exr['penalty_ratio']:.1f}%")
                if exr.get("penalty_risk_warning"):
                    st.warning(exr["penalty_risk_warning"])
                with st.expander("🔍 查看詳細計算步驟與民法第205條依據", expanded=True):
                    for stp in exr["steps"]:
                        st.write(f"- {stp}")
                    st.caption(f"**法律依據**：{exr['legal_basis']}")


    # 3. 執行檢索推論
    do_run_qa = btn_start_qa or st.session_state.pop("qa_auto_run_trigger", False)
    if do_run_qa:
        if not user_question.strip():
            st.warning("請先輸入具體法律問題、條文疑義、爭點或計算題目！")
        else:
            with st.status("正在進行法學檢索與爭點分析...", expanded=True) as _qa_status:
                try:
                    st.write("① 解析問題爭點與法條線索...")
                    engine = LegalQAEngine()
                    qa_hist = st.session_state.get("qa_conversation_history", [])
                    st.write("② 檢索六法、權威判解與個人筆記...")
                    qa_res = engine.answer_legal_question(
                        question=user_question.strip(),
                        domain=qa_domain,
                        standpoint=qa_standpoint,
                        output_mode=qa_output_mode,
                        query_type=qa_query_type,
                        history=qa_hist,
                    )
                    _hit_cnt = len(qa_res.get("sources") or [])
                    st.write(f"③ 完成 {_hit_cnt} 筆資料檢索，已撰寫附出處標記之分析並進行字號核對。")
                    st.session_state["current_qa_result"] = qa_res
                    st.session_state["current_qa_question_input"] = user_question.strip()
                    if "qa_conversation_history" not in st.session_state:
                        st.session_state["qa_conversation_history"] = []
                    st.session_state["qa_conversation_history"].append({
                        "question": user_question.strip(),
                        "answer": qa_res.get("content", ""),
                    })
                    if len(st.session_state["qa_conversation_history"]) > 20:
                        st.session_state["qa_conversation_history"] = st.session_state["qa_conversation_history"][-20:]
                    _qa_status.update(label=f"法學檢索與爭點分析完成（命中 {_hit_cnt} 筆來源）", state="complete", expanded=False)
                except Exception as qe:
                    _qa_status.update(label="法學檢索失敗", state="error", expanded=False)
                    st.error(f"法律檢索與諮詢分析失敗: {qe}")


    if "current_qa_result" in st.session_state:
        res = st.session_state["current_qa_result"]
        qa_ans = res.get("content", "")
        qa_q = res.get("question", "")
        q_dom = res.get("domain", "")
        q_mode_tag = res.get("query_type", "法理深度剖析")


        st.divider()
        st.markdown(f"### 📋 【專屬法學智慧檢索結果：{q_mode_tag.split(' ')[0]}】")


        # 實時資料庫真實性核實審計卡片 (防 LLM 數字與字號幻覺)
        audit = res.get("verification_audit", {})
        if audit:
            tot_cases = audit.get("total_cases_checked", 0)
            ver_cases = len(audit.get("verified_cases", []))
            tot_stats = audit.get("total_statutes_checked", 0)
            ver_stats = len(audit.get("verified_statutes", []))


            c_aud1, c_aud2, c_aud3 = st.columns([1.5, 1.5, 3.2])
            with c_aud1:
                st.metric("🏛️ 裁判案號大庫核實", f"{ver_cases} / {tot_cases} 筆", delta="本機權威庫命中" if ver_cases > 0 else None)
            with c_aud2:
                st.metric("📜 法規條號現行核實", f"{ver_stats} / {tot_stats} 條", delta="現行法規庫有效" if ver_stats > 0 else None)
            with c_aud3:
                if audit.get("has_unverified_case") or audit.get("has_unverified_statute"):
                    st.warning("⚠️ 含有未收錄於本機庫之裁判案號或法條引用，請透過官方檢索直連即時核對！")
                elif tot_cases == 0 and tot_stats == 0:
                    st.info("ℹ️ 本回覆未包含待查核之具體裁判案號或條號引用。")
                else:
                    st.success("🛡️ 實時資料庫真實性核實通過：引用之法條與先例均已由司法院大庫比對無誤！")


        try:
            from views.source_inspector import render_answer_with_source_inspector
            render_answer_with_source_inspector(qa_ans, res.get("sources") or [], session_prefix="m6_qa_insp")
        except Exception:
            st.markdown(qa_ans)


        # Lawsnote 互動裁判卡片 (QA 檢索核實字號)
        qa_ver_cases = audit.get("verified_cases", []) if audit else []
        if qa_ver_cases:
            render_citation_quick_cards(qa_ver_cases, key_prefix="qa_cit_cards")


        st.divider()
        st.markdown("##### 🛠️ 實務救濟文書生成與延伸工具：")


        # 存證信函生成區
        with st.expander("📮 一鍵自動草擬【郵局存證信函】正式草稿（可直接複製或發函）", expanded=False):
            n_c1, n_c2, n_c3 = st.columns([1.2, 1.2, 1])
            with n_c1:
                n_sender = st.text_input("寄件人姓名：", value="本人", key="inp_notice_sender")
            with n_c2:
                n_recv = st.text_input("相對人姓名/公司名稱：", value="相對人", key="inp_notice_recv")
            with n_c3:
                n_days = st.number_input("催告履行期限 (天)：", min_value=3, max_value=30, value=7, key="inp_notice_days")


            if st.button("📑 生成存證信函標準範本", key="btn_gen_notice", width="stretch"):
                with st.spinner("正在以專業律師函令規格草擬存證信函..."):
                    engine = LegalQAEngine()
                    notice_text = engine.generate_legal_notice(
                        question=qa_q,
                        legal_advice=qa_ans,
                        sender_name=n_sender,
                        receiver_name=n_recv,
                        deadline_days=int(n_days)
                    )
                    st.session_state["qa_generated_notice"] = notice_text
                    st.session_state["qa_notice_rev"] = int(st.session_state.get("qa_notice_rev", 0)) + 1


            if "qa_generated_notice" in st.session_state:
                st.text_area("存證信函草稿內文（可直接複製）：", value=st.session_state["qa_generated_notice"], height=260, key=f"txt_area_notice_out_{st.session_state.get('qa_notice_rev', 0)}")
                c_dl_txt, c_dl_doc, c_dl_pdf = st.columns(3)
                with c_dl_txt:
                    st.download_button(
                        "💾 下載存證信函 (.txt)",
                        data=st.session_state["qa_generated_notice"],
                        file_name="存證信函草稿.txt",
                        mime="text/plain",
                        width="stretch"
                    )
                with c_dl_doc:
                    try:
                        n_docx = export_legal_notice_docx(
                            st.session_state["qa_generated_notice"],
                            sender_name=n_sender,
                            receiver_name=n_recv,
                            subject="郵局存證信函"
                        )
                        st.download_button(
                            "📄 匯出 Word (.docx)",
                            data=n_docx,
                            file_name=f"郵局存證信函_{n_recv}.docx",
                            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            width="stretch",
                            key="btn_dl_notice_docx"
                        )
                    except Exception as e_ndoc:
                        st.caption(f"Word 匯出待命：{e_ndoc}")
                with c_dl_pdf:
                    try:
                        n_pdf = export_legal_notice_pdf(
                            st.session_state["qa_generated_notice"],
                            sender_name=n_sender,
                            receiver_name=n_recv,
                            subject="郵局存證信函"
                        )
                        st.download_button(
                            "📕 匯出 PDF (.pdf)",
                            data=n_pdf,
                            file_name=f"郵局存證信函_{n_recv}.pdf",
                            mime="application/pdf",
                            width="stretch",
                            key="btn_dl_notice_pdf"
                        )
                    except Exception as e_npdf:
                        st.caption(f"PDF 匯出待命：{e_npdf}")


        # 調解聲請要旨區
        with st.expander("🏛️ 一鍵生成【鄉鎮市區調解聲請要旨與談判方案】（Word / PDF 匯出）", expanded=False):
            if st.button("📝 生成調解聲請要旨與和解方案", key="btn_gen_mediation", width="stretch"):
                with st.spinner("正在擬定公所調解委員會聲請要旨與談判退讓底線..."):
                    engine = LegalQAEngine()
                    med_text = engine.generate_mediation_summary(
                        question=qa_q,
                        legal_advice=qa_ans
                    )
                    st.session_state["qa_generated_mediation"] = med_text


            if "qa_generated_mediation" in st.session_state:
                st.markdown(st.session_state["qa_generated_mediation"])
                c_med_md, c_med_doc, c_med_pdf = st.columns(3)
                with c_med_md:
                    st.download_button(
                        "💾 下載調解要旨 (.md)",
                        data=st.session_state["qa_generated_mediation"],
                        file_name="調解委員會聲請要旨.md",
                        mime="text/markdown",
                        width="stretch"
                    )
                with c_med_doc:
                    try:
                        med_docx = export_legal_notice_docx(
                            st.session_state["qa_generated_mediation"],
                            sender_name="聲請人",
                            receiver_name="對造人",
                            subject="鄉鎮市區調解委員會聲請要旨"
                        )
                        st.download_button(
                            "📄 匯出 Word (.docx)",
                            data=med_docx,
                            file_name="鄉鎮市區調解委員會聲請要旨.docx",
                            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            width="stretch",
                            key="btn_dl_med_docx"
                        )
                    except Exception as e_mdoc:
                        st.caption(f"Word 匯出待命：{e_mdoc}")
                with c_med_pdf:
                    try:
                        med_pdf = export_mediation_pdf(
                            st.session_state["qa_generated_mediation"],
                            applicant="聲請人",
                            respondent="對造人",
                            subject="鄉鎮市區調解委員會聲請要旨"
                        )
                        st.download_button(
                            "📕 匯出 PDF (.pdf)",
                            data=med_pdf,
                            file_name="鄉鎮市區調解委員會聲請要旨.pdf",
                            mime="application/pdf",
                            width="stretch",
                            key="btn_dl_med_pdf"
                        )
                    except Exception as e_mpdf:
                        st.caption(f"PDF 匯出待命：{e_mpdf}")


        # 訴訟建議與程序策略評估區（純訴訟策略評估與舉證責任指引，不提供起訴狀/答辯狀正式法院書類以杜絕濫訴風險）
        with st.expander("⚖️ 一鍵生成【訴訟程序策略、管轄指引與舉證實務評估】（Word / PDF 匯出）", expanded=False):
            st.info("💡 **【法務指引說明】**：本系統僅提供實體爭點分析、管轄法院評估、舉證責任分配及訴訟風險策略指引，**不提供直接向法院呈遞之訴訟書狀**。若需正式遞狀，請委任律師或洽法院訴訟輔導科依標準司法書狀例稿辦理。")


            la_col1, la_col2, la_col3 = st.columns(3)
            with la_col1:
                party_role = st.selectbox(
                    "當事人訴訟地位：",
                    ["原告 / 聲請人", "被告 / 相對人", "刑事告訴人 / 告訴代理人", "第三人 / 參加人"],
                    key="sel_la_party_role"
                )
            with la_col2:
                current_stage = st.selectbox(
                    "目前案件階段：",
                    ["起訴前評估與保全證據", "第一審地方法院審理中", "第二審高等法院上訴審", "督促程序（支付命令/本票裁定）", "強制執行階段"],
                    key="sel_la_stage"
                )
            with la_col3:
                case_claim_amt = st.text_input("爭議標的或標的金額（可選）：", value="新臺幣              元整", key="txt_la_claim_amt")


            if st.button("⚖️ 立即生成訴訟程序策略與實務指引評估", key="btn_gen_lit_advice", width="stretch", type="primary"):
                with st.spinner("AI 司法幕僚正在根據案件事實、訴訟法管轄規範與舉證責任分配擬定程序策略建議..."):
                    engine = LegalQAEngine()
                    advice_text = engine.generate_litigation_advice(
                        question=qa_q,
                        legal_advice=qa_ans,
                        party_role=party_role,
                        stage=current_stage,
                        case_type="民事/一般"
                    )
                    st.session_state["qa_generated_litigation_advice"] = advice_text
                    st.session_state["qa_litigation_advice_meta"] = {
                        "party_role": party_role,
                        "stage": current_stage,
                        "claim_amt": case_claim_amt,
                        "title": f"訴訟策略指引評估_{party_role.split('/')[0].strip()}"
                    }


            if "qa_generated_litigation_advice" in st.session_state and st.session_state["qa_generated_litigation_advice"]:
                st.markdown(st.session_state["qa_generated_litigation_advice"])
                c_la_md, c_la_doc, c_la_pdf = st.columns(3)
                la_meta = st.session_state.get("qa_litigation_advice_meta", {})
                with c_la_md:
                    st.download_button(
                        "💾 下載策略建議 (.md)",
                        data=st.session_state["qa_generated_litigation_advice"],
                        file_name=f"{la_meta.get('title', '訴訟策略建議')}.md",
                        mime="text/markdown",
                        width="stretch",
                        key="btn_dl_la_md"
                    )
                with c_la_doc:
                    try:
                        la_docx = export_litigation_advice_docx(
                            st.session_state["qa_generated_litigation_advice"],
                            party_role=la_meta.get("party_role", "當事人"),
                            stage=la_meta.get("stage", "程序評估"),
                            case_subject="法律諮詢案"
                        )
                        st.download_button(
                            "📄 匯出策略指引 Word (.docx)",
                            data=la_docx,
                            file_name=f"{la_meta.get('title', '訴訟策略建議')}.docx",
                            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            width="stretch",
                            key="btn_dl_la_docx"
                        )
                    except Exception as e_ladoc:
                        st.caption(f"Word 匯出待命：{e_ladoc}")
                with c_la_pdf:
                    try:
                        la_pdf = export_litigation_advice_pdf(
                            st.session_state["qa_generated_litigation_advice"],
                            party_role=la_meta.get("party_role", "當事人"),
                            stage=la_meta.get("stage", "程序評估"),
                            case_subject="法律諮詢案"
                        )
                        st.download_button(
                            "📕 匯出策略指引 PDF (.pdf)",
                            data=la_pdf,
                            file_name=f"{la_meta.get('title', '訴訟策略建議')}.pdf",
                            mime="application/pdf",
                            width="stretch",
                            key="btn_dl_la_pdf"
                        )
                    except Exception as e_lapdf:
                        st.caption(f"PDF 匯出待命：{e_lapdf}")


        # 延伸連動導航
        st.write("")
        act_col1, act_col2, act_col3 = st.columns(3)
        with act_col1:
            st.download_button(
                "📥 下載本次法律諮詢報告 (.md)",
                data=f"# 法律諮詢意見書\n\n**諮詢問題**：\n{qa_q}\n\n**分析結論**：\n{qa_ans}",
                file_name="法律諮詢意見書.md",
                mime="text/markdown",
                width="stretch"
            )
        with act_col2:
            if st.button("⚖️ 帶入智慧六法查閱法條", width="stretch", key="btn_qa_to_six_codes"):
                navigate_to(MODE_SIX_CODES)
        with act_col3:
            if st.button("🔍 帶入統一法學樞紐檢索判決", width="stretch", key="btn_qa_to_search"):
                navigate_to(
                    MODE_SEARCH,
                    sub_mode=M5_SUB_HOT_SEARCH,
                    pending_widgets={"lp_search_input": qa_q[:40]},
                    extra_state={"lp_search_query": qa_q[:40], "lp_exec_search": True},
                )

        # P46 Loop A：SFT / DPO 訓練燃料回饋按鈕
        _fb_c1, _fb_c2 = st.columns(2)
        with _fb_c1:
            if st.button("⭐ 存為黃金 SFT 範例", key="btn_qa_save_gold_sft", width="stretch"):
                from engines.feedback_flywheel import record_feedback_event
                record_feedback_event(
                    source_view="mode_qa",
                    action_type="save_gold_sft",
                    target_type="qa_pair",
                    target_id=qa_q[:120],
                    payload={"question": qa_q, "answer": qa_ans[:4000]},
                )
                st.toast("已收錄為黃金 SFT 候選範例（Loop B 將去重匯出）！")
        with _fb_c2:
            if st.button("👎 回答需改進（轉 DPO 修正）", key="btn_qa_toggle_dpo", width="stretch"):
                st.session_state["qa_show_dpo_fix"] = not st.session_state.get("qa_show_dpo_fix", False)
        if st.session_state.get("qa_show_dpo_fix"):
            _dpo_fix_txt = st.text_area("貼上正確或更完整的修正版答案（作為 DPO Chosen）：", height=90, key="txt_qa_dpo_chosen")
            if st.button("💾 送出 DPO 修正偏好對", key="btn_qa_submit_dpo"):
                if _dpo_fix_txt.strip():
                    from engines.feedback_flywheel import record_feedback_event
                    record_feedback_event(
                        source_view="mode_qa",
                        action_type="qa_needs_improvement",
                        target_type="qa_pair",
                        target_id=qa_q[:120],
                        payload={"prompt": qa_q, "chosen": _dpo_fix_txt.strip(), "rejected": qa_ans[:3000]},
                    )
                    st.session_state["qa_show_dpo_fix"] = False
                    st.success("已寫入回饋事件表，點擊「吸收閉環回饋」即可匯出 `dpo_preference_pairs.jsonl`！")


        # 連續追問區
        st.divider()
        st.markdown("##### 💬 針對上述分析繼續追問（維持對話上下文）：")
        fu_c1, fu_c2 = st.columns([4, 1])
        with fu_c1:
            followup_input = st.text_input("輸入追問問題：", placeholder="例如：如果對方收到存證信函完全不理我，我下一步需要先去調解還是能直接提告？", key="txt_qa_followup_in")
        with fu_c2:
            st.write("")
            btn_followup = st.button("🚀 送出追問", type="primary", width="stretch", key="btn_exec_qa_followup")


        if btn_followup and followup_input.strip():
            with st.spinner("AI 顧問正在結合前述案情脈絡，為您深度回答追問..."):
                try:
                    engine = LegalQAEngine()
                    qa_hist = st.session_state.get("qa_conversation_history", [])
                    fu_res = engine.answer_legal_question(
                        question=followup_input.strip(),
                        domain=q_dom,
                        standpoint=res.get("standpoint", USER_STANDPOINTS[0]),
                        output_mode=res.get("output_mode", OUTPUT_MODES[0]),
                        history=qa_hist
                    )
                    st.session_state["current_qa_result"] = fu_res
                    if "qa_conversation_history" not in st.session_state:
                        st.session_state["qa_conversation_history"] = []
                    st.session_state["qa_conversation_history"].append({
                        "question": followup_input.strip(),
                        "answer": fu_res.get("content", "")
                    })
                    if len(st.session_state["qa_conversation_history"]) > 20:
                        st.session_state["qa_conversation_history"] = st.session_state["qa_conversation_history"][-20:]
                    st.rerun()
                except Exception as fe:
                    st.error(f"追問回答失敗: {fe}")
