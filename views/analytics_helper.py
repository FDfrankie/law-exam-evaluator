# -*- coding: utf-8 -*-
"""
views/analytics_helper.py
=========================
司律二試歷次評分成長曲線與弱點診斷儀表板（直接整合於 Mode 0 首頁與 Mode 1 試卷批改，不新增大功能）。
讀取 evaluation_reports/report_*.json，彙整四大維度長期趨勢與高頻漏掉爭點（missed_issues）。
"""

from collections import Counter
from datetime import datetime
import json
from pathlib import Path
from typing import Any, Dict, List, Optional


try:
    from config import REPORTS_DIR
except Exception:
    REPORTS_DIR = Path(__file__).resolve().parent.parent.parent / "evaluation_reports"


def load_evaluation_history(reports_dir: Optional[Path] = None, limit: int = 100) -> List[Dict[str, Any]]:
    """讀取歷次試卷批改診斷 JSON（按時間由舊到新排序，過濾無效或錯誤報告）。"""
    target_dir = Path(reports_dir) if reports_dir is not None else Path(REPORTS_DIR)
    if not target_dir.exists() or not target_dir.is_dir():
        return []

    def _safe_mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0

    files = sorted(target_dir.glob("report_*.json"), key=_safe_mtime)
    records: List[Dict[str, Any]] = []
    for fp in files[-max(1, int(limit)):]:
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict) or "error" in data:
            continue
        total = data.get("total_score")
        try:
            total_val = float(total)
        except (TypeError, ValueError):
            continue
        if total_val < 0:
            continue

        def _dim(key: str) -> float:
            try:
                return float(data.get(key, 0) or 0)
            except (TypeError, ValueError):
                return 0.0

        mt = _safe_mtime(fp)
        ts = datetime.fromtimestamp(mt).strftime("%m/%d %H:%M") if mt > 0 else "未知時間"
        records.append({
            "file": fp.name,
            "time_label": ts,
            "total_score": total_val,
            "爭點意識": _dim("issue_spotting_score"),
            "法學推論": _dim("legal_reasoning_score"),
            "實務學說": _dim("precedent_scholarship_score"),
            "事實涵攝": _dim("subsumption_score"),
            "grade_level": str(data.get("grade_level") or ""),
            "missed_issues": [str(x).strip() for x in (data.get("missed_issues") or []) if str(x).strip()],
        })
    return records


def summarize_evaluation_analytics(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """計算平均總分、四維度均分、最弱維度與高頻遺漏爭點 TOP 5。"""
    if not records:
        return {
            "count": 0,
            "avg_total": 0.0,
            "latest_total": 0.0,
            "dim_avgs": {},
            "weakest_dim": "",
            "top_missed_issues": [],
        }

    dims = ("爭點意識", "法學推論", "實務學說", "事實涵攝")
    n = len(records)
    avg_total = round(sum(r["total_score"] for r in records) / n, 1)
    dim_avgs = {d: round(sum(r[d] for r in records) / n, 1) for d in dims}
    weakest_dim = min(dim_avgs, key=lambda k: dim_avgs[k])

    missed_counter: Counter = Counter()
    for r in records:
        for m in r.get("missed_issues") or []:
            missed_counter[m[:60]] += 1

    return {
        "count": n,
        "avg_total": avg_total,
        "latest_total": records[-1]["total_score"],
        "dim_avgs": dim_avgs,
        "weakest_dim": weakest_dim,
        "top_missed_issues": missed_counter.most_common(5),
    }


def render_evaluation_analytics_panel(reports_dir: Optional[Path] = None, expanded: bool = False) -> None:
    """於 Mode 0 首頁或 Mode 1 試卷批改內嵌渲染歷次評分成長曲線與弱點熱區。"""
    import pandas as pd
    import streamlit as st
    records = load_evaluation_history(reports_dir=reports_dir)
    title = (
        f"📊 歷次評分成長曲線與弱點診斷（累計 {len(records)} 份試卷）"
        if records
        else "📊 歷次評分成長曲線與弱點診斷（尚無存檔報告）"
    )
    with st.expander(title, expanded=expanded):
        if not records:
            st.caption("目前尚無已儲存的試卷評分報告。於「📝 試卷批改」勾選儲存診斷報告後，此處將自動繪製四維度成長曲線與失分熱區。")
            return

        summary = summarize_evaluation_analytics(records)
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("累計批改卷數", f"{summary['count']} 卷")
        c2.metric("歷次平均總分", f"{summary['avg_total']:.1f} / 100")
        c3.metric("最近一次得分", f"{summary['latest_total']:.1f} 分")
        c4.metric("最需補強維度", f"{summary['weakest_dim']} ({summary['dim_avgs'][summary['weakest_dim']]:.1f}/25)")

        df_trend = pd.DataFrame([
            {
                "批改次序": f"#{i+1} ({r['time_label']})",
                "總分": r["total_score"],
                "爭點意識": r["爭點意識"],
                "法學推論": r["法學推論"],
                "實務學說": r["實務學說"],
                "事實涵攝": r["事實涵攝"],
            }
            for i, r in enumerate(records)
        ]).set_index("批改次序")

        tab_total, tab_dims = st.tabs(["📈 總分成長趨勢", "🧭 四大維度拆解 (各25分)"])
        with tab_total:
            st.line_chart(df_trend[["總分"]], use_container_width=True)
        with tab_dims:
            st.line_chart(df_trend[["爭點意識", "法學推論", "實務學說", "事實涵攝"]], use_container_width=True)

        if summary["top_missed_issues"]:
            st.markdown("##### 🔥 高頻遺漏爭點（優先複習熱區）")
            for issue_txt, cnt in summary["top_missed_issues"]:
                safe_issue = " ".join(str(issue_txt).splitlines()).strip()
                st.markdown(f"- **{safe_issue}**（累計遺漏 {cnt} 次）")
